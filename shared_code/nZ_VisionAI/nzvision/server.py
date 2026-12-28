"""Quản lý tiến trình llama-server dùng chung: tự bật khi có app gọi, tự tắt giải phóng VRAM khi rảnh."""
from __future__ import annotations

import json
import os
import socket
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Optional

from . import paths, setup

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

DEFAULT_IDLE_SEC = 90
CTX_SIZE = 8192


def _read_state() -> dict:
    f = paths.state_file()
    if f.is_file():
        try:
            return json.loads(f.read_text("utf-8"))
        except Exception:
            pass
    return {}


def _write_state(st: dict) -> None:
    paths.state_file().write_text(json.dumps(st, ensure_ascii=False, indent=2), "utf-8")


def touch() -> None:
    st = _read_state()
    if st:
        st["last_used"] = time.time()
        _write_state(st)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                           creationflags=_NO_WINDOW, timeout=5)
        return str(pid) in r.stdout
    except Exception:
        return False


def _healthy(port: int, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=timeout) as r:
            return r.status == 200 and b"ok" in r.read().lower()
    except Exception:
        return False


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def running_port() -> Optional[int]:
    st = _read_state()
    port = int(st.get("port", 0) or 0)
    if port and _pid_alive(int(st.get("pid", 0) or 0)) and _healthy(port):
        return port
    return None


def _launch(flavor: str, port: int) -> subprocess.Popen:
    exe = setup.server_exe(flavor)
    if not exe:
        raise RuntimeError(f"Chưa có engine {flavor}.")
    mp = setup.model_paths()
    log = paths.models_root() / f"llama_server_{flavor}.log"
    cmd = [
        str(exe), "-m", str(mp["model"]), "--mmproj", str(mp["mmproj"]),
        "--host", "127.0.0.1", "--port", str(port),
        "-ngl", "99", "-c", str(CTX_SIZE), "--no-webui", "-fa", "auto",
        "--image-max-tokens", "768",
    ]
    return subprocess.Popen(cmd, cwd=str(exe.parent), stdout=open(log, "wb"), stderr=subprocess.STDOUT,
                            creationflags=_NO_WINDOW | _DETACHED, close_fds=True)


def ensure_server(timeout_sec: float = 120.0, idle_sec: int = DEFAULT_IDLE_SEC, status_cb=None) -> int:
    """Trả về cổng của llama-server đang chạy (tự bật nếu chưa có). Ưu tiên CUDA, lỗi thì Vulkan."""
    port = running_port()
    if port:
        touch()
        return port
    if not setup.status()["model_ready"]:
        raise RuntimeError("Chưa tải model Qwen3-VL-4B. Hãy chạy: nz-vision install")

    last_err = ""
    # Máy không có NVIDIA (vd AMD RX 580) thử Vulkan trước để khỏi chờ engine CUDA lỗi.
    for flavor in (("cuda", "vulkan") if shutil.which("nvidia-smi") else ("vulkan", "cuda")):
        if not setup.server_exe(flavor):
            continue
        port = _free_port()
        if status_cb:
            status_cb(f"Đang nạp Qwen3-VL-4B lên GPU ({flavor.upper()})...")
        proc = _launch(flavor, port)
        t0 = time.time()
        while time.time() - t0 < timeout_sec:
            if proc.poll() is not None:
                last_err = f"engine {flavor} thoát mã {proc.returncode}"
                break
            if _healthy(port):
                _write_state({"pid": proc.pid, "port": port, "flavor": flavor,
                              "started": time.time(), "last_used": time.time(), "idle_sec": idle_sec})
                _spawn_idle_watchdog()
                return port
            time.sleep(0.5)
        else:
            last_err = f"engine {flavor} quá thời gian khởi động"
            proc.kill()
    raise RuntimeError(f"Không khởi động được Qwen3-VL-4B ({last_err}). Xem log trong {paths.models_root()}")


def stop_server() -> bool:
    st = _read_state()
    pid = int(st.get("pid", 0) or 0)
    if pid and _pid_alive(pid):
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, creationflags=_NO_WINDOW)
    paths.state_file().unlink(missing_ok=True)
    return bool(pid)


def _spawn_idle_watchdog() -> None:
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pyw if pyw.is_file() else sys.executable)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(paths.APP_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    subprocess.Popen([exe, "-m", "nzvision.server", "watchdog"], cwd=str(paths.APP_DIR), env=env,
                     creationflags=_NO_WINDOW | _DETACHED, close_fds=True)


def watchdog_loop() -> None:
    """Tự tắt llama-server sau idle_sec giây không có app nào gọi → trả lại 100% VRAM."""
    while True:
        time.sleep(10)
        st = _read_state()
        pid = int(st.get("pid", 0) or 0)
        if not pid or not _pid_alive(pid):
            return
        if time.time() - float(st.get("last_used", 0)) > float(st.get("idle_sec", DEFAULT_IDLE_SEC)):
            stop_server()
            return


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "watchdog":
        watchdog_loop()
