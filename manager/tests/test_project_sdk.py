"""Kiểm thử SDK gói dự án thống nhất `shared_code/nz_media_sdk/project.py` & cờ `--project`."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (
    ROOT / "shared_code",
    ROOT / "apps" / "nZ_CaptionVideo",
    ROOT / "apps" / "nZ_ComicVideoEditor",
    ROOT / "apps" / "nZ_TranslateVideo",
):
    sp = str(p)
    if sp not in sys.path:
        sys.path.insert(0, sp)

from nz_media_sdk import handoff  # noqa: E402
from nz_media_sdk.project import (  # noqa: E402
    PROJECT_SUBDIRS,
    SCHEMA_VERSION,
    NzmProject,
    _is_pid_alive,
    compute_hash,
)
from nzcap.project import Segment as CapSegment  # noqa: E402
from nzcap.project import Transcript, Word  # noqa: E402
from nzcomic.project import ClipSegment, ComicProject  # noqa: E402
from nztv.project import Cover, Project as NztvProject, Segment as NztvSegment  # noqa: E402

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _make_clean_two_scene_project(project_dir: Path) -> NzmProject:
    proj = NzmProject.create(
        project_dir,
        name="Dự án kiểm thử",
        settings={"fps": 30, "width": 1920, "height": 1080, "language_src": "zh", "language_dst": "vi"},
        sql2_vault=r"D:\nZ_Media\kho_nZ_SQL\mau",
    )
    proj.segments = [
        {
            "id": "seg_1",
            "start": 0.0,
            "end": 2.5,
            "speaker": "mai_anh",
            "src_text": "你好",
            "dst_text": "Xin chào",
            "voice_file": "voices/seg_1.wav",
            "viseme_file": "cache/seg_1.viseme.json",
            "scene_id": "scene_1",
            "hashes": {},
        },
        {
            "id": "seg_2",
            "start": 2.5,
            "end": 5.0,
            "speaker": "ngoc_huyen",
            "src_text": "再见",
            "dst_text": "Tạm biệt",
            "voice_file": "voices/seg_2.wav",
            "viseme_file": "cache/seg_2.viseme.json",
            "scene_id": "scene_2",
            "hashes": {},
        },
    ]
    proj.scenes = [
        {
            "id": "scene_1",
            "segment_ids": ["seg_1"],
            "part_timeline": {"fps": 30},
            "render_part_path": "renders/scene_1.mp4",
            "hashes": {},
        },
        {
            "id": "scene_2",
            "segment_ids": ["seg_2"],
            "part_timeline": {"fps": 30},
            "render_part_path": "renders/scene_2.mp4",
            "hashes": {},
        },
    ]
    proj.artifacts["vocals_wav"] = "assets/audio/vocals.wav"
    proj.artifacts["bgm_wav"] = "assets/audio/bgm_v1.wav"
    proj.artifacts["final_mp4"] = "renders/final.mp4"
    proj.mark_step_clean("text")
    proj.mark_step_clean("voice")
    proj.mark_step_clean("viseme")
    proj.mark_step_clean("render_part")
    proj.mark_step_clean("audio_mix")
    proj.mark_step_clean("final_mp4")
    return proj


class TestNzmProjectSdk(unittest.TestCase):
    def test_create_open_atomic_save_with_vietnamese_and_spaces(self):
        with tempfile.TemporaryDirectory(prefix="nzm_proj_") as td:
            pdir = Path(td) / "Tập 01 — Lồng tiếng Việt" / "Dự án mẫu.nzmproject"
            proj = NzmProject.create(pdir, name="Tập 01 — Tiếng Việt", sql2_vault="vault_01")
            for sub in PROJECT_SUBDIRS:
                self.assertTrue((pdir / sub).is_dir(), f"Thiếu thư mục chuẩn: {sub}")

            self.assertEqual(proj.schema_version, SCHEMA_VERSION)
            self.assertTrue((pdir / "project.json").is_file())
            self.assertFalse((pdir / "project.json.tmp").exists())

            proj.glossary["chao"] = "Chào bạn"
            proj.save(snapshot_history=True)
            hist_files = list((pdir / "history").glob("project_*.json"))
            self.assertEqual(len(hist_files), 1)
            self.assertFalse((pdir / "project.json.tmp").exists())

            reopened = NzmProject.open(pdir)
            self.assertEqual(reopened.project_id, proj.project_id)
            self.assertEqual(reopened.name, "Tập 01 — Tiếng Việt")
            self.assertEqual(reopened.sql2_vault, "vault_01")
            self.assertEqual(reopened.glossary["chao"], "Chào bạn")
            self.assertEqual(reopened.settings["width"], 1920)
            self.assertEqual(reopened.settings["height"], 1080)
            self.assertEqual(reopened.settings["fps"], 30)

    def test_lock_contention_live_pid_raises_timeout(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td) / "contention.nzmproject"
            proj = NzmProject.create(pdir, name="Lock Test")
            # Ghi lockfile giả mang PID đang sống (chính tiến trình test)
            proj.lock_file.write_text(
                json.dumps({"pid": os.getpid(), "created_at": "2026-01-01T00:00:00Z"}),
                encoding="utf-8",
            )
            with self.assertRaises(TimeoutError):
                with proj.lock(timeout_s=0.15):
                    self.fail("Không được phép lấy khóa khi PID sống đang giữ!")
            # Dọn lock giả để kiểm tra instance khác cũng lấy được sau khi thả
            proj.lock_file.unlink()
            with proj.lock(timeout_s=1.0) as lpath:
                self.assertTrue(lpath.is_file())
                with proj.lock(timeout_s=0.1):
                    # Re-entrant trên cùng instance OK
                    pass
            self.assertFalse(proj.lock_file.exists())

    def test_stale_lock_dead_pid_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td) / "stale.nzmproject"
            proj = NzmProject.create(pdir, name="Stale Lock")
            # Spawn một subprocess giữ lock rồi kill đột ngột để tạo dead PID thật
            proc = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
            )
            dead_pid = proc.pid
            proc.kill()
            proc.wait(timeout=5)
            self.assertFalse(_is_pid_alive(dead_pid))

            proj.lock_file.write_text(
                json.dumps({"pid": dead_pid, "created_at": "2026-01-01T00:00:00Z"}),
                encoding="utf-8",
            )
            with proj.lock(timeout_s=1.0):
                info = json.loads(proj.lock_file.read_text(encoding="utf-8"))
                self.assertEqual(info["pid"], os.getpid())
            self.assertFalse(proj.lock_file.exists())

    def test_compute_hash_deterministic_and_unicode_normalized(self):
        h1 = compute_hash("Tiếng Việt")
        h2 = compute_hash("Tie\u0302\u0301ng Vie\u0323\u0302t")  # NFD
        self.assertEqual(h1, h2)
        self.assertEqual(compute_hash({"b": 2, "a": 1}), compute_hash({"a": 1, "b": 2}))

    def test_dirty_graph_single_segment_update_text(self):
        with tempfile.TemporaryDirectory() as td:
            proj = _make_clean_two_scene_project(Path(td) / "dirty.nzmproject")
            self.assertTrue(proj.dirty_report()["is_clean"])

            # 1. Chỉ sửa dst_text của seg_1
            proj.update_segment_text("seg_1", dst_text="Xin chào các bạn")
            rep = proj.dirty_report()
            self.assertFalse(rep["is_clean"])
            self.assertEqual(set(rep["dirty_segments"].keys()), {"seg_1"})
            self.assertIn("voice", rep["dirty_segments"]["seg_1"])
            self.assertIn("viseme", rep["dirty_segments"]["seg_1"])
            self.assertNotIn("dst_text", rep["dirty_segments"]["seg_1"])
            self.assertEqual(rep["dirty_scenes"], ["scene_1"])
            self.assertFalse(rep["dirty_audio_mix"])
            self.assertTrue(rep["dirty_final_mp4"])

            # Dọn lại sạch
            proj.mark_step_clean("voice", segment_id="seg_1")
            proj.mark_step_clean("viseme", segment_id="seg_1")
            proj.mark_step_clean("render_part", scene_id="scene_1")
            proj.mark_step_clean("final_mp4")
            self.assertTrue(proj.dirty_report()["is_clean"])

            # 2. Sửa src_text của seg_2 -> phải làm bẩn thêm dst_text của seg_2
            proj.update_segment_text("seg_2", src_text="晚安")
            rep2 = proj.dirty_report()
            self.assertEqual(set(rep2["dirty_segments"].keys()), {"seg_2"})
            self.assertIn("dst_text", rep2["dirty_segments"]["seg_2"])
            self.assertIn("voice", rep2["dirty_segments"]["seg_2"])
            self.assertIn("viseme", rep2["dirty_segments"]["seg_2"])
            self.assertEqual(rep2["dirty_scenes"], ["scene_2"])
            self.assertTrue(rep2["dirty_final_mp4"])

    def test_dirty_graph_bgm_update_only_invalidates_mix_and_final(self):
        with tempfile.TemporaryDirectory() as td:
            proj = _make_clean_two_scene_project(Path(td) / "bgm.nzmproject")
            self.assertTrue(proj.dirty_report()["is_clean"])

            proj.update_bgm("assets/audio/bgm_v2.wav")
            rep = proj.dirty_report()
            self.assertFalse(rep["is_clean"])
            self.assertEqual(rep["dirty_segments"], {})
            self.assertEqual(rep["dirty_scenes"], [])
            self.assertTrue(rep["dirty_audio_mix"])
            self.assertTrue(rep["dirty_final_mp4"])

            proj.mark_step_clean("audio_mix")
            proj.mark_step_clean("final_mp4")
            self.assertTrue(proj.dirty_report()["is_clean"])

    def test_nzcap_roundtrip_adapter(self):
        with tempfile.TemporaryDirectory() as td:
            in_path = Path(td) / "sample.nzcap.json"
            out_path = Path(td) / "exported.nzcap.json"
            orig = Transcript(
                video=r"D:\Video có dấu\bài 1.mp4",
                video_size=123456,
                video_mtime=1700000000.0,
                duration=12.5,
                language="vi",
                model="small-q5",
                device="cpu",
                segments=[
                    CapSegment(
                        start=0.0,
                        end=3.2,
                        text="Xin chào thế giới",
                        words=[Word(start=0.0, end=0.5, text="Xin")],
                        kind="speech",
                    )
                ],
                classified=True,
                ui={"font": "Arial"},
            )
            orig.save(in_path)

            proj = NzmProject.import_nzcap(in_path)
            self.assertEqual(proj.artifacts["source_video"], orig.video)
            self.assertEqual(len(proj.segments), 1)
            self.assertEqual(proj.segments[0]["src_text"], "Xin chào thế giới")

            proj.export_nzcap(out_path)
            reloaded = Transcript.load(out_path)
            self.assertEqual(reloaded.video, orig.video)
            self.assertEqual(reloaded.language, "vi")
            self.assertEqual(reloaded.classified, True)
            self.assertEqual(reloaded.ui, {"font": "Arial"})
            self.assertEqual(reloaded.segments[0].text, "Xin chào thế giới")
            self.assertEqual(reloaded.segments[0].words[0].text, "Xin")

    def test_nzcomic_roundtrip_adapter(self):
        with tempfile.TemporaryDirectory() as td:
            in_path = Path(td) / "comic.nzcomic.json"
            out_path = Path(td) / "exported.nzcomic.json"
            orig = ComicProject(
                title="Truyện tranh Tập 1",
                image_dir=r"D:\Ảnh\tap1",
                audio_path=r"D:\Audio\tap1.wav",
                audio_duration=10.0,
                clips=[
                    ClipSegment(
                        index=0,
                        image_path=r"D:\Ảnh\tap1\001.png",
                        start_sec=0.0,
                        end_sec=4.5,
                        ocr_text="Chữ OCR",
                        matched_text="Lời thoại khớp",
                        transition="fade",
                        locked=True,
                        ai_reason="Intro",
                    ),
                    ClipSegment(
                        index=1,
                        image_path=r"D:\Ảnh\tap1\002.png",
                        start_sec=4.5,
                        end_sec=10.0,
                        ocr_text="Cảnh hai",
                        matched_text="Nội dung cảnh hai",
                    ),
                ],
            )
            orig.save_json(in_path)

            proj = NzmProject.import_nzcomic(in_path)
            self.assertEqual(proj.name, "Truyện tranh Tập 1")
            self.assertEqual(len(proj.segments), 2)
            self.assertEqual(len(proj.scenes), 2)

            proj.export_nzcomic(out_path)
            reloaded = ComicProject.load_json(out_path)
            self.assertEqual(reloaded.title, orig.title)
            self.assertEqual(reloaded.audio_path, orig.audio_path)
            self.assertEqual(len(reloaded.clips), 2)
            self.assertEqual(reloaded.clips[0].matched_text, "Lời thoại khớp")
            self.assertTrue(reloaded.clips[0].locked)
            self.assertEqual(reloaded.clips[0].ai_reason, "Intro")

    def test_nztv_roundtrip_adapter(self):
        with tempfile.TemporaryDirectory() as td:
            video = Path(td) / "tap_01.mp4"
            orig = NztvProject(
                video=str(video),
                duration=20.0,
                width=1280,
                height=720,
                fps=25.0,
                segments=[
                    NztvSegment(id=1, start=0.0, end=3.0, zh="你好世界", vi="Xin chào thế giới", audio="voices/1.wav", locked=True),
                ],
                covers=[Cover(id=1, x=10, y=20, w=200, h=60, mode="blur", note="phụ đề Trung")],
                settings={"cover_expand": 12},
            )
            orig.save()

            # Nhập từ thư mục .nztv/
            proj_from_dir = NzmProject.import_nztv(orig.dir)
            self.assertEqual(proj_from_dir.settings["language_src"], "zh")
            self.assertEqual(proj_from_dir.settings["language_dst"], "vi")
            self.assertEqual(proj_from_dir.segments[0]["src_text"], "你好世界")
            self.assertEqual(proj_from_dir.segments[0]["dst_text"], "Xin chào thế giới")

            # Xuất ra thư mục .nztv/ mới rồi đọc bằng NztvProject.load
            out_video = Path(td) / "tap_01_out.mp4"
            out_dir = out_video.with_name(out_video.stem + ".nztv")
            proj_from_dir.export_nztv(out_dir)
            reloaded = NztvProject.load(out_video)
            self.assertEqual(reloaded.width, 1280)
            self.assertEqual(reloaded.height, 720)
            self.assertEqual(reloaded.segments[0].zh, "你好世界")
            self.assertEqual(reloaded.segments[0].vi, "Xin chào thế giới")
            self.assertTrue(reloaded.segments[0].locked)
            self.assertEqual(reloaded.covers[0].mode, "blur")
            self.assertEqual(reloaded.settings["cover_expand"], 12)

    def test_handoff_parse_project_flag(self):
        path = r"D:\Dự án mẫu\Tập 01.nzmproject"
        parsed = handoff.parse_handoff_from_argv(["--project", path, "--video", "demo.mp4"])
        self.assertEqual(parsed["project_path"], path)
        self.assertEqual(parsed["video_path"], "demo.mp4")


if __name__ == "__main__":
    unittest.main()
