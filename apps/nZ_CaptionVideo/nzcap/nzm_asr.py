"""Adapter nhận dạng lời nói bằng `nzm transcribe` (whisper.cpp, 0% PyTorch, 0% CUDA)."""
from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Callable, Optional

from . import nzm_render
from .project import Segment, Word

ENV_ASR_ENGINE = "NZ_CAPTION_ASR"
ENV_ASR_TIMEOUT_S = "NZM_ASR_TIMEOUT_S"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
StatusCb = Optional[Callable[[str, float], None]]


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
    """Ưu tiên `explicit` > env `NZ_CAPTION_ASR` > mặc định `auto` (M5: ưu tiên `nzm`, vẫn giữ `=legacy`)."""
    want = (explicit or os.environ.get(ENV_ASR_ENGINE, "") or "auto").strip().lower()
    if want == "auto":
        return "nzm" if available() else "legacy"
    return "nzm" if want == "nzm" else "legacy"


def parse_report(data: dict) -> tuple[list[Segment], str, str, str]:
    """Chuyển JSON từ `nzm transcribe --json` sang `(segments, language, model, backend_used)`."""
    if not data.get("ok"):
        raise RuntimeError(str(data.get("error") or "nzm transcribe thất bại"))
    segments: list[Segment] = []
    for s in data.get("segments") or []:
        words = [
            Word(
                round(float(w["start"]), 3),
                round(float(w["end"]), 3),
                str(w["word"]).strip(),
                round(float(w.get("probability", 1.0)), 3),
            )
            for w in (s.get("words") or [])
            if str(w.get("word", "")).strip()
        ]
        txt = str(s.get("text", "")).strip()
        if not txt:
            continue
        segments.append(
            Segment(
                start=round(float(s["start"]), 3),
                end=round(float(s["end"]), 3),
                text=txt,
                words=words,
                avg_logprob=round(float(s.get("avg_logprob", 0.0)), 3),
                no_speech_prob=round(float(s.get("no_speech_prob", 0.0)), 3),
                compression_ratio=round(float(s.get("compression_ratio", 1.0)), 3),
            )
        )
    segments.sort(key=lambda seg: seg.start)
    return (
        segments,
        str(data.get("language") or "vi"),
        str(data.get("model") or "large-v3-turbo-q5"),
        str(data.get("backend_used") or "cpu"),
    )


def transcribe_nzm(
    audio_or_video: str | Path,
    language: str = "vi",
    model: Optional[str] = None,
    beam_size: int = 5,
    vad: bool = True,
    hotwords: str = "",
    device: str = "auto",
    cache_dir: Optional[str | Path] = None,
    status: StatusCb = None,
    should_stop: Optional[Callable[[], bool]] = None,
    cancelled_exc: type[BaseException] = RuntimeError,
) -> tuple[list[Segment], str, str, str]:
    """Chạy `nzm transcribe --json`, đẩy tiến trình JSONL từ stderr về `status`."""
    exe = nzm_render.find_nzm()
    if exe is None:
        raise RuntimeError("Không tìm thấy nzm.exe (kiểm tra env NZM_EXE hoặc dist/nzm.exe).")

    backend = device if device in ("auto", "cpu", "gpu") else "auto"
    cmd = [
        str(exe),
        "transcribe",
        str(Path(audio_or_video).resolve()),
        "--lang",
        language or "vi",
        "--model",
        model or "large-v3-turbo-q5",
        "--beam",
        str(max(1, int(beam_size))),
        "--backend",
        backend,
        "--vad" if vad else "--no-vad",
        "--json",
    ]
    if hotwords and hotwords.strip():
        cmd += ["--hotwords", hotwords.strip()]
    if cache_dir:
        cmd += ["--cache", str(Path(cache_dir).resolve())]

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
        raise cancelled_exc("Đã huỷ nhận dạng lời nói.")
    if timed_out.is_set():
        raise TimeoutError(f"nzm transcribe vượt quá thời gian chờ ({timeout_s:.0f}s).")
    try:
        data = json.loads(stdout)
    except Exception as exc:
        raise RuntimeError(f"nzm transcribe trả dữ liệu không hợp lệ (mã {rc}): {stdout[-300:]}") from exc
    if rc != 0 or not data.get("ok"):
        raise RuntimeError(f"nzm transcribe lỗi (mã {rc}): {data.get('error', 'không rõ lỗi')}")
    return parse_report(data)
