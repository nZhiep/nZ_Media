"""Test luồng dựng nzm của nZ_CaptionVideo.

Chạy (từ thư mục nZ_CaptionVideo):
    .venv\\Scripts\\python.exe -m unittest tests.test_nzm_render -v

Các test chạy nzm thật tự bỏ qua nếu chưa cài nzm (`nz runtime install nz-media`).
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nzcap import media, nzm_render, render  # noqa: E402
from nzcap.project import Word  # noqa: E402
from nzcap.segmenter import Caption, SegmentOptions  # noqa: E402
from nzcap.style import PRESETS, Style  # noqa: E402

HAVE_NZM = nzm_render.available()


def sample_captions() -> list[Caption]:
    return [
        Caption(
            start=0.2,
            end=1.8,
            lines=[[
                Word(0.2, 0.7, "Xin"),
                Word(0.7, 1.2, "chào"),
                Word(1.2, 1.7, "Việt Nam"),
            ]],
        ),
        Caption(
            start=2.0,
            end=3.6,
            lines=[[
                Word(2.0, 2.6, "Phụ đề"),
                Word(2.6, 3.5, "karaoke"),
            ]],
        ),
    ]


def fake_info(
    path: str = "in.mp4",
    *,
    width: int = 1280,
    height: int = 720,
    fps: float = 30.0,
    duration: float = 4.0,
    video_codec: str = "h264",
    rotation: int = 0,
    has_audio: bool = True,
) -> media.MediaInfo:
    audio = [media.AudioStream(0, "aac", 2, 48000)] if has_audio else []
    return media.MediaInfo(
        path=path,
        duration=duration,
        width=width,
        height=height,
        fps=fps,
        video_codec=video_codec,
        pix_fmt="yuv420p",
        rotation=rotation,
        audio=audio,
    )


def make_test_mp4(path: Path, *, width: int = 640, height: int = 360, duration: float = 4.0, with_audio: bool = True) -> None:
    """Tạo video MP4 H.264 (+ AAC 48kHz) thật bằng ffmpeg để test đầu-cuối."""
    args = [
        "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=30:duration={duration}",
    ]
    if with_audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration}"]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if with_audio:
        args += ["-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000"]
    args.append(str(path))
    media.run_ffmpeg(args, duration=duration)


class CanUseTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(nzm_render, "available", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.enc = render.EncodeOptions(encoder="auto", quality=19, youtube_compat=True, engine="nzm")
        self.info = fake_info()
        self.style = Style()

    def test_ok_for_supported_modes(self):
        for mode in ("line", "karaoke", "single"):
            ok, why = nzm_render.can_use("in.mp4", self.info, "out.mp4", self.enc, mode, self.style)
            self.assertEqual((ok, why), (True, ""), mode)

    def test_unsupported_options_return_clear_reasons(self):
        cases = [
            ("out.mkv", self.info, self.enc, "line", self.style, None, ".mkv"),
            ("out.mp4", self.info, render.EncodeOptions(encoder="hevc_nvenc", engine="nzm"), "line", self.style, None, "hevc"),
            ("out.mp4", self.info, render.EncodeOptions(youtube_compat=False, engine="nzm"), "line", self.style, None, "copy"),
            ("out.mp4", self.info, self.enc, "word", self.style, None, "word"),
            ("out.mp4", self.info, self.enc, "char", self.style, None, "char"),
            ("out.mp4", fake_info(video_codec="hevc"), self.enc, "line", self.style, None, "hevc"),
            ("out.mp4", fake_info(rotation=90), self.enc, "line", self.style, None, "xoay"),
            ("out.mp4", fake_info(width=641, height=360), self.enc, "line", self.style, None, "641x360"),
            ("out.mp4", self.info, self.enc, "line", Style(align=1), None, "căn"),
            ("out.mp4", self.info, self.enc, "line", Style(pos_x=20.0, pos_y=80.0), None, "lệch tâm"),
        ]
        for out, inf, enc, mode, st, fdir, needle in cases:
            ok, why = nzm_render.can_use("in.mp4", inf, out, enc, mode, st, fonts_dir=fdir)
            self.assertFalse(ok, f"cần từ chối: {needle}")
            self.assertIn(needle, why.lower())

    def test_fonts_dir_and_missing_nzm_are_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            ok, why = nzm_render.can_use("in.mp4", self.info, "out.mp4", self.enc, "line", self.style, fonts_dir=d)
            self.assertFalse(ok)
            self.assertIn("fonts-dir", why)
        with mock.patch.object(nzm_render, "available", return_value=False):
            ok, why = nzm_render.can_use("in.mp4", self.info, "out.mp4", self.enc, "line", self.style)
            self.assertFalse(ok)
            self.assertIn("nz-media", why)


class TimelineAndSrtTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_single_mode_srt_emits_one_word_per_cue(self):
        srt = self.tmp / "single.srt"
        nzm_render.write_nzm_srt(sample_captions(), srt, Style(uppercase=True), mode="single", linger=0.4)
        text = srt.read_text(encoding="utf-8")
        self.assertIn("XIN", text)
        self.assertIn("CHÀO", text)
        self.assertIn("VIỆT NAM", text)
        self.assertIn("KARAOKE", text)
        # 5 từ tổng cộng -> 5 cue
        self.assertIn("\n5\n", text)

    def test_build_timeline_maps_presets_and_portrait_safe(self):
        enc = render.EncodeOptions(quality=19, engine="nzm")
        srt = self.tmp / "sub.srt"
        srt.write_text("1\n00:00:00,200 --> 00:00:01,800\nXin chào\n", encoding="utf-8")

        tl, notes = nzm_render.build_timeline(
            self.tmp / "in.mp4",
            fake_info(width=1080, height=1920, fps=29.97003),
            srt,
            self.tmp / "out.mp4",
            PRESETS["tiktok"],
            "karaoke",
            enc,
            audio_wav=self.tmp / "audio.wav",
        )
        self.assertEqual(tl["video"]["fps"], 29.97)
        self.assertEqual(tl["captions"]["karaoke"], True)
        self.assertEqual(tl["captions"]["highlight"], "#FFE11A")
        self.assertIn("audio", tl)
        self.assertTrue(any("pop" in n for n in notes), "tiktok anim=pop phải có ghi chú")

        # Kiểm tra portrait_safe cho style classic (align=2) đẩy y <= 0.86
        tl_p, _ = nzm_render.build_timeline(
            self.tmp / "in.mp4",
            fake_info(width=1080, height=1920, fps=30.0),
            srt,
            self.tmp / "out.mp4",
            Style(portrait_safe=True, margin_v=50),
            "line",
            enc,
        )
        self.assertLessEqual(tl_p["captions"]["y"], 0.8601)
        self.assertNotIn("audio", tl_p)

    def test_bitrate_scales_with_resolution_and_quality(self):
        base = nzm_render._bitrate_kbps(1920, 1080, 30.0, 19)
        self.assertGreater(nzm_render._bitrate_kbps(3840, 2160, 30.0, 19), base * 3)
        self.assertGreater(nzm_render._bitrate_kbps(1920, 1080, 30.0, 15), base)
        self.assertLess(nzm_render._bitrate_kbps(1920, 1080, 30.0, 26), base)

    def test_box_lifts_nzm_y_and_ass_uses_unified_border_style(self):
        from nzcap.subtitles import AssBuilder

        enc = render.EncodeOptions(quality=19, engine="nzm")
        srt = self.tmp / "sub.srt"
        srt.write_text("1\n00:00:00,200 --> 00:00:01,800\nXin chào\n", encoding="utf-8")

        st_nobox = Style(size=54.0, outline=3.0, box=False, pos_x=50.0, pos_y=91.7)
        st_box = Style(size=54.0, outline=3.0, box=True, box_opacity=0.79, pos_x=50.0, pos_y=91.7)
        tl_nobox, _ = nzm_render.build_timeline(self.tmp / "in.mp4", fake_info(width=1920, height=1080), srt, self.tmp / "out.mp4", st_nobox, "karaoke", enc)
        tl_box, _ = nzm_render.build_timeline(self.tmp / "in.mp4", fake_info(width=1920, height=1080), srt, self.tmp / "out.mp4", st_box, "karaoke", enc)
        # Bật hộp nền phải nâng y lên tương ứng đệm đáy của backdrop để không tụt đè chữ phía dưới
        self.assertLess(tl_box["captions"]["y"], tl_nobox["captions"]["y"] - 0.01)

        # ASS chế độ karaoke/line có hộp nền dùng BorderStyle=4 (1 hộp thống nhất, không chồng sọc đen)
        hdr_kar = AssBuilder(st_box, 1920, 1080, mode="karaoke").header()
        self.assertIn(",4,3.0,10.0,2,", hdr_kar)
        # ASS chế độ word vẫn dùng BorderStyle=3 nhưng tắt bóng (shadow=0, BackColour trong suốt)
        hdr_word = AssBuilder(st_box, 1920, 1080, mode="word").header()
        self.assertIn(",&HFF000000,", hdr_word)
        self.assertIn(",3,10.0,0.0,2,", hdr_word)


class EnginePrefTests(unittest.TestCase):
    def test_pref_roundtrip_env_and_missing_nzm(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(nzm_render.paths, "data_dir", return_value=Path(d)), \
             mock.patch.dict("os.environ", {}, clear=False):
            os.environ.pop(nzm_render.ENV_ENGINE, None)
            with mock.patch.object(nzm_render, "available", return_value=True):
                self.assertEqual(nzm_render.load_engine_pref(), "classic")
                nzm_render.save_engine_pref("nzm")
                self.assertEqual(nzm_render.load_engine_pref(), "nzm")
                os.environ[nzm_render.ENV_ENGINE] = "classic"
                self.assertEqual(nzm_render.load_engine_pref(), "classic")
                os.environ.pop(nzm_render.ENV_ENGINE)
            with mock.patch.object(nzm_render, "available", return_value=False):
                self.assertEqual(nzm_render.load_engine_pref(), "classic")


@unittest.skipUnless(HAVE_NZM, "chưa cài nzm")
class RealNzmTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.src = self.tmp / "sample.mp4"
        make_test_mp4(self.src, width=640, height=360, duration=4.0, with_audio=True)

    def test_burn_with_nzm_line_karaoke_and_single_produce_valid_av_mp4(self):
        caps = sample_captions()
        ass_dummy = self.tmp / "dummy.ass"
        ass_dummy.write_text("", encoding="utf-8")
        for mode, st in (
            ("line", Style()),
            ("karaoke", PRESETS["karaoke"]),
            ("single", PRESETS["tiktok"]),
        ):
            out = self.tmp / f"out_{mode}.mp4"
            seen: list[float] = []
            enc = render.EncodeOptions(encoder="auto", quality=19, youtube_compat=True, engine="nzm")
            res_path, warn = render.burn(
                str(self.src),
                str(ass_dummy),
                str(out),
                enc,
                progress=lambda p: seen.append(p),
                captions=caps,
                style=st,
                mode=mode,
                seg=SegmentOptions(),
            )
            self.assertEqual(res_path, str(out))
            self.assertTrue(out.is_file() and out.stat().st_size > 0)
            self.assertIn("nzm", warn.lower())
            self.assertTrue(seen and seen[-1] == 1.0)

            out_info = media.probe(out)
            self.assertEqual((out_info.width, out_info.height), (640, 360))
            self.assertAlmostEqual(out_info.duration, 4.0, delta=0.35)
            self.assertEqual(len(out_info.audio), 1, f"video xuất mode={mode} bị mất luồng âm thanh")
            self.assertEqual(out_info.audio[0].sample_rate, 48000)

    def test_silent_video_renders_cleanly_without_audio(self):
        silent_src = self.tmp / "silent.mp4"
        make_test_mp4(silent_src, width=320, height=240, duration=2.0, with_audio=False)
        out = self.tmp / "silent_out.mp4"
        info = nzm_render.render(
            silent_src,
            sample_captions()[:1],
            out,
            Style(),
            mode="line",
            enc=render.EncodeOptions(engine="nzm"),
        )
        self.assertTrue(info["encoder"].startswith("nzm"))
        out_info = media.probe(out)
        self.assertAlmostEqual(out_info.duration, 2.0, delta=0.35)
        self.assertEqual(len(out_info.audio), 0)

    def test_cancel_stops_quickly_and_leaves_no_file(self):
        long_src = self.tmp / "long.mp4"
        make_test_mp4(long_src, width=640, height=360, duration=15.0, with_audio=False)
        out = self.tmp / "cancelled.mp4"
        t0 = time.perf_counter()
        with self.assertRaises(media.FFmpegCancelled):
            nzm_render.render(
                long_src,
                sample_captions(),
                out,
                Style(),
                mode="line",
                enc=render.EncodeOptions(engine="nzm"),
                should_stop=lambda: True,
            )
        self.assertLess(time.perf_counter() - t0, 8.0)
        self.assertFalse(out.exists())

    def test_burn_falls_back_to_ffmpeg_when_nzm_fails_or_mode_unsupported(self):
        ass = self.tmp / "sub.ass"
        ass.write_text("", encoding="utf-8")
        out = self.tmp / "fallback.mp4"
        ff_calls: list = []

        # 1) mode=word ngoài phạm vi nzm -> tự lùi sang FFmpeg
        with mock.patch.object(media, "run_ffmpeg", side_effect=lambda *a, **k: ff_calls.append(a)), \
             mock.patch.object(render, "pick_encoder", return_value="libx264"):
            _, warn = render.burn(
                str(self.src),
                str(ass),
                str(out),
                render.EncodeOptions(engine="nzm"),
                captions=sample_captions(),
                style=Style(),
                mode="word",
            )
        self.assertTrue(ff_calls)
        self.assertIn("word", warn)

        # 2) nzm lỗi lúc chạy -> tự lùi sang FFmpeg và ghi chú lỗi
        ff_calls.clear()
        with mock.patch.object(nzm_render, "render", side_effect=RuntimeError("boom")), \
             mock.patch.object(media, "run_ffmpeg", side_effect=lambda *a, **k: ff_calls.append(a)), \
             mock.patch.object(render, "pick_encoder", return_value="libx264"):
            _, warn = render.burn(
                str(self.src),
                str(ass),
                str(out),
                render.EncodeOptions(engine="nzm"),
                captions=sample_captions(),
                style=Style(),
                mode="line",
            )
        self.assertTrue(ff_calls)
        self.assertIn("boom", warn)


if __name__ == "__main__":
    unittest.main()
