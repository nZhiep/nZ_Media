"""Gói tăng tốc GPU (NVIDIA) — tải trong app, một lần.

Nhận dạng (ctranslate2) cần cuBLAS 12 + cuDNN 9. Hai thư viện này nặng ~1,2GB nên không nhét vào
file cài: máy có card NVIDIA mới tải, từ PyPI (gói chính thức của NVIDIA), kiểm tra SHA-256,
rồi chỉ giải nén các DLL vào %LOCALAPPDATA%\\nZ_CaptionVideo\\cuda.

cuDNN phải khớp bản lõi cudnn64_9.dll đi kèm ctranslate2 4.9.2 (9.10.2.21).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from typing import Callable, Optional

from .paths import cuda_dir

PACKAGES = [
    {
        "name": "cuBLAS 12.9",
        "file": "nvidia_cublas_cu12-12.9.2.10-py3-none-win_amd64.whl",
        "url": "https://files.pythonhosted.org/packages/20/e2/fc9a0e985249d873150276d5afb02e39a66817fedbf1a385724393e505ed/nvidia_cublas_cu12-12.9.2.10-py3-none-win_amd64.whl",
        "sha256": "623f43027d40d44ceadf0043f002bd25cf353e8f13ce90b9a87057019f560661",
        "size": 553162896,
    },
    {
        "name": "cuDNN 9.10",
        "file": "nvidia_cudnn_cu12-9.10.2.21-py3-none-win_amd64.whl",
        "url": "https://files.pythonhosted.org/packages/3d/90/0bd6e586701b3a890fd38aa71c387dab4883d619d6e5ad912ccbd05bfd67/nvidia_cudnn_cu12-9.10.2.21-py3-none-win_amd64.whl",
        "sha256": "c6288de7d63e6cf62988f0923f96dc339cea362decb1bf5b3141883392a7d65e",
        "size": 692992268,
    },
]
TOTAL_SIZE = sum(p["size"] for p in PACKAGES)
MARKER = "pack.json"

ProgressCb = Optional[Callable[[str, float], None]]


class Cancelled(Exception):
    pass


def has_nvidia() -> bool:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return False
    try:
        r = subprocess.run([exe, "-L"], capture_output=True, text=True, timeout=10,
                           creationflags=0x08000000 if os.name == "nt" else 0)
        return r.returncode == 0 and "GPU" in r.stdout
    except Exception:
        return False


def gpu_name() -> str:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return ""
    try:
        r = subprocess.run([exe, "--query-gpu=name", "--format=csv,noheader"], capture_output=True,
                           text=True, timeout=10, creationflags=0x08000000 if os.name == "nt" else 0)
        return r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else ""
    except Exception:
        return ""


def installed() -> bool:
    d = cuda_dir()
    return (d / MARKER).is_file() and (d / "cublas64_12.dll").is_file()


def needed() -> bool:
    return has_nvidia() and not installed()


def remove() -> None:
    shutil.rmtree(cuda_dir(), ignore_errors=True)


def _download(pkg: dict, dest: str, progress: ProgressCb, done_before: int,
              should_stop: Callable[[], bool] | None) -> None:
    h = hashlib.sha256()
    req = urllib.request.Request(pkg["url"], headers={"User-Agent": "nZ_CaptionVideo"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        got = 0
        while True:
            if should_stop and should_stop():
                raise Cancelled()
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            got += len(chunk)
            if progress:
                progress(f"Tải {pkg['name']} ({got >> 20} / {pkg['size'] >> 20} MB)",
                         (done_before + got) / TOTAL_SIZE)
    if h.hexdigest() != pkg["sha256"]:
        raise IOError(f"File {pkg['file']} tải về bị hỏng (sai SHA-256). Hãy thử lại.")


def install(progress: ProgressCb = None, should_stop: Callable[[], bool] | None = None) -> None:
    target = cuda_dir()
    tmp_target = target.with_name("cuda_new")
    shutil.rmtree(tmp_target, ignore_errors=True)
    tmp_target.mkdir(parents=True)
    done = 0
    try:
        with tempfile.TemporaryDirectory(prefix="nzcap_gpu_") as tmp:
            for pkg in PACKAGES:
                whl = os.path.join(tmp, pkg["file"])
                _download(pkg, whl, progress, done, should_stop)
                done += pkg["size"]
                if progress:
                    progress(f"Giải nén {pkg['name']}", done / TOTAL_SIZE)
                with zipfile.ZipFile(whl) as z:
                    for m in z.infolist():
                        n = m.filename.replace("\\", "/")
                        if n.startswith("nvidia/") and "/bin/" in n and n.lower().endswith(".dll"):
                            with z.open(m) as src, open(tmp_target / os.path.basename(n), "wb") as dst:
                                shutil.copyfileobj(src, dst, 1 << 20)
                os.remove(whl)
        (tmp_target / MARKER).write_text(json.dumps({"packages": [p["file"] for p in PACKAGES]}), "utf-8")
        shutil.rmtree(target, ignore_errors=True)
        tmp_target.rename(target)
    except BaseException:
        shutil.rmtree(tmp_target, ignore_errors=True)
        raise
    # cho lần nạp sau tìm thấy DLL mới
    from . import config
    config._dll_loaded = False
    config.load_cuda_dlls()
