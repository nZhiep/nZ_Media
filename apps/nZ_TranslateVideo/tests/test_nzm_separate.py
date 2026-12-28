"""Unit tests cho adapter nzm_separate trong nZ_TranslateVideo (M2)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

from nztv import nzm_separate, proc, stems  # noqa: E402
from nztv.project import Project  # noqa: E402


class _FakeStream:
    def __init__(self, text: str):
        self._lines = text.splitlines(True)

    def __iter__(self):
        return iter(self._lines)

    def read(self):
        return "".join(self._lines)

    def close(self):
        pass


class _FakeProc:
    def __init__(self, stdout_text: str, stderr_text: str = "", rc: int = 0):
        self.stdout = _FakeStream(stdout_text)
        self.stderr = _FakeStream(stderr_text)
        self._rc = rc

    def wait(self):
        return self._rc

    def poll(self):
        return self._rc

    def terminate(self):
        pass

    def kill(self):
        pass


def _write_stereo_pcm16(path: Path, n_frames: int = 4410, sr: int = 44100) -> None:
    data = np.zeros((n_frames, 2), dtype=np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(data.tobytes())


class NzmSeparateTranslateTests(unittest.TestCase):
    def test_find_script_and_python(self):
        script = nzm_separate.find_script()
        self.assertIsNotNone(script)
        self.assertEqual(script.name, "separate_dml.py")
        self.assertIsNotNone(nzm_separate.find_python())

    def test_resolve_engine_respects_env(self):
        with mock.patch.dict("os.environ", {"NZTV_SEPARATE": ""}, clear=False):
            self.assertEqual(nzm_separate.resolve_engine(), "nzm")
        with mock.patch.dict("os.environ", {"NZTV_SEPARATE": "nzm"}):
            self.assertEqual(nzm_separate.resolve_engine(), "nzm")
        with mock.patch.dict("os.environ", {"NZTV_SEPARATE": "legacy"}):
            self.assertEqual(nzm_separate.resolve_engine(), "legacy")
        with mock.patch.dict("os.environ", {"NZTV_SEPARATE": "auto"}):
            self.assertEqual(nzm_separate.resolve_engine(), "nzm")

    def test_parse_report(self):
        raw = {
            "ok": True,
            "backend_used": "directml",
            "model": "mdx-vocals-v1",
            "sample_rate": 44100,
            "outputs": {"music": "D:/tmp/music.wav"},
        }
        outputs, sr, model, backend = nzm_separate.parse_report(raw)
        self.assertEqual((sr, model, backend), (44100, "mdx-vocals-v1", "directml"))
        self.assertEqual(outputs["music"], Path("D:/tmp/music.wav"))
        with self.assertRaises(RuntimeError):
            nzm_separate.parse_report({"ok": False, "error": "DirectML unavailable"})

    def test_extract_music_hook_invokes_separate_dml_and_writes_sig(self):
        proc.reset()
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            video = td_path / "video.mp4"
            video.write_bytes(b"0123456789")
            project = Project(video=str(video))
            project.dir.mkdir(parents=True, exist_ok=True)
            out_wav = project.path("music.wav")
            logs: list[str] = []

            def fake_popen(cmd, **_kwargs):
                out_dir = Path(cmd[cmd.index("--out-dir") + 1])
                mus_path = out_dir / "music.wav"
                _write_stereo_pcm16(mus_path)
                stdout = json.dumps({
                    "ok": True,
                    "backend_used": "directml",
                    "model": "mdx-vocals-v1",
                    "sample_rate": 44100,
                    "outputs": {"music": str(mus_path)},
                    "duration": 0.1,
                    "elapsed_ms": 95,
                    "warnings": [],
                })
                stderr = '{"stage":"Tách giọng","progress":0.5}\n{"stage":"Hoàn tất","progress":1.0}\n'
                return _FakeProc(stdout, stderr, 0)

            with mock.patch("nztv.nzm_separate.subprocess.Popen", side_effect=fake_popen) as popen_mock:
                with mock.patch.dict("os.environ", {"NZTV_SEPARATE": "nzm"}):
                    res = stems.extract_music(project, device="auto", force=True, log=logs.append)

            self.assertEqual(res, out_wav)
            self.assertTrue(out_wav.is_file())
            self.assertTrue(project.path("music.sig").is_file())
            cmd = popen_mock.call_args.args[0]
            self.assertIn("music", cmd)
            self.assertIn("44100", cmd)
            self.assertNotIn("--mono", cmd)
            self.assertTrue(any("Tách nhạc 50%" in line for line in logs))
            self.assertTrue(any("directml" in line for line in logs))

            # Kiểm tra cache hit: lần 2 không gọi lại Popen
            with mock.patch("nztv.nzm_separate.subprocess.Popen") as popen_mock2:
                with mock.patch.dict("os.environ", {"NZTV_SEPARATE": "nzm"}):
                    res2 = stems.extract_music(project, device="auto", force=False, log=logs.append)
            self.assertEqual(res2, out_wav)
            self.assertFalse(popen_mock2.called)


if __name__ == "__main__":
    unittest.main()
