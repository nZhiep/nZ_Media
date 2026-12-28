"""Đọc manifest các app trong nZ_Media và dò môi trường Python phù hợp nhất."""
from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import paths

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PREFERRED_ORDER = (
    "caption_video",
    "comic_video_editor",
    "translate_video",
    "vi_tts",
    "video_downloader",
    "vision_ai",
)

_PROBE_LOCK = threading.RLock()
_PROBE_CACHE: dict[str, tuple[float, dict[str, bool]]] = {}
_PROBE_TTL_S = 30.0


def invalidate_probe_cache() -> None:
    with _PROBE_LOCK:
        _PROBE_CACHE.clear()


def load_manifests() -> dict[str, dict[str, Any]]:
    raw: dict[str, dict[str, Any]] = {}
    if not paths.MANIFESTS_DIR.is_dir():
        return raw
    for f in sorted(paths.MANIFESTS_DIR.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if isinstance(data, dict) and data.get("id"):
            raw[str(data["id"])] = data

    ordered: dict[str, dict[str, Any]] = {}
    for k in _PREFERRED_ORDER:
        if k in raw:
            ordered[k] = raw[k]
    for k in sorted(raw.keys()):
        if k not in ordered:
            ordered[k] = raw[k]
    return ordered


def get_manifest(app_id: str) -> dict[str, Any] | None:
    return load_manifests().get(app_id)


def resolve_icon_path(manifest: dict[str, Any]) -> Path | None:
    rel = str(manifest.get("icon") or "").strip()
    if not rel:
        return None
    app_dir = paths.app_dir_for(manifest)
    p = (app_dir / rel).resolve()
    try:
        if not p.is_relative_to(app_dir.resolve()):
            return None
    except ValueError:
        return None
    return p if p.is_file() else None


def probe_python_modules(py_exe: Path, modules: list[str]) -> dict[str, bool]:
    if not modules:
        return {}
    mods = sorted({m.strip() for m in modules if m.strip()})
    cache_key = f"{str(py_exe.resolve()).lower()}|{'|'.join(mods)}"
    now = time.monotonic()
    with _PROBE_LOCK:
        hit = _PROBE_CACHE.get(cache_key)
        if hit and (now - hit[0]) < _PROBE_TTL_S:
            return dict(hit[1])

    code = (
        "import importlib.util as u, json, sys; "
        "mods = sys.argv[1:]; "
        "print(json.dumps({m: bool(u.find_spec(m)) for m in mods}))"
    )
    res: dict[str, bool] = {m: False for m in mods}
    try:
        r = subprocess.run(
            [str(py_exe), "-c", code, *mods],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=_NO_WINDOW,
        )
        if r.returncode == 0:
            parsed = json.loads((r.stdout or "").strip() or "{}")
            if isinstance(parsed, dict):
                res = {m: bool(parsed.get(m, False)) for m in mods}
    except Exception:
        pass

    with _PROBE_LOCK:
        _PROBE_CACHE[cache_key] = (now, dict(res))
    return res


def select_python_for_app(manifest: dict[str, Any], app_dir: Path | None = None) -> dict[str, Any]:
    """Chọn Python có độ phủ module cao nhất (ưu tiên môi trường 0% PyTorch khi hòa điểm)."""
    ad = app_dir or paths.app_dir_for(manifest)
    req_mods = [str(m) for m in (manifest.get("probe_imports") or [])]
    cands = paths.candidate_pythons(app_dir=ad)
    if not cands:
        return {
            "python": None,
            "source": "missing",
            "ready": False,
            "missing": req_mods,
            "checked": {m: False for m in req_mods},
            "is_zero_torch": False,
        }

    if not req_mods:
        label, py = cands[0]
        return {
            "python": str(py),
            "source": label,
            "ready": True,
            "missing": [],
            "checked": {},
            "is_zero_torch": label != "app_venv",
        }

    best: dict[str, Any] | None = None
    best_rank = (-1, -1)
    for label, py in cands:
        checked = probe_python_modules(py, req_mods)
        have_count = sum(1 for v in checked.values() if v)
        is_zero = label in ("nzm_venv", "nzm_shared")
        # Ưu tiên tuyệt đối: có đủ module -> môi trường zero-torch -> thứ tự danh sách
        rank = (have_count, 1 if is_zero else 0)
        if rank > best_rank:
            best_rank = rank
            missing = [m for m in req_mods if not checked.get(m, False)]
            best = {
                "python": str(py),
                "source": label,
                "ready": len(missing) == 0,
                "missing": missing,
                "checked": checked,
                "is_zero_torch": is_zero,
            }
            if len(missing) == 0 and is_zero:
                break
    assert best is not None
    return best
