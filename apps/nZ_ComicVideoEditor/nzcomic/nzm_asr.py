"""Adapter nhận dạng lời nói bằng `nzm transcribe` (whisper.cpp, 0% PyTorch, 0% CUDA)."""
from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Callable, Optional

from . import config, nzm_render

ENV_ASR_ENGINE = "NZ_COMIC_ASR"
ENV_ASR_TIMEOUT_S = "NZM_ASR_TIMEOUT_S"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TranscribeStatusCb = Optional[Callable[[str, float], None]]


def _timeout_seconds() -> float:
    try:
        return max(10.0, float(os.environ.get(ENV_ASR_TIMEOUT_S, "1800")))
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


def available() -> bool:
    return nzm_render.find_nzm() is not None


def resolve_engine(explicit: str = "") -> str:
    """Ưu tiên `explicit` > env `NZ_COMIC_ASR` > mặc định `auto` (M5: ưu tiên `nzm`, vẫn giữ `=legacy`)."""
    want = (explicit or os.environ.get(ENV_ASR_ENGINE, "") or "auto").strip().lower()
    if want == "auto":
        return "nzm" if available() else "legacy"
    return "nzm" if want == "nzm" else "legacy"


def parse_report_dicts(data: dict) -> tuple[list[dict], str, str, float]:
    """Chuyển JSON từ `nzm transcribe --json` sang `(segments_dicts, model, backend_used, duration)`."""
    if not data.get("ok"):
        raise RuntimeError(str(data.get("error") or "nzm transcribe thất bại"))
    segs: list[dict] = []
    for s in data.get("segments") or []:
        txt = str(s.get("text", "")).strip()
        if not txt:
            continue
        words = [
            {
                "start": round(float(w["start"]), 3),
                "end": round(float(w["end"]), 3),
                "word": str(w["word"]).strip(),
            }
            for w in (s.get("words") or [])
            if str(w.get("word", "")).strip()
        ]
        segs.append(
            {
                "start": round(float(s["start"]), 3),
                "end": round(float(s["end"]), 3),
                "text": txt,
                "words": words,
            }
        )
    segs.sort(key=lambda x: x["start"])
    return (
        segs,
        str(data.get("model") or "large-v3-turbo-q5"),
        str(data.get("backend_used") or "cpu"),
        float(data.get("duration") or 0.0),
    )


def transcribe_nzm(
    audio_path: str | Path,
    language: str = "vi",
    model: str = "large-v3-turbo-q5",
    device: str = "auto",
    use_cache: bool = True,
    status: TranscribeStatusCb = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> tuple[list[dict], str, str, float]:
    exe = nzm_render.find_nzm()
    if exe is None:
        raise RuntimeError("Không tìm thấy nzm.exe (kiểm tra env NZM_EXE hoặc dist/nzm.exe).")

    backend = device if device in ("auto", "cpu", "gpu") else "auto"
    cmd = [
        str(exe),
        "transcribe",
        str(Path(audio_path).resolve()),
        "--lang",
        language or "vi",
        "--model",
        model or "large-v3-turbo-q5",
        "--beam",
        "3",
        "--backend",
        backend,
        "--vad",
        "--json",
    ]
    if use_cache:
        cmd += ["--cache", str(config.cache_root_dir() / "nzm_asr")]

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )
    cancelled = threading.Event()
    timed_out = threading.Event()
    finished = threading.Event()
    timeout_s = _timeout_seconds()

    def watch() -> None:
        while not finished.wait(0.2):
            if should_stop and should_stop():
                cancelled.set()
                _kill_tree(proc)
                return

    def read_stderr() -> None:
        if not proc.stderr:
            return
        for raw in proc.stderr:
            line = raw.strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
                if status and "stage" in evt and "progress" in evt:
                    status(str(evt["stage"]), float(evt["progress"]))
            except Exception:
                pass

    def on_timeout() -> None:
        if not finished.is_set():
            timed_out.set()
            _kill_tree(proc)

    timer = threading.Timer(timeout_s, on_timeout)
    timer.daemon = True
    timer.start()
    threading.Thread(target=watch, daemon=True).start()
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

    if cancelled.is_set():
        raise InterruptedError("Đã huỷ quá trình nhận diện giọng đọc.")
    if timed_out.is_set():
        raise TimeoutError(f"nzm transcribe vượt quá thời gian chờ ({timeout_s:.0f}s).")
    try:
        data = json.loads(stdout)
    except Exception as exc:
        raise RuntimeError(f"nzm transcribe trả dữ liệu không hợp lệ (mã {rc}): {stdout[-300:]}") from exc
    if rc != 0 or not data.get("ok"):
        raise RuntimeError(f"nzm transcribe lỗi (mã {rc}): {data.get('error', 'không rõ lỗi')}")
    return parse_report_dicts(data)
