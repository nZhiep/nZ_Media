"""Đường dẫn dùng chung — chạy từ mã nguồn hoặc từ bản đã đóng gói (PyInstaller)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """Thư mục chứa assets/ (logo, icon)."""
    if FROZEN:
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def asset(name: str) -> str:
    return str(resource_dir() / "assets" / name)


def data_dir() -> Path:
    """Dữ liệu riêng của app (log, gói GPU): %LOCALAPPDATA%\\nZ_CaptionVideo."""
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    d = Path(base) / "nZ_CaptionVideo"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cuda_dir() -> Path:
    """Nơi đặt DLL CUDA của gói GPU tải trong app."""
    return data_dir() / "cuda"


def log_dir() -> Path:
    d = data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d
