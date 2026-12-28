"""Thiết bị và cấu hình mặc định.

GPU mục tiêu: RTX 4060 / 5060 (8GB VRAM). Trên GPU dùng large-v3 với int8_float16
(~3GB VRAM). Trên CPU (máy dev) dùng model nhỏ hơn để thử cho nhanh.
"""
from __future__ import annotations

import glob
import os
import site
import sys
from dataclasses import dataclass

APP_NAME = "nZ_CaptionVideo"
APP_VERSION = "1.0.0"

_dll_loaded = False


def load_cuda_dlls() -> list[str]:
    """Nạp DLL CUDA (cuBLAS/cuDNN) cài qua pip (gói nvidia-*). Trả về các thư mục đã thêm."""
    global _dll_loaded
    added: list[str] = []
    if _dll_loaded or sys.platform != "win32":
        return added
    _dll_loaded = True
    roots: list[str] = []
    try:
        roots += list(site.getsitepackages())
        roots.append(site.getusersitepackages())
    except Exception:       # bản đóng gói không có site-packages
        pass
    dirs = [d for root in roots for d in glob.glob(os.path.join(root, "nvidia", "*", "bin"))]
    from .paths import cuda_dir
    if cuda_dir().is_dir():           # gói GPU tải trong app
        dirs.insert(0, str(cuda_dir()))
    for bindir in dirs:
        try:
            os.add_dll_directory(bindir)
            os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "")
            added.append(bindir)
        except OSError:
            pass
    return added


def cublas_available() -> bool:
    """Có tìm thấy cuBLAS 12 (bắt buộc cho nhận dạng trên GPU) không."""
    load_cuda_dlls()
    import ctypes

    try:
        ctypes.WinDLL("cublas64_12.dll")
        return True
    except OSError:
        return False


def cuda_ready() -> bool:
    """GPU dùng được cho nhận dạng: có card + có đủ thư viện CUDA."""
    return cuda_device_count() > 0 and cublas_available()


def cuda_device_count() -> int:
    load_cuda_dlls()
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count()
    except Exception:
        return 0


@dataclass
class DeviceChoice:
    device: str          # "cuda" | "cpu"
    compute_type: str    # int8_float16 | int8 ...
    model: str


DEFAULT_GPU_MODEL = "large-v3"
DEFAULT_CPU_MODEL = "small"


def choose_device(device: str = "auto", model: str | None = None,
                  compute_type: str | None = None) -> DeviceChoice:
    if device == "auto":
        device = "cuda" if cuda_ready() else "cpu"
    if device == "cuda":
        load_cuda_dlls()
        return DeviceChoice("cuda", compute_type or "int8_float16", model or DEFAULT_GPU_MODEL)
    return DeviceChoice("cpu", compute_type or "int8", model or DEFAULT_CPU_MODEL)


def cpu_threads() -> int:
    return max(1, (os.cpu_count() or 4))
