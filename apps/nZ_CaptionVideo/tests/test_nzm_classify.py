"""Unit tests cho adapter nzm_classify và tools/classify_dml.py (nZ_CaptionVideo, M3)."""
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
REPO_ROOT = APP_DIR.parents[1]
sys.path.insert(0, str(APP_DIR))
sys.path.insert(0, str(REPO_ROOT / "tools"))

import classify_dml  # noqa: E402
from nzcap import audio_classify, nzm_classify  # noqa: E402


def _write_pcm16_wav(path: Path, samples: np.ndarray, sr: int = 16000) -> None:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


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


class NzmClassifyTests(unittest.TestCase):
    def test_find_script_and_python(self):
        script = nzm_classify.find_script()
        self.assertIsNotNone(script)
        self.assertEqual(script.name, "classify_dml.py")
        self.assertIsNotNone(nzm_classify.find_python())

    def test_no_torch_transformers_imported(self):
        for banned in ("torch", "transformers"):
            self.assertNotIn(banned, sys.modules, f"Không được import {banned}")

    def test_label_mapping_matches_audio_classify(self):
        self.assertEqual(classify_dml.SPEECH_LABELS, audio_classify.SPEECH_LABELS)
        self.assertEqual(classify_dml.SING_LABELS, audio_classify.SING_LABELS)
        self.assertEqual(classify_dml.MUSIC_LABELS, audio_classify.MUSIC_LABELS)

        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "map.csv"
            csv_path.write_text(
                "index,mid,display_name\n"
                "0,/m/09x0r,Speech\n"
                "3,/m/02zsn,\"Narration, monologue\"\n"
                "24,/m/015lz1,Singing\n"
                "132,/m/04rlf,Music\n",
                encoding="utf-8",
            )
            idx = classify_dml.load_class_indices(csv_path)
            self.assertEqual(idx["speech"], [0, 3])
            self.assertEqual(idx["sing"], [24])
            self.assertEqual(idx["music"], [132])

        real_map = REPO_ROOT / "models" / "classify" / "yamnet_class_map.csv"
        if real_map.is_file():
            idx = classify_dml.load_class_indices(real_map)
            self.assertIn(0, idx["speech"])   # Speech
            self.assertIn(24, idx["sing"])    # Singing
            self.assertIn(132, idx["music"])  # Music

    def test_prescan_spans_and_music_ratio(self):
        for dur in (0.5, 1.4, 10.0, 32.0, 95.5):
            self.assertEqual(
                classify_dml.prescan_spans(dur),
                audio_classify.prescan_spans(dur),
                f"prescan_spans lệch ở duration={dur}",
            )
        sample_scores = [
            {"start": 0.0, "end": 10.0, "speech": 0.9, "sing": 0.0, "music": 0.1},
            {"start": 30.0, "end": 40.0, "speech": 0.1, "sing": 0.0, "music": 0.8},
        ]
        cls_scores = [audio_classify.Scores(**s) for s in sample_scores]
        opts = audio_classify.ClassifyOptions(music_threshold=0.4)
        self.assertAlmostEqual(
            classify_dml.compute_music_ratio(sample_scores, opts.music_threshold),
            audio_classify.music_ratio(cls_scores, opts),
        )
        self.assertEqual(classify_dml.compute_music_ratio([], 0.4), 0.0)

    def test_parse_spans_file_validation(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "spans.json"
            p.write_text("[[0.0, 5.0], [10.0, 12.5]]", encoding="utf-8")
            self.assertEqual(classify_dml.parse_spans_file(p), [(0.0, 5.0), (10.0, 12.5)])

            bad = Path(td) / "bad.json"
            bad.write_text('{"not": "a list"}', encoding="utf-8")
            with self.assertRaises(RuntimeError):
                classify_dml.parse_spans_file(bad)

            rev = Path(td) / "rev.json"
            rev.write_text("[[5.0, 2.0]]", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                classify_dml.parse_spans_file(rev)

    def test_slice_patches_fixed_shape(self):
        short = np.ones(1600, dtype=np.float32) * 0.5
        ps = classify_dml.slice_patches(short)
        self.assertEqual(len(ps), 1)
        self.assertEqual(ps[0].shape, (classify_dml.PATCH_SAMPLES,))
        self.assertEqual(ps[0].dtype, np.float32)
        self.assertAlmostEqual(float(ps[0][1599]), 0.5)
        self.assertAlmostEqual(float(ps[0][1600]), 0.0)

        long_sig = np.zeros(classify_dml.SR * 10, dtype=np.float32)
        ps_long = classify_dml.slice_patches(long_sig)
        self.assertGreaterEqual(len(ps_long), 19)
        for p in ps_long:
            self.assertEqual(p.shape, (classify_dml.PATCH_SAMPLES,))

    def test_gpu_backend_fails_explicitly_without_dml(self):
        class _FakeOrt:
            @staticmethod
            def get_available_providers():
                return ["CPUExecutionProvider"]

        with mock.patch.object(classify_dml, "_load_onnxruntime", return_value=_FakeOrt()):
            with self.assertRaises(RuntimeError) as ctx:
                classify_dml.create_session(Path("dummy.onnx"), "gpu", [])
        self.assertIn("DmlExecutionProvider", str(ctx.exception))

    def test_auto_backend_falls_back_to_cpu_with_warning(self):
        class _FakeSess:
            def get_providers(self):
                return ["CPUExecutionProvider"]

        class _FakeOrt:
            @staticmethod
            def get_available_providers():
                return ["CPUExecutionProvider"]

            @staticmethod
            def InferenceSession(_path, providers=None, sess_options=None):
                del providers, sess_options
                return _FakeSess()

        warns: list[str] = []
        with mock.patch.object(classify_dml, "_load_onnxruntime", return_value=_FakeOrt()):
            _sess, used = classify_dml.create_session(Path("dummy.onnx"), "auto", warns)
        self.assertEqual(used, "cpu")
        self.assertTrue(len(warns) >= 1)

    def test_cli_gpu_backend_exit_1_json_error(self):
        class _FakeOrt:
            @staticmethod
            def get_available_providers():
                return ["CPUExecutionProvider"]

        with tempfile.TemporaryDirectory() as td:
            wav_in = Path(td) / "in.wav"
            _write_pcm16_wav(wav_in, np.zeros(1600, dtype=np.float32), sr=16000)
            fake_model = Path(td) / "yamnet_wave15600.onnx"
            fake_model.write_bytes(b"fake")
            fake_csv = Path(td) / "yamnet_class_map.csv"
            fake_csv.write_text(
                "index,mid,display_name\n0,/m/09x0r,Speech\n24,/m/015lz1,Singing\n132,/m/04rlf,Music\n",
                encoding="utf-8",
            )

            buf: list[str] = []
            with mock.patch.object(classify_dml, "_load_onnxruntime", return_value=_FakeOrt()), \
                 mock.patch.object(
                     classify_dml,
                     "resolve_model",
                     return_value=(fake_model, fake_csv, classify_dml.MODEL_REGISTRY["yamnet-onnx-v1"]),
                 ), \
                 mock.patch.object(classify_dml, "emit_json", side_effect=lambda p: buf.append(json.dumps(p))):
                rc = classify_dml.main([
                    str(wav_in), "--spans", "prescan", "--backend", "gpu", "--json",
                ])
        self.assertEqual(rc, 1)
        self.assertEqual(len(buf), 1)
        parsed = json.loads(buf[0])
        self.assertFalse(parsed["ok"])
        self.assertIn("DmlExecutionProvider", parsed["error"])

    def test_resolve_engine_respects_env(self):
        with mock.patch.dict("os.environ", {"NZ_CAPTION_CLASSIFY": ""}, clear=False):
            self.assertEqual(nzm_classify.resolve_engine(), "nzm")
        with mock.patch.dict("os.environ", {"NZ_CAPTION_CLASSIFY": "nzm"}):
            self.assertEqual(nzm_classify.resolve_engine(), "nzm")
        with mock.patch.dict("os.environ", {"NZ_CAPTION_CLASSIFY": "legacy"}):
            self.assertEqual(nzm_classify.resolve_engine(), "legacy")
        with mock.patch.dict("os.environ", {"NZ_CAPTION_CLASSIFY": "auto"}):
            self.assertEqual(nzm_classify.resolve_engine(), "nzm")
        self.assertEqual(nzm_classify.resolve_engine("nzm"), "nzm")

    def test_to_mono_f32_short_stereo_and_nan_patch(self):
        # Mảng (2, 2) = 2 khung stereo: phải gộp theo axis=1 (kênh), không phải axis=0 (thời gian)
        arr = np.array([[0.2, 0.4], [0.8, 1.0]], dtype=np.float32)
        mono = classify_dml._to_mono_f32(arr)
        self.assertEqual(mono.shape, (2,))
        np.testing.assert_allclose(mono, np.array([0.3, 0.9], dtype=np.float32), atol=1e-6)

        bad = np.array([0.0, np.nan, np.inf, -np.inf, 0.5], dtype=np.float32)
        ps = classify_dml.slice_patches(bad)
        self.assertTrue(np.isfinite(ps[0]).all())

    def test_parse_report(self):
        raw = {
            "ok": True,
            "backend_used": "directml",
            "model": "yamnet-onnx-v1",
            "music_ratio": 0.5,
            "scores": [
                {"start": 0.0, "end": 10.0, "speech": 0.91, "sing": 0.02, "music": 0.1},
                {"start": 30.0, "end": 40.0, "speech": 0.12, "sing": 0.05, "music": 0.85},
            ],
            "warnings": ["w1"],
        }
        scores, ratio, model, backend, warnings = nzm_classify.parse_report(raw)
        self.assertEqual((ratio, model, backend, warnings), (0.5, "yamnet-onnx-v1", "directml", ["w1"]))
        self.assertEqual(len(scores), 2)
        self.assertAlmostEqual(scores[0]["speech"], 0.91)
        with self.assertRaises(RuntimeError):
            nzm_classify.parse_report({"ok": False, "error": "boom"})

    def test_audio_classifier_hook_delegates_to_nzm(self):
        stdout = json.dumps({
            "ok": True,
            "backend_used": "directml",
            "model": "yamnet-onnx-v1",
            "duration": 2.0,
            "music_ratio": 0.0,
            "scores": [
                {"start": 0.0, "end": 2.0, "speech": 0.95, "sing": 0.01, "music": 0.02},
            ],
            "elapsed_ms": 150,
            "warnings": [],
        })
        stderr = '{"stage":"Phân loại âm thanh","progress":0.5}\n{"stage":"Phân loại âm thanh","progress":1.0}\n'
        progress_events: list[float] = []

        audio = 0.2 * np.sin(2.0 * np.pi * 440.0 * np.arange(32000) / 16000.0).astype(np.float32)
        with mock.patch("nzcap.nzm_classify.subprocess.Popen", return_value=_FakeProc(stdout, stderr, 0)) as popen_mock:
            with mock.patch.dict("os.environ", {"NZ_CAPTION_CLASSIFY": "nzm"}):
                self.assertTrue(audio_classify.available())
                clf = audio_classify.AudioClassifier(device="gpu")
                scores = clf.score(audio, [(0.0, 2.0)], progress=lambda p: progress_events.append(p))
                clf.close()

        self.assertTrue(popen_mock.called)
        cmd = popen_mock.call_args.args[0]
        self.assertIn("--spans", cmd)
        self.assertIn("--backend", cmd)
        self.assertIn("gpu", cmd)
        self.assertEqual(len(scores), 1)
        self.assertIsInstance(scores[0], audio_classify.Scores)
        self.assertAlmostEqual(scores[0].speech, 0.95)
        self.assertEqual(scores[0].kind(audio_classify.ClassifyOptions()), "speech")
        self.assertIn(0.5, progress_events)
        self.assertIn(1.0, progress_events)


if __name__ == "__main__":
    unittest.main()
