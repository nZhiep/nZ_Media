"""Tái dựng gia tăng (incremental rebuild) và sinh part-timeline cho `*.nzmproject/`.

Module này kết hợp `NzmProject.dirty_report()` với đặc tả timeline của `nzm.exe`:
- `plan_incremental_rebuild(project)`: tính danh sách segment cần sinh lại TTS/viseme,
  danh sách scene cần dựng lại A8 `part` và scene được tái sử dụng nguyên vẹn.
- `build_part_timeline(project, scene_id, *, out_mp4=None)`: tạo dict timeline JSON hợp lệ
  cho một cảnh đơn lẻ (phụ đề quy đổi về mốc thời gian cục bộ `[0, duration]`).
- `write_part_timelines(project, scene_ids=None)`: ghi nguyên tử `timeline/part_<scene_id>.json`
  (kèm ảnh nền đặc và file `.srt` cục bộ nếu cần để vượt `nzm.exe check`), gán
  `scene["part_timeline"]` thành đường dẫn POSIX tương đối và lưu dự án.
"""
from __future__ import annotations

import copy
import os
import re
import struct
import zlib
from pathlib import Path
from typing import Any

from .project import NzmProject, _atomic_write_json

_INVALID_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_IMAGE_EXTS = {".png", ".jpg", ".jpeg"}
_VIDEO_EXTS = {".mp4", ".m4v", ".mov"}
_AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"}
_VALID_STD_FPS = (23.976, 29.97, 59.94)
_VALID_TRANSITIONS = (
    "fade",
    "slide_left",
    "slide_right",
    "slide_up",
    "slide_down",
    "zoom_in",
    "zoom_out",
    "glitch",
)


def _safe_filename(raw: str) -> str:
    cleaned = _INVALID_NAME_RE.sub("_", str(raw).strip()).strip(" .")
    return cleaned or "item"


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, target)


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, target)


def _encode_solid_png(width: int, height: int, rgb: tuple[int, int, int] = (0, 0, 0)) -> bytes:
    """Sinh PNG RGB đặc tối giản bằng stdlib (không phụ thuộc Pillow/numpy)."""
    w = max(2, int(width))
    h = max(2, int(height))
    r, g, b = (int(c) & 0xFF for c in rgb)

    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes((r, g, b)) * w
    raw = row * h
    idat = zlib.compress(raw, level=6)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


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


def _scene_segments(project: NzmProject, scene: dict[str, Any]) -> list[dict[str, Any]]:
    scene_id = str(scene["id"])
    ordered_ids = [str(s) for s in (scene.get("segment_ids") or [])]
    seg_map = {str(s["id"]): s for s in project.segments}

    picked: list[dict[str, Any]] = []
    seen: set[str] = set()
    for sid in ordered_ids:
        seg = seg_map.get(sid)
        if seg is not None and sid not in seen:
            picked.append(seg)
            seen.add(sid)
    for seg in project.segments:
        sid = str(seg["id"])
        if sid not in seen and str(seg.get("scene_id", "")) == scene_id:
            picked.append(seg)
            seen.add(sid)

    picked.sort(key=lambda s: (float(s.get("start", 0.0)), float(s.get("end", 0.0)), str(s["id"])))
    return picked


def _normalize_even_dim(value: Any, default: int) -> int:
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        n = default
    n = max(16, min(8192, n))
    if n % 2 != 0:
        n = n + 1 if n < 8192 else n - 1
    return n


def _normalize_fps(value: Any, default: int = 30) -> int | float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    for std in _VALID_STD_FPS:
        if abs(f - std) < 0.005:
            return std
    if 1.0 <= f <= 120.0:
        return max(1, min(120, int(round(f))))
    return default


def _relative_posix(from_dir: Path, target: Path) -> str:
    try:
        return Path(os.path.relpath(str(target), str(from_dir))).as_posix()
    except ValueError:
        return target.as_posix()


def _resolve_existing_media(
    project: NzmProject,
    scene: dict[str, Any],
    timeline_dir: Path,
) -> tuple[str, str] | None:
    """Tìm file ảnh/video thật cho cảnh. Trả về `("image"|"video", rel_posix)` hoặc None."""
    pt = scene.get("part_timeline")
    pt_dict = pt if isinstance(pt, dict) else {}

    candidates: list[tuple[str, str]] = []
    for key in ("video_path", "video"):
        val = pt_dict.get(key)
        if isinstance(val, str) and val.strip():
            candidates.append(("video", val.strip()))
    for key in ("image_path", "image"):
        val = pt_dict.get(key)
        if isinstance(val, str) and val.strip():
            candidates.append(("image", val.strip()))

    for kind, raw_path in candidates:
        p = Path(raw_path)
        resolved = p if p.is_absolute() else (project.project_dir / p)
        if not resolved.is_file():
            alt = timeline_dir / p
            if alt.is_file():
                resolved = alt
            else:
                continue
        ext = resolved.suffix.lower()
        if kind == "video" and ext in _VIDEO_EXTS:
            return ("video", _relative_posix(timeline_dir, resolved))
        if kind == "image" and ext in _IMAGE_EXTS:
            return ("image", _relative_posix(timeline_dir, resolved))
    return None


def _compute_scene_window(
    scene: dict[str, Any],
    segs: list[dict[str, Any]],
) -> tuple[float, float]:
    """Tính `(scene_start, duration_s)` cho một cảnh."""
    pt = scene.get("part_timeline")
    pt_dict = pt if isinstance(pt, dict) else {}

    explicit_dur = pt_dict.get("duration")
    if segs:
        start = min(float(s.get("start", 0.0)) for s in segs)
        end = max(float(s.get("end", start)) for s in segs)
        span = end - start
    else:
        start = float(pt_dict.get("start", 0.0) or 0.0)
        span = 0.0

    if explicit_dur is not None:
        try:
            dur = float(explicit_dur)
        except (TypeError, ValueError):
            dur = span
    else:
        dur = span

    return max(0.0, start), max(0.1, round(dur, 3))


def _build_scene_caption_entries(
    segs: list[dict[str, Any]],
    scene_start: float,
    duration: float,
) -> list[tuple[float, float, str]]:
    """Chuyển segment sang các dòng phụ đề theo thời gian tương đối `[0, duration]`."""
    entries: list[tuple[float, float, str]] = []
    for seg in segs:
        text = str(seg.get("dst_text") or seg.get("src_text") or "").strip()
        if not text:
            continue
        raw_s = float(seg.get("start", scene_start)) - scene_start
        raw_e = float(seg.get("end", scene_start)) - scene_start
        rel_s = max(0.0, min(duration, raw_s))
        rel_e = max(rel_s, min(duration, raw_e))
        if rel_e <= rel_s:
            min_step = min(0.05, duration)
            if rel_s + min_step <= duration:
                rel_e = rel_s + min_step
            else:
                rel_s = max(0.0, duration - min_step)
                rel_e = duration
        entries.append((round(rel_s, 3), round(rel_e, 3), text))
    return entries


def _render_srt(entries: list[tuple[float, float, str]]) -> str:
    blocks: list[str] = []
    for idx, (start_s, end_s, text) in enumerate(entries, 1):
        blocks.append(f"{idx}\n{_format_srt_time(start_s)} --> {_format_srt_time(end_s)}\n{text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def plan_incremental_rebuild(project: NzmProject) -> dict[str, Any]:
    """Lập kế hoạch tái dựng gia tăng từ `dirty_report()` của dự án."""
    report = project.dirty_report()
    dirty_segments: dict[str, list[str]] = report.get("dirty_segments") or {}
    dirty_scenes_set = {str(sc_id) for sc_id in (report.get("dirty_scenes") or [])}

    tts_segments = sorted(
        str(sid) for sid, reasons in dirty_segments.items() if "voice" in reasons
    )
    viseme_segments = sorted(
        str(sid) for sid, reasons in dirty_segments.items() if "viseme" in reasons
    )

    all_scene_ids = [str(sc["id"]) for sc in project.scenes]
    rebuild_scenes = [sc_id for sc_id in all_scene_ids if sc_id in dirty_scenes_set]
    reuse_scenes = [sc_id for sc_id in all_scene_ids if sc_id not in dirty_scenes_set]
    saved_scenes_ratio = len(reuse_scenes) / max(1, len(all_scene_ids))

    return {
        "tts_segments": tts_segments,
        "viseme_segments": viseme_segments,
        "rebuild_scenes": rebuild_scenes,
        "reuse_scenes": reuse_scenes,
        "rebuild_audio_mix": bool(report.get("dirty_audio_mix", False)),
        "rebuild_final_mp4": bool(report.get("dirty_final_mp4", False)),
        "saved_scenes_ratio": float(saved_scenes_ratio),
    }


def _build_part_timeline_impl(
    project: NzmProject,
    scene_id: str,
    *,
    out_mp4: str | Path | None = None,
) -> tuple[dict[str, Any], list[tuple[float, float, str]], Path | None]:
    scene = project._find_scene(scene_id)
    sc_id = str(scene["id"])
    safe_id = _safe_filename(sc_id)
    timeline_dir = project.project_dir / "timeline"

    segs = _scene_segments(project, scene)
    scene_start, duration = _compute_scene_window(scene, segs)

    width = _normalize_even_dim(project.settings.get("width", 1920), 1920)
    height = _normalize_even_dim(project.settings.get("height", 1080), 1080)
    fps = _normalize_fps(project.settings.get("fps", 30), 30)

    if out_mp4 is not None:
        out_path = Path(out_mp4)
        out_str = (
            _relative_posix(timeline_dir, out_path)
            if out_path.is_absolute()
            else out_path.as_posix()
        )
        if not out_str.lower().endswith(".mp4"):
            out_str += ".mp4"
    else:
        existing_part = str(scene.get("render_part_path") or "").strip()
        if existing_part and existing_part.lower().endswith(".mp4"):
            ep = Path(existing_part)
            resolved_ep = ep if ep.is_absolute() else (project.project_dir / ep)
            out_str = _relative_posix(timeline_dir, resolved_ep)
        else:
            out_str = f"../renders/part_{safe_id}.mp4"

    media_ref = _resolve_existing_media(project, scene, timeline_dir)
    fallback_bg_path: Path | None = None
    pt = scene.get("part_timeline")
    pt_dict = pt if isinstance(pt, dict) else {}

    fit_mode = str(pt_dict.get("fit") or "contain").strip().lower()
    if fit_mode not in ("cover", "contain"):
        fit_mode = "contain"

    if media_ref is not None:
        media_kind, media_path = media_ref
        scene_entry: dict[str, Any] = {
            media_kind: media_path,
            "duration": duration,
            "fit": fit_mode,
        }
        if media_kind == "video":
            try:
                from_sec = max(0.0, float(pt_dict.get("from", 0.0) or 0.0))
            except (TypeError, ValueError):
                from_sec = 0.0
            if from_sec > 0.0:
                scene_entry["from"] = from_sec
    else:
        fallback_bg_path = project.project_dir / "cache" / f"bg_{safe_id}.png"
        scene_entry = {
            "image": f"../cache/bg_{safe_id}.png",
            "duration": duration,
            "fit": "cover",
        }

    directives = (project.metadata.get("scene_directives") or {}).get(sc_id)
    if isinstance(directives, dict):
        raw_effects = directives.get("effects")
        if isinstance(raw_effects, list) and raw_effects:
            valid_effects = [
                copy.deepcopy(eff)
                for eff in raw_effects
                if isinstance(eff, dict) and str(eff.get("op") or "").strip()
            ]
            if valid_effects:
                scene_entry["effects"] = valid_effects

    bg_color = str(pt_dict.get("background") or "#000000").strip()
    if bg_color != "blur" and not re.fullmatch(r"#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", bg_color):
        bg_color = "#000000"

    timeline: dict[str, Any] = {
        "name": f"{project.name} — {sc_id}" if project.name else sc_id,
        "output": out_str,
        "video": {
            "width": width,
            "height": height,
            "fps": fps,
            "background": bg_color,
        },
        "scenes": [scene_entry],
    }

    caption_entries = _build_scene_caption_entries(segs, scene_start, duration)
    if caption_entries:
        timeline["captions"] = {
            "srt": f"../subtitles/part_{safe_id}.srt",
            "font": "Arial",
            "size_px": 52,
            "y": 0.90,
            "backdrop": True,
            "karaoke": False,
        }

    return timeline, caption_entries, fallback_bg_path


def build_part_timeline(
    project: NzmProject,
    scene_id: str,
    *,
    out_mp4: str | Path | None = None,
) -> dict[str, Any]:
    """Sinh dict timeline JSON chuẩn `nzm` cho một cảnh đơn lẻ."""
    timeline, _, _ = _build_part_timeline_impl(project, scene_id, out_mp4=out_mp4)
    return timeline


def build_full_timeline(
    project: NzmProject,
    *,
    out_mp4: str | Path | None = None,
    audio_mode: str | None = None,
    include_audio: bool | None = None,
) -> dict[str, Any]:
    """Sinh dict timeline JSON đa cảnh kết hợp toàn bộ `project.scenes` theo thứ tự.

    - Gắn `effects` từ `project.metadata["scene_directives"][scene_id]` nếu hợp lệ.
    - CHỈ gắn `transition_in` cho `scenes[i]` với `i >= 1` khi:
      `0.05 <= duration <= 30.0`, `duration < min(prev_dur, cur_dur)` và hai chuyển cảnh
      liền kề trên cùng cảnh trước không chồng nhau (`t_in_prev + t_cur <= prev_dur`).
    """
    timeline_dir = project.project_dir / "timeline"
    width = _normalize_even_dim(project.settings.get("width", 1920), 1920)
    height = _normalize_even_dim(project.settings.get("height", 1080), 1080)
    fps = _normalize_fps(project.settings.get("fps", 30), 30)

    if out_mp4 is not None:
        out_path = Path(out_mp4)
        out_str = (
            _relative_posix(timeline_dir, out_path)
            if out_path.is_absolute()
            else out_path.as_posix()
        )
        if not out_str.lower().endswith(".mp4"):
            out_str += ".mp4"
    else:
        existing_final = str(project.artifacts.get("final_mp4") or "").strip()
        if existing_final and existing_final.lower().endswith(".mp4"):
            ef = Path(existing_final)
            resolved_ef = ef if ef.is_absolute() else (project.project_dir / ef)
            out_str = _relative_posix(timeline_dir, resolved_ef)
        else:
            out_str = "../renders/final.mp4"

    directives_map = project.metadata.get("scene_directives") or {}
    scenes_out: list[dict[str, Any]] = []
    durations: list[float] = []
    candidate_transitions: list[Any] = []
    bg_color = "#000000"

    for idx, scene in enumerate(project.scenes):
        sc_id = str(scene["id"])
        safe_id = _safe_filename(sc_id)
        segs = _scene_segments(project, scene)
        _, duration = _compute_scene_window(scene, segs)

        pt = scene.get("part_timeline")
        pt_dict = pt if isinstance(pt, dict) else {}
        if idx == 0:
            raw_bg = str(pt_dict.get("background") or "#000000").strip()
            if raw_bg == "blur" or re.fullmatch(r"#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", raw_bg):
                bg_color = raw_bg

        fit_mode = str(pt_dict.get("fit") or "contain").strip().lower()
        if fit_mode not in ("cover", "contain"):
            fit_mode = "contain"

        media_ref = _resolve_existing_media(project, scene, timeline_dir)
        if media_ref is not None:
            media_kind, media_path = media_ref
            scene_entry: dict[str, Any] = {
                media_kind: media_path,
                "duration": duration,
                "fit": fit_mode,
            }
            if media_kind == "video":
                try:
                    from_sec = max(0.0, float(pt_dict.get("from", 0.0) or 0.0))
                except (TypeError, ValueError):
                    from_sec = 0.0
                if from_sec > 0.0:
                    scene_entry["from"] = from_sec
        else:
            scene_entry = {
                "image": f"../cache/bg_{safe_id}.png",
                "duration": duration,
                "fit": "cover",
            }

        directive = directives_map.get(sc_id) if isinstance(directives_map, dict) else None
        if isinstance(directive, dict):
            raw_effects = directive.get("effects")
            if isinstance(raw_effects, list) and raw_effects:
                valid_effects = [
                    copy.deepcopy(eff)
                    for eff in raw_effects
                    if isinstance(eff, dict) and str(eff.get("op") or "").strip()
                ]
                if valid_effects:
                    scene_entry["effects"] = valid_effects
            candidate_transitions.append(directive.get("transition_in"))
        else:
            candidate_transitions.append(None)

        scenes_out.append(scene_entry)
        durations.append(duration)

    # Gắn transition_in CHỈ cho scenes[i >= 1], kiểm đủ ràng buộc spec.rs
    attached_dur = [0.0] * len(scenes_out)
    for i in range(1, len(scenes_out)):
        cand = candidate_transitions[i]
        if not isinstance(cand, dict):
            continue
        t_type = str(cand.get("type") or "").strip()
        if t_type not in _VALID_TRANSITIONS:
            continue
        try:
            t_dur = round(float(cand.get("duration", 0.0)), 3)
        except (TypeError, ValueError):
            continue
        prev_dur = durations[i - 1]
        cur_dur = durations[i]
        if t_dur < 0.05 or t_dur > 30.0:
            continue
        if t_dur >= min(prev_dur, cur_dur):
            continue
        if attached_dur[i - 1] + t_dur > prev_dur + 1e-9:
            continue
        scenes_out[i]["transition_in"] = {"type": t_type, "duration": t_dur}
        attached_dur[i] = t_dur

    timeline: dict[str, Any] = {
        "name": project.name or "Timeline",
        "output": out_str,
        "video": {
            "width": width,
            "height": height,
            "fps": fps,
            "background": bg_color,
        },
        "scenes": scenes_out,
    }

    final_srt = project.project_dir / "subtitles" / "final.srt"
    if final_srt.is_file():
        timeline["captions"] = {
            "srt": "../subtitles/final.srt",
            "font": "Arial",
            "size_px": 52,
            "y": 0.90,
            "backdrop": True,
            "karaoke": False,
        }

    resolved_mode = str(audio_mode or project.metadata.get("audio_mode") or "auto").strip().lower()
    want_audio = (include_audio is not False) and (resolved_mode != "silent")
    vocals_raw = str(project.artifacts.get("vocals_wav") or "").strip() if want_audio else ""
    if vocals_raw:
        vp = Path(vocals_raw)
        resolved_audio = vp if vp.is_absolute() else (project.project_dir / vp)
        if resolved_audio.is_file() and resolved_audio.suffix.lower() in _AUDIO_EXTS:
            timeline["audio"] = {
                "voice": _relative_posix(timeline_dir, resolved_audio),
            }

    return timeline


def write_final_srt(project: NzmProject) -> Path | None:
    """Ghi nguyên tử `subtitles/final.srt` từ toàn bộ `project.segments` theo mốc thời gian toàn cục."""
    ordered = sorted(
        project.segments,
        key=lambda s: (float(s.get("start", 0.0)), float(s.get("end", 0.0)), str(s["id"])),
    )
    entries: list[tuple[float, float, str]] = []
    for seg in ordered:
        text = str(seg.get("dst_text") or seg.get("src_text") or "").strip()
        if not text:
            continue
        start_s = max(0.0, float(seg.get("start", 0.0)))
        end_s = max(start_s + 0.05, float(seg.get("end", start_s)))
        entries.append((round(start_s, 3), round(end_s, 3), text))

    final_srt = project.project_dir / "subtitles" / "final.srt"
    if not entries:
        try:
            final_srt.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    _atomic_write_text(final_srt, _render_srt(entries))
    return final_srt


def verify_subtitles_sync(project: NzmProject) -> dict[str, Any]:
    """Kiểm tra `part_*.srt`, `final.srt` và đồ thị bẩn hiện tại có khớp nhau trước khi xuất hay không."""
    mismatches: list[dict[str, str]] = []
    for scene in project.scenes:
        sc_id = str(scene["id"])
        safe_id = _safe_filename(sc_id)
        segs = _scene_segments(project, scene)
        scene_start, duration = _compute_scene_window(scene, segs)
        entries = _build_scene_caption_entries(segs, scene_start, duration)
        if entries:
            expected = _render_srt(entries)
            srt_path = project.project_dir / "subtitles" / f"part_{safe_id}.srt"
            if not srt_path.is_file():
                mismatches.append({"file": str(srt_path), "reason": "missing_part_srt"})
            else:
                actual = srt_path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
                if actual != expected:
                    mismatches.append({"file": str(srt_path), "reason": "part_srt_out_of_sync"})

    ordered = sorted(
        project.segments,
        key=lambda s: (float(s.get("start", 0.0)), float(s.get("end", 0.0)), str(s["id"])),
    )
    global_entries: list[tuple[float, float, str]] = []
    for seg in ordered:
        text = str(seg.get("dst_text") or seg.get("src_text") or "").strip()
        if not text:
            continue
        start_s = max(0.0, float(seg.get("start", 0.0)))
        end_s = max(start_s + 0.05, float(seg.get("end", start_s)))
        global_entries.append((round(start_s, 3), round(end_s, 3), text))

    if global_entries:
        final_srt = project.project_dir / "subtitles" / "final.srt"
        expected_final = _render_srt(global_entries)
        if not final_srt.is_file():
            mismatches.append({"file": str(final_srt), "reason": "missing_final_srt"})
        else:
            actual_final = final_srt.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
            if actual_final != expected_final:
                mismatches.append({"file": str(final_srt), "reason": "final_srt_out_of_sync"})

    return {
        "ok": len(mismatches) == 0,
        "mismatches": mismatches,
        "dirty": project.dirty_report(),
        "rebuild_plan": plan_incremental_rebuild(project),
    }


def mix_segment_voices_to_wav(
    project: NzmProject,
    out_wav: str | Path | None = None,
    *,
    sample_rate: int = 24000,
) -> Path | None:
    """Ghép các file `.wav` của từng segment theo mốc `start` thành một track mono PCM16 bằng stdlib."""
    import wave

    clips: list[tuple[float, list[int], int]] = []
    max_end_s = 0.0
    for seg in project.segments:
        vf = str(seg.get("voice_file") or "").strip()
        if not vf:
            continue
        vp = Path(vf)
        resolved = vp if vp.is_absolute() else (project.project_dir / vp)
        if not resolved.is_file() or resolved.suffix.lower() != ".wav":
            continue
        with wave.open(str(resolved), "rb") as wf:
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)
        if sw != 2 or n_frames <= 0 or sr <= 0:
            continue
        samples_raw = struct.unpack(f"<{n_frames * ch}h", raw)
        if ch == 1:
            mono = list(samples_raw)
        else:
            mono = [
                int(sum(samples_raw[i : i + ch]) / ch)
                for i in range(0, len(samples_raw), ch)
            ]
        if sr != sample_rate and mono:
            target_len = max(1, int(round(len(mono) * (sample_rate / float(sr)))))
            resampled: list[int] = []
            for j in range(target_len):
                src_idx = min(len(mono) - 1, int(j * sr / sample_rate))
                resampled.append(mono[src_idx])
            mono = resampled
        start_s = max(0.0, float(seg.get("start", 0.0)))
        dur_s = len(mono) / float(sample_rate)
        max_end_s = max(max_end_s, start_s + dur_s, float(seg.get("end", 0.0)))
        clips.append((start_s, mono, len(mono)))

    if not clips:
        return None

    total_frames = max(int(round(max_end_s * sample_rate)) + int(0.1 * sample_rate), 1)
    mix_buf = [0] * total_frames
    for start_s, mono, length in clips:
        offset = max(0, int(round(start_s * sample_rate)))
        if offset + length > len(mix_buf):
            mix_buf.extend([0] * (offset + length - len(mix_buf)))
        for i, val in enumerate(mono):
            s = mix_buf[offset + i] + val
            if s > 32767:
                s = 32767
            elif s < -32768:
                s = -32768
            mix_buf[offset + i] = s

    target = Path(out_wav) if out_wav is not None else (project.project_dir / "assets" / "audio" / "vocals_mix.wav")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{len(mix_buf)}h", *mix_buf))
    os.replace(tmp, target)

    with project.lock():
        try:
            rel = target.resolve().relative_to(project.project_dir.resolve()).as_posix()
        except ValueError:
            rel = str(target)
        project.artifacts["vocals_wav"] = rel
        project.mark_step_clean("audio_mix")
        project.save()
    return target


def write_part_timelines(
    project: NzmProject,
    scene_ids: list[str] | None = None,
) -> list[Path]:
    """Ghi nguyên tử `timeline/part_<scene_id>.json` và cập nhật `scene["part_timeline"]`."""
    target_ids = (
        [str(sid) for sid in scene_ids]
        if scene_ids is not None
        else [str(sc["id"]) for sc in project.scenes]
    )

    written: list[Path] = []
    with project.lock():
        project.ensure_layout()
        timeline_dir = project.project_dir / "timeline"
        for sc_id in target_ids:
            scene = project._find_scene(sc_id)
            safe_id = _safe_filename(sc_id)
            timeline, caption_entries, fallback_bg_path = _build_part_timeline_impl(project, sc_id)

            if fallback_bg_path is not None and not fallback_bg_path.is_file():
                _atomic_write_bytes(fallback_bg_path, _encode_solid_png(16, 16, (0, 0, 0)))

            if caption_entries:
                srt_path = project.project_dir / "subtitles" / f"part_{safe_id}.srt"
                _atomic_write_text(srt_path, _render_srt(caption_entries))

            out_json = timeline_dir / f"part_{safe_id}.json"
            _atomic_write_json(out_json, timeline)
            scene["part_timeline"] = f"timeline/part_{safe_id}.json"
            written.append(out_json)

        project.save()
    return written


def _file_fingerprint(path: Path, *, max_full_hash_bytes: int = 32 * 1024 * 1024) -> str:
    """Tính vân tay nội dung nhanh nhưng nhạy thay đổi cho file đầu vào timeline."""
    import hashlib

    if not path.is_file():
        return "missing"
    try:
        st = path.stat()
        size = int(st.st_size)
        if size <= max_full_hash_bytes:
            h = hashlib.sha256()
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
            return f"sha256:{h.hexdigest()}:{size}"
        # File rất lớn (> 32 MB): kết hợp size + mtime_ns + SHA-256 của 1 MB đầu và 1 MB cuối.
        h = hashlib.sha256()
        sample = 1024 * 1024
        with open(path, "rb") as fh:
            h.update(fh.read(sample))
            if size > sample:
                fh.seek(max(0, size - sample))
                h.update(fh.read(sample))
        return f"fast:{size}:{int(st.st_mtime_ns)}:{h.hexdigest()}"
    except OSError:
        return "unreadable"


def resolve_timeline_output(timeline_path: str | Path) -> tuple[Path, dict[str, Any]]:
    """Đọc file timeline JSON và trả về `(đường_dẫn_MP4_thực_tế_đã_resolve, timeline_dict)`."""
    import json

    tp = Path(timeline_path).resolve()
    if not tp.is_file():
        raise FileNotFoundError(f"Không tìm thấy timeline: {tp}")
    data = json.loads(tp.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"Timeline không phải JSON object: {tp}")
    raw_out = str(data.get("output") or "").strip()
    if not raw_out:
        raise ValueError(f"Timeline thiếu trường 'output': {tp}")
    op = Path(raw_out)
    resolved = op.resolve() if op.is_absolute() else (tp.parent / op).resolve()
    return resolved, data


def _collect_rig_assets(rig_path: Path, seen: set[Path]) -> list[Path]:
    import json

    out: list[Path] = []
    rp = rig_path.resolve()
    if rp in seen:
        return out
    seen.add(rp)
    out.append(rp)
    if not rp.is_file():
        return out
    try:
        rig = json.loads(rp.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return out
    if not isinstance(rig, dict):
        return out
    base = rp.parent

    def _add_rel(val: Any) -> None:
        if isinstance(val, str) and val.strip():
            cand = Path(val.strip())
            full = cand.resolve() if cand.is_absolute() else (base / cand).resolve()
            if full not in seen:
                seen.add(full)
                out.append(full)

    skel = rig.get("skeleton")
    if isinstance(skel, dict):
        _add_rel(skel.get("library"))
        for bone in (skel.get("bones") or []):
            if isinstance(bone, dict):
                _add_rel(bone.get("image"))
    for pose in (rig.get("poses") or {}).values():
        if isinstance(pose, dict):
            _add_rel(pose.get("image"))
    eyes = rig.get("eyes")
    if isinstance(eyes, dict):
        _add_rel(eyes.get("open"))
        _add_rel(eyes.get("closed"))
    mouth = rig.get("mouth")
    if isinstance(mouth, dict):
        for k in ("closed", "half", "open", "round", "flat"):
            _add_rel(mouth.get(k))
    for expr in (rig.get("expressions") or {}).values():
        if isinstance(expr, dict):
            for grp in ("eyes", "mouth"):
                g = expr.get(grp)
                if isinstance(g, dict):
                    for v in g.values():
                        _add_rel(v)
    return out


def compute_timeline_input_hash(timeline_path: str | Path, backend: str = "auto") -> str:
    """Tính khóa băm phụ thuộc TOÀN BỘ nội dung timeline + mọi tài nguyên đầu vào (SRT/ảnh/audio/rig)."""
    import hashlib
    import json
    from .project import compute_hash

    tp = Path(timeline_path).resolve()
    if not tp.is_file():
        raise FileNotFoundError(f"Không tìm thấy timeline: {tp}")
    raw_bytes = tp.read_bytes()
    tl_sha = hashlib.sha256(raw_bytes).hexdigest()
    try:
        data = json.loads(raw_bytes.decode("utf-8-sig"))
    except json.JSONDecodeError:
        return compute_hash({"backend": str(backend).strip().lower(), "timeline_sha256": tl_sha, "inputs": []})

    base = tp.parent
    refs: list[Path] = []
    seen: set[Path] = set()

    def _add_ref(val: Any) -> None:
        if isinstance(val, str) and val.strip():
            cand = Path(val.strip())
            full = cand.resolve() if cand.is_absolute() else (base / cand).resolve()
            if full not in seen:
                seen.add(full)
                refs.append(full)

    if isinstance(data, dict):
        for sc in (data.get("scenes") or []):
            if isinstance(sc, dict):
                _add_ref(sc.get("image"))
                _add_ref(sc.get("video"))
        captions = data.get("captions")
        if isinstance(captions, dict):
            _add_ref(captions.get("srt"))
        audio = data.get("audio")
        if isinstance(audio, dict):
            _add_ref(audio.get("voice"))
            for clip in (audio.get("clips") or []):
                if isinstance(clip, dict):
                    _add_ref(clip.get("file"))
                    _add_ref(clip.get("visemes"))
        for ov in (data.get("overlays") or []):
            if isinstance(ov, dict):
                _add_ref(ov.get("image"))
        for er in (data.get("erase_regions") or []):
            if isinstance(er, dict):
                _add_ref(er.get("mask"))
                _add_ref(er.get("clean_plate"))
        anim = data.get("animation")
        if isinstance(anim, dict):
            for actor in (anim.get("actors") or []):
                if not isinstance(actor, dict):
                    continue
                rig_val = actor.get("rig")
                if isinstance(rig_val, str) and rig_val.strip():
                    cand = Path(rig_val.strip())
                    full_rig = cand.resolve() if cand.is_absolute() else (base / cand).resolve()
                    refs.extend(_collect_rig_assets(full_rig, seen))
                lip = actor.get("lip_sync")
                if isinstance(lip, dict):
                    _add_ref(lip.get("visemes"))

    inputs = sorted((p.as_posix(), _file_fingerprint(p)) for p in refs)
    return compute_hash({
        "backend": str(backend).strip().lower(),
        "timeline_sha256": tl_sha,
        "inputs": inputs,
    })
