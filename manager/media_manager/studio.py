"""Backend Studio dựng phim trực quan nối thẳng `*.nzmproject/` cho `manager/` (S0, S1, S2).

Chức năng:
- `list_projects()`, `create_demo_project()`, `load_project()` (4 track: cảnh, giọng, phụ đề, camera).
- `edit_segment()` và `edit_scene()`: lưu nguyên tử có snapshot lịch sử trước/sau & cập nhật `dirty graph`.
- `render_preview()`: gọi `dist/nzm.exe preview` và trả PNG dạng `data:image/png;base64,...` qua API có xác thực.
- `run_qa_diff()`: QA phụ đề, nhất quán cảnh (continuity), kiểm tra A/V slot & so sánh trước/sau.
- `submit_export()`: đẩy tác vụ xuất gia tăng (`incremental`) hoặc toàn tập (`full`) vào `ProductionQueue`
  (giữ nghiêm ngặt `--backend gpu`, không tự lùi về CPU).
"""
from __future__ import annotations

import base64
import copy
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from . import paths
from . import queue as prod_queue

_SHARED_CODE = paths.ROOT_DIR / "shared_code"
if str(_SHARED_CODE) not in sys.path:
    sys.path.insert(0, str(_SHARED_CODE))

from nz_media_sdk import animation_studio, incremental, project as project_sdk, vietnamese_ai  # noqa: E402
from nz_media_sdk.project import NzmProject  # noqa: E402

PROJECTS_ROOT = paths.DATA_DIR / "projects"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_CAMERA_PRESETS: dict[str, list[dict[str, Any]]] = {
    "hold": [],
    "zoom_in": [
        {
            "op": "ken_burns",
            "start_scale": 1.0,
            "end_scale": 1.15,
            "from_x": 0.5,
            "from_y": 0.5,
            "to_x": 0.5,
            "to_y": 0.45,
            "start": 0.0,
            "duration": 2.0,
        }
    ],
    "zoom_out": [
        {
            "op": "ken_burns",
            "start_scale": 1.18,
            "end_scale": 1.0,
            "from_x": 0.5,
            "from_y": 0.46,
            "to_x": 0.5,
            "to_y": 0.5,
            "start": 0.0,
            "duration": 2.0,
        }
    ],
    "pan_lr": [
        {
            "op": "ken_burns",
            "start_scale": 1.12,
            "end_scale": 1.12,
            "from_x": 0.35,
            "from_y": 0.5,
            "to_x": 0.65,
            "to_y": 0.5,
            "start": 0.0,
            "duration": 2.0,
        }
    ],
}


def _allowed_roots() -> list[Path]:
    roots = [paths.ROOT_DIR.resolve(), Path(tempfile.gettempdir()).resolve()]
    extra = os.environ.get("NZM_STUDIO_ALLOWED_ROOTS", "").strip()
    if extra:
        for item in extra.split(";"):
            raw = item.strip()
            if raw:
                try:
                    roots.append(Path(raw).resolve())
                except OSError:
                    pass
    return roots


def _guard_project_path(raw_path: str | Path) -> Path:
    """Khóa đường dẫn dự án trong phạm vi cho phép, chặn path traversal (`..`)."""
    txt = str(raw_path or "").strip()
    if not txt:
        raise ValueError("Đường dẫn dự án không được để trống.")
    resolved = Path(txt).expanduser().resolve()
    for root in _allowed_roots():
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError:
            continue
    raise PermissionError(
        f"Đường dẫn dự án nằm ngoài phạm vi cho phép của Studio: {resolved}"
    )


def _validate_backend(backend: str) -> str:
    b = str(backend or "auto").strip().lower()
    if b not in ("auto", "cpu", "gpu"):
        raise ValueError(f"backend không hợp lệ: {backend!r} (chọn auto|cpu|gpu).")
    return b


def list_projects(root_dir: Path | None = None) -> list[dict[str, Any]]:
    base = root_dir if root_dir is not None else PROJECTS_ROOT
    if not base.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for entry in sorted(base.iterdir()):
        if not entry.is_dir() or not (entry / "project.json").is_file():
            continue
        try:
            proj = NzmProject.open(entry)
            dirty = proj.dirty_report()
            out.append({
                "name": proj.name,
                "path": str(proj.project_dir.resolve()),
                "updated_at": proj.updated_at,
                "scenes_count": len(proj.scenes),
                "segments_count": len(proj.segments),
                "dirty_scenes_count": len(dirty.get("dirty_scenes") or []),
                "is_clean": bool(dirty.get("is_clean", False)),
            })
        except Exception:
            continue
    out.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
    return out


def _compute_history_diff(proj: NzmProject) -> dict[str, Any]:
    hist_dir = proj.project_dir / "history"
    if not hist_dir.is_dir():
        return {"snapshot_count": 0, "compared_with": "", "changed_segments": []}
    snaps = sorted(p for p in hist_dir.glob("project_*.json") if p.is_file())
    if not snaps:
        return {"snapshot_count": 0, "compared_with": "", "changed_segments": []}

    # So sánh trạng thái hiện tại với bản chụp ngay trước bản mới nhất (hoặc bản duy nhất nếu mới có 1).
    prev_path = snaps[-2] if len(snaps) >= 2 else snaps[0]
    try:
        prev_data = json.loads(prev_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {"snapshot_count": len(snaps), "compared_with": prev_path.name, "changed_segments": []}

    prev_map = {str(s.get("id")): s for s in (prev_data.get("segments") or []) if isinstance(s, dict)}
    changed: list[dict[str, Any]] = []
    for seg in proj.segments:
        sid = str(seg.get("id"))
        old = prev_map.get(sid)
        if old is None:
            changed.append({"id": sid, "field": "segment", "before": None, "after": seg.get("dst_text", "")})
            continue
        for field in ("dst_text", "src_text", "speaker", "start", "end"):
            bval = old.get(field)
            aval = seg.get(field)
            if bval != aval:
                changed.append({"id": sid, "field": field, "before": bval, "after": aval})
    return {
        "snapshot_count": len(snaps),
        "compared_with": prev_path.name,
        "changed_segments": changed,
    }


def _compute_av_sync_checks(proj: NzmProject) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    for seg in proj.segments:
        sid = str(seg.get("id"))
        start = float(seg.get("start", 0.0))
        end = float(seg.get("end", start))
        slot = max(0.0, end - start)
        text = str(seg.get("dst_text") or seg.get("src_text") or "").strip()
        if slot <= 0.1:
            warnings.append({
                "id": sid,
                "type": "slot_too_short",
                "slot_s": round(slot, 3),
                "estimated_s": 0.0,
                "message": f"Câu {sid} có khung thời gian quá ngắn ({slot:.2f}s).",
            })
            continue
        if not text:
            continue
        words = len(text.split())
        est_dur = max(0.6, round(words * 0.36, 2))
        fit = vietnamese_ai.fit_speech_duration(est_dur, slot)
        if fit.get("needs_shorten"):
            warnings.append({
                "id": sid,
                "type": "speech_overflow",
                "slot_s": round(slot, 3),
                "estimated_s": est_dur,
                "overflow_s": fit.get("overflow_s", 0.0),
                "recommended_speed": fit.get("speed", 1.18),
                "message": fit.get("warning") or f"Câu {sid} ước lượng {est_dur:.2f}s vượt khung {slot:.2f}s.",
            })
    return warnings


def _build_tracks(proj: NzmProject) -> tuple[dict[str, list[dict[str, Any]]], float]:
    dirty = proj.dirty_report()
    dirty_segs = dirty.get("dirty_segments") or {}
    dirty_scenes = set(dirty.get("dirty_scenes") or [])
    directives = (proj.metadata.get("scene_directives") or {}) if isinstance(proj.metadata, dict) else {}
    seg_map = {str(s["id"]): s for s in proj.segments}

    video_scenes: list[dict[str, Any]] = []
    camera_track: list[dict[str, Any]] = []
    cursor = 0.0
    for sc in proj.scenes:
        sc_id = str(sc["id"])
        pt = sc.get("part_timeline") if isinstance(sc.get("part_timeline"), dict) else {}
        sc_segs = [seg_map[sid] for sid in (sc.get("segment_ids") or []) if sid in seg_map]
        if sc_segs:
            sc_start = min(float(s.get("start", cursor)) for s in sc_segs)
            sc_end = max(float(s.get("end", sc_start)) for s in sc_segs)
            span = max(0.5, sc_end - sc_start)
        else:
            sc_start = cursor
            span = 2.0
        dur = float(pt.get("duration") or span)
        if dur <= 0.1:
            dur = span
        sc_end = round(sc_start + dur, 3)
        cursor = max(cursor, sc_end)

        d = directives.get(sc_id) if isinstance(directives.get(sc_id), dict) else {}
        video_scenes.append({
            "id": sc_id,
            "start": round(sc_start, 3),
            "end": sc_end,
            "duration": round(dur, 3),
            "segment_ids": list(sc.get("segment_ids") or []),
            "part_timeline": sc.get("part_timeline"),
            "render_part_path": str(sc.get("render_part_path") or ""),
            "dirty": sc_id in dirty_scenes,
            "shot_type": str(d.get("shot_type") or "medium"),
            "effects": copy.deepcopy(d.get("effects") or []),
            "transition_in": copy.deepcopy(d.get("transition_in")),
            "location": str(d.get("location") or ""),
            "lighting": str(d.get("lighting") or ""),
        })
        camera_track.append({
            "scene_id": sc_id,
            "start": round(sc_start, 3),
            "end": sc_end,
            "shot_type": str(d.get("shot_type") or "medium"),
            "effects": copy.deepcopy(d.get("effects") or []),
            "transition_in": copy.deepcopy(d.get("transition_in")),
        })

    audio_voices: list[dict[str, Any]] = []
    subtitles: list[dict[str, Any]] = []
    for seg in proj.segments:
        sid = str(seg["id"])
        reasons = list(dirty_segs.get(sid) or [])
        spk = str(seg.get("speaker") or "")
        ch = proj.characters.get(spk) if isinstance(proj.characters.get(spk), dict) else {}
        s_t = round(float(seg.get("start", 0.0)), 3)
        e_t = round(float(seg.get("end", s_t)), 3)
        cursor = max(cursor, e_t)
        audio_voices.append({
            "id": sid,
            "start": s_t,
            "end": e_t,
            "speaker": spk,
            "voice_id": str(ch.get("voice_id") or "mai_anh"),
            "voice_file": str(seg.get("voice_file") or ""),
            "dirty": "voice" in reasons or "viseme" in reasons,
        })
        subtitles.append({
            "id": sid,
            "scene_id": str(seg.get("scene_id") or ""),
            "start": s_t,
            "end": e_t,
            "speaker": spk,
            "src_text": str(seg.get("src_text") or ""),
            "dst_text": str(seg.get("dst_text") or ""),
            "dirty_reasons": reasons,
        })

    return (
        {
            "video_scenes": video_scenes,
            "audio_voices": audio_voices,
            "subtitles": subtitles,
            "camera": camera_track,
        },
        round(max(cursor, 0.1), 3),
    )


def _compute_qa_bundle(proj: NzmProject, *, cover_boxes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    sub_qa = vietnamese_ai.check_subtitle_layout(
        proj.segments,
        width=int(proj.settings.get("width", 1920)),
        height=int(proj.settings.get("height", 1080)),
        cover_boxes=cover_boxes,
    )
    cont_qa = animation_studio.check_continuity(proj)
    av_warnings = _compute_av_sync_checks(proj)
    diff = _compute_history_diff(proj)
    return {
        "overall_ok": bool(sub_qa.get("ok", True)) and bool(cont_qa.get("ok", True)) and not av_warnings,
        "subtitle_qa": sub_qa,
        "continuity_qa": cont_qa,
        "av_sync_warnings": av_warnings,
        "history_diff": diff,
    }


def load_project(project_dir: str | Path) -> dict[str, Any]:
    pdir = _guard_project_path(project_dir)
    proj = NzmProject.open(pdir)
    tracks, total_dur = _build_tracks(proj)
    dirty = proj.dirty_report()
    plan = incremental.plan_incremental_rebuild(proj)
    qa = _compute_qa_bundle(proj)
    return {
        "ok": True,
        "total_duration_s": total_dur,
        "tracks": tracks,
        "dirty": dirty,
        "plan": plan,
        "qa": qa,
        "project": {
            "project_dir": str(proj.project_dir.resolve()),
            "project_id": proj.project_id,
            "name": proj.name,
            "updated_at": proj.updated_at,
            "sql2_vault": proj.sql2_vault,
            "settings": proj.settings,
            "artifacts": proj.artifacts,
            "characters": proj.characters,
            "glossary": proj.glossary,
        },
    }


def create_demo_project(
    project_dir: str | Path | None = None,
    *,
    name: str = "Phim Mẫu Studio",
) -> dict[str, Any]:
    target = (
        _guard_project_path(project_dir)
        if project_dir is not None and str(project_dir).strip()
        else _guard_project_path(PROJECTS_ROOT / "Phim_Mau_Studio.nzmproject")
    )
    proj = NzmProject.create(target, name=name)
    with proj.lock():
        proj.characters = {
            "linh": {
                "id": "linh",
                "name": "Linh",
                "voice_id": "mai_anh",
                "tone": "goc",
                "speed": 1.0,
                "default_emotion": "happy",
            },
            "nam": {
                "id": "nam",
                "name": "Nam",
                "voice_id": "hai_dang",
                "tone": "goc",
                "speed": 1.0,
                "default_emotion": "excited",
            },
        }
        proj.glossary = {"nZ Media": "En Zét Media", "Studio": "Studio"}
        proj.segments = [
            {
                "id": "seg_0",
                "start": 0.0,
                "end": 2.5,
                "speaker": "linh",
                "src_text": "Chào mừng đến với nZ Media Studio!",
                "dst_text": "Chào mừng đến với nZ Media Studio!",
                "voice_file": "",
                "viseme_file": "",
                "scene_id": "scene_0",
                "hashes": {},
            },
            {
                "id": "seg_1",
                "start": 2.6,
                "end": 5.1,
                "speaker": "nam",
                "src_text": "Sửa một câu chỉ dựng đúng cảnh đó.",
                "dst_text": "Sửa một câu chỉ dựng đúng cảnh đó.",
                "voice_file": "",
                "viseme_file": "",
                "scene_id": "scene_1",
                "hashes": {},
            },
            {
                "id": "seg_2",
                "start": 5.2,
                "end": 7.7,
                "speaker": "linh",
                "src_text": "Mọi thứ đều sẵn sàng để xuất MP4!",
                "dst_text": "Mọi thứ đều sẵn sàng để xuất MP4!",
                "voice_file": "",
                "viseme_file": "",
                "scene_id": "scene_2",
                "hashes": {},
            },
        ]
        proj.scenes = [
            {"id": "scene_0", "segment_ids": ["seg_0"], "part_timeline": {}, "render_part_path": "", "hashes": {}},
            {"id": "scene_1", "segment_ids": ["seg_1"], "part_timeline": {}, "render_part_path": "", "hashes": {}},
            {"id": "scene_2", "segment_ids": ["seg_2"], "part_timeline": {}, "render_part_path": "", "hashes": {}},
        ]
        proj.metadata["scene_directives"] = {
            "scene_0": {"location": "vuon_tao", "lighting": "daylight"},
            "scene_1": {"location": "vuon_tao", "lighting": "daylight"},
            "scene_2": {"location": "vuon_tao", "lighting": "daylight"},
        }
        # Chốt hash sạch ban đầu để người dùng thấy rõ dirty graph ngay khi chỉnh sửa.
        for step in ("text", "voice", "viseme", "render_part", "audio_mix", "final_mp4"):
            proj.mark_step_clean(step)
        proj.save(snapshot_history=True)

    animation_studio.apply_camera_direction_to_project(proj)
    incremental.write_part_timelines(proj)
    with proj.lock():
        proj.mark_step_clean("render_part")
        proj.mark_step_clean("final_mp4")
        proj.save(snapshot_history=True)
    return load_project(target)


def edit_segment(
    project_dir: str | Path,
    segment_id: str,
    *,
    src_text: str | None = None,
    dst_text: str | None = None,
    speaker: str | None = None,
    start: float | None = None,
    end: float | None = None,
) -> dict[str, Any]:
    pdir = _guard_project_path(project_dir)
    proj = NzmProject.open(pdir)
    with proj.lock():
        hist_dir = proj.project_dir / "history"
        if not hist_dir.is_dir() or not list(hist_dir.glob("project_*.json")):
            proj.save(snapshot_history=True)

        seg = proj._find_segment(segment_id)
        edited_fields: set[str] = set()
        if src_text is not None and src_text != seg.get("src_text", ""):
            edited_fields.add("src_text")
        if dst_text is not None and dst_text != seg.get("dst_text", ""):
            edited_fields.add("dst_text")
        if src_text is not None or dst_text is not None:
            proj.update_segment_text(segment_id, src_text=src_text, dst_text=dst_text)

        changed_meta = False
        if speaker is not None and str(speaker) != seg.get("speaker", ""):
            seg["speaker"] = str(speaker).strip()
            changed_meta = True
            edited_fields.add("speaker")
        if start is not None:
            sv = max(0.0, float(start))
            if sv != float(seg.get("start", 0.0)):
                seg["start"] = round(sv, 3)
                changed_meta = True
                edited_fields.add("start")
        if end is not None:
            ev = max(float(seg.get("start", 0.0)) + 0.1, float(end))
            if ev != float(seg.get("end", 0.0)):
                seg["end"] = round(ev, 3)
                changed_meta = True
                edited_fields.add("end")

        if edited_fields:
            manual_edits = proj.metadata.setdefault("manual_edits", {})
            prev_entry = manual_edits.get(str(segment_id)) if isinstance(manual_edits.get(str(segment_id)), dict) else {}
            prev_fields = set(prev_entry.get("fields") or [])
            manual_edits[str(segment_id)] = {
                "edited_in": "studio",
                "edited_at": project_sdk._now_iso(),
                "fields": sorted(prev_fields | edited_fields),
                "src_text": str(seg.get("src_text") or ""),
                "dst_text": str(seg.get("dst_text") or ""),
                "speaker": str(seg.get("speaker") or ""),
            }

        if changed_meta:
            h = seg.setdefault("hashes", {})
            h["voice"] = ""
            h["viseme"] = ""
            for sc in proj._owning_scenes(seg):
                sc.setdefault("hashes", {})["render_part"] = ""
            proj.artifacts.setdefault("hashes", {})["final_mp4"] = ""

        proj.save(snapshot_history=True)

    return {
        "ok": True,
        "edited_segment_id": str(segment_id),
        "state": load_project(pdir),
    }


def edit_scene(
    project_dir: str | Path,
    scene_id: str,
    *,
    duration: float | None = None,
    camera_preset: str | None = None,
    auto_direct_camera: bool = False,
) -> dict[str, Any]:
    pdir = _guard_project_path(project_dir)
    proj = NzmProject.open(pdir)
    with proj.lock():
        hist_dir = proj.project_dir / "history"
        if not hist_dir.is_dir() or not list(hist_dir.glob("project_*.json")):
            proj.save(snapshot_history=True)

        sc = proj._find_scene(scene_id)
        sc_directives = proj.metadata.setdefault("scene_directives", {})
        cur_dir = sc_directives.setdefault(scene_id, {})

        if duration is not None:
            dur = max(0.2, float(duration))
            pt = sc.get("part_timeline")
            if isinstance(pt, dict):
                pt["duration"] = round(dur, 3)
            else:
                # Ghi đè thời lượng lưu trong metadata để giữ tương thích đường dẫn string `timeline/part_*.json`.
                cur_dir["duration_override"] = round(dur, 3)
            # Đảm bảo cập nhật vào file timeline part nếu là string path
            if isinstance(pt, str):
                tp = proj.project_dir / pt
                if tp.is_file():
                    try:
                        tl_data = json.loads(tp.read_text(encoding="utf-8-sig"))
                        if isinstance(tl_data, dict) and tl_data.get("scenes"):
                            tl_data["scenes"][0]["duration"] = round(dur, 3)
                            project_sdk._atomic_write_json(tp, tl_data)
                    except (OSError, json.JSONDecodeError):
                        pass

        if camera_preset is not None:
            preset = str(camera_preset).strip().lower()
            if preset not in _CAMERA_PRESETS:
                raise ValueError(f"camera_preset không hợp lệ: {camera_preset!r} (chọn {sorted(_CAMERA_PRESETS)}).")
            cur_dir["camera_preset"] = preset
            cur_dir["effects"] = copy.deepcopy(_CAMERA_PRESETS[preset])

        sc.setdefault("hashes", {})["render_part"] = ""
        proj.artifacts.setdefault("hashes", {})["final_mp4"] = ""
        proj.save(snapshot_history=True)

    if auto_direct_camera:
        animation_studio.apply_camera_direction_to_project(proj, scene_ids=[scene_id])

    return {
        "ok": True,
        "edited_scene_id": str(scene_id),
        "state": load_project(pdir),
    }


def render_preview(
    project_dir: str | Path,
    *,
    scene_id: str = "",
    at_sec: float = 0.0,
    debug_rig: bool = False,
) -> dict[str, Any]:
    pdir = _guard_project_path(project_dir)
    proj = NzmProject.open(pdir)
    if not proj.scenes:
        raise ValueError("Dự án chưa có cảnh nào để xem trước.")
    target_sc = scene_id.strip() or str(proj.scenes[0]["id"])
    proj._find_scene(target_sc)

    written = incremental.write_part_timelines(proj, scene_ids=[target_sc])
    part_tl = written[0]
    exe = paths.find_nzm_exe()
    if exe is None:
        raise FileNotFoundError("Không tìm thấy dist\\nzm.exe để dựng xem trước.")

    out_png = proj.project_dir / "renders" / f"studio_preview_{target_sc}.png"
    out_png.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(exe), "preview", str(part_tl), "--at", str(max(0.0, float(at_sec))), "--out", str(out_png)]
    if debug_rig:
        cmd.append("--debug-rig")
    cmd.append("--json")

    t0 = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        cwd=str(part_tl.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )
    try:
        out, err = proc.communicate(timeout=90.0)
        rc = int(proc.returncode or 0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise TimeoutError("nzm preview vượt thời gian chờ (90s).")
    finally:
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    elapsed_ms = int(round((time.monotonic() - t0) * 1000))
    if rc != 0 or not out_png.is_file():
        raise RuntimeError(f"nzm preview thất bại ({rc}): {err or out}")

    raw_png = out_png.read_bytes()
    b64 = base64.b64encode(raw_png).decode("ascii")
    return {
        "ok": True,
        "scene_id": target_sc,
        "at_sec": round(max(0.0, float(at_sec)), 3),
        "png_path": str(out_png),
        "png_data_url": f"data:image/png;base64,{b64}",
        "bytes": len(raw_png),
        "elapsed_ms": elapsed_ms,
    }


def run_qa_diff(
    project_dir: str | Path,
    *,
    cover_boxes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    pdir = _guard_project_path(project_dir)
    proj = NzmProject.open(pdir)
    qa = _compute_qa_bundle(proj, cover_boxes=cover_boxes)
    plan = incremental.plan_incremental_rebuild(proj)
    report = {
        "ok": bool(qa["overall_ok"]),
        "project_dir": str(proj.project_dir.resolve()),
        "project_name": proj.name,
        "plan": plan,
        **qa,
    }
    qa_path = proj.project_dir / "renders" / "qa_report.json"
    qa_path.parent.mkdir(parents=True, exist_ok=True)
    qa_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    with proj.lock():
        proj.artifacts["qa_report"] = str(qa_path)
        proj.save()
    report["qa_report_path"] = str(qa_path)
    return report


def submit_export(
    project_dir: str | Path,
    *,
    mode: str = "incremental",
    backend: str = "auto",
    priority: int = 3,
    queue: prod_queue.ProductionQueue | None = None,
) -> dict[str, Any]:
    pdir = _guard_project_path(project_dir)
    be = _validate_backend(backend)
    md = str(mode or "incremental").strip().lower()
    if md not in ("incremental", "full"):
        raise ValueError(f"mode không hợp lệ: {mode!r} (chọn incremental|full).")

    proj = NzmProject.open(pdir)
    q = queue if queue is not None else prod_queue.QUEUE
    res_cls = "cpu_worker" if be == "cpu" else "gpu_heavy"

    if md == "incremental":
        plan = incremental.plan_incremental_rebuild(proj)
        target_ids = list(plan["rebuild_scenes"])
        if not target_ids:
            return {"ok": True, "mode": md, "backend": be, "reused_all": True, "plan": plan, "job": None}
        written = incremental.write_part_timelines(proj, scene_ids=target_ids)
        steps: list[dict[str, Any]] = []
        outputs: list[str] = []
        for sc_id, tl_path in zip(target_ids, written):
            out_mp4, _ = incremental.resolve_timeline_output(tl_path)
            out_mp4 = _guard_project_path(out_mp4)
            outputs.append(str(out_mp4))
            steps.append({
                "step_key": f"part_{sc_id}",
                "title": f"Dựng cảnh {sc_id} ({be})",
                "resource_class": res_cls,
                "handler_kind": "nzm_cmd",
                "output_path": str(out_mp4),
                "input_hash": incremental.compute_timeline_input_hash(tl_path, be),
                "payload": {
                    "args": ["run", str(tl_path), "--backend", be, "--json"],
                    "cwd": str(tl_path.parent),
                    "verify_output": True,
                },
            })
        job = q.submit(
            f"Studio Export Incremental ({len(steps)} cảnh): {proj.name}",
            steps,
            project_path=str(proj.project_dir),
            priority=priority,
        )
        return {"ok": True, "mode": md, "backend": be, "reused_all": False, "outputs": outputs, "plan": plan, "job": job}

    # mode == "full"
    full_tl = incremental.build_full_timeline(proj)
    full_tl_path = proj.project_dir / "timeline" / "full.json"
    project_sdk._atomic_write_json(full_tl_path, full_tl)
    out_mp4, _ = incremental.resolve_timeline_output(full_tl_path)
    out_mp4 = _guard_project_path(out_mp4)
    job = q.submit(
        f"Studio Export Full: {proj.name}",
        [{
            "step_key": "render_full",
            "title": f"Dựng toàn tập ({be})",
            "resource_class": res_cls,
            "handler_kind": "nzm_cmd",
            "output_path": str(out_mp4),
            "input_hash": incremental.compute_timeline_input_hash(full_tl_path, be),
            "payload": {
                "args": ["run", str(full_tl_path), "--backend", be, "--json"],
                "cwd": str(full_tl_path.parent),
                "verify_output": True,
            },
        }],
        project_path=str(proj.project_dir),
        priority=priority,
    )
    return {"ok": True, "mode": md, "backend": be, "reused_all": False, "out_mp4": str(out_mp4), "job": job}
