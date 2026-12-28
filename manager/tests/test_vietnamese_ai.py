"""Unit tests offline cho NZM 0.4 Vietnamese AI (V0/V1/V2/V3) — 0% PyTorch / 0 GPU / 0 ResourceWarning."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unicodedata
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np

MANAGER_DIR = Path(__file__).resolve().parent.parent
MEDIA_ROOT = MANAGER_DIR.parent
SHARED_CODE = MEDIA_ROOT / "shared_code"
TOOLS_DIR = MEDIA_ROOT / "tools"

for _p in (str(SHARED_CODE), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from nz_media_sdk.project import NzmProject  # noqa: E402
from nz_media_sdk.vietnamese_ai import (  # noqa: E402
    CharacterVoiceLibrary,
    align_transcript_to_script,
    analyze_scene_visuals,
    apply_pronunciation_dict,
    build_asr_hotwords,
    check_subtitle_layout,
    compare_asr_models,
    compute_wer,
    diarize_segments_lightweight,
    fit_speech_duration,
    flag_low_confidence_segments,
    format_tts_utterance,
    redecode_flagged_segments,
    suggest_camera_moves,
)


def _write_synth_wav(path: Path, parts: list[tuple[float, float, float]], sr: int = 16000) -> None:
    """Tạo file WAV 16-bit mono từ danh sách (duration_s, freq_hz, amp)."""
    chunks: list[np.ndarray] = []
    for dur_s, freq_hz, amp in parts:
        n = int(round(dur_s * sr))
        t = np.arange(n, dtype=np.float32) / sr
        sig = amp * (
            0.7 * np.sin(2.0 * np.pi * freq_hz * t)
            + 0.3 * np.sin(2.0 * np.pi * (freq_hz * 2.0) * t)
        )
        chunks.append(sig.astype(np.float32))
    full = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
    pcm16 = (np.clip(full, -1.0, 1.0) * 32767.0).round().astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())


class TestV0AsrQuality(unittest.TestCase):
    def test_build_asr_hotwords_dedup_nfc_and_truncate(self):
        nfd_term = unicodedata.normalize("NFD", "Lâm Phong")
        glossary = {
            "Lâm Phong": "Lâm Phong",
            "nZ Media": ["nZ Media", "Huyền Thiên Kiếm"],
            "ignored_num": 123,
            "nested": {"Thanh Vân": "Thanh Vân Tông"},
        }
        extra = [nfd_term, "lâm phong", "Hà Nội", "Đà Nẵng"]
        hw = build_asr_hotwords(glossary, extra, max_chars=240)
        parts = [p.strip() for p in hw.split(",")]
        self.assertEqual(
            parts,
            ["Lâm Phong", "nZ Media", "Huyền Thiên Kiếm", "Thanh Vân", "Thanh Vân Tông", "Hà Nội", "Đà Nẵng"],
        )
        # NFC normalized
        self.assertEqual(hw, unicodedata.normalize("NFC", hw))

        # Truncation cleanly on term boundary
        short_hw = build_asr_hotwords(glossary, extra, max_chars=22)
        self.assertLessEqual(len(short_hw), 22)
        self.assertEqual(short_hw, "Lâm Phong, nZ Media")

        self.assertEqual(build_asr_hotwords(glossary, extra, max_chars=0), "")
        self.assertEqual(build_asr_hotwords(None, None), "")

    def test_flag_low_confidence_inline_and_extras(self):
        segments = [
            {"id": "seg_0", "start": 0.0, "end": 2.0, "text": "Câu tốt", "avg_logprob": -0.25, "no_speech_prob": 0.05},
            {"id": "seg_1", "start": 2.0, "end": 4.0, "text": "Mờ quá", "avg_logprob": -0.95},
            {"id": "seg_2", "start": 4.0, "end": 6.0, "text": "Ồn", "no_speech_prob": 0.85, "compression_ratio": 2.9},
            {"id": "seg_3", "start": 6.0, "end": 8.0, "text": "Từ yếu"},
            {"id": "seg_4", "start": 8.0, "end": 9.0, "text": "   "},
            # No ASR metrics at all -> should NOT be falsely flagged
            {"id": "seg_5", "start": 9.0, "end": 11.0, "dst_text": "Không có metric"},
        ]
        extras = {
            "seg_3": {
                "avg_logprob": -0.3,
                "words": [{"word": "Từ", "prob": 0.9}, {"word": "yếu", "prob": 0.42}],
            }
        }
        flagged = flag_low_confidence_segments(segments, segment_extras=extras)
        ids = [f["id"] for f in flagged]
        self.assertEqual(ids, ["seg_1", "seg_2", "seg_3", "seg_4"])
        self.assertTrue(any("low_avg_logprob" in r for r in flagged[0]["reasons"]))
        self.assertTrue(any("high_no_speech" in r for r in flagged[1]["reasons"]))
        self.assertTrue(any("high_compression" in r for r in flagged[1]["reasons"]))
        self.assertTrue(any("low_word_prob" in r for r in flagged[2]["reasons"]))
        self.assertIn("empty_text", flagged[3]["reasons"])

    def test_redecode_flagged_segments_only_flagged_and_immutable(self):
        segments = [
            {"id": "s0", "start": 0.0, "end": 2.0, "text": "Ổn rồi", "avg_logprob": -0.20},
            {"id": "s1", "start": 2.0, "end": 4.5, "text": "Lam Phong", "avg_logprob": -0.90},
            {"id": "s2", "start": 4.5, "end": 6.0, "text": "Câu tệ hơn", "avg_logprob": -0.80},
            {"id": "s3", "start": 6.0, "end": 7.0, "text": "", "avg_logprob": -1.10},
        ]
        orig = copy.deepcopy(segments)
        calls: list[tuple[float, float, str, str]] = []

        def fake_redecode(audio_path: Path, start: float, end: float, model: str, hotwords: str):
            calls.append((start, end, model, hotwords))
            if abs(start - 2.0) < 1e-6:
                return {"text": "Lâm Phong", "avg_logprob": -0.30}
            if abs(start - 4.5) < 1e-6:
                # Worse score -> should NOT overwrite
                return {"text": "Vẫn tệ", "avg_logprob": -1.20}
            return {"text": "Xin chào", "avg_logprob": -0.40}

        res = redecode_flagged_segments(
            "dummy.wav",
            segments,
            redecode_fn=fake_redecode,
            fallback_model="large-v3-turbo-q5",
            hotwords="Lâm Phong",
        )
        # Input not mutated
        self.assertEqual(segments, orig)
        # Only flagged segments (s1, s2, s3) called
        self.assertEqual([c[0] for c in calls], [2.0, 4.5, 6.0])
        self.assertEqual(res["total_flagged"], 3)
        self.assertEqual(res["updated_count"], 2)
        self.assertEqual(res["segments"][0]["text"], "Ổn rồi")
        self.assertEqual(res["segments"][1]["text"], "Lâm Phong")
        self.assertAlmostEqual(res["segments"][1]["avg_logprob"], -0.30)
        self.assertEqual(res["segments"][2]["text"], "Câu tệ hơn")
        self.assertEqual(res["segments"][3]["text"], "Xin chào")

    def test_compute_wer_and_compare_asr_models(self):
        ref = "Xin chào, tôi là Lâm Phong!"
        hyp_exact = "xin chào tôi là lâm phong."
        m0 = compute_wer(ref, hyp_exact)
        self.assertEqual(m0["wer"], 0.0)
        self.assertEqual(m0["cer"], 0.0)
        self.assertEqual(m0["substitutions"], 0)
        self.assertEqual(m0["deletions"], 0)
        self.assertEqual(m0["insertions"], 0)

        # NFD reference matches NFC hypothesis
        m_nfd = compute_wer(unicodedata.normalize("NFD", ref), hyp_exact)
        self.assertEqual(m_nfd["wer"], 0.0)

        m1 = compute_wer("tôi đi Hà Nội hôm nay", "tôi đi Hà Nội")
        self.assertEqual(m1["deletions"], 2)
        self.assertEqual(m1["ref_words"], 6)
        self.assertAlmostEqual(m1["wer"], 2 / 6, places=5)

        summary = compare_asr_models([
            {"clip_id": "1", "reference": ref, "model": "fast", "hypothesis": "xin chào tôi là lam phong", "audio_s": 2.0, "elapsed_s": 0.2},
            {"clip_id": "1", "reference": ref, "model": "turbo", "hypothesis": hyp_exact, "audio_s": 2.0, "elapsed_s": 0.6},
        ])
        self.assertGreater(summary["fast"]["mean_wer"], summary["turbo"]["mean_wer"])
        self.assertAlmostEqual(summary["fast"]["mean_rtf"], 0.1, places=5)
        self.assertAlmostEqual(summary["turbo"]["mean_rtf"], 0.3, places=5)
        self.assertEqual(summary["turbo"]["count"], 1)


class TestV1DiarizationAndAlignment(unittest.TestCase):
    def test_diarize_segments_lightweight_separates_two_synthetic_speakers(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "two_speakers.wav"
            # SPK_0 (180 Hz) and SPK_1 (1400 Hz) alternating
            _write_synth_wav(wav_path, [
                (0.6, 180.0, 0.5),
                (0.6, 1400.0, 0.5),
                (0.6, 185.0, 0.5),
                (0.6, 1380.0, 0.5),
            ])
            segments = [
                {"id": "0", "start": 0.0, "end": 0.6, "text": "A1"},
                {"id": "1", "start": 0.6, "end": 1.2, "text": "B1"},
                {"id": "2", "start": 1.2, "end": 1.8, "text": "A2"},
                {"id": "3", "start": 1.8, "end": 2.4, "text": "B2"},
            ]
            orig = copy.deepcopy(segments)
            out1 = diarize_segments_lightweight(wav_path, segments, num_speakers=2)
            out2 = diarize_segments_lightweight(wav_path, segments, num_speakers=2)
            self.assertEqual(segments, orig)
            self.assertEqual([s["speaker"] for s in out1], ["SPK_0", "SPK_1", "SPK_0", "SPK_1"])
            # Deterministic across runs
            self.assertEqual(out1, out2)

    def test_diarize_graceful_fallback(self):
        segs = [{"id": "0", "start": 0.0, "end": 1.0, "text": "Hi"}, {"id": "1", "start": 1.0, "end": 2.0, "speaker": "An"}]
        out = diarize_segments_lightweight(None, segs)
        self.assertEqual(out[0]["speaker"], "SPK_0")
        self.assertEqual(out[1]["speaker"], "An")
        out_missing = diarize_segments_lightweight("does_not_exist.wav", segs)
        self.assertEqual(out_missing[0]["speaker"], "SPK_0")

    def test_align_transcript_to_script_fixes_proper_noun_and_preserves_timestamps(self):
        segments = [
            {"id": "s0", "start": 1.25, "end": 3.75, "dst_text": "Xin chào tôi là Lam Phong đến từ Hà Nội", "text": "Xin chào tôi là Lam Phong đến từ Hà Nội"},
            {"id": "s1", "start": 4.00, "end": 6.20, "dst_text": "Đoạn rác không khớp gì cả xyz 999"},
            {"id": "s2", "start": 6.50, "end": 9.10, "dst_text": "Hôm nay chúng ta học về Huyên Thiên Kiếm"},
        ]
        orig = copy.deepcopy(segments)
        script_lines = [
            "Xin chào, tôi là Lâm Phong đến từ Hà Nội.",
            "Hôm nay chúng ta học về Huyền Thiên Kiếm.",
        ]
        aligned = align_transcript_to_script(segments, script_lines, min_similarity=0.42)
        self.assertEqual(segments, orig)

        self.assertTrue(aligned[0]["alignment"]["applied"])
        self.assertEqual(aligned[0]["alignment"]["script_index"], 0)
        self.assertEqual(aligned[0]["dst_text"], script_lines[0])
        self.assertEqual(aligned[0]["text"], script_lines[0])
        self.assertEqual((aligned[0]["start"], aligned[0]["end"]), (1.25, 3.75))

        self.assertFalse(aligned[1]["alignment"]["applied"])
        self.assertEqual(aligned[1]["dst_text"], "Đoạn rác không khớp gì cả xyz 999")

        self.assertTrue(aligned[2]["alignment"]["applied"])
        self.assertEqual(aligned[2]["alignment"]["script_index"], 1)
        self.assertEqual(aligned[2]["dst_text"], script_lines[1])
        self.assertEqual((aligned[2]["start"], aligned[2]["end"]), (6.50, 9.10))


class TestV2TtsVoicesAndTiming(unittest.TestCase):
    def test_apply_pronunciation_dict_longest_first_and_unicode_boundary(self):
        prons = {
            "AI": "ây ai",
            "OpenAI": "âu pần ây ai",
            "nZ Media": "en zét mê đi a",
            "nZ": "en zét",
            "Đông": "đôông",
        }
        src = "Dùng OpenAI và AI trên nZ Media của nZ, đi Đông nhưng đừng sửa Đôngđô hoặc aib."
        out = apply_pronunciation_dict(src, prons)
        self.assertEqual(
            out,
            "Dùng âu pần ây ai và ây ai trên en zét mê đi a của en zét, đi đôông nhưng đừng sửa Đôngđô hoặc aib.",
        )

    def test_format_tts_utterance(self):
        u = format_tts_utterance(
            "Chào mừng đến với nZ Media!",
            emotion="excited",
            pause_before_ms=150,
            pause_after_ms=300,
            pronunciations={"nZ Media": "en zét mê đi a"},
            speed=1.0,
        )
        self.assertEqual(u["text"], "Chào mừng đến với en zét mê đi a!")
        self.assertEqual(u["original_text"], "Chào mừng đến với nZ Media!")
        self.assertEqual(u["tone"], "hao_hung")
        self.assertAlmostEqual(u["speed"], 1.10, places=4)
        self.assertEqual(u["pause_before_ms"], 150)
        self.assertEqual(u["pause_after_ms"], 300)

        u_fb = format_tts_utterance("Xin chào", emotion="unknown_emo")
        self.assertEqual(u_fb["emotion"], "neutral")
        self.assertEqual(u_fb["tone"], "goc")

    def test_fit_speech_duration_clamp_and_overflow(self):
        # Within bounds
        ok = fit_speech_duration(2.2, 2.0)
        self.assertAlmostEqual(ok["clamped_speed"], 1.10, places=4)
        self.assertAlmostEqual(ok["overflow_s"], 0.0, places=4)
        self.assertFalse(ok["needs_shorten"])
        self.assertEqual(ok["warning"], "")

        # Too fast -> clamped to min_speed 0.90
        slow = fit_speech_duration(1.0, 2.0)
        self.assertAlmostEqual(slow["clamped_speed"], 0.90, places=4)
        self.assertFalse(slow["needs_shorten"])

        # Too long -> clamped to max_speed 1.18 + overflow warning
        long_ = fit_speech_duration(3.5, 2.0)
        self.assertAlmostEqual(long_["clamped_speed"], 1.18, places=4)
        self.assertTrue(long_["needs_shorten"])
        self.assertGreater(long_["overflow_s"], 0.9)
        self.assertTrue(bool(long_["warning"]))

    def test_character_voice_library_persistence_in_nzmproject(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "demo.nzmproject"
            proj = NzmProject.create(pdir, name="Demo")
            lib = CharacterVoiceLibrary(proj)
            lib.upsert_character(
                "lam_phong",
                name="Lâm Phong",
                voice_id="thien_minh",
                tone="tram",
                speed=1.05,
                default_emotion="serious",
                notes="Nhân vật chính",
            )
            lib.set_pronunciation("nZ Media", "en zét mê đi a")
            proj.save()

            reopened = NzmProject.open(pdir)
            lib2 = CharacterVoiceLibrary(reopened)
            chars = lib2.list_characters()
            self.assertIn("lam_phong", chars)
            resolved = lib2.resolve_voice("lâm phong")
            self.assertTrue(resolved["matched"])
            self.assertEqual(resolved["voice_id"], "thien_minh")
            self.assertEqual(resolved["tone"], "tram")

            fallback = lib2.resolve_voice("Người lạ", default_voice="ngoc_huyen")
            self.assertFalse(fallback["matched"])
            self.assertEqual(fallback["voice_id"], "ngoc_huyen")

            self.assertEqual(lib2.get_pronunciations(), {"nZ Media": "en zét mê đi a"})
            self.assertEqual(reopened.glossary.get("nZ Media"), "en zét mê đi a")


class TestV3SubtitleQaCameraAndVision(unittest.TestCase):
    def test_check_subtitle_layout_catches_all_issue_types(self):
        segments = [
            {
                "id": "good",
                "start": 0.0,
                "end": 2.0,
                "text": "Phụ đề ngắn gọn",
            },
            {
                "id": "bad_lines_and_width",
                "start": 1.5,  # overlaps with "good" by 0.5s
                "end": 4.0,
                "text": (
                    "Dòng thứ nhất này cực kỳ dài vượt quá bốn mươi hai ký tự và cả khung an toàn!\n"
                    "Dòng thứ hai\n"
                    "Dòng thứ ba"
                ),
            },
        ]
        cover_boxes = [{"x": 0.40, "y": 0.85, "w": 0.20, "h": 0.10}]
        qa = check_subtitle_layout(
            segments,
            width=1920,
            height=1080,
            font_size_px=52,
            y_norm=0.90,
            safe_margin_pct=0.06,
            max_chars_per_line=42,
            max_lines=2,
            cover_boxes=cover_boxes,
        )
        self.assertFalse(qa["ok"])
        types = {iss["type"] for iss in qa["issues"]}
        self.assertIn("line_count_overflow", types)
        self.assertIn("line_width_overflow", types)
        self.assertIn("safe_margin_violation", types)
        self.assertIn("timestamp_overlap", types)
        self.assertIn("cover_box_occlusion", types)

        # Clean case
        clean_qa = check_subtitle_layout(
            [
                {"id": "c1", "start": 0.0, "end": 2.0, "text": "Xin chào các bạn"},
                {"id": "c2", "start": 2.1, "end": 4.0, "text": "Hôm nay trời đẹp"},
            ],
            y_norm=0.85,
        )
        self.assertTrue(clean_qa["ok"])
        self.assertEqual(clean_qa["issue_count"], 0)

    def test_suggest_camera_moves(self):
        scenes = [
            {"id": "sc_action", "segment_ids": ["s1"]},
            {"id": "sc_dialog", "segment_ids": ["s2", "s3"]},
            {"id": "sc_empty", "segment_ids": []},
            {"id": "sc_slow", "segment_ids": ["s4"]},
        ]
        segments = [
            {"id": "s1", "start": 0.0, "end": 2.0, "speaker": "A", "text": "Cẩn thận! Mau chạy đi! Nhanh lên!"},
            {"id": "s2", "start": 2.0, "end": 4.0, "speaker": "A", "text": "Anh có nghe thấy gì không"},
            {"id": "s3", "start": 4.0, "end": 6.0, "speaker": "B", "text": "Tôi nghe rõ rồi"},
            {"id": "s4", "start": 6.0, "end": 14.0, "speaker": "A", "text": "Chiều hoàng hôn buông xuống thật chậm"},
        ]
        moves = {m["scene_id"]: m for m in suggest_camera_moves(scenes, segments)}
        self.assertEqual(moves["sc_action"]["move"], "zoom_in")
        self.assertEqual(moves["sc_dialog"]["move"], "pan_lr")
        self.assertEqual(moves["sc_empty"]["move"], "ken_burns")
        self.assertEqual(moves["sc_slow"]["move"], "ken_burns")

    def test_analyze_scene_visuals_with_injected_vision_fn(self):
        def fake_vision(path: Path, prompt: str) -> dict:
            self.assertEqual(path.name, "frame_01.png")
            self.assertTrue(bool(prompt))
            return {
                "panels": [{"id": 1, "box": [0, 0, 1, 1]}],
                "characters": ["Lâm Phong", "Tiểu Vũ"],
                "active_speaker": "Lâm Phong",
                "subtitle_occluded": True,
                "camera_hint": "ZOOM_IN",
            }

        res = analyze_scene_visuals("frame_01.png", vision_fn=fake_vision)
        self.assertEqual(len(res["panels"]), 1)
        self.assertEqual(res["characters"], ["Lâm Phong", "Tiểu Vũ"])
        self.assertEqual(res["active_speaker"], "Lâm Phong")
        self.assertTrue(res["subtitle_occluded"])
        self.assertEqual(res["camera_hint"], "zoom_in")


class TestToolsIntegration(unittest.TestCase):
    def test_bench_asr_wer_self_test_subprocess(self):
        script = TOOLS_DIR / "bench_asr_wer.py"
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "report.json"
            out_md = Path(tmp) / "report.md"
            proc = subprocess.run(
                [sys.executable, str(script), "--self-test", "--out-json", str(out_json), "--out-md", str(out_md)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["self_test"])
            self.assertIn("small-q5", payload["models"])
            self.assertIn("large-v3-turbo-q5", payload["models"])
            self.assertTrue(out_json.is_file())
            self.assertTrue(out_md.is_file())
            md_txt = out_md.read_text(encoding="utf-8")
            self.assertIn("large-v3-turbo-q5", md_txt)

    def test_tts_dml_pronunciation_hook(self):
        import tts_dml  # noqa: PLC0415

        res = tts_dml._apply_pronunciations("Dùng nZ Media và AI ngay", {"nZ Media": "en zét mê đi a", "AI": "ây ai"})
        self.assertEqual(res, "Dùng en zét mê đi a và ây ai ngay")

        with tempfile.TemporaryDirectory() as tmp:
            pj = Path(tmp) / "prons.json"
            pj.write_text(json.dumps({"nZ Media": "en zét mê đi a"}, ensure_ascii=False), encoding="utf-8")
            loaded = tts_dml._load_pronunciation_json(str(pj))
            self.assertEqual(loaded, {"nZ Media": "en zét mê đi a"})

        # Verify parser accepts --pronunciation-json
        args = tts_dml.build_parser().parse_args(["Xin chào", "--out", "a.wav", "--pronunciation-json", "p.json"])
        self.assertEqual(args.pronunciation_json, "p.json")

        # Verify serve-stdio passes pronunciations into mgr.synth_to_file
        captured: dict = {}

        def fake_synth(**kwargs):
            captured.update(kwargs)
            return {"ok": True, "out": str(kwargs["out_path"]), "torch_loaded": False}

        mgr = tts_dml.TtsManager()
        import io  # noqa: PLC0415
        fake_in = io.StringIO(
            json.dumps({
                "op": "synth",
                "text": "Chào nZ Media",
                "out": "out.wav",
                "pronunciations": {"nZ Media": "en zét mê đi a"},
            }) + "\n" + json.dumps({"op": "quit"}) + "\n"
        )
        fake_out = io.StringIO()
        with mock.patch.object(mgr, "synth_to_file", side_effect=fake_synth), \
             mock.patch.object(sys, "stdin", fake_in), \
             mock.patch.object(sys, "stdout", fake_out):
            rc = tts_dml.run_serve_stdio(mgr, idle_unload_s=90.0)
        self.assertEqual(rc, 0)
        self.assertEqual(captured["pronunciations"], {"nZ Media": "en zét mê đi a"})

    def test_zero_torch_loaded(self):
        self.assertNotIn("torch", sys.modules)


if __name__ == "__main__":
    unittest.main()
