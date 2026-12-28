"""Cầu nối `nZ_ComicVideoEditor` ↔ gói dự án thống nhất `*.nzmproject/`."""
from __future__ import annotations

import copy
import os
import sys
from pathlib import Path
from typing import Any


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


def sync_from_nzcomic(project_dir: str | Path, nzcomic_json_path: str | Path) -> Path:
    """Đồng bộ `.nzcomic.json` vào `*.nzmproject/`, tạo scene tương ứng từng clip nếu thiếu."""
    pdir = Path(project_dir)
    imported = NzmProject.import_nzcomic(nzcomic_json_path, project_dir=pdir)

    if not (pdir / PROJECT_FILENAME).is_file():
        with imported.lock():
            return imported.save()

    proj = NzmProject.open(pdir)
    with proj.lock():
        for key in ("width", "height", "fps"):
            if key in imported.settings and imported.settings[key]:
                proj.settings[key] = imported.settings[key]

        if imported.artifacts.get("vocals_wav"):
            proj.artifacts["vocals_wav"] = imported.artifacts["vocals_wav"]

        existing_scenes: dict[str, dict[str, Any]] = {sc["id"]: sc for sc in proj.scenes}
        for sc in imported.scenes:
            scid = sc["id"]
            if scid in existing_scenes:
                cur_sc = existing_scenes[scid]
                if not isinstance(cur_sc.get("part_timeline"), dict):
                    cur_sc["part_timeline"] = copy.deepcopy(sc.get("part_timeline") or {})
                cur_sids = cur_sc.setdefault("segment_ids", [])
                for sid in sc.get("segment_ids") or []:
                    if sid not in cur_sids:
                        cur_sids.append(sid)
            else:
                proj.scenes.append(sc)
                existing_scenes[scid] = sc

        existing_segs: dict[str, dict[str, Any]] = {s["id"]: s for s in proj.segments}
        for seg in imported.segments:
            sid = seg["id"]
            if sid in existing_segs:
                cur = existing_segs[sid]
                cur["start"] = float(seg.get("start", cur.get("start", 0.0)))
                cur["end"] = float(seg.get("end", cur.get("end", 0.0)))
                cur["scene_id"] = str(seg.get("scene_id") or cur.get("scene_id", ""))
                new_src = str(seg.get("src_text", "")) if seg.get("src_text") else None
                new_dst = str(seg.get("dst_text", "")) if seg.get("dst_text") else None
                if new_src is not None or new_dst is not None:
                    proj.update_segment_text(sid, src_text=new_src, dst_text=new_dst)
                if seg.get("voice_file") and not cur.get("voice_file"):
                    cur["voice_file"] = str(seg["voice_file"])
            else:
                proj.segments.append(seg)
                existing_segs[sid] = seg

        proj.metadata["nzcomic"] = imported.metadata.get("nzcomic", {})
        return proj.save()


def export_to_nzcomic(project_dir: str | Path, out_json_path: str | Path) -> Path:
    """Xuất gói `*.nzmproject/` ra `.nzcomic.json` an toàn kể cả khi `part_timeline` là chuỗi đường dẫn."""
    proj = NzmProject.open(project_dir)
    saved_part_timelines: list[tuple[dict[str, Any], Any]] = []
    try:
        for sc in proj.scenes:
            pt = sc.get("part_timeline")
            if not isinstance(pt, dict):
                saved_part_timelines.append((sc, pt))
                sc["part_timeline"] = {}
        return proj.export_nzcomic(out_json_path)
    finally:
        for sc, pt in saved_part_timelines:
            sc["part_timeline"] = pt
