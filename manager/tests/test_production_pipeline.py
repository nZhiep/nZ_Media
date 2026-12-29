"""Offline E2E tests cho `tools/run_production_pipeline.py` (0 ResourceWarning, 0 PyTorch)."""
from __future__ import annotations

import contextlib
import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANAGER_DIR = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
for _p in (str(MANAGER_DIR), str(ROOT / "shared_code")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from media_manager import paths, sql2_bridge  # noqa: E402
from media_manager.queue import ProductionQueue  # noqa: E402


def _load_pipeline_module():
    script = TOOLS_DIR / "run_production_pipeline.py"
    spec = importlib.util.spec_from_file_location("run_production_pipeline", script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["run_production_pipeline"] = mod
    spec.loader.exec_module(mod)
    return mod


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _create_test_vault(vault_dir: Path) -> Path:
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
                "mo_ta": "Từ điển",
                "tieu_de": "ten",
                "truong": {"ten": {"kieu": "text", "bat_buoc": True}},
            },
            "viec": {
                "luu": "md",
                "mo_ta": "Công việc",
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
    _write_json(vault_dir / "kho.json", {"ten": "Test Vault", "phien_ban": 1})
    _write_json(vault_dir / "luat.json", luat)

    nv = vault_dir / "du-lieu" / "nhan_vat"
    _write_json(nv / "mai.json", {"ten": "Mai", "giong": "mai_anh", "vai_tro": "Chính"})
    _write_json(nv / "nam.json", {"ten": "Nam", "giong": "minh_khoi", "vai_tro": "Phụ"})

    td = vault_dir / "du-lieu" / "tu_dien"
    td.mkdir(parents=True, exist_ok=True)
    (td / "glossary.md").write_text(
        "---\nten: Thuật ngữ\n---\n- NZM: en zét em\n- Đà Nẵng: đà nẵng\n",
        encoding="utf-8",
    )

    viec = vault_dir / "du-lieu" / "viec"
    viec.mkdir(parents=True, exist_ok=True)
    (viec / "tap_01.md").write_text(
        "---\nten: Tập 01\ntrang_thai: cần làm\nuu_tien: 1\n---\n"
        "Mai: Chào Nam, mình đi nhé!\n"
        "Nam: Ừ, tới Đà Nẵng thôi.\n",
        encoding="utf-8",
    )
    (viec / "tap_02.md").write_text(
        "---\nten: Tập 02\ntrang_thai: đang làm\nuu_tien: 2\n---\n"
        "Nam: NZM kiểm tra xong chưa?\n"
        "Mai: Rồi, bắt đầu dựng thôi!\n",
        encoding="utf-8",
    )
    (viec / "tap_da_xong.md").write_text(
        "---\nten: Tập cũ\ntrang_thai: xong\nuu_tien: 5\n---\n"
        "Mai: Đã xong rồi.\n",
        encoding="utf-8",
    )
    return vault_dir


class TestProductionPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_pipeline_module()
        cls.nzm_exe = paths.find_nzm_exe()

    def test_two_episode_autonomous_batch_with_real_nzm_check_and_vault_writeback(self) -> None:
        if self.nzm_exe is None or not self.nzm_exe.is_file():
            self.skipTest("Không tìm thấy dist\\nzm.exe")

        with tempfile.TemporaryDirectory(prefix="nzm_e2e_batch_") as td:
            root = Path(td)
            vault = _create_test_vault(root / "vault")
            out_root = root / "out"
            q_db = root / "queue.sqlite"
            report_path = root / "report.json"

            res = self.mod.run_batch_pipeline(
                vault_dir=vault,
                out_root=out_root,
                episodes=None,  # tự phát hiện chỉ cần làm & đang làm
                queue_db=q_db,
                backend="auto",
                dry_run=True,
                resume=False,
                out_report=report_path,
                nzm_exe=self.nzm_exe,
            )

            self.assertTrue(res["ok"], f"Batch failed: {json.dumps(res, ensure_ascii=False)}")
            self.assertEqual(res["episodes"], ["tap_01", "tap_02"])
            self.assertEqual(res["completed"], ["tap_01", "tap_02"])
            self.assertEqual(res["failed"], [])
            self.assertEqual(res["queue_summary"]["done"], 2)
            self.assertTrue(report_path.is_file())

            saved_report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertTrue(saved_report["ok"])

            for ep_res in res["results"]:
                self.assertTrue(ep_res["qa_ok"])
                self.assertTrue(ep_res["nzm_check"]["ok"])
                self.assertEqual(ep_res["nzm_check"]["returncode"], 0)
                self.assertTrue(ep_res["camera_updated_scenes"])
                self.assertIn("NZM", ep_res["hotwords"])
                self.assertGreaterEqual(ep_res["pronunciations_count"], 2)
                self.assertEqual(ep_res["job_status"], "done")
                step_statuses = {s["step_key"]: s["status"] for s in ep_res["job"]["steps"]}
                self.assertEqual(
                    step_statuses,
                    {"prepare": "done", "check": "done", "render": "done", "qa_gate": "done"},
                )
                receipt = Path(ep_res["project_dir"]) / "renders" / "render_dry_receipt.json"
                self.assertTrue(receipt.is_file())
                rec_json = json.loads(receipt.read_text(encoding="utf-8"))
                self.assertTrue(rec_json["dry_run"])

            # Xác minh dry-run KHÔNG làm đổi trạng thái kho nguồn nZ SQL 2 (giữ nguyên cần làm / đang làm)
            fm_ep1, _ = sql2_bridge._parse_md_record(vault / "du-lieu" / "viec" / "tap_01.md")
            fm_ep2, _ = sql2_bridge._parse_md_record(vault / "du-lieu" / "viec" / "tap_02.md")
            self.assertEqual(fm_ep1.get("trang_thai"), "cần làm")
            self.assertEqual(fm_ep2.get("trang_thai"), "đang làm")
            fm_old, _ = sql2_bridge._parse_md_record(vault / "du-lieu" / "viec" / "tap_da_xong.md")
            self.assertEqual(fm_old.get("trang_thai"), "xong")
            for ep_res in res["results"]:
                self.assertTrue(ep_res["vault_sync"].get("skipped"))
                self.assertFalse((Path(ep_res["project_dir"]) / "renders" / "final.mp4").exists())

    def test_crash_recovery_resumes_only_interrupted_steps_and_cleans_part(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nzm_e2e_resume_") as td:
            root = Path(td)
            vault = _create_test_vault(root / "vault")
            out_root = root / "out"
            q_db = root / "queue.sqlite"
            ep_dir = out_root / "tap_01.nzmproject"
            cache_dir = ep_dir / "cache"
            renders_dir = ep_dir / "renders"
            cache_dir.mkdir(parents=True, exist_ok=True)
            renders_dir.mkdir(parents=True, exist_ok=True)

            p1 = cache_dir / "pipeline_prepare.json"
            p2 = cache_dir / "pipeline_check.json"
            p3 = renders_dir / "render_dry_receipt.json"
            p4 = cache_dir / "qa_report.json"

            marker1 = '{"step":"prepare","marker":"keep-me"}'
            marker2 = '{"step":"check","marker":"keep-me"}'
            p1.write_text(marker1, encoding="utf-8")
            p2.write_text(marker2, encoding="utf-8")
            Path(str(p1) + ".nzmhash").write_text("h1", encoding="utf-8")
            Path(str(p2) + ".nzmhash").write_text("h2", encoding="utf-8")

            stale_part = Path(str(p3) + ".part")
            stale_part.write_bytes(b"incomplete-chunk")

            # Seed job interrupted trực tiếp vào SQLite
            q = ProductionQueue(db_path=q_db, auto_start=False)
            try:
                now = time.time()
                jid = "crash_ep1_01"
                with contextlib.closing(q._connect()) as conn:
                    with conn:
                        conn.execute(
                            "INSERT INTO jobs(id, title, project_path, priority, status, created_at, updated_at, meta_json) "
                            "VALUES(?,?,?,?,?,?,?,?)",
                            (jid, "Crash EP1", str(ep_dir.resolve()), 2, "interrupted", now, now, "{}"),
                        )
                        seeded_steps = [
                            ("prepare", 0, "[]", "h1", str(p1), "done", 1, 100),
                            ("check", 1, '["prepare"]', "h2", str(p2), "done", 1, 100),
                            ("render", 2, '["check"]', "h3", str(p3), "interrupted", 1, 35),
                            ("qa_gate", 3, '["render"]', "h4", str(p4), "interrupted", 0, 0),
                        ]
                        for skey, pos, deps, ih, op, st, att, prog in seeded_steps:
                            conn.execute(
                                "INSERT INTO job_steps("
                                "job_id, step_key, title, position, depends_on_json, resource_class, "
                                "input_hash, output_path, status, attempts, max_retries, progress, handler_kind, payload_json"
                                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (jid, skey, skey, pos, deps, "cpu_worker", ih, op, st, att, 2, prog, "noop", "{}"),
                            )
            finally:
                q.stop()

            res = self.mod.run_batch_pipeline(
                vault_dir=vault,
                out_root=out_root,
                episodes=["tap_01"],
                queue_db=q_db,
                backend="auto",
                dry_run=True,
                resume=True,
                nzm_exe=self.nzm_exe,
            )

            self.assertTrue(res["ok"], f"Resume failed: {json.dumps(res, ensure_ascii=False)}")
            ep_res = res["results"][0]
            self.assertTrue(ep_res["resumed"])
            self.assertEqual(ep_res["job_id"], "crash_ep1_01")
            self.assertEqual(ep_res["job_status"], "done")
            self.assertFalse(stale_part.exists(), "Stale .part file phải bị dọn khi resume")
            self.assertTrue(p3.is_file())
            self.assertEqual(p1.read_text(encoding="utf-8"), marker1)
            self.assertEqual(p2.read_text(encoding="utf-8"), marker2)

            # Kiểm tra attempts trong SQLite: bước 1 & 2 KHÔNG bị chạy lại (attempts vẫn == 1)
            with contextlib.closing(sqlite3.connect(str(q_db))) as conn:
                conn.row_factory = sqlite3.Row
                rows = {
                    r["step_key"]: dict(r)
                    for r in conn.execute("SELECT step_key, status, attempts FROM job_steps WHERE job_id=?", ("crash_ep1_01",)).fetchall()
                }
            self.assertEqual(rows["prepare"]["status"], "done")
            self.assertEqual(rows["prepare"]["attempts"], 1)
            self.assertEqual(rows["check"]["status"], "done")
            self.assertEqual(rows["check"]["attempts"], 1)
            self.assertEqual(rows["render"]["status"], "done")
            self.assertEqual(rows["render"]["attempts"], 2)  # 1 lần trước crash + 1 lần resume
            self.assertEqual(rows["qa_gate"]["status"], "done")
            self.assertEqual(rows["qa_gate"]["attempts"], 1)

            # Xác minh không tạo job trùng lặp
            self.assertEqual(res["queue_summary"]["total"], 1)

    def test_strict_backend_validation_and_explicit_gpu_preservation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nzm_backend_test_") as td:
            root = Path(td)
            vault = _create_test_vault(root / "vault")
            with self.assertRaises(ValueError):
                self.mod.run_batch_pipeline(
                    vault_dir=vault,
                    out_root=root / "out",
                    backend="magic",
                    dry_run=True,
                )

        # Kiểm tra tường minh: backend="gpu" được giữ nguyên trong args render & resource_class="gpu_heavy"
        steps_gpu = self.mod._build_episode_dag_steps(
            slug="tap_gpu",
            proj_dir=Path("D:/mock/tap_gpu.nzmproject"),
            full_tl_path=Path("D:/mock/tap_gpu.nzmproject/timeline/full.json"),
            backend="gpu",
            dry_run=False,
            nzm_available=True,
            input_digest="deadbeef",
        )
        check_gpu = next(s for s in steps_gpu if s["step_key"] == "check")
        self.assertEqual(check_gpu["handler_kind"], "nzm_check")
        self.assertEqual(check_gpu["max_retries"], 0)
        render_gpu = next(s for s in steps_gpu if s["step_key"] == "render")
        self.assertEqual(render_gpu["handler_kind"], "nzm_cmd")
        self.assertEqual(render_gpu["resource_class"], "gpu_heavy")
        self.assertIn("--backend", render_gpu["payload"]["args"])
        idx = render_gpu["payload"]["args"].index("--backend")
        self.assertEqual(render_gpu["payload"]["args"][idx + 1], "gpu")

        # Kiểm tra cpu -> resource_class="cpu_worker"
        steps_cpu = self.mod._build_episode_dag_steps(
            slug="tap_cpu",
            proj_dir=Path("D:/mock/tap_cpu.nzmproject"),
            full_tl_path=Path("D:/mock/tap_cpu.nzmproject/timeline/full.json"),
            backend="cpu",
            dry_run=False,
            nzm_available=True,
            input_digest="cafebabe",
        )
        render_cpu = next(s for s in steps_cpu if s["step_key"] == "render")
        self.assertEqual(render_cpu["handler_kind"], "nzm_cmd")
        self.assertEqual(render_cpu["resource_class"], "cpu_worker")
        idx_c = render_cpu["payload"]["args"].index("--backend")
        self.assertEqual(render_cpu["payload"]["args"][idx_c + 1], "cpu")

    def test_cli_self_test_subprocess(self) -> None:
        py = paths.find_zero_torch_python()
        self.assertIsNotNone(py)
        script = TOOLS_DIR / "run_production_pipeline.py"
        proc = subprocess.Popen(
            [str(py), str(script), "--self-test"],
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            stdout, stderr = proc.communicate(timeout=60)
            rc = proc.returncode
        finally:
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass

        self.assertEqual(rc, 0, f"--self-test lỗi (rc={rc}): stderr={stderr}\nstdout={stdout}")
        payload = json.loads(stdout)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["self_test"])
        self.assertTrue(payload["resume_check"]["ok"])
        self.assertTrue(payload["resume_check"]["stale_part_cleaned"])


if __name__ == "__main__":
    unittest.main()
