"""Adapter gọi engine VieNeu-TTS ONNX DirectML/CPU (`tools/tts_dml.py`, 0% PyTorch).

Chế độ qua biến môi trường `NZ_TTS_BACKEND` (M5: mặc định `"auto"` — ưu tiên `nzm`, vẫn giữ `=legacy`):
  - auto   : ưu tiên `tts_dml.py --serve-stdio`; nếu thiếu/lỗi thì rơi về legacy kèm cảnh báo stderr.
  - nzm    : bắt buộc chạy qua sidecar `tts_dml.py --serve-stdio` (0% torch, giữ phiên).
  - legacy : dùng `vieneu` trong tiến trình hiện tại (rollback).

Biến môi trường tùy chọn:
  - NZ_TTS_MODE      : auto (mặc định) | dml | cpu-int8 | cpu-nano | nano-dml
  - NZ_TTS_POLISH    : 1 để bật hậu kỳ --polish qua nzm.exe
  - NZ_TTS_IDLE_S    : thời gian rảnh tự giải phóng model (mặc định 90)
  - NZ_TTS_TIMEOUT_S : thời gian chờ IPC mỗi yêu cầu (mặc định 180)
  - NZM_TTS_PYTHON   : đường dẫn python.exe không-torch
  - NZM_TTS_SCRIPT   : đường dẫn tools/tts_dml.py
"""
from __future__ import annotations

import atexit
from collections import deque
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
from typing import Any, Optional

ENV_BACKEND = "NZ_TTS_BACKEND"
ENV_MODE = "NZ_TTS_MODE"
ENV_POLISH = "NZ_TTS_POLISH"
ENV_IDLE_S = "NZ_TTS_IDLE_S"
ENV_TIMEOUT_S = "NZ_TTS_TIMEOUT_S"
ENV_PYTHON = "NZM_TTS_PYTHON"
ENV_SCRIPT = "NZM_TTS_SCRIPT"

VALID_BACKENDS = ("legacy", "nzm", "auto")
_MEDIA_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_SCRIPT = _MEDIA_ROOT / "tools" / "tts_dml.py"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

last_error: str = ""
last_is_domain_error: bool = False
last_meta: dict[str, Any] = {}
_warned: set[str] = set()
_proc_lock = threading.Lock()
_proc: Optional[subprocess.Popen[str]] = None
_proc_mode: Optional[str] = None
_proc_data_dir: Optional[str] = None
_stderr_tail: deque[str] = deque(maxlen=20)
_stderr_thread: Optional[threading.Thread] = None


def _warn(key: str, msg: str) -> None:
    if key not in _warned:
        _warned.add(key)
        print(f"[nzm_tts] {msg}", file=sys.stderr, flush=True)


def backend_mode() -> str:
    v = os.environ.get(ENV_BACKEND, "auto").strip().lower()
    return v if v in VALID_BACKENDS else "auto"


def tts_mode() -> str:
    return os.environ.get(ENV_MODE, "auto").strip().lower() or "auto"


def _timeout_seconds() -> float:
    try:
        return max(5.0, float(os.environ.get(ENV_TIMEOUT_S, "180")))
    except ValueError:
        return 180.0


def find_python() -> Optional[Path]:
    e = os.environ.get(ENV_PYTHON, "").strip()
    if e:
        p = Path(e)
        return p.resolve() if p.is_file() else None
    for cand in (
        _MEDIA_ROOT / ".venv" / "Scripts" / "python.exe",
        _MEDIA_ROOT / "shared" / "py312" / "Scripts" / "python.exe",
    ):
        if cand.is_file():
            return cand.resolve()
    return None


def find_script() -> Optional[Path]:
    e = os.environ.get(ENV_SCRIPT, "").strip()
    if e:
        p = Path(e)
        return p.resolve() if p.is_file() else None
    if _DEFAULT_SCRIPT.is_file():
        return _DEFAULT_SCRIPT.resolve()
    return None


def available() -> bool:
    return find_python() is not None and find_script() is not None


def active() -> bool:
    bm = backend_mode()
    if bm == "legacy":
        return False
    if bm == "nzm":
        return True
    return available()


def _polish_enabled() -> bool:
    return os.environ.get(ENV_POLISH, "").strip().lower() in ("1", "true", "yes", "on")


def _idle_seconds() -> float:
    try:
        return max(5.0, float(os.environ.get(ENV_IDLE_S, "90")))
    except ValueError:
        return 90.0


def _drain_stderr(stream: Any, buf: deque[str]) -> None:
    try:
        for raw in stream:
            line = raw.strip()
            if line:
                buf.append(line)
    except Exception:
        pass


def _ensure_worker(data_dir: Optional[Path] = None) -> subprocess.Popen[str]:
    global _proc, _proc_mode, _proc_data_dir, _stderr_thread
    mode = tts_mode()
    dd = str(data_dir) if data_dir else ""
    if _proc is not None and _proc.poll() is None and _proc_mode == mode and _proc_data_dir == dd:
        return _proc
    _shutdown_locked()
    py = find_python()
    script = find_script()
    if py is None or script is None:
        raise RuntimeError(
            f"Thiếu runtime không-PyTorch cho nzm_tts (python={py}, script={script}). "
            f"Kiểm tra NZM_TTS_PYTHON và {_DEFAULT_SCRIPT}."
        )
    cmd = [
        str(py), str(script),
        "--serve-stdio",
        "--mode", mode,
        "--idle-unload-s", str(_idle_seconds()),
    ]
    if dd:
        cmd.extend(["--data-dir", dd])
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    deps_dir = _MEDIA_ROOT / "shared" / "tts_deps"
    if deps_dir.is_dir() and not env.get("NZM_TTS_DEPS_DIR"):
        env["NZM_TTS_DEPS_DIR"] = str(deps_dir)
    _stderr_tail.clear()
    _proc = subprocess.Popen(
        cmd,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=_NO_WINDOW,
    )
    if _proc.stderr is not None:
        _stderr_thread = threading.Thread(
            target=_drain_stderr, args=(_proc.stderr, _stderr_tail), daemon=True
        )
        _stderr_thread.start()
    _proc_mode = mode
    _proc_data_dir = dd
    return _proc


def _readline_with_timeout(stream: Any, timeout_s: float) -> Optional[str]:
    q: queue.Queue[Any] = queue.Queue(maxsize=1)

    def _reader() -> None:
        try:
            q.put(("ok", stream.readline()))
        except Exception as exc:
            q.put(("err", exc))

    threading.Thread(target=_reader, daemon=True).start()
    try:
        kind, val = q.get(timeout=timeout_s)
    except queue.Empty:
        return None
    if kind == "err":
        raise val
    return val


def _request(payload: dict[str, Any], data_dir: Optional[Path] = None) -> dict[str, Any]:
    with _proc_lock:
        p = _ensure_worker(data_dir)
        assert p.stdin is not None and p.stdout is not None
        p.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        p.stdin.flush()
        timeout_s = _timeout_seconds()
        line = _readline_with_timeout(p.stdout, timeout_s)
        if line is None:
            detail = " | ".join(list(_stderr_tail)[-5:])
            _shutdown_locked()
            raise TimeoutError(f"Worker tts_dml.py quá thời gian chờ ({timeout_s:.0f}s). {detail}".strip())
        if not line:
            detail = " | ".join(list(_stderr_tail)[-5:])
            _shutdown_locked()
            raise RuntimeError(f"Worker tts_dml.py đã thoát bất ngờ. {detail}".strip())
        resp = json.loads(line)
        if not isinstance(resp, dict):
            raise RuntimeError("Phản hồi JSON từ tts_dml.py không hợp lệ.")
        return resp


def _shutdown_locked() -> None:
    global _proc, _proc_mode, _proc_data_dir, _stderr_thread
    if _proc is None:
        return
    p = _proc
    _proc = None
    _proc_mode = None
    _proc_data_dir = None
    try:
        if p.poll() is None and p.stdin is not None:
            p.stdin.write('{"op":"quit"}\n')
            p.stdin.flush()
            p.wait(timeout=3)
    except Exception:
        try:
            p.kill()
            p.wait(timeout=3)
        except Exception:
            pass
    for s in (p.stdin, p.stdout, p.stderr):
        if s is not None:
            try:
                s.close()
            except Exception:
                pass
    _stderr_thread = None


def shutdown() -> None:
    with _proc_lock:
        _shutdown_locked()


atexit.register(shutdown)


class _TtsSidecarError(RuntimeError):
    """Lỗi nghiệp vụ từ tts_dml.py (giọng không hợp lệ, văn bản rỗng, thiếu file mẫu...)."""


def _synthesize_to_ext(
    ext: str,
    text: str,
    voice_id: str,
    tone: str = "goc",
    speed: float = 1.0,
    trim: bool = True,
    *,
    polish: Optional[bool] = None,
    ref_audio: Optional[str] = None,
    data_dir: Optional[Path] = None,
    pronunciations: Optional[dict[str, str]] = None,
) -> Optional[bytes]:
    global last_error, last_is_domain_error, last_meta
    use_polish = _polish_enabled() if polish is None else bool(polish)
    clean_ext = ext.lstrip(".").lower() or "mp3"
    try:
        with tempfile.TemporaryDirectory(prefix="nzm_vi_tts_") as tmp:
            out_file = Path(tmp) / f"out.{clean_ext}"
            req: dict[str, Any] = {
                "op": "synth",
                "text": text,
                "voice": voice_id,
                "tone": tone,
                "speed": float(speed),
                "trim": bool(trim),
                "polish": use_polish,
                "out": str(out_file),
            }
            if ref_audio:
                req["ref_audio"] = str(ref_audio)
            if pronunciations:
                req["pronunciations"] = dict(pronunciations)
            resp = _request(req, data_dir=data_dir)
            if not resp.get("ok"):
                raise _TtsSidecarError(resp.get("error") or "tts_dml.py báo lỗi không rõ.")
            data = out_file.read_bytes()
            last_error = ""
            last_is_domain_error = False
            last_meta = resp
            return data
    except _TtsSidecarError as e:
        last_error = str(e)
        last_is_domain_error = True
        raise ValueError(last_error) from e
    except Exception as e:
        last_error = str(e)
        last_is_domain_error = False
        if backend_mode() == "nzm":
            raise
        _warn("fallback", f"tts_dml.py lỗi ({e}) — tự rơi về backend legacy")
        return None


def synthesize_mp3(
    text: str,
    voice_id: str,
    tone: str = "goc",
    speed: float = 1.0,
    trim: bool = True,
    *,
    polish: Optional[bool] = None,
    ref_audio: Optional[str] = None,
    data_dir: Optional[Path] = None,
    pronunciations: Optional[dict[str, str]] = None,
) -> Optional[bytes]:
    """Tổng hợp 1 đoạn sang MP3 qua `tts_dml.py --serve-stdio`. Trả None nếu auto mode cần fallback."""
    return _synthesize_to_ext(
        "mp3",
        text,
        voice_id,
        tone=tone,
        speed=speed,
        trim=trim,
        polish=polish,
        ref_audio=ref_audio,
        data_dir=data_dir,
        pronunciations=pronunciations,
    )


def synthesize_wav(
    text: str,
    voice_id: str,
    tone: str = "goc",
    speed: float = 1.0,
    trim: bool = True,
    *,
    polish: Optional[bool] = None,
    ref_audio: Optional[str] = None,
    data_dir: Optional[Path] = None,
    pronunciations: Optional[dict[str, str]] = None,
) -> Optional[bytes]:
    """Tổng hợp 1 đoạn trực tiếp sang WAV PCM16 qua `tts_dml.py --serve-stdio` (không cần FFmpeg)."""
    return _synthesize_to_ext(
        "wav",
        text,
        voice_id,
        tone=tone,
        speed=speed,
        trim=trim,
        polish=polish,
        ref_audio=ref_audio,
        data_dir=data_dir,
        pronunciations=pronunciations,
    )


def synthesize_batch_mp3(
    texts: list[str],
    voice_id: str,
    tone: str = "goc",
    speed: float = 1.0,
    trim: bool = True,
    *,
    polish: Optional[bool] = None,
    ref_audio: Optional[str] = None,
    data_dir: Optional[Path] = None,
) -> Optional[list[bytes]]:
    """Tổng hợp nhiều đoạn tái sử dụng 1 phiên `tts_dml.py --serve-stdio`."""
    if not texts:
        return []
    out: list[bytes] = []
    for t in texts:
        data = synthesize_mp3(
            t, voice_id, tone=tone, speed=speed, trim=trim,
            polish=polish, ref_audio=ref_audio, data_dir=data_dir,
        )
        if data is None:
            return None
        out.append(data)
    return out


def list_voices(data_dir: Optional[Path] = None) -> dict[str, Any]:
    return _request({"op": "list_voices"}, data_dir=data_dir)
