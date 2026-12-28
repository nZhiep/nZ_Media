"""Test luồng hậu kỳ nzm của nZ VN Speker. Chạy: py -m unittest tests.test_nzm_post -v  (từ thư mục nZ_vi_tts).

Cần numpy + lameenc. Các test chạy nzm thật tự bỏ qua nếu chưa cài nzm.exe (`nz runtime install nz-media`).
"""
import io
import os
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nzm_post  # noqa: E402

SR = 24000


def speech_like(parts):
    """parts = [(giây, 'v'|'s')]: 'v' = đoạn có tiếng (sin điều biên + ồn nhẹ), 's' = im lặng gần tuyệt đối."""
    rng = np.random.default_rng(1)
    out = []
    for dur, kind in parts:
        n = int(SR * dur)
        t = np.arange(n) / SR
        if kind == "v":
            env = 0.5 + 0.5 * np.sin(2 * np.pi * 3.0 * t)
            x = 0.25 * env * np.sin(2 * np.pi * 180 * t) + 0.08 * env * np.sin(2 * np.pi * 900 * t)
            x += 0.003 * rng.standard_normal(n)
        else:
            x = 0.0005 * rng.standard_normal(n)
        out.append(x.astype(np.float32))
    return np.concatenate(out)


class ModeSwitch(unittest.TestCase):
    def setUp(self):
        self._saved = nzm_post.get_mode()
        nzm_post._mode = "classic"

    def tearDown(self):
        nzm_post._mode = self._saved

    def test_invalid_mode(self):
        with self.assertRaises(ValueError):
            nzm_post.set_mode("xyz")

    def test_classic_always_allowed(self):
        self.assertEqual(nzm_post.set_mode("classic"), "classic")
        self.assertFalse(nzm_post.active())

    def test_nzm_without_exe_raises_not_silent(self):
        with mock.patch.object(nzm_post, "available", return_value=False):
            with self.assertRaises(RuntimeError):
                nzm_post.set_mode("nzm")
        self.assertEqual(nzm_post.get_mode(), "classic")

    def test_load_saved_mode_priority_and_safety(self):
        with tempfile.TemporaryDirectory() as d:
            sf = Path(d) / "settings.json"
            sf.write_text('{"post_engine": "nzm"}', encoding="utf-8")
            with mock.patch.object(nzm_post, "available", return_value=True), mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(nzm_post.ENV_MODE, None)
                nzm_post.load_saved_mode(sf)
                self.assertEqual(nzm_post.get_mode(), "nzm")
                os.environ[nzm_post.ENV_MODE] = "classic"      # env thắng settings
                nzm_post.load_saved_mode(sf)
                self.assertEqual(nzm_post.get_mode(), "classic")
            # settings hỏng / thiếu file: không ném lỗi
            nzm_post.load_saved_mode(Path(d) / "khong_co.json")
            sf.write_text("{hong", encoding="utf-8")
            nzm_post.load_saved_mode(sf)
            # chọn nzm nhưng chưa cài: giữ classic, không ném lỗi
            sf.write_text('{"post_engine": "nzm"}', encoding="utf-8")
            os.environ.pop(nzm_post.ENV_MODE, None)
            with mock.patch.object(nzm_post, "available", return_value=False):
                nzm_post._mode = "classic"
                nzm_post.load_saved_mode(sf)
                self.assertEqual(nzm_post.get_mode(), "classic")


@unittest.skipUnless(nzm_post.available(), "chưa cài nzm.exe")
class WithRealNzm(unittest.TestCase):
    def test_process_trims_and_levels(self):
        y = speech_like([(0.8, "s"), (1.5, "v"), (1.6, "s"), (1.5, "v"), (0.8, "s")])   # 6,2 s, nghỉ giữa 1,6 s
        z = nzm_post.process(y, SR, trim=True)
        self.assertIsNotNone(z, nzm_post.last_error)
        out, osr = z
        self.assertEqual(osr, 48000)
        self.assertEqual(out.dtype, np.float32)
        self.assertEqual(out.ndim, 1)
        dur_in, dur_out = len(y) / SR, len(out) / osr
        # đầu/cuối cắt còn ~đệm 80 ms, quãng nghỉ giữa rút còn <= ~350 ms => ngắn hơn rõ rệt
        self.assertLess(dur_out, dur_in - 1.5)
        self.assertGreater(dur_out, 3.0 - 0.2)             # tiếng (3 s) không bị cụt
        self.assertLessEqual(float(np.abs(out).max()), 0.87)   # trần limiter -1,5 dB ≈ 0,841 (+ dung sai làm tròn)
        self.assertGreater(float(np.abs(out).max()), 0.2)

    def test_raw_keeps_length(self):
        y = speech_like([(0.6, "s"), (1.5, "v"), (0.6, "s")])
        z = nzm_post.process(y, SR, trim=False)
        self.assertIsNotNone(z, nzm_post.last_error)
        out, osr = z
        self.assertAlmostEqual(len(out) / osr, len(y) / SR, delta=0.1)

    def test_too_short_returns_none(self):
        self.assertIsNone(nzm_post.process(np.zeros(int(SR * 0.05), np.float32), SR))

    def test_bad_exe_returns_none_and_reports(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "nzm.exe"
            bad.write_bytes(b"not an exe")
            with mock.patch.object(nzm_post, "_exe", bad), mock.patch.object(nzm_post, "_exe_searched", True):
                self.assertIsNone(nzm_post.process(speech_like([(1.0, "v")]), SR))
                self.assertTrue(nzm_post.last_error)


class EngineIntegration(unittest.TestCase):
    """_postprocess_to_mp3 ở cả hai chế độ ra MP3 hợp lệ; nzm hỏng thì lùi về classic."""

    @classmethod
    def setUpClass(cls):
        try:
            import lameenc  # noqa: F401
            import tts_engine
        except Exception as e:   # thiếu thư viện trong môi trường test
            raise unittest.SkipTest(f"không nạp được tts_engine: {e}")
        cls.eng = tts_engine

    def setUp(self):
        self._saved = nzm_post.get_mode()
        self.y = speech_like([(0.3, "s"), (1.5, "v"), (0.3, "s")])

    def tearDown(self):
        nzm_post._mode = self._saved

    def _mp3(self):
        return self.eng._postprocess_to_mp3(self.y, SR, 0.0, 1.0, 0.0, trim=True)

    def test_classic(self):
        nzm_post._mode = "classic"
        b = self._mp3()
        self.assertGreater(len(b), 1000)
        self.assertTrue(b[:3] == b"ID3" or b[0] == 0xFF)

    @unittest.skipUnless(nzm_post.available(), "chưa cài nzm.exe")
    def test_nzm(self):
        nzm_post._mode = "nzm"
        b = self._mp3()
        self.assertGreater(len(b), 1000)
        self.assertTrue(b[:3] == b"ID3" or b[0] == 0xFF)

    def test_nzm_broken_falls_back_to_classic(self):
        nzm_post._mode = "nzm"
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "nzm.exe"
            bad.write_bytes(b"x")
            with mock.patch.object(nzm_post, "_exe", bad), mock.patch.object(nzm_post, "_exe_searched", True):
                b = self._mp3()
        self.assertGreater(len(b), 1000)   # vẫn ra MP3 nhờ luồng classic


if __name__ == "__main__":
    unittest.main()
