"""Integration tests cho Visual Film Studio (S0–S2) qua HTTP API có xác thực X-NZ-Token."""
from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

MANAGER_DIR = Path(__file__).resolve().parents[1]
if str(MANAGER_DIR) not in sys.path:
    sys.path.insert(0, str(MANAGER_DIR))

from media_manager import paths, queue as prod_queue, server, studio  # noqa: E402


class TestFilmStudioUiAndApi(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.test_queue = prod_queue.ProductionQueue(
            db_path=self.tmp_dir / "studio_queue.sqlite",
            retry_backoff_base_s=0.05,
            auto_start=False,
        )
        self.srv = server.make_server(port=0)
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.test_queue.stop(timeout_s=3.0)
        self._tmp.cleanup()

    def _get(self, path: str, auth: bool = True) -> tuple[int, str]:
        headers = {"X-NZ-Token": self.srv.token} if auth else {}
        req = urllib.request.Request(self.base + path, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="replace")

    def _post(self, path: str, payload: dict, auth: bool = True) -> tuple[int, dict]:
        headers = {"Content-Type": "application/json"}
        if auth:
            headers["X-NZ-Token"] = self.srv.token
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def test_ui_assets_expose_film_studio_and_auth_guards(self) -> None:
        st, html = self._get("/", auth=False)
        self.assertEqual(st, 200)
        self.assertIn('data-tab="film_studio"', html)

        st, js = self._get("/app.js", auth=False)
        self.assertEqual(st, 200)
        self.assertIn("timeline-board", js)
        self.assertIn("qa-panel", js)
        self.assertIn("/api/studio/preview", js)
        self.assertIn("png_data_url", js)

        # Không có token → 403
        st, _ = self._get("/api/studio/projects", auth=False)
        self.assertEqual(st, 403)
        st, _ = self._post("/api/studio/project/create-demo", {}, auth=False)
        self.assertEqual(st, 403)

        # Đường dẫn ngoài phạm vi cho phép → 403
        st, raw = self._get("/api/studio/project?path=" + urllib.parse.quote(r"C:\Windows\System32"))
        self.assertEqual(st, 403)
        self.assertIn("ngoài phạm vi", raw)

    def test_full_studio_http_workflow_preview_dirty_qa_and_export(self) -> None:
        demo_dir = self.tmp_dir / "Phim_Mau_Studio.nzmproject"
        with mock.patch.object(studio, "PROJECTS_ROOT", self.tmp_dir), \
             mock.patch.object(prod_queue, "QUEUE", self.test_queue):
            # 1. Tạo dự án phim mẫu 3 cảnh
            st, created = self._post("/api/studio/project/create-demo", {"project_dir": str(demo_dir)})
            self.assertEqual(st, 200, created)
            self.assertTrue(created["ok"])
            self.assertEqual(len(created["tracks"]["video_scenes"]), 3)
            self.assertEqual(len(created["tracks"]["subtitles"]), 3)

            # 2. Danh sách & mở dự án
            st, lp_raw = self._get("/api/studio/projects")
            self.assertEqual(st, 200)
            lp = json.loads(lp_raw)
            self.assertEqual(len(lp["projects"]), 1)

            st, opened_raw = self._get("/api/studio/project?path=" + urllib.parse.quote(str(demo_dir)))
            self.assertEqual(st, 200)
            opened = json.loads(opened_raw)
            self.assertTrue(opened["dirty"]["is_clean"])

            # 3. Chỉnh 1 câu thoại → chỉ cảnh chứa câu đó bẩn & có history diff trước/sau
            st, upd = self._post("/api/studio/segment/update", {
                "project_dir": str(demo_dir),
                "segment_id": "seg_1",
                "dst_text": "Câu thoại mới cực ngắn gọn!",
            })
            self.assertEqual(st, 200, upd)
            u_state = upd["state"]
            self.assertEqual(u_state["plan"]["rebuild_scenes"], ["scene_1"])
            self.assertEqual(sorted(u_state["plan"]["reuse_scenes"]), ["scene_0", "scene_2"])
            changed = u_state["qa"]["history_diff"]["changed_segments"]
            self.assertTrue(any(c["id"] == "seg_1" and c["field"] == "dst_text" for c in changed), changed)

            # 4. Cập nhật cảnh & chạy Camera Director
            st, sc_upd = self._post("/api/studio/scene/update", {
                "project_dir": str(demo_dir),
                "scene_id": "scene_0",
                "duration": 2.8,
                "auto_direct_camera": True,
            })
            self.assertEqual(st, 200, sc_upd)
            self.assertIn("scene_0", sc_upd["state"]["plan"]["rebuild_scenes"])

            # 5. Xem trước khung PNG thật bằng dist\nzm.exe preview
            if paths.find_nzm_exe() is not None:
                st, prev = self._post("/api/studio/preview", {
                    "project_dir": str(demo_dir),
                    "scene_id": "scene_0",
                    "at_sec": 0.2,
                })
                self.assertEqual(st, 200, prev)
                self.assertTrue(prev["png_data_url"].startswith("data:image/png;base64,"))
                png_bytes = base64.b64decode(prev["png_data_url"].split(",", 1)[1])
                self.assertTrue(png_bytes.startswith(b"\x89PNG"))

            # 6. Chạy QA trước xuất
            st, qa = self._post("/api/studio/qa", {"project_dir": str(demo_dir)})
            self.assertEqual(st, 200, qa)
            self.assertTrue(Path(qa["qa_report_path"]).is_file())
            self.assertTrue(qa["subtitle_qa"]["ok"], qa["subtitle_qa"])

            # 7. Xuất MP4: từ chối backend lạ, chấp nhận incremental vào queue cô lập
            st, bad = self._post("/api/studio/export", {
                "project_dir": str(demo_dir),
                "mode": "incremental",
                "backend": "magic",
            })
            self.assertEqual(st, 400, bad)

            # Mock start() trên queue test để không chạy thật ffmpeg/nzm encode trong unit test
            with mock.patch.object(self.test_queue, "start", return_value=None):
                st, exp = self._post("/api/studio/export", {
                    "project_dir": str(demo_dir),
                    "mode": "incremental",
                    "backend": "gpu",
                })
                self.assertEqual(st, 200, exp)
                self.assertEqual(exp["backend"], "gpu")
                self.assertFalse(exp["reused_all"])
                self.assertEqual(exp["job"]["steps_total"], 2)


if __name__ == "__main__":
    unittest.main()
