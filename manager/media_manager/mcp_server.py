"""MCP Server hợp nhất (stdio) cho toàn bộ hệ sinh thái nZ Media (C0, C1, C2, C3).

Đăng ký đầy đủ 12 công cụ chuẩn:
- 6 công cụ lõi (`C1`): `nzm_project`, `nzm_assets`, `nzm_transcribe`,
  `nzm_translate`, `nzm_tts`, `nzm_queue`.
- 6 công cụ hoạt hình & QA (`C2`): `nzm_character`, `nzm_animation`,
  `nzm_timeline`, `nzm_preview`, `nzm_render`, `nzm_quality_check`.

Kỷ luật an toàn:
- Tôn trọng công tắc tổng `data/_system/ai_control.json` (nếu tồn tại).
- Khóa chặt đường dẫn qua `_guard_path()` (chặn thoát thư mục gốc / traversal).
- Giữ nguyên nguyên tắc Zero-CUDA và không tự hạ `--backend gpu` về CPU.
- Các tác vụ nặng được đẩy qua `ProductionQueue` + `ResourceGovernor` để MCP không treo.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

_MANAGER_DIR = Path(__file__).resolve().parents[1]
_ROOT_DIR = _MANAGER_DIR.parent
_SHARED_CODE = _ROOT_DIR / "shared_code"
for _p in (str(_MANAGER_DIR), str(_SHARED_CODE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

from media_manager import paths, resources, runtime, sql2_bridge  # noqa: E402
from media_manager.queue import QUEUE as _DEFAULT_QUEUE, ProductionQueue  # noqa: E402
from nz_media_sdk import incremental, project as project_sdk  # noqa: E402
from nz_media_sdk.project import NzmProject  # noqa: E402

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_QUEUE_OVERRIDE: ProductionQueue | None = None
_TRANSLATOR_OVERRIDE: Any = None

mcp = MCPServer(
    "nZ Media",
    instructions=(
        "nZ Media MCP Server hợp nhất (0% PyTorch / 0% CUDA): điều phối dự án *.nzmproject, "
        "tài nguyên, ASR/Dịch/TTS tiếng Việt, hàng đợi sản xuất bền vững (DAG + SQLite WAL), "
        "nhân vật, timeline hoạt hình A8, preview/render qua nzm.exe, kiểm tra chất lượng QA "
        "và đồng bộ hai chiều với kho nZ SQL 2."
    ),
)

_TOOL_NAMES: tuple[str, ...] = (
    "nzm_project",
    "nzm_assets",
    "nzm_transcribe",
    "nzm_translate",
    "nzm_tts",
    "nzm_queue",
    "nzm_character",
    "nzm_animation",
    "nzm_timeline",
    "nzm_preview",
    "nzm_render",
    "nzm_quality_check",
)


def set_queue_override(queue: ProductionQueue | None) -> None:
    """Cho phép unit test trỏ sang hàng đợi SQLite cô lập mà không chạm dữ liệu thật."""
    global _QUEUE_OVERRIDE
    _QUEUE_OVERRIDE = queue


def set_translator_override(fn: Any) -> None:
    """Cho phép cấu hình bộ dịch thật tùy chỉnh `(segments, glossary, src_lang, dst_lang) -> {seg_id: dst_text}`."""
    global _TRANSLATOR_OVERRIDE
    _TRANSLATOR_OVERRIDE = fn


def _vision_ai_translate_segments(
    segments: list[dict[str, Any]],
    glossary: dict[str, Any],
    src_lang: str,
    dst_lang: str,
) -> dict[str, str]:
    vision_root = _SHARED_CODE / "nZ_VisionAI"
    if str(vision_root) not in sys.path:
        sys.path.insert(0, str(vision_root))
    from nzvision import client as vision_client

    items = [{"id": str(s["id"]), "text": str(s.get("src_text") or "")} for s in segments]
    prompt = (
        f"Dịch các câu sau từ '{src_lang}' sang '{dst_lang}' (giữ đúng tên riêng theo từ điển).\n"
        f"Từ điển: {json.dumps(glossary, ensure_ascii=False)}\n"
        "Trả về JSON object dạng {\"translations\": {\"<id>\": \"<ban_dich>\"}}.\n"
        f"Câu gốc: {json.dumps(items, ensure_ascii=False)}"
    )
    res = vision_client.chat_text(prompt, json_mode=True)
    if not isinstance(res, dict):
        raise RuntimeError("Phản hồi dịch từ nZ VisionAI không phải JSON object.")
    mapping = res.get("translations") if isinstance(res.get("translations"), dict) else res
    return {str(k): str(v).strip() for k, v in mapping.items()}


def _resolve_translator() -> tuple[str, Any]:
    if _TRANSLATOR_OVERRIDE is not None:
        return "custom", _TRANSLATOR_OVERRIDE
    vision_root = _SHARED_CODE / "nZ_VisionAI"
    if vision_root.is_dir():
        try:
            if str(vision_root) not in sys.path:
                sys.path.insert(0, str(vision_root))
            from nzvision import server as vision_server
            st = vision_server.status()
            if isinstance(st, dict) and st.get("running"):
                return "vision_ai", _vision_ai_translate_segments
        except Exception:
            pass
    return "unavailable", None


def _ensure_mcp_handlers(q: ProductionQueue) -> None:
    def _translate_project_handler(ctx: Any) -> dict[str, Any]:
        ctx.check_cancelled()
        provider, fn = _resolve_translator()
        if fn is None:
            raise RuntimeError(
                "Bộ dịch thật chưa sẵn sàng (nZ VisionAI chưa chạy và chưa cấu hình bộ dịch ngoài)."
            )
        pdir = Path(str(ctx.payload["project_dir"]))
        src_lang = str(ctx.payload.get("src_lang") or "auto")
        dst_lang = str(ctx.payload.get("dst_lang") or "vi")
        proj = NzmProject.open(pdir)
        pending = [
            s for s in proj.segments
            if str(s.get("src_text") or "").strip()
        ]
        if not pending:
            raise RuntimeError("Dự án không có câu nguồn nào để dịch.")
        translated_map = fn(pending, dict(proj.glossary), src_lang, dst_lang)
        if not isinstance(translated_map, dict):
            raise RuntimeError("Bộ dịch trả về dữ liệu không hợp lệ (cần dict {id: dst_text}).")
        out_segments: list[dict[str, Any]] = []
        missing_ids: list[str] = []
        with proj.lock():
            for seg in pending:
                sid = str(seg["id"])
                dst = str(translated_map.get(sid) or "").strip()
                if not dst:
                    missing_ids.append(sid)
                    continue
                proj.update_segment_text(sid, dst_text=dst)
                out_segments.append({
                    "id": sid,
                    "src_text": str(seg.get("src_text") or ""),
                    "dst_text": dst,
                })
            if missing_ids:
                raise RuntimeError(f"Bản dịch thiếu câu cho ID: {', '.join(missing_ids)}")
            proj.save(snapshot_history=True)
        out_p = Path(ctx.output_path) if ctx.output_path else (proj.project_dir / "subtitles" / "translated.json")
        out_p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "provider": provider,
            "src_lang": src_lang,
            "dst_lang": dst_lang,
            "segments": out_segments,
        }
        tmp = out_p.with_name(out_p.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, out_p)
        # Đọc lại kiểm chứng JSON hợp lệ và đủ mã câu
        check_data = json.loads(out_p.read_text(encoding="utf-8"))
        if len(check_data.get("segments") or []) != len(pending):
            raise RuntimeError("Kiểm chứng translated.json thất bại: số câu không khớp.")
        ctx.progress(100)
        return {"ok": True, "provider": provider, "translated_count": len(out_segments), "output_path": str(out_p)}

    q.register_handler("translate_project", _translate_project_handler)


def get_queue() -> ProductionQueue:
    q = _QUEUE_OVERRIDE if _QUEUE_OVERRIDE is not None else _DEFAULT_QUEUE
    _ensure_mcp_handlers(q)
    return q


def _json_ok(payload: dict[str, Any]) -> str:
    data = dict(payload)
    data.setdefault("ok", True)
    return json.dumps(data, ensure_ascii=False)


def _json_err(exc: Exception | str, *, code: str = "error") -> str:
    return json.dumps({"ok": False, "error": str(exc), "code": code}, ensure_ascii=False)


def _check_ai_control(tool_name: str = "") -> None:
    """Tôn trọng công tắc tổng AI Control trong `data/_system/ai_control.json` (nếu có)."""
    cands: list[Path] = []
    env_root = os.environ.get("NZ_MEDIA_ROOT", "").strip()
    if env_root:
        cands.append(Path(env_root) / "data" / "_system" / "ai_control.json")
    cands.append(paths.SYSTEM_DATA_DIR / "ai_control.json")
    cfg_path = next((c for c in cands if c.is_file()), None)
    if cfg_path is None:
        return
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(cfg, dict):
        return
    if cfg.get("enabled") is False:
        raise RuntimeError("[BỊ CHẶN bởi AI Control] Công tắc tổng AI Control đang TẮT.")
    if cfg.get("paused") is True:
        raise RuntimeError("[BỊ CHẶN bởi AI Control] AI Control đang tạm dừng.")
    disabled = cfg.get("disabled_tools") or []
    if tool_name and isinstance(disabled, list) and tool_name in disabled:
        raise RuntimeError(f"[BỊ CHẶN bởi AI Control] Công cụ '{tool_name}' đang bị khóa.")


def _default_allowed_roots() -> list[Path]:
    roots: list[Path] = [paths.ROOT_DIR.resolve(), Path(tempfile.gettempdir()).resolve()]
    extra = os.environ.get("NZM_MCP_ALLOWED_ROOTS", "").strip()
    if extra:
        for item in extra.split(";"):
            raw = item.strip()
            if raw:
                try:
                    roots.append(Path(raw).resolve())
                except OSError:
                    pass
    return roots


def _guard_path(raw_path: str | Path, *, allowed_roots: list[Path] | None = None) -> Path:
    """Khóa đường dẫn trong phạm vi cho phép, chặn path traversal (`..`)."""
    txt = str(raw_path or "").strip()
    if not txt:
        raise ValueError("Đường dẫn không được để trống.")
    resolved = Path(txt).expanduser().resolve()
    roots = allowed_roots if allowed_roots is not None else _default_allowed_roots()
    for root in roots:
        r_res = root.resolve()
        try:
            resolved.relative_to(r_res)
            return resolved
        except ValueError:
            continue
    raise PermissionError(
        f"Đường dẫn bị từ chối vì nằm ngoài phạm vi cho phép của NZM MCP: {resolved}"
    )


def _vietnamese_ai() -> Any:
    """Lazy-import `nz_media_sdk.vietnamese_ai` để giữ tách biệt và khởi động nhanh."""
    from nz_media_sdk import vietnamese_ai
    return vietnamese_ai


def _run_nzm_command(args: list[str], *, cwd: Path | None = None, timeout_s: float = 120.0) -> tuple[int, str, str]:
    exe = paths.find_nzm_exe()
    if exe is None:
        raise FileNotFoundError("Không tìm thấy dist\\nzm.exe.")
    proc = subprocess.Popen(
        [str(exe), *args],
        cwd=str(cwd or paths.ROOT_DIR),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )
    try:
        out, err = proc.communicate(timeout=timeout_s)
        return int(proc.returncode or 0), out or "", err or ""
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        raise TimeoutError(f"Lệnh nzm vượt thời gian chờ ({timeout_s:.0f}s).")
    finally:
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass


def _parse_json_arg(raw: str, default: Any) -> Any:
    txt = str(raw or "").strip()
    if not txt:
        return default
    return json.loads(txt)


def _validate_backend(backend: str) -> str:
    b = str(backend or "auto").strip().lower()
    if b not in ("auto", "cpu", "gpu"):
        raise ValueError(f"backend không hợp lệ: {backend!r} (chọn auto|cpu|gpu).")
    return b


def _project_status_dict(proj: NzmProject) -> dict[str, Any]:
    return {
        "project_dir": str(proj.project_dir),
        "project_id": proj.project_id,
        "name": proj.name,
        "schema_version": proj.schema_version,
        "sql2_vault": proj.sql2_vault,
        "settings": proj.settings,
        "segments_count": len(proj.segments),
        "scenes_count": len(proj.scenes),
        "characters_count": len(proj.characters),
        "glossary_count": len(proj.glossary),
        "artifacts": proj.artifacts,
        "dirty": proj.dirty_report(),
    }


def _resolve_timeline_path(proj: NzmProject, timeline_path: str, scene_id: str = "") -> Path:
    if timeline_path.strip():
        tp = Path(timeline_path.strip())
        if not tp.is_absolute():
            tp = proj.project_dir / tp
        return _guard_path(tp)
    if scene_id.strip():
        sc = proj._find_scene(scene_id.strip())
        pt = sc.get("part_timeline")
        if isinstance(pt, str) and pt.strip():
            tp = Path(pt.strip())
            if not tp.is_absolute():
                tp = proj.project_dir / tp
            return _guard_path(tp)
    cand = proj.project_dir / "timeline" / "timeline.json"
    return _guard_path(cand)


# ─────────────────────────────────────────────────────────────────────────────
# 6 công cụ lõi (C1)
# ─────────────────────────────────────────────────────────────────────────────

def tool_nzm_project(
    action: str,
    project_dir: str,
    name: str = "",
    sql2_vault: str = "",
    segment_id: str = "",
    src_text: str | None = None,
    dst_text: str | None = None,
    bgm_path: str = "",
    episode_slug: str = "",
    work_slug: str = "",
    work_status: str = "",
    summary_note: str = "",
) -> dict[str, Any]:
    _check_ai_control("nzm_project")
    act = str(action or "").strip().lower()
    pdir = _guard_path(project_dir)

    if act == "create":
        vault = str(_guard_path(sql2_vault)) if sql2_vault.strip() else ""
        proj = NzmProject.create(pdir, name=name, sql2_vault=vault)
        return {"ok": True, "action": act, **_project_status_dict(proj)}

    if act in ("open", "status"):
        proj = NzmProject.open(pdir)
        return {"ok": True, "action": act, **_project_status_dict(proj)}

    if act == "dirty":
        proj = NzmProject.open(pdir)
        return {"ok": True, "action": act, "project_dir": str(proj.project_dir), "dirty": proj.dirty_report()}

    if act == "update_segment":
        if not segment_id.strip():
            raise ValueError("Cần truyền segment_id khi cập nhật segment.")
        proj = NzmProject.open(pdir)
        with proj.lock():
            seg = proj.update_segment_text(segment_id.strip(), src_text=src_text, dst_text=dst_text)
            proj.save(snapshot_history=True)
        return {"ok": True, "action": act, "segment": seg, "dirty": proj.dirty_report()}

    if act == "update_bgm":
        proj = NzmProject.open(pdir)
        with proj.lock():
            proj.update_bgm(bgm_path)
            proj.save(snapshot_history=True)
        return {"ok": True, "action": act, "bgm_wav": proj.artifacts["bgm_wav"], "dirty": proj.dirty_report()}

    if act == "import_sql2":
        if not sql2_vault.strip():
            raise ValueError("Cần truyền sql2_vault cho action='import_sql2'.")
        vdir = _guard_path(sql2_vault)
        res = sql2_bridge.import_vault_to_project(
            vdir, pdir, episode_slug=episode_slug.strip() or None, project_name=name
        )
        return {"action": act, **res}

    if act == "sync_sql2":
        proj = NzmProject.open(pdir)
        target_vault = sql2_vault.strip() or proj.sql2_vault
        if not target_vault:
            raise ValueError("Chưa xác định sql2_vault để đồng bộ ngược.")
        vdir = _guard_path(target_vault)
        res = sql2_bridge.sync_project_status_to_vault(
            pdir,
            vdir,
            work_slug=work_slug.strip() or None,
            status=work_status.strip() or None,
            summary_note=summary_note,
        )
        return {"action": act, **res}

    raise ValueError(f"action không hợp lệ cho nzm_project: {action!r}")


def tool_nzm_assets(
    action: str,
    project_dir: str,
    source_path: str = "",
    app_kind: str = "",
    out_path: str = "",
) -> dict[str, Any]:
    _check_ai_control("nzm_assets")
    act = str(action or "").strip().lower()
    pdir = _guard_path(project_dir)

    if act == "list":
        proj = NzmProject.open(pdir)
        buckets: dict[str, list[str]] = {}
        for rel in ("assets/images", "assets/audio", "assets/videos", "subtitles", "voices", "timeline", "renders"):
            d = proj.project_dir / rel
            if d.is_dir():
                buckets[rel] = sorted(
                    fp.relative_to(proj.project_dir).as_posix()
                    for fp in d.rglob("*") if fp.is_file()
                )
            else:
                buckets[rel] = []
        return {"ok": True, "action": act, "project_dir": str(proj.project_dir), "artifacts": proj.artifacts, "files": buckets}

    if act == "register_source":
        if not source_path.strip():
            raise ValueError("Cần truyền source_path.")
        sp = _guard_path(source_path)
        proj = NzmProject.open(pdir)
        with proj.lock():
            proj.artifacts["source_video"] = str(sp)
            proj.save()
        return {"ok": True, "action": act, "source_video": str(sp)}

    if act == "import_app":
        if not source_path.strip():
            raise ValueError("Cần truyền source_path.")
        sp = _guard_path(source_path)
        kind = str(app_kind or "").strip().lower()
        if kind == "nzcap":
            proj = NzmProject.import_nzcap(sp, pdir)
        elif kind == "nzcomic":
            proj = NzmProject.import_nzcomic(sp, pdir)
        elif kind == "nztv":
            proj = NzmProject.import_nztv(sp, pdir)
        else:
            raise ValueError(f"app_kind không hợp lệ: {app_kind!r} (chọn nzcap|nzcomic|nztv).")
        proj.save()
        return {"ok": True, "action": act, "app_kind": kind, **_project_status_dict(proj)}

    if act == "export_app":
        if not out_path.strip():
            raise ValueError("Cần truyền out_path.")
        op = _guard_path(out_path)
        kind = str(app_kind or "").strip().lower()
        proj = NzmProject.open(pdir)
        if kind == "nzcap":
            written = proj.export_nzcap(op)
        elif kind == "nzcomic":
            written = proj.export_nzcomic(op)
        elif kind == "nztv":
            written = proj.export_nztv(op)
        else:
            raise ValueError(f"app_kind không hợp lệ: {app_kind!r} (chọn nzcap|nzcomic|nztv).")
        return {"ok": True, "action": act, "app_kind": kind, "out_path": str(written)}

    raise ValueError(f"action không hợp lệ cho nzm_assets: {action!r}")


def tool_nzm_transcribe(
    action: str,
    project_dir: str,
    audio_path: str = "",
    model: str = "small-q5",
    fallback_model: str = "large-v3-turbo-q5",
    lang: str = "vi",
    script_lines_json: str = "",
    num_speakers: int = 2,
    priority: int = 3,
) -> dict[str, Any]:
    _check_ai_control("nzm_transcribe")
    act = str(action or "").strip().lower()
    pdir = _guard_path(project_dir)
    proj = NzmProject.open(pdir)
    vai = _vietnamese_ai()

    if act == "hotwords":
        hw = vai.build_asr_hotwords(proj.glossary)
        return {"ok": True, "action": act, "hotwords": hw, "model": model, "fallback_model": fallback_model}

    if act == "flag_low_conf":
        seg_extras = (proj.metadata.get("nzcap") or {}).get("segment_extras") or None
        flagged = vai.flag_low_confidence_segments(proj.segments, segment_extras=seg_extras)
        return {"ok": True, "action": act, "flagged_count": len(flagged), "flagged": flagged, "fallback_model": fallback_model}

    if act == "align_script":
        lines = _parse_json_arg(script_lines_json, [])
        if not isinstance(lines, list):
            raise ValueError("script_lines_json phải là mảng JSON chuỗi.")
        aligned = vai.align_transcript_to_script(proj.segments, [str(x) for x in lines])
        updated_cnt = sum(1 for s in aligned if (s.get("alignment") or {}).get("applied"))
        with proj.lock():
            proj.segments = aligned
            proj.save(snapshot_history=True)
        return {"ok": True, "action": act, "updated_count": updated_cnt, "segments": aligned}

    if act == "diarize":
        ap = _guard_path(audio_path) if audio_path.strip() else None
        updated = vai.diarize_segments_lightweight(ap, proj.segments, num_speakers=max(1, int(num_speakers)))
        with proj.lock():
            proj.segments = updated
            proj.save(snapshot_history=True)
        speakers = sorted({str(s.get("speaker") or "") for s in updated if s.get("speaker")})
        return {"ok": True, "action": act, "speakers": speakers, "segments_count": len(updated)}

    if act == "queue":
        src_audio = audio_path.strip() or str(proj.artifacts.get("source_video") or "")
        if not src_audio:
            raise ValueError("Cần truyền audio_path hoặc đăng ký source_video trước khi xếp hàng transcribe.")
        ap = _guard_path(src_audio)
        out_json = proj.project_dir / "subtitles" / "asr_transcript.json"
        hw = vai.build_asr_hotwords(proj.glossary)
        args = ["transcribe", str(ap), "--model", str(model), "--lang", str(lang), "--out", str(out_json), "--json"]
        if hw:
            args.extend(["--hotwords", hw])
        job = get_queue().submit(
            f"ASR: {proj.name}",
            [{
                "step_key": "transcribe",
                "title": f"Nhận dạng giọng nói ({model})",
                "resource_class": "gpu_light",
                "handler_kind": "nzm_cmd",
                "output_path": str(out_json),
                "input_hash": project_sdk.compute_hash({"audio": str(ap), "model": model, "lang": lang, "hotwords": hw}),
                "payload": {"args": args},
            }],
            project_path=str(proj.project_dir),
            priority=priority,
        )
        return {"ok": True, "action": act, "job": job, "out_json": str(out_json)}

    raise ValueError(f"action không hợp lệ cho nzm_transcribe: {action!r}")


def tool_nzm_translate(
    action: str,
    project_dir: str,
    glossary_json: str = "",
    src_lang: str = "",
    dst_lang: str = "",
    priority: int = 3,
) -> dict[str, Any]:
    _check_ai_control("nzm_translate")
    act = str(action or "").strip().lower()
    pdir = _guard_path(project_dir)
    proj = NzmProject.open(pdir)

    if act == "get_glossary":
        return {"ok": True, "action": act, "glossary": proj.glossary}

    if act == "update_glossary":
        updates = _parse_json_arg(glossary_json, {})
        if not isinstance(updates, dict):
            raise ValueError("glossary_json phải là object JSON {nguon: dich}.")
        with proj.lock():
            for k, v in updates.items():
                ks = str(k).strip()
                if ks:
                    proj.glossary[ks] = str(v)
            if src_lang.strip():
                proj.settings["language_src"] = src_lang.strip()
            if dst_lang.strip():
                proj.settings["language_dst"] = dst_lang.strip()
            proj.save(snapshot_history=True)
        return {"ok": True, "action": act, "glossary": proj.glossary, "settings": proj.settings}

    if act == "pending_segments":
        pending = [
            s for s in proj.segments
            if str(s.get("src_text") or "").strip() and not str(s.get("dst_text") or "").strip()
        ]
        return {"ok": True, "action": act, "pending_count": len(pending), "pending_segments": pending}

    if act == "queue":
        pending = [
            s for s in proj.segments
            if str(s.get("src_text") or "").strip() and not str(s.get("dst_text") or "").strip()
        ]
        provider, fn = _resolve_translator()
        if fn is None:
            return {
                "ok": False,
                "status": "unavailable",
                "code": "translator_unavailable",
                "action": act,
                "error": "Bộ dịch thật chưa sẵn sàng (nZ VisionAI chưa bật và chưa cấu hình bộ dịch ngoài). Không tạo bản dịch giả.",
                "pending_count": len(pending),
            }
        effective_src = src_lang.strip() or str(proj.settings.get("language_src") or "auto")
        effective_dst = dst_lang.strip() or str(proj.settings.get("language_dst") or "vi")
        out_path = proj.project_dir / "subtitles" / "translated.json"
        job = get_queue().submit(
            f"Translate: {proj.name}",
            [{
                "step_key": "translate",
                "title": f"Dịch phụ đề ({effective_src}→{effective_dst}, {provider})",
                "resource_class": "cpu_worker",
                "handler_kind": "translate_project",
                "output_path": str(out_path),
                "input_hash": project_sdk.compute_hash({
                    "provider": provider,
                    "src_lang": effective_src,
                    "dst_lang": effective_dst,
                    "segments": [{"id": s["id"], "src_text": s.get("src_text", "")} for s in proj.segments],
                    "glossary": proj.glossary,
                }),
                "payload": {
                    "project_dir": str(proj.project_dir),
                    "src_lang": effective_src,
                    "dst_lang": effective_dst,
                },
            }],
            project_path=str(proj.project_dir),
            priority=priority,
        )
        return {"ok": True, "action": act, "provider": provider, "out_json": str(out_path), "job": job}

    raise ValueError(f"action không hợp lệ cho nzm_translate: {action!r}")


def tool_nzm_tts(
    action: str,
    project_dir: str,
    text: str = "",
    speaker: str = "",
    emotion: str = "neutral",
    actual_dur_s: float = 0.0,
    target_slot_s: float = 0.0,
    term: str = "",
    reading: str = "",
    priority: int = 3,
) -> dict[str, Any]:
    _check_ai_control("nzm_tts")
    act = str(action or "").strip().lower()
    pdir = _guard_path(project_dir)
    proj = NzmProject.open(pdir)
    vai = _vietnamese_ai()
    lib = vai.CharacterVoiceLibrary(proj)

    if act == "list_voices":
        rc, out, err = _run_nzm_command(["tts", "list-voices", "--json"], timeout_s=30.0)
        if rc != 0:
            raise RuntimeError(f"nzm tts list-voices thất bại ({rc}): {err or out}")
        data = json.loads(out) if out.strip() else {}
        return {"ok": True, "action": act, "voices": data}

    if act == "set_pronunciation":
        if not term.strip() or not reading.strip():
            raise ValueError("Cần truyền cả 'term' và 'reading'.")
        with proj.lock():
            prons = lib.set_pronunciation(term.strip(), reading.strip())
            proj.save(snapshot_history=True)
        return {"ok": True, "action": act, "pronunciations": prons}

    if act == "prepare_utterance":
        resolved = lib.resolve_voice(speaker)
        utt = vai.format_tts_utterance(
            text,
            emotion=emotion,
            pronunciations=lib.get_pronunciations(),
            speed=float(resolved.get("speed", 1.0)),
        )
        return {"ok": True, "action": act, "voice": resolved, "utterance": utt}

    if act == "fit_duration":
        fitted = vai.fit_speech_duration(float(actual_dur_s), float(target_slot_s))
        return {"ok": True, "action": act, **fitted}

    if act == "plan_dirty":
        plan = incremental.plan_incremental_rebuild(proj)
        return {"ok": True, "action": act, "tts_segments": plan["tts_segments"], "viseme_segments": plan["viseme_segments"]}

    if act == "queue":
        plan = incremental.plan_incremental_rebuild(proj)
        dirty_ids = plan["tts_segments"]
        seg_map = {s["id"]: s for s in proj.segments}
        jobs_list: list[dict[str, Any]] = []
        prons = lib.get_pronunciations()
        for sid in dirty_ids:
            seg = seg_map.get(sid)
            if not seg:
                continue
            txt = str(seg.get("dst_text") or seg.get("src_text") or "").strip()
            if not txt:
                continue
            resolved = lib.resolve_voice(str(seg.get("speaker") or ""))
            utt = vai.format_tts_utterance(
                txt,
                emotion=str(resolved.get("default_emotion") or emotion),
                pronunciations=prons,
                speed=float(resolved.get("speed", 1.0)),
            )
            jobs_list.append({
                "id": sid,
                "text": utt["text"],
                "voice": resolved.get("voice_id", "mai_anh"),
                "tone": utt["tone"],
                "speed": utt["speed"],
                "out": str(proj.project_dir / "voices" / f"{sid}.wav"),
            })
        jobs_file = proj.project_dir / "cache" / "tts_dirty_jobs.json"
        jobs_file.parent.mkdir(parents=True, exist_ok=True)
        jobs_file.write_text(json.dumps(jobs_list, ensure_ascii=False, indent=2), encoding="utf-8")
        q_job = get_queue().submit(
            f"TTS ({len(jobs_list)} câu): {proj.name}",
            [{
                "step_key": "tts_dirty",
                "title": f"Tổng hợp TTS ({len(jobs_list)} câu bẩn)",
                "resource_class": "gpu_light",
                "handler_kind": "nzm_cmd",
                "output_path": str(jobs_file),
                "input_hash": project_sdk.compute_hash(jobs_list),
                "payload": {"args": ["tts", "--jobs", str(jobs_file), "--json"]},
            }],
            project_path=str(proj.project_dir),
            priority=priority,
        )
        return {"ok": True, "action": act, "queued_segments": len(jobs_list), "jobs_file": str(jobs_file), "job": q_job}

    raise ValueError(f"action không hợp lệ cho nzm_tts: {action!r}")


def tool_nzm_queue(
    action: str,
    job_id: str = "",
    title: str = "",
    project_dir: str = "",
    steps_json: str = "",
    priority: int = 3,
    limit: int = 50,
) -> dict[str, Any]:
    _check_ai_control("nzm_queue")
    act = str(action or "").strip().lower()
    q = get_queue()

    if act == "list":
        return {"ok": True, "action": act, "jobs": q.list_jobs(limit=max(1, int(limit))), "summary": q.summary()}

    if act == "summary":
        return {"ok": True, "action": act, "summary": q.summary()}

    if act == "status":
        if not job_id.strip():
            raise ValueError("Cần truyền job_id.")
        job = q.get_job(job_id.strip())
        if job is None:
            raise KeyError(f"Không tìm thấy job: {job_id}")
        return {"ok": True, "action": act, "job": job}

    if act == "submit":
        steps = _parse_json_arg(steps_json, [])
        if not isinstance(steps, list) or not steps:
            raise ValueError("steps_json phải là mảng JSON các bước DAG không rỗng.")
        pdir_str = str(_guard_path(project_dir)) if project_dir.strip() else ""
        job = q.submit(
            title or "MCP Batch Job",
            steps,
            project_path=pdir_str,
            priority=priority,
        )
        return {"ok": True, "action": act, "job": job}

    if act == "pause":
        res = q.pause_job(job_id.strip())
        if res is None:
            raise KeyError(f"Không tìm thấy job: {job_id}")
        return {"ok": True, "action": act, "job": res}

    if act == "resume":
        res = q.resume_job(job_id.strip())
        if res is None:
            raise KeyError(f"Không tìm thấy job: {job_id}")
        return {"ok": True, "action": act, "job": res}

    if act == "retry":
        res = q.retry_job(job_id.strip())
        if res is None:
            raise KeyError(f"Không tìm thấy job: {job_id}")
        return {"ok": True, "action": act, "job": res}

    if act == "cancel":
        res = q.cancel_job(job_id.strip())
        if res is None:
            raise KeyError(f"Không tìm thấy job: {job_id}")
        return {"ok": True, "action": act, "job": res}

    raise ValueError(f"action không hợp lệ cho nzm_queue: {action!r}")


# ─────────────────────────────────────────────────────────────────────────────
# 6 công cụ hoạt hình & kiểm chứng QA (C2)
# ─────────────────────────────────────────────────────────────────────────────

def tool_nzm_character(
    action: str,
    project_dir: str,
    char_id: str = "",
    name: str = "",
    voice_id: str = "mai_anh",
    tone: str = "goc",
    speed: float = 1.0,
    ref_audio: str = "",
    default_emotion: str = "neutral",
    notes: str = "",
) -> dict[str, Any]:
    _check_ai_control("nzm_character")
    act = str(action or "").strip().lower()
    pdir = _guard_path(project_dir)
    proj = NzmProject.open(pdir)
    lib = _vietnamese_ai().CharacterVoiceLibrary(proj)

    if act == "list":
        return {"ok": True, "action": act, "characters": lib.list_characters()}

    if act == "upsert":
        if not char_id.strip():
            raise ValueError("Cần truyền char_id.")
        guarded_ref = str(_guard_path(ref_audio)) if ref_audio.strip() else ""
        with proj.lock():
            rec = lib.upsert_character(
                char_id.strip(),
                name=name,
                voice_id=voice_id,
                tone=tone,
                speed=float(speed),
                ref_audio=guarded_ref,
                default_emotion=default_emotion,
                notes=notes,
            )
            proj.save(snapshot_history=True)
        return {"ok": True, "action": act, "character": rec}

    if act == "resolve":
        return {"ok": True, "action": act, "voice": lib.resolve_voice(char_id or name)}

    raise ValueError(f"action không hợp lệ cho nzm_character: {action!r}")


def tool_nzm_animation(
    action: str,
    project_dir: str,
    scene_ids_json: str = "",
    kind: str = "character",
    query: str = "",
    backend: str = "auto",
) -> dict[str, Any]:
    _check_ai_control("nzm_animation")
    act = str(action or "").strip().lower()
    pdir = _guard_path(project_dir)

    if act == "library_search":
        from nz_media_sdk import animation_studio
        lib = animation_studio.AnimationLibrary(project_dir=pdir if pdir.is_dir() else None)
        items = lib.search(kind=kind.strip() or "character", query=query)
        return {"ok": True, "action": act, "kind": kind.strip() or "character", "count": len(items), "items": items}

    proj = NzmProject.open(pdir)

    if act == "plan_incremental":
        plan = incremental.plan_incremental_rebuild(proj)
        return {"ok": True, "action": act, **plan}

    if act == "write_part_timelines":
        raw_ids = _parse_json_arg(scene_ids_json, None)
        scene_ids = [str(x) for x in raw_ids] if isinstance(raw_ids, list) else None
        written = incremental.write_part_timelines(proj, scene_ids=scene_ids)
        return {"ok": True, "action": act, "written_files": [str(p) for p in written]}

    if act == "suggest_camera":
        moves = _vietnamese_ai().suggest_camera_moves(proj.scenes, proj.segments)
        return {"ok": True, "action": act, "camera_moves": moves}

    if act == "direct_camera":
        from nz_media_sdk import animation_studio
        raw_ids = _parse_json_arg(scene_ids_json, None)
        scene_ids = [str(x) for x in raw_ids] if isinstance(raw_ids, list) else None
        res = animation_studio.apply_camera_direction_to_project(proj, scene_ids=scene_ids)
        return {"action": act, **res}

    if act == "check_continuity":
        from nz_media_sdk import animation_studio
        res = animation_studio.check_continuity(proj)
        return {"action": act, **res}

    if act == "incremental_render":
        from nz_media_sdk import animation_studio
        be = _validate_backend(backend)
        res = animation_studio.run_incremental_render_plan(proj, backend=be)
        return {"action": act, **res}

    raise ValueError(f"action không hợp lệ cho nzm_animation: {action!r}")


def tool_nzm_timeline(
    action: str,
    project_dir: str,
    scene_id: str = "",
    timeline_path: str = "",
) -> dict[str, Any]:
    _check_ai_control("nzm_timeline")
    act = str(action or "").strip().lower()
    pdir = _guard_path(project_dir)
    proj = NzmProject.open(pdir)

    if act == "build_part":
        if not scene_id.strip():
            raise ValueError("Cần truyền scene_id.")
        tl = incremental.build_part_timeline(proj, scene_id.strip())
        return {"ok": True, "action": act, "scene_id": scene_id.strip(), "timeline": tl}

    if act == "inspect":
        tp = _resolve_timeline_path(proj, timeline_path, scene_id)
        if not tp.is_file():
            raise FileNotFoundError(f"Không tìm thấy timeline: {tp}")
        data = json.loads(tp.read_text(encoding="utf-8-sig"))
        return {"ok": True, "action": act, "timeline_path": str(tp), "timeline": data}

    if act == "check":
        tp = _resolve_timeline_path(proj, timeline_path, scene_id)
        if not tp.is_file():
            raise FileNotFoundError(f"Không tìm thấy timeline: {tp}")
        rc, out, err = _run_nzm_command(["check", str(tp), "--json"], cwd=tp.parent, timeout_s=60.0)
        parsed: dict[str, Any]
        try:
            parsed = json.loads(out) if out.strip() else {}
        except json.JSONDecodeError:
            parsed = {"raw_stdout": out, "raw_stderr": err}
        return {
            "ok": rc == 0 and bool(parsed.get("ok", rc == 0)),
            "action": act,
            "returncode": rc,
            "timeline_path": str(tp),
            "check": parsed,
        }

    raise ValueError(f"action không hợp lệ cho nzm_timeline: {action!r}")


def tool_nzm_preview(
    action: str,
    project_dir: str,
    timeline_path: str = "",
    at_sec: float = 0.0,
    out_png: str = "",
    debug_rig: bool = False,
) -> dict[str, Any]:
    _check_ai_control("nzm_preview")
    act = str(action or "").strip().lower()
    pdir = _guard_path(project_dir)
    proj = NzmProject.open(pdir)
    tp = _resolve_timeline_path(proj, timeline_path)
    out_p = _guard_path(out_png) if out_png.strip() else _guard_path(proj.project_dir / "renders" / f"preview_{int(round(float(at_sec) * 1000))}ms.png")
    cmd = ["preview", str(tp), "--at", str(max(0.0, float(at_sec))), "--out", str(out_p)]
    if debug_rig:
        cmd.append("--debug-rig")
    cmd.append("--json")

    if act == "plan_cmd":
        return {"ok": True, "action": act, "args": cmd, "out_png": str(out_p)}

    if act == "render_frame":
        if not tp.is_file():
            raise FileNotFoundError(f"Không tìm thấy timeline: {tp}")
        out_p.parent.mkdir(parents=True, exist_ok=True)
        rc, out, err = _run_nzm_command(cmd, cwd=tp.parent, timeout_s=120.0)
        if rc != 0:
            raise RuntimeError(f"nzm preview thất bại ({rc}): {err or out}")
        return {"ok": True, "action": act, "out_png": str(out_p), "exists": out_p.is_file()}

    raise ValueError(f"action không hợp lệ cho nzm_preview: {action!r}")


def tool_nzm_render(
    action: str,
    project_dir: str,
    scene_id: str = "",
    timeline_path: str = "",
    backend: str = "auto",
    priority: int = 3,
) -> dict[str, Any]:
    _check_ai_control("nzm_render")
    act = str(action or "").strip().lower()
    pdir = _guard_path(project_dir)
    proj = NzmProject.open(pdir)
    be = _validate_backend(backend)
    res_cls = "cpu_worker" if be == "cpu" else "gpu_heavy"

    if act == "submit_part":
        tp = _resolve_timeline_path(proj, timeline_path, scene_id)
        out_mp4, _ = incremental.resolve_timeline_output(tp)
        out_mp4 = _guard_path(out_mp4)
        in_hash = incremental.compute_timeline_input_hash(tp, be)
        job = get_queue().submit(
            f"Render part: {scene_id or tp.stem}",
            [{
                "step_key": f"render_{scene_id or 'part'}",
                "title": f"Dựng cảnh ({be})",
                "resource_class": res_cls,
                "handler_kind": "nzm_cmd",
                "output_path": str(out_mp4),
                "input_hash": in_hash,
                "payload": {
                    "args": ["run", str(tp), "--backend", be, "--json"],
                    "cwd": str(tp.parent),
                    "verify_output": True,
                },
            }],
            project_path=str(proj.project_dir),
            priority=priority,
        )
        return {"ok": True, "action": act, "backend": be, "out_mp4": str(out_mp4), "job": job}

    if act == "submit_incremental":
        plan = incremental.plan_incremental_rebuild(proj)
        target_ids = list(plan["rebuild_scenes"])
        steps: list[dict[str, Any]] = []
        outputs: list[str] = []
        for sc_id in target_ids:
            tp = _resolve_timeline_path(proj, "", sc_id)
            out_mp4, _ = incremental.resolve_timeline_output(tp)
            out_mp4 = _guard_path(out_mp4)
            outputs.append(str(out_mp4))
            steps.append({
                "step_key": f"part_{sc_id}",
                "title": f"Dựng lại cảnh {sc_id} ({be})",
                "resource_class": res_cls,
                "handler_kind": "nzm_cmd",
                "output_path": str(out_mp4),
                "input_hash": incremental.compute_timeline_input_hash(tp, be),
                "payload": {
                    "args": ["run", str(tp), "--backend", be, "--json"],
                    "cwd": str(tp.parent),
                    "verify_output": True,
                },
            })
        if not steps:
            return {"ok": True, "action": act, "backend": be, "reused_all": True, "plan": plan}
        job = get_queue().submit(
            f"Incremental render ({len(steps)} cảnh): {proj.name}",
            steps,
            project_path=str(proj.project_dir),
            priority=priority,
        )
        return {"ok": True, "action": act, "backend": be, "outputs": outputs, "plan": plan, "job": job}

    if act == "submit_full":
        tp = _resolve_timeline_path(proj, timeline_path)
        if tp.name.lower().startswith("part_"):
            raise ValueError(
                f"submit_full không chấp nhận timeline từng phần ({tp.name}); "
                "hãy dùng action='submit_part' hoặc truyền timeline toàn tập."
            )
        out_mp4, _ = incremental.resolve_timeline_output(tp)
        out_mp4 = _guard_path(out_mp4)
        in_hash = incremental.compute_timeline_input_hash(tp, be)
        job = get_queue().submit(
            f"Render full: {proj.name}",
            [{
                "step_key": "render_full",
                "title": f"Dựng full MP4 ({be})",
                "resource_class": res_cls,
                "handler_kind": "nzm_cmd",
                "output_path": str(out_mp4),
                "input_hash": in_hash,
                "payload": {
                    "args": ["run", str(tp), "--backend", be, "--json"],
                    "cwd": str(tp.parent),
                    "verify_output": True,
                },
            }],
            project_path=str(proj.project_dir),
            priority=priority,
        )
        return {"ok": True, "action": act, "backend": be, "out_mp4": str(out_mp4), "job": job}

    raise ValueError(f"action không hợp lệ cho nzm_render: {action!r}")


def tool_nzm_quality_check(
    action: str,
    project_dir: str = "",
    cover_boxes_json: str = "",
) -> dict[str, Any]:
    _check_ai_control("nzm_quality_check")
    act = str(action or "").strip().lower()

    if act == "doctor":
        return {"action": act, **runtime.run_doctor()}

    if act == "resources":
        return {"ok": True, "action": act, **resources.GOVERNOR.snapshot()}

    if act == "subtitle_qa":
        pdir = _guard_path(project_dir)
        proj = NzmProject.open(pdir)
        boxes = _parse_json_arg(cover_boxes_json, None)
        qa = _vietnamese_ai().check_subtitle_layout(
            proj.segments,
            width=int(proj.settings.get("width", 1920)),
            height=int(proj.settings.get("height", 1080)),
            cover_boxes=boxes if isinstance(boxes, list) else None,
        )
        return {"action": act, "project_dir": str(proj.project_dir), **qa}

    if act == "project_qa":
        pdir = _guard_path(project_dir)
        proj = NzmProject.open(pdir)
        boxes = _parse_json_arg(cover_boxes_json, None)
        sub_qa = _vietnamese_ai().check_subtitle_layout(
            proj.segments,
            width=int(proj.settings.get("width", 1920)),
            height=int(proj.settings.get("height", 1080)),
            cover_boxes=boxes if isinstance(boxes, list) else None,
        )
        dirty = proj.dirty_report()
        res_snap = resources.GOVERNOR.snapshot()
        report = {
            "ok": bool(sub_qa.get("ok", True)) and res_snap["health"]["level"] != "critical",
            "project_dir": str(proj.project_dir),
            "project_name": proj.name,
            "subtitle_qa": sub_qa,
            "dirty": dirty,
            "resources_health": res_snap["health"],
        }
        qa_path = proj.project_dir / "renders" / "qa_report.json"
        qa_path.parent.mkdir(parents=True, exist_ok=True)
        qa_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        with proj.lock():
            proj.artifacts["qa_report"] = str(qa_path)
            proj.save()
        report["qa_report_path"] = str(qa_path)
        return {"action": act, **report}

    raise ValueError(f"action không hợp lệ cho nzm_quality_check: {action!r}")


# ─────────────────────────────────────────────────────────────────────────────
# Đăng ký 12 MCP tools
# ─────────────────────────────────────────────────────────────────────────────

_MUTATING = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
_READONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


@mcp.tool(annotations=_MUTATING)
def nzm_project(
    action: str,
    project_dir: str,
    name: str = "",
    sql2_vault: str = "",
    segment_id: str = "",
    src_text: str | None = None,
    dst_text: str | None = None,
    bgm_path: str = "",
    episode_slug: str = "",
    work_slug: str = "",
    work_status: str = "",
    summary_note: str = "",
) -> str:
    """Quản lý dự án *.nzmproject (create|open|status|dirty|update_segment|update_bgm|import_sql2|sync_sql2)."""
    try:
        return _json_ok(tool_nzm_project(
            action, project_dir, name=name, sql2_vault=sql2_vault,
            segment_id=segment_id, src_text=src_text, dst_text=dst_text,
            bgm_path=bgm_path, episode_slug=episode_slug,
            work_slug=work_slug, work_status=work_status, summary_note=summary_note,
        ))
    except Exception as exc:
        return _json_err(exc)


@mcp.tool(annotations=_MUTATING)
def nzm_assets(
    action: str,
    project_dir: str,
    source_path: str = "",
    app_kind: str = "",
    out_path: str = "",
) -> str:
    """Quản lý media & adapter nhập/xuất giữa 5 ứng dụng (list|register_source|import_app|export_app)."""
    try:
        return _json_ok(tool_nzm_assets(action, project_dir, source_path=source_path, app_kind=app_kind, out_path=out_path))
    except Exception as exc:
        return _json_err(exc)


@mcp.tool(annotations=_MUTATING)
def nzm_transcribe(
    action: str,
    project_dir: str,
    audio_path: str = "",
    model: str = "small-q5",
    fallback_model: str = "large-v3-turbo-q5",
    lang: str = "vi",
    script_lines_json: str = "",
    num_speakers: int = 2,
    priority: int = 3,
) -> str:
    """Nhận dạng giọng nói ASR tiếng Việt (hotwords|flag_low_conf|align_script|diarize|queue)."""
    try:
        return _json_ok(tool_nzm_transcribe(
            action, project_dir, audio_path=audio_path, model=model,
            fallback_model=fallback_model, lang=lang,
            script_lines_json=script_lines_json, num_speakers=num_speakers, priority=priority,
        ))
    except Exception as exc:
        return _json_err(exc)


@mcp.tool(annotations=_MUTATING)
def nzm_translate(
    action: str,
    project_dir: str,
    glossary_json: str = "",
    src_lang: str = "",
    dst_lang: str = "",
    priority: int = 3,
) -> str:
    """Quản lý từ điển dịch thuật và xếp hàng dịch phụ đề (get_glossary|update_glossary|pending_segments|queue)."""
    try:
        return _json_ok(tool_nzm_translate(
            action, project_dir, glossary_json=glossary_json,
            src_lang=src_lang, dst_lang=dst_lang, priority=priority,
        ))
    except Exception as exc:
        return _json_err(exc)


@mcp.tool(annotations=_MUTATING)
def nzm_tts(
    action: str,
    project_dir: str,
    text: str = "",
    speaker: str = "",
    emotion: str = "neutral",
    actual_dur_s: float = 0.0,
    target_slot_s: float = 0.0,
    term: str = "",
    reading: str = "",
    priority: int = 3,
) -> str:
    """Tổng hợp giọng nói TTS tiếng Việt (list_voices|prepare_utterance|set_pronunciation|fit_duration|plan_dirty|queue)."""
    try:
        return _json_ok(tool_nzm_tts(
            action, project_dir, text=text, speaker=speaker, emotion=emotion,
            actual_dur_s=actual_dur_s, target_slot_s=target_slot_s,
            term=term, reading=reading, priority=priority,
        ))
    except Exception as exc:
        return _json_err(exc)


@mcp.tool(annotations=_MUTATING)
def nzm_queue(
    action: str,
    job_id: str = "",
    title: str = "",
    project_dir: str = "",
    steps_json: str = "",
    priority: int = 3,
    limit: int = 50,
) -> str:
    """Điều khiển Production Queue SQLite WAL (list|status|summary|submit|pause|resume|retry|cancel)."""
    try:
        return _json_ok(tool_nzm_queue(
            action, job_id=job_id, title=title, project_dir=project_dir,
            steps_json=steps_json, priority=priority, limit=limit,
        ))
    except Exception as exc:
        return _json_err(exc)


@mcp.tool(annotations=_MUTATING)
def nzm_character(
    action: str,
    project_dir: str,
    char_id: str = "",
    name: str = "",
    voice_id: str = "mai_anh",
    tone: str = "goc",
    speed: float = 1.0,
    ref_audio: str = "",
    default_emotion: str = "neutral",
    notes: str = "",
) -> str:
    """Quản lý thư viện nhân vật và giọng đọc nhất quán (list|upsert|resolve)."""
    try:
        return _json_ok(tool_nzm_character(
            action, project_dir, char_id=char_id, name=name, voice_id=voice_id,
            tone=tone, speed=speed, ref_audio=ref_audio,
            default_emotion=default_emotion, notes=notes,
        ))
    except Exception as exc:
        return _json_err(exc)


@mcp.tool(annotations=_MUTATING)
def nzm_animation(
    action: str,
    project_dir: str,
    scene_ids_json: str = "",
    kind: str = "character",
    query: str = "",
    backend: str = "auto",
) -> str:
    """Hoạt hình A8 & Studio (plan_incremental|write_part_timelines|suggest_camera|library_search|direct_camera|check_continuity|incremental_render)."""
    try:
        return _json_ok(tool_nzm_animation(
            action, project_dir, scene_ids_json=scene_ids_json,
            kind=kind, query=query, backend=backend,
        ))
    except Exception as exc:
        return _json_err(exc)


@mcp.tool(annotations=_READONLY)
def nzm_timeline(
    action: str,
    project_dir: str,
    scene_id: str = "",
    timeline_path: str = "",
) -> str:
    """Dựng/kiểm tra timeline qua nzm.exe check (build_part|inspect|check)."""
    try:
        return _json_ok(tool_nzm_timeline(action, project_dir, scene_id=scene_id, timeline_path=timeline_path))
    except Exception as exc:
        return _json_err(exc)


@mcp.tool(annotations=_MUTATING)
def nzm_preview(
    action: str,
    project_dir: str,
    timeline_path: str = "",
    at_sec: float = 0.0,
    out_png: str = "",
    debug_rig: bool = False,
) -> str:
    """Dựng khung xem trước PNG qua nzm.exe preview (plan_cmd|render_frame)."""
    try:
        return _json_ok(tool_nzm_preview(
            action, project_dir, timeline_path=timeline_path,
            at_sec=at_sec, out_png=out_png, debug_rig=debug_rig,
        ))
    except Exception as exc:
        return _json_err(exc)


@mcp.tool(annotations=_MUTATING)
def nzm_render(
    action: str,
    project_dir: str,
    scene_id: str = "",
    timeline_path: str = "",
    backend: str = "auto",
    priority: int = 3,
) -> str:
    """Xếp hàng render GPU/CPU qua ProductionQueue (submit_part|submit_incremental|submit_full)."""
    try:
        return _json_ok(tool_nzm_render(
            action, project_dir, scene_id=scene_id, timeline_path=timeline_path,
            backend=backend, priority=priority,
        ))
    except Exception as exc:
        return _json_err(exc)


@mcp.tool(annotations=_MUTATING)
def nzm_quality_check(
    action: str,
    project_dir: str = "",
    cover_boxes_json: str = "",
) -> str:
    """Kiểm tra Doctor, tài nguyên, bố cục phụ đề và QA tổng thể dự án (doctor|resources|subtitle_qa|project_qa)."""
    try:
        return _json_ok(tool_nzm_quality_check(action, project_dir=project_dir, cover_boxes_json=cover_boxes_json))
    except Exception as exc:
        return _json_err(exc)


def list_registered_tool_names() -> list[str]:
    return sorted(t.name for t in mcp._tool_manager.list_tools())


if __name__ == "__main__":
    mcp.run()
