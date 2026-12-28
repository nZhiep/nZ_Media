"""Đường dẫn dùng chung của nZ VisionAI trong nZ_Media (độc lập, không hardcode ổ đĩa)."""
from __future__ import annotations

import os
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
APP_DIR = PKG_DIR.parent


def _fallback_roots() -> list[Path]:
    """Các gốc dự phòng từ biến môi trường NZ_FALLBACK_ROOTS (không hardcode ổ đĩa)."""
    return [Path(p) for p in os.environ.get("NZ_FALLBACK_ROOTS", "").split(os.pathsep) if p.strip()]


def nz_root() -> Path:
    env = os.environ.get("NZ_MEDIA_ROOT", "").strip()
    if env and Path(env).is_dir():
        return Path(env)
    # shared_code/nZ_VisionAI -> parents[1] = gốc nZ_Media
    cand = APP_DIR.parent.parent
    if any((cand / d).is_dir() for d in ("shared", "manager", "manifests", "apps")):
        return cand
    for c in _fallback_roots():
        if (c / "shared").is_dir() or (c / "models").is_dir():
            return c
    return APP_DIR


def models_root() -> Path:
    env = os.environ.get("NZ_AI_MODELS_DIR", "").strip()
    if env:
        p = Path(env)
        p.mkdir(parents=True, exist_ok=True)
        return p
    root = nz_root()
    for cand in (root / "models" / "vision_ai", root / "shared" / "ai_models"):
        if (cand / "qwen3-vl-4b").is_dir():
            return cand
    p = root / "models" / "vision_ai"
    p.mkdir(parents=True, exist_ok=True)
    return p


def engine_dir(flavor: str = "cuda") -> Path:
    return models_root() / "llama.cpp" / flavor


def qwen_dir() -> Path:
    return models_root() / "qwen3-vl-4b"


def state_file() -> Path:
    return models_root() / "vision_server.json"
