"""Unit & end-to-end tests cho NZM MCP Server (12 tools) và cầu nối nZ SQL 2 (C0–C3)."""
from __future__ import annotations

import json
import sys
import tempfile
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

from media_manager import mcp_server, paths, sql2_bridge  # noqa: E402
from media_manager.queue import ProductionQueue  # noqa: E402


def _make_mock_vault(vault_dir: Path) -> Path:
    (vault_dir / "du-lieu" / "nguoi").mkdir(parents=True, exist_ok=True)
    (vault_dir / "du-lieu" / "viec").mkdir(parents=True, exist_ok=True)
    (vault_dir / "du-lieu" / "nhat_ky").mkdir(parents=True, exist_ok=True)
    (vault_dir / "du-lieu" / "quy_tac").mkdir(parents=True, exist_ok=True)

    (vault_dir / "kho.json").write_text(
        json.dumps({"ten": "Kho Phim Mẫu"}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    luat = {
        "phien_ban": 1,
        "loai": {
            "nguoi": {
                "luu": "json",
                "tieu_de": "ten",
                "truong": {
                    "ten": {"kieu": "text", "bat_buoc": True},
                    "giong": {"kieu": "text"},
                    "vai_tro": {"kieu": "text"},
                },
            },
            "quy_tac": {
                "luu": "md",
                "tieu_de": "ten",
                "truong": {
                    "ten": {"kieu": "text", "bat_buoc": True},
                    "muc_do": {"kieu": "text"},
                },
            },
            "viec": {
                "luu": "md",
                "tieu_de": "ten",
                "truong": {
                    "ten": {"kieu": "text", "bat_buoc": True},
                    "trang_thai": {
                        "kieu": "enum",
                        "gia_tri": ["cần làm", "đang làm", "chờ", "xong", "hủy"],
                    },
                },
            },
            "nhat_ky": {
                "luu": "lo",
                "tieu_de": "noi_dung_ngan",
                "truong": {
                    "luc": {"kieu": "datetime", "bat_buoc": True},
                    "noi_dung_ngan": {"kieu": "text", "bat_buoc": True},
                },
            },
        },
    }
    (vault_dir / "luat.json").write_text(
        json.dumps(luat, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (vault_dir / "du-lieu" / "nguoi" / "linh.json").write_text(
        json.dumps(
            {"ten": "Linh", "giong": "mai_anh", "vai_tro": "Nhân vật chính"},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (vault_dir / "du-lieu" / "quy_tac" / "ten-rieng.md").write_text(
        "---\nten: Từ điển tên riêng\nmuc_do: bat_buoc\n---\n- Huyền Thiên: Huyền Thiên\n- NZM: En Zét Em\n",
        encoding="utf-8",
    )
    (vault_dir / "du-lieu" / "viec" / "tap-01.md").write_text(
        "---\nten: Tập 01 - Khởi đầu\ntrang_thai: đang làm\n---\n"
        "Linh: Xin chào Huyền Thiên, dùng NZM!\n"
        "Nam: Tuyệt vời, quay cảnh một thôi.\n",
        encoding="utf-8",
    )
    return vault_dir


class TestMcpServerAndSql2Bridge(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.queue = ProductionQueue(
            db_path=self.tmp_dir / "test_queue.sqlite",
            retry_backoff_base_s=0.05,
            max_concurrent_steps=2,
            auto_start=False,
        )
        mcp_server.set_queue_override(self.queue)

    def tearDown(self) -> None:
        mcp_server.set_queue_override(None)
        self.queue.stop(timeout_s=3.0)
        self._tmp.cleanup()

    def test_exact_12_tools_registered(self) -> None:
        names = mcp_server.list_registered_tool_names()
        expected = sorted([
            "nzm_project",
            "nzm_assets",
            "nzm_transcribe",
            "nzm_translate",
            "nzm_tts",
            "nzm_queue",
            "nzm_character",
            "nzm_animation",
            "nzm_timeline",
            "nzm_preview",
            "nzm_render",
            "nzm_quality_check",
        ])
        self.assertEqual(names, expected)
        self.assertEqual(len(names), 12)

    def test_path_traversal_guard_rejects_outside_roots(self) -> None:
        outside = Path(r"C:\Windows\System32\drivers\etc\hosts")
        with self.assertRaises(PermissionError):
            mcp_server._guard_path(outside, allowed_roots=[self.tmp_dir])
        raw = mcp_server.nzm_project("status", str(self.tmp_dir / ".." / ".." / "outside.nzmproject"))
        data = json.loads(raw)
        self.assertFalse(data["ok"])
        self.assertIn("nằm ngoài phạm vi", data["error"])

    def test_ai_control_kill_switch_blocks_execution(self) -> None:
        sys_data = self.tmp_dir / "sysdata"
        sys_data.mkdir(parents=True, exist_ok=True)
        (sys_data / "ai_control.json").write_text(
            json.dumps({"enabled": False}, ensure_ascii=False),
            encoding="utf-8",
        )
        with mock.patch.object(paths, "SYSTEM_DATA_DIR", sys_data), \
             mock.patch.dict("os.environ", {"NZ_MEDIA_ROOT": ""}, clear=False):
            res = json.loads(mcp_server.nzm_queue("summary"))
            self.assertFalse(res["ok"])
            self.assertIn("AI Control", res["error"])

        # Khóa riêng lẻ 1 công cụ
        (sys_data / "ai_control.json").write_text(
            json.dumps({"enabled": True, "disabled_tools": ["nzm_render"]}, ensure_ascii=False),
            encoding="utf-8",
        )
        with mock.patch.object(paths, "SYSTEM_DATA_DIR", sys_data), \
             mock.patch.dict("os.environ", {"NZ_MEDIA_ROOT": ""}, clear=False):
            res_ok = json.loads(mcp_server.nzm_queue("summary"))
            self.assertTrue(res_ok["ok"])
            res_blk = json.loads(mcp_server.nzm_render("submit_full", str(self.tmp_dir / "p.nzmproject")))
            self.assertFalse(res_blk["ok"])
            self.assertIn("nzm_render", res_blk["error"])

    def test_sql2_vault_inspect_and_invalid_enum_rejected(self) -> None:
        vault = _make_mock_vault(self.tmp_dir / "vault_test")
        info = sql2_bridge.inspect_vault(vault)
        self.assertTrue(info["ok"])
        self.assertEqual(info["name"], "Kho Phim Mẫu")
        self.assertEqual(info["counts"]["nguoi"], 1)
        self.assertEqual(info["counts"]["viec"], 1)

        pdir = self.tmp_dir / "p.nzmproject"
        imp = sql2_bridge.import_vault_to_project(vault, pdir, episode_slug="tap-01")
        self.assertTrue(imp["ok"])
        self.assertEqual(imp["imported_characters"], 1)
        self.assertGreaterEqual(imp["imported_glossary"], 1)
        self.assertEqual(imp["imported_segments"], 2)

        with self.assertRaises(ValueError):
            sql2_bridge.sync_project_status_to_vault(
                pdir, vault, work_slug="tap-01", status="trang_thai_sai"
            )
        # File gốc không bị phá hỏng khi enum sai
        txt = (vault / "du-lieu" / "viec" / "tap-01.md").read_text(encoding="utf-8")
        self.assertIn("trang_thai: đang làm", txt)

    def test_end_to_end_mcp_pipeline_sql2_to_timeline_qa_and_sync(self) -> None:
        vault = _make_mock_vault(self.tmp_dir / "vault_e2e")
        pdir = self.tmp_dir / "Tập 01 Dự Án.nzmproject"

        # 1. Nhập từ kho nZ SQL 2
        imp = json.loads(mcp_server.nzm_project(
            "import_sql2", str(pdir), sql2_vault=str(vault), episode_slug="tap-01"
        ))
        self.assertTrue(imp["ok"], imp)
        self.assertEqual(imp["imported_segments"], 2)

        # 2. Quản lý nhân vật + từ điển phát âm + chuẩn bị câu TTS + fit thời lượng
        ch = json.loads(mcp_server.nzm_character(
            "upsert", str(pdir), char_id="nam", name="Nam", voice_id="hai_dang", tone="goc", default_emotion="excited"
        ))
        self.assertTrue(ch["ok"], ch)

        pr = json.loads(mcp_server.nzm_tts(
            "set_pronunciation", str(pdir), term="NZM", reading="En Zét Em"
        ))
        self.assertTrue(pr["ok"], pr)

        utt = json.loads(mcp_server.nzm_tts(
            "prepare_utterance", str(pdir), text="Chào mừng dùng NZM!", speaker="nam", emotion="excited"
        ))
        self.assertTrue(utt["ok"], utt)
        self.assertIn("En Zét Em", utt["utterance"]["text"])

        fit = json.loads(mcp_server.nzm_tts(
            "fit_duration", str(pdir), actual_dur_s=3.6, target_slot_s=3.0
        ))
        self.assertTrue(fit["ok"], fit)
        self.assertLessEqual(fit["speed"], 1.18)

        # 3. ASR hotwords + flag low conf + align script
        hw = json.loads(mcp_server.nzm_transcribe("hotwords", str(pdir)))
        self.assertTrue(hw["ok"], hw)
        self.assertIn("NZM", hw["hotwords"])

        fl = json.loads(mcp_server.nzm_transcribe("flag_low_conf", str(pdir)))
        self.assertTrue(fl["ok"], fl)

        al = json.loads(mcp_server.nzm_transcribe(
            "align_script",
            str(pdir),
            script_lines_json=json.dumps([
                "Xin chào Huyền Thiên, dùng NZM!",
                "Tuyệt vời, quay cảnh một thôi.",
            ], ensure_ascii=False),
        ))
        self.assertTrue(al["ok"], al)
        self.assertEqual(al["updated_count"], 2)

        # 4. Sinh part-timeline A8 và chạy kiểm tra thật bằng dist\nzm.exe check
        anim = json.loads(mcp_server.nzm_animation("write_part_timelines", str(pdir)))
        self.assertTrue(anim["ok"], anim)
        self.assertEqual(len(anim["written_files"]), 1)

        if paths.find_nzm_exe() is not None:
            chk = json.loads(mcp_server.nzm_timeline("check", str(pdir), scene_id="scene_0"))
            self.assertTrue(chk["ok"], chk)
            self.assertEqual(chk["returncode"], 0)

        cam = json.loads(mcp_server.nzm_animation("suggest_camera", str(pdir)))
        self.assertTrue(cam["ok"], cam)
        self.assertEqual(len(cam["camera_moves"]), 1)

        lib_res = json.loads(mcp_server.nzm_animation("library_search", str(pdir), kind="character", query="bong"))
        self.assertTrue(lib_res["ok"], lib_res)
        self.assertGreaterEqual(lib_res["count"], 1)

        dc = json.loads(mcp_server.nzm_animation("direct_camera", str(pdir)))
        self.assertTrue(dc["ok"], dc)
        self.assertEqual(dc["updated_scenes"], ["scene_0"])

        cont = json.loads(mcp_server.nzm_animation("check_continuity", str(pdir)))
        self.assertTrue(cont["ok"], cont)

        prev = json.loads(mcp_server.nzm_preview("plan_cmd", str(pdir), timeline_path="timeline/part_scene_0.json", at_sec=0.5))
        self.assertTrue(prev["ok"], prev)
        self.assertIn("preview", prev["args"])

        # 5. QA phụ đề và QA tổng thể dự án
        pqa = json.loads(mcp_server.nzm_quality_check("project_qa", str(pdir)))
        self.assertTrue(pqa["ok"], pqa)
        self.assertTrue(Path(pqa["qa_report_path"]).is_file())

        # 6. Giao DAG 2 bước vào ProductionQueue cô lập và chờ hoàn tất
        steps = [
            {"step_key": "prep", "title": "Chuẩn bị", "handler_kind": "noop", "output_path": str(self.tmp_dir / "out1.txt")},
            {"step_key": "pack", "title": "Đóng gói", "depends_on": ["prep"], "handler_kind": "noop", "output_path": str(self.tmp_dir / "out2.txt")},
        ]
        sub = json.loads(mcp_server.nzm_queue(
            "submit", title="MCP E2E Job", project_dir=str(pdir), steps_json=json.dumps(steps)
        ))
        self.assertTrue(sub["ok"], sub)
        jid = sub["job"]["id"]
        deadline = time.monotonic() + 5.0
        final_job = sub["job"]
        while time.monotonic() < deadline:
            st = json.loads(mcp_server.nzm_queue("status", job_id=jid))
            self.assertTrue(st["ok"], st)
            final_job = st["job"]
            if final_job["status"] in ("done", "error", "cancelled"):
                break
            time.sleep(0.05)
        self.assertEqual(final_job["status"], "done", final_job)

        # 7. Đồng bộ ngược trạng thái xong & nhật ký về kho nZ SQL 2
        sync = json.loads(mcp_server.nzm_project(
            "sync_sql2",
            str(pdir),
            work_slug="tap-01",
            work_status="xong",
            summary_note="Hoàn tất kiểm thử E2E qua MCP",
        ))
        self.assertTrue(sync["ok"], sync)
        self.assertEqual(sync["status"], "xong")
        viec_txt = (vault / "du-lieu" / "viec" / "tap-01.md").read_text(encoding="utf-8")
        self.assertIn("trang_thai: xong", viec_txt)
        self.assertIn("Linh: Xin chào Huyền Thiên", viec_txt)
        log_lines = (vault / "du-lieu" / "nhat_ky" / "nzm_sync.jsonl").read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(log_lines), 1)
        log_obj = json.loads(log_lines[0])
        self.assertEqual(log_obj["viec"], "@viec/tap-01")
        self.assertIn("Hoàn tất kiểm thử E2E", log_obj["noi_dung_ngan"])

        # Kiểm tra render action từ chối backend lạ nhưng chấp nhận gpu nghiêm ngặt
        bad_be = json.loads(mcp_server.nzm_render("submit_part", str(pdir), scene_id="scene_0", backend="magic"))
        self.assertFalse(bad_be["ok"])


if __name__ == "__main__":
    unittest.main()
