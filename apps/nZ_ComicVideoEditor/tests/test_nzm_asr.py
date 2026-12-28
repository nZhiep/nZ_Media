"""Unit tests cho adapter nzm_asr trong nZ_ComicVideoEditor (M1)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nzcomic import nzm_asr, nzm_render, transcribe  # noqa: E402


class NzmAsrComicTests(unittest.TestCase):
    def test_find_nzm_resolves_workspace_dist(self):
        exe = nzm_render.find_nzm(refresh=True)
        self.assertIsNotNone(exe)
        self.assertEqual(exe.name.lower(), "nzm.exe")

    def test_resolve_engine_defaults_nzm_and_allows_legacy_rollback(self):
        import os
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(nzm_asr.ENV_ASR_ENGINE, None)
            self.assertEqual(nzm_asr.resolve_engine(), "nzm")
        with mock.patch.dict(os.environ, {nzm_asr.ENV_ASR_ENGINE: "legacy"}):
            self.assertEqual(nzm_asr.resolve_engine(), "legacy")

    def test_parse_report_dicts_handles_vietnamese(self):
        raw = {
            "ok": True,
            "backend_used": "cpu",
            "model": "small-q5",
            "duration": 1.4,
            "segments": [
                {
                    "start": 0.1,
                    "end": 1.3,
                    "text": "Cho mình ngủ thêm chút nữa.",
                    "words": [
                        {"start": 0.15, "end": 0.35, "word": "Cho"},
                        {"start": 0.35, "end": 0.60, "word": "mình"},
                    ],
                }
            ],
        }
        segs, model, backend, dur = nzm_asr.parse_report_dicts(raw)
        self.assertEqual((model, backend, dur), ("small-q5", "cpu", 1.4))
        self.assertEqual(segs[0]["words"][1]["word"], "mình")

    def test_transcribe_voiceover_uses_nzm_without_torch(self):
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
                    "duration": 2.0,
                    "segments": [{
                        "start": 0.0,
                        "end": 1.5,
                        "text": "Xin chào bạn.",
                        "words": [{"start": 0.0, "end": 0.4, "word": "Xin"}],
                    }],
                }))
                self.stderr = _Stream("")

            def wait(self):
                return 0

            def poll(self):
                return 0

            def terminate(self):
                pass

            def kill(self):
                pass

        with mock.patch.object(nzm_render, "find_nzm", return_value=Path("nzm.exe")), \
             mock.patch("nzcomic.nzm_asr.subprocess.Popen", return_value=_Proc()):
            res = transcribe.transcribe_voiceover(
                __file__, audio_samples_16k=None, duration=2.0, asr_engine="nzm", use_cache=False
            )
        self.assertEqual(res.device, "cpu")
        self.assertEqual(res.model, "small-q5")
        self.assertEqual(res.segments[0].text, "Xin chào bạn.")
        self.assertEqual(res.segments[0].words[0].word, "Xin")


if __name__ == "__main__":
    unittest.main()
