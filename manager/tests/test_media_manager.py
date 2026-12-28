"""Unit & integration tests cho nZ Media System (D:\\nZ_Media\\manager)."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

MANAGER_DIR = Path(__file__).resolve().parents[1]
if str(MANAGER_DIR) not in sys.path:
    sys.path.insert(0, str(MANAGER_DIR))

from media_manager import ai_hub, catalog, jobs, paths, runtime, server, state  # noqa: E402


class TestCatalogAndState(unittest.TestCase):
    def test_loads_all_five_apps_and_vision_service(self):
        mans = catalog.load_manifests()
        expected = {
            "caption_video",
            "comic_video_editor",
            "translate_video",
            "vi_tts",
            "video_downloader",
            "vision_ai",
        }
        self.assertTrue(expected.issubset(mans.keys()))
        self.assertTrue(mans["vision_ai"].get("service"))
        regular = [k for k, m in mans.items() if not m.get("service")]
        self.assertEqual(len(regular), 5)

        icons_found = [k for k, m in mans.items() if catalog.resolve_icon_path(m) is not None]
        self.assertGreaterEqual(len(icons_found), 5)

    def test_settings_and_ai_env_zero_cuda_default_and_override(self):
        with tempfile.TemporaryDirectory() as td:
            sf = Path(td) / "settings.json"
            with mock.patch.object(paths, "SETTINGS_FILE", sf), \
                 mock.patch.object(paths, "SYSTEM_DATA_DIR", Path(td)):
                env0 = state.build_ai_env("caption_video")
                self.assertEqual(env0["NZ_CAPTION_ASR"], "auto")
                self.assertEqual(env0["NZ_CAPTION_SEPARATE"], "auto")
                self.assertEqual(env0["NZ_CAPTION_CLASSIFY"], "auto")
                self.assertEqual(env0["NZ_TTS_BACKEND"], "auto")

                state.save_settings({
                    "ai_defaults": {"asr": "nzm", "tts_mode": "cpu-nano", "tts_polish": True},
                    "app_overrides": {"caption_video": {"NZ_CAPTION_ASR": "legacy"}},
                })
                env_cap = state.build_ai_env("caption_video")
                env_com = state.build_ai_env("comic_video_editor")
                self.assertEqual(env_cap["NZ_CAPTION_ASR"], "legacy")
                self.assertEqual(env_com["NZ_COMIC_ASR"], "nzm")
                self.assertEqual(env_com["NZ_TTS_MODE"], "cpu-nano")
                self.assertEqual(env_com["NZ_TTS_POLISH"], "1")

    def test_generate_cli_shims_in_temp_dir(self):
        with tempfile.TemporaryDirectory() as td:
            bd = Path(td) / "bin"
            res = runtime.generate_cli_shims(bin_dir=bd)
            self.assertTrue(res["ok"])
            for name in (
                "nzm.bat", "nzm-sys.bat", "nzm-mcp.bat", "nzcap.bat", "nz-comic.bat",
                "nztv.bat", "nz-tts.bat", "nzdl.bat", "nz-vision.bat",
            ):
                p = bd / name
                self.assertTrue(p.is_file(), f"Thiếu shim {name}")
                txt = p.read_text(encoding="utf-8")
                self.assertIn("@echo off", txt)
                self.assertIn("%~dp0..", txt)
                self.assertNotIn("D:\\", txt)
                self.assertNotIn("C:\\", txt)
                self.assertNotIn("nZ_System", txt)
            sys_txt = (bd / "nzm-sys.bat").read_text(encoding="utf-8")
            self.assertIn('PYTHONPATH=%NZM_ROOT%\\manager', sys_txt)


class TestMediaServerApi(unittest.TestCase):
    def setUp(self):
        self.srv = server.make_server(port=0)
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def _get(self, path: str, auth: bool = True) -> tuple[int, str]:
        headers = {"X-NZ-Token": self.srv.token} if auth else {}
        req = urllib.request.Request(self.base + path, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="replace")

    def _post(self, path: str, payload: dict) -> tuple[int, dict]:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.base + path,
            data=data,
            method="POST",
            headers={"X-NZ-Token": self.srv.token, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def test_auth_and_static_routes(self):
        st, body = self._get("/api/health", auth=False)
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(body)["ok"])

        st, _ = self._get("/api/overview", auth=False)
        self.assertEqual(st, 403)

        st, html = self._get("/", auth=False)
        self.assertEqual(st, 200)
        self.assertIn("nZ Media", html)
        self.assertIn(self.srv.token, html)

        st, _ = self._get("/style.css", auth=False)
        self.assertEqual(st, 200)
        st, _ = self._get("/app.js", auth=False)
        self.assertEqual(st, 200)

        with urllib.request.urlopen(self.base + "/icon/caption_video", timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertGreater(len(r.read()), 500)

    def test_authenticated_endpoints_and_doc_traversal_guard(self):
        st, raw = self._get("/api/overview")
        self.assertEqual(st, 200)
        ov = json.loads(raw)
        ids = {a["id"] for a in ov["apps"]}
        for aid in ("caption_video", "comic_video_editor", "translate_video", "vi_tts", "video_downloader", "vision_ai"):
            self.assertIn(aid, ids)

        for ep in ("/api/models", "/api/runtime", "/api/doctor", "/api/storage", "/api/docs/readme", "/api/docs/roadmap_prod", "/api/docs/prod_design", "/api/docs/ops_guide"):
            st, _ = self._get(ep)
            self.assertEqual(st, 200, f"Endpoint {ep} thất bại")

        st, _ = self._get("/api/docs/../../etc")
        self.assertEqual(st, 404)

    def test_post_settings_roundtrip_isolated(self):
        with tempfile.TemporaryDirectory() as td:
            sf = Path(td) / "settings.json"
            with mock.patch.object(paths, "SETTINGS_FILE", sf), \
                 mock.patch.object(paths, "SYSTEM_DATA_DIR", Path(td)):
                st, res = self._post("/api/settings", {"ai_defaults": {"asr": "nzm", "tts_polish": True}})
                self.assertEqual(st, 200)
                self.assertTrue(res["ok"])
                self.assertEqual(res["settings"]["ai_defaults"]["asr"], "nzm")
                self.assertTrue(res["settings"]["ai_defaults"]["tts_polish"])

    def test_api_cancel_queued_and_running_subprocess_and_ui_cancel_support(self):
        import os

        st, html = self._get("/", auth=False)
        self.assertEqual(st, 200)
        self.assertIn('id="console-cancel"', html)

        st, js = self._get("/app.js", auth=False)
        self.assertEqual(st, 200)
        self.assertIn("Đã hủy", js)
        self.assertIn("/cancel", js)
        self.assertIn('st === "cancelled"', js)
        self.assertIn("jobPollSeq", js)

        st, css = self._get("/style.css", auth=False)
        self.assertEqual(st, 200)
        self.assertIn(".console-status-badge.cancelled", css)
        self.assertIn(".job-dock-dot.cancelled", css)

        def _pid_alive(pid: int) -> bool:
            if os.name == "nt":
                import ctypes
                k32 = ctypes.windll.kernel32
                handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
                if not handle:
                    return False
                try:
                    code = ctypes.c_ulong(0)
                    ok = k32.GetExitCodeProcess(handle, ctypes.byref(code))
                    return bool(ok and code.value == 259)  # STILL_ACTIVE
                finally:
                    k32.CloseHandle(handle)
            try:
                os.kill(pid, 0)
                return True
            except OSError:
                return False

        jm = jobs.JobManager()
        with mock.patch.object(server, "JOBS", jm):
            st, _ = self._post("/api/jobs/nonexistent/cancel", {})
            self.assertEqual(st, 404)

            child_pid_box: list[int] = []
            started = threading.Event()

            def _run_sleeper(ctx: jobs.JobContext):
                def _wrap_log(msg: str) -> None:
                    if msg.startswith("PID:"):
                        child_pid_box.append(int(msg.split(":", 1)[1]))
                        started.set()
                orig_log = ctx.log
                ctx.log = lambda m: (_wrap_log(m), orig_log(m))[1]  # type: ignore[method-assign]
                jobs.run_streaming_cmd(
                    [sys.executable, "-c", "import os,time; print(f'PID:{os.getpid()}', flush=True); time.sleep(30)"],
                    ctx,
                    parse_jsonl_progress=False,
                    timeout_s=35.0,
                )

            j_run = jm.submit("Sleeping subprocess", "ai", _run_sleeper)
            self.assertTrue(started.wait(timeout=3.0), "Subprocess không khởi chạy kịp")
            j_queued = jm.submit("Queued behind sleeper", "ai", lambda _ctx: "should_not_run")

            # Hủy tác vụ đang chờ
            st, q_res = self._post(f"/api/jobs/{j_queued.id}/cancel", {})
            self.assertEqual(st, 200)
            self.assertTrue(q_res["ok"])
            self.assertEqual(q_res["status"], "cancelled")
            st, q_raw = self._get(f"/api/jobs/{j_queued.id}")
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(q_raw)["status"], "cancelled")

            # Hủy tác vụ đang chạy subprocess thật
            st, r_res = self._post(f"/api/jobs/{j_run.id}/cancel", {})
            self.assertEqual(st, 200)
            self.assertTrue(r_res["ok"] and r_res["cancelled"])

            deadline = time.monotonic() + 4.0
            final_status = ""
            while time.monotonic() < deadline:
                st, r_raw = self._get(f"/api/jobs/{j_run.id}")
                self.assertEqual(st, 200)
                final_status = json.loads(r_raw)["status"]
                if final_status == "cancelled":
                    break
                time.sleep(0.05)
            self.assertEqual(final_status, "cancelled")

            child_pid = child_pid_box[0]
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and _pid_alive(child_pid):
                time.sleep(0.05)
            self.assertFalse(_pid_alive(child_pid), f"Tiến trình con PID {child_pid} vẫn chạy sau khi hủy!")


class TestJobsAndDoctorHardening(unittest.TestCase):
    def test_job_manager_eviction_preserves_running_jobs_and_supports_cancel(self):
        jm = jobs.JobManager(max_keep=60)
        started = threading.Event()
        release = threading.Event()

        def _long_job(ctx: jobs.JobContext):
            started.set()
            release.wait(timeout=5.0)
            return "long_done"

        long_job = jm.submit("Long running job", "test", _long_job)
        self.assertTrue(started.wait(timeout=2.0))

        quick_ids: list[str] = []
        for i in range(70):
            j = jm.submit(f"Quick {i}", "test", lambda _ctx, _i=i: _i)
            quick_ids.append(j.id)

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            lst = jm.list_jobs()
            active_quick = [x for x in lst if x["id"] in quick_ids and x["status"] in ("queued", "running")]
            if not active_quick:
                break
            time.sleep(0.02)

        self.assertIsNotNone(jm.get_job(long_job.id), "Tác vụ đang chạy không được bị đẩy khỏi danh sách!")
        finished_now = [x for x in jm.list_jobs() if x["status"] in ("done", "error", "cancelled")]
        self.assertLessEqual(len(finished_now), 60)

        release.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            info = jm.get_job(long_job.id)
            if info and info["status"] == "done":
                break
            time.sleep(0.02)
        self.assertEqual((jm.get_job(long_job.id) or {}).get("status"), "done")
        self.assertLessEqual(len(jm.list_jobs()), 60)

        # Kiểm tra hủy tác vụ đang chạy
        c_started = threading.Event()

        def _cancellable(ctx: jobs.JobContext):
            c_started.set()
            while not ctx.is_cancelled():
                time.sleep(0.01)
            ctx.check_cancelled()

        cj = jm.submit("Cancellable", "test", _cancellable)
        self.assertTrue(c_started.wait(timeout=2.0))
        res = jm.cancel(cj.id)
        self.assertTrue(res and res["ok"] and res["cancelled"])
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            info = jm.get_job(cj.id)
            if info and info["status"] == "cancelled":
                break
            time.sleep(0.01)
        self.assertEqual((jm.get_job(cj.id) or {}).get("status"), "cancelled")

    def test_doctor_warns_when_any_cli_shim_missing(self):
        with tempfile.TemporaryDirectory() as td:
            bd = Path(td) / "bin"
            bd.mkdir()
            (bd / "nzm.bat").write_text("@echo off\r\n", encoding="utf-8")
            (bd / "nzm-sys.bat").write_text("@echo off\r\n", encoding="utf-8")
            with mock.patch.object(paths, "BIN_DIR", bd):
                rep = runtime.run_doctor()
            shim_chk = next(c for c in rep["checks"] if c["id"] == "shims")
            self.assertEqual(shim_chk["status"], "warn")
            self.assertIn("nzcap.bat", shim_chk["detail"])

    def test_doctor_and_models_detect_corrupted_onnx_sha256(self):
        with tempfile.TemporaryDirectory() as td:
            md = Path(td) / "models"
            bad_onnx = md / "separate" / "Kim_Vocal_2.onnx"
            bad_onnx.parent.mkdir(parents=True)
            bad_onnx.write_bytes(b"corrupted-model-bytes")
            ai_hub.invalidate_caches()
            try:
                with mock.patch.object(paths, "MODELS_DIR", md):
                    info = ai_hub.list_nzm_models()
                    mdx = next(x for x in info["onnx_models"] if x["id"] == "mdx-vocals-v1")
                    self.assertTrue(mdx["installed"])
                    self.assertFalse(mdx["verified"])
                    self.assertEqual(mdx["verify_status"], "sha256_mismatch")

                    rep = runtime.run_doctor()
                    self.assertFalse(rep["ok"])
                    sha_chk = next(c for c in rep["checks"] if c["id"] == "models_sha")
                    self.assertEqual(sha_chk["status"], "error")
                    self.assertIn("mdx-vocals-v1", sha_chk["detail"])
            finally:
                ai_hub.invalidate_caches()


if __name__ == "__main__":
    unittest.main()
