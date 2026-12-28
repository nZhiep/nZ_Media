"""Cầu nối `nZ_TranslateVideo` ↔ gói dự án thống nhất `*.nzmproject/`."""
from __future__ import annotations

import copy
import json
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

from nz_media_sdk.project import PROJECT_FILENAME, NzmProject, _atomic_write_json  # noqa: E402


def _extract_source_glossary(nztv_dir_or_json: str | Path) -> dict[str, Any]:
    src = Path(nztv_dir_or_json)
    json_path = src / PROJECT_FILENAME if src.is_dir() else src
    base_dir = src if src.is_dir() else src.parent

    glossary: dict[str, Any] = {}
    if json_path.is_file():
        raw = json.loads(json_path.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            if isinstance(raw.get("glossary"), dict):
                glossary.update(raw["glossary"])
            settings = raw.get("settings")
            if isinstance(settings, dict) and isinstance(settings.get("glossary"), dict):
                for k, v in settings["glossary"].items():
                    glossary.setdefault(k, v)

    glossary_file = base_dir / "glossary.json"
    if glossary_file.is_file():
        gdata = json.loads(glossary_file.read_text(encoding="utf-8-sig"))
        if isinstance(gdata, dict):
            glossary.update(gdata)

    return glossary


def _ensure_scene_membership(proj: NzmProject) -> None:
    if not proj.segments:
        return
    if not proj.scenes:
        proj.scenes.append(
            {
                "id": "scene_0",
                "segment_ids": [s["id"] for s in proj.segments],
                "part_timeline": {},
                "render_part_path": "",
                "hashes": {},
            }
        )
        for seg in proj.segments:
            if not seg.get("scene_id"):
                seg["scene_id"] = "scene_0"
        return

    assigned = {sid for sc in proj.scenes for sid in (sc.get("segment_ids") or [])}
    default_scene = proj.scenes[0]
    for seg in proj.segments:
        sid = seg["id"]
        if sid not in assigned:
            if not seg.get("scene_id"):
                seg["scene_id"] = default_scene["id"]
            default_scene.setdefault("segment_ids", []).append(sid)
            assigned.add(sid)


def _find_matching_segment(
    incoming: dict[str, Any],
    existing_map: dict[str, dict[str, Any]],
    existing_list: list[dict[str, Any]],
    claimed_ids: set[str],
) -> dict[str, Any] | None:
    sid = incoming["id"]
    if sid in existing_map and sid not in claimed_ids:
        return existing_map[sid]

    inc_s = float(incoming.get("start", 0.0))
    inc_e = float(incoming.get("end", 0.0))
    for cur in existing_list:
        cid = cur["id"]
        if cid in claimed_ids:
            continue
        if abs(float(cur.get("start", 0.0)) - inc_s) <= 0.05 and abs(float(cur.get("end", 0.0)) - inc_e) <= 0.05:
            return cur
    return None


def sync_from_nztv(project_dir: str | Path, nztv_dir_or_json: str | Path) -> Path:
    """Đồng bộ bản dịch, `covers` và `glossary` từ `.nztv/` vào gói `*.nzmproject/`."""
    pdir = Path(project_dir)
    imported = NzmProject.import_nztv(nztv_dir_or_json, project_dir=pdir)
    src_glossary = _extract_source_glossary(nztv_dir_or_json)

    if not (pdir / PROJECT_FILENAME).is_file():
        with imported.lock():
            if src_glossary:
                imported.glossary.update(src_glossary)
            return imported.save()

    proj = NzmProject.open(pdir)
    with proj.lock():
        if not proj.artifacts.get("source_video") and imported.artifacts.get("source_video"):
            proj.artifacts["source_video"] = imported.artifacts["source_video"]

        for key in ("width", "height", "fps"):
            if key in imported.settings and imported.settings[key]:
                proj.settings[key] = imported.settings[key]
        if imported.settings.get("language_src"):
            proj.settings["language_src"] = imported.settings["language_src"]
        if imported.settings.get("language_dst"):
            proj.settings["language_dst"] = imported.settings["language_dst"]

        if src_glossary:
            proj.glossary.update(src_glossary)

        existing_map = {s["id"]: s for s in proj.segments}
        claimed_ids: set[str] = set()
        imp_meta = copy.deepcopy(imported.metadata.get("nztv") or {})
        imp_extras = imp_meta.get("segment_extras") or {}
        merged_extras = copy.deepcopy((proj.metadata.get("nztv") or {}).get("segment_extras") or {})

        for seg in imported.segments:
            match = _find_matching_segment(seg, existing_map, proj.segments, claimed_ids)
            if match is not None:
                mid = match["id"]
                claimed_ids.add(mid)
                match["start"] = float(seg.get("start", match.get("start", 0.0)))
                match["end"] = float(seg.get("end", match.get("end", 0.0)))

                new_src = str(seg.get("src_text", "")) if seg.get("src_text") else None
                new_dst = str(seg.get("dst_text", "")) if seg.get("dst_text") != "" else None
                if new_src is not None or new_dst is not None:
                    proj.update_segment_text(mid, src_text=new_src, dst_text=new_dst)
                if seg.get("voice_file"):
                    match["voice_file"] = str(seg["voice_file"])
                if seg["id"] in imp_extras:
                    merged_extras[mid] = copy.deepcopy(imp_extras[seg["id"]])
            else:
                proj.segments.append(seg)
                existing_map[seg["id"]] = seg
                claimed_ids.add(seg["id"])
                if seg["id"] in imp_extras:
                    merged_extras[seg["id"]] = copy.deepcopy(imp_extras[seg["id"]])

        imp_meta["segment_extras"] = merged_extras
        proj.metadata["nztv"] = imp_meta
        _ensure_scene_membership(proj)
        return proj.save()


def export_to_nztv(project_dir: str | Path, out_nztv_dir: str | Path) -> Path:
    """Xuất gói `*.nzmproject/` ra thư mục `.nztv/`, bảo toàn `covers` và `glossary`."""
    proj = NzmProject.open(project_dir)
    out_file = proj.export_nztv(out_nztv_dir)

    if proj.glossary:
        payload = json.loads(out_file.read_text(encoding="utf-8-sig"))
        payload["glossary"] = copy.deepcopy(proj.glossary)
        _atomic_write_json(out_file, payload)
        _atomic_write_json(Path(out_nztv_dir) / "glossary.json", copy.deepcopy(proj.glossary))

    return out_file
