#!/usr/bin/env python3
"""Trình điều phối sản xuất hàng loạt đầu-cuối cho nZ Media 1.0 (0% PyTorch / 0% CUDA).

Luồng mỗi tập (từ kho `nZ SQL 2` → `*.nzmproject/` → hàng đợi bền vững → ghi ngược `nZ SQL 2`):
1. Nhập nhân vật, quy tắc/từ điển và kịch bản tập qua `sql2_bridge.import_vault_to_project`.
2. Tạo chuỗi ASR hotwords (`vietnamese_ai.build_asr_hotwords`) và đồng bộ từ điển phát âm
   qua `CharacterVoiceLibrary`.
3. Chạy Camera Director (`animation_studio.apply_camera_direction_to_project`) và kiểm tra
   tính liên tục (`animation_studio.check_continuity`).
4. Sinh `timeline/part_*.json` + `timeline/full.json` và xác thực thật bằng `dist\\nzm.exe check --json`.
5. Chạy QA tiền xuất (`vietnamese_ai.check_subtitle_layout`, continuity, `ResourceGovernor.snapshot()`).
6. Đưa DAG 4 bước (`prepare -> check -> render -> qa_gate`) vào `ProductionQueue(db_path=queue_db)`
   cô lập (hoặc gọi `resume_job` khi `resume=True` và đã có job `interrupted | paused | queued`).
7. Chờ toàn bộ job hoàn tất trong giới hạn timeout, dừng hàng đợi sạch trong `finally`.
8. Đồng bộ trạng thái (`xong` khi job xong và QA đạt; ngược lại `chờ`) + ghi chú QA vào
   kho `nZ SQL 2` qua `sql2_bridge.sync_project_status_to_vault`.

Ràng buộc kỹ thuật:
- 0% PyTorch / 0% CUDA.
- Kiểm tra nghiêm ngặt `--backend` (`auto | cpu | gpu`), tuyệt đối không tự hạ `gpu` xuống `cpu`.
- Không để rò `ResourceWarning`: mọi `Popen` pipe đều đóng trong `finally`, mọi `ProductionQueue`
  đều gọi `stop()` trong `finally`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Đảm bảo stdout/stderr UTF-8 trên Windows.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

REPO_ROOT = Path(__file__).resolve().parents[1]
MANAGER_DIR = REPO_ROOT / "manager"
SHARED_CODE_DIR = REPO_ROOT / "shared_code"
for _p in (str(MANAGER_DIR), str(SHARED_CODE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from media_manager import paths, resources, sql2_bridge  # noqa: E402
from media_manager.queue import JOB_TERMINAL, ProductionQueue  # noqa: E402
from nz_media_sdk import animation_studio, incremental, vietnamese_ai  # noqa: E402
from nz_media_sdk.project import NzmProject, compute_hash  # noqa: E402

VALID_BACKENDS: tuple[str, ...] = ("auto", "cpu", "gpu")
_ACTIVE_VIEC_STATES: frozenset[str] = frozenset({"cần làm", "đang làm"})
_RESUMABLE_JOB_STATES: frozenset[str] = frozenset({"interrupted", "paused", "queued"})
_INVALID_SLUG_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _safe_slug(raw: str) -> str:
    s = _INVALID_SLUG_RE.sub("_", str(raw or "").strip()).strip(" .")
    return s or "episode"


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    data = json.dumps(payload, ensure_ascii=False, indent=2)
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, target)


def _validate_backend(backend: str) -> str:
    val = str(backend or "").strip().lower()
    if val not in VALID_BACKENDS:
        raise ValueError(
            f"Backend không hợp lệ: {backend!r}. Chỉ chấp nhận một trong {VALID_BACKENDS} "
            "(không tự động hạ `gpu` xuống `cpu`)."
        )
    return val


def _kill_proc_quiet(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=_NO_WINDOW,
            )
        else:
            proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _run_nzm_check(
    nzm_exe: Path | None,
    timeline_path: Path,
    *,
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    """Chạy `nzm.exe check <timeline> --json`, đóng sạch mọi pipe trong `finally`."""
    if nzm_exe is None or not nzm_exe.is_file():
        return {
            "ok": False,
            "skipped": True,
            "returncode": -1,
            "error": f"Không tìm thấy nzm.exe: {nzm_exe}",
            "payload": {},
        }

    cmd = [str(nzm_exe), "check", str(timeline_path), "--json"]
    proc = subprocess.Popen(
        cmd,
        cwd=str(REPO_ROOT),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )
    try:
        try:
            stdout, stderr = proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            _kill_proc_quiet(proc)
            stdout, stderr = proc.communicate(timeout=5)
            return {
                "ok": False,
                "skipped": False,
                "returncode": proc.returncode if proc.returncode is not None else -1,
                "error": f"nzm check vượt quá timeout {timeout_s:.0f}s",
                "stderr": (stderr or "").strip(),
                "payload": {},
            }
        rc = proc.returncode
    finally:
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    raw = (stdout or "").strip()
    payload: dict[str, Any] = {}
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                payload = parsed
        except json.JSONDecodeError:
            payload = {"raw_stdout": raw[-1000:]}
    ok = (rc == 0) and bool(payload.get("ok", True))
    return {
        "ok": ok,
        "skipped": False,
        "returncode": rc,
        "error": "" if ok else ((stderr or "").strip() or str(payload.get("error") or f"nzm check mã {rc}")),
        "payload": payload,
    }


def _discover_active_episodes(vault_path: Path) -> list[str]:
    """Tự phát hiện các bản ghi `viec` có `trang_thai` là `'cần làm'` hoặc `'đang làm'`."""
    records = sql2_bridge._iter_records_in_type(vault_path, "viec")
    found: list[str] = []
    seen: set[str] = set()
    for slug, fields, _body in records:
        st = str(fields.get("trang_thai") or "cần làm").strip()
        if st in _ACTIVE_VIEC_STATES and slug not in seen:
            found.append(slug)
            seen.add(slug)
    return found


def _find_resumable_job(queue: ProductionQueue, project_dir: Path) -> dict[str, Any] | None:
    """Tìm job cũ cùng `project_path` đang ở `interrupted | paused | queued`."""
    try:
        target_norm = str(project_dir.resolve()).lower()
    except OSError:
        target_norm = str(project_dir).lower()

    for job in queue.list_jobs(limit=1000):
        raw_p = str(job.get("project_path") or "").strip()
        if not raw_p:
            continue
        try:
            cand_norm = str(Path(raw_p).resolve()).lower()
        except OSError:
            cand_norm = raw_p.lower()
        if cand_norm == target_norm and str(job.get("status") or "") in _RESUMABLE_JOB_STATES:
            return job
    return None


def _wait_for_jobs(
    queue: ProductionQueue,
    job_ids: list[str],
    *,
    timeout_s: float = 1800.0,
) -> dict[str, dict[str, Any]]:
    """Chờ tất cả `job_ids` đạt trạng thái kết thúc (`done | error | cancelled`)."""
    deadline = time.monotonic() + max(1.0, float(timeout_s))
    final_map: dict[str, dict[str, Any]] = {}
    pending = set(job_ids)

    while pending:
        for jid in list(pending):
            detail = queue.get_job(jid)
            if detail is None:
                final_map[jid] = {"id": jid, "status": "error", "error": "Không tìm thấy job trong hàng đợi."}
                pending.discard(jid)
                continue
            if str(detail.get("status") or "") in JOB_TERMINAL:
                final_map[jid] = detail
                pending.discard(jid)
        if not pending:
            break
        if time.monotonic() >= deadline:
            for jid in list(pending):
                detail = queue.get_job(jid) or {"id": jid, "status": "timeout"}
                detail["timed_out"] = True
                final_map[jid] = detail
            break
        time.sleep(0.05)

    return final_map


def _build_episode_dag_steps(
    *,
    slug: str,
    proj_dir: Path,
    full_tl_path: Path,
    backend: str,
    dry_run: bool,
    nzm_available: bool,
    input_digest: str,
) -> list[dict[str, Any]]:
    """Tạo DAG 4 bước chuẩn: `prepare -> check -> render -> qa_gate`."""
    prepare_out = proj_dir / "cache" / "pipeline_prepare.json"
    check_out = proj_dir / "cache" / "pipeline_check.json"
    render_out = (
        proj_dir / "renders" / "render_dry_receipt.json"
        if dry_run
        else proj_dir / "renders" / "final.mp4"
    )
    qa_out = proj_dir / "cache" / "qa_report.json"

    check_handler = "nzm_cmd" if (nzm_available and not dry_run) else "noop"
    check_payload: dict[str, Any] = (
        {"args": ["check", str(full_tl_path), "--json"]}
        if check_handler == "nzm_cmd"
        else {"mode": "dry_check", "timeline": str(full_tl_path)}
    )

    if dry_run:
        render_handler = "noop"
        render_resource = "cpu_worker"
        render_payload: dict[str, Any] = {
            "mode": "dry_run",
            "backend": backend,
            "timeline": str(full_tl_path),
            "receipt": str(render_out),
        }
    else:
        render_handler = "nzm_cmd"
        render_resource = "cpu_worker" if backend == "cpu" else "gpu_heavy"
        if full_tl_path.is_file():
            resolved_out, _ = incremental.resolve_timeline_output(full_tl_path)
            render_out = resolved_out
            render_hash = incremental.compute_timeline_input_hash(full_tl_path, backend)
        else:
            render_hash = f"{input_digest}:render:{backend}:live"
        render_payload = {
            "args": ["run", str(full_tl_path), "--backend", backend, "--json"],
            "cwd": str(full_tl_path.parent),
            "verify_output": True,
        }

    return [
        {
            "step_key": "prepare",
            "title": f"Chuẩn bị dự án {slug}",
            "depends_on": [],
            "resource_class": "cpu_worker",
            "input_hash": f"{input_digest}:prepare",
            "output_path": str(prepare_out),
            "handler_kind": "noop",
            "payload": {"episode": slug, "phase": "prepare"},
        },
        {
            "step_key": "check",
            "title": f"Kiểm tra timeline {slug}",
            "depends_on": ["prepare"],
            "resource_class": "cpu_worker",
            "input_hash": f"{input_digest}:check",
            "output_path": str(check_out),
            "handler_kind": check_handler,
            "payload": check_payload,
        },
        {
            "step_key": "render",
            "title": f"Dựng video {slug}" + (" (dry-run)" if dry_run else f" ({backend})"),
            "depends_on": ["check"],
            "resource_class": render_resource,
            "input_hash": (f"{input_digest}:render:{backend}:dry" if dry_run else render_hash),
            "output_path": str(render_out),
            "handler_kind": render_handler,
            "payload": render_payload,
        },
        {
            "step_key": "qa_gate",
            "title": f"Cổng QA tiền xuất {slug}",
            "depends_on": ["render"],
            "resource_class": "cpu_worker",
            "input_hash": f"{input_digest}:qa",
            "output_path": str(qa_out),
            "handler_kind": "noop",
            "payload": {"episode": slug, "phase": "qa_gate"},
        },
    ]


def _prepare_episode_project(
    *,
    vault_path: Path,
    slug: str,
    proj_dir: Path,
    nzm_exe_path: Path | None,
    backend: str,
    dry_run: bool,
) -> dict[str, Any]:
    """Chạy bước 1–5 cho một tập: import vault, hotwords/pronunciation, camera, timeline check, QA."""
    import_res = sql2_bridge.import_vault_to_project(
        vault_path,
        proj_dir,
        episode_slug=slug,
        project_name=slug,
    )
    proj = NzmProject.open(proj_dir)

    # 2. Hotwords & từ điển phát âm nhân vật
    voice_lib = vietnamese_ai.CharacterVoiceLibrary(proj)
    char_names = [
        str(c.get("name") or "").strip()
        for c in proj.characters.values()
        if isinstance(c, dict) and str(c.get("name") or "").strip()
    ]
    hotwords = vietnamese_ai.build_asr_hotwords(proj.glossary, extra_terms=char_names)
    existing_prons = voice_lib.get_pronunciations()
    for term, reading in dict(proj.glossary).items():
        t_str = str(term).strip()
        r_str = str(reading).strip()
        if t_str and r_str and t_str not in existing_prons:
            voice_lib.set_pronunciation(t_str, r_str)

    with proj.lock():
        proj.metadata["asr_hotwords"] = hotwords
        proj.metadata["pipeline_backend"] = backend
        proj.save()

    # 3. Camera Director & Continuity Check
    cam_res = animation_studio.apply_camera_direction_to_project(proj)
    continuity_res = animation_studio.check_continuity(proj)

    # 4. Sinh part timeline + full timeline và kiểm tra thật bằng nzm.exe check --json
    part_paths = incremental.write_part_timelines(proj)
    full_tl_dict = incremental.build_full_timeline(proj)
    full_tl_path = proj.project_dir / "timeline" / "full.json"
    _atomic_write_json(full_tl_path, full_tl_dict)
    nzm_check = _run_nzm_check(nzm_exe_path, full_tl_path)

    # 5. Pre-Export QA
    sub_qa = vietnamese_ai.check_subtitle_layout(
        proj.segments,
        width=int(proj.settings.get("width", 1920) or 1920),
        height=int(proj.settings.get("height", 1080) or 1080),
    )
    res_snap = resources.GOVERNOR.snapshot(force_gpu=False)

    continuity_errors = int(continuity_res.get("errors", 0) or 0)
    qa_ok = bool(nzm_check.get("ok")) and bool(sub_qa.get("ok")) and (continuity_errors == 0)

    qa_report_path = proj.project_dir / "cache" / "qa_report.json"
    qa_payload: dict[str, Any] = {
        "generated_at": _now_iso(),
        "episode": slug,
        "backend": backend,
        "dry_run": dry_run,
        "qa_ok": qa_ok,
        "nzm_check": nzm_check,
        "subtitle_qa": sub_qa,
        "continuity": continuity_res,
        "resources": {
            "health": res_snap.get("health"),
            "gpu_name": res_snap.get("gpu_name"),
            "vram_total_mb": res_snap.get("vram_total_mb"),
            "ram_used_pct": res_snap.get("ram_used_pct"),
            "disk_free_gb": res_snap.get("disk_free_gb"),
            "slots": res_snap.get("slots"),
        },
        "hotwords": hotwords,
        "pronunciations_count": len(voice_lib.get_pronunciations()),
        "camera_updated_scenes": list(cam_res.get("updated_scenes") or []),
    }
    _atomic_write_json(qa_report_path, qa_payload)

    prepare_receipt_path = proj.project_dir / "cache" / "pipeline_prepare.json"
    if not prepare_receipt_path.is_file():
        _atomic_write_json(
            prepare_receipt_path,
            {
                "episode": slug,
                "prepared_at": _now_iso(),
                "import": import_res,
                "hotwords": hotwords,
                "pronunciations_count": len(voice_lib.get_pronunciations()),
                "camera_updated_scenes": list(cam_res.get("updated_scenes") or []),
                "part_timelines": [str(p) for p in part_paths],
                "full_timeline": str(full_tl_path),
            },
        )

    with proj.lock():
        proj.artifacts["qa_report"] = str(qa_report_path.relative_to(proj.project_dir)).replace("\\", "/")
        proj.save()

    digest = compute_hash({
        "episode": slug,
        "segments": proj.segments,
        "glossary": proj.glossary,
        "hotwords": hotwords,
        "camera": cam_res.get("updated_scenes") or [],
    })[:16]

    return {
        "slug": slug,
        "project_dir": proj.project_dir,
        "import": import_res,
        "hotwords": hotwords,
        "pronunciations_count": len(voice_lib.get_pronunciations()),
        "camera_updated_scenes": list(cam_res.get("updated_scenes") or []),
        "continuity": continuity_res,
        "part_timelines": [str(p) for p in part_paths],
        "full_timeline": str(full_tl_path),
        "nzm_check": nzm_check,
        "subtitle_qa": sub_qa,
        "qa_ok": qa_ok,
        "qa_report_path": str(qa_report_path),
        "resource_snapshot": qa_payload["resources"],
        "input_digest": digest,
    }


def _check_vault_viec_status_allowed(vault_path: Path, candidate: str) -> str:
    """Đảm bảo trạng thái ghi ngược luôn hợp lệ theo `luat.json`."""
    try:
        luat = sql2_bridge._load_luat(vault_path)
        allowed = (
            ((luat.get("loai") or {}).get("viec") or {})
            .get("truong", {})
            .get("trang_thai", {})
            .get("gia_tri")
        )
        if isinstance(allowed, list) and allowed:
            if candidate in allowed:
                return candidate
            for fallback in ("chờ", "đang làm", "cần làm"):
                if fallback in allowed:
                    return fallback
            return str(allowed[0])
    except Exception:
        pass
    return candidate


def run_batch_pipeline(
    vault_dir: str | Path,
    out_root: str | Path,
    episodes: list[str] | None = None,
    queue_db: str | Path | None = None,
    backend: str = "auto",
    dry_run: bool = False,
    resume: bool = False,
    out_report: str | Path | None = None,
    nzm_exe: str | Path | None = None,
    timeout_s: float = 1800.0,
) -> dict[str, Any]:
    """Điều phối sản xuất hàng loạt đầu-cuối cho danh sách tập từ kho `nZ SQL 2`."""
    t0 = time.monotonic()
    clean_backend = _validate_backend(backend)
    vault_path = Path(vault_dir).resolve()
    out_root_path = Path(out_root).resolve()
    out_root_path.mkdir(parents=True, exist_ok=True)

    nzm_exe_path = Path(nzm_exe).resolve() if nzm_exe is not None else paths.find_nzm_exe()
    q_db_path = Path(queue_db).resolve() if queue_db is not None else (out_root_path / "queue.sqlite")

    if episodes is None:
        episode_list = _discover_active_episodes(vault_path)
    else:
        episode_list = []
        seen_ep: set[str] = set()
        for raw_ep in episodes:
            ep = str(raw_ep or "").strip()
            if ep and ep not in seen_ep:
                episode_list.append(ep)
                seen_ep.add(ep)

    results_by_slug: dict[str, dict[str, Any]] = {}
    job_id_to_slug: dict[str, str] = {}

    gov = resources.ResourceGovernor(register_defaults=False)
    queue = ProductionQueue(
        db_path=q_db_path,
        governor=gov,
        retry_backoff_base_s=0.1 if dry_run else 5.0,
        auto_start=False,
    )
    queue_summary: dict[str, int] = {}

    try:
        for slug in episode_list:
            proj_dir = out_root_path / f"{_safe_slug(slug)}.nzmproject"
            ep_entry: dict[str, Any] = {
                "episode": slug,
                "project_dir": str(proj_dir),
                "ok": False,
                "resumed": False,
                "job_id": "",
                "job_status": "",
                "qa_ok": False,
                "vault_sync": {},
            }
            try:
                prep = _prepare_episode_project(
                    vault_path=vault_path,
                    slug=slug,
                    proj_dir=proj_dir,
                    nzm_exe_path=nzm_exe_path,
                    backend=clean_backend,
                    dry_run=dry_run,
                )
                ep_entry.update({
                    "import": prep["import"],
                    "hotwords": prep["hotwords"],
                    "pronunciations_count": prep["pronunciations_count"],
                    "camera_updated_scenes": prep["camera_updated_scenes"],
                    "continuity": prep["continuity"],
                    "part_timelines": prep["part_timelines"],
                    "full_timeline": prep["full_timeline"],
                    "nzm_check": prep["nzm_check"],
                    "subtitle_qa": prep["subtitle_qa"],
                    "qa_ok": prep["qa_ok"],
                    "qa_report_path": prep["qa_report_path"],
                    "resource_snapshot": prep["resource_snapshot"],
                })

                existing = _find_resumable_job(queue, proj_dir) if resume else None
                if existing is not None:
                    jid = str(existing["id"])
                    queue.resume_job(jid)
                    ep_entry["resumed"] = True
                    ep_entry["job_id"] = jid
                    job_id_to_slug[jid] = slug
                else:
                    steps = _build_episode_dag_steps(
                        slug=slug,
                        proj_dir=proj_dir,
                        full_tl_path=Path(prep["full_timeline"]),
                        backend=clean_backend,
                        dry_run=dry_run,
                        nzm_available=(nzm_exe_path is not None and nzm_exe_path.is_file()),
                        input_digest=prep["input_digest"],
                    )
                    job = queue.submit(
                        f"Sản xuất tập {slug}",
                        steps,
                        project_path=str(proj_dir),
                        priority=3,
                        meta={
                            "episode": slug,
                            "backend": clean_backend,
                            "dry_run": dry_run,
                            "vault_dir": str(vault_path),
                        },
                    )
                    jid = str(job["id"])
                    ep_entry["job_id"] = jid
                    job_id_to_slug[jid] = slug
            except Exception as exc:
                ep_entry["error"] = str(exc)
            results_by_slug[slug] = ep_entry

        # Chờ toàn bộ job hoàn tất
        if job_id_to_slug:
            finished_jobs = _wait_for_jobs(queue, list(job_id_to_slug.keys()), timeout_s=timeout_s)
            for jid, slug in job_id_to_slug.items():
                job_detail = finished_jobs.get(jid) or {}
                ep_entry = results_by_slug[slug]
                jstatus = str(job_detail.get("status") or "error")
                ep_entry["job_status"] = jstatus
                ep_entry["job"] = {
                    "id": jid,
                    "status": jstatus,
                    "progress_pct": job_detail.get("progress_pct", 0),
                    "steps_done": job_detail.get("steps_done", 0),
                    "steps_total": job_detail.get("steps_total", 0),
                    "error": job_detail.get("error", ""),
                    "steps": [
                        {
                            "step_key": st.get("step_key"),
                            "status": st.get("status"),
                            "resource_class": st.get("resource_class"),
                            "handler_kind": st.get("handler_kind"),
                            "output_path": st.get("output_path"),
                        }
                        for st in (job_detail.get("steps") or [])
                    ],
                }
                job_done = jstatus == "done"
                qa_ok = bool(ep_entry.get("qa_ok"))
                ep_entry["ok"] = job_done and qa_ok

                # Ghi placeholder receipt khi dry_run nếu bước render là noop
                if dry_run and job_done:
                    receipt = Path(ep_entry["project_dir"]) / "renders" / "render_dry_receipt.json"
                    if receipt.is_file():
                        try:
                            existing_txt = receipt.read_text(encoding="utf-8").strip()
                        except OSError:
                            existing_txt = ""
                        if existing_txt == "ok":
                            _atomic_write_json(
                                receipt,
                                {
                                    "dry_run": True,
                                    "episode": slug,
                                    "backend": clean_backend,
                                    "completed_at": _now_iso(),
                                    "job_id": jid,
                                },
                            )

                # 8. Đồng bộ ngược về nZ SQL 2 (strict luat.json enum)
                target_status = "xong" if (job_done and qa_ok) else "chờ"
                safe_status = _check_vault_viec_status_allowed(vault_path, target_status)
                note_parts = [
                    f"Pipeline {'dry-run' if dry_run else 'live'}",
                    f"backend={clean_backend}",
                    f"job={jstatus}",
                    f"qa={'OK' if qa_ok else 'WARN'}",
                ]
                if ep_entry.get("resumed"):
                    note_parts.append("resumed=true")
                if not qa_ok:
                    chk = ep_entry.get("nzm_check") or {}
                    sub = ep_entry.get("subtitle_qa") or {}
                    cont = ep_entry.get("continuity") or {}
                    if not chk.get("ok"):
                        note_parts.append("nzm_check=FAIL")
                    if not sub.get("ok"):
                        note_parts.append(f"sub_issues={sub.get('issue_count', 0)}")
                    if int(cont.get("errors", 0) or 0) > 0:
                        note_parts.append(f"cont_errors={cont.get('errors', 0)}")
                try:
                    sync_res = sql2_bridge.sync_project_status_to_vault(
                        ep_entry["project_dir"],
                        vault_path,
                        work_slug=slug,
                        status=safe_status,
                        summary_note=" · ".join(note_parts),
                    )
                    ep_entry["vault_sync"] = sync_res
                except Exception as exc:
                    ep_entry["vault_sync"] = {"ok": False, "error": str(exc)}
                    ep_entry["ok"] = False

        queue_summary = queue.summary()
    finally:
        queue.stop(timeout_s=5.0)

    ordered_results = [results_by_slug[slug] for slug in episode_list]
    completed = [r["episode"] for r in ordered_results if r.get("ok")]
    failed = [r["episode"] for r in ordered_results if not r.get("ok")]
    report: dict[str, Any] = {
        "ok": len(failed) == 0,
        "backend": clean_backend,
        "dry_run": bool(dry_run),
        "resume": bool(resume),
        "episodes": episode_list,
        "completed": completed,
        "failed": failed,
        "queue_summary": queue_summary,
        "elapsed_s": round(max(0.0, time.monotonic() - t0), 3),
        "results": ordered_results,
    }

    if out_report is not None:
        _atomic_write_json(Path(out_report).resolve(), report)

    return report


def _create_mock_vault(vault_dir: Path) -> Path:
    """Tạo kho `nZ SQL 2` giả lập gồm 2 tập thoại ngắn chuẩn QA, 2 nhân vật và 1 từ điển."""
    vault_dir.mkdir(parents=True, exist_ok=True)
    luat = {
        "phien_ban": 1,
        "loai": {
            "nhan_vat": {
                "luu": "json",
                "mo_ta": "Nhân vật",
                "tieu_de": "ten",
                "truong": {
                    "ten": {"kieu": "text", "bat_buoc": True},
                    "giong": {"kieu": "text"},
                    "vai_tro": {"kieu": "text"},
                },
            },
            "tu_dien": {
                "luu": "md",
                "mo_ta": "Từ điển thuật ngữ",
                "tieu_de": "ten",
                "truong": {
                    "ten": {"kieu": "text", "bat_buoc": True},
                },
            },
            "viec": {
                "luu": "md",
                "mo_ta": "Việc cần làm",
                "tieu_de": "ten",
                "truong": {
                    "ten": {"kieu": "text", "bat_buoc": True},
                    "trang_thai": {
                        "kieu": "enum",
                        "mac_dinh": "cần làm",
                        "gia_tri": ["cần làm", "đang làm", "chờ", "xong", "hủy"],
                    },
                    "uu_tien": {"kieu": "int", "min": 1, "max": 5},
                },
            },
            "nhat_ky": {
                "luu": "lo",
                "mo_ta": "Nhật ký",
                "tieu_de": "noi_dung_ngan",
                "truong": {
                    "luc": {"kieu": "datetime", "bat_buoc": True},
                    "noi_dung_ngan": {"kieu": "text", "bat_buoc": True},
                    "viec": {"kieu": "ref", "toi": "viec"},
                },
            },
        },
    }
    _atomic_write_json(vault_dir / "kho.json", {"ten": "Mock nZ Media Vault", "phien_ban": 1})
    _atomic_write_json(vault_dir / "luat.json", luat)

    nv_dir = vault_dir / "du-lieu" / "nhan_vat"
    nv_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(nv_dir / "mai.json", {"ten": "Mai", "giong": "mai_anh", "vai_tro": "Nữ chính"})
    _atomic_write_json(nv_dir / "nam.json", {"ten": "Nam", "giong": "minh_khoi", "vai_tro": "Nam chính"})

    td_dir = vault_dir / "du-lieu" / "tu_dien"
    td_dir.mkdir(parents=True, exist_ok=True)
    (td_dir / "ten_rieng.md").write_text(
        "---\nten: Từ điển tên riêng\n---\n"
        "- NZM: en zét em\n"
        "- Hà Nội: hà nội\n",
        encoding="utf-8",
    )

    viec_dir = vault_dir / "du-lieu" / "viec"
    viec_dir.mkdir(parents=True, exist_ok=True)
    (viec_dir / "tap_01.md").write_text(
        "---\nten: Tập 01 — Khởi đầu\ntrang_thai: cần làm\nuu_tien: 1\n---\n"
        "Mai: Chào Nam, hôm nay trời đẹp!\n"
        "Nam: Ừ, mình đi Hà Nội thôi.\n",
        encoding="utf-8",
    )
    (viec_dir / "tap_02.md").write_text(
        "---\nten: Tập 02 — Hành trình\ntrang_thai: đang làm\nuu_tien: 2\n---\n"
        "Nam: NZM đã sẵn sàng chưa?\n"
        "Mai: Sẵn sàng rồi, bắt đầu nhé!\n",
        encoding="utf-8",
    )
    return vault_dir


def _seed_interrupted_job_for_selftest(queue_db: Path, project_dir: Path, slug: str) -> str:
    """Chèn một job `interrupted` với bước 1–2 `done` và bước 3–4 `interrupted` kèm `.part`."""
    q = ProductionQueue(db_path=queue_db, auto_start=False)
    try:
        cache_dir = project_dir / "cache"
        renders_dir = project_dir / "renders"
        cache_dir.mkdir(parents=True, exist_ok=True)
        renders_dir.mkdir(parents=True, exist_ok=True)

        p1 = cache_dir / "pipeline_prepare.json"
        p2 = cache_dir / "pipeline_check.json"
        p3 = renders_dir / "render_dry_receipt.json"
        p4 = cache_dir / "qa_report.json"

        for fp, hval in ((p1, "self-h1"), (p2, "self-h2")):
            fp.write_text('{"seeded": true}\n', encoding="utf-8")
            Path(str(fp) + ".nzmhash").write_text(hval, encoding="utf-8")

        stale_part = Path(str(p3) + ".part")
        stale_part.write_bytes(b"stale-partial-data")

        now = time.time()
        jid = "selftest_" + hashlib.sha1(slug.encode("utf-8")).hexdigest()[:6]
        import contextlib

        with contextlib.closing(q._connect()) as conn:
            with conn:
                conn.execute(
                    "INSERT INTO jobs(id, title, project_path, priority, status, created_at, updated_at, meta_json) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (jid, f"Resume {slug}", str(project_dir), 2, "interrupted", now, now, "{}"),
                )
                steps = [
                    ("prepare", 0, "[]", "self-h1", str(p1), "done", 1, 100),
                    ("check", 1, '["prepare"]', "self-h2", str(p2), "done", 1, 100),
                    ("render", 2, '["check"]', "self-h3", str(p3), "interrupted", 1, 40),
                    ("qa_gate", 3, '["render"]', "self-h4", str(p4), "interrupted", 0, 0),
                ]
                for skey, pos, deps, ih, op, st, att, prog in steps:
                    conn.execute(
                        "INSERT INTO job_steps("
                        "job_id, step_key, title, position, depends_on_json, resource_class, "
                        "input_hash, output_path, status, attempts, max_retries, progress, handler_kind, payload_json"
                        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (jid, skey, skey, pos, deps, "cpu_worker", ih, op, st, att, 2, prog, "noop", "{}"),
                    )
        return jid
    finally:
        q.stop()


def _run_self_test() -> int:
    with tempfile.TemporaryDirectory(prefix="nzm_pipeline_selftest_") as td:
        root = Path(td)
        vault_dir = _create_mock_vault(root / "vault")
        out_root = root / "out"
        q_db = root / "queue.sqlite"

        batch_res = run_batch_pipeline(
            vault_dir=vault_dir,
            out_root=out_root,
            queue_db=q_db,
            backend="auto",
            dry_run=True,
            resume=False,
        )

        # Kiểm chứng khôi phục sau gián đoạn trên tập_01
        ep1_dir = out_root / "tap_01.nzmproject"
        seeded_jid = _seed_interrupted_job_for_selftest(q_db, ep1_dir, "tap_01")
        stale_part = ep1_dir / "renders" / "render_dry_receipt.json.part"
        part_existed_before = stale_part.is_file()

        resume_res = run_batch_pipeline(
            vault_dir=vault_dir,
            out_root=out_root,
            episodes=["tap_01"],
            queue_db=q_db,
            backend="auto",
            dry_run=True,
            resume=True,
        )

        ep1_after = resume_res["results"][0] if resume_res["results"] else {}
        steps_after = {
            s["step_key"]: s["status"]
            for s in ((ep1_after.get("job") or {}).get("steps") or [])
        }
        resume_ok = (
            bool(resume_res.get("ok"))
            and ep1_after.get("resumed") is True
            and ep1_after.get("job_id") == seeded_jid
            and part_existed_before
            and not stale_part.exists()
            and steps_after.get("prepare") == "done"
            and steps_after.get("check") == "done"
            and steps_after.get("render") == "done"
            and steps_after.get("qa_gate") == "done"
        )

        payload = {
            "ok": bool(batch_res.get("ok")) and resume_ok,
            "self_test": True,
            "batch": batch_res,
            "resume_check": {
                "ok": resume_ok,
                "seeded_job_id": seeded_jid,
                "stale_part_cleaned": part_existed_before and not stale_part.exists(),
                "steps_after": steps_after,
                "resumed_flag": ep1_after.get("resumed"),
            },
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["ok"] else 1


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="run_production_pipeline",
        description="Điều phối sản xuất hàng loạt đầu-cuối cho nZ Media 1.0 (0% PyTorch / 0% CUDA).",
    )
    ap.add_argument("--vault", default="", help="Thư mục kho nZ SQL 2 (chứa luat.json và du-lieu/)")
    ap.add_argument("--episodes", default="", help="Danh sách slug tập cách nhau bằng dấu phẩy (bỏ trống = tự phát hiện)")
    ap.add_argument("--out-root", default="", help="Thư mục đích chứa các gói *.nzmproject/")
    ap.add_argument("--queue-db", default="", help="Đường dẫn SQLite WAL của ProductionQueue")
    ap.add_argument("--backend", default="auto", help="Backend dựng hình: auto | cpu | gpu (không tự hạ gpu)")
    ap.add_argument("--dry-run", action="store_true", help="Chạy mô phỏng bước render bằng noop, không mã hóa MP4")
    ap.add_argument("--resume", action="store_true", help="Tiếp tục job interrupted/paused/queued thay vì tạo trùng")
    ap.add_argument("--out-report", default="", help="Ghi báo cáo JSON tổng kết ra đường dẫn chỉ định")
    ap.add_argument("--nzm-exe", default="", help="Đường dẫn tùy chọn tới nzm.exe")
    ap.add_argument("--timeout", type=float, default=1800.0, help="Thời gian chờ tối đa cho các job (giây)")
    ap.add_argument("--self-test", action="store_true", help="Tự kiểm thử E2E bằng kho mock 2 tập + mô phỏng resume")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = _build_parser()
    args = ap.parse_args(argv)

    if args.self_test:
        return _run_self_test()

    if not args.vault or not args.out_root:
        ap.error("Cần truyền --vault và --out-root (hoặc dùng --self-test).")

    episodes: list[str] | None = None
    if str(args.episodes or "").strip():
        episodes = [s.strip() for s in str(args.episodes).split(",") if s.strip()]

    try:
        report = run_batch_pipeline(
            vault_dir=args.vault,
            out_root=args.out_root,
            episodes=episodes,
            queue_db=(args.queue_db or None),
            backend=args.backend,
            dry_run=bool(args.dry_run),
            resume=bool(args.resume),
            out_report=(args.out_report or None),
            nzm_exe=(args.nzm_exe or None),
            timeout_s=float(args.timeout),
        )
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
