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
from typing import Any, Callable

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
VALID_AUDIO_MODES: tuple[str, ...] = ("auto", "voiced", "silent")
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


def _validate_audio_mode(audio_mode: str) -> str:
    val = str(audio_mode or "auto").strip().lower()
    if val not in VALID_AUDIO_MODES:
        raise ValueError(f"audio_mode không hợp lệ: {audio_mode!r}. Chỉ chấp nhận {VALID_AUDIO_MODES}.")
    return val


def _probe_media_streams(mp4_path: Path) -> dict[str, Any]:
    """Kiểm tra luồng video/audio thực tế của MP4 bằng `ffprobe` hoặc `ffmpeg` (đóng sạch pipe)."""
    import shutil

    out: dict[str, Any] = {
        "ok": False,
        "has_video": False,
        "has_audio": False,
        "video_codec": "",
        "audio_codec": "",
        "width": 0,
        "height": 0,
        "fps": 0.0,
        "duration_s": 0.0,
        "audio_duration_s": 0.0,
        "error": "",
    }
    if not mp4_path.is_file():
        out["error"] = f"Không tìm thấy file: {mp4_path}"
        return out

    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        proc = subprocess.Popen(
            [
                ffprobe,
                "-v", "error",
                "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate,duration:format=duration",
                "-of", "json",
                str(mp4_path),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
        )
        try:
            stdout, stderr = proc.communicate(timeout=20.0)
            rc = proc.returncode
        finally:
            for st in (proc.stdout, proc.stderr):
                if st is not None:
                    try:
                        st.close()
                    except Exception:
                        pass
        if rc == 0 and stdout.strip():
            try:
                parsed = json.loads(stdout)
                fmt_dur = float(((parsed.get("format") or {}).get("duration")) or 0.0)
                out["duration_s"] = round(fmt_dur, 3)
                for s in (parsed.get("streams") or []):
                    ctype = str(s.get("codec_type") or "")
                    if ctype == "video" and not out["has_video"]:
                        out["has_video"] = True
                        out["video_codec"] = str(s.get("codec_name") or "")
                        out["width"] = int(s.get("width") or 0)
                        out["height"] = int(s.get("height") or 0)
                        rfr = str(s.get("r_frame_rate") or "")
                        if "/" in rfr:
                            num, den = rfr.split("/", 1)
                            if float(den or 0) > 0:
                                out["fps"] = round(float(num) / float(den), 3)
                        if not out["duration_s"] and s.get("duration"):
                            out["duration_s"] = round(float(s["duration"]), 3)
                    elif ctype == "audio" and not out["has_audio"]:
                        out["has_audio"] = True
                        out["audio_codec"] = str(s.get("codec_name") or "")
                        out["audio_duration_s"] = round(float(s.get("duration") or fmt_dur or 0.0), 3)
                out["ok"] = out["has_video"] and out["duration_s"] > 0.0
                if not out["ok"]:
                    out["error"] = "MP4 không có luồng video hợp lệ hoặc thời lượng = 0."
                return out
            except Exception as exc:
                out["error"] = f"Lỗi phân tích ffprobe JSON: {exc}"

    try:
        import imageio_ffmpeg

        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        ffmpeg_exe = shutil.which("ffmpeg") or ""
    if not ffmpeg_exe:
        out["error"] = "Không tìm thấy ffprobe hoặc ffmpeg để kiểm tra luồng MP4."
        return out

    proc = subprocess.Popen(
        [ffmpeg_exe, "-hide_banner", "-i", str(mp4_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )
    try:
        _, stderr = proc.communicate(timeout=20.0)
    finally:
        for st in (proc.stdout, proc.stderr):
            if st is not None:
                try:
                    st.close()
                except Exception:
                    pass
    txt = stderr or ""
    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", txt)
    if m_dur:
        dur = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))
        out["duration_s"] = round(dur, 3)
    m_v = re.search(r"Stream\s+#\d+:\d+.*?:\s*Video:\s*([a-zA-Z0-9_]+).*?,\s*(\d+)x(\d+).*?(\d+(?:\.\d+)?)\s*fps", txt)
    if m_v:
        out["has_video"] = True
        out["video_codec"] = m_v.group(1)
        out["width"] = int(m_v.group(2))
        out["height"] = int(m_v.group(3))
        out["fps"] = float(m_v.group(4))
    m_a = re.search(r"Stream\s+#\d+:\d+.*?:\s*Audio:\s*([a-zA-Z0-9_]+)", txt)
    if m_a:
        out["has_audio"] = True
        out["audio_codec"] = m_a.group(1)
        out["audio_duration_s"] = out["duration_s"]
    out["ok"] = out["has_video"] and out["duration_s"] > 0.0
    if not out["ok"] and not out["error"]:
        out["error"] = "Không đọc được luồng video hợp lệ từ MP4."
    return out


def _verify_live_output_mp4(
    mp4_path: Path,
    *,
    audio_mode: str,
    expected_segments: list[dict[str, Any]],
    run_started_at: float,
    render_step_status: str,
) -> dict[str, Any]:
    """Xác minh MP4 thật của lần chạy live (chữ ký container, luồng hình/tiếng, thời lượng)."""
    warnings: list[str] = []
    if not mp4_path.is_file():
        return {"ok": False, "path": str(mp4_path), "error": f"Thiếu file MP4 đầu ra: {mp4_path}", "warnings": warnings}
    st = mp4_path.stat()
    if st.st_size <= 0:
        return {"ok": False, "path": str(mp4_path), "error": f"File MP4 rỗng (0 byte): {mp4_path}", "warnings": warnings}
    with open(mp4_path, "rb") as fh:
        hdr = fh.read(64)
    if b"ftyp" not in hdr:
        return {"ok": False, "path": str(mp4_path), "error": f"MP4 thiếu header ftyp: {mp4_path}", "warnings": warnings}
    if render_step_status != "skipped" and (st.st_mtime + 1.5) < run_started_at:
        return {
            "ok": False,
            "path": str(mp4_path),
            "error": "File MP4 cũ hơn thời điểm chạy live hiện tại.",
            "warnings": warnings,
        }

    probe = _probe_media_streams(mp4_path)
    if not probe.get("ok"):
        return {
            "ok": False,
            "path": str(mp4_path),
            "size_bytes": int(st.st_size),
            "probe": probe,
            "error": str(probe.get("error") or "MP4 không giải mã được."),
            "warnings": warnings,
        }

    has_audio = bool(probe.get("has_audio"))
    dur_s = float(probe.get("duration_s") or 0.0)
    aud_dur_s = float(probe.get("audio_duration_s") or 0.0)
    effective_mode = "voiced" if has_audio else "silent"

    if audio_mode == "silent":
        if has_audio:
            return {
                "ok": False,
                "path": str(mp4_path),
                "size_bytes": int(st.st_size),
                "audio_mode": audio_mode,
                "effective_audio_mode": effective_mode,
                "probe": probe,
                "error": "Chế độ phim câm (--audio-mode silent) nhưng MP4 đầu ra vẫn chứa luồng âm thanh.",
                "warnings": warnings,
            }
    elif audio_mode == "voiced":
        if not has_audio or aud_dur_s <= 0.0:
            return {
                "ok": False,
                "path": str(mp4_path),
                "size_bytes": int(st.st_size),
                "audio_mode": audio_mode,
                "effective_audio_mode": effective_mode,
                "probe": probe,
                "error": "Chế độ có lời (--audio-mode voiced) nhưng MP4 không có luồng âm thanh.",
                "warnings": warnings,
            }
        max_delta = max(1.5, 0.35 * dur_s)
        if abs(dur_s - aud_dur_s) > max_delta:
            return {
                "ok": False,
                "path": str(mp4_path),
                "size_bytes": int(st.st_size),
                "audio_mode": audio_mode,
                "effective_audio_mode": effective_mode,
                "probe": probe,
                "error": f"Lệch thời lượng hình ({dur_s:.2f}s) và tiếng ({aud_dur_s:.2f}s).",
                "warnings": warnings,
            }
        for seg in expected_segments:
            txt = str(seg.get("dst_text") or seg.get("src_text") or "").strip()
            if not txt:
                continue
            if not str(seg.get("voice_file") or "").strip():
                return {
                    "ok": False,
                    "path": str(mp4_path),
                    "audio_mode": audio_mode,
                    "probe": probe,
                    "error": f"Segment {seg.get('id')} thiếu voice_file ở chế độ có lời.",
                    "warnings": warnings,
                }
            if float(seg.get("end", 0.0)) > dur_s + 1.0:
                return {
                    "ok": False,
                    "path": str(mp4_path),
                    "audio_mode": audio_mode,
                    "probe": probe,
                    "error": f"Segment {seg.get('id')} vượt quá thời lượng video ({dur_s:.2f}s).",
                    "warnings": warnings,
                }
    elif audio_mode == "auto" and not has_audio:
        warnings.append(
            "Xuất không có luồng âm thanh (chế độ hình/phụ đề); truyền --audio-mode voiced để tạo & kiểm tra giọng đọc hoặc --silent để xác nhận phim câm."
        )

    return {
        "ok": True,
        "path": str(mp4_path),
        "size_bytes": int(st.st_size),
        "audio_mode": audio_mode,
        "effective_audio_mode": effective_mode,
        "probe": probe,
        "warnings": warnings,
    }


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
    audio_mode: str = "auto",
) -> list[dict[str, Any]]:
    """Tạo DAG 4 bước chuẩn: `prepare -> check -> render -> qa_gate` (tách riêng file dry-run và live)."""
    if dry_run:
        prepare_out = proj_dir / "cache" / "pipeline_prepare_dry.json"
        check_out = proj_dir / "cache" / "pipeline_check_dry.json"
        render_out = proj_dir / "renders" / "render_dry_receipt.json"
        qa_out = proj_dir / "cache" / "qa_report_dry.json"
        return [
            {
                "step_key": "prepare",
                "title": f"Chuẩn bị dự án {slug} (dry-run)",
                "depends_on": [],
                "resource_class": "cpu_worker",
                "input_hash": f"{input_digest}:prepare:dry",
                "output_path": str(prepare_out),
                "handler_kind": "noop",
                "payload": {"episode": slug, "phase": "prepare", "dry_run": True},
            },
            {
                "step_key": "check",
                "title": f"Kiểm tra timeline {slug} (dry-run)",
                "depends_on": ["prepare"],
                "resource_class": "cpu_worker",
                "input_hash": f"{input_digest}:check:dry",
                "output_path": str(check_out),
                "handler_kind": "noop",
                "payload": {"mode": "dry_check", "timeline": str(full_tl_path)},
            },
            {
                "step_key": "render",
                "title": f"Dựng video {slug} (dry-run)",
                "depends_on": ["check"],
                "resource_class": "cpu_worker",
                "input_hash": f"{input_digest}:render:{backend}:dry",
                "output_path": str(render_out),
                "handler_kind": "noop",
                "payload": {
                    "mode": "dry_run",
                    "backend": backend,
                    "timeline": str(full_tl_path),
                    "receipt": str(render_out),
                },
            },
            {
                "step_key": "qa_gate",
                "title": f"Cổng QA tiền xuất {slug} (dry-run)",
                "depends_on": ["render"],
                "resource_class": "cpu_worker",
                "input_hash": f"{input_digest}:qa:dry",
                "output_path": str(qa_out),
                "handler_kind": "noop",
                "payload": {"episode": slug, "phase": "qa_gate", "dry_run": True},
            },
        ]

    prepare_out = proj_dir / "cache" / "pipeline_prepare.json"
    check_out = proj_dir / "cache" / "pipeline_check.json"
    qa_out = proj_dir / "cache" / "qa_report_live_gate.json"
    if full_tl_path.is_file():
        resolved_out, _ = incremental.resolve_timeline_output(full_tl_path)
        render_out = resolved_out
        check_hash = f"{incremental.compute_timeline_input_hash(full_tl_path, 'check')}:nzm_check:{audio_mode}:live"
        render_hash = f"{incremental.compute_timeline_input_hash(full_tl_path, backend)}:{audio_mode}"
    else:
        render_out = proj_dir / "renders" / "final.mp4"
        check_hash = f"{input_digest}:nzm_check:{audio_mode}:live"
        render_hash = f"{input_digest}:render:{backend}:{audio_mode}:live"

    render_resource = "cpu_worker" if backend == "cpu" else "gpu_heavy"
    return [
        {
            "step_key": "prepare",
            "title": f"Chuẩn bị dự án {slug}",
            "depends_on": [],
            "resource_class": "cpu_worker",
            "input_hash": f"{input_digest}:prepare:live",
            "output_path": str(prepare_out),
            "handler_kind": "noop",
            "payload": {"episode": slug, "phase": "prepare"},
        },
        {
            "step_key": "check",
            "title": f"Kiểm tra timeline {slug}",
            "depends_on": ["prepare"],
            "resource_class": "cpu_worker",
            "max_retries": 0,
            "input_hash": check_hash,
            "output_path": str(check_out),
            "handler_kind": "nzm_check" if nzm_available else "noop",
            "payload": (
                {"timeline": str(full_tl_path), "cwd": str(full_tl_path.parent)}
                if nzm_available
                else {"mode": "no_nzm", "timeline": str(full_tl_path)}
            ),
        },
        {
            "step_key": "render",
            "title": f"Dựng video {slug} ({backend})",
            "depends_on": ["check"],
            "resource_class": render_resource,
            "input_hash": render_hash,
            "output_path": str(render_out),
            "handler_kind": "nzm_cmd",
            "payload": {
                "args": ["run", str(full_tl_path), "--backend", backend, "--json"],
                "cwd": str(full_tl_path.parent),
                "verify_output": True,
            },
        },
        {
            "step_key": "qa_gate",
            "title": f"Cổng QA tiền xuất {slug}",
            "depends_on": ["render"],
            "resource_class": "cpu_worker",
            "input_hash": f"{input_digest}:qa:live",
            "output_path": str(qa_out),
            "handler_kind": "noop",
            "payload": {"episode": slug, "phase": "qa_gate"},
        },
    ]


def _synthesize_project_voices(
    proj_dir: Path,
    *,
    voice_synth_fn: Callable[[dict[str, Any], Path], Any] | None = None,
) -> dict[str, Any]:
    """Tổng hợp giọng đọc cho các segment bẩn và ghép thành `assets/audio/vocals_mix.wav`."""
    vitts_dir = REPO_ROOT / "apps" / "nZ_vi_tts"
    if str(vitts_dir) not in sys.path:
        sys.path.insert(0, str(vitts_dir))
    import nzm_project_bridge as vitts_bridge  # type: ignore

    synth_res = vitts_bridge.synthesize_dirty_segments(proj_dir, synth_fn=voice_synth_fn)
    proj = NzmProject.open(proj_dir)
    mixed = incremental.mix_segment_voices_to_wav(proj)
    return {
        "synthesized": synth_res,
        "vocals_wav": str(mixed) if mixed is not None else "",
    }


def _prepare_episode_project(
    *,
    vault_path: Path,
    slug: str,
    proj_dir: Path,
    nzm_exe_path: Path | None,
    backend: str,
    dry_run: bool,
    audio_mode: str = "auto",
    voice_synth_fn: Callable[[dict[str, Any], Path], Any] | None = None,
) -> dict[str, Any]:
    """Chạy bước 1–5 cho một tập: import vault, hotwords/pronunciation, voice (nếu voiced), camera, timeline check, QA."""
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
        proj.metadata["audio_mode"] = audio_mode
        proj.save()

    voice_res: dict[str, Any] = {"skipped": True, "reason": f"audio_mode={audio_mode},dry_run={dry_run}"}
    if not dry_run and audio_mode == "voiced":
        try:
            voice_res = _synthesize_project_voices(proj_dir, voice_synth_fn=voice_synth_fn)
        except Exception as exc:
            voice_res = {"ok": False, "error": str(exc)}
        proj = NzmProject.open(proj_dir)

    # 3. Camera Director & Continuity Check
    cam_res = animation_studio.apply_camera_direction_to_project(proj)
    continuity_res = animation_studio.check_continuity(proj)

    # 4. Sinh part timeline, final.srt + full timeline và kiểm tra thật bằng nzm.exe check --json
    part_paths = incremental.write_part_timelines(proj)
    final_srt_path = incremental.write_final_srt(proj)
    full_tl_dict = incremental.build_full_timeline(proj, audio_mode=audio_mode)
    full_tl_path = proj.project_dir / "timeline" / "full.json"
    _atomic_write_json(full_tl_path, full_tl_dict)
    srt_sync = incremental.verify_subtitles_sync(proj)
    rebuild_plan = srt_sync.get("rebuild_plan") or incremental.plan_incremental_rebuild(proj)
    nzm_check = _run_nzm_check(nzm_exe_path, full_tl_path)

    # 5. Pre-Export QA
    sub_qa = vietnamese_ai.check_subtitle_layout(
        proj.segments,
        width=int(proj.settings.get("width", 1920) or 1920),
        height=int(proj.settings.get("height", 1080) or 1080),
    )
    res_snap = resources.GOVERNOR.snapshot(force_gpu=False)

    continuity_errors = int(continuity_res.get("errors", 0) or 0)
    voice_ok = not (not dry_run and audio_mode == "voiced" and voice_res.get("ok") is False)
    qa_ok = (
        bool(nzm_check.get("ok"))
        and bool(sub_qa.get("ok"))
        and bool(srt_sync.get("ok"))
        and (continuity_errors == 0)
        and voice_ok
    )

    qa_report_path = proj.project_dir / "cache" / "qa_report.json"
    qa_payload: dict[str, Any] = {
        "generated_at": _now_iso(),
        "episode": slug,
        "backend": backend,
        "audio_mode": audio_mode,
        "dry_run": dry_run,
        "qa_ok": qa_ok,
        "nzm_check": nzm_check,
        "subtitle_qa": sub_qa,
        "srt_sync": srt_sync,
        "rebuild_plan": rebuild_plan,
        "script_sync": {
            "source_script_hash": import_res.get("source_script_hash", ""),
            "script_changed": bool(import_res.get("script_changed")),
            "updated_segments": list(import_res.get("updated_segments") or []),
            "conflicts": list(import_res.get("conflicts") or []),
            "has_conflicts": bool(import_res.get("has_conflicts")),
        },
        "voice_synthesis": voice_res,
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

    prepare_name = "pipeline_prepare_dry.json" if dry_run else "pipeline_prepare.json"
    prepare_receipt_path = proj.project_dir / "cache" / prepare_name
    _atomic_write_json(
        prepare_receipt_path,
        {
            "episode": slug,
            "dry_run": dry_run,
            "prepared_at": _now_iso(),
            "import": import_res,
            "hotwords": hotwords,
            "pronunciations_count": len(voice_lib.get_pronunciations()),
            "camera_updated_scenes": list(cam_res.get("updated_scenes") or []),
            "part_timelines": [str(p) for p in part_paths],
            "final_srt": str(final_srt_path) if final_srt_path is not None else "",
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
        "vocals_wav": proj.artifacts.get("vocals_wav", ""),
        "audio_mode": audio_mode,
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
        "final_srt": str(final_srt_path) if final_srt_path is not None else "",
        "full_timeline": str(full_tl_path),
        "nzm_check": nzm_check,
        "subtitle_qa": sub_qa,
        "srt_sync": srt_sync,
        "rebuild_plan": rebuild_plan,
        "script_sync": qa_payload["script_sync"],
        "voice_synthesis": voice_res,
        "qa_ok": qa_ok,
        "qa_report_path": str(qa_report_path),
        "resource_snapshot": qa_payload["resources"],
        "input_digest": digest,
        "segments": list(proj.segments),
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
    audio_mode: str = "auto",
    allow_empty: bool = False,
    voice_synth_fn: Callable[[dict[str, Any], Path], Any] | None = None,
) -> dict[str, Any]:
    """Điều phối sản xuất hàng loạt đầu-cuối cho danh sách tập từ kho `nZ SQL 2`."""
    t0 = time.monotonic()
    run_started_wall = time.time()
    clean_backend = _validate_backend(backend)
    clean_audio_mode = _validate_audio_mode(audio_mode)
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

    if not episode_list:
        msg = "Không có tập nào được chọn để sản xuất (không có việc ở trạng thái 'cần làm' hoặc 'đang làm')."
        empty_report: dict[str, Any] = {
            "ok": bool(allow_empty),
            "status": "no_episodes",
            "empty_selection": True,
            "selected_count": 0,
            "message": msg,
            "warnings": [msg],
            "backend": clean_backend,
            "audio_mode": clean_audio_mode,
            "dry_run": bool(dry_run),
            "resume": bool(resume),
            "episodes": [],
            "completed": [],
            "failed": [],
            "queue_summary": {},
            "elapsed_s": round(max(0.0, time.monotonic() - t0), 3),
            "results": [],
        }
        if out_report is not None:
            _atomic_write_json(Path(out_report).resolve(), empty_report)
        return empty_report

    results_by_slug: dict[str, dict[str, Any]] = {}
    job_id_to_slug: dict[str, str] = {}
    batch_warnings: list[str] = []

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
                    audio_mode=clean_audio_mode,
                    voice_synth_fn=voice_synth_fn,
                )
                ep_entry.update({
                    "import": prep["import"],
                    "hotwords": prep["hotwords"],
                    "pronunciations_count": prep["pronunciations_count"],
                    "camera_updated_scenes": prep["camera_updated_scenes"],
                    "continuity": prep["continuity"],
                    "part_timelines": prep["part_timelines"],
                    "final_srt": prep["final_srt"],
                    "full_timeline": prep["full_timeline"],
                    "nzm_check": prep["nzm_check"],
                    "subtitle_qa": prep["subtitle_qa"],
                    "srt_sync": prep["srt_sync"],
                    "rebuild_plan": prep["rebuild_plan"],
                    "script_sync": prep["script_sync"],
                    "voice_synthesis": prep["voice_synthesis"],
                    "qa_ok": prep["qa_ok"],
                    "qa_report_path": prep["qa_report_path"],
                    "resource_snapshot": prep["resource_snapshot"],
                    "_segments": prep["segments"],
                })

                if not dry_run and not prep["qa_ok"]:
                    ep_entry.pop("_segments", None)
                    err_parts: list[str] = []
                    v_res = prep.get("voice_synthesis") or {}
                    if isinstance(v_res, dict) and v_res.get("ok") is False and v_res.get("error"):
                        err_parts.append(str(v_res["error"]))
                    chk_res = prep.get("nzm_check") or {}
                    if not chk_res.get("ok"):
                        err_parts.append(str(chk_res.get("error") or "nzm check thất bại"))
                    if int((prep.get("continuity") or {}).get("errors", 0) or 0) > 0:
                        err_parts.append("continuity_errors")
                    if not (prep.get("subtitle_qa") or {}).get("ok"):
                        err_parts.append("subtitle_qa_failed")
                    if not (prep.get("srt_sync") or {}).get("ok"):
                        err_parts.append("srt_sync_failed")
                    ep_entry["ok"] = False
                    ep_entry["job_status"] = "blocked_precheck"
                    ep_entry["error"] = "; ".join(err_parts) or "Tiền kiểm QA thất bại; hủy render để tránh ghi đè MP4."
                    safe_status = _check_vault_viec_status_allowed(vault_path, "chờ")
                    try:
                        ep_entry["vault_sync"] = sql2_bridge.sync_project_status_to_vault(
                            ep_entry["project_dir"],
                            vault_path,
                            work_slug=slug,
                            status=safe_status,
                            summary_note=f"Pipeline blocked trước render: {ep_entry['error']}",
                        )
                    except Exception as exc:
                        ep_entry["vault_sync"] = {"ok": False, "error": str(exc)}
                else:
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
                            audio_mode=clean_audio_mode,
                        )
                        job = queue.submit(
                            f"Sản xuất tập {slug}",
                            steps,
                            project_path=str(proj_dir),
                            priority=3,
                            meta={
                                "episode": slug,
                                "backend": clean_backend,
                                "audio_mode": clean_audio_mode,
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
                segs_for_ver = ep_entry.pop("_segments", [])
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

                if dry_run:
                    ep_entry["ok"] = job_done and qa_ok
                    receipt = Path(ep_entry["project_dir"]) / "renders" / "render_dry_receipt.json"
                    dry_doc = {
                        "dry_run": True,
                        "episode": slug,
                        "backend": clean_backend,
                        "audio_mode": clean_audio_mode,
                        "completed_at": _now_iso(),
                        "job_id": jid,
                        "qa_ok": qa_ok,
                    }
                    if job_done:
                        _atomic_write_json(receipt, dry_doc)
                        _atomic_write_json(
                            Path(ep_entry["project_dir"]) / "cache" / "dry_run_receipt.json",
                            dry_doc,
                        )
                    # Dry-run TUYỆT ĐỐI không đổi trang_thai nguồn trong nZ SQL 2!
                    ep_entry["vault_sync"] = {
                        "skipped": True,
                        "reason": "dry_run_no_vault_mutation",
                    }
                    continue

                # Live mode: xác minh MP4 đầu ra thật thuộc lần chạy này
                render_step = next(
                    (st for st in (job_detail.get("steps") or []) if st.get("step_key") == "render"),
                    None,
                )
                media_ver: dict[str, Any] = {"ok": False, "error": "Chưa hoàn tất bước render."}
                if job_done and render_step is not None and render_step.get("output_path"):
                    mp4_out = Path(str(render_step["output_path"]))
                    media_ver = _verify_live_output_mp4(
                        mp4_out,
                        audio_mode=clean_audio_mode,
                        expected_segments=segs_for_ver,
                        run_started_at=run_started_wall,
                        render_step_status=str(render_step.get("status") or ""),
                    )
                    if media_ver.get("ok"):
                        try:
                            proj_obj = NzmProject.open(ep_entry["project_dir"])
                            with proj_obj.lock():
                                try:
                                    rel_mp4 = mp4_out.resolve().relative_to(proj_obj.project_dir.resolve()).as_posix()
                                except ValueError:
                                    rel_mp4 = str(mp4_out)
                                proj_obj.artifacts["final_mp4"] = rel_mp4
                                proj_obj.mark_step_clean("final_mp4")
                                proj_obj.save()
                        except Exception as exc:
                            media_ver = {"ok": False, "path": str(mp4_out), "error": f"Không lưu được final_mp4 vào project.json: {exc}"}
                ep_entry["media_verification"] = media_ver
                for w in (media_ver.get("warnings") or []):
                    batch_warnings.append(f"[{slug}] {w}")

                ep_entry["ok"] = bool(job_done and qa_ok and media_ver.get("ok"))

                # 8. Đồng bộ ngược về nZ SQL 2 (CHỈ ghi `xong` khi live MP4 đã xác minh thật!)
                target_status = "xong" if ep_entry["ok"] else "chờ"
                safe_status = _check_vault_viec_status_allowed(vault_path, target_status)
                note_parts = [
                    "Pipeline live",
                    f"backend={clean_backend}",
                    f"audio={media_ver.get('effective_audio_mode', clean_audio_mode)}",
                    f"job={jstatus}",
                    f"qa={'OK' if qa_ok else 'WARN'}",
                    f"mp4={'OK' if media_ver.get('ok') else 'FAIL'}",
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
                if not media_ver.get("ok") and media_ver.get("error"):
                    note_parts.append(f"mp4_err={media_ver['error']}")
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
    for r in ordered_results:
        r.pop("_segments", None)
    completed = [r["episode"] for r in ordered_results if r.get("ok")]
    failed = [r["episode"] for r in ordered_results if not r.get("ok")]
    report: dict[str, Any] = {
        "ok": len(failed) == 0,
        "status": "completed" if len(failed) == 0 else "failed",
        "empty_selection": False,
        "selected_count": len(episode_list),
        "backend": clean_backend,
        "audio_mode": clean_audio_mode,
        "dry_run": bool(dry_run),
        "resume": bool(resume),
        "episodes": episode_list,
        "completed": completed,
        "failed": failed,
        "warnings": batch_warnings,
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
    _atomic_write_json(nv_dir / "nam.json", {"ten": "Nam", "giong": "thien_minh", "vai_tro": "Nam chính"})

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
    ap.add_argument("--audio-mode", default="auto", choices=VALID_AUDIO_MODES, help="Chế độ âm thanh: auto | voiced | silent")
    ap.add_argument("--silent", action="store_true", help="Xác nhận xuất phim câm (tương đương --audio-mode silent)")
    ap.add_argument("--allow-empty", action="store_true", help="Cho phép kết thúc ok=true khi không có tập nào được chọn")
    ap.add_argument("--dry-run", action="store_true", help="Chạy mô phỏng bước render bằng noop, không mã hóa MP4 và không đổi kho nguồn")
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
        effective_audio_mode = "silent" if args.silent else args.audio_mode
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
            audio_mode=effective_audio_mode,
            allow_empty=bool(args.allow_empty),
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
