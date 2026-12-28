"""Test luồng dựng nzm của nZ TranslateVideo.

Chạy (từ thư mục nZ_TranslateVideo):
    python -m unittest tests.test_nzm_render -v

Các test chạy nzm thật tự bỏ qua nếu chưa cài nzm (`nz runtime install nz-media`).
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nztv import media, nzm_render, proc, render, stems  # noqa: E402
from nztv.project import Cover, Project, Segment  # noqa: E402

HAVE_NZM = nzm_render.available()
try:
    FF = media.find_ffmpeg()
except Exception:
    FF = None


def sh(*args: str) -> None:
    r = subprocess.run([FF, "-y", "-v", "error", *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


class CanUseTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(nzm_render, "available", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.p = Project(video="clip.mp4", duration=4.0, width=640, height=360, fps=30.0, has_audio=True)
        self.probe = {"video_codec": "h264", "rotation": 0}

    def test_ok_when_no_covers_and_h264_mp4(self):
        self.assertEqual(
            nzm_render.can_use(self.p, "out.mp4", encoder="auto", probe_info=self.probe),
            (True, ""),
        )
        self.assertEqual(
            nzm_render.can_use(self.p, "out.mp4", encoder="h264_nvenc", probe_info=self.probe),
            (True, ""),
        )
        # Có vùng che/xóa chữ vẫn chạy được thẳng trên GPU nzm qua `erase_regions`
        p_cov = Project(video="clip.mp4", duration=4.0, width=640, height=360, fps=30.0,
                        covers=[Cover(1, 20, 200, 200, 40, mode="erase")])
        self.assertEqual(
            nzm_render.can_use(p_cov, "out.mp4", encoder="auto", probe_info=self.probe),
            (True, ""),
        )
        # Hỗ trợ HEVC/H.265 và xem thử đoạn ngắn preview_start
        self.assertEqual(
            nzm_render.can_use(self.p, "out.mp4", preview_start=1.0, probe_info={"video_codec": "hevc", "rotation": 0}),
            (True, ""),
        )

    def test_unsupported_cases_return_clear_reasons(self):
        # Đầu ra không phải mp4
        ok, why = nzm_render.can_use(self.p, "out.mkv", probe_info=self.probe)
        self.assertFalse(ok)
        self.assertIn(".mkv", why)

        # Bộ mã hóa không phải auto/h264_nvenc
        ok, why = nzm_render.can_use(self.p, "out.mp4", encoder="libx264", probe_info=self.probe)
        self.assertFalse(ok)
        self.assertIn("libx264", why)

        # Codec nguồn không phải h264/hevc
        ok, why = nzm_render.can_use(self.p, "out.mp4", probe_info={"video_codec": "vp9", "rotation": 0})
        self.assertFalse(ok)
        self.assertIn("vp9", why)

        # Video có cờ xoay
        ok, why = nzm_render.can_use(self.p, "out.mp4", probe_info={"video_codec": "h264", "rotation": 90})
        self.assertFalse(ok)
        self.assertIn("xoay", why)

        # Chưa cài nzm
        with mock.patch.object(nzm_render, "available", return_value=False):
            ok, why = nzm_render.can_use(self.p, "out.mp4", probe_info=self.probe)
            self.assertFalse(ok)
            self.assertIn("nz-media", why)


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.p = Project(video=str(self.tmp / "in.mp4"), duration=5.0, width=1280, height=720, fps=29.97003)

    def test_audio_pipeline_modes(self):
        v = self.tmp / "voice.wav"
        b = self.tmp / "orig.wav"
        for mode, expect_duck, expect_gain in (("duck", -16.0, 0.0), ("low", 0.0, -16.5), ("music", -10.0, 0.0)):
            tl, _ = nzm_render.build_timeline(
                self.p, self.tmp / "s.srt", self.tmp / "o.mp4",
                voice_wav=v, bgm_wav=b, keep_original=mode,
            )
            self.assertEqual(tl["video"]["fps"], 29.97)
            step = tl["audio"]["pipeline"][0]
            self.assertEqual(step["op"], "audio_bgm_ducking")
            self.assertEqual(step["duck_db"], expect_duck)
            self.assertEqual(step["bgm_gain_db"], expect_gain)

        tl_none, _ = nzm_render.build_timeline(self.p, None, self.tmp / "o.mp4", voice_wav=v, keep_original="none")
        self.assertNotIn("captions", tl_none)
        self.assertNotIn("pipeline", tl_none["audio"])

    def test_parse_probe_extracts_codec_and_rotation(self):
        sample_stderr = (
            "  Duration: 00:00:04.00, start: 0.000000\n"
            "  Stream #0:0[0x1](und): Video: h264 (High) (avc1), yuv420p, 1080x1920, 30 fps\n"
            "    Side data:\n"
            "      displaymatrix: rotation of -90.00 degrees\n"
            "  Stream #0:1[0x2](und): Audio: aac (LC), 48000 Hz, stereo\n"
        )
        info = media.parse_probe(sample_stderr)
        self.assertEqual(info["video_codec"], "h264")
        self.assertEqual(info["rotation"], 270)
        self.assertEqual((info["width"], info["height"]), (1080, 1920))


class EnginePrefTests(unittest.TestCase):
    def test_pref_roundtrip_env_and_missing_nzm(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(nzm_render, "_data_dir", return_value=Path(d)), \
             mock.patch.dict("os.environ", {}, clear=False):
            os.environ.pop(nzm_render.ENV_ENGINE, None)
            with mock.patch.object(nzm_render, "available", return_value=True):
                self.assertEqual(nzm_render.load_engine_pref(), "nzm")
                nzm_render.save_engine_pref("classic")
                self.assertEqual(nzm_render.load_engine_pref(), "classic")
                os.environ[nzm_render.ENV_ENGINE] = "nzm"
                self.assertEqual(nzm_render.load_engine_pref(), "nzm")
                os.environ.pop(nzm_render.ENV_ENGINE)
            with mock.patch.object(nzm_render, "available", return_value=False):
                self.assertEqual(nzm_render.load_engine_pref(), "classic")


@unittest.skipUnless(HAVE_NZM and FF, "cần cả nzm và ffmpeg")
class RealNzmTests(unittest.TestCase):
    def setUp(self):
        proc.reset()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        self.video = d / "clip.mp4"
        sh(
            "-f", "lavfi", "-i", "color=c=0x00aa00:s=320x240:d=4:r=25",
            "-f", "lavfi", "-i", "sine=frequency=300:duration=4:sample_rate=48000",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(self.video),
        )
        self.mp3 = d / "voice.mp3"
        sh("-f", "lavfi", "-i", "sine=frequency=880:duration=1.5:sample_rate=48000", str(self.mp3))
        self.p = Project.load_or_create(self.video)
        self.p.segments = [Segment(1, 0.5, 2.5, zh="你好", vi="Xin chào các bạn", audio="voice.mp3", tts_dur=1.5)]
        (self.p.dir / "voice.mp3").write_bytes(self.mp3.read_bytes())
        self.p.covers = []

    def test_full_render_duck_low_none_and_music_keep_exact_duration(self):
        music = Path(self._tmp.name) / "music_stub.wav"
        sh("-f", "lavfi", "-i", "sine=frequency=440:duration=4:sample_rate=48000", "-ac", "2", str(music))
        real_extract = stems.extract_music
        stems.extract_music = lambda project, **kw: music
        self.addCleanup(setattr, stems, "extract_music", real_extract)

        for keep in ("duck", "low", "none", "music"):
            logs: list[str] = []
            out = Path(self._tmp.name) / f"out_{keep}.mp4"
            render.render(self.p, out=out, keep_original=keep, engine="nzm", log=logs.append)
            self.assertTrue(out.is_file() and out.stat().st_size > 0)
            self.assertTrue(any("nzm" in m.lower() for m in logs), logs)
            info = media.probe(out)
            self.assertTrue(info["has_video"] and info["has_audio"])
            # Phải cắt đúng 4.0s (không bị kéo thành 5.0s do mix_voice_track đệm +1s!)
            self.assertAlmostEqual(info["duration"], 4.0, delta=0.35, msg=f"keep={keep} lệch thời lượng")
            self.assertEqual((info["width"], info["height"]), (320, 240))

    def test_subtitle_visible_during_cue_and_absent_outside(self):
        out = Path(self._tmp.name) / "sub_nzm.mp4"
        render.render(self.p, out=out, with_voice=False, engine="nzm")
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("không có Pillow để kiểm pixel")

        def white_pixels(t: float) -> int:
            png = Path(self._tmp.name) / f"nzm_{t}.png"
            sh("-ss", str(t), "-i", str(out), "-frames:v", "1", str(png))
            im = Image.open(png).convert("RGB")
            return sum(1 for px in im.getdata() if px[0] > 200 and px[1] > 200 and px[2] > 200)

        self.assertGreater(white_pixels(1.5), 20, "phải có phụ đề trắng lúc 1.5s")
        self.assertEqual(white_pixels(3.5), 0, "lúc 3.5s không được còn phụ đề")

    def test_nzm_erases_covers_on_gpu_and_falls_back_on_error(self):
        from PIL import Image

        # 1) Vùng che thủ công kiểu solid (#ff0000 trong 1..3s) chạy thẳng trên GPU nzm
        self.p.covers = [Cover(1, 40, 160, 200, 40, 1.0, 3.0, "solid", "#ff0000", note="thủ công")]
        logs: list[str] = []
        out = Path(self._tmp.name) / "nzm_cover.mp4"
        render.render(self.p, out=out, with_voice=False, engine="nzm", sub_position="bottom", log=logs.append)
        self.assertTrue(out.is_file() and out.stat().st_size > 0)
        self.assertTrue(any("nzm" in m.lower() for m in logs), logs)

        def px_at(t: float) -> tuple[int, int, int]:
            png = Path(self._tmp.name) / f"cov_{t}.png"
            sh("-ss", str(t), "-i", str(out), "-frames:v", "1", str(png))
            return Image.open(png).convert("RGB").getpixel((120, 180))

        r_in, g_in, _ = px_at(2.0)
        self.assertGreater(r_in, 200, f"lúc 2.0s vùng che phải đỏ, nhận {(r_in, g_in)}")
        self.assertLess(g_in, 60)
        r_out, g_out, _ = px_at(3.5)
        self.assertLess(r_out, 60)
        self.assertGreater(g_out, 120)

        # 2) nzm lỗi giữa chừng -> tự lùi sang FFmpeg
        self.p.covers = []
        logs.clear()
        out2 = Path(self._tmp.name) / "fb_err.mp4"
        with mock.patch.object(nzm_render, "render", side_effect=RuntimeError("boom")):
            render.render(self.p, out=out2, with_voice=False, engine="nzm", log=logs.append)
        self.assertTrue(out2.is_file())
        self.assertTrue(any("boom" in m for m in logs))

    def test_cancel_stops_nzm_and_removes_partial_file(self):
        long_vid = Path(self._tmp.name) / "long.mp4"
        sh("-f", "lavfi", "-i", "color=c=0x004488:s=640x360:d=15:r=30", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(long_vid))
        p = Project.load_or_create(long_vid)
        out = Path(self._tmp.name) / "cancelled.mp4"
        proc.reset()
        threading.Timer(0.25, proc.cancel).start()
        t0 = time.perf_counter()
        with self.assertRaises(proc.Cancelled):
            nzm_render.render(p, out)
        proc.reset()
        self.assertLess(time.perf_counter() - t0, 8.0)
        self.assertFalse(out.exists())

    def test_preview_slice_renders_short_clip(self):
        out = Path(self._tmp.name) / "prev.mp4"
        render.render(self.p, out=out, with_voice=False, with_covers=False, preview_start=1.0, preview_len=1.5, engine="nzm")
        self.assertTrue(out.is_file() and out.stat().st_size > 0)
        info = media.probe(out)
        self.assertAlmostEqual(float(info["duration"]), 1.5, delta=0.35)


if __name__ == "__main__":
    unittest.main()
