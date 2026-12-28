"""Unit tests cho adapter nzm_separate và tools/separate_dml.py (nZ_CaptionVideo, M2)."""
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

import separate_dml  # noqa: E402
from nzcap import nzm_separate, separate  # noqa: E402


def _write_pcm16_wav(path: Path, samples: np.ndarray, sr: int = 16000) -> None:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1 if pcm.ndim == 1 else pcm.shape[1])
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


class NzmSeparateCaptionTests(unittest.TestCase):
    def test_find_script_and_python(self):
        script = nzm_separate.find_script()
        self.assertIsNotNone(script)
        self.assertEqual(script.name, "separate_dml.py")
        self.assertIsNotNone(nzm_separate.find_python())

    def test_no_torch_demucs_julius_imported(self):
        # Đảm bảo module separate_dml không kéo PyTorch/Demucs/Julius
        for banned in ("torch", "torchaudio", "demucs", "julius"):
            self.assertNotIn(banned, sys.modules, f"Không được import {banned}")

    def test_stft_istft_roundtrip_accuracy(self):
        n_fft = 7680
        hop = 1024
        dim_t = 256
        chunk_size = hop * (dim_t - 1)
        win = separate_dml.periodic_hann(n_fft)

        rng = np.random.default_rng(42)
        t = np.arange(chunk_size, dtype=np.float32) / 44100.0
        sig_l = 0.4 * np.sin(2.0 * np.pi * 440.0 * t) + 0.1 * rng.standard_normal(chunk_size).astype(np.float32)
        sig_r = 0.3 * np.sin(2.0 * np.pi * 880.0 * t) + 0.1 * rng.standard_normal(chunk_size).astype(np.float32)
        audio = np.stack([sig_l, sig_r], axis=0)

        spec = separate_dml.stft_mdx(audio, n_fft, hop, win)
        self.assertEqual(spec.shape, (2, n_fft // 2 + 1, dim_t))
        recon = separate_dml.istft_mdx(spec, n_fft, hop, win, length=chunk_size)
        self.assertEqual(recon.shape, audio.shape)
        max_err = float(np.max(np.abs(recon - audio)))
        self.assertLess(max_err, 1e-5, f"Sai số roundtrip STFT/iSTFT quá lớn: {max_err}")

    def test_gpu_backend_fails_explicitly_without_dml(self):
        class _FakeOrt:
            @staticmethod
            def get_available_providers():
                return ["CPUExecutionProvider"]

        with mock.patch.object(separate_dml, "_load_onnxruntime", return_value=_FakeOrt()):
            with self.assertRaises(RuntimeError) as ctx:
                separate_dml.create_session(Path("dummy.onnx"), "gpu", [])
        self.assertIn("DmlExecutionProvider", str(ctx.exception))

    def test_cli_gpu_backend_exit_1_json_error(self):
        class _FakeOrt:
            @staticmethod
            def get_available_providers():
                return ["CPUExecutionProvider"]

        with tempfile.TemporaryDirectory() as td:
            wav_in = Path(td) / "in.wav"
            _write_pcm16_wav(wav_in, np.zeros(1600, dtype=np.float32), sr=16000)
            fake_model = Path(td) / "model.onnx"
            fake_model.write_bytes(b"fake")
            out_dir = Path(td) / "out"

            buf: list[str] = []
            with mock.patch.object(separate_dml, "_load_onnxruntime", return_value=_FakeOrt()), \
                 mock.patch.object(separate_dml, "resolve_model", return_value=(fake_model, separate_dml.MODEL_REGISTRY["mdx-vocals-v1"])), \
                 mock.patch.object(separate_dml, "emit_json", side_effect=lambda p: buf.append(json.dumps(p))):
                rc = separate_dml.main([
                    str(wav_in), "--stem", "vocals", "--out-dir", str(out_dir),
                    "--backend", "gpu", "--json",
                ])
        self.assertEqual(rc, 1)
        self.assertEqual(len(buf), 1)
        parsed = json.loads(buf[0])
        self.assertFalse(parsed["ok"])
        self.assertIn("DmlExecutionProvider", parsed["error"])

    def test_resolve_engine_respects_env(self):
        with mock.patch.dict("os.environ", {"NZ_CAPTION_SEPARATE": ""}, clear=False):
            self.assertEqual(nzm_separate.resolve_engine(), "nzm")
        with mock.patch.dict("os.environ", {"NZ_CAPTION_SEPARATE": "nzm"}):
            self.assertEqual(nzm_separate.resolve_engine(), "nzm")
        with mock.patch.dict("os.environ", {"NZ_CAPTION_SEPARATE": "legacy"}):
            self.assertEqual(nzm_separate.resolve_engine(), "legacy")
        self.assertEqual(nzm_separate.resolve_engine("nzm"), "nzm")

    def test_to_stereo_51_preserves_center_channel(self):
        # 5.1 layout: FL, FR, FC, LFE, BL, BR — đặt tín hiệu chỉ ở kênh center (FC=index 2)
        arr = np.zeros((16, 6), dtype=np.float32)
        arr[:, 2] = 0.8
        st = separate_dml._to_stereo(arr)
        self.assertEqual(st.shape, (2, 16))
        self.assertGreater(float(np.max(np.abs(st[0]))), 0.25)
        self.assertGreater(float(np.max(np.abs(st[1]))), 0.25)

    def test_streaming_multiblock_exact_frames_and_no_temp_leftover(self):
        from types import SimpleNamespace

        class _IdentitySess:
            def get_inputs(self):
                return [SimpleNamespace(name="input")]

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            in_wav = td_p / "in.wav"
            out_dir = td_p / "out"
            sr = 44100
            n_frames = int(sr * 1.2)
            t = np.arange(n_frames, dtype=np.float32) / sr
            sig = np.stack([0.2 * np.sin(2 * np.pi * 440 * t), 0.2 * np.sin(2 * np.pi * 660 * t)], axis=1)
            _write_pcm16_wav(in_wav, sig, sr=sr)

            fake_model = td_p / "Kim_Vocal_2.onnx"
            fake_model.write_bytes(b"fake")
            spec = separate_dml.MODEL_REGISTRY["mdx-vocals-v1"]

            def fake_mdx(mix_model, *_args, **_kwargs):
                # Trả về 0.5 * mix kèm NaN ở 1 mẫu để kiểm lọc NaN/Inf
                out = mix_model * 0.5
                out[0, 10] = np.nan
                return out

            with mock.patch.object(separate_dml, "resolve_model", return_value=(fake_model, spec)), \
                 mock.patch.object(separate_dml, "create_session", return_value=(_IdentitySess(), "cpu", "CPU")), \
                 mock.patch.object(separate_dml, "run_mdx_block", side_effect=fake_mdx):
                rep = separate_dml.separate_file(
                    in_wav, out_dir, stem="both", model_arg=None, sr_out=16000, mono=True,
                    block_s=0.4, context_s=0.3, overlap=0.25, audio_index=0, backend="cpu", models_dir=td_p,
                )

            self.assertTrue(rep["ok"])
            self.assertEqual(list(out_dir.glob("*.part.wav")), [])
            expected_frames = int(round((n_frames / sr) * 16000))
            for k in ("vocals", "music"):
                with wave.open(rep["outputs"][k], "rb") as wf:
                    self.assertEqual(wf.getnchannels(), 1)
                    self.assertEqual(wf.getframerate(), 16000)
                    self.assertEqual(wf.getnframes(), expected_frames)

    def test_parse_report(self):
        raw = {
            "ok": True,
            "backend_used": "directml",
            "model": "mdx-vocals-v1",
            "sample_rate": 16000,
            "outputs": {"vocals": "D:/tmp/vocals.wav"},
        }
        outputs, sr, model, backend = nzm_separate.parse_report(raw)
        self.assertEqual((sr, model, backend), (16000, "mdx-vocals-v1", "directml"))
        self.assertEqual(outputs["vocals"], Path("D:/tmp/vocals.wav"))
        with self.assertRaises(RuntimeError):
            nzm_separate.parse_report({"ok": False, "error": "boom"})

    def test_separate_vocals_nzm_streams_progress_and_loads_mono_f32(self):
        with tempfile.TemporaryDirectory() as td:
            voc_wav = Path(td) / "nzm_sep" / "vocals.wav"
            voc_wav.parent.mkdir(parents=True, exist_ok=True)
            expected = 0.25 * np.sin(2.0 * np.pi * 220.0 * np.arange(1600) / 16000.0).astype(np.float32)
            _write_pcm16_wav(voc_wav, expected, sr=16000)

            stdout = json.dumps({
                "ok": True,
                "backend_used": "directml",
                "model": "mdx-vocals-v1",
                "sample_rate": 16000,
                "outputs": {"vocals": str(voc_wav)},
                "duration": 0.1,
                "elapsed_ms": 120,
                "warnings": [],
            })
            stderr = '{"stage":"Tách giọng","progress":0.4}\n{"stage":"Hoàn tất","progress":1.0}\n'
            progress_events: list[float] = []

            with mock.patch("nzcap.nzm_separate.subprocess.Popen", return_value=_FakeProc(stdout, stderr, 0)) as popen_mock:
                with mock.patch.dict("os.environ", {"NZ_CAPTION_SEPARATE": "nzm"}):
                    arr = separate.separate_vocals(
                        __file__, td, audio_index=0, device="auto",
                        progress=lambda p: progress_events.append(p),
                    )
            self.assertTrue(popen_mock.called)
            cmd = popen_mock.call_args.args[0]
            self.assertIn("--mono", cmd)
            self.assertIn("16000", cmd)
            self.assertEqual(arr.dtype, np.float32)
            self.assertEqual(arr.ndim, 1)
            self.assertEqual(len(arr), 1600)
            self.assertLess(float(np.max(np.abs(arr - expected))), 2e-4)
            self.assertIn(0.4, progress_events)
            self.assertIn(1.0, progress_events)


if __name__ == "__main__":
    unittest.main()
