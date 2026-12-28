"""Adapter phân loại âm thanh bằng `tools/classify_dml.py` (YAMNet ONNX DirectML/CPU, 0% PyTorch, 0% transformers)."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import wave
from pathlib import Path
from typing import Callable, Optional

import numpy as np

ENV_CLASSIFY_ENGINE = "NZ_CAPTION_CLASSIFY"
ENV_CLASSIFY_SCRIPT = "NZM_CLASSIFY_SCRIPT"
ENV_CLASSIFY_PYTHON = "NZM_CLASSIFY_PYTHON"
ENV_CLASSIFY_TIMEOUT_S = "NZM_CLASSIFY_TIMEOUT_S"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_MEDIA_ROOT = Path(__file__).resolve().parents[3]
SR = 16000
ProgressCb = Optional[Callable[[float], None]]


def _timeout_seconds() -> float:
    try:
        return max(10.0, float(os.environ.get(ENV_CLASSIFY_TIMEOUT_S, "600")))
    except ValueError:
        return 600.0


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
    env_p = os.environ.get(ENV_CLASSIFY_SCRIPT, "").strip()
    if env_p:
        p = Path(env_p)
        return p if p.is_file() else None
    here = Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / "tools" / "classify_dml.py"
        if cand.is_file():
            return cand
    return None


def find_python() -> Optional[Path]:
    env_py = os.environ.get(ENV_CLASSIFY_PYTHON, "").strip()
    if env_py:
        p = Path(env_py)
        return p if p.is_file() else None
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
    """Ưu tiên `explicit` > env `NZ_CAPTION_CLASSIFY` > mặc định `auto` (M5: ưu tiên `nzm`, vẫn giữ `=legacy`)."""
    want = (explicit or os.environ.get(ENV_CLASSIFY_ENGINE, "") or "auto").strip().lower()
    if want == "auto":
        return "nzm" if available() else "legacy"
    return "nzm" if want == "nzm" else "legacy"


def parse_report(data: dict) -> tuple[list[dict[str, float]], float, str, str, list[str]]:
    """Chuyển JSON từ `classify_dml.py --json` sang `(scores, music_ratio, model, backend_used, warnings)`."""
    if not data.get("ok"):
        raise RuntimeError(str(data.get("error") or "classify_dml thất bại"))
    raw_scores = data.get("scores") or []
    scores: list[dict[str, float]] = []
    for item in raw_scores:
        scores.append(
            {
                "start": float(item["start"]),
                "end": float(item["end"]),
                "speech": float(item["speech"]),
                "sing": float(item["sing"]),
                "music": float(item["music"]),
            }
        )
    warnings = [str(w) for w in (data.get("warnings") or [])]
    return (
        scores,
        float(data.get("music_ratio") or 0.0),
        str(data.get("model") or "yamnet-onnx-v1"),
        str(data.get("backend_used") or "cpu"),
        warnings,
    )


def _map_backend(device: str) -> str:
    d = (device or "auto").strip().lower()
    if d in ("gpu", "cuda", "directml", "dml"):
        return "gpu"
    if d == "cpu":
        return "cpu"
    return "auto"


def _write_mono_wav_pcm16(path: Path, audio: np.ndarray, sr: int = SR) -> None:
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    arr = np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=-1.0)
    pcm = (np.clip(arr, -1.0, 1.0) * 32767.0).round().astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(pcm.tobytes())


def classify_file_nzm(
    input_path: str | Path,
    spans: str | Path = "prescan",
    device: str = "auto",
    model: Optional[str] = None,
    music_threshold: float = 0.4,
    audio_index: int = 0,
    progress: ProgressCb = None,
) -> tuple[list[dict[str, float]], float, str, str, list[str]]:
    """Chạy `tools/classify_dml.py` trên một file audio/video (0% PyTorch, 0% transformers)."""
    script = find_script()
    py = find_python()
    if script is None:
        raise RuntimeError(f"Không tìm thấy tools/classify_dml.py (env {ENV_CLASSIFY_SCRIPT}).")
    if py is None:
        raise RuntimeError("Không tìm thấy Python có numpy/scipy/soundfile để chạy classify_dml.py.")

    cmd = [
        str(py),
        str(script),
        str(Path(input_path).resolve()),
        "--spans",
        str(spans),
        "--music-threshold",
        str(music_threshold),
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
        raise TimeoutError(f"classify_dml vượt quá thời gian chờ ({timeout_s:.0f}s).")

    try:
        data = json.loads(stdout)
    except Exception as exc:
        detail = "\n".join(err_tail[-5:])
        raise RuntimeError(f"classify_dml trả dữ liệu không hợp lệ (mã {rc}): {stdout[-300:]} {detail}") from exc

    if rc != 0 or not data.get("ok"):
        raise RuntimeError(f"classify_dml lỗi (mã {rc}): {data.get('error', 'không rõ lỗi')}")

    return parse_report(data)


class NzmAudioClassifier:
    """Wrapper tương thích giao diện `audio_classify.AudioClassifier`, chạy qua `tools/classify_dml.py`."""

    def __init__(self, device: str = "auto", model: Optional[str] = None):
        self.device = _map_backend(device)
        self.model_name = model
        self.backend_used = ""
        self.warnings: list[str] = []

    def close(self) -> None:
        pass

    def score(
        self,
        audio: np.ndarray,
        spans: list[tuple[float, float]],
        batch_size: int = 16,
        progress: ProgressCb = None,
    ) -> list[dict[str, float]]:
        del batch_size
        if not spans:
            return []
        with tempfile.TemporaryDirectory(prefix="nzm_cls_") as td:
            td_path = Path(td)
            wav_path = td_path / "audio.wav"
            spans_path = td_path / "spans.json"
            _write_mono_wav_pcm16(wav_path, audio, sr=SR)
            spans_data = [[float(s), float(e)] for s, e in spans]
            spans_path.write_text(json.dumps(spans_data), encoding="utf-8")

            scores, _ratio, _model, backend_used, warnings = classify_file_nzm(
                wav_path,
                spans=spans_path,
                device=self.device,
                model=self.model_name,
                progress=progress,
            )
            self.backend_used = backend_used
            self.warnings = warnings
            return scores
