"""Đường dẫn hệ thống & dò tìm Python / nzm.exe portable cho nZ Media."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
PKG_DIR = Path(__file__).resolve().parent
MANAGER_DIR = PKG_DIR.parent
UI_DIR = PKG_DIR / "ui"

APPS_DIR = ROOT_DIR / "apps"
SHARED_DIR = ROOT_DIR / "shared"
SHARED_CODE_DIR = ROOT_DIR / "shared_code"
MANIFESTS_DIR = ROOT_DIR / "manifests"
MODELS_DIR = ROOT_DIR / "models"
AI_DIR = ROOT_DIR / "NZM-AI"
TOOLS_DIR = ROOT_DIR / "tools"
DIST_DIR = ROOT_DIR / "dist"
BIN_DIR = ROOT_DIR / "bin"
DATA_DIR = ROOT_DIR / "data"
EXAMPLES_DIR = ROOT_DIR / "examples"

SYSTEM_DATA_DIR = DATA_DIR / "_system"
LOGS_DIR = SYSTEM_DATA_DIR / "logs"
SETTINGS_FILE = SYSTEM_DATA_DIR / "settings.json"

RUNTIME_PACKS_FILE = ROOT_DIR / "runtime_packs.json"
SETUP_SCRIPT = ROOT_DIR / "setup_env.ps1"
ORT_DML_DIR = SHARED_DIR / "ort_dml"
TTS_DEPS_DIR = SHARED_DIR / "tts_deps"


def ensure_base_dirs() -> None:
    for d in (SYSTEM_DATA_DIR, LOGS_DIR, BIN_DIR, MODELS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def find_nzm_exe() -> Path | None:
    env_exe = os.environ.get("NZM_EXE", "").strip()
    if env_exe:
        p = Path(env_exe)
        if p.is_file():
            return p.resolve()
    for cand in (
        DIST_DIR / "nzm.exe",
        ROOT_DIR / "target" / "release" / "nzm.exe",
    ):
        if cand.is_file():
            return cand.resolve()
    which = shutil.which("nzm")
    return Path(which).resolve() if which else None


def app_dir_for(manifest: dict) -> Path:
    src = str(manifest.get("source_dir") or manifest["id"])
    if manifest.get("id") == "vision_ai" or manifest.get("service"):
        return SHARED_CODE_DIR / src
    return APPS_DIR / src


def candidate_pythons(app_dir: Path | None = None) -> list[tuple[str, Path]]:
    """Danh sách Python nội bộ nZ_Media theo thứ tự ưu tiên (ưu tiên môi trường 0% PyTorch)."""
    raw: list[tuple[str, Path]] = [
        ("nzm_venv", ROOT_DIR / ".venv" / "Scripts" / "python.exe"),
        ("nzm_shared", SHARED_DIR / "py312" / "Scripts" / "python.exe"),
    ]
    if app_dir is not None:
        raw.append(("app_venv", app_dir / ".venv" / "Scripts" / "python.exe"))
    if sys.executable:
        raw.append(("current", Path(sys.executable)))

    out: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for label, p in raw:
        try:
            if not p.is_file():
                continue
            key = str(p.resolve()).lower()
        except OSError:
            continue
        if key not in seen:
            seen.add(key)
            out.append((label, p.resolve()))
    return out


def find_zero_torch_python() -> Path | None:
    for label, p in candidate_pythons(app_dir=None):
        if label in ("nzm_venv", "nzm_shared", "current"):
            return p
    return None


def doc_files() -> dict[str, tuple[str, Path]]:
    return {
        "readme": ("README.md", ROOT_DIR / "README.md"),
        "guide": ("GUIDE.md", ROOT_DIR / "GUIDE.md"),
        "prod_design": ("PRODUCTION_DESIGN.md", ROOT_DIR / "PRODUCTION_DESIGN.md"),
        "roadmap_prod": ("ROADMAP_PRODUCTION.md", ROOT_DIR / "ROADMAP_PRODUCTION.md"),
        "ai_design": ("AI_ENGINE_DESIGN.md", ROOT_DIR / "AI_ENGINE_DESIGN.md"),
        "roadmap_ai": ("ROADMAP_AI_ENGINE.md", ROOT_DIR / "ROADMAP_AI_ENGINE.md"),
        "animation_design": ("ANIMATION_DESIGN.md", ROOT_DIR / "ANIMATION_DESIGN.md"),
        "contract": ("CONTRACT.md", ROOT_DIR / "CONTRACT.md"),
        "ops_guide": ("OPERATIONS_GUIDE.md", ROOT_DIR / "OPERATIONS_GUIDE.md"),
    }


def openable_folders() -> dict[str, Path]:
    return {
        "root": ROOT_DIR,
        "apps": APPS_DIR,
        "models": MODELS_DIR,
        "shared": SHARED_DIR,
        "ai_dir": AI_DIR,
        "tools": TOOLS_DIR,
        "examples": EXAMPLES_DIR,
        "logs": LOGS_DIR,
        "bin": BIN_DIR,
        "data": DATA_DIR,
    }
