"""Unit tests cho M4 zero-PyTorch VieNeu-TTS ONNX (tools/tts_dml.py, nzm_tts.py, nztv/tts.py).

Chạy bằng Python không-PyTorch:
    D:\\nZ_System\\shared\\py312\\Scripts\\python.exe -m unittest tests.test_nzm_tts -v
(từ thư mục D:\\nZ_Media\\apps\\nZ_vi_tts).
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import wave

import numpy as np

VI_TTS_DIR = Path(__file__).resolve().parent.parent
MEDIA_ROOT = VI_TTS_DIR.parents[1]
TOOLS_DIR = MEDIA_ROOT / "tools"
NZTV_DIR = MEDIA_ROOT / "apps" / "nZ_TranslateVideo"

for p in (str(VI_TTS_DIR), str(TOOLS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import nzm_tts  # noqa: E402
import tts_dml  # noqa: E402
import tts_engine  # noqa: E402


class TestVoiceAndToneParity(unittest.TestCase):
    def test_builtin_voices_exact_match(self):
        self.assertEqual(set(tts_dml.BUILTIN_VOICES.keys()), set(tts_engine.BUILTIN_VOICES.keys()))
        self.assertEqual(len(tts_dml.BUILTIN_VOICES), 18)
        for vid, prof in tts_engine.BUILTIN_VOICES.items():
            dml_prof = tts_dml.BUILTIN_VOICES[vid]
            self.assertEqual(dml_prof["base"], prof["base"])
            self.assertEqual(dml_prof["gender"], prof["gender"])
            self.assertEqual(dml_prof["pitch"], prof["pitch"])
            self.assertEqual(dml_prof["speed"], prof["speed"])
            self.assertEqual(dml_prof["reverb"], prof["reverb"])

    def test_tones_and_fallbacks_exact_match(self):
        self.assertEqual(tts_dml.TONES, tts_engine.TONES)
        self.assertEqual(
            set(tts_dml.TONES.keys()),
            {"goc", "tram", "ratram", "cao", "ratcao", "am", "mami"},
        )
        self.assertEqual(tts_dml.BASE_NORTH_VOICES, tts_engine.BASE_NORTH_VOICES)
        self.assertEqual(tts_dml.NANO_VOICE_FALLBACK, tts_engine.NANO_VOICE_FALLBACK)
        self.assertEqual(tts_dml.LEGACY_VOICE_MAP, tts_engine.LEGACY_VOICE_MAP)

    def test_resolve_voice_id_aliases(self):
        voices = tts_dml.load_all_voices()
        self.assertEqual(tts_dml.resolve_voice_id("mai_anh", voices), "mai_anh")
        self.assertEqual(tts_dml.resolve_voice_id("Mai Anh", voices), "mai_anh")
        self.assertEqual(tts_dml.resolve_voice_id("vi-VN-HoaiMyNeural", voices), "mai_anh")
        self.assertEqual(tts_dml.resolve_voice_id("vi-VN-NamMinhNeural", voices), "thien_minh")
        self.assertEqual(tts_dml.resolve_voice_id("mami", voices), "nam_tram_ma_mi")
        self.assertIsNone(tts_dml.resolve_voice_id("khong_ton_tai", voices))


class TestZeroTorchAndCli(unittest.TestCase):
    def test_no_torch_loaded(self):
        self.assertNotIn("torch", sys.modules)

    def test_list_voices_json(self):
        buf = io.StringIO()
        with mock.patch.object(sys, "stdout", buf):
            rc = tts_dml.main(["list-voices", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertTrue(data["ok"])
        self.assertGreaterEqual(data["count"], 18)
        self.assertFalse(data["torch_loaded"])
        self.assertIn("goc", data["tones"])

    def test_parse_jobs_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "jobs.json"
            p.write_text(json.dumps([
                {"id": 1, "text": "Xin chào", "out": str(Path(d) / "a.wav")},
                {"id": 2, "text": "Tạm biệt", "out": str(Path(d) / "b.mp3")},
            ], ensure_ascii=False), encoding="utf-8")
            jobs = tts_dml._parse_jobs_file(p)
            self.assertEqual(len(jobs), 2)
            self.assertEqual(jobs[0]["id"], 1)

            p.write_text(json.dumps({"not": "a list"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                tts_dml._parse_jobs_file(p)

            p.write_text(json.dumps([{"id": 1, "text": "Missing out"}]), encoding="utf-8")
            with self.assertRaises(ValueError):
                tts_dml._parse_jobs_file(p)

    def test_forced_dml_unavailable_exits_1_json(self):
        buf = io.StringIO()
        with mock.patch.object(tts_dml.TtsManager, "_dml_available", return_value=False), \
             mock.patch.object(sys, "stdout", buf):
            rc = tts_dml.main(["Xin chào", "--mode", "dml", "--out", "unused.wav", "--json"])
        self.assertEqual(rc, 1)
        data = json.loads(buf.getvalue())
        self.assertFalse(data["ok"])
        self.assertEqual(data["backend_used"], "none")
        self.assertFalse(data["torch_loaded"])
        self.assertIn("DmlExecutionProvider", data["error"])


class TestPureNumpyDsp(unittest.TestCase):
    def test_wsola_stretch_changes_duration_no_nan(self):
        sr = 24000
        t = np.arange(sr, dtype=np.float32) / sr
        y = 0.4 * np.sin(2 * np.pi * 220.0 * t)
        fast = tts_dml._wsola_stretch(y, sr, 1.25)
        self.assertFalse(np.isnan(fast).any())
        self.assertLess(len(fast), len(y))
        self.assertGreater(len(fast), int(len(y) * 0.65))

    def test_trim_reverb_wav_and_mp3(self):
        sr = 24000
        sil = np.zeros(int(sr * 0.4), dtype=np.float32)
        tone = 0.3 * np.sin(2 * np.pi * 300.0 * np.arange(sr) / sr).astype(np.float32)
        y = np.concatenate([sil, tone, sil])
        trimmed = tts_dml._trim_silence_pcm(y, sr)
        self.assertLess(len(trimmed), len(y))
        rev = tts_dml._apply_dark_reverb(tone, sr, 0.75)
        self.assertFalse(np.isnan(rev).any())
        self.assertEqual(rev.shape, tone.shape)

        with tempfile.TemporaryDirectory() as d:
            wav_p = Path(d) / "t.wav"
            tts_dml._write_wav(wav_p, trimmed, sr)
            with wave.open(str(wav_p), "rb") as w:
                self.assertEqual(w.getnchannels(), 1)
                self.assertEqual(w.getsampwidth(), 2)
                self.assertEqual(w.getframerate(), sr)
                self.assertGreater(w.getnframes(), 0)
            mp3_bytes = tts_dml._encode_mp3_bytes(trimmed, sr)
            self.assertGreater(len(mp3_bytes), 1000)


class TestNzmTtsAdapter(unittest.TestCase):
    def tearDown(self):
        nzm_tts.shutdown()

    def test_default_backend_is_auto_nzm_first_and_legacy_rollback(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(nzm_tts.ENV_BACKEND, None)
            self.assertEqual(nzm_tts.backend_mode(), "auto")
            self.assertTrue(nzm_tts.active())
        with mock.patch.dict(os.environ, {nzm_tts.ENV_BACKEND: "legacy"}):
            self.assertEqual(nzm_tts.backend_mode(), "legacy")
            self.assertFalse(nzm_tts.active())

    def test_nzm_backend_mocked_synth_and_batch(self):
        def fake_request(payload, data_dir=None):
            Path(payload["out"]).write_bytes(b"ID3FAKE-MP3")
            return {"ok": True, "elapsed_ms": 120, "rtf": 0.15, "backend_used": "directml"}

        with mock.patch.dict(os.environ, {nzm_tts.ENV_BACKEND: "nzm"}), \
             mock.patch.object(nzm_tts, "_request", side_effect=fake_request):
            self.assertTrue(nzm_tts.active())
            out = tts_engine.synthesize_mp3("Xin chào", "mai_anh", tone="goc", speed=1.0)
            self.assertEqual(out, b"ID3FAKE-MP3")
            batch = tts_engine.synthesize_batch_mp3(["Câu 1", "Câu 2"], "mai_anh")
            self.assertEqual(batch, [b"ID3FAKE-MP3", b"ID3FAKE-MP3"])
            self.assertEqual(tts_engine._LAST_MS, 120)
            self.assertAlmostEqual(tts_engine._LAST_RTF, 0.15)

    def test_auto_backend_falls_back_on_error(self):
        with mock.patch.dict(os.environ, {nzm_tts.ENV_BACKEND: "auto"}), \
             mock.patch.object(nzm_tts, "_request", side_effect=RuntimeError("boom")):
            res = nzm_tts.synthesize_mp3("Xin chào", "mai_anh")
            self.assertIsNone(res)
            self.assertIn("boom", nzm_tts.last_error)

    def test_nzm_backend_raises_on_error(self):
        with mock.patch.dict(os.environ, {nzm_tts.ENV_BACKEND: "nzm"}), \
             mock.patch.object(nzm_tts, "_request", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                nzm_tts.synthesize_mp3("Xin chào", "mai_anh")


class TestNztvTtsHook(unittest.TestCase):
    def test_nztv_hook_routes_to_tts_dml_when_enabled(self):
        if str(NZTV_DIR) not in sys.path:
            sys.path.insert(0, str(NZTV_DIR))
        from nztv import tts as nztv_tts  # noqa: PLC0415
        from nztv.project import Project, Segment  # noqa: PLC0415

        with tempfile.TemporaryDirectory() as d:
            pdir = Path(d)
            proj = Project(video=str(pdir / "test.mp4"), duration=10.0)
            proj.segments = [Segment(id=1, start=0.0, end=2.0, zh="Hi", vi="Xin chào")]

            captured = {}

            def fake_run_dml(cmd, cwd=None, env_map=None, log=None, timeout_s=1800.0):
                del cwd, env_map, log, timeout_s
                captured["cmd"] = cmd
                jobs_idx = cmd.index("--jobs") + 1
                jobs = json.loads(Path(cmd[jobs_idx]).read_text(encoding="utf-8"))
                for j in jobs:
                    out_p = Path(j["out"])
                    out_p.parent.mkdir(parents=True, exist_ok=True)
                    out_p.write_bytes(b"FAKE")
                return {"ok": True, "count": len(jobs), "warnings": []}

            with mock.patch.dict(os.environ, {}, clear=False), \
                 mock.patch.object(nztv_tts, "_run_tts_dml", side_effect=fake_run_dml), \
                 mock.patch.object(nztv_tts.media, "audio_duration", return_value=1.5), \
                 mock.patch.object(nztv_tts.env, "require_partner", side_effect=RuntimeError("skip")):
                os.environ.pop("NZTV_TTS_BACKEND", None)
                n = nztv_tts.synthesize(proj, voice="ngoc_huyen", tone="goc", speed=1.0)

            self.assertEqual(n, 1)
            self.assertTrue(any("tts_dml.py" in str(x) for x in captured["cmd"]))
            self.assertIn("--jobs", captured["cmd"])
            self.assertIn("--json", captured["cmd"])
            self.assertEqual(proj.segments[0].tts_dur, 1.5)

    def test_ref_audio_traversal_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            data_dir = Path(d) / "data"
            data_dir.mkdir(parents=True)
            outside = Path(d) / "secret.wav"
            outside.write_bytes(b"RIFF")
            custom_json = data_dir / "custom_voices.json"
            custom_json.write_text(json.dumps({
                "evil": {
                    "label": "Evil",
                    "base": "Mai Anh",
                    "gender": "nu",
                    "pitch": 0.0,
                    "speed": 1.0,
                    "reverb": 0.0,
                    "ref_audio": "../secret.wav",
                }
            }), encoding="utf-8")

            class _FakeEng:
                backend_used = "cpu"
                SAMPLE_RATE = 24000

                def synthesize(self, *args, **kwargs):
                    raise AssertionError("Không được gọi synthesize khi path traversal!")

            mgr = tts_dml.TtsManager(mode="cpu-nano", data_dirs=[data_dir])
            mgr.engine = _FakeEng()
            mgr.loaded_mode = "cpu-nano"
            with mock.patch.object(mgr, "ensure_loaded", return_value=mgr.engine):
                with self.assertRaises(ValueError):
                    mgr.synth_to_file(
                        text="Xin chào", voice="evil", tone="goc", speed=1.0,
                        out_path=Path(d) / "out.wav",
                    )


if __name__ == "__main__":
    unittest.main()
