"""Adapter tách nhạc nền bằng `tools/separate_dml.py` (MDX-Net ONNX DirectML/CPU, 0% PyTorch, 0% CUDA)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable, Optional

from . import env, proc

ENV_SEPARATE_ENGINE = "NZTV_SEPARATE"
ENV_SEPARATE_SCRIPT = "NZM_SEPARATE_SCRIPT"
ENV_SEPARATE_PYTHON = "NZM_SEPARATE_PYTHON"
ENV_SEPARATE_TIMEOUT_S = "NZM_SEPARATE_TIMEOUT_S"
_MEDIA_ROOT = Path(__file__).resolve().parents[3]
Log = Optional[Callable[[str], None]]


def _timeout_seconds() -> float:
    try:
        return max(10.0, float(os.environ.get(ENV_SEPARATE_TIMEOUT_S, "1800")))
    except ValueError:
        return 1800.0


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
    media_venv = _MEDIA_ROOT / ".venv" / "Scripts" / "python.exe"
    if media_venv.is_file():
        return media_venv
    py = env.shared_python()
    if py is not None:
        return py
    for cand in (
        _MEDIA_ROOT / "shared" / "py312" / "Scripts" / "python.exe",
    ):
        if cand.is_file():
            return cand
    return Path(sys.executable) if sys.executable else None


def available() -> bool:
    return find_script() is not None and find_python() is not None


def resolve_engine(explicit: str = "") -> str:
    """Ưu tiên `explicit` > env `NZTV_SEPARATE` > mặc định `auto` (M5: ưu tiên `nzm`, vẫn giữ `=legacy`)."""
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
        int(data.get("sample_rate") or 44100),
        str(data.get("model") or "mdx-vocals-v1"),
        str(data.get("backend_used") or "cpu"),
    )


def _map_backend(device: str) -> str:
    d = (device or "auto").strip().lower()
    if d in ("gpu", "cuda", "directml", "dml"):
        return "gpu"
    if d == "cpu":
        return "cpu"
    return "auto"


def extract_music_nzm(
    video: str | Path,
    out_path: str | Path,
    device: str = "auto",
    log: Log = None,
    model: Optional[str] = None,
) -> Path:
    """Chạy `separate_dml.py --stem music --sr 44100 --json` ghi stereo PCM16 WAV tới `out_path`."""
    proc.check()
    script = find_script()
    py = find_python()
    if script is None:
        raise RuntimeError("Không tìm thấy tools/separate_dml.py (env NZM_SEPARATE_SCRIPT).")
    if py is None:
        raise RuntimeError("Không tìm thấy Python dùng chung để chạy separate_dml.py.")

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="nztv_sep_", dir=str(out.parent)) as td:
        cmd = [
            str(py),
            str(script),
            str(Path(video).resolve()),
            "--stem",
            "music",
            "--out-dir",
            td,
            "--sr",
            "44100",
            "--backend",
            _map_backend(device),
            "--json",
        ]
        if model:
            cmd += ["--model", str(model)]

        p = subprocess.Popen(
            cmd,
            env=proc.clean_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=proc.NO_WINDOW,
        )
        finished = threading.Event()
        timed_out = threading.Event()
        timeout_s = _timeout_seconds()
        err_tail: list[str] = []
        last_pct = -20

        def watch_cancel() -> None:
            while not finished.wait(0.2):
                if proc.is_cancelled():
                    proc.kill_tree(p)
                    return

        def on_timeout() -> None:
            if not finished.is_set():
                timed_out.set()
                proc.kill_tree(p)

        def read_stderr() -> None:
            nonlocal last_pct
            if not p.stderr:
                return
            for raw in p.stderr:
                line = raw.strip()
                if not line:
                    continue
                try:
                    evt = json.loads(line)
                    if log and "progress" in evt:
                        pct = int(round(float(evt["progress"]) * 100))
                        if pct >= last_pct + 20 or pct == 100:
                            last_pct = pct
                            log(f"Tách nhạc {pct}%")
                except Exception:
                    err_tail.append(line)
                    if len(err_tail) > 12:
                        del err_tail[0]

        timer = threading.Timer(timeout_s, on_timeout)
        timer.daemon = True
        timer.start()
        threading.Thread(target=watch_cancel, daemon=True).start()
        t_err = threading.Thread(target=read_stderr, daemon=True)
        t_err.start()
        try:
            stdout = p.stdout.read() if p.stdout else ""
            rc = p.wait()
            t_err.join(timeout=2.0)
        finally:
            finished.set()
            timer.cancel()
            if p.poll() is None:
                proc.kill_tree(p)
            if p.stdout:
                p.stdout.close()
            if p.stderr:
                p.stderr.close()

        if proc.is_cancelled():
            raise proc.Cancelled()
        if timed_out.is_set():
            raise TimeoutError(f"separate_dml vượt quá thời gian chờ ({timeout_s:.0f}s).")

        try:
            data = json.loads(stdout)
        except Exception as exc:
            detail = "\n".join(err_tail[-5:])
            raise RuntimeError(f"separate_dml trả dữ liệu không hợp lệ (mã {rc}): {stdout[-300:]} {detail}") from exc

        if rc != 0 or not data.get("ok"):
            raise RuntimeError(f"separate_dml lỗi (mã {rc}): {data.get('error', 'không rõ lỗi')}")

        outputs, _sr, _model, backend_used = parse_report(data)
        mus_tmp = outputs.get("music")
        if mus_tmp is None or not mus_tmp.is_file():
            raise RuntimeError("separate_dml không xuất file music.wav")
        os.replace(mus_tmp, out)
        if log:
            log(f"Tách nhạc hoàn tất ({backend_used}).")
    return out
