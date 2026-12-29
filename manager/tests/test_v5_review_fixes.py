"""Regression tests cho toàn bộ 5 phát hiện Codex V5 (`NZM_REVIEW_ANTIGRAVITY_V5.md`):
- P0.1: Chạy live từ thư mục trống qua `nzm_check` handler (ghi JSON, từ chối legacy `ok\\n`, dừng trước render khi lỗi).
- P0.2: `dry_run=True` không đổi kho nguồn, tách biên nhận thử, tự quét live sau dry-run ra đủ tập, báo rõ khi rỗng.
- P0.3: Hủy liên phiên (cùng tiến trình 2 instance & 2 tiến trình OS độc lập) dừng cây tiến trình, không quay lại `done`.
- P1:   Nhập lại kịch bản từ kho: cập nhật câu chưa sửa, giữ nguyên câu đã sửa ở Studio + báo xung đột, đồng bộ SRT.
- Voiced/Silent: Kiểm tra luồng audio/video thật qua `ffprobe`/`ffmpeg` cho cả `--audio-mode voiced` và `--silent`.
- Flake fixes: 20 POST 403 liên tiếp không `WinError 10053`, 3 lần `concurrent_apps` liên tiếp đạt 9/9.
"""
from __future__ import annotations

import contextlib
import importlib.util
import json
import math
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
MANAGER_DIR = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
for _p in (str(MANAGER_DIR), str(ROOT / "shared_code"), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from media_manager import paths, queue as pq, server, sql2_bridge, studio  # noqa: E402
from nz_media_sdk import incremental  # noqa: E402
from nz_media_sdk.project import NzmProject  # noqa: E402

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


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


def _create_v5_vault(vault_dir: Path) -> Path:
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
    _write_json(vault_dir / "kho.json", {"ten": "V5 Vault", "phien_ban": 1})
    _write_json(vault_dir / "luat.json", luat)

    nv = vault_dir / "du-lieu" / "nhan_vat"
    _write_json(nv / "mai.json", {"ten": "Mai", "giong": "mai_anh", "vai_tro": "Chính"})
    _write_json(nv / "nam.json", {"ten": "Nam", "giong": "minh_khoi", "vai_tro": "Phụ"})

    td = vault_dir / "du-lieu" / "tu_dien"
    td.mkdir(parents=True, exist_ok=True)
    (td / "glossary.md").write_text("---\nten: Thuật ngữ\n---\n- NZM: en zét em\n", encoding="utf-8")

    viec = vault_dir / "du-lieu" / "viec"
    viec.mkdir(parents=True, exist_ok=True)
    (viec / "tap_01.md").write_text(
        "---\nten: Tập 01\ntrang_thai: cần làm\nuu_tien: 1\n---\n"
        "Mai: Chào Nam, hôm nay trời đẹp.\n"
        "Nam: Ừ, mình đi Hà Nội thôi.\n",
        encoding="utf-8",
    )
    (viec / "tap_02.md").write_text(
        "---\nten: Tập 02\ntrang_thai: đang làm\nuu_tien: 2\n---\n"
        "Nam: NZM kiểm tra xong chưa?\n"
        "Mai: Rồi, bắt đầu dựng nhé!\n",
        encoding="utf-8",
    )
    return vault_dir


def _synth_test_wav(seg: dict, out_wav: Path) -> Path:
    sr = 24000
    dur = max(0.4, float(seg.get("end", 1.0)) - float(seg.get("start", 0.0)))
    n = int(round(sr * min(dur, 1.5)))
    samples = [int(6000 * math.sin(2.0 * math.pi * 440.0 * i / sr)) for i in range(n)]
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return out_wav


def _wait_job_state(q: pq.ProductionQueue, jid: str, targets: set[str], timeout_s: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout_s
    last: dict = {}
    while time.monotonic() < deadline:
        last = q.get_job(jid) or {}
        if last.get("status") in targets:
            return last
        time.sleep(0.03)
    raise AssertionError(f"Job {jid} không đạt {targets} sau {timeout_s}s; cuối: {last}")


class TestCodexV5ReviewFixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_pipeline_module()
        cls.nzm_exe = paths.find_nzm_exe()

    def test_p0_1_live_from_empty_dir_and_broken_timeline_stops_before_render(self) -> None:
        if self.nzm_exe is None or not self.nzm_exe.is_file():
            self.skipTest("Thiếu dist\\nzm.exe")
        with tempfile.TemporaryDirectory(prefix="nzm_v5_p01_") as td:
            root = Path(td)
            vault = _create_v5_vault(root / "vault")
            out_root = root / "empty_out"

            # 1. Chạy thật ngay từ thư mục trống (KHÔNG dry-run trước)
            res = self.mod.run_batch_pipeline(
                vault_dir=vault,
                out_root=out_root,
                episodes=["tap_01"],
                backend="auto",
                dry_run=False,
                audio_mode="silent",
                nzm_exe=self.nzm_exe,
            )
            self.assertTrue(res["ok"], res)
            ep = res["results"][0]
            check_json = Path(ep["project_dir"]) / "cache" / "pipeline_check.json"
            self.assertTrue(check_json.is_file())
            chk_doc = json.loads(check_json.read_text(encoding="utf-8"))
            self.assertEqual(chk_doc["kind"], "nzm_check_result")
            self.assertTrue(chk_doc["ok"])

            final_mp4 = Path(ep["project_dir"]) / "renders" / "final.mp4"
            self.assertTrue(final_mp4.is_file())
            self.assertIn(b"ftyp", final_mp4.read_bytes()[:64])
            self.assertTrue(ep["media_verification"]["ok"], ep["media_verification"])
            self.assertTrue(ep["media_verification"]["probe"]["has_video"])

            fm, _ = sql2_bridge._parse_md_record(vault / "du-lieu" / "viec" / "tap_01.md")
            self.assertEqual(fm.get("trang_thai"), "xong")

            # 2. Legacy `ok\n` có hash trùng KHÔNG được skip bởi nzm_check
            q = pq.ProductionQueue(db_path=root / "q_bad.sqlite", auto_start=False)
            try:
                fake_chk = root / "fake_check.json"
                fake_chk.write_text("ok\n", encoding="utf-8")
                Path(str(fake_chk) + ".nzmhash").write_text("h_bad", encoding="utf-8")

                bad_tl = root / "bad_timeline.json"
                bad_tl.write_text('{"name": "broken", "scenes": []}', encoding="utf-8")
                bad_mp4 = root / "should_not_exist.mp4"

                job = q.submit(
                    "Broken timeline",
                    [
                        {"step_key": "prepare", "handler_kind": "noop"},
                        {
                            "step_key": "check",
                            "depends_on": ["prepare"],
                            "handler_kind": "nzm_check",
                            "max_retries": 0,
                            "input_hash": "h_bad",
                            "output_path": str(fake_chk),
                            "payload": {"timeline": str(bad_tl), "cwd": str(root)},
                        },
                        {
                            "step_key": "render",
                            "depends_on": ["check"],
                            "handler_kind": "nzm_cmd",
                            "output_path": str(bad_mp4),
                            "payload": {"args": ["run", str(bad_tl), "--json"], "cwd": str(root)},
                        },
                    ],
                )
                done = _wait_job_state(q, job["id"], {"error", "done"})
                self.assertEqual(done["status"], "error")
                steps = {s["step_key"]: s["status"] for s in done["steps"]}
                self.assertEqual(steps["check"], "error")
                self.assertEqual(steps["render"], "queued")
                self.assertFalse(bad_mp4.exists())
            finally:
                q.stop(timeout_s=3.0)

    def test_p0_2_dry_run_preserves_vault_then_auto_discover_live_and_empty_selection(self) -> None:
        if self.nzm_exe is None or not self.nzm_exe.is_file():
            self.skipTest("Thiếu dist\\nzm.exe")
        with tempfile.TemporaryDirectory(prefix="nzm_v5_p02_") as td:
            root = Path(td)
            vault = _create_v5_vault(root / "vault")
            out_root = root / "out"

            # 1. Dry-run tự quét: không đổi trang_thai kho nguồn, không tạo final.mp4
            dry = self.mod.run_batch_pipeline(
                vault_dir=vault,
                out_root=out_root,
                episodes=None,
                backend="auto",
                dry_run=True,
                nzm_exe=self.nzm_exe,
            )
            self.assertTrue(dry["ok"], dry)
            self.assertEqual(dry["episodes"], ["tap_01", "tap_02"])
            fm1, _ = sql2_bridge._parse_md_record(vault / "du-lieu" / "viec" / "tap_01.md")
            fm2, _ = sql2_bridge._parse_md_record(vault / "du-lieu" / "viec" / "tap_02.md")
            self.assertEqual(fm1.get("trang_thai"), "cần làm")
            self.assertEqual(fm2.get("trang_thai"), "đang làm")
            self.assertFalse((out_root / "tap_01.nzmproject" / "renders" / "final.mp4").exists())
            self.assertFalse((out_root / "tap_02.nzmproject" / "renders" / "final.mp4").exists())

            # 2. Tự quét live ngay sau dry-run: vẫn thấy ĐỦ cả 2 tập và xuất 2 MP4 thật
            live = self.mod.run_batch_pipeline(
                vault_dir=vault,
                out_root=out_root,
                episodes=None,
                backend="auto",
                dry_run=False,
                audio_mode="silent",
                nzm_exe=self.nzm_exe,
            )
            self.assertTrue(live["ok"], live)
            self.assertEqual(live["episodes"], ["tap_01", "tap_02"])
            self.assertEqual(live["completed"], ["tap_01", "tap_02"])
            for slug in ("tap_01", "tap_02"):
                self.assertTrue((out_root / f"{slug}.nzmproject" / "renders" / "final.mp4").is_file())
                fm, _ = sql2_bridge._parse_md_record(vault / "du-lieu" / "viec" / f"{slug}.md")
                self.assertEqual(fm.get("trang_thai"), "xong")

            # 3. Tự quét lần 3 khi không còn tập nào: báo rõ rỗng (ok=False nếu không --allow-empty)
            empty = self.mod.run_batch_pipeline(
                vault_dir=vault,
                out_root=out_root,
                episodes=None,
                backend="auto",
                dry_run=False,
                audio_mode="silent",
                nzm_exe=self.nzm_exe,
            )
            self.assertFalse(empty["ok"])
            self.assertEqual(empty["status"], "no_episodes")
            self.assertTrue(empty["empty_selection"])
            self.assertEqual(empty["episodes"], [])
            self.assertTrue(empty["warnings"])

    def test_p0_3_cross_session_cancel_same_process_and_two_processes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nzm_v5_p03_") as td:
            root = Path(td)
            db = root / "cancel.sqlite"
            started_1 = root / "started_1.flag"
            finished_1 = root / "finished_1.flag"

            # 1. Hai ProductionQueue A và B trong cùng 1 tiến trình
            qa = pq.ProductionQueue(db_path=db, auto_start=False)
            qb = pq.ProductionQueue(db_path=db, auto_start=False)
            try:
                child_script = (
                    "import time, pathlib; "
                    f"pathlib.Path(r'{started_1}').write_text('1', encoding='utf-8'); "
                    "time.sleep(1.5); "
                    f"pathlib.Path(r'{finished_1}').write_text('1', encoding='utf-8')"
                )
                job = qa.submit(
                    "Same-proc cross-session cancel",
                    [{
                        "step_key": "wait_step",
                        "handler_kind": "python_tool",
                        "max_retries": 0,
                        "payload": {"script": str(root / "child_noop.py"), "args": []},
                    }],
                )
                # Dùng script thật thay cho child_noop.py
                qa.cancel_job(job["id"])
                (root / "child_1.py").write_text(child_script, encoding="utf-8")
                job1 = qa.submit(
                    "Long child 1",
                    [{
                        "step_key": "s1",
                        "handler_kind": "python_tool",
                        "max_retries": 0,
                        "payload": {"script": str(root / "child_1.py"), "args": []},
                    }],
                )
                deadline = time.monotonic() + 5.0
                while not started_1.is_file() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(started_1.is_file(), "Child 1 không khởi chạy kịp")

                cancelled = qb.cancel_job(job1["id"], wait_confirm_s=5.0)
                self.assertIsNotNone(cancelled)
                self.assertEqual(cancelled["status"], "cancelled")
                time.sleep(1.8)
                self.assertFalse(finished_1.exists(), "Tiến trình con vẫn chạy tới finished sau khi B hủy!")
                final1 = qa.get_job(job1["id"])
                self.assertEqual(final1["status"], "cancelled")
                self.assertEqual(final1["steps"][0]["status"], "cancelled")
            finally:
                qb.stop(timeout_s=3.0)
                qa.stop(timeout_s=3.0)

            # 2. Hai tiến trình OS độc lập
            db2 = root / "cancel_2proc.sqlite"
            started_2 = root / "started_2.flag"
            finished_2 = root / "finished_2.flag"
            (root / "child_2.py").write_text(
                "import time, pathlib; "
                f"pathlib.Path(r'{started_2}').write_text('1', encoding='utf-8'); "
                "time.sleep(3.0); "
                f"pathlib.Path(r'{finished_2}').write_text('1', encoding='utf-8')",
                encoding="utf-8",
            )
            worker_runner = (
                "import sys, time; "
                f"sys.path.insert(0, r'{MANAGER_DIR}'); "
                f"sys.path.insert(0, r'{ROOT / 'shared_code'}'); "
                "from media_manager.queue import ProductionQueue; "
                f"q = ProductionQueue(db_path=r'{db2}', auto_start=True); "
                f"j = q.submit('Two-proc cancel', [{{'step_key':'s1','handler_kind':'python_tool','max_retries':0,'payload':{{'script':r'{root / 'child_2.py'}','args':[]}}}}]); "
                "print(j['id'], flush=True); "
                "time.sleep(5.0); "
                "q.stop(timeout_s=2.0)"
            )
            py = paths.find_zero_torch_python()
            assert py is not None
            proc = subprocess.Popen(
                [str(py), "-c", worker_runner],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_NO_WINDOW,
            )
            qb2 = pq.ProductionQueue(db_path=db2, auto_start=False)
            try:
                assert proc.stdout is not None
                jid2 = proc.stdout.readline().strip()
                self.assertTrue(jid2)
                deadline = time.monotonic() + 8.0
                while not started_2.is_file() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(started_2.is_file(), "Worker tiến trình 1 không tạo started_2 kịp")

                res2 = qb2.cancel_job(jid2, wait_confirm_s=5.0)
                self.assertIsNotNone(res2)
                self.assertEqual(res2["status"], "cancelled")
                time.sleep(2.2)
                self.assertFalse(finished_2.exists(), "Child ở tiến trình độc lập vẫn ghi finished sau hủy!")
                check2 = qb2.get_job(jid2)
                self.assertEqual(check2["status"], "cancelled")
                self.assertEqual(check2["steps"][0]["status"], "cancelled")
            finally:
                qb2.stop(timeout_s=3.0)
                try:
                    proc.wait(timeout=6.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3.0)
                for st in (proc.stdout, proc.stderr):
                    if st is not None:
                        try:
                            st.close()
                        except Exception:
                            pass

    def test_p1_script_resync_updates_unedited_preserves_studio_edits_and_verifies_srt(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nzm_v5_p1_") as td:
            root = Path(td)
            vault = _create_v5_vault(root / "vault")
            proj_dir = root / "tap_01.nzmproject"

            sql2_bridge.import_vault_to_project(vault, proj_dir, episode_slug="tap_01")
            proj = NzmProject.open(proj_dir)
            incremental.write_part_timelines(proj)
            incremental.write_final_srt(proj)

            # Chỉnh tay seg_1 trong Studio
            with mock.patch.object(studio, "PROJECTS_ROOT", root):
                studio.edit_segment(proj_dir, "seg_1", dst_text="Câu sửa tay trong Studio")

            # Đổi tap_01.md ở kho nguồn: sửa cả seg_0 (chưa sửa tay) và seg_1 (đã sửa tay)
            (vault / "du-lieu" / "viec" / "tap_01.md").write_text(
                "---\nten: Tập 01\ntrang_thai: cần làm\nuu_tien: 1\n---\n"
                "Mai: Xin chào Lan, hôm nay rất đẹp!\n"
                "Nam: Nội dung mới từ kho nguồn\n",
                encoding="utf-8",
            )

            res = sql2_bridge.import_vault_to_project(vault, proj_dir, episode_slug="tap_01")
            self.assertTrue(res["script_changed"])
            self.assertIn("seg_0", res["updated_segments"])
            self.assertTrue(res["has_conflicts"])
            self.assertEqual(res["conflicts"][0]["segment_id"], "seg_1")

            reloaded = NzmProject.open(proj_dir)
            self.assertEqual(reloaded.segments[0]["dst_text"], "Xin chào Lan, hôm nay rất đẹp!")
            self.assertEqual(reloaded.segments[1]["dst_text"], "Câu sửa tay trong Studio")

            # Ghi lại part timelines + final.srt và xác minh khớp 100%
            incremental.write_part_timelines(reloaded)
            incremental.write_final_srt(reloaded)
            sync_info = incremental.verify_subtitles_sync(reloaded)
            self.assertTrue(sync_info["ok"], sync_info)
            part_srt = (proj_dir / "subtitles" / "part_scene_0.srt").read_text(encoding="utf-8")
            self.assertIn("Xin chào Lan", part_srt)
            self.assertIn("Câu sửa tay trong Studio", part_srt)

    def test_voiced_and_silent_audio_verification(self) -> None:
        if self.nzm_exe is None or not self.nzm_exe.is_file():
            self.skipTest("Thiếu dist\\nzm.exe")
        with tempfile.TemporaryDirectory(prefix="nzm_v5_audio_") as td:
            root = Path(td)
            vault = _create_v5_vault(root / "vault")
            out_root = root / "out"

            # 1. Voiced thành công -> MP4 có cả video + audio stream
            res_ok = self.mod.run_batch_pipeline(
                vault_dir=vault,
                out_root=out_root,
                episodes=["tap_01"],
                backend="auto",
                dry_run=False,
                audio_mode="voiced",
                voice_synth_fn=_synth_test_wav,
                nzm_exe=self.nzm_exe,
            )
            self.assertTrue(res_ok["ok"], res_ok)
            mv = res_ok["results"][0]["media_verification"]
            self.assertTrue(mv["ok"], mv)
            self.assertEqual(mv["effective_audio_mode"], "voiced")
            self.assertTrue(mv["probe"]["has_video"])
            self.assertTrue(mv["probe"]["has_audio"])
            self.assertGreater(mv["probe"]["audio_duration_s"], 0.0)

            # 2. Voiced thất bại khi không sinh được âm thanh -> ok=False, không đánh dấu xong
            def _broken_synth(_seg: dict, _out: Path) -> None:
                raise RuntimeError("TTS mock failure")

            res_fail = self.mod.run_batch_pipeline(
                vault_dir=vault,
                out_root=out_root,
                episodes=["tap_02"],
                backend="auto",
                dry_run=False,
                audio_mode="voiced",
                voice_synth_fn=_broken_synth,
                nzm_exe=self.nzm_exe,
            )
            self.assertFalse(res_fail["ok"])
            fm2, _ = sql2_bridge._parse_md_record(vault / "du-lieu" / "viec" / "tap_02.md")
            self.assertNotEqual(fm2.get("trang_thai"), "xong")

    def test_flake_regressions_auth_403_and_concurrent_apps(self) -> None:
        # 1. 20 POST không xác thực liên tiếp -> luôn trả 403 sạch, không WinError 10053
        srv = server.make_server(port=0)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            url = f"http://127.0.0.1:{port}/api/studio/project/create-demo"
            payload = json.dumps({"project_dir": "D:/invalid/test.nzmproject"}).encode("utf-8")
            for _ in range(20):
                req = urllib.request.Request(
                    url,
                    data=payload,
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=5)
                try:
                    self.assertEqual(ctx.exception.code, 403)
                finally:
                    ctx.exception.close()
        finally:
            srv.shutdown()
            srv.server_close()

        # 2. 3 lần concurrent_apps liên tiếp -> luôn đạt 9/9 segments, 0 lock leftover, 0 tmp leak
        import stress_suite  # type: ignore

        for idx in range(3):
            report = stress_suite.run_suite(scenario="concurrent_apps", mode="quick")
            self.assertTrue(report["ok"], f"Lần {idx + 1} concurrent_apps lỗi: {report}")
            sc = report["scenarios"][0]
            self.assertEqual(sc["details"]["return_codes"], [0, 0, 0])
            self.assertEqual(sc["details"]["actual_segments"], 9)
            self.assertFalse(sc["details"]["lock_leftover"])
            self.assertEqual(sc["details"]["leaked_tmp_files"], [])


if __name__ == "__main__":
    unittest.main()
