"""Kiểm thử `nz_media_sdk.incremental` và 5 cầu nối `nzm_project_bridge.py`."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (
    ROOT / "shared_code",
    ROOT / "apps" / "nZ_VideoDownloader",
    ROOT / "apps" / "nZ_CaptionVideo",
    ROOT / "apps" / "nZ_TranslateVideo",
    ROOT / "apps" / "nZ_ComicVideoEditor",
    ROOT / "apps" / "nZ_vi_tts",
):
    sp = str(p)
    if sp not in sys.path:
        sys.path.insert(0, sp)

from nz_media_sdk.incremental import (  # noqa: E402
    build_part_timeline,
    plan_incremental_rebuild,
    write_part_timelines,
)
from nz_media_sdk.project import NzmProject  # noqa: E402
from nzcap import nzm_project_bridge as nzcap_bridge  # noqa: E402
from nzcomic import nzm_project_bridge as nzcomic_bridge  # noqa: E402
from nzdl import nzm_project_bridge as nzdl_bridge  # noqa: E402
from nztv import nzm_project_bridge as nztv_bridge  # noqa: E402
import nzm_project_bridge as vitts_bridge  # noqa: E402

NZM_EXE = ROOT / "dist" / "nzm.exe"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _write_silent_wav(path: Path, duration_s: float = 0.25, sample_rate: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    nframes = max(1, int(sample_rate * duration_s))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * nframes)


def _make_three_scene_six_segment_project(project_dir: Path) -> NzmProject:
    proj = NzmProject.create(
        project_dir,
        name="Tập 01 — Kiểm thử gia tăng",
        settings={
            "fps": 30,
            "width": 1280,
            "height": 720,
            "language_src": "zh",
            "language_dst": "vi",
        },
    )
    proj.segments = [
        {
            "id": "seg_1",
            "start": 0.0,
            "end": 2.0,
            "speaker": "mai_anh",
            "src_text": "第一句",
            "dst_text": "Câu một cảnh một",
            "voice_file": "voices/seg_1.wav",
            "viseme_file": "cache/seg_1.viseme.json",
            "scene_id": "scene_1",
            "hashes": {},
        },
        {
            "id": "seg_2",
            "start": 2.0,
            "end": 4.0,
            "speaker": "mai_anh",
            "src_text": "第二句",
            "dst_text": "Câu hai cảnh một",
            "voice_file": "voices/seg_2.wav",
            "viseme_file": "cache/seg_2.viseme.json",
            "scene_id": "scene_1",
            "hashes": {},
        },
        {
            "id": "seg_3",
            "start": 4.0,
            "end": 6.5,
            "speaker": "ngoc_huyen",
            "src_text": "第三句",
            "dst_text": "Câu một cảnh hai",
            "voice_file": "voices/seg_3.wav",
            "viseme_file": "cache/seg_3.viseme.json",
            "scene_id": "scene_2",
            "hashes": {},
        },
        {
            "id": "seg_4",
            "start": 6.5,
            "end": 9.0,
            "speaker": "ngoc_huyen",
            "src_text": "第四句",
            "dst_text": "Câu hai cảnh hai",
            "voice_file": "voices/seg_4.wav",
            "viseme_file": "cache/seg_4.viseme.json",
            "scene_id": "scene_2",
            "hashes": {},
        },
        {
            "id": "seg_5",
            "start": 9.0,
            "end": 11.5,
            "speaker": "thien_minh",
            "src_text": "第五句",
            "dst_text": "Câu một cảnh ba",
            "voice_file": "voices/seg_5.wav",
            "viseme_file": "cache/seg_5.viseme.json",
            "scene_id": "scene_3",
            "hashes": {},
        },
        {
            "id": "seg_6",
            "start": 11.5,
            "end": 14.0,
            "speaker": "thien_minh",
            "src_text": "第六句",
            "dst_text": "Câu hai cảnh ba",
            "voice_file": "voices/seg_6.wav",
            "viseme_file": "cache/seg_6.viseme.json",
            "scene_id": "scene_3",
            "hashes": {},
        },
    ]
    proj.scenes = [
        {
            "id": "scene_1",
            "segment_ids": ["seg_1", "seg_2"],
            "part_timeline": {},
            "render_part_path": "renders/part_scene_1.mp4",
            "hashes": {},
        },
        {
            "id": "scene_2",
            "segment_ids": ["seg_3", "seg_4"],
            "part_timeline": {},
            "render_part_path": "renders/part_scene_2.mp4",
            "hashes": {},
        },
        {
            "id": "scene_3",
            "segment_ids": ["seg_5", "seg_6"],
            "part_timeline": {},
            "render_part_path": "renders/part_scene_3.mp4",
            "hashes": {},
        },
    ]
    proj.artifacts["vocals_wav"] = "assets/audio/vocals.wav"
    proj.artifacts["bgm_wav"] = "assets/audio/bgm.wav"
    proj.artifacts["final_mp4"] = "renders/final.mp4"
    proj.mark_step_clean("text")
    proj.mark_step_clean("voice")
    proj.mark_step_clean("viseme")
    proj.mark_step_clean("render_part")
    proj.mark_step_clean("audio_mix")
    proj.mark_step_clean("final_mp4")
    proj.save()
    return proj


class TestIncrementalAndBridges(unittest.TestCase):
    def test_plan_incremental_rebuild_single_segment_edit(self):
        with tempfile.TemporaryDirectory(prefix="nzm_inc_") as td:
            pdir = Path(td) / "Dự án gia tăng 3 cảnh.nzmproject"
            proj = _make_three_scene_six_segment_project(pdir)

            clean_plan = plan_incremental_rebuild(proj)
            self.assertEqual(clean_plan["tts_segments"], [])
            self.assertEqual(clean_plan["viseme_segments"], [])
            self.assertEqual(clean_plan["rebuild_scenes"], [])
            self.assertEqual(clean_plan["reuse_scenes"], ["scene_1", "scene_2", "scene_3"])
            self.assertFalse(clean_plan["rebuild_audio_mix"])
            self.assertFalse(clean_plan["rebuild_final_mp4"])
            self.assertAlmostEqual(clean_plan["saved_scenes_ratio"], 1.0)

            proj.update_segment_text("seg_4", dst_text="Câu hai cảnh hai (đã chỉnh sửa)")
            proj.save()

            plan = plan_incremental_rebuild(proj)
            self.assertEqual(plan["tts_segments"], ["seg_4"])
            self.assertEqual(plan["viseme_segments"], ["seg_4"])
            self.assertEqual(plan["rebuild_scenes"], ["scene_2"])
            self.assertEqual(plan["reuse_scenes"], ["scene_1", "scene_3"])
            self.assertFalse(plan["rebuild_audio_mix"])
            self.assertTrue(plan["rebuild_final_mp4"])
            self.assertAlmostEqual(plan["saved_scenes_ratio"], 2 / 3)

    def test_write_part_timelines_passes_nzm_check(self):
        self.assertTrue(NZM_EXE.is_file(), f"Thiếu {NZM_EXE}")
        with tempfile.TemporaryDirectory(prefix="nzm_part_") as td:
            pdir = Path(td) / "Tập 02 — Kiểm tra part" / "Dự án.nzmproject"
            proj = _make_three_scene_six_segment_project(pdir)

            # Kiểm tra build_part_timeline trả dict hợp lệ cho cảnh có mốc bắt đầu != 0
            tl_scene2 = build_part_timeline(proj, "scene_2")
            self.assertEqual(tl_scene2["video"]["width"], 1280)
            self.assertEqual(tl_scene2["video"]["height"], 720)
            self.assertEqual(tl_scene2["scenes"][0]["duration"], 5.0)
            self.assertIn("captions", tl_scene2)

            written = write_part_timelines(proj)
            self.assertEqual(len(written), 3)

            reopened = NzmProject.open(pdir)
            for idx, part_path in enumerate(written, 1):
                self.assertTrue(part_path.is_file())
                self.assertEqual(
                    reopened.scenes[idx - 1]["part_timeline"],
                    f"timeline/part_scene_{idx}.json",
                )
                proc = subprocess.run(
                    [str(NZM_EXE), "check", str(part_path)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=_NO_WINDOW,
                )
                self.assertEqual(
                    proc.returncode,
                    0,
                    f"nzm check thất bại cho {part_path}:\nstdout={proc.stdout}\nstderr={proc.stderr}",
                )

            # Kiểm tra phụ đề cảnh 2 đã được quy đổi về [0, 5.0]
            srt_text = (pdir / "subtitles" / "part_scene_2.srt").read_text(encoding="utf-8")
            self.assertIn("00:00:00,000 --> 00:00:02,500", srt_text)
            self.assertIn("00:00:02,500 --> 00:00:05,000", srt_text)

    def test_end_to_end_five_app_pipeline_vietnamese_path(self):
        with tempfile.TemporaryDirectory(prefix="nzm_e2e_") as td:
            base = Path(td) / "Thư mục thử nghiệm — Có dấu"
            base.mkdir(parents=True, exist_ok=True)
            pdir = base / "Tập 01 — Lồng tiếng Việt.nzmproject"

            # 1) nZ_VideoDownloader: đăng ký video tải về
            src_video = base / "nguồn video mẫu.mp4"
            src_video.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42")
            proj_file = nzdl_bridge.register_download(
                pdir,
                src_video,
                title="Tập 01 — Hành trình mới",
                copy_into_assets=True,
            )
            self.assertTrue(proj_file.is_file())
            p1 = NzmProject.open(pdir)
            self.assertEqual(p1.name, "Tập 01 — Hành trình mới")
            self.assertEqual(p1.artifacts["source_video"], f"assets/videos/{src_video.name}")
            self.assertTrue((pdir / "assets" / "videos" / src_video.name).is_file())

            # 2) nZ_CaptionVideo: đồng bộ transcript & xuất SRT
            nzcap_json = base / "phụ đề.nzcap.json"
            nzcap_payload = {
                "video": str(src_video),
                "video_size": src_video.stat().st_size,
                "video_mtime": src_video.stat().st_mtime,
                "duration": 5.0,
                "language": "zh",
                "model": "small-q5",
                "device": "cpu",
                "audio_index": 0,
                "segments": [
                    {
                        "start": 0.0,
                        "end": 2.5,
                        "text": "你好世界",
                        "words": [{"start": 0.0, "end": 1.0, "text": "你好", "prob": 0.99, "kind": "speech"}],
                        "kind": "speech",
                    },
                    {
                        "start": 2.5,
                        "end": 5.0,
                        "text": "欢迎回来",
                        "words": [{"start": 2.5, "end": 3.5, "text": "欢迎", "prob": 0.98, "kind": "speech"}],
                        "kind": "speech",
                    },
                ],
                "classified": True,
                "separated": False,
                "music_ratio": 0.0,
                "captions": None,
                "ui": {"font": "Arial"},
                "version": 1,
            }
            nzcap_json.write_text(json.dumps(nzcap_payload, ensure_ascii=False, indent=2), encoding="utf-8")

            nzcap_bridge.sync_from_nzcap(pdir, nzcap_json)
            srt_src = nzcap_bridge.write_srt(pdir)
            self.assertTrue(srt_src.is_file())
            self.assertIn("你好世界", srt_src.read_text(encoding="utf-8"))

            out_nzcap = base / "xuat_lai.nzcap.json"
            nzcap_bridge.export_to_nzcap(pdir, out_nzcap)
            self.assertEqual(len(json.loads(out_nzcap.read_text(encoding="utf-8"))["segments"]), 2)

            # 3) nZ_TranslateVideo: đồng bộ bản dịch + covers + glossary
            nztv_dir = base / "bản dịch.nztv"
            nztv_dir.mkdir(parents=True, exist_ok=True)
            nztv_payload = {
                "video": str(src_video),
                "duration": 5.0,
                "width": 1280,
                "height": 720,
                "fps": 30.0,
                "has_audio": True,
                "segments": [
                    {"id": 1, "start": 0.0, "end": 2.5, "zh": "你好世界", "vi": "Xin chào thế giới"},
                    {"id": 2, "start": 2.5, "end": 5.0, "zh": "欢迎回来", "vi": "Chào mừng trở lại"},
                ],
                "covers": [
                    {"id": 1, "x": 100, "y": 580, "w": 1080, "h": 110, "mode": "blur", "note": "Che sub gốc"},
                ],
                "glossary": {"世界": "thế giới", "欢迎": "chào mừng"},
                "settings": {"cover_pad_before": 0.1},
                "version": 1,
            }
            (nztv_dir / "project.json").write_text(
                json.dumps(nztv_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            nztv_bridge.sync_from_nztv(pdir, nztv_dir)
            p3 = NzmProject.open(pdir)
            # Ghép tại chỗ theo mốc thời gian, không nhân đôi segment
            self.assertEqual(len(p3.segments), 2)
            self.assertEqual(p3.segments[0]["dst_text"], "Xin chào thế giới")
            self.assertEqual(p3.glossary["世界"], "thế giới")
            self.assertEqual(len(p3.metadata["nztv"]["covers"]), 1)

            srt_vi = nzcap_bridge.write_srt(pdir, use_dst=True)
            self.assertIn("Xin chào thế giới", srt_vi.read_text(encoding="utf-8"))

            out_nztv = base / "xuat_lai.nztv"
            nztv_bridge.export_to_nztv(pdir, out_nztv)
            exported_nztv = json.loads((out_nztv / "project.json").read_text(encoding="utf-8"))
            self.assertEqual(len(exported_nztv["covers"]), 1)
            self.assertEqual(exported_nztv["glossary"]["欢迎"], "chào mừng")
            self.assertTrue((out_nztv / "glossary.json").is_file())

            # 4) nZ_vi_tts: lần 1 tổng hợp CHỈ segment bẩn, lần 2 bỏ qua tất cả
            pending_before = vitts_bridge.pending_tts_segments(pdir)
            self.assertEqual(len(pending_before), 2)

            calls: list[str] = []

            def _fake_synth(seg: dict, out_wav: Path) -> None:
                calls.append(seg["id"])
                _write_silent_wav(out_wav, duration_s=0.2)

            res1 = vitts_bridge.synthesize_dirty_segments(pdir, synth_fn=_fake_synth)
            self.assertEqual(res1["count"], 2)
            self.assertEqual(len(calls), 2)
            for rel in res1["files"]:
                self.assertTrue((pdir / rel).is_file())

            res2 = vitts_bridge.synthesize_dirty_segments(pdir, synth_fn=_fake_synth)
            self.assertEqual(res2["count"], 0)
            self.assertEqual(res2["synthesized"], [])
            self.assertEqual(len(res2["skipped"]), 2)
            self.assertEqual(len(calls), 2)

            # Sửa 1 câu → lần 3 chỉ tổng hợp đúng 1 câu đó
            p4 = NzmProject.open(pdir)
            target_id = p4.segments[1]["id"]
            p4.update_segment_text(target_id, dst_text="Chào mừng bạn quay lại nhé")
            p4.save()
            res3 = vitts_bridge.synthesize_dirty_segments(pdir, synth_fn=_fake_synth)
            self.assertEqual(res3["synthesized"], [target_id])
            self.assertEqual(len(calls), 3)

            # 5) nZ_ComicVideoEditor: đồng bộ clips + scenes và xuất ngược an toàn
            img_0 = base / "trang_01.png"
            img_1 = base / "trang_02.png"
            img_0.write_bytes(b"\x89PNG\r\n\x1a\n")
            img_1.write_bytes(b"\x89PNG\r\n\x1a\n")
            nzcomic_json = base / "truyện.nzcomic.json"
            comic_payload = {
                "title": "Truyện tranh tập 01",
                "image_dir": str(base),
                "audio_path": str(pdir / "voices" / f"seg_{p4.segments[0]['id']}.wav"),
                "script_path": "",
                "audio_duration": 5.0,
                "output_dir": str(base),
                "output_basename": "tap_01",
                "video": {"preset_id": "yt_1080p", "width": 1280, "height": 720, "fps": 30},
                "transitions": {"transition_type": "fade", "duration_sec": 0.5},
                "sync": {"sync_mode": "ai_whisper"},
                "outputs": {"export_video": True},
                "clips": [
                    {
                        "index": 0,
                        "image_path": str(img_0),
                        "start_sec": 0.0,
                        "end_sec": 2.5,
                        "ocr_text": "你好世界",
                        "matched_text": "Xin chào thế giới",
                        "transition": "fade",
                    },
                    {
                        "index": 1,
                        "image_path": str(img_1),
                        "start_sec": 2.5,
                        "end_sec": 5.0,
                        "ocr_text": "欢迎回来",
                        "matched_text": "Chào mừng bạn quay lại nhé",
                        "transition": "slide_left",
                    },
                ],
            }
            nzcomic_json.write_text(json.dumps(comic_payload, ensure_ascii=False, indent=2), encoding="utf-8")

            nzcomic_bridge.sync_from_nzcomic(pdir, nzcomic_json)
            p5 = NzmProject.open(pdir)
            scene_ids = [sc["id"] for sc in p5.scenes]
            self.assertIn("scene_0", scene_ids)
            self.assertIn("scene_1", scene_ids)

            # Ngay cả sau khi write_part_timelines đổi part_timeline thành chuỗi POSIX, export_to_nzcomic vẫn chạy tốt
            write_part_timelines(p5)
            out_nzcomic = base / "xuat_lai.nzcomic.json"
            nzcomic_bridge.export_to_nzcomic(pdir, out_nzcomic)
            exported_comic = json.loads(out_nzcomic.read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(exported_comic["clips"]), 2)
            self.assertEqual(exported_comic["clips"][0]["image_path"], str(img_0))


if __name__ == "__main__":
    unittest.main()
