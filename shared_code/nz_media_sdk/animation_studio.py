"""NZM 0.6 Animation Studio SDK (pure stdlib, 0% PyTorch / 0% CUDA).

Gồm 4 nhóm chức năng chính:
- **E0 — `AnimationLibrary` (`schema_version: 1`)**: kho nhân vật, động tác và mẫu cảnh ở cả
  cấp hệ thống (`<repo_root>/library/{characters,motions,scenes}/*.json`) và cấp dự án
  (`<project_dir>/{characters,assets/motions,scenes}/*.json`, ưu tiên ghi đè hệ thống).
- **E2 — Camera Director**: phân tích mật độ thoại, số người nói, nhấn cảm xúc (`!`, `?`)
  và vị trí nhân vật để tạo hiệu ứng camera hợp lệ 100% theo `crates/nz_timeline/src/spec.rs`.
- **E2 — Continuity Checker**: kiểm tra 5 quy tắc liên tục giữa hai cảnh liền kề.
- **E3 — Incremental Render Driver & A5 Blind Lip-Sync Review Harness**: chỉ render cảnh bẩn,
  giữ nguyên cảnh sạch, sinh trang HTML chấm mù A/B tất định và chấm điểm mở mù.
"""
from __future__ import annotations

import copy
import html
import json
import math
import os
import random
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from .incremental import (
    _VALID_TRANSITIONS,
    _atomic_write_text,
    _compute_scene_window,
    _relative_posix,
    _safe_filename,
    _scene_segments,
    plan_incremental_rebuild,
    write_part_timelines,
)
from .project import NzmProject, _atomic_write_json, _now_iso

SCHEMA_VERSION = 1

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DEFAULT_SYSTEM_LIBRARY = Path(__file__).resolve().parents[2] / "library"
_DEFAULT_NZM_EXE = Path(__file__).resolve().parents[2] / "dist" / "nzm.exe"

_KIND_SUBDIRS: dict[str, tuple[str, str]] = {
    "character": ("characters", "characters"),
    "motion": ("motions", "assets/motions"),
    "scene": ("scenes", "scenes"),
}

_VALID_SCOPES = ("all", "system", "project")
_VALID_BACKENDS = ("auto", "cpu", "gpu")

_EXPRESSION_WHIPLASH_PAIRS: frozenset[frozenset[str]] = frozenset(
    {
        frozenset(("sad", "happy")),
        frozenset(("angry", "whisper")),
        frozenset(("sad", "excited")),
        frozenset(("angry", "calm")),
    }
)


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def _normalize_tags(tags: list[str] | tuple[str, ...] | set[str] | None) -> list[str]:
    if not tags:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        t = str(raw).strip()
        if not t:
            continue
        key = t.casefold()
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out


def _read_json_file(path: Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8-sig") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Manifest JSON không phải object: {path}")
    return data


# ── E0: AnimationLibrary ──────────────────────────────────────────────────────
class AnimationLibrary:
    """Kho tài nguyên hoạt hình hai tầng (hệ thống + dự án) theo `schema_version: 1`."""

    def __init__(
        self,
        project_dir: str | Path | None = None,
        *,
        system_dir: str | Path | None = None,
    ) -> None:
        self.project_dir: Path | None = Path(project_dir) if project_dir is not None else None
        self.system_dir: Path = (
            Path(system_dir) if system_dir is not None else _DEFAULT_SYSTEM_LIBRARY
        )

    def _dir_for(self, kind: str, scope: str) -> Path:
        if kind not in _KIND_SUBDIRS:
            raise ValueError(f"Loại tài nguyên không hợp lệ: {kind!r} (chọn character|motion|scene)")
        sys_rel, proj_rel = _KIND_SUBDIRS[kind]
        if scope == "system":
            return self.system_dir / sys_rel
        if scope == "project":
            if self.project_dir is None:
                raise ValueError("Cần `project_dir` để truy cập hoặc ghi tài nguyên cấp `project`.")
            return self.project_dir / proj_rel
        raise ValueError(f"Phạm vi ghi không hợp lệ: {scope!r} (chọn system|project)")

    def _manifest_path(self, kind: str, item_id: str, scope: str) -> Path:
        safe = _safe_filename(item_id)
        return self._dir_for(kind, scope) / f"{safe}.json"

    def _write_manifest(self, kind: str, item_id: str, payload: dict[str, Any], scope: str) -> dict[str, Any]:
        target = self._manifest_path(kind, item_id, scope)
        _atomic_write_json(target, payload)
        out = copy.deepcopy(payload)
        out["scope"] = scope
        out["manifest_path"] = target.as_posix()
        return out

    def register_character(
        self,
        item_id: str,
        *,
        name: str,
        rig_path: str = "",
        voice_id: str = "mai_anh",
        tone: str = "goc",
        default_emotion: str = "neutral",
        scale: float = 1.0,
        tags: list[str] | None = None,
        scope: str = "project",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cid = str(item_id).strip()
        if not cid:
            raise ValueError("`item_id` của nhân vật không được rỗng.")
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "kind": "character",
            "id": cid,
            "name": str(name).strip() or cid,
            "rig_path": str(rig_path or ""),
            "voice_id": str(voice_id or "mai_anh"),
            "tone": str(tone or "goc"),
            "default_emotion": str(default_emotion or "neutral"),
            "scale": float(scale),
            "tags": _normalize_tags(tags),
            "updated_at": _now_iso(),
        }
        if extra:
            payload["extra"] = copy.deepcopy(extra)
        return self._write_manifest("character", cid, payload, scope)

    def register_motion(
        self,
        item_id: str,
        *,
        name: str,
        library_path: str = "",
        action_name: str = "",
        duration_s: float = 1.0,
        repeat: bool = False,
        ik_enabled: bool = False,
        tags: list[str] | None = None,
        scope: str = "project",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        mid = str(item_id).strip()
        if not mid:
            raise ValueError("`item_id` của động tác không được rỗng.")
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "kind": "motion",
            "id": mid,
            "name": str(name).strip() or mid,
            "library_path": str(library_path or ""),
            "action_name": str(action_name or mid),
            "duration_s": max(0.0, float(duration_s)),
            "repeat": bool(repeat),
            "ik_enabled": bool(ik_enabled),
            "tags": _normalize_tags(tags),
            "updated_at": _now_iso(),
        }
        if extra:
            payload["extra"] = copy.deepcopy(extra)
        return self._write_manifest("motion", mid, payload, scope)

    def register_scene_template(
        self,
        item_id: str,
        *,
        name: str,
        background: str = "",
        width: int = 1920,
        height: int = 1080,
        fps: int = 30,
        camera_preset: str = "hold",
        lighting: str = "daylight",
        location: str = "",
        actor_slots: list[dict[str, Any]] | None = None,
        tags: list[str] | None = None,
        scope: str = "project",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        tid = str(item_id).strip()
        if not tid:
            raise ValueError("`item_id` của mẫu cảnh không được rỗng.")
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "kind": "scene",
            "id": tid,
            "name": str(name).strip() or tid,
            "background": str(background or ""),
            "width": int(width),
            "height": int(height),
            "fps": int(fps),
            "camera_preset": str(camera_preset or "hold"),
            "lighting": str(lighting or "daylight"),
            "location": str(location or ""),
            "actor_slots": copy.deepcopy(list(actor_slots or [])),
            "tags": _normalize_tags(tags),
            "updated_at": _now_iso(),
        }
        if extra:
            payload["extra"] = copy.deepcopy(extra)
        return self._write_manifest("scene", tid, payload, scope)

    def _scan_scope(self, kind: str, scope: str) -> list[dict[str, Any]]:
        if scope == "project" and self.project_dir is None:
            return []
        folder = self._dir_for(kind, scope)
        if not folder.is_dir():
            return []
        entries: list[dict[str, Any]] = []
        for path in sorted(folder.glob("*.json")):
            try:
                data = _read_json_file(path)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            item_id = str(data.get("id") or path.stem).strip()
            if not item_id:
                continue
            data["id"] = item_id
            data.setdefault("kind", kind)
            data.setdefault("schema_version", SCHEMA_VERSION)
            data.setdefault("tags", [])
            data["scope"] = scope
            data["manifest_path"] = path.as_posix()
            entries.append(data)
        return entries

    def search(
        self,
        kind: str = "character",
        *,
        query: str = "",
        tags: list[str] | None = None,
        scope: str = "all",
    ) -> list[dict[str, Any]]:
        if kind not in _KIND_SUBDIRS:
            raise ValueError(f"Loại tài nguyên không hợp lệ: {kind!r} (chọn character|motion|scene)")
        if scope not in _VALID_SCOPES:
            raise ValueError(f"Phạm vi tìm kiếm không hợp lệ: {scope!r} (chọn all|system|project)")

        merged: dict[str, dict[str, Any]] = {}
        if scope in ("all", "system"):
            for entry in self._scan_scope(kind, "system"):
                merged[entry["id"]] = entry
        if scope in ("all", "project"):
            for entry in self._scan_scope(kind, "project"):
                # Project entries override system entries with the same id.
                merged[entry["id"]] = entry

        q = str(query or "").strip().casefold()
        required_tags = {str(t).strip().casefold() for t in (tags or []) if str(t).strip()}

        results: list[dict[str, Any]] = []
        for item_id in sorted(merged.keys()):
            item = merged[item_id]
            item_tags = {str(t).strip().casefold() for t in (item.get("tags") or []) if str(t).strip()}
            if required_tags and not required_tags.issubset(item_tags):
                continue
            if q:
                haystack_parts = [
                    item_id,
                    str(item.get("name") or ""),
                    str(item.get("location") or ""),
                    str(item.get("action_name") or ""),
                    " ".join(str(t) for t in (item.get("tags") or [])),
                ]
                haystack = " ".join(haystack_parts).casefold()
                if q not in haystack:
                    continue
            results.append(item)
        return results

    def get(self, kind: str, item_id: str, *, scope: str = "all") -> dict[str, Any] | None:
        target_id = str(item_id).strip()
        if not target_id:
            return None
        for item in self.search(kind, scope=scope):
            if item["id"] == target_id:
                return item
        return None

    def instantiate_scene_from_template(
        self,
        project: NzmProject,
        template_id: str,
        scene_id: str,
        *,
        segment_ids: list[str] | None = None,
        duration_s: float | None = None,
    ) -> dict[str, Any]:
        template = self.get("scene", template_id, scope="all")
        if template is None:
            raise KeyError(f"Không tìm thấy mẫu cảnh: {template_id}")

        sc_id = str(scene_id).strip()
        if not sc_id:
            raise ValueError("`scene_id` không được rỗng.")

        directive: dict[str, Any] = {
            "template_id": template["id"],
            "lighting": str(template.get("lighting") or "daylight"),
            "location": str(template.get("location") or ""),
            "camera_preset": str(template.get("camera_preset") or "hold"),
            "background": str(template.get("background") or ""),
            "actor_slots": copy.deepcopy(template.get("actor_slots") or []),
        }
        template_effects = template.get("effects")
        if not isinstance(template_effects, list) and isinstance(template.get("extra"), dict):
            template_effects = template["extra"].get("effects")
        if isinstance(template_effects, list) and template_effects:
            directive["effects"] = copy.deepcopy(template_effects)

        with project.lock():
            existing: dict[str, Any] | None = None
            for sc in project.scenes:
                if str(sc["id"]) == sc_id:
                    existing = sc
                    break

            if existing is None:
                pt: dict[str, Any] = {}
                if directive["background"]:
                    pt["image_path"] = directive["background"]
                if duration_s is not None:
                    pt["duration"] = max(0.1, round(float(duration_s), 3))
                existing = {
                    "id": sc_id,
                    "segment_ids": [str(s) for s in (segment_ids or [])],
                    "part_timeline": pt,
                    "render_part_path": "",
                    "hashes": {},
                }
                project.scenes.append(existing)
            else:
                if segment_ids is not None:
                    existing["segment_ids"] = [str(s) for s in segment_ids]
                if isinstance(existing.get("part_timeline"), dict):
                    if directive["background"]:
                        existing["part_timeline"]["image_path"] = directive["background"]
                    if duration_s is not None:
                        existing["part_timeline"]["duration"] = max(0.1, round(float(duration_s), 3))

            directives = project.metadata.setdefault("scene_directives", {})
            prev_dir = directives.get(sc_id)
            if isinstance(prev_dir, dict):
                merged = copy.deepcopy(prev_dir)
                merged.update(directive)
                directives[sc_id] = merged
            else:
                directives[sc_id] = directive

            project.save()

        return {
            "ok": True,
            "scene_id": sc_id,
            "template_id": template["id"],
            "segment_ids": list(existing.get("segment_ids") or []),
            "duration_s": (
                round(float(duration_s), 3) if duration_s is not None else None
            ),
            "directive": copy.deepcopy(directives[sc_id]),
        }


# ── E2: Camera Director (100% chuẩn crates/nz_timeline/src/spec.rs) ───────────
def _make_ken_burns(
    *,
    start_scale: float,
    end_scale: float,
    from_x: float,
    from_y: float,
    to_x: float,
    to_y: float,
    start: float,
    duration: float,
) -> dict[str, Any]:
    return {
        "op": "ken_burns",
        "start_scale": round(_clamp(start_scale, 0.2, 10.0), 3),
        "end_scale": round(_clamp(end_scale, 0.2, 10.0), 3),
        "from_x": round(_clamp(from_x, 0.0, 1.0), 3),
        "from_y": round(_clamp(from_y, 0.0, 1.0), 3),
        "to_x": round(_clamp(to_x, 0.0, 1.0), 3),
        "to_y": round(_clamp(to_y, 0.0, 1.0), 3),
        "start": round(max(0.0, float(start)), 3),
        "duration": round(_clamp(duration, 0.05, 36_000.0), 3),
    }


def _make_camera_shake(
    *,
    amplitude_px: float,
    start: float,
    duration: float,
) -> dict[str, Any]:
    return {
        "op": "camera_shake",
        "amplitude_px": round(_clamp(amplitude_px, 0.0, 400.0), 3),
        "start": round(max(0.0, float(start)), 3),
        "duration": round(_clamp(duration, 0.05, 60.0), 3),
    }


def _make_fade_in(*, duration: float, color: str = "#000000") -> dict[str, Any]:
    return {
        "op": "fade_in",
        "duration": round(_clamp(duration, 0.05, 60.0), 3),
        "color": color,
    }


def _make_transition_in(t_type: str, duration: float) -> dict[str, Any]:
    kind = t_type if t_type in _VALID_TRANSITIONS else "fade"
    return {
        "type": kind,
        "duration": round(_clamp(duration, 0.05, 30.0), 3),
    }


def _actor_focus(actors: list[dict[str, Any]] | None) -> tuple[float, float, float]:
    if not actors:
        return (0.5, 0.45, 1.0)
    xs: list[float] = []
    ys: list[float] = []
    scales: list[float] = []
    for actor in actors[:2]:
        if not isinstance(actor, dict):
            continue
        raw_x = actor.get("x_norm", actor.get("x", 0.5))
        raw_y = actor.get("y_norm", actor.get("y", 0.45))
        raw_s = actor.get("scale", 1.0)
        try:
            xs.append(_clamp(float(raw_x), 0.0, 1.0))
        except (TypeError, ValueError):
            xs.append(0.5)
        try:
            ys.append(_clamp(float(raw_y), 0.0, 1.0))
        except (TypeError, ValueError):
            ys.append(0.45)
        try:
            scales.append(max(0.1, float(raw_s)))
        except (TypeError, ValueError):
            scales.append(1.0)
    if not xs:
        return (0.5, 0.45, 1.0)
    return (
        round(sum(xs) / len(xs), 3),
        round(sum(ys) / len(ys), 3),
        round(max(scales), 3),
    )


def direct_scene_camera(
    project: NzmProject,
    scene_id: str,
    *,
    actors: list[dict[str, Any]] | None = None,
    scene_index: int = 0,
) -> dict[str, Any]:
    """Đạo diễn camera tất định cho một cảnh theo đúng định dạng `spec.rs`."""
    scene = project._find_scene(scene_id)
    sc_id = str(scene["id"])
    segs = _scene_segments(project, scene)
    scene_start, duration = _compute_scene_window(scene, segs)

    texts = [str(s.get("dst_text") or s.get("src_text") or "").strip() for s in segs]
    non_empty_texts = [t for t in texts if t]
    word_count = sum(len(t.split()) for t in non_empty_texts)
    dialogue_density = round(word_count / max(0.1, duration), 3)

    speakers: list[str] = []
    for seg in segs:
        sp = str(seg.get("speaker") or "").strip()
        if sp and sp not in speakers:
            speakers.append(sp)
    speaker_count = len(speakers)

    exclamation_count = sum(t.count("!") for t in non_empty_texts)
    question_count = sum(t.count("?") for t in non_empty_texts)

    effective_actors = actors if actors is not None else None
    actor_count = len(effective_actors) if effective_actors is not None else speaker_count
    fx, fy, max_scale = _actor_focus(effective_actors)

    if exclamation_count >= 1 and duration <= 4.0 and actor_count <= 1:
        shot_type = "reaction"
    elif actor_count >= 2:
        shot_type = "two_shot"
    elif dialogue_density >= 3.0 or question_count >= 1 or max_scale >= 1.15:
        shot_type = "closeup"
    elif dialogue_density >= 1.2 or len(non_empty_texts) >= 2:
        shot_type = "medium"
    else:
        shot_type = "wide"

    kb_dur = max(0.05, round(duration, 3))
    effects: list[dict[str, Any]] = []

    if scene_index == 0:
        fade_dur = min(0.6, max(0.05, round(duration * 0.2, 3)))
        effects.append(_make_fade_in(duration=fade_dur, color="#000000"))

    if shot_type == "wide":
        kb = _make_ken_burns(
            start_scale=1.0,
            end_scale=1.06,
            from_x=0.5,
            from_y=0.5,
            to_x=0.5,
            to_y=0.48,
            start=0.0,
            duration=kb_dur,
        )
    elif shot_type == "medium":
        kb = _make_ken_burns(
            start_scale=1.05,
            end_scale=1.12,
            from_x=0.5,
            from_y=0.48,
            to_x=fx,
            to_y=fy,
            start=0.0,
            duration=kb_dur,
        )
    elif shot_type == "closeup":
        kb = _make_ken_burns(
            start_scale=1.18,
            end_scale=1.28,
            from_x=fx,
            from_y=fy,
            to_x=fx,
            to_y=_clamp(fy - 0.03, 0.0, 1.0),
            start=0.0,
            duration=kb_dur,
        )
    elif shot_type == "two_shot":
        if effective_actors and len(effective_actors) >= 2:
            try:
                ax0 = _clamp(float(effective_actors[0].get("x_norm", effective_actors[0].get("x", 0.35))), 0.0, 1.0)
                ay0 = _clamp(float(effective_actors[0].get("y_norm", effective_actors[0].get("y", 0.48))), 0.0, 1.0)
                ax1 = _clamp(float(effective_actors[1].get("x_norm", effective_actors[1].get("x", 0.65))), 0.0, 1.0)
                ay1 = _clamp(float(effective_actors[1].get("y_norm", effective_actors[1].get("y", 0.48))), 0.0, 1.0)
            except (TypeError, ValueError):
                ax0, ay0, ax1, ay1 = 0.35, 0.48, 0.65, 0.48
        else:
            ax0, ay0, ax1, ay1 = 0.42, 0.48, 0.58, 0.48
        kb = _make_ken_burns(
            start_scale=1.04,
            end_scale=1.1,
            from_x=ax0,
            from_y=ay0,
            to_x=ax1,
            to_y=ay1,
            start=0.0,
            duration=kb_dur,
        )
    else:  # reaction
        kb = _make_ken_burns(
            start_scale=1.12,
            end_scale=1.25,
            from_x=0.5,
            from_y=0.46,
            to_x=fx,
            to_y=fy,
            start=0.0,
            duration=kb_dur,
        )
    effects.append(kb)

    if exclamation_count >= 1:
        shake_dur = min(0.5, max(0.05, round(duration * 0.25, 3)))
        shake_start = 0.0
        for seg in segs:
            txt = str(seg.get("dst_text") or seg.get("src_text") or "")
            if "!" in txt:
                raw_s = float(seg.get("start", scene_start)) - scene_start
                shake_start = _clamp(raw_s, 0.0, max(0.0, duration - shake_dur))
                break
        amp = min(18.0, 6.0 + 3.0 * exclamation_count)
        effects.append(
            _make_camera_shake(amplitude_px=amp, start=shake_start, duration=shake_dur)
        )

    transition_in: dict[str, Any] | None = None
    if scene_index >= 1:
        t_dur = min(0.5, round(duration * 0.2, 3))
        if t_dur >= 0.05:
            if shot_type == "reaction":
                t_type = "zoom_in"
            elif shot_type == "two_shot":
                t_type = "slide_left"
            else:
                t_type = "fade"
            transition_in = _make_transition_in(t_type, t_dur)

    return {
        "scene_id": sc_id,
        "scene_index": int(scene_index),
        "shot_type": shot_type,
        "effects": effects,
        "transition_in": transition_in,
        "metrics": {
            "duration": duration,
            "word_count": word_count,
            "dialogue_density": dialogue_density,
            "speaker_count": speaker_count,
            "exclamation_count": exclamation_count,
            "question_count": question_count,
            "focus": [fx, fy],
        },
    }


def apply_camera_direction_to_project(
    project: NzmProject,
    *,
    scene_ids: list[str] | None = None,
    actors_by_scene: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Áp đạo diễn camera vào `project.metadata["scene_directives"]` và lưu nguyên tử."""
    all_ids = [str(sc["id"]) for sc in project.scenes]
    index_map = {sc_id: idx for idx, sc_id in enumerate(all_ids)}
    if scene_ids is not None:
        targets = [str(sid) for sid in scene_ids]
        for sid in targets:
            if sid not in index_map:
                raise KeyError(f"Không tìm thấy scene: {sid}")
    else:
        targets = list(all_ids)

    durations: list[float] = []
    for sc in project.scenes:
        _, dur = _compute_scene_window(sc, _scene_segments(project, sc))
        durations.append(dur)

    updated: list[str] = []
    results: dict[str, dict[str, Any]] = {}

    with project.lock():
        directives_root = project.metadata.setdefault("scene_directives", {})
        for sc_id in targets:
            idx = index_map[sc_id]
            actors = (actors_by_scene or {}).get(sc_id)
            direction = direct_scene_camera(
                project, sc_id, actors=actors, scene_index=idx
            )
            tr = direction.get("transition_in")
            if idx >= 1 and isinstance(tr, dict):
                limit = min(durations[idx - 1], durations[idx])
                safe_dur = round(min(float(tr["duration"]), max(0.0, limit - 0.05)), 3)
                if safe_dur >= 0.05 and safe_dur < limit:
                    tr["duration"] = safe_dur
                else:
                    direction["transition_in"] = None
            elif idx == 0:
                direction["transition_in"] = None

            existing_dir = directives_root.get(sc_id)
            merged = copy.deepcopy(existing_dir) if isinstance(existing_dir, dict) else {}
            merged["shot_type"] = direction["shot_type"]
            merged["effects"] = copy.deepcopy(direction["effects"])
            merged["transition_in"] = copy.deepcopy(direction["transition_in"])
            merged["camera_metrics"] = copy.deepcopy(direction["metrics"])
            directives_root[sc_id] = merged

            updated.append(sc_id)
            results[sc_id] = direction

        project.save()

    return {
        "ok": True,
        "updated_scenes": updated,
        "directives": results,
    }


# ── E2: Continuity Checker ────────────────────────────────────────────────────
def _derive_scene_states(project: NzmProject) -> list[dict[str, Any]]:
    directives = project.metadata.get("scene_directives") or {}
    states: list[dict[str, Any]] = []
    for sc in project.scenes:
        sc_id = str(sc["id"])
        d = directives.get(sc_id) if isinstance(directives, dict) else {}
        if not isinstance(d, dict):
            d = {}
        raw_actors = d.get("actors")
        if not isinstance(raw_actors, list):
            raw_actors = d.get("actor_slots")
        actors: list[dict[str, Any]] = []
        if isinstance(raw_actors, list):
            for a in raw_actors:
                if isinstance(a, dict) and str(a.get("id") or a.get("actor_id") or "").strip():
                    item = copy.deepcopy(a)
                    item["id"] = str(a.get("id") or a.get("actor_id")).strip()
                    actors.append(item)
        else:
            seen_sp: set[str] = set()
            for seg in _scene_segments(project, sc):
                sp = str(seg.get("speaker") or "").strip()
                if sp and sp not in seen_sp:
                    seen_sp.add(sp)
                    actors.append({"id": sp})
        states.append(
            {
                "scene_id": sc_id,
                "location": str(d.get("location") or ""),
                "lighting": str(d.get("lighting") or ""),
                "transition_cut": bool(d.get("transition_cut", False)),
                "actors": actors,
            }
        )
    return states


def _to_float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def check_continuity(
    project: NzmProject,
    *,
    scene_states: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Kiểm tra 5 quy tắc liên tục hình ảnh giữa các cảnh liền kề."""
    states = list(scene_states) if scene_states is not None else _derive_scene_states(project)
    width = float(project.settings.get("width", 1920) or 1920)
    issues: list[dict[str, Any]] = []

    for idx in range(1, len(states)):
        prev = states[idx - 1]
        curr = states[idx]
        prev_id = str(prev.get("scene_id") or f"scene_{idx - 1}")
        curr_id = str(curr.get("scene_id") or f"scene_{idx}")
        prev_loc = str(prev.get("location") or "").strip()
        curr_loc = str(curr.get("location") or "").strip()
        prev_light = str(prev.get("lighting") or "").strip()
        curr_light = str(curr.get("lighting") or "").strip()
        is_cut = bool(curr.get("transition_cut", False))

        same_location = (
            (bool(prev_loc) and bool(curr_loc) and prev_loc.casefold() == curr_loc.casefold())
            or (not prev_loc and not curr_loc)
        )
        explicit_same_location = (
            bool(prev_loc) and bool(curr_loc) and prev_loc.casefold() == curr_loc.casefold()
        )

        # Rule 4: lighting_mismatch
        if (
            explicit_same_location
            and prev_light
            and curr_light
            and prev_light.casefold() != curr_light.casefold()
            and not is_cut
        ):
            issues.append(
                {
                    "code": "lighting_mismatch",
                    "severity": "error",
                    "prev_scene": prev_id,
                    "scene_id": curr_id,
                    "actor_id": "",
                    "message": (
                        f"Ánh sáng đổi từ '{prev_light}' sang '{curr_light}' tại cùng địa điểm "
                        f"'{curr_loc}' mà không có transition_cut."
                    ),
                }
            )

        prev_actors: dict[str, dict[str, Any]] = {}
        for a in prev.get("actors") or []:
            if isinstance(a, dict) and str(a.get("id") or "").strip():
                prev_actors[str(a["id"]).strip()] = a

        for curr_a in curr.get("actors") or []:
            if not isinstance(curr_a, dict):
                continue
            aid = str(curr_a.get("id") or "").strip()
            if not aid or aid not in prev_actors:
                continue
            prev_a = prev_actors[aid]

            # Rule 1: facing_flip_without_turn
            p_face = str(prev_a.get("facing") or "").strip().casefold()
            c_face = str(curr_a.get("facing") or "").strip().casefold()
            has_turn = bool(curr_a.get("turned") or curr_a.get("turn"))
            if same_location and not is_cut and not has_turn and p_face and c_face and p_face != c_face:
                issues.append(
                    {
                        "code": "facing_flip_without_turn",
                        "severity": "warning",
                        "prev_scene": prev_id,
                        "scene_id": curr_id,
                        "actor_id": aid,
                        "message": f"Nhân vật '{aid}' đổi hướng '{p_face}' → '{c_face}' không có động tác quay.",
                    }
                )

            # Rule 2: position_teleport
            px = _to_float_or_none(prev_a.get("x"))
            py = _to_float_or_none(prev_a.get("y"))
            cx = _to_float_or_none(curr_a.get("x"))
            cy = _to_float_or_none(curr_a.get("y"))
            if same_location and not is_cut and None not in (px, py, cx, cy):
                assert px is not None and py is not None and cx is not None and cy is not None
                is_normalized = all(abs(v) <= 1.5 for v in (px, py, cx, cy))
                threshold = 0.35 if is_normalized else 0.35 * width
                dist = math.hypot(cx - px, cy - py)
                if dist > threshold:
                    issues.append(
                        {
                            "code": "position_teleport",
                            "severity": "warning",
                            "prev_scene": prev_id,
                            "scene_id": curr_id,
                            "actor_id": aid,
                            "distance": round(dist, 4),
                            "threshold": round(threshold, 4),
                            "message": (
                                f"Nhân vật '{aid}' dịch chuyển {dist:.3f} (> ngưỡng {threshold:.3f}) "
                                f"từ {prev_id} sang {curr_id}."
                            ),
                        }
                    )

            # Rule 3: expression_whiplash
            p_expr = str(prev_a.get("expression") or "").strip().casefold()
            c_expr = str(curr_a.get("expression") or "").strip().casefold()
            if (
                not is_cut
                and p_expr
                and c_expr
                and p_expr != c_expr
                and frozenset((p_expr, c_expr)) in _EXPRESSION_WHIPLASH_PAIRS
            ):
                issues.append(
                    {
                        "code": "expression_whiplash",
                        "severity": "warning",
                        "prev_scene": prev_id,
                        "scene_id": curr_id,
                        "actor_id": aid,
                        "message": f"Nhân vật '{aid}' đổi biểu cảm đột ngột '{p_expr}' → '{c_expr}'.",
                    }
                )

            # Rule 5: rig_or_costume_drift
            p_rig = str(prev_a.get("rig") or "").strip()
            c_rig = str(curr_a.get("rig") or "").strip()
            p_var = str(prev_a.get("variant") or "").strip()
            c_var = str(curr_a.get("variant") or "").strip()
            rig_changed = bool(p_rig and c_rig and p_rig != c_rig)
            var_changed = bool(p_var and c_var and p_var != c_var)
            if same_location and not is_cut and (rig_changed or var_changed):
                detail_parts: list[str] = []
                if rig_changed:
                    detail_parts.append(f"rig '{p_rig}' → '{c_rig}'")
                if var_changed:
                    detail_parts.append(f"variant '{p_var}' → '{c_var}'")
                issues.append(
                    {
                        "code": "rig_or_costume_drift",
                        "severity": "error",
                        "prev_scene": prev_id,
                        "scene_id": curr_id,
                        "actor_id": aid,
                        "message": f"Nhân vật '{aid}' bị lệch {', '.join(detail_parts)} không có transition_cut.",
                    }
                )

    errors = sum(1 for item in issues if item["severity"] == "error")
    warnings = sum(1 for item in issues if item["severity"] == "warning")
    return {
        "ok": len(issues) == 0,
        "issue_count": len(issues),
        "errors": errors,
        "warnings": warnings,
        "issues": issues,
        "scenes_checked": len(states),
    }


# ── E3: Incremental Render Driver ─────────────────────────────────────────────
def _default_nzm_render(nzm_exe: Path, timeline_json: Path, out_mp4: Path, backend: str) -> dict[str, Any]:
    if not nzm_exe.is_file():
        raise FileNotFoundError(f"Không tìm thấy nzm.exe: {nzm_exe}")
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [str(nzm_exe), "run", str(timeline_json), "--backend", backend, "--json"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )
    stdout = ""
    stderr = ""
    try:
        stdout, stderr = proc.communicate()
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.stderr is not None:
            proc.stderr.close()

    if proc.returncode != 0:
        raise RuntimeError(
            f"nzm run thất bại (code={proc.returncode}, backend={backend}): "
            f"{stderr.strip() or stdout.strip()}"
        )
    parsed: dict[str, Any] = {}
    if stdout.strip():
        try:
            maybe = json.loads(stdout.strip())
            if isinstance(maybe, dict):
                parsed = maybe
        except json.JSONDecodeError:
            parsed = {"raw_stdout": stdout.strip()}
    parsed.setdefault("returncode", proc.returncode)
    parsed.setdefault("out_mp4", str(out_mp4))
    return parsed


def run_incremental_render_plan(
    project: NzmProject,
    *,
    render_fn: Callable[[Path, Path, str], dict[str, Any]] | None = None,
    nzm_exe: str | Path | None = None,
    backend: str = "auto",
    write_timelines: bool = True,
) -> dict[str, Any]:
    """Chạy kế hoạch dựng gia tăng: CHỈ render cảnh bẩn, giữ nguyên cảnh sạch."""
    be = str(backend).strip().lower()
    if be not in _VALID_BACKENDS:
        raise ValueError(f"Backend không hợp lệ: {backend!r} (chọn auto|cpu|gpu)")

    plan = plan_incremental_rebuild(project)
    rebuild_scenes = list(plan["rebuild_scenes"])
    reuse_scenes = list(plan["reuse_scenes"])
    saved_ratio = float(plan["saved_scenes_ratio"])

    if write_timelines and rebuild_scenes:
        write_part_timelines(project, scene_ids=rebuild_scenes)

    exe_path = Path(nzm_exe) if nzm_exe is not None else _DEFAULT_NZM_EXE
    runner: Callable[[Path, Path, str], dict[str, Any]]
    if render_fn is not None:
        runner = render_fn
    else:
        def _bound_runner(tl: Path, out: Path, b: str) -> dict[str, Any]:
            return _default_nzm_render(exe_path, tl, out, b)

        runner = _bound_runner

    per_scene_ms: dict[str, float] = {}
    rendered_scenes: list[str] = []

    if rebuild_scenes:
        with project.lock():
            render_stats = project.metadata.setdefault("render_stats", {})
            for sc_id in rebuild_scenes:
                scene = project._find_scene(sc_id)
                safe_id = _safe_filename(sc_id)
                pt = scene.get("part_timeline")
                if isinstance(pt, str) and pt.strip():
                    tl_path = Path(pt.strip())
                    if not tl_path.is_absolute():
                        tl_path = project.project_dir / tl_path
                else:
                    tl_path = project.project_dir / "timeline" / f"part_{safe_id}.json"

                existing_part = str(scene.get("render_part_path") or "").strip()
                if existing_part:
                    ep = Path(existing_part)
                    out_mp4 = ep if ep.is_absolute() else (project.project_dir / ep)
                else:
                    out_mp4 = project.project_dir / "renders" / f"part_{safe_id}.mp4"

                t0 = time.perf_counter()
                runner(tl_path, out_mp4, be)
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

                per_scene_ms[sc_id] = elapsed_ms
                rendered_scenes.append(sc_id)
                scene["render_part_path"] = _relative_posix(project.project_dir, out_mp4)
                render_stats[sc_id] = {"elapsed_ms": elapsed_ms, "backend": be}
                project.mark_step_clean("render_part", scene_id=sc_id)

            project.save()

    stats_map = project.metadata.get("render_stats") or {}
    known_values = [
        float(v["elapsed_ms"])
        for v in stats_map.values()
        if isinstance(v, dict) and _to_float_or_none(v.get("elapsed_ms")) is not None
    ]
    avg_ms = (sum(known_values) / len(known_values)) if known_values else 0.0
    estimated_saved_ms = 0.0
    for sc_id in reuse_scenes:
        rec = stats_map.get(sc_id) if isinstance(stats_map, dict) else None
        if isinstance(rec, dict) and _to_float_or_none(rec.get("elapsed_ms")) is not None:
            estimated_saved_ms += float(rec["elapsed_ms"])
        else:
            estimated_saved_ms += avg_ms

    return {
        "ok": True,
        "backend": be,
        "rendered_scenes": rendered_scenes,
        "reused_scenes": reuse_scenes,
        "saved_scenes_ratio": saved_ratio,
        "total_render_ms": round(sum(per_scene_ms.values()), 3),
        "per_scene_ms": per_scene_ms,
        "estimated_saved_ms": round(estimated_saved_ms, 3),
    }


# ── E3: A5 Blind Lip-Sync Review Harness ──────────────────────────────────────
def _pick_pair_src(pair: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        val = pair.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return ""


def generate_a5_blind_review_sheet(
    pairs: list[dict[str, Any]],
    *,
    out_html: str | Path,
    seed: int = 42,
) -> dict[str, Any]:
    """Sinh trang HTML chấm mù A5 vs A2 tất định theo `seed`."""
    rng = random.Random(int(seed))
    key_map: dict[str, dict[str, str]] = {}
    cards_html: list[str] = []

    for idx, pair in enumerate(pairs, 1):
        pair_id = str(pair.get("id") or f"pair_{idx:02d}").strip()
        label = str(pair.get("label") or pair.get("title") or pair_id).strip()
        note = str(pair.get("note") or "").strip()
        a5_src = _pick_pair_src(pair, ("a5_src", "a5_video", "a5"))
        a2_src = _pick_pair_src(pair, ("a2_src", "a2_video", "a2"))

        a5_on_left = rng.choice((True, False))
        if a5_on_left:
            left_label, right_label = "A5", "A2"
            left_src, right_src = a5_src, a2_src
        else:
            left_label, right_label = "A2", "A5"
            left_src, right_src = a2_src, a5_src

        key_map[pair_id] = {"left": left_label, "right": right_label}
        esc_id = html.escape(pair_id, quote=True)
        esc_label = html.escape(label)
        esc_left = html.escape(left_src, quote=True)
        esc_right = html.escape(right_src, quote=True)
        note_html = f'<p class="note">{html.escape(note)}</p>' if note else ""

        cards_html.append(
            f"""
    <section class="pair" data-pair-id="{esc_id}">
      <h2>{idx}. {esc_label} <small>({html.escape(pair_id)})</small></h2>
      {note_html}
      <div class="grid">
        <div class="col">
          <div class="tag">Clip Trái (Left)</div>
          <video controls preload="metadata" src="{esc_left}"></video>
        </div>
        <div class="col">
          <div class="tag">Clip Phải (Right)</div>
          <video controls preload="metadata" src="{esc_right}"></video>
        </div>
      </div>
      <div class="votes">
        <label><input type="radio" name="vote_{esc_id}" value="left"> Trái tự nhiên hơn</label>
        <label><input type="radio" name="vote_{esc_id}" value="right"> Phải tự nhiên hơn</label>
        <label><input type="radio" name="vote_{esc_id}" value="tie"> Hòa (tương đương)</label>
      </div>
    </section>"""
        )

    doc = f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8">
  <title>Phiếu chấm mù khẩu hình A5 vs A2</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 24px; background: #12151a; color: #e8edf2; }}
    h1 {{ margin-top: 0; font-size: 22px; }}
    .meta {{ color: #9fb0c3; margin-bottom: 18px; }}
    .pair {{ background: #1a1f27; border: 1px solid #2b3441; border-radius: 10px; padding: 16px; margin-bottom: 16px; }}
    .pair h2 {{ margin: 0 0 8px 0; font-size: 16px; }}
    .note {{ color: #a7b6c8; font-size: 13px; margin: 0 0 10px 0; }}
    .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }}
    .col video {{ width: 100%; border-radius: 6px; background: #000; }}
    .tag {{ font-size: 13px; font-weight: 600; margin-bottom: 6px; color: #cfd8e3; }}
    .votes {{ margin-top: 12px; display: flex; gap: 18px; font-size: 14px; }}
    button {{ background: #2b7fff; color: #fff; border: 0; border-radius: 6px; padding: 10px 16px; font-size: 14px; cursor: pointer; }}
    pre {{ background: #0d1014; padding: 12px; border-radius: 6px; overflow: auto; }}
  </style>
</head>
<body>
  <h1>Phiếu chấm mù khẩu hình (Blind Review A/B)</h1>
  <p class="meta">Số cặp: {len(pairs)} — Seed: {int(seed)} — Nhãn A5/A2 đã được tráo ngẫu nhiên tất định.</p>
  {"".join(cards_html)}
  <button type="button" onclick="exportVotes()">Xuất JSON phiếu chấm</button>
  <pre id="out"></pre>
  <script>
    function exportVotes() {{
      const votes = {{}};
      document.querySelectorAll('.pair').forEach(sec => {{
        const id = sec.dataset.pairId;
        const checked = sec.querySelector('input[type=radio]:checked');
        if (checked) votes[id] = checked.value;
      }});
      document.getElementById('out').textContent = JSON.stringify(votes, null, 2);
    }}
  </script>
</body>
</html>
"""
    out_path = Path(out_html)
    _atomic_write_text(out_path, doc)
    return {
        "ok": True,
        "html_path": out_path.as_posix(),
        "pair_count": len(pairs),
        "key_map": key_map,
    }


def score_a5_blind_review(
    votes: dict[str, str],
    key_map: dict[str, dict[str, str]],
    *,
    target_passes: int = 15,
) -> dict[str, Any]:
    """Mở mù phiếu chấm và tính kết quả đạt/chưa đạt theo ngưỡng `target_passes`."""
    a5_wins = 0
    a2_wins = 0
    ties = 0
    missing = 0
    invalid = 0
    details: dict[str, str] = {}

    for pair_id, mapping in key_map.items():
        if pair_id not in votes or str(votes.get(pair_id) or "").strip() == "":
            missing += 1
            details[pair_id] = "missing"
            continue
        choice = str(votes[pair_id]).strip().lower()
        if choice == "tie":
            ties += 1
            details[pair_id] = "tie"
        elif choice in ("left", "right"):
            winner = str(mapping.get(choice) or "").strip().upper()
            if winner == "A5":
                a5_wins += 1
                details[pair_id] = "A5"
            elif winner == "A2":
                a2_wins += 1
                details[pair_id] = "A2"
            else:
                invalid += 1
                details[pair_id] = "invalid"
        else:
            invalid += 1
            details[pair_id] = "invalid"

    total_pairs = len(key_map)
    decided = a5_wins + a2_wins + ties
    target = int(target_passes)
    return {
        "ok": True,
        "passed": a5_wins >= target,
        "target_passes": target,
        "total_pairs": total_pairs,
        "decided": decided,
        "a5_wins": a5_wins,
        "a2_wins": a2_wins,
        "ties": ties,
        "missing": missing,
        "invalid": invalid,
        "pass_rate": round(a5_wins / max(1, total_pairs), 4),
        "details": details,
    }
