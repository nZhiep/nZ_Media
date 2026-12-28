"""OCR: mặc định GPU (DirectML) nếu có, tùy chọn CPU, tự lùi về CPU khi GPU lỗi."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nztv import covers, env  # noqa: E402


class DeviceTests(unittest.TestCase):
    def test_gpu_is_default_only_when_directml_installed_and_cpu_can_be_forced(self):
        with mock.patch.dict(os.environ, {"NZTV_OCR_DEVICE": "auto"}):
            with mock.patch.object(env, "ort_dml_dir", return_value=Path("X")):
                self.assertTrue(covers.ocr_gpu_available())
            with mock.patch.object(env, "ort_dml_dir", return_value=None):
                self.assertFalse(covers.ocr_gpu_available())
        with mock.patch.dict(os.environ, {"NZTV_OCR_DEVICE": "cpu"}), mock.patch.object(env, "ort_dml_dir", return_value=Path("X")):
            self.assertFalse(covers.ocr_gpu_available())
        with mock.patch.dict(os.environ, {"NZTV_OCR_DEVICE": "rác"}):
            self.assertEqual(covers.ocr_device(), "auto")

    def _run(self, device_ok):
        calls = []
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "f_0001.png"
            f.write_bytes(b"x")

            def fake_stream(cmd, env=None, log=None):
                calls.append(dict(env or {}))
                gpu = (env or {}).get("NZTV_OCR_DEVICE") == "gpu"
                if gpu and not device_ok:
                    return 1, ["DirectML lỗi"]
                (Path(t) / "ocr.json").write_text("[]", encoding="utf-8")
                return 0, []

            with mock.patch.dict(os.environ, {"NZTV_OCR_DEVICE": "auto"}), \
                    mock.patch.object(env, "ort_dml_dir", return_value=Path("D")), \
                    mock.patch.object(env, "require_python", return_value=Path("py")), \
                    mock.patch.object(covers.proc, "stream", fake_stream), \
                    mock.patch.object(covers.proc, "check", lambda: None), \
                    mock.patch.object(covers.proc, "clean_env", lambda **k: k):
                covers.ocr_frames([f], 0.5, threads=4)
        return calls

    def test_gpu_first_then_falls_back_to_cpu_on_error(self):
        ok = self._run(True)
        self.assertEqual(len(ok), 1)
        self.assertEqual(ok[0]["NZTV_OCR_DEVICE"], "gpu")
        self.assertEqual(ok[0]["NZTV_ORT_DML_DIR"], "D")
        bad = self._run(False)
        self.assertEqual([c["NZTV_OCR_DEVICE"] for c in bad], ["gpu", "cpu"])
        self.assertEqual(bad[1].get("NZTV_OCR_THREADS"), "4")


if __name__ == "__main__":
    unittest.main()
