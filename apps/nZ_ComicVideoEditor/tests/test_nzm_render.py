"""Test luồng dựng nzm của nZ ComicVideoEditor. Chạy (từ thư mục nZ_ComicVideoEditor): py -m unittest tests.test_nzm_render -v

Cần Pillow + numpy. Các test chạy nzm thật tự bỏ qua nếu chưa cài nzm (`nz runtime install nz-media`).
"""
import json
import math
import struct
import sys
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PIL import Image  # noqa: E402

from nzcomic import media, nzm_render, render  # noqa: E402
from nzcomic.project import ClipSegment, ComicProject, OutputTargets, TransitionSettings, VideoSettings  # noqa: E402

HAVE_NZM = nzm_render.available()


def make_wav(path: Path, seconds: float, sr: int = 16000) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        n = int(sr * seconds)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 220 * i / sr))) for i in range(n)))


def make_img(path: Path, color, size=(300, 420), fmt="PNG") -> None:
    Image.new("RGB", size, color).save(path, format=fmt)


def mp4_duration(path: Path) -> float:
    b = path.read_bytes()
    i = b.find(b"mvhd")
    ver = b[i + 4]
    if ver == 1:
        ts, dur = struct.unpack(">IQ", b[i + 24:i + 36])
    else:
        ts, dur = struct.unpack(">II", b[i + 16:i + 24])
    return dur / ts


def project(tmp: Path, bounds, **kw) -> ComicProject:
    """bounds = [0, t1, t2, ..., total]; mỗi khoảng là một trang."""
    audio = tmp / "voice.wav"
    make_wav(audio, bounds[-1])
    clips = []
    for i in range(len(bounds) - 1):
        img = tmp / f"p{i}.png"
        make_img(img, (40 * (i % 6), 80, 200 - 30 * (i % 5)))
        clips.append(ClipSegment(index=i, image_path=str(img), start_sec=bounds[i], end_sec=bounds[i + 1]))
    p = ComicProject(audio_path=str(audio), audio_duration=bounds[-1], output_dir=str(tmp / "out"), output_basename="t",
                     video=VideoSettings(width=320, height=240, fps=30, render_engine="nzm"),
                     transitions=TransitionSettings(transition_type="fade", duration_sec=0.5, ken_burns="none"),
                     outputs=OutputTargets(export_video=True, export_ffmpeg_concat=False, export_timeline_json=False), clips=clips)
    for k, v in kw.items():
        obj, _, attr = k.partition("__")
        setattr(getattr(p, obj), attr, v)
    p.ensure_contiguous_timeline()
    return p


class TimelineMath(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_cut_points_and_total_match_audio(self):
        p = project(self.tmp, [0, 2.0, 5.5, 7.0, 10.0])
        tl, _ = nzm_render.build_timeline(p, p.clips, self.tmp / "o.mp4")
        sc, fps = tl["scenes"], tl["video"]["fps"]
        starts, t = [], 0.0
        for i, s in enumerate(sc):
            d_in = s.get("transition_in", {}).get("duration", 0.0)
            start = t - d_in if i else 0.0                      # quy tắc nzm: start[k] = end[k-1] - duration
            starts.append(start)
            t = start + s["duration"]
        self.assertAlmostEqual(t, 10.0, places=3, msg="tổng thời lượng phải bằng giọng đọc")
        cuts = [0, 2.0, 5.5, 7.0, 10.0]
        for i in range(1, 4):                                    # mốc cắt nằm trong vùng chồng cảnh, đúng khung
            d = sc[i]["transition_in"]["duration"]
            self.assertLessEqual(starts[i] - 1e-6, cuts[i])
            self.assertGreaterEqual(starts[i] + d + 1e-6, cuts[i])
            self.assertAlmostEqual(starts[i] * fps, round(starts[i] * fps), places=3)

    def test_no_transition_means_plain_cuts(self):
        p = project(self.tmp, [0, 1.0, 2.5, 4.0], transitions__transition_type="none")
        tl, _ = nzm_render.build_timeline(p, p.clips, self.tmp / "o.mp4")
        self.assertTrue(all("transition_in" not in s for s in tl["scenes"]))
        self.assertEqual([s["duration"] for s in tl["scenes"]], [1.0, 1.5, 1.5])

    def test_transition_clamped_to_40_percent_of_short_scene(self):
        p = project(self.tmp, [0, 0.6, 5.0], transitions__duration_sec=2.0)
        tl, _ = nzm_render.build_timeline(p, p.clips, self.tmp / "o.mp4")
        self.assertLessEqual(tl["scenes"][1]["transition_in"]["duration"], 0.6 * 0.4 + 1e-6)

    def test_effects_and_mapping(self):
        p = project(self.tmp, [0, 3.0, 6.0, 9.0], transitions__ken_burns="alternate", transitions__transition_type="wipeleft",
                    video__fit_mode="contain_paper")
        tl, notes = nzm_render.build_timeline(p, p.clips, self.tmp / "o.mp4")
        self.assertEqual(tl["video"]["background"], "#F2EEE5")
        self.assertEqual([s["fit"] for s in tl["scenes"]], ["contain"] * 3)
        kb = [next(e for e in s["effects"] if e["op"] == "ken_burns") for s in tl["scenes"]]
        self.assertEqual((kb[0]["start_scale"], kb[0]["end_scale"]), (1.0, 1.06))      # alternate: vào
        self.assertEqual((kb[1]["start_scale"], kb[1]["end_scale"]), (1.06, 1.0))      # rồi ra
        self.assertEqual(tl["scenes"][1]["transition_in"]["type"], "slide_left")
        self.assertTrue(any("wipeleft" in n for n in notes), "kiểu chuyển cảnh gần đúng phải được ghi chú")
        self.assertEqual(tl["scenes"][0]["effects"][-1]["op"], "fade_in")
        self.assertEqual(tl["scenes"][-1]["effects"][-1]["op"], "fade_out")

    def test_cover_and_dark_background(self):
        p = project(self.tmp, [0, 2.0, 4.0], video__fit_mode="cover")
        self.assertEqual(nzm_render.build_timeline(p, p.clips, "o.mp4")[0]["scenes"][0]["fit"], "cover")
        p = project(self.tmp, [0, 2.0, 4.0], video__fit_mode="contain_dark")
        self.assertEqual(nzm_render.build_timeline(p, p.clips, "o.mp4")[0]["video"]["background"], "#0D1017")

    def test_bitrate_scales_with_resolution_and_quality(self):
        a = nzm_render._bitrate_kbps(1920, 1080, 30, 20)
        self.assertGreater(nzm_render._bitrate_kbps(3840, 2160, 30, 20), a * 3)
        self.assertGreater(nzm_render._bitrate_kbps(1920, 1080, 30, 15), a)
        self.assertLess(nzm_render._bitrate_kbps(1920, 1080, 30, 28), a)


class CanUse(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        p = mock.patch.object(nzm_render, "available", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.p = project(self.tmp, [0, 2.0, 4.0])

    def why(self, **kw):
        for k, v in kw.items():
            obj, _, attr = k.partition("__")
            setattr(getattr(self.p, obj), attr, v)
        return nzm_render.can_use(self.p, self.p.clips, kw.get("max_clips"))

    def test_ok(self):
        self.assertEqual(nzm_render.can_use(self.p, self.p.clips), (True, ""))

    def test_each_unsupported_option_has_a_reason(self):
        for kw, word in ((dict(video__container="mkv"), "mkv"), (dict(video__encoder="hevc_nvenc"), "hevc"),
                         (dict(video__fit_mode="stretch"), "stretch"), (dict(outputs__export_framed_images=True), "ảnh dàn khung")):
            self.setUp()
            ok, why = self.why(**kw)
            self.assertFalse(ok, kw)
            self.assertIn(word, why)

    def test_preview_of_part_of_clips_falls_back(self):
        ok, why = nzm_render.can_use(self.p, self.p.clips[:1], max_clips=1)
        self.assertFalse(ok)
        self.assertIn("xem thử", why.replace("xuất thử", "xem thử"))

    def test_unsupported_audio_and_missing_nzm(self):
        self.p.audio_path = str(self.tmp / "voice.m4a")
        self.assertFalse(nzm_render.can_use(self.p, self.p.clips)[0])
        with mock.patch.object(nzm_render, "available", return_value=False):
            self.assertIn("nz-media", nzm_render.can_use(self.p, self.p.clips)[1])


@unittest.skipUnless(HAVE_NZM, "chưa cài nzm")
class RealNzm(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_timeline_passes_nzm_check_and_renders_full_length(self):
        p = project(self.tmp, [0, 1.5, 3.0, 5.0], transitions__ken_burns="alternate")
        out = self.tmp / "out" / "t.mp4"
        seen = []
        info = nzm_render.render(p, p.clips, out, status=lambda m, f: seen.append(f))
        self.assertTrue(out.is_file())
        self.assertAlmostEqual(mp4_duration(out), 5.0, delta=0.25)
        self.assertTrue(info["encoder"].startswith("nzm"), info)
        self.assertTrue(seen and seen[-1] <= 1.0)

    def test_webp_pages_are_converted(self):
        p = project(self.tmp, [0, 2.0, 4.0])
        w = self.tmp / "p1.webp"
        make_img(w, (10, 200, 90), fmt="WEBP")
        p.clips[1].image_path = str(w)
        out = self.tmp / "out" / "t.mp4"
        nzm_render.render(p, p.clips, out)
        self.assertAlmostEqual(mp4_duration(out), 4.0, delta=0.25)

    def test_cancel_stops_quickly_and_leaves_no_file(self):
        p = project(self.tmp, [0, 30.0, 60.0], video__width=1920, video__height=1080)
        out = self.tmp / "out" / "t.mp4"
        t0 = time.perf_counter()
        with self.assertRaises(media.FFmpegCancelled):
            nzm_render.render(p, p.clips, out, should_stop=lambda: True)
        self.assertLess(time.perf_counter() - t0, 8.0)
        self.assertFalse(out.exists())

    def test_bad_input_raises_runtime_error_with_nzm_message(self):
        p = project(self.tmp, [0, 2.0, 4.0])
        p.clips[0].image_path = str(self.tmp / "khong_co.png")
        with self.assertRaises(RuntimeError) as cm:
            nzm_render.render(p, p.clips, self.tmp / "out" / "t.mp4")
        self.assertIn("nzm", str(cm.exception))

    def test_export_all_outputs_uses_nzm_and_reports(self):
        p = project(self.tmp, [0, 2.0, 4.0])
        rep = render.export_all_outputs(p)
        self.assertTrue(Path(rep.video_path).is_file())
        self.assertTrue(rep.encoder_used.startswith("nzm"))
        self.assertTrue(any("nzm" in n for n in rep.notes))

    def test_export_all_outputs_falls_back_when_nzm_fails(self):
        p = project(self.tmp, [0, 2.0, 4.0])
        calls = []
        with mock.patch.object(nzm_render, "render", side_effect=RuntimeError("boom")), \
             mock.patch.object(media, "pick_best_encoder", return_value="libx264"), \
             mock.patch.object(media, "run_ffmpeg", side_effect=lambda *a, **k: calls.append(a)):
            rep = render.export_all_outputs(p)
        self.assertTrue(calls, "phải rơi xuống luồng FFmpeg")
        self.assertTrue(any("boom" in n for n in rep.notes))

    def test_export_all_outputs_unsupported_container_notes_reason(self):
        p = project(self.tmp, [0, 2.0, 4.0], video__container="mkv")
        with mock.patch.object(media, "pick_best_encoder", return_value="libx264"), \
             mock.patch.object(media, "run_ffmpeg"):
            rep = render.export_all_outputs(p)
        self.assertTrue(any("mkv" in n for n in rep.notes))


class EnginePref(unittest.TestCase):
    def test_pref_roundtrip_and_env_and_missing_nzm(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(nzm_render.config, "data_root_dir", return_value=Path(d)):
            with mock.patch.object(nzm_render, "available", return_value=True), mock.patch.dict("os.environ", {}, clear=False):
                import os
                os.environ.pop(nzm_render.ENV_ENGINE, None)
                self.assertEqual(nzm_render.load_engine_pref(), "classic")
                nzm_render.save_engine_pref("nzm")
                self.assertEqual(nzm_render.load_engine_pref(), "nzm")
                os.environ[nzm_render.ENV_ENGINE] = "classic"        # env thắng
                self.assertEqual(nzm_render.load_engine_pref(), "classic")
                os.environ.pop(nzm_render.ENV_ENGINE)
            with mock.patch.object(nzm_render, "available", return_value=False):
                self.assertEqual(nzm_render.load_engine_pref(), "classic")


if __name__ == "__main__":
    unittest.main()
