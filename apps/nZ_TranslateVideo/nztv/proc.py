"""Chạy tiến trình con có thể DỪNG giữa chừng (nút Dừng) và gom log về một chỗ."""
from __future__ import annotations

import subprocess
import threading
from typing import Callable, Optional

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
Log = Optional[Callable[[str], None]]


class Cancelled(RuntimeError):
    """Người dùng bấm Dừng."""

    def __init__(self, msg: str = "Đã dừng theo yêu cầu."):
        super().__init__(msg)


_lock = threading.Lock()
_event = threading.Event()
_procs: set[subprocess.Popen] = set()


def clean_env(**extra: str) -> dict:
    """Môi trường sạch cho Python dùng chung (bỏ biến trỏ nhầm sang venv khác), ép UTF-8."""
    import os

    e = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", **extra)
    for bad in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
        e.pop(bad, None)
    return e


def reset() -> None:
    _event.clear()


def is_cancelled() -> bool:
    return _event.is_set()


def check() -> None:
    """Gọi giữa các bước: nếu đã yêu cầu dừng thì ném Cancelled."""
    if _event.is_set():
        raise Cancelled()


def cancel() -> None:
    """Yêu cầu dừng: đặt cờ và kết thúc mọi tiến trình con đang chạy (cả cây tiến trình)."""
    _event.set()
    with _lock:
        procs = list(_procs)
    for p in procs:
        kill_tree(p)


def kill_tree(p: subprocess.Popen) -> None:
    if p.poll() is not None:
        return
    try:  # taskkill /T diệt cả tiến trình con (python worker → ffmpeg…)
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, creationflags=NO_WINDOW, timeout=15)
    except Exception:
        pass
    if p.poll() is None:
        try:
            p.kill()
        except Exception:
            pass


def stream(cmd: list[str], cwd: str | None = None, env: dict | None = None, log: Log = None,
           keep: int = 12, line_filter: Optional[Callable[[str], bool]] = None) -> tuple[int, list[str]]:
    """Chạy cmd, đẩy từng dòng ra log (nếu line_filter cho phép). Trả (mã thoát, vài dòng cuối).

    Nếu bị Dừng giữa chừng → ném Cancelled (thay vì báo lỗi chung chung).
    """
    check()
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                            creationflags=NO_WINDOW)
    with _lock:
        _procs.add(proc)
    tail: list[str] = []
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip()
            if not line:
                continue
            tail = (tail + [line])[-keep:]
            if log and (line_filter is None or line_filter(line)):
                log(line)
        rc = proc.wait()
    finally:
        with _lock:
            _procs.discard(proc)
        if proc.stdout:
            proc.stdout.close()
    if _event.is_set():
        raise Cancelled()
    return rc, tail


def run_bytes(cmd: list[str], cwd: str | None = None, env: dict | None = None,
              timeout: float = 30.0) -> tuple[int, bytes]:
    """Chạy cmd lấy stdout dạng bytes, có đăng ký vào `_procs` để nút Dừng diệt ngay lập tức."""
    check()
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    with _lock:
        _procs.add(p)
    try:
        out, _ = p.communicate(timeout=timeout)
        rc = p.returncode if p.returncode is not None else -1
    except subprocess.TimeoutExpired:
        kill_tree(p)
        try:
            p.communicate(timeout=5)
        except Exception:
            pass
        rc, out = -1, b""
    finally:
        with _lock:
            _procs.discard(p)
    if _event.is_set():
        raise Cancelled()
    return rc, out
