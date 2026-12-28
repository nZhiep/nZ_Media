"""Kiểm thử nhanh bộ Stress Suite R2 (`tools/stress_suite.py`)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import stress_suite  # noqa: E402


class TestStressSuite(unittest.TestCase):
    def test_cli_parser_defaults_and_flags(self):
        args = stress_suite.build_parser().parse_args([])
        self.assertEqual(args.scenario, "all")
        self.assertEqual(args.mode, "quick")
        self.assertIsNone(args.out_json)
        self.assertIsNone(args.out_md)

        args2 = stress_suite.build_parser().parse_args(
            [
                "--scenario",
                "crash_recovery",
                "--mode",
                "full",
                "--out-json",
                "r.json",
                "--out-md",
                "r.md",
            ]
        )
        self.assertEqual(args2.scenario, "crash_recovery")
        self.assertEqual(args2.mode, "full")
        self.assertEqual(args2.out_json, "r.json")
        self.assertEqual(args2.out_md, "r.md")

    def test_render_markdown_and_json_report(self):
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / "stress.json"
            out_md = Path(td) / "stress.md"
            report = stress_suite.run_suite(
                scenario="crash_recovery",
                mode="quick",
                out_json=out_json,
                out_md=out_md,
            )
            self.assertTrue(report["ok"], f"crash_recovery thất bại: {report}")
            self.assertEqual(report["mode"], "quick")
            self.assertIn("git_commit", report)
            self.assertIn("system", report)
            self.assertIn("cpu", report["system"])
            self.assertIn("ram_total_mb", report["system"])
            self.assertIn("gpu", report["system"])
            self.assertEqual(len(report["scenarios"]), 1)
            sc = report["scenarios"][0]
            self.assertEqual(sc["name"], "crash_recovery")
            self.assertTrue(sc["details"]["pid_dead"])
            self.assertTrue(sc["details"]["stale_lock_existed"])
            self.assertTrue(sc["details"]["json_intact"])
            self.assertTrue(sc["details"]["retry_ok"])

            saved_json = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(saved_json["mode"], "quick")
            self.assertTrue(saved_json["ok"])

            md_text = out_md.read_text(encoding="utf-8")
            self.assertIn("# Báo cáo Stress Suite nZ Media (R2)", md_text)
            self.assertIn("`crash_recovery`", md_text)
            self.assertIn("PASS", md_text)
            self.assertIn(report["git_commit"], md_text)

    def test_concurrent_apps_quick(self):
        report = stress_suite.run_suite(scenario="concurrent_apps", mode="quick")
        self.assertTrue(report["ok"], f"concurrent_apps thất bại: {report}")
        sc = report["scenarios"][0]
        self.assertEqual(sc["details"]["return_codes"], [0, 0, 0])
        self.assertEqual(sc["details"]["actual_segments"], sc["details"]["expected_segments"])
        self.assertFalse(sc["details"]["lock_leftover"])
        self.assertEqual(sc["details"]["leaked_tmp_files"], [])


if __name__ == "__main__":
    unittest.main()
