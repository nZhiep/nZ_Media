"""Cầu nối `nZ_CaptionVideo` ↔ gói dự án thống nhất `*.nzmproject/`."""
from __future__ import annotations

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


def _format_srt_time(seconds: float) -> str:
    sec = max(0.0, float(seconds))
    total_ms = int(round(sec * 1000.0))
    hours = total_ms // 3_600_000
    rem = total_ms % 3_600_000
    minutes = rem // 60_000
    rem %= 60_000
    secs = rem // 1000
    ms = rem % 1000
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, target)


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


def sync_from_nzcap(project_dir: str | Path, nzcap_json_path: str | Path) -> Path:
    """Đồng bộ dữ liệu `.nzcap.json` vào gói `*.nzmproject/` (bảo toàn dữ liệu đã có)."""
    pdir = Path(project_dir)
    imported = NzmProject.import_nzcap(nzcap_json_path, project_dir=pdir)

    if not (pdir / PROJECT_FILENAME).is_file():
        with imported.lock():
            return imported.save()

    proj = NzmProject.open(pdir)
    with proj.lock():
        if not proj.artifacts.get("source_video") and imported.artifacts.get("source_video"):
            proj.artifacts["source_video"] = imported.artifacts["source_video"]
        src_lang = imported.settings.get("language_src")
        if src_lang:
            proj.settings["language_src"] = src_lang

        existing_map: dict[str, dict[str, Any]] = {s["id"]: s for s in proj.segments}
        for seg in imported.segments:
            sid = seg["id"]
            if sid in existing_map:
                cur = existing_map[sid]
                cur["start"] = float(seg.get("start", cur.get("start", 0.0)))
                cur["end"] = float(seg.get("end", cur.get("end", 0.0)))
                new_src = str(seg.get("src_text", ""))
                if new_src != cur.get("src_text", ""):
                    proj.update_segment_text(sid, src_text=new_src)
                if not cur.get("dst_text") and seg.get("dst_text"):
                    proj.update_segment_text(sid, dst_text=str(seg["dst_text"]))
            else:
                proj.segments.append(seg)
                existing_map[sid] = seg

        proj.metadata["nzcap"] = imported.metadata.get("nzcap", {})
        _ensure_scene_membership(proj)
        return proj.save()


def export_to_nzcap(project_dir: str | Path, out_json_path: str | Path) -> Path:
    """Xuất gói `*.nzmproject/` ra định dạng tương thích `.nzcap.json`."""
    proj = NzmProject.open(project_dir)
    return proj.export_nzcap(out_json_path)


def write_srt(
    project_dir: str | Path,
    out_srt_path: str | Path | None = None,
    *,
    use_dst: bool = False,
) -> Path:
    """Ghi file phụ đề `.srt` (UTF-8, nguyên tử) từ các segment của dự án."""
    proj = NzmProject.open(project_dir)
    target = (
        Path(out_srt_path)
        if out_srt_path is not None
        else (proj.project_dir / "subtitles" / ("vi.srt" if use_dst else "src.srt"))
    )

    blocks: list[str] = []
    ordered = sorted(
        proj.segments,
        key=lambda s: (float(s.get("start", 0.0)), float(s.get("end", 0.0)), str(s["id"])),
    )
    for seg in ordered:
        text = (
            str(seg.get("dst_text") or seg.get("src_text") or "").strip()
            if use_dst
            else str(seg.get("src_text") or seg.get("dst_text") or "").strip()
        )
        if not text:
            continue
        start_s = float(seg.get("start", 0.0))
        end_s = max(start_s, float(seg.get("end", start_s)))
        blocks.append(f"{len(blocks) + 1}\n{_format_srt_time(start_s)} --> {_format_srt_time(end_s)}\n{text}")

    content = "\n\n".join(blocks) + ("\n" if blocks else "")
    _atomic_write_text(target, content)
    return target
