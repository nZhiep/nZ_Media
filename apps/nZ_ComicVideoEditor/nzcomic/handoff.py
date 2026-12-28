"""Wrapper tương thích ngược trỏ về `shared_code/nz_media_sdk/handoff.py`."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def _ensure_sdk_path() -> None:
    cands = [Path(__file__).resolve().parents[i] / "shared_code" for i in range(1, len(Path(__file__).resolve().parents))]
    for var in ("NZ_MEDIA_ROOT", "NZ_SYSTEM_ROOT"):
        val = os.environ.get(var, "").strip()
        if val:
            cands.append(Path(val) / "shared_code")
    for sc in cands:
        if (sc / "nz_media_sdk" / "handoff.py").is_file():
            s = str(sc)
            if s not in sys.path:
                sys.path.insert(0, s)
            return


_ensure_sdk_path()

from nz_media_sdk.handoff import (  # noqa: E402, F401
    APP_META,
    _DETACHED,
    _NO_WINDOW,
    _cleanup_old_handoffs,
    _fallback_roots,
    _pick_pythonw,
    detect_system_root,
    handoff_dir,
    is_app_available,
    launch_handoff,
    locate_app,
    parse_handoff_from_argv,
    read_handoff,
    write_handoff,
)

__all__ = [
    "APP_META",
    "detect_system_root",
    "handoff_dir",
    "is_app_available",
    "launch_handoff",
    "locate_app",
    "parse_handoff_from_argv",
    "read_handoff",
    "write_handoff",
]
