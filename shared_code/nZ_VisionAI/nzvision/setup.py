"""Tải engine llama.cpp (CUDA / Vulkan) + model Qwen3-VL-4B GGUF (chính chủ Qwen) vào shared/ai_models — có resume & tiến trình."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional

from . import paths

LLAMA_TAG = "b13373"
LLAMA_BASE = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_TAG}"
ENGINE_ASSETS = {
    "cuda": [f"llama-{LLAMA_TAG}-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip"],
    "vulkan": [f"llama-{LLAMA_TAG}-bin-win-vulkan-x64.zip"],
}

HF_BASE = "https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/resolve/main"
MODEL_FILES = {
    "model": "Qwen3VL-4B-Instruct-Q4_K_M.gguf",       # ~2.5 GB
    "mmproj": "mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf",  # ~454 MB
}

ProgressCb = Optional[Callable[[str, float], None]]
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _download(url: str, dest: Path, label: str, progress: ProgressCb = None, retries: int = 3) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            have = part.stat().st_size if part.exists() else 0
            req = urllib.request.Request(url, headers={"User-Agent": "nZ-VisionAI"})
            if have:
                req.add_header("Range", f"bytes={have}-")
            with urllib.request.urlopen(req, timeout=60) as r:
                total = int(r.headers.get("Content-Length", "0") or 0) + (have if r.status == 206 else 0)
                mode = "ab" if (have and r.status == 206) else "wb"
                got = have if mode == "ab" else 0
                last_pct = -1
                with open(part, mode) as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        if progress and total:
                            pct = got / total
                            if int(pct * 100) != last_pct:
                                last_pct = int(pct * 100)
                                progress(f"Tải {label}: {got >> 20}/{total >> 20} MB", pct)
            part.replace(dest)
            return dest
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                wait = attempt * 2
                if progress:
                    progress(f"Lỗi mạng khi tải {label} (lần {attempt}/{retries}) — thử lại sau {wait}s...", 0.0)
                time.sleep(wait)
    raise RuntimeError(f"Tải {label} thất bại sau {retries} lần thử: {last_err}")


def model_paths() -> dict[str, Path]:
    return {k: paths.qwen_dir() / fn for k, fn in MODEL_FILES.items()}


def server_exe(flavor: str) -> Optional[Path]:
    d = paths.engine_dir(flavor)
    hits = list(d.rglob("llama-server.exe")) if d.is_dir() else []
    return hits[0] if hits else None


def status() -> dict:
    mp = model_paths()
    return {
        "models_root": str(paths.models_root()),
        "model_ready": all(p.is_file() for p in mp.values()),
        "model_files": {k: str(v) for k, v in mp.items()},
        "engine_cuda": str(server_exe("cuda") or ""),
        "engine_vulkan": str(server_exe("vulkan") or ""),
    }


def ensure_engine(flavor: str, progress: ProgressCb = None) -> Path:
    exe = server_exe(flavor)
    if exe:
        return exe
    d = paths.engine_dir(flavor)
    d.mkdir(parents=True, exist_ok=True)
    for asset in ENGINE_ASSETS[flavor]:
        z = d / asset
        if not z.is_file():
            _download(f"{LLAMA_BASE}/{asset}", z, f"engine {flavor} ({asset})", progress)
        with zipfile.ZipFile(z) as zf:
            zf.extractall(d)
        z.unlink(missing_ok=True)
    exe = server_exe(flavor)
    if not exe:
        raise RuntimeError(f"Không tìm thấy llama-server.exe sau khi giải nén engine {flavor}.")
    return exe


def ensure_models(progress: ProgressCb = None) -> dict[str, Path]:
    mp = model_paths()
    for key, p in mp.items():
        if not p.is_file():
            _download(f"{HF_BASE}/{MODEL_FILES[key]}", p, MODEL_FILES[key], progress)
    return mp


def install_all(progress: ProgressCb = None, flavors: tuple[str, ...] = ("cuda", "vulkan")) -> dict:
    for fl in flavors:
        try:
            ensure_engine(fl, progress)
        except Exception as exc:  # engine dự phòng lỗi không chặn cài đặt
            if progress:
                progress(f"Bỏ qua engine {fl}: {exc}", 0.0)
    ensure_models(progress)
    st = status()
    (paths.models_root() / "vision_install.json").write_text(json.dumps(st, ensure_ascii=False, indent=2), "utf-8")
    return st


def remove_all() -> None:
    shutil.rmtree(paths.qwen_dir(), ignore_errors=True)
    shutil.rmtree(paths.models_root() / "llama.cpp", ignore_errors=True)
