"""Khởi chạy, theo dõi và tắt an toàn các ứng dụng GUI trong nZ_Media."""
from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import catalog, paths, state

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_LOCK = threading.RLock()
_RUNNING: dict[str, dict[str, Any]] = {}


def _prune_locked() -> None:
    dead = []
    for app_id, info in _RUNNING.items():
        p = info.get("proc")
        if p is None or p.poll() is not None:
            dead.append(app_id)
    for app_id in dead:
        _RUNNING.pop(app_id, None)


def running_map() -> dict[str, dict[str, Any]]:
    with _LOCK:
        _prune_locked()
        return {
            app_id: {
                "pid": info["pid"],
                "started_at": info["started_at"],
                "python": info["python"],
            }
            for app_id, info in _RUNNING.items()
        }


def launch_app(app_id: str) -> dict[str, Any]:
    man = catalog.get_manifest(app_id)
    if not man:
        raise ValueError(f"Không tìm thấy ứng dụng `{app_id}`.")
    ad = paths.app_dir_for(man)
    launch = man.get("launch") or {}
    entry = ad / str(launch.get("entry") or "app.py")
    if not entry.is_file():
        raise FileNotFoundError(f"Không tìm thấy điểm khởi chạy {entry}")

    with _LOCK:
        _prune_locked()
        if app_id in _RUNNING:
            return {
                "ok": True,
                "already_running": True,
                "pid": _RUNNING[app_id]["pid"],
                "python": _RUNNING[app_id]["python"],
            }

    sel = catalog.select_python_for_app(man, ad)
    py_str = sel.get("python")
    if not py_str:
        raise RuntimeError(
            "Không tìm thấy Python khả dụng. Mở tab 'Môi trường & Gói' để chạy cài đặt Zero-CUDA."
        )
    if "PySide6" in (man.get("probe_imports") or []) and not sel.get("checked", {}).get("PySide6", False):
        raise RuntimeError(
            f"{man['name']} cần PySide6 nhưng môi trường hiện tại chưa có. "
            "Mở tab 'Môi trường & Gói' → 'Cài môi trường Zero-CUDA'."
        )

    env = state.build_ai_env(app_id)
    for k, v in (launch.get("env") or {}).items():
        env.setdefault(str(k), str(v))

    paths.ensure_base_dirs()
    log_path = paths.LOGS_DIR / f"launch-{app_id}.log"
    log_fh = open(log_path, "a", encoding="utf-8", buffering=1)
    log_fh.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} | {py_str} {entry.name} =====\n")

    proc = subprocess.Popen(
        [py_str, str(entry)],
        cwd=str(ad),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log_fh,
        stderr=log_fh,
        creationflags=_NO_WINDOW,
    )
    # Chờ ngắn để bắt lỗi import ngay lúc khởi động
    time.sleep(0.6)
    rc = proc.poll()
    if rc is not None:
        log_fh.close()
        tail = read_launch_log(app_id, lines=20)
        if rc != 0:
            raise RuntimeError(f"{man['name']} thoát ngay (mã {rc}).\n{tail}")
        return {"ok": True, "pid": proc.pid, "python": py_str, "log_file": str(log_path), "exited_ok": True}

    with _LOCK:
        _RUNNING[app_id] = {
            "proc": proc,
            "pid": proc.pid,
            "started_at": time.strftime("%H:%M:%S"),
            "python": py_str,
            "log_fh": log_fh,
        }
    return {"ok": True, "pid": proc.pid, "python": py_str, "log_file": str(log_path)}


def stop_app(app_id: str) -> dict[str, Any]:
    with _LOCK:
        _prune_locked()
        info = _RUNNING.pop(app_id, None)
    if not info:
        return {"ok": True, "stopped": False}
    proc = info["proc"]
    pid = info["pid"]
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=_NO_WINDOW,
            )
        else:
            proc.terminate()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    fh = info.get("log_fh")
    if fh is not None:
        try:
            fh.close()
        except Exception:
            pass
    return {"ok": True, "stopped": True, "pid": pid}


def read_launch_log(app_id: str, lines: int = 80) -> str:
    log_path = paths.LOGS_DIR / f"launch-{app_id}.log"
    if not log_path.is_file():
        return "Chưa có nhật ký khởi chạy nào."
    try:
        all_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(all_lines[-max(1, min(lines, 500)):])
    except Exception as exc:
        return f"Không đọc được log: {exc}"
