"""Regression tests cho toàn bộ 4 lỗi Codex V4 (`NZM_REVIEW_ANTIGRAVITY_V4.md`):
- P0.1: Hàng đợi không trả phim cũ khi sửa FPS/SRT cùng đường dẫn (`30 → 25 → 30 → 30 skip → SRT`).
- P0.2: Mở 2 phiên ProductionQueue cùng queue.sqlite không gián đoạn/xóa .part/chạy trùng bước đang sống.
- P0.3: nzm_translate(queue) dùng bộ dịch thật, từ chối `unavailable` khi chưa cấu hình (không tạo file giả "ok").
- P1:   submit_full từ chối timeline part_*, trả đúng đường dẫn thực tế từ `output` của timeline và kiểm chứng file MP4.
"""
from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

MANAGER_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = MANAGER_DIR.parent
SHARED_CODE = ROOT_DIR / "shared_code"
for _p in (str(MANAGER_DIR), str(SHARED_CODE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from media_manager import mcp_server, paths, queue as pq  # noqa: E402
from nz_media_sdk import incremental  # noqa: E402
from nz_media_sdk.project import NzmProject  # noqa: E402

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _wait_job(q: pq.ProductionQueue, jid: str, targets: set[str], timeout_s: float = 45.0) -> dict:
    deadline = time.monotonic() + timeout_s
    last: dict = {}
    while time.monotonic() < deadline:
        last = q.get_job(jid) or {}
        if last.get("status") in targets:
            return last
        time.sleep(0.05)
    raise AssertionError(f"Job {jid} không đạt {targets} sau {timeout_s}s; cuối: {last}")


def _probe_fps(mp4_path: Path) -> float:
    import imageio_ffmpeg

    exe = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.Popen(
        [exe, "-hide_banner", "-i", str(mp4_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )
    try:
        _, err = proc.communicate(timeout=15.0)
    finally:
        for st in (proc.stdout, proc.stderr):
            if st is not None:
                try:
                    st.close()
                except Exception:
                    pass
    m = re.search(r"(\d+(?:\.\d+)?)\s*fps", err or "")
    if not m:
        raise AssertionError(f"Không đọc được FPS từ {mp4_path}:\n{err}")
    return float(m.group(1))


class TestCodexV4ReviewFixes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.db_path = self.tmp_dir / "v4_queue.sqlite"
        self.queue = pq.ProductionQueue(
            db_path=self.db_path,
            retry_backoff_base_s=0.05,
            max_concurrent_steps=2,
            auto_start=False,
        )
        mcp_server.set_queue_override(self.queue)
        mcp_server.set_translator_override(None)

    def tearDown(self) -> None:
        mcp_server.set_translator_override(None)
        mcp_server.set_queue_override(None)
        self.queue.stop(timeout_s=3.0)
        self._tmp.cleanup()

    def _create_short_project(self, name: str = "t.nzmproject") -> Path:
        pdir = self.tmp_dir / name
        proj = NzmProject.create(pdir, name="V4 Test", settings={"width": 320, "height": 180, "fps": 30})
        proj.segments = [{
            "id": "seg_0",
            "start": 0.0,
            "end": 0.5,
            "speaker": "linh",
            "src_text": "你好",
            "dst_text": "Xin chào",
            "voice_file": "",
            "viseme_file": "",
            "scene_id": "scene_0",
            "hashes": {},
        }]
        proj.scenes = [{
            "id": "scene_0",
            "segment_ids": ["seg_0"],
            "part_timeline": {},
            "render_part_path": "",
            "hashes": {},
        }]
        proj.save()
        incremental.write_part_timelines(proj)
        return pdir

    def test_p0_1_timeline_fps_30_25_30_skip_and_srt_edit(self) -> None:
        if paths.find_nzm_exe() is None:
            self.skipTest("Thiếu dist\\nzm.exe")
        pdir = self._create_short_project("p01.nzmproject")
        tl_path = pdir / "timeline" / "part_scene_0.json"
        srt_path = pdir / "subtitles" / "part_scene_0.srt"

        def _set_fps(fps: int) -> None:
            data = json.loads(tl_path.read_text(encoding="utf-8"))
            data["video"]["fps"] = fps
            tl_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

        def _submit_and_wait() -> tuple[str, Path]:
            res = json.loads(mcp_server.nzm_render("submit_part", str(pdir), scene_id="scene_0", backend="cpu"))
            self.assertTrue(res["ok"], res)
            out_mp4 = Path(res["out_mp4"])
            done = _wait_job(self.queue, res["job"]["id"], {"done", "error"})
            self.assertEqual(done["status"], "done", done)
            return done["steps"][0]["status"], out_mp4

        # Lần 1: 30 fps → done
        st1, mp4 = _submit_and_wait()
        self.assertEqual(st1, "done")
        self.assertAlmostEqual(_probe_fps(mp4), 30.0, delta=0.1)

        # Lần 2: đổi FPS 30 → 25 cùng đường dẫn → PHẢI dựng lại (done), FFmpeg báo 25 fps
        _set_fps(25)
        st2, mp4 = _submit_and_wait()
        self.assertEqual(st2, "done")
        self.assertAlmostEqual(_probe_fps(mp4), 25.0, delta=0.1)

        # Lần 3: đổi FPS 25 → 30 cùng đường dẫn → PHẢI dựng lại (done, KHÔNG dùng bản 30 cũ từ DB)
        _set_fps(30)
        st3, mp4 = _submit_and_wait()
        self.assertEqual(st3, "done")
        self.assertAlmostEqual(_probe_fps(mp4), 30.0, delta=0.1)

        # Lần 4: không đổi gì → ĐƯỢC phép skip
        st4, _ = _submit_and_wait()
        self.assertEqual(st4, "skipped")

        # Lần 5: sửa nội dung SRT cùng đường dẫn → PHẢI dựng lại (done)
        srt_path.write_text(srt_path.read_text(encoding="utf-8").replace("Xin chào", "Chào bạn"), encoding="utf-8")
        st5, _ = _submit_and_wait()
        self.assertEqual(st5, "done")

    def test_p0_2_dual_queue_instances_preserve_live_job_and_recover_dead_owner(self) -> None:
        started = threading.Event()
        release = threading.Event()
        runs = {"count": 0}
        out_file = self.tmp_dir / "live_step.out"
        part_file = Path(str(out_file) + ".part")
        part_file.write_text("writing...", encoding="utf-8")

        def _hold_handler(ctx: pq.StepContext) -> None:
            runs["count"] += 1
            started.set()
            release.wait(timeout=5.0)
            out_file.write_text("finished", encoding="utf-8")
            ctx.progress(100)

        self.queue.register_handler("hold", _hold_handler)
        job = self.queue.submit(
            "Live Job",
            [{"step_key": "s1", "handler_kind": "hold", "output_path": str(out_file)}],
        )
        self.assertTrue(started.wait(timeout=3.0), "Bước trên queue A không khởi chạy kịp")

        # Mở queue B trên CÙNG file SQLite (cả chưa start lẫn đã start scheduler).
        q_b = pq.ProductionQueue(db_path=self.db_path, auto_start=False)
        try:
            q_b.register_handler("hold", _hold_handler)
            j_view = q_b.get_job(job["id"])
            self.assertIsNotNone(j_view)
            self.assertEqual(j_view["status"], "running")
            self.assertEqual(j_view["steps"][0]["status"], "running")
            self.assertTrue(part_file.is_file(), "Queue B không được xóa file .part đang ghi của Queue A!")

            q_b.start()
            time.sleep(0.25)
            j_view2 = q_b.get_job(job["id"])
            self.assertEqual(j_view2["status"], "running")
            self.assertEqual(runs["count"], 1, "Queue B không được chạy trùng bước của Queue A!")
        finally:
            release.set()
            q_b.stop(timeout_s=3.0)

        done = _wait_job(self.queue, job["id"], {"done"})
        self.assertEqual(done["status"], "done")
        self.assertEqual(runs["count"], 1)

        # Kiểm chứng phục hồi thật khi chủ sở hữu cũ là PID đã chết / hết lease.
        dead_out = self.tmp_dir / "dead_step.out"
        dead_part = Path(str(dead_out) + ".part")
        dead_part.write_text("orphan", encoding="utf-8")
        now = time.time()
        with contextlib.closing(sqlite3.connect(str(self.db_path))) as conn:
            with conn:
                conn.execute(
                    "INSERT INTO jobs(id, title, project_path, priority, status, created_at, updated_at, owner_id, owner_pid, lease_until) "
                    "VALUES('dead1', 'Dead Owner Job', '', 2, 'running', ?, ?, 'pid:999999:q:dead', 999999, ?)",
                    (now, now, now - 60.0),
                )
                conn.execute(
                    "INSERT INTO job_steps(job_id, step_key, title, position, depends_on_json, output_path, status, handler_kind, payload_json, owner_id, owner_pid, lease_until) "
                    "VALUES('dead1', 's1', 's1', 0, '[]', ?, 'running', 'noop', '{}', 'pid:999999:q:dead', 999999, ?)",
                    (str(dead_out), now - 60.0),
                )
        q_c = pq.ProductionQueue(db_path=self.db_path, auto_start=False)
        try:
            rec = q_c.get_job("dead1")
            self.assertIsNotNone(rec)
            self.assertEqual(rec["status"], "interrupted")
            self.assertEqual(rec["steps"][0]["status"], "interrupted")
            self.assertFalse(dead_part.exists(), "File .part mồ côi phải được dọn khi phục hồi.")
        finally:
            q_c.stop(timeout_s=3.0)

    def test_p0_3_mcp_translate_unavailable_and_real_translator(self) -> None:
        pdir = self._create_short_project("p03.nzmproject")
        proj = NzmProject.open(pdir)
        proj.segments[0]["dst_text"] = ""
        proj.save()
        out_json = pdir / "subtitles" / "translated.json"

        # 1. Chưa cấu hình bộ dịch (mock VisionAI không chạy) → trả unavailable, KHÔNG tạo file giả "ok"
        with mock.patch.object(mcp_server, "_resolve_translator", return_value=("unavailable", None)):
            res_unavail = json.loads(mcp_server.nzm_translate("queue", str(pdir)))
            self.assertFalse(res_unavail["ok"], res_unavail)
            self.assertEqual(res_unavail["status"], "unavailable")
            self.assertFalse(out_json.exists(), "Không được tạo translated.json giả khi chưa có bộ dịch.")

        # 2. Cấu hình bộ dịch thật → JSON đọc được, khớp đúng ID và cập nhật project.json
        def _real_translator(segs, glossary, src_lang, dst_lang):
            return {str(s["id"]): f"Bản dịch thật cho {s['src_text']}" for s in segs}

        mcp_server.set_translator_override(_real_translator)
        res_ok = json.loads(mcp_server.nzm_translate("queue", str(pdir), src_lang="zh", dst_lang="vi"))
        self.assertTrue(res_ok["ok"], res_ok)
        done = _wait_job(self.queue, res_ok["job"]["id"], {"done", "error"})
        self.assertEqual(done["status"], "done", done)
        self.assertTrue(out_json.is_file())
        parsed = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(parsed["provider"], "custom")
        self.assertEqual(len(parsed["segments"]), 1)
        self.assertEqual(parsed["segments"][0]["id"], "seg_0")
        self.assertIn("Bản dịch thật", parsed["segments"][0]["dst_text"])
        reloaded = NzmProject.open(pdir)
        self.assertEqual(reloaded.segments[0]["dst_text"], parsed["segments"][0]["dst_text"])

    def test_p1_submit_full_rejects_part_timeline_and_returns_real_output(self) -> None:
        if paths.find_nzm_exe() is None:
            self.skipTest("Thiếu dist\\nzm.exe")
        pdir = self._create_short_project("p1.nzmproject")

        # 1. submit_full từ chối part_scene_0.json sớm kèm lý do
        bad = json.loads(mcp_server.nzm_render(
            "submit_full", str(pdir), timeline_path="timeline/part_scene_0.json", backend="cpu"
        ))
        self.assertFalse(bad["ok"])
        self.assertIn("part_scene_0.json", bad["error"])

        # 2. Timeline tùy chỉnh có output riêng → API trả đúng đường dẫn đó và MP4 thật tồn tại đọc được
        part_data = json.loads((pdir / "timeline" / "part_scene_0.json").read_text(encoding="utf-8"))
        part_data["output"] = "../renders/my_custom_video.mp4"
        custom_tl = pdir / "timeline" / "custom_cut.json"
        custom_tl.write_text(json.dumps(part_data, ensure_ascii=False, indent=2), encoding="utf-8")

        res = json.loads(mcp_server.nzm_render(
            "submit_full", str(pdir), timeline_path="timeline/custom_cut.json", backend="cpu"
        ))
        self.assertTrue(res["ok"], res)
        expected = (pdir / "renders" / "my_custom_video.mp4").resolve()
        self.assertEqual(Path(res["out_mp4"]).resolve(), expected)
        done = _wait_job(self.queue, res["job"]["id"], {"done", "error"})
        self.assertEqual(done["status"], "done", done)
        self.assertTrue(expected.is_file())
        self.assertIn(b"ftyp", expected.read_bytes()[:64])

        # 3. Nếu output_path không tồn tại dù nzm thoát 0 → bước PHẢI báo error (không được báo done)
        missing_out = pdir / "renders" / "does_not_exist.mp4"
        j_miss = self.queue.submit(
            "Missing Output Check",
            [{
                "step_key": "ver",
                "handler_kind": "nzm_cmd",
                "output_path": str(missing_out),
                "max_retries": 0,
                "payload": {"args": ["version"], "verify_output": True},
            }],
        )
        failed = _wait_job(self.queue, j_miss["id"], {"done", "error"})
        self.assertEqual(failed["status"], "error", failed)
        self.assertIn("không tồn tại", failed["error"])


if __name__ == "__main__":
    unittest.main()
