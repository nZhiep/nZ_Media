"""Unit & integration tests cho ProductionQueue (SQLite WAL, DAG, skip, retry, crash recovery, HTTP API)."""
from __future__ import annotations

import contextlib
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
MANAGER_DIR = Path(__file__).resolve().parents[1]
for p in (str(MANAGER_DIR), str(ROOT / "shared_code")):
    if p not in sys.path:
        sys.path.insert(0, p)

from media_manager import queue as pq  # noqa: E402
from media_manager import resources, server  # noqa: E402


def _wait_job_status(q: pq.ProductionQueue, jid: str, targets: set[str], timeout_s: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout_s
    last = {}
    while time.monotonic() < deadline:
        last = q.get_job(jid) or {}
        if last.get("status") in targets:
            return last
        time.sleep(0.03)
    raise AssertionError(f"Job {jid} không đạt {targets} trong {timeout_s}s; trạng thái cuối: {last.get('status')}")


class TestProductionQueue(unittest.TestCase):
    def test_dag_execution_cycle_rejection_and_sqlite_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "queue.sqlite"
            order: list[str] = []
            q = pq.ProductionQueue(db_path=db, retry_backoff_base_s=0.05)
            try:
                q.register_handler("rec", lambda ctx: (order.append(ctx.step_key), ctx.progress(100)))

                # Từ chối DAG có vòng lặp
                with self.assertRaisesRegex(ValueError, "vòng lặp|cycle"):
                    q.submit(
                        "Cyclic",
                        [
                            {"step_key": "a", "depends_on": ["b"], "handler_kind": "rec"},
                            {"step_key": "b", "depends_on": ["a"], "handler_kind": "rec"},
                        ],
                    )

                job = q.submit(
                    "Tập 01",
                    [
                        {"step_key": "render", "depends_on": ["tts"], "handler_kind": "rec"},
                        {"step_key": "download", "depends_on": [], "handler_kind": "rec"},
                        {"step_key": "tts", "depends_on": ["download"], "handler_kind": "rec"},
                    ],
                )
                done = _wait_job_status(q, job["id"], {"done"})
                self.assertEqual(done["progress_pct"], 100)
                self.assertEqual(order, ["download", "tts", "render"])
            finally:
                q.stop()

            # Mở lại queue mới trên cùng file SQLite -> dữ liệu vẫn còn nguyên
            q2 = pq.ProductionQueue(db_path=db)
            try:
                reloaded = q2.get_job(job["id"])
                self.assertIsNotNone(reloaded)
                self.assertEqual(reloaded["status"], "done")
                self.assertEqual(len(reloaded["steps"]), 3)
            finally:
                q2.stop()

    def test_skip_if_valid_skips_completed_outputs_matching_hash(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "queue.sqlite"
            out1 = Path(td) / "s1.txt"
            out2 = Path(td) / "s2.txt"
            out3 = Path(td) / "s3.txt"
            out1.write_text("ok1", encoding="utf-8")
            out2.write_text("ok2", encoding="utf-8")
            Path(str(out1) + ".nzmhash").write_text("h1", encoding="utf-8")
            Path(str(out2) + ".nzmhash").write_text("h2", encoding="utf-8")

            called: list[str] = []
            q = pq.ProductionQueue(db_path=db)
            try:
                def _work(ctx: pq.StepContext):
                    called.append(ctx.step_key)
                    Path(ctx.output_path).write_text("done3", encoding="utf-8")
                    ctx.progress(100)

                q.register_handler("w", _work)
                job = q.submit(
                    "Skip valid test",
                    [
                        {"step_key": "s1", "input_hash": "h1", "output_path": str(out1), "handler_kind": "w"},
                        {"step_key": "s2", "depends_on": ["s1"], "input_hash": "h2", "output_path": str(out2), "handler_kind": "w"},
                        {"step_key": "s3", "depends_on": ["s2"], "input_hash": "h3", "output_path": str(out3), "handler_kind": "w"},
                    ],
                )
                done = _wait_job_status(q, job["id"], {"done"})
                statuses = {s["step_key"]: s["status"] for s in done["steps"]}
                self.assertEqual(statuses, {"s1": "skipped", "s2": "skipped", "s3": "done"})
                self.assertEqual(called, ["s3"])
            finally:
                q.stop()

    def test_priority_and_retry_with_backoff(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "queue.sqlite"
            gov = resources.ResourceGovernor(register_defaults=False)
            seen_order: list[str] = []
            attempts_map: dict[str, int] = {"flaky": 0}
            blocker = threading.Event()
            q = pq.ProductionQueue(
                db_path=db,
                governor=gov,
                retry_backoff_base_s=0.05,
                max_concurrent_steps=1,
            )
            try:
                def _prio_handler(ctx: pq.StepContext):
                    if ctx.step_key == "hold":
                        blocker.wait(timeout=3.0)
                    seen_order.append(ctx.step_key)
                    ctx.progress(100)

                def _flaky(ctx: pq.StepContext):
                    attempts_map["flaky"] += 1
                    if attempts_map["flaky"] < 2:
                        raise RuntimeError("transient network error")
                    ctx.progress(100)

                q.register_handler("prio", _prio_handler)
                q.register_handler("flaky", _flaky)

                j_hold = q.submit("Hold", [{"step_key": "hold", "handler_kind": "prio"}], priority=1)
                time.sleep(0.08)
                j_low = q.submit("Low", [{"step_key": "low", "handler_kind": "prio"}], priority=5)
                j_high = q.submit("High", [{"step_key": "high", "handler_kind": "prio"}], priority=1)
                j_flaky = q.submit(
                    "Flaky",
                    [{"step_key": "flaky", "handler_kind": "flaky", "max_retries": 2}],
                    priority=2,
                )
                blocker.set()
                _wait_job_status(q, j_hold["id"], {"done"})
                _wait_job_status(q, j_high["id"], {"done"})
                _wait_job_status(q, j_flaky["id"], {"done"})
                _wait_job_status(q, j_low["id"], {"done"})
                self.assertEqual(attempts_map["flaky"], 2)
                self.assertLess(seen_order.index("high"), seen_order.index("low"))
            finally:
                blocker.set()
                q.stop()

    def test_crash_recovery_marks_interrupted_cleans_part_and_resumes_from_step_3(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "queue.sqlite"
            o1 = Path(td) / "step1.out"
            o2 = Path(td) / "step2.out"
            o3 = Path(td) / "step3.out"
            part3 = Path(str(o3) + ".part")
            o1.write_text("1", encoding="utf-8")
            o2.write_text("2", encoding="utf-8")
            part3.write_text("partial-crash", encoding="utf-8")

            # Tạo DB mô phỏng bị mất điện đúng lúc đang chạy bước 3/5
            q_seed = pq.ProductionQueue(db_path=db)
            q_seed.stop()
            now = time.time()
            with contextlib.closing(sqlite3.connect(str(db))) as conn:
                with conn:
                    conn.execute(
                        "INSERT INTO jobs(id, title, project_path, priority, status, created_at, updated_at) "
                        "VALUES('crash1', 'Phim 5 bước', '', 2, 'running', ?, ?)",
                        (now, now),
                    )
                    rows = [
                        ("s1", 0, "[]", "done", str(o1)),
                        ("s2", 1, '["s1"]', "done", str(o2)),
                        ("s3", 2, '["s2"]', "running", str(o3)),
                        ("s4", 3, '["s3"]', "queued", ""),
                        ("s5", 4, '["s4"]', "queued", ""),
                    ]
                    for sk, pos, deps, st, op in rows:
                        conn.execute(
                            "INSERT INTO job_steps(job_id, step_key, title, position, depends_on_json, "
                            "output_path, status, handler_kind, payload_json) "
                            "VALUES('crash1', ?, ?, ?, ?, ?, ?, 'rec', '{}')",
                            (sk, sk, pos, deps, op, st),
                        )

            ran: list[str] = []
            q = pq.ProductionQueue(db_path=db)
            try:
                recovered = q.get_job("crash1")
                self.assertIsNotNone(recovered)
                self.assertEqual(recovered["status"], "interrupted")
                self.assertFalse(part3.exists(), "File .part cũ phải được dọn sạch")
                st_map = {s["step_key"]: s["status"] for s in recovered["steps"]}
                self.assertEqual(st_map["s3"], "interrupted")

                q.register_handler("rec", lambda ctx: (ran.append(ctx.step_key), ctx.progress(100)))
                q.resume_job("crash1")
                done = _wait_job_status(q, "crash1", {"done"})
                self.assertEqual(done["status"], "done")
                self.assertEqual(ran, ["s3", "s4", "s5"])
            finally:
                q.stop()


class TestProductionQueueHttpApi(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.db = Path(self._td.name) / "queue.sqlite"
        self.q = pq.ProductionQueue(db_path=self.db, retry_backoff_base_s=0.05)
        self._patch = mock.patch.object(pq, "QUEUE", self.q)
        self._patch.start()
        self.srv = server.make_server(port=0)
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self._patch.stop()
        self.q.stop()
        self._td.cleanup()

    def _req(self, path: str, method: str = "GET", body: dict | None = None, auth: bool = True) -> tuple[int, str]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"}
        if auth:
            headers["X-NZ-Token"] = self.srv.token
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="replace")

    def test_batch_of_five_with_pause_resume_failure_cancel_and_ui_assets(self):
        st, html = self._req("/", auth=False)
        self.assertEqual(st, 200)
        self.assertIn('data-tab="queue"', html)
        st, js = self._req("/app.js", auth=False)
        self.assertEqual(st, 200)
        self.assertIn("renderQueue", js)
        st, css = self._req("/style.css", auth=False)
        self.assertEqual(st, 200)
        self.assertIn(".q-progress-track", css)

        self.q.register_handler("fail_once", lambda ctx: (_ for _ in ()).throw(RuntimeError("boom")))
        self.q.register_handler("slow", lambda ctx: (ctx.cancel_event.wait(timeout=5.0), ctx.check_cancelled()))

        # 1. Job OK
        st, raw1 = self._req("/api/queue/submit", "POST", {"title": "Tập 1", "steps": [{"step_key": "s1", "handler_kind": "noop"}]})
        self.assertEqual(st, 200)
        j1 = json.loads(raw1)["job"]["id"]
        _wait_job_status(self.q, j1, {"done"})

        # 2. Job fail
        st, raw2 = self._req("/api/queue/submit", "POST", {"title": "Tập 2", "steps": [{"step_key": "s1", "handler_kind": "fail_once", "max_retries": 0}]})
        self.assertEqual(st, 200)
        j2 = json.loads(raw2)["job"]["id"]
        _wait_job_status(self.q, j2, {"error"})

        # 3. Job cancel
        st, raw3 = self._req("/api/queue/submit", "POST", {"title": "Tập 3", "steps": [{"step_key": "s1", "handler_kind": "slow"}]})
        self.assertEqual(st, 200)
        j3 = json.loads(raw3)["job"]["id"]
        st, _ = self._req(f"/api/queue/{j3}/cancel", "POST", {})
        self.assertEqual(st, 200)
        _wait_job_status(self.q, j3, {"cancelled"})

        # 4. Pause & Resume
        st, raw4 = self._req(
            "/api/queue/submit",
            "POST",
            {"title": "Tập 4", "steps": [{"step_key": "s1", "handler_kind": "slow"}, {"step_key": "s2", "depends_on": ["s1"], "handler_kind": "noop"}]},
        )
        self.assertEqual(st, 200)
        j4 = json.loads(raw4)["job"]["id"]
        st, _ = self._req(f"/api/queue/{j4}/pause", "POST", {})
        self.assertEqual(st, 200)
        st, _ = self._req(f"/api/queue/{j4}/cancel", "POST", {})
        self.assertEqual(st, 200)

        # 5. Invalid cycle -> HTTP 400
        st, _ = self._req(
            "/api/queue/submit",
            "POST",
            {"title": "Cycle", "steps": [{"step_key": "a", "depends_on": ["b"]}, {"step_key": "b", "depends_on": ["a"]}]},
        )
        self.assertEqual(st, 400)

        st, lst_raw = self._req("/api/queue")
        self.assertEqual(st, 200)
        lst = json.loads(lst_raw)
        self.assertEqual(lst["summary"]["total"], 4)

        # Delete finished job
        st, _ = self._req(f"/api/queue/{j1}/delete", "POST", {})
        self.assertEqual(st, 200)
        st, _ = self._req(f"/api/queue/{j1}")
        self.assertEqual(st, 404)


if __name__ == "__main__":
    unittest.main()
