"""Cấu hình thiết bị (GPU CUDA / CPU) và đường dẫn dữ liệu bền vững trong hệ sinh thái nZ System."""
from __future__ import annotations

import glob
import os
import site
import sys
from dataclasses import dataclass
from pathlib import Path

from . import APP_NAME

_dll_loaded = False

FROZEN = bool(getattr(sys, "frozen", False))
PACKAGE_DIR = Path(__file__).resolve().parent
APP_ROOT = PACKAGE_DIR.parent

DEFAULT_SAMPLE_DIR = Path.home() / "Videos"


def app_root_dir() -> Path:
    if FROZEN:
        return Path(sys.executable).resolve().parent
    return APP_ROOT


def _safe_dir(primary: Path, fallback: Path) -> Path:
    """Tránh lỗi WinError 448 (untrusted mount point) khi đi qua NTFS junction trên Windows 11."""
    try:
        real_p = Path(os.path.realpath(str(primary)))
        real_p.mkdir(parents=True, exist_ok=True)
        return real_p
    except OSError:
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def data_root_dir() -> Path:
    """Ưu tiên biến môi trường NZCOMIC_DATA_DIR hoặc thư mục dữ liệu nội bộ nZ_Media."""
    env_dir = os.environ.get("NZCOMIC_DATA_DIR", "").strip()
    if env_dir:
        p = Path(env_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p
    appdata = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "nZ_ComicVideoEditor" / "data"
    local_data = app_root_dir() / "data"
    in_suite = os.environ.get("NZCOMIC_IN_NZMEDIA") == "1" or os.environ.get("NZCOMIC_IN_NZSYSTEM") == "1"
    if local_data.exists() or in_suite:
        return _safe_dir(local_data, appdata)
    appdata.mkdir(parents=True, exist_ok=True)
    return appdata


def cache_root_dir() -> Path:
    env_cache = os.environ.get("NZCOMIC_CACHE_DIR", "").strip()
    if env_cache:
        p = Path(env_cache)
        p.mkdir(parents=True, exist_ok=True)
        return p
    appdata = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "nZ_ComicVideoEditor" / "cache"
    local_cache = app_root_dir() / "cache"
    in_suite = os.environ.get("NZCOMIC_IN_NZMEDIA") == "1" or os.environ.get("NZCOMIC_IN_NZSYSTEM") == "1"
    if local_cache.exists() or in_suite:
        return _safe_dir(local_cache, appdata)
    return _safe_dir(data_root_dir().parent / "cache", appdata)


def output_root_dir() -> Path:
    local_out = app_root_dir() / "output"
    in_suite = os.environ.get("NZCOMIC_IN_NZMEDIA") == "1" or os.environ.get("NZCOMIC_IN_NZSYSTEM") == "1"
    if local_out.exists() or in_suite:
        local_out.mkdir(parents=True, exist_ok=True)
        return local_out
    p = Path.home() / "Videos" / APP_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def load_cuda_dlls() -> list[str]:
    """Nạp DLL CUDA (cuBLAS / cuDNN) từ gói dùng chung shared/py312 của nZ System."""
    global _dll_loaded
    added: list[str] = []
    if _dll_loaded or sys.platform != "win32":
        return added
    _dll_loaded = True
    roots: list[str] = []
    try:
        roots += list(site.getsitepackages())
        roots.append(site.getusersitepackages())
    except Exception:
        pass
    dirs = [d for root in roots for d in glob.glob(os.path.join(root, "nvidia", "*", "bin"))]
    # Hỗ trợ thêm gói CUDA tải riêng của nZ_CaptionVideo nếu có
    cap_cuda = Path(os.environ.get("LOCALAPPDATA", "")) / "nZ_CaptionVideo" / "cuda"
    if cap_cuda.is_dir():
        dirs.insert(0, str(cap_cuda))
    for bindir in dirs:
        if os.path.isdir(bindir):
            try:
                os.add_dll_directory(bindir)
                os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "")
                added.append(bindir)
            except OSError:
                pass
    return added


def cublas_available() -> bool:
    load_cuda_dlls()
    if sys.platform != "win32":
        return True
    import ctypes

    try:
        ctypes.WinDLL("cublas64_12.dll")
        return True
    except OSError:
        return False


def cuda_device_count() -> int:
    load_cuda_dlls()
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count()
    except Exception:
        return 0


def cuda_ready() -> bool:
    return cuda_device_count() > 0 and cublas_available()


@dataclass
class DeviceChoice:
    device: str
    compute_type: str
    model: str


def choose_whisper_device(
    device: str = "auto",
    model: str | None = None,
    compute_type: str | None = None,
) -> DeviceChoice:
    if device == "auto":
        device = "cuda" if cuda_ready() else "cpu"
    if device == "cuda":
        load_cuda_dlls()
        return DeviceChoice("cuda", compute_type or "int8_float16", model or "small")
    return DeviceChoice("cpu", compute_type or "int8", model or "small")


def cpu_threads() -> int:
    return max(2, (os.cpu_count() or 4))
