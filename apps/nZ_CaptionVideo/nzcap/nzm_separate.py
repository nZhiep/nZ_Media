"""Adapter tách giọng bằng `tools/separate_dml.py` (MDX-Net ONNX DirectML/CPU, 0% PyTorch, 0% CUDA)."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
import wave
from pathlib import Path
from typing import Callable, Optional

import numpy as np

ENV_SEPARATE_ENGINE = "NZ_CAPTION_SEPARATE"
ENV_SEPARATE_SCRIPT = "NZM_SEPARATE_SCRIPT"
ENV_SEPARATE_PYTHON = "NZM_SEPARATE_PYTHON"
ENV_SEPARATE_TIMEOUT_S = "NZM_SEPARATE_TIMEOUT_S"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_MEDIA_ROOT = Path(__file__).resolve().parents[3]
ProgressCb = Optional[Callable[[float], None]]


def _timeout_seconds() -> float:
    try:
        return max(10.0, float(os.environ.get(ENV_SEPARATE_TIMEOUT_S, "1800")))
    except ValueError:
        return 1800.0


def _kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
                timeout=5,
            )
            return
        except Exception:
            pass
    try:
        proc.kill()
    except Exception:
        pass


def find_script() -> Optional[Path]:
    env_p = os.environ.get(ENV_SEPARATE_SCRIPT, "").strip()
    if env_p:
        p = Path(env_p)
        return p if p.is_file() else None
    here = Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / "tools" / "separate_dml.py"
        if cand.is_file():
            return cand
    return None


def find_python() -> Optional[Path]:
    env_py = os.environ.get(ENV_SEPARATE_PYTHON, "").strip()
    if env_py:
        p = Path(env_py)
        return p if p.is_file() else None
    # Ưu tiên .venv / Python hiện tại (nếu đủ numpy/scipy/soundfile) / shared py312 tương đối
    media_venv = _MEDIA_ROOT / ".venv" / "Scripts" / "python.exe"
    if media_venv.is_file():
        return media_venv
    if all(importlib.util.find_spec(m) is not None for m in ("numpy", "scipy", "soundfile")):
        return Path(sys.executable)
    for cand in (
        _MEDIA_ROOT / "shared" / "py312" / "Scripts" / "python.exe",
    ):
        if cand.is_file():
            return cand
    return None


def available() -> bool:
    return find_script() is not None and find_python() is not None


def resolve_engine(explicit: str = "") -> str:
    """Ưu tiên `explicit` > env `NZ_CAPTION_SEPARATE` > mặc định `auto` (M5: ưu tiên `nzm`, vẫn giữ `=legacy`)."""
    want = (explicit or os.environ.get(ENV_SEPARATE_ENGINE, "") or "auto").strip().lower()
    if want == "auto":
        return "nzm" if available() else "legacy"
    return "nzm" if want == "nzm" else "legacy"


def parse_report(data: dict) -> tuple[dict[str, Path], int, str, str]:
    """Chuyển JSON từ `separate_dml.py --json` sang `(outputs, sample_rate, model, backend_used)`."""
    if not data.get("ok"):
        raise RuntimeError(str(data.get("error") or "separate_dml thất bại"))
    raw_out = data.get("outputs") or {}
    outputs = {str(k): Path(str(v)) for k, v in raw_out.items()}
    return (
        outputs,
        int(data.get("sample_rate") or 16000),
        str(data.get("model") or "mdx-vocals-v1"),
        str(data.get("backend_used") or "cpu"),
    )


def _read_mono_wav_f32(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        n = wf.getnframes()
        raw = wf.readframes(n)
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    if sw == 2:
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise RuntimeError(f"Định dạng WAV không hỗ trợ: sampwidth={sw}")
    if ch > 1:
        arr = arr.reshape(-1, ch).mean(axis=1)
    return arr.astype(np.float32, copy=False)


def _map_backend(device: str) -> str:
    d = (device or "auto").strip().lower()
    if d in ("gpu", "cuda", "directml", "dml"):
        return "gpu"
    if d == "cpu":
        return "cpu"
    return "auto"


def separate_vocals_nzm(
    video: str | Path,
    tmpdir: str | Path,
    audio_index: int = 0,
    duration: float = 0.0,  # giữ chữ ký tương thích với separate.py
    device: str = "auto",
    progress: ProgressCb = None,
    model: Optional[str] = None,
    block_s: float = 60.0,
    context_s: float = 2.0,
) -> np.ndarray:
    """Chạy `separate_dml.py` để tách vocals 16 kHz mono float32 (0% PyTorch, 0% CUDA)."""
    del duration
    script = find_script()
    py = find_python()
    if script is None:
        raise RuntimeError("Không tìm thấy tools/separate_dml.py (env NZM_SEPARATE_SCRIPT).")
    if py is None:
        raise RuntimeError("Không tìm thấy Python có numpy/scipy/soundfile để chạy separate_dml.py.")

    out_dir = Path(tmpdir) / "nzm_sep"
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(py),
        str(script),
        str(Path(video).resolve()),
        "--stem",
        "vocals",
        "--out-dir",
        str(out_dir),
        "--sr",
        "16000",
        "--mono",
        "--block-s",
        str(block_s),
        "--context-s",
        str(context_s),
        "--audio-index",
        str(max(0, int(audio_index))),
        "--backend",
        _map_backend(device),
        "--json",
    ]
    if model:
        cmd += ["--model", str(model)]

    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen(
        cmd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )

    err_tail: list[str] = []
    timed_out = threading.Event()
    finished = threading.Event()
    timeout_s = _timeout_seconds()

    def read_stderr() -> None:
        if not proc.stderr:
            return
        for raw in proc.stderr:
            line = raw.strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
                if progress and "progress" in evt:
                    progress(float(evt["progress"]))
            except Exception:
                err_tail.append(line)
                if len(err_tail) > 12:
                    del err_tail[0]

    def on_timeout() -> None:
        if not finished.is_set():
            timed_out.set()
            _kill_tree(proc)

    timer = threading.Timer(timeout_s, on_timeout)
    timer.daemon = True
    timer.start()
    t_err = threading.Thread(target=read_stderr, daemon=True)
    t_err.start()
    try:
        stdout = proc.stdout.read() if proc.stdout else ""
        rc = proc.wait()
        t_err.join(timeout=2.0)
    finally:
        finished.set()
        timer.cancel()
        if proc.poll() is None:
            _kill_tree(proc)
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()

    if timed_out.is_set():
        raise TimeoutError(f"separate_dml vượt quá thời gian chờ ({timeout_s:.0f}s).")

    try:
        data = json.loads(stdout)
    except Exception as exc:
        detail = "\n".join(err_tail[-5:])
        raise RuntimeError(f"separate_dml trả dữ liệu không hợp lệ (mã {rc}): {stdout[-300:]} {detail}") from exc

    if rc != 0 or not data.get("ok"):
        raise RuntimeError(f"separate_dml lỗi (mã {rc}): {data.get('error', 'không rõ lỗi')}")

    outputs, _sr, _model, _backend = parse_report(data)
    voc_path = outputs.get("vocals")
    if voc_path is None or not voc_path.is_file():
        raise RuntimeError("separate_dml không xuất file vocals.wav")
    return _read_mono_wav_f32(voc_path)
