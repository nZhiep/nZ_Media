"""Local HTTP API server (127.0.0.1 + X-NZ-Token) cho giao diện Desktop nZ Media."""
from __future__ import annotations

import json
import mimetypes
import os
import secrets
import subprocess
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import (
    APP_NAME,
    APP_TITLE,
    APP_VERSION,
    DEFAULT_PORT,
    ai_hub,
    catalog,
    launcher,
    paths,
    queue as prod_queue,
    resources,
    runtime,
    state,
    studio,
)
from .jobs import JOBS

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _open_folder(folder_path: Path) -> dict[str, Any]:
    folder_path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(folder_path))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(folder_path)])
    return {"ok": True, "path": str(folder_path)}


def _create_desktop_shortcut() -> dict[str, Any]:
    script = paths.ROOT_DIR / "make_shortcut.ps1"
    if not script.is_file():
        raise FileNotFoundError(f"Thiếu {script}")
    r = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=15, creationflags=_NO_WINDOW,
    )
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "Lỗi tạo lối tắt").strip())
    return {"ok": True, "output": (r.stdout or "").strip()}


def _build_apps_view() -> list[dict[str, Any]]:
    manifests = catalog.load_manifests()
    running = launcher.running_map()
    settings = state.load_settings()
    overrides = settings.get("app_overrides") or {}
    out: list[dict[str, Any]] = []
    for app_id, man in manifests.items():
        ad = paths.app_dir_for(man)
        sel = catalog.select_python_for_app(man, ad)
        icon_p = catalog.resolve_icon_path(man)
        run_info = running.get(app_id)
        shim = man.get("cli_shim") or {}
        out.append({
            "id": app_id,
            "name": man["name"],
            "tagline": man.get("tagline", ""),
            "description": man.get("description", ""),
            "category": man.get("category", "Khác"),
            "version": man.get("version", "1.0.0"),
            "accent": man.get("accent", "#3b82f6"),
            "service": bool(man.get("service", False)),
            "zero_cuda": bool(man.get("zero_cuda", True)),
            "has_icon": icon_p is not None,
            "source_exists": ad.is_dir(),
            "app_dir": str(ad),
            "cli_name": shim.get("name", ""),
            "has_mcp": bool(man.get("mcp")),
            "has_skill": bool(man.get("skill") or man.get("skills")),
            "ready": bool(sel["ready"]) and ad.is_dir(),
            "python": sel.get("python") or "",
            "python_source": sel.get("source") or "",
            "is_zero_torch": bool(sel.get("is_zero_torch", False)),
            "missing": sel.get("missing") or [],
            "checked": sel.get("checked") or {},
            "running": run_info is not None,
            "running_info": run_info,
            "ai_env_keys": man.get("ai_env_keys") or [],
            "overrides": overrides.get(app_id) or {},
        })
    return out


class MediaServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def __init__(self, port: int = DEFAULT_PORT):
        self.token = secrets.token_hex(20)
        self.shutdown_requested = False
        super().__init__(("127.0.0.1", port), MediaHandler)


class MediaHandler(BaseHTTPRequestHandler):
    server: MediaServer

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _send_json(self, obj: Any, status: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_file(self, path: Path, content_type: str | None = None, inject_token: bool = False) -> None:
        if not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        raw = path.read_bytes()
        if inject_token:
            raw = raw.decode("utf-8").replace("{{NZ_TOKEN}}", self.server.token).encode("utf-8")
        ctype = content_type or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _drain_body(self) -> None:
        """Đọc bỏ payload còn lại trên socket để tránh WinError 10053 khi trả 403/404."""
        if getattr(self, "_body_drained", False):
            return
        self._body_drained = True
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            length = 0
        if length > 0:
            try:
                self.rfile.read(min(length, 2 * 1024 * 1024))
            except OSError:
                pass

    def _read_body(self) -> dict[str, Any]:
        self._body_drained = True
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 2 * 1024 * 1024))
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _check_auth(self) -> bool:
        if self.headers.get("X-NZ-Token", "") == self.server.token:
            return True
        if getattr(self, "command", "") in ("POST", "PUT", "PATCH"):
            self._drain_body()
            self.close_connection = True
        self._send_json({"error": "Token xác thực không hợp lệ."}, status=403)
        return False

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        p = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if p in ("/", "/index.html"):
            self._send_file(paths.UI_DIR / "index.html", "text/html", inject_token=True)
            return
        if p in ("/style.css", "/app.js"):
            self._send_file(paths.UI_DIR / p.lstrip("/"))
            return
        if p.startswith("/icon/"):
            app_id = p.split("/icon/", 1)[1].strip("/")
            man = catalog.get_manifest(app_id)
            icon_p = catalog.resolve_icon_path(man) if man else None
            if icon_p:
                self._send_file(icon_p)
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
            return
        if p == "/api/health":
            self._send_json({"ok": True, "app": APP_NAME, "version": APP_VERSION})
            return

        if not p.startswith("/api/"):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not self._check_auth():
            return

        try:
            if p == "/api/overview":
                models = ai_hub.list_nzm_models()
                installed_models = (
                    sum(1 for m in models["nzm_models"] if m.get("installed"))
                    + sum(1 for m in models["onnx_models"] if m.get("installed"))
                    + sum(1 for m in models["tts_models"] if m.get("installed"))
                )
                self._send_json({
                    "app": {"name": APP_NAME, "title": APP_TITLE, "version": APP_VERSION},
                    "root_dir": str(paths.ROOT_DIR),
                    "hardware": ai_hub.inspect_hardware(force=qs.get("refresh") == ["1"]),
                    "apps": _build_apps_view(),
                    "settings": state.load_settings(),
                    "models_summary": {
                        "installed": installed_models,
                        "total": len(models["nzm_models"]) + len(models["onnx_models"]) + len(models["tts_models"]),
                    },
                    "vision_ai": ai_hub.vision_ai_status(),
                    "queue_summary": prod_queue.QUEUE.summary(),
                    "jobs": JOBS.list_jobs()[:10],
                })
                return
            if p == "/api/models":
                data = ai_hub.list_nzm_models()
                data["vision_ai"] = ai_hub.vision_ai_status()
                self._send_json(data)
                return
            if p == "/api/runtime":
                self._send_json(runtime.inspect_runtime())
                return
            if p == "/api/doctor":
                if qs.get("refresh") == ["1"]:
                    catalog.invalidate_probe_cache()
                    ai_hub.invalidate_caches()
                self._send_json(runtime.run_doctor())
                return
            if p == "/api/storage":
                self._send_json(runtime.inspect_storage())
                return
            if p == "/api/resources":
                self._send_json(resources.GOVERNOR.snapshot(force_gpu=qs.get("refresh") == ["1"]))
                return
            if p == "/api/queue":
                self._send_json({
                    "jobs": prod_queue.QUEUE.list_jobs(),
                    "summary": prod_queue.QUEUE.summary(),
                })
                return
            if p == "/api/studio/projects":
                self._send_json({"ok": True, "projects": studio.list_projects()})
                return
            if p == "/api/studio/project":
                raw_path = (qs.get("path") or [""])[0]
                try:
                    self._send_json(studio.load_project(raw_path))
                except PermissionError as exc:
                    self._send_json({"error": str(exc)}, status=403)
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, status=404)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return
            if p.startswith("/api/queue/"):
                jid = p.split("/api/queue/", 1)[1].strip("/")
                job = prod_queue.QUEUE.get_job(jid)
                if job is None:
                    self._send_json({"error": "Không tìm thấy công việc trong hàng đợi."}, status=404)
                else:
                    self._send_json(job)
                return
            if p == "/api/tts/voices":
                self._send_json(ai_hub.list_tts_voices(force=qs.get("refresh") == ["1"]))
                return
            if p == "/api/jobs":
                self._send_json({"jobs": JOBS.list_jobs()})
                return
            if p.startswith("/api/jobs/"):
                jid = p.split("/api/jobs/", 1)[1].strip("/")
                since = int((qs.get("since") or ["0"])[0] or 0)
                job = JOBS.get_job(jid, since_log=since)
                if job is None:
                    self._send_json({"error": "Không tìm thấy tác vụ."}, status=404)
                else:
                    self._send_json(job)
                return
            if p.startswith("/api/apps/") and p.endswith("/log"):
                app_id = p[len("/api/apps/"):-len("/log")].strip("/")
                if not catalog.get_manifest(app_id):
                    self._send_json({"error": "Không tìm thấy ứng dụng."}, status=404)
                else:
                    self._send_json({"app_id": app_id, "log": launcher.read_launch_log(app_id)})
                return
            if p.startswith("/api/docs/"):
                slug = p.split("/api/docs/", 1)[1].strip("/")
                docs = paths.doc_files()
                if slug not in docs:
                    self._send_json({"error": "Tài liệu không tồn tại."}, status=404)
                    return
                title, fp = docs[slug]
                if not fp.is_file():
                    self._send_json({"error": f"Thiếu file {title}."}, status=404)
                    return
                self._send_json({
                    "slug": slug,
                    "title": title,
                    "path": str(fp),
                    "content": fp.read_text(encoding="utf-8", errors="replace"),
                })
                return
            self._send_json({"error": f"Endpoint lạ: {p}"}, status=404)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=500)

    def do_POST(self) -> None:
        self._body_drained = False
        parsed = urllib.parse.urlparse(self.path)
        p = parsed.path
        if not p.startswith("/api/"):
            self._drain_body()
            self.close_connection = True
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not self._check_auth():
            return

        body = self._read_body()
        try:
            if p.startswith("/api/apps/") and p.endswith("/launch"):
                app_id = p[len("/api/apps/"):-len("/launch")].strip("/")
                self._send_json(launcher.launch_app(app_id))
                return
            if p.startswith("/api/apps/") and p.endswith("/stop"):
                app_id = p[len("/api/apps/"):-len("/stop")].strip("/")
                self._send_json(launcher.stop_app(app_id))
                return
            if p == "/api/settings":
                self._send_json({"ok": True, "settings": state.save_settings(body)})
                return
            if p.startswith("/api/jobs/") and p.endswith("/cancel"):
                jid = p[len("/api/jobs/"):-len("/cancel")].strip("/")
                res = JOBS.cancel(jid)
                if res is None:
                    self._send_json({"error": "Không tìm thấy tác vụ."}, status=404)
                else:
                    self._send_json(res)
                return
            if p == "/api/models/download":
                mid = str(body.get("id") or "").strip()
                if not mid:
                    self._send_json({"error": "Thiếu id model."}, status=400)
                    return
                job = JOBS.submit(f"Tải model: {mid}", "model", lambda ctx: ai_hub.job_model_download(mid, ctx))
                self._send_json({"ok": True, "job": job.to_dict()})
                return
            if p == "/api/models/verify":
                mid = str(body.get("id") or "").strip() or None
                title = f"Kiểm chứng SHA-256: {mid}" if mid else "Kiểm chứng SHA-256 toàn bộ models"
                job = JOBS.submit(title, "model", lambda ctx: ai_hub.job_model_verify(mid, ctx))
                self._send_json({"ok": True, "job": job.to_dict()})
                return
            if p == "/api/models/remove":
                mid = str(body.get("id") or "").strip()
                if not mid:
                    self._send_json({"error": "Thiếu id model."}, status=400)
                    return
                job = JOBS.submit(f"Xóa model: {mid}", "model", lambda ctx: ai_hub.job_model_remove(mid, ctx))
                self._send_json({"ok": True, "job": job.to_dict()})
                return
            if p in ("/api/vision/start", "/api/vision/stop", "/api/vision/install"):
                action = p.rsplit("/", 1)[1]
                labels = {"start": "Bật", "stop": "Tắt", "install": "Cài đặt"}
                job = JOBS.submit(
                    f"{labels[action]} nZ VisionAI",
                    "ai",
                    lambda ctx, a=action: ai_hub.job_vision_ai(a, ctx),
                )
                self._send_json({"ok": True, "job": job.to_dict()})
                return
            if p == "/api/studio/run":
                op = str(body.get("op") or "").strip().lower()
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                job = JOBS.submit(
                    f"Thử nhanh nzm {op}",
                    "studio",
                    lambda ctx: ai_hub.job_quick_nzm(op, params, ctx),
                )
                self._send_json({"ok": True, "job": job.to_dict()})
                return
            if p == "/api/studio/project/create-demo":
                try:
                    self._send_json(studio.create_demo_project(
                        body.get("project_dir"),
                        name=str(body.get("name") or "Phim Mẫu Studio"),
                    ))
                except PermissionError as exc:
                    self._send_json({"error": str(exc)}, status=403)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return
            if p == "/api/studio/segment/update":
                try:
                    self._send_json(studio.edit_segment(
                        str(body.get("project_dir") or ""),
                        str(body.get("segment_id") or ""),
                        src_text=body.get("src_text") if "src_text" in body else None,
                        dst_text=body.get("dst_text") if "dst_text" in body else None,
                        speaker=body.get("speaker") if "speaker" in body else None,
                        start=body.get("start") if "start" in body and body.get("start") is not None else None,
                        end=body.get("end") if "end" in body and body.get("end") is not None else None,
                    ))
                except PermissionError as exc:
                    self._send_json({"error": str(exc)}, status=403)
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=404)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return
            if p == "/api/studio/scene/update":
                try:
                    self._send_json(studio.edit_scene(
                        str(body.get("project_dir") or ""),
                        str(body.get("scene_id") or ""),
                        duration=body.get("duration") if "duration" in body and body.get("duration") is not None else None,
                        camera_preset=body.get("camera_preset") if "camera_preset" in body and body.get("camera_preset") is not None else None,
                        auto_direct_camera=bool(body.get("auto_direct_camera", False)),
                    ))
                except PermissionError as exc:
                    self._send_json({"error": str(exc)}, status=403)
                except KeyError as exc:
                    self._send_json({"error": str(exc)}, status=404)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return
            if p == "/api/studio/preview":
                try:
                    self._send_json(studio.render_preview(
                        str(body.get("project_dir") or ""),
                        scene_id=str(body.get("scene_id") or ""),
                        at_sec=float(body.get("at_sec") or 0.0),
                        debug_rig=bool(body.get("debug_rig", False)),
                    ))
                except PermissionError as exc:
                    self._send_json({"error": str(exc)}, status=403)
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, status=404)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return
            if p == "/api/studio/qa":
                try:
                    self._send_json(studio.run_qa_diff(
                        str(body.get("project_dir") or ""),
                        cover_boxes=body.get("cover_boxes") if isinstance(body.get("cover_boxes"), list) else None,
                    ))
                except PermissionError as exc:
                    self._send_json({"error": str(exc)}, status=403)
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, status=404)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return
            if p == "/api/studio/export":
                try:
                    self._send_json(studio.submit_export(
                        str(body.get("project_dir") or ""),
                        mode=str(body.get("mode") or "incremental"),
                        backend=str(body.get("backend") or "auto"),
                        priority=int(body.get("priority", 3)),
                    ))
                except PermissionError as exc:
                    self._send_json({"error": str(exc)}, status=403)
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, status=404)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return
            if p == "/api/runtime/setup":
                mode = str(body.get("mode") or "nzm").strip().lower()
                job = JOBS.submit(
                    f"Cài môi trường Python ({mode})",
                    "runtime",
                    lambda ctx: runtime.job_setup_env(mode, ctx),
                )
                self._send_json({"ok": True, "job": job.to_dict()})
                return
            if p == "/api/runtime/build-nzm":
                job = JOBS.submit("Biên dịch release nzm.exe", "build", runtime.job_build_nzm)
                self._send_json({"ok": True, "job": job.to_dict()})
                return
            if p == "/api/runtime/shims":
                self._send_json(runtime.generate_cli_shims())
                return
            if p == "/api/system/cleanup":
                job = JOBS.submit("Dọn bộ nhớ đệm tạm", "cleanup", runtime.job_cleanup_cache)
                self._send_json({"ok": True, "job": job.to_dict()})
                return
            if p == "/api/resources/evict":
                force = bool(body.get("force", False))
                self._send_json(resources.GOVERNOR.evict_idle_models(force=force))
                return
            if p == "/api/queue/submit":
                title = str(body.get("title") or "").strip()
                steps = body.get("steps")
                if not title or not isinstance(steps, list):
                    self._send_json({"error": "Thiếu title hoặc steps hợp lệ."}, status=400)
                    return
                try:
                    job = prod_queue.QUEUE.submit(
                        title,
                        steps,
                        project_path=str(body.get("project_path") or ""),
                        priority=int(body.get("priority", 3)),
                        meta=body.get("meta") if isinstance(body.get("meta"), dict) else None,
                    )
                    self._send_json({"ok": True, "job": job})
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return
            if p.startswith("/api/queue/"):
                parts = [x for x in p[len("/api/queue/"):].split("/") if x]
                if len(parts) == 2:
                    jid, action = parts
                    if action == "pause":
                        res = prod_queue.QUEUE.pause_job(jid)
                    elif action == "resume":
                        res = prod_queue.QUEUE.resume_job(jid)
                    elif action == "retry":
                        res = prod_queue.QUEUE.retry_job(jid)
                    elif action == "cancel":
                        res = prod_queue.QUEUE.cancel_job(jid)
                    elif action == "delete":
                        try:
                            ok = prod_queue.QUEUE.delete_job(jid)
                        except ValueError as exc:
                            self._send_json({"error": str(exc)}, status=400)
                            return
                        if not ok:
                            self._send_json({"error": "Không tìm thấy công việc."}, status=404)
                        else:
                            self._send_json({"ok": True})
                        return
                    else:
                        self._send_json({"error": f"Hành động hàng đợi lạ: {action}"}, status=404)
                        return
                    if res is None:
                        self._send_json({"error": "Không tìm thấy công việc."}, status=404)
                    else:
                        self._send_json({"ok": True, "job": res})
                    return
            if p == "/api/system/shortcut":
                self._send_json(_create_desktop_shortcut())
                return
            if p == "/api/system/open-folder":
                key = str(body.get("key") or "root").strip()
                app_id = str(body.get("app_id") or "").strip()
                if app_id:
                    man = catalog.get_manifest(app_id)
                    if not man:
                        self._send_json({"error": "Không tìm thấy ứng dụng."}, status=404)
                        return
                    self._send_json(_open_folder(paths.app_dir_for(man)))
                    return
                folders = paths.openable_folders()
                if key not in folders:
                    self._send_json({"error": f"Khóa thư mục không hợp lệ: {key}"}, status=400)
                    return
                self._send_json(_open_folder(folders[key]))
                return
            if p == "/api/system/shutdown":
                self.server.shutdown_requested = True
                self._send_json({"ok": True})
                return
            self._send_json({"error": f"Endpoint lạ: {p}"}, status=404)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=500)


def make_server(port: int = DEFAULT_PORT) -> MediaServer:
    try:
        return MediaServer(port)
    except OSError:
        if port == 0:
            raise
        return MediaServer(0)
