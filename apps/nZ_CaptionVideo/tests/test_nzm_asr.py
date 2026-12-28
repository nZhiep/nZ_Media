"""Unit tests cho adapter nzm_asr trong nZ_CaptionVideo (M1)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nzcap import nzm_asr, nzm_render  # noqa: E402


class NzmAsrCaptionTests(unittest.TestCase):
    def test_find_nzm_resolves_workspace_dist(self):
        exe = nzm_render.find_nzm(refresh=True)
        self.assertIsNotNone(exe)
        self.assertEqual(exe.name.lower(), "nzm.exe")

    def test_parse_report_maps_vietnamese_words(self):
        raw = {
            "ok": True,
            "backend_used": "cpu",
            "model": "small-q5",
            "language": "vi",
            "segments": [
                {
                    "start": 0.1,
                    "end": 1.4,
                    "text": "Cho mình ngủ thêm.",
                    "avg_logprob": -0.15,
                    "no_speech_prob": 0.02,
                    "compression_ratio": 1.1,
                    "words": [
                        {"start": 0.15, "end": 0.32, "word": "Cho", "probability": 0.96},
                        {"start": 0.32, "end": 0.58, "word": "mình", "probability": 0.94},
                    ],
                }
            ],
        }
        segs, lang, model, backend = nzm_asr.parse_report(raw)
        self.assertEqual((lang, model, backend), ("vi", "small-q5", "cpu"))
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0].text, "Cho mình ngủ thêm.")
        self.assertEqual(segs[0].words[1].text, "mình")
        self.assertAlmostEqual(segs[0].words[1].prob, 0.94, places=2)

    def test_resolve_engine_respects_env(self):
        with mock.patch.dict("os.environ", {}, clear=False):
            import os
            os.environ.pop(nzm_asr.ENV_ASR_ENGINE, None)
            self.assertEqual(nzm_asr.resolve_engine(), "nzm")
        with mock.patch.dict("os.environ", {"NZ_CAPTION_ASR": "nzm"}):
            self.assertEqual(nzm_asr.resolve_engine(), "nzm")
        with mock.patch.dict("os.environ", {"NZ_CAPTION_ASR": "legacy"}):
            self.assertEqual(nzm_asr.resolve_engine(), "legacy")
        self.assertEqual(nzm_asr.resolve_engine("nzm"), "nzm")

    def test_transcribe_nzm_runs_classify_and_separate(self):
        import tempfile
        import wave
        import numpy as np
        from nzcap import transcribe as nz_transcribe
        from nzcap.project import Segment, Word

        with tempfile.TemporaryDirectory() as td:
            video_p = Path(td) / "demo.mp4"
            video_p.write_bytes(b"fake")

            def fake_extract(_v, wav_path, _idx, _dur, progress=None):
                del progress
                pcm = (np.zeros(16000 * 2, dtype=np.int16)).tobytes()
                with wave.open(wav_path, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(pcm)

            class _FakeInfo:
                audio = True
                duration = 2.0

            class _FakeClf:
                def __init__(self, device="auto"):
                    self.device = device
                    self.closed = False
                    self.calls = 0

                def score(self, audio, spans, batch_size=16, progress=None):
                    del audio, batch_size, progress
                    self.calls += 1
                    from nzcap.audio_classify import Scores
                    return [Scores(s, e, 0.05, 0.0, 0.9) for s, e in spans]

                def close(self):
                    self.closed = True

            fake_clf = _FakeClf()
            fake_seg = Segment(start=0.0, end=1.5, text="Xin chào", words=[Word(0.1, 0.5, "Xin", 0.95)])

            with mock.patch.dict("os.environ", {"NZ_CAPTION_ASR": "nzm", "NZ_CAPTION_CLASSIFY": "nzm", "NZ_CAPTION_SEPARATE": "nzm"}), \
                 mock.patch.object(nz_transcribe.media, "probe", return_value=_FakeInfo()), \
                 mock.patch.object(nz_transcribe.media, "extract_audio", side_effect=fake_extract), \
                 mock.patch.object(nz_transcribe.ac, "available", return_value=True), \
                 mock.patch.object(nz_transcribe.ac, "AudioClassifier", return_value=fake_clf), \
                 mock.patch.object(nz_transcribe.sep, "available", return_value=True), \
                 mock.patch.object(nz_transcribe.sep, "separate_vocals", return_value=np.zeros(16000 * 2, dtype=np.float32)) as sep_mock, \
                 mock.patch.object(nz_transcribe.nzm_asr, "transcribe_nzm", return_value=([fake_seg], "vi", "small-q5", "cpu")) as asr_mock:
                tr = nz_transcribe.transcribe(str(video_p))

            self.assertTrue(tr.classified)
            self.assertTrue(tr.separated)
            self.assertAlmostEqual(tr.music_ratio, 1.0)
            self.assertTrue(sep_mock.called)
            self.assertTrue(asr_mock.called)
            self.assertTrue(str(asr_mock.call_args.args[0]).endswith("vocals_16k.wav"))
            self.assertEqual(fake_clf.calls, 2)
            self.assertTrue(fake_clf.closed)
            self.assertEqual(tr.segments[0].kind, "music")

    def test_transcribe_nzm_streams_progress_and_parses_json(self):
        class _Stream:
            def __init__(self, text: str):
                self._lines = text.splitlines(True)

            def __iter__(self):
                return iter(self._lines)

            def read(self):
                return "".join(self._lines)

            def close(self):
                pass

        class _Proc:
            def __init__(self):
                self.stdout = _Stream(json.dumps({
                    "ok": True,
                    "backend_used": "cpu",
                    "model": "small-q5",
                    "language": "vi",
                    "segments": [{"start": 0.0, "end": 1.0, "text": "Xin chào", "words": []}],
                }))
                self.stderr = _Stream('{"stage":"Nhận dạng lời nói","progress":0.5}\n')

            def wait(self):
                return 0

            def poll(self):
                return 0

            def terminate(self):
                pass

            def kill(self):
                pass

        events = []
        with mock.patch.object(nzm_render, "find_nzm", return_value=Path("nzm.exe")), \
             mock.patch("nzcap.nzm_asr.subprocess.Popen", return_value=_Proc()):
            segs, lang, model, backend = nzm_asr.transcribe_nzm(
                __file__, status=lambda st, p: events.append((st, p))
            )
        self.assertEqual((len(segs), lang, model, backend), (1, "vi", "small-q5", "cpu"))
        self.assertEqual(segs[0].text, "Xin chào")
        self.assertIn(("Nhận dạng lời nói", 0.5), events)


if __name__ == "__main__":
    unittest.main()
