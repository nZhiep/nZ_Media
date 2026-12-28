"""Kiểm thử quản lý tiến trình và đóng pipe sạch trong nzcap.media.run_ffmpeg."""
from __future__ import annotations

import gc
import sys
import tempfile
import time
import unittest
import warnings
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nzcap import media  # noqa: E402


def _write_fake_ffmpeg(tmp: Path, py_body: str) -> Path:
    script = tmp / "fake_ffmpeg.py"
    script.write_text(py_body, encoding="utf-8")
    shim = tmp / "fake_ffmpeg.cmd"
    shim.write_text(f'@echo off\r\n"{sys.executable}" "{script}"\r\n', encoding="utf-8")
    return shim


class RunFfmpegLifecycleTests(unittest.TestCase):
    def _run_with_warning_check(self, fn):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            res = fn()
            gc.collect()
        rw = [w for w in caught if issubclass(w.category, ResourceWarning)]
        self.assertEqual(rw, [], f"Phát hiện ResourceWarning: {[str(w.message) for w in rw]}")
        return res

    def test_success_path_no_resource_warning(self):
        with tempfile.TemporaryDirectory() as td:
            shim = _write_fake_ffmpeg(
                Path(td),
                "print('out_time_us=500000', flush=True)\nprint('progress=end', flush=True)\n",
            )
            seen: list[float] = []
            with mock.patch.object(media, "ffmpeg_exe", return_value=str(shim)):
                self._run_with_warning_check(
                    lambda: media.run_ffmpeg([], duration=1.0, progress=seen.append)
                )
            self.assertEqual(seen, [0.5, 1.0])

    def test_cancel_path_kills_process_and_closes_pipes(self):
        with tempfile.TemporaryDirectory() as td:
            shim = _write_fake_ffmpeg(
                Path(td),
                "import time\nprint('out_time_us=100000', flush=True)\ntime.sleep(10)\n",
            )
            t0 = time.monotonic()
            with mock.patch.object(media, "ffmpeg_exe", return_value=str(shim)):
                def _run():
                    with self.assertRaises(media.FFmpegCancelled):
                        media.run_ffmpeg([], duration=1.0, should_stop=lambda: True)
                self._run_with_warning_check(_run)
            self.assertLess(time.monotonic() - t0, 5.0)

    def test_callback_error_kills_process_and_closes_pipes(self):
        with tempfile.TemporaryDirectory() as td:
            shim = _write_fake_ffmpeg(
                Path(td),
                "import time\nprint('out_time_us=100000', flush=True)\ntime.sleep(10)\n",
            )
            def _boom(_p: float) -> None:
                raise RuntimeError("boom")
            t0 = time.monotonic()
            with mock.patch.object(media, "ffmpeg_exe", return_value=str(shim)):
                def _run():
                    with self.assertRaisesRegex(RuntimeError, "boom"):
                        media.run_ffmpeg([], duration=1.0, progress=_boom)
                self._run_with_warning_check(_run)
            self.assertLess(time.monotonic() - t0, 5.0)

    def test_callback_value_error_propagates_kills_process_and_skips_100(self):
        with tempfile.TemporaryDirectory() as td:
            shim = _write_fake_ffmpeg(
                Path(td),
                "import time\nprint('out_time_us=200000', flush=True)\ntime.sleep(10)\n",
            )
            seen: list[float] = []

            def _bad_value(p: float) -> None:
                seen.append(p)
                if p < 1.0:
                    raise ValueError("bad progress")

            t0 = time.monotonic()
            with mock.patch.object(media, "ffmpeg_exe", return_value=str(shim)):
                def _run():
                    with self.assertRaisesRegex(ValueError, "bad progress"):
                        media.run_ffmpeg([], duration=1.0, progress=_bad_value)
                self._run_with_warning_check(_run)
            self.assertLess(time.monotonic() - t0, 5.0)
            self.assertEqual(seen, [0.2])
            self.assertNotIn(1.0, seen)

    def test_malformed_progress_line_is_safely_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            shim = _write_fake_ffmpeg(
                Path(td),
                "print('out_time_us=N/A', flush=True)\n"
                "print('out_time_us=abc', flush=True)\n"
                "print('out_time_us=500000', flush=True)\n"
                "print('progress=end', flush=True)\n",
            )
            seen: list[float] = []
            with mock.patch.object(media, "ffmpeg_exe", return_value=str(shim)):
                self._run_with_warning_check(
                    lambda: media.run_ffmpeg([], duration=1.0, progress=seen.append)
                )
            self.assertEqual(seen, [0.5, 1.0])

    def test_nonzero_exit_raises_ffmpeg_error_no_resource_warning(self):
        with tempfile.TemporaryDirectory() as td:
            shim = _write_fake_ffmpeg(
                Path(td),
                "import sys\nsys.stderr.write('simulated ffmpeg failure\\n')\nsys.exit(1)\n",
            )
            with mock.patch.object(media, "ffmpeg_exe", return_value=str(shim)):
                def _run():
                    with self.assertRaisesRegex(media.FFmpegError, "simulated ffmpeg failure"):
                        media.run_ffmpeg([])
                self._run_with_warning_check(_run)


if __name__ == "__main__":
    unittest.main()
