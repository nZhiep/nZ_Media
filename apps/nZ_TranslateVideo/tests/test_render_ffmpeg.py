"""Test dựng video thật bằng ffmpeg: che chữ đúng vùng/đúng thời điểm, phụ đề, trộn giọng đọc."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nztv import media, render, tts  # noqa: E402
from nztv.project import Cover, Project, Segment  # noqa: E402

try:
    FF = media.find_ffmpeg()
except Exception:
    FF = None


def sh(*args):
    r = subprocess.run([FF, "-y", "-v", "error", *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@unittest.skipUnless(FF, "không có ffmpeg")
class RenderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        self.video = d / "clip.mp4"
        # 4 giây, nền xanh lá, có tiếng sin
        sh("-f", "lavfi", "-i", "color=c=0x00aa00:s=320x240:d=4:r=25", "-f", "lavfi", "-i", "sine=frequency=300:duration=4",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(self.video))
        self.mp3 = d / "voice.mp3"
        sh("-f", "lavfi", "-i", "sine=frequency=880:duration=1.5", str(self.mp3))
        self.p = Project.load_or_create(self.video)
        self.p.segments = [Segment(1, 0.5, 2.5, zh="你好", vi="Xin chào các bạn", audio="voice.mp3", tts_dur=1.5)]
        (self.p.dir / "voice.mp3").write_bytes(self.mp3.read_bytes())
        self.p.covers = [Cover(1, 40, 160, 200, 40, 1.0, 3.0, "solid", "#ff0000")]

    def frame_color(self, out, t, x, y):
        from PIL import Image

        png = Path(self._tmp.name) / f"f{t}.png"
        sh("-ss", str(t), "-i", str(out), "-frames:v", "1", str(png))
        return Image.open(png).convert("RGB").getpixel((x, y))

    def test_probe_of_generated_video(self):
        self.assertEqual((self.p.width, self.p.height), (320, 240))
        self.assertAlmostEqual(self.p.duration, 4.0, delta=0.2)
        self.assertTrue(self.p.has_audio)

    def test_full_render_with_voice(self):
        out = Path(self._tmp.name) / "out.mp4"
        render.render(self.p, out=out, encoder="libx264", keep_original="duck", sub_position="bottom")
        info = media.probe(out)
        self.assertTrue(info["has_video"] and info["has_audio"])
        self.assertAlmostEqual(info["duration"], 4.0, delta=0.4)
        self.assertEqual((info["width"], info["height"]), (320, 240))
        # trong khoảng 1..3s vùng che phải đỏ; ngoài khoảng đó vẫn là nền xanh lá
        r, g, b = self.frame_color(out, 2.0, 100, 180)
        self.assertGreater(r, 200)
        self.assertLess(g, 60)
        r, g, b = self.frame_color(out, 3.6, 100, 180)
        self.assertLess(r, 60)
        self.assertGreater(g, 120)
        r, g, b = self.frame_color(out, 0.1, 100, 180)
        self.assertGreater(g, 120)

    def test_subtitle_changes_pixels_only_while_visible(self):
        self.p.covers = []
        out = Path(self._tmp.name) / "sub.mp4"
        render.render(self.p, out=out, encoder="libx264", sub_position="bottom", with_voice=False)
        from PIL import Image

        def frame(t):
            png = Path(self._tmp.name) / f"s{t}.png"
            sh("-ss", str(t), "-i", str(out), "-frames:v", "1", str(png))
            return Image.open(png).convert("RGB")

        with_sub, without = frame(1.5), frame(3.5)
        self.assertGreater(sum(1 for px in with_sub.getdata() if px[0] > 200 and px[1] > 200 and px[2] > 200), 20,
                           "phải có chữ trắng khi câu đang hiện")
        self.assertEqual(sum(1 for px in without.getdata() if px[0] > 200 and px[2] > 200), 0)

    def test_blur_cover_runs(self):
        self.p.covers = [Cover(1, 40, 100, 120, 60, 0.0, 1e9, "blur")]
        out = Path(self._tmp.name) / "blur.mp4"
        render.render(self.p, out=out, encoder="libx264", with_voice=False)
        self.assertTrue(out.is_file())

    def test_voice_track_length_and_offset(self):
        wav = tts.mix_voice_track(self.p)
        import wave

        with wave.open(str(wav)) as w:
            self.assertAlmostEqual(w.getnframes() / w.getframerate(), self.p.duration + 1, delta=0.05)
            w.setpos(int(0.2 * w.getframerate()))
            before = max(abs(int.from_bytes(w.readframes(1), "little", signed=True)) for _ in range(100))
            w.setpos(int(1.0 * w.getframerate()))
            at = max(abs(int.from_bytes(w.readframes(1), "little", signed=True)) for _ in range(2000))
        self.assertEqual(before, 0)
        self.assertGreater(at, 1000)

    def _rms(self, path, a, b):
        r = subprocess.run([FF, "-v", "error", "-i", str(path), "-ss", str(a), "-t", str(b - a), "-ac", "1", "-ar", "16000",
                            "-f", "s16le", "-"], capture_output=True)
        import array

        s = array.array("h")
        s.frombytes(r.stdout)
        return (sum(v * v for v in s) / max(1, len(s))) ** 0.5

    def test_music_mode_keeps_music_and_adds_voice(self):
        from nztv import stems

        music = Path(self._tmp.name) / "music_stub.wav"
        sh("-f", "lavfi", "-i", "sine=frequency=440:duration=4:sample_rate=44100", "-ac", "2", str(music))
        real = stems.extract_music
        stems.extract_music = lambda project, **kw: music     # không cần model Demucs trong test
        self.addCleanup(setattr, stems, "extract_music", real)
        out = Path(self._tmp.name) / "music_out.mp4"
        render.render(self.p, out=out, encoder="libx264", keep_original="music", with_voice=True, sub_position="bottom")
        self.assertTrue(media.probe(out)["has_audio"])
        self.assertGreater(self._rms(out, 0.1, 0.4), 500, "trước khi có giọng Việt phải còn nhạc nền")
        self.assertGreater(self._rms(out, 3.2, 3.8), 500, "sau khi hết giọng vẫn còn nhạc nền")

        out2 = Path(self._tmp.name) / "music_only.mp4"
        render.render(self.p, out=out2, encoder="libx264", keep_original="music", with_voice=False)
        self.assertGreater(self._rms(out2, 1.0, 2.0), 500)

    def test_delogo_cover_changes_only_its_area(self):
        # nền xanh lá có một "logo" đỏ nhỏ; delogo phải làm mờ logo (không còn đỏ thuần) nhưng giữ nguyên chỗ khác
        logo = Path(self._tmp.name) / "logo.mp4"
        sh("-f", "lavfi", "-i", "color=c=0x00aa00:s=320x240:d=3:r=25", "-vf", "drawbox=x=100:y=100:w=40:h=20:color=red:t=fill",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", str(logo))
        p = Project.load_or_create(logo)
        p.covers = [Cover(1, 96, 96, 48, 28, 0.0, 1e9, "delogo")]
        out = Path(self._tmp.name) / "delogo.mp4"
        render.render(p, out=out, encoder="libx264", with_voice=False)
        r1, g1, b1 = self.frame_color(out, 1.0, 120, 110)
        self.assertLess(r1, 200, "tâm logo phải đã bị vá, không còn đỏ thuần")
        r2, g2, b2 = self.frame_color(out, 1.0, 20, 20)
        self.assertGreater(g2, 120)

    def test_preview_range_keeps_cover_timing(self):
        # xem thử 1.5s từ giây 1: ô che (1..3s) phải có mặt suốt đoạn; video đầu ra chỉ dài ~1.5s
        out = Path(self._tmp.name) / "prev.mp4"
        render.render(self.p, out=out, encoder="libx264", with_voice=False, preview_start=1.0, preview_len=1.5,
                      sub_position="bottom")
        self.assertAlmostEqual(media.probe(out)["duration"], 1.5, delta=0.3)
        r, g, b = self.frame_color(out, 0.3, 100, 180)
        self.assertGreater(r, 200)

    def test_cancel_kills_running_ffmpeg(self):
        import threading
        import time

        from nztv import proc

        proc.reset()
        threading.Timer(0.6, proc.cancel).start()
        t0 = time.time()
        with self.assertRaises(proc.Cancelled):
            proc.stream([FF, "-f", "lavfi", "-i", "testsrc=s=1280x720:r=30:d=120", "-f", "null", "-"])
        self.assertLess(time.time() - t0, 10)
        proc.reset()

    def test_no_original_audio_is_ok(self):
        silent = Path(self._tmp.name) / "silent.mp4"
        sh("-f", "lavfi", "-i", "color=c=blue:s=320x240:d=3:r=25", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(silent))
        p = Project.load_or_create(silent)
        p.segments = [Segment(1, 0.2, 1.7, zh="a", vi="Xin chào", audio="voice.mp3", tts_dur=1.5)]
        (p.dir / "voice.mp3").write_bytes(self.mp3.read_bytes())
        out = Path(self._tmp.name) / "silent_out.mp4"
        render.render(p, out=out, encoder="libx264")
        self.assertTrue(media.probe(out)["has_audio"], "giọng đọc phải thành âm thanh của video")


if __name__ == "__main__":
    unittest.main()
