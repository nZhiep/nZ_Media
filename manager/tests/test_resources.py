"""Unit & integration tests cho Resource Manager (R0/R1), Watchdog và API /api/resources."""
from __future__ import annotations

import json
import sys
import threading
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANAGER_DIR = Path(__file__).resolve().parents[1]
for p in (str(MANAGER_DIR), str(ROOT / "shared_code")):
    if p not in sys.path:
        sys.path.insert(0, p)

from media_manager import jobs, resources, server  # noqa: E402
from nz_media_sdk import resources as sdk_res  # noqa: E402


class TestResourceThresholdsAndFallback(unittest.TestCase):
    def test_evaluate_health_ok_warn_critical(self):
        b = sdk_res.ResourceBudget(
            vram_warn_pct=75.0,
            vram_critical_pct=88.0,
            ram_warn_pct=80.0,
            ram_critical_pct=90.0,
            disk_warn_gb=10.0,
            disk_critical_gb=3.0,
        )
        ok = sdk_res.evaluate_health(
            {"ram_used_pct": 50.0, "vram_used_pct": 40.0, "disk_total_gb": 100.0, "disk_free_gb": 50.0},
            b,
        )
        self.assertEqual(ok["level"], "ok")
        self.assertEqual(ok["warnings"], [])
        self.assertEqual(ok["criticals"], [])

        warn = sdk_res.evaluate_health(
            {"ram_used_pct": 82.0, "vram_used_pct": 76.0, "disk_total_gb": 100.0, "disk_free_gb": 8.0},
            b,
        )
        self.assertEqual(warn["level"], "warn")
        self.assertEqual(len(warn["warnings"]), 3)

        crit = sdk_res.evaluate_health(
            {"ram_used_pct": 91.0, "vram_used_pct": 92.0, "disk_total_gb": 100.0, "disk_free_gb": 1.5},
            b,
        )
        self.assertEqual(crit["level"], "critical")
        self.assertEqual(len(crit["criticals"]), 3)

    def test_should_fallback_cpu_respects_explicit_gpu_flag(self):
        crit_health = {"level": "critical", "warnings": [], "criticals": ["VRAM cao (99.0% >= 88%)"]}
        fb_auto, reason = sdk_res.should_fallback_cpu(
            "auto", supports_cpu=True, health=crit_health, vram_used_pct=99.0
        )
        self.assertTrue(fb_auto)
        self.assertIn("VRAM", reason)

        # Ép backend=gpu: TUYỆT ĐỐI không âm thầm lùi CPU
        fb_gpu, reason_gpu = sdk_res.should_fallback_cpu(
            "gpu", supports_cpu=True, health=crit_health, vram_used_pct=99.0
        )
        self.assertFalse(fb_gpu)
        self.assertEqual(reason_gpu, "")

        # Không hỗ trợ CPU: không lùi
        fb_nocpu, _ = sdk_res.should_fallback_cpu(
            "auto", supports_cpu=False, health=crit_health, vram_used_pct=99.0
        )
        self.assertFalse(fb_nocpu)


class TestResourceGovernorAndWatchdog(unittest.TestCase):
    def test_gpu_heavy_slots_never_exceed_one_and_cancel_unblocks(self):
        gov = resources.ResourceGovernor(
            sdk_res.ResourceBudget(gpu_heavy_slots=1, gpu_light_slots=2, cpu_worker_slots=2),
            register_defaults=False,
        )
        lock = threading.Lock()
        active = [0]
        peak = [0]

        def _worker(idx: int) -> None:
            with gov.lease("gpu_heavy", f"w{idx}"):
                with lock:
                    active[0] += 1
                    peak[0] = max(peak[0], active[0])
                time.sleep(0.08)
                with lock:
                    active[0] -= 1

        ts = [threading.Thread(target=_worker, args=(i,)) for i in range(3)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(timeout=5.0)
        self.assertEqual(peak[0], 1)
        self.assertEqual(active[0], 0)

        # Hủy khi đang chờ slot
        cancel = threading.Event()
        err_box: list[BaseException] = []
        ls = gov.acquire("gpu_heavy", "holder")
        try:
            def _waiter() -> None:
                try:
                    gov.acquire("gpu_heavy", "waiter", cancel_event=cancel)
                except BaseException as exc:
                    err_box.append(exc)

            tw = threading.Thread(target=_waiter)
            tw.start()
            time.sleep(0.05)
            cancel.set()
            tw.join(timeout=2.0)
            self.assertFalse(tw.is_alive())
            self.assertEqual(len(err_box), 1)
            self.assertIsInstance(err_box[0], resources.ResourceCancelled)
        finally:
            gov.release(ls.id)

    def test_evict_idle_models_records_history(self):
        gov = resources.ResourceGovernor(register_defaults=False)
        calls: list[bool] = []
        gov.register_evictor("dummy", lambda force: (calls.append(force), {"component": "dummy", "evicted": True})[1])
        res = gov.evict_idle_models(force=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["evicted"], 1)
        self.assertEqual(calls, [True])
        snap = gov.snapshot()
        self.assertEqual(snap["recent_evictions"][0]["component"], "dummy")

    def test_stall_watchdog_kills_silent_subprocess(self):
        j = jobs.Job(id="stalltest", title="Stall", kind="test")
        ctx = jobs.JobContext(j, threading.RLock())
        t0 = time.monotonic()
        with self.assertRaises(jobs.JobStalledError):
            jobs.run_streaming_cmd(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                ctx,
                parse_jsonl_progress=False,
                timeout_s=15.0,
                stall_timeout_s=0.45,
            )
        self.assertLess(time.monotonic() - t0, 5.0)


class TestResourcesHttpApi(unittest.TestCase):
    def setUp(self):
        self.srv = server.make_server(port=0)
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def test_get_resources_and_post_evict(self):
        req = urllib.request.Request(
            f"{self.base}/api/resources",
            headers={"X-NZ-Token": self.srv.token},
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertEqual(r.status, 200)
            data = json.loads(r.read().decode("utf-8"))
        self.assertIn("metrics", data)
        self.assertIn("health", data)
        self.assertIn("slots", data)
        self.assertGreater(data["metrics"]["ram_total_mb"], 0)

        req_ev = urllib.request.Request(
            f"{self.base}/api/resources/evict",
            data=json.dumps({"force": False}).encode("utf-8"),
            method="POST",
            headers={"X-NZ-Token": self.srv.token, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req_ev, timeout=10) as r:
            self.assertEqual(r.status, 200)
            ev = json.loads(r.read().decode("utf-8"))
        self.assertTrue(ev["ok"])


if __name__ == "__main__":
    unittest.main()
