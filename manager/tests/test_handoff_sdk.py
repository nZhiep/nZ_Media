"""Kiểm thử SDK bàn giao dùng chung `shared_code/nz_media_sdk/handoff.py` và 3 wrapper."""
from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (
    ROOT / "shared_code",
    ROOT / "apps" / "nZ_CaptionVideo",
    ROOT / "apps" / "nZ_ComicVideoEditor",
    ROOT / "apps" / "nZ_vi_tts",
):
    sp = str(p)
    if sp not in sys.path:
        sys.path.insert(0, sp)

from nz_media_sdk import handoff as sdk_handoff  # noqa: E402


class TestSharedHandoffSdk(unittest.TestCase):
    def test_all_three_app_wrappers_reexport_same_sdk_functions(self):
        cap_hf = importlib.import_module("nzcap.handoff")
        com_hf = importlib.import_module("nzcomic.handoff")
        tts_hf = importlib.import_module("nz_handoff")
        for mod in (cap_hf, com_hf, tts_hf):
            self.assertIs(mod.launch_handoff, sdk_handoff.launch_handoff)
            self.assertIs(mod.read_handoff, sdk_handoff.read_handoff)
            self.assertIs(mod.write_handoff, sdk_handoff.write_handoff)
            self.assertIs(mod.parse_handoff_from_argv, sdk_handoff.parse_handoff_from_argv)
            self.assertIs(mod.locate_app, sdk_handoff.locate_app)

    def test_locate_app_finds_all_five_apps_in_nz_media(self):
        saved = {k: os.environ.get(k) for k in ("NZ_MEDIA_ROOT", "NZ_SYSTEM_ROOT")}
        os.environ["NZ_MEDIA_ROOT"] = str(ROOT)
        os.environ.pop("NZ_SYSTEM_ROOT", None)
        try:
            for app_id, folder in (
                ("vi_tts", "nZ_vi_tts"),
                ("comic_video_editor", "nZ_ComicVideoEditor"),
                ("caption_video", "nZ_CaptionVideo"),
                ("translate_video", "nZ_TranslateVideo"),
                ("video_downloader", "nZ_VideoDownloader"),
            ):
                app_dir, sys_root = sdk_handoff.locate_app(app_id)
                self.assertIsNotNone(app_dir, f"Không tìm thấy {app_id}")
                self.assertEqual(app_dir.name, folder)
                self.assertEqual(sys_root, ROOT.resolve())
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def test_write_read_old_and_new_handoff_with_vietnamese_and_spaces(self):
        saved = {k: os.environ.get(k) for k in ("NZ_MEDIA_ROOT", "NZ_SYSTEM_ROOT")}
        with tempfile.TemporaryDirectory() as td:
            os.environ["NZ_MEDIA_ROOT"] = td
            os.environ.pop("NZ_SYSTEM_ROOT", None)
            try:
                audio = r"D:\Thư mục mẫu\Tập 01 — Lồng tiếng.mp3"
                script = r"D:\Thư mục mẫu\Kịch bản Tiếng Việt.txt"
                hf_path = sdk_handoff.write_handoff(
                    "comic_video_editor",
                    {"audio_path": audio, "script_path": script, "title": "Truyện mẫu tập 1"},
                )
                self.assertTrue(hf_path.is_file())
                self.assertFalse(hf_path.with_suffix(".json.tmp").exists())
                parsed = sdk_handoff.parse_handoff_from_argv(["--handoff", str(hf_path)])
                self.assertEqual(parsed["target"], "comic_video_editor")
                self.assertEqual(parsed["audio_path"], audio)
                self.assertEqual(parsed["script_path"], script)
                self.assertEqual(parsed["title"], "Truyện mẫu tập 1")

                # Định dạng cũ có UTF-8 BOM + dấu tiếng Việt + khoảng trắng
                legacy_file = Path(td) / "legacy_handoff_có dấu.json"
                legacy_payload = {
                    "target": "caption_video",
                    "video_path": r"D:\Video có dấu\Bản dựng cuối cùng.mp4",
                    "note": "Từ bản nZ_System cũ",
                }
                legacy_file.write_text(
                    json.dumps(legacy_payload, ensure_ascii=False),
                    encoding="utf-8-sig",
                )
                read_legacy = sdk_handoff.read_handoff(legacy_file)
                self.assertEqual(read_legacy["video_path"], legacy_payload["video_path"])
                self.assertEqual(read_legacy["note"], legacy_payload["note"])
            finally:
                for k, v in saved.items():
                    os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


if __name__ == "__main__":
    unittest.main()
