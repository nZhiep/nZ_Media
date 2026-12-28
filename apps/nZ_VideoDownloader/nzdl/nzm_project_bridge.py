"""Cầu nối `nZ_VideoDownloader` ↔ gói dự án thống nhất `*.nzmproject/`."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def _ensure_sdk_on_path() -> None:
    here = Path(__file__).resolve()
    candidates: list[Path] = []
    for parent in here.parents:
        sc = parent / "shared_code"
        if (sc / "nz_media_sdk").is_dir():
            candidates.append(sc)
            break
    for env_key in ("NZ_MEDIA_ROOT", "NZ_SYSTEM_ROOT"):
        val = os.environ.get(env_key, "").strip()
        if val:
            sc = Path(val) / "shared_code"
            if (sc / "nz_media_sdk").is_dir():
                candidates.append(sc)
    for sc in candidates:
        s = str(sc)
        if s not in sys.path:
            sys.path.insert(0, s)


_ensure_sdk_on_path()

from nz_media_sdk.project import PROJECT_FILENAME, NzmProject  # noqa: E402


def _open_or_create(project_dir: str | Path, *, name: str = "") -> NzmProject:
    pdir = Path(project_dir)
    if (pdir / PROJECT_FILENAME).is_file():
        return NzmProject.open(pdir)
    return NzmProject.create(pdir, name=name or pdir.stem)


def register_download(
    project_dir: str | Path,
    video_path: str | Path,
    *,
    title: str = "",
    copy_into_assets: bool = False,
) -> Path:
    """Đăng ký video đã tải vào `*.nzmproject/` và lưu nguyên tử `project.json`."""
    src = Path(video_path)
    proj = _open_or_create(project_dir, name=title or src.stem)

    with proj.lock():
        proj.ensure_layout()
        if copy_into_assets and src.is_file():
            dst = proj.project_dir / "assets" / "videos" / src.name
            if dst.resolve() != src.resolve():
                shutil.copy2(src, dst)
            source_ref = f"assets/videos/{src.name}"
        else:
            source_ref = str(src.resolve()) if src.exists() else str(src)

        proj.artifacts["source_video"] = source_ref
        if title:
            proj.name = str(title)
        return proj.save()
