"""Regression & acceptance tests cho toàn bộ 3 lỗi P0 của Codex V6 (`NZM_REVIEW_ANTIGRAVITY_V6.md`):
- P0.1: Xuất `voiced -> silent -> voiced` trên cùng dự án cho ra có tiếng -> không có luồng audio -> có tiếng;
        giữ tài sản giọng gốc và từ chối nghiệm thu nếu bản silent vẫn có audio.
- P0.2: Ánh xạ đúng tên nhân vật trong `proj.characters` -> `voice_id`, báo lỗi rõ theo câu khi trùng/thiếu/sai giọng
        (không bị `vieneu` che lỗi gốc), và không ghi đè MP4 tốt trước đó bằng bản không tiếng.
- P0.3: Khi FFmpeg không nằm trên PATH, xuất WAV PCM16 trực tiếp hoặc qua `imageio_ffmpeg`, từ chối ghi MP3 dưới đuôi `.wav`,
        và tự phát hiện + tổng hợp lại các file `.wav` cũ sai định dạng.
- Bài nghiệm thu tích hợp TTS thật (0% CUDA / 0% mock TTS) trên kho mẫu có tên nhân vật, chạy `voiced -> silent -> voiced`
  khi `shutil.which("ffmpeg")` trả về `None`, kiểm tra lại luồng audio qua FFprobe và Whisper (`nzm.exe transcribe`).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
MANAGER_DIR = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
VITTS_DIR = ROOT / "apps" / "nZ_vi_tts"

for _p in (str(MANAGER_DIR), str(ROOT / "shared_code"), str(TOOLS_DIR), str(VITTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import nzm_project_bridge as vitts_bridge  # noqa: E402
import nzm_tts  # noqa: E402
from media_manager import paths  # noqa: E402
from nz_media_sdk import incremental  # noqa: E402
from nz_media_sdk.project import NzmProject  # noqa: E402

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _load_pipeline_module():
    script = TOOLS_DIR / "run_production_pipeline.py"
    spec = importlib.util.spec_from_file_location("run_production_pipeline_v6_test", script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _synth_test_wav(seg: dict, out_wav: Path) -> None:
    sr = 24000
    dur_s = max(0.35, min(2.0, float(seg.get("end", 1.0)) - float(seg.get("start", 0.0))))
    n_frames = int(sr * dur_s)
    freq = 440.0 if (hash(str(seg.get("id"))) % 2 == 0) else 523.25
    samples = [int(12000.0 * math.sin(2.0 * math.pi * freq * i / sr)) for i in range(n_frames)]
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{n_frames}h", *samples))


def _sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class V6ReviewFixesTests(unittest.TestCase):
    def tearDown(self) -> None:
        nzm_tts.shutdown()

    def test_p0_1_voiced_silent_voiced_roundtrip_and_rejects_audio_in_silent(self) -> None:
        pipe = _load_pipeline_module()
        nzm_exe = paths.find_nzm_exe()
        if nzm_exe is None:
            self.skipTest("Không tìm thấy nzm.exe")

        with tempfile.TemporaryDirectory(prefix="nzm_v6_p01_") as td:
            root = Path(td)
            vault = pipe._create_mock_vault(root / "vault")
            out_root = root / "out"

            # 1. Voiced
            r1 = pipe.run_batch_pipeline(
                vault_dir=vault,
                out_root=out_root,
                episodes=["tap_01"],
                backend="cpu",
                dry_run=False,
                nzm_exe=nzm_exe,
                audio_mode="voiced",
                voice_synth_fn=_synth_test_wav,
            )
            self.assertTrue(r1["ok"], r1)
            ep1 = r1["results"][0]
            self.assertEqual(ep1["media_verification"]["effective_audio_mode"], "voiced")
            self.assertTrue(ep1["media_verification"]["probe"]["has_audio"])
            mp4_path = Path(ep1["media_verification"]["path"])

            # Kiểm tra hàm xác minh phải từ chối nếu MP4 có tiếng bị đánh dấu là silent
            bad_silent = pipe._verify_live_output_mp4(
                mp4_path,
                audio_mode="silent",
                expected_segments=[],
                run_started_at=0.0,
                render_step_status="done",
            )
            self.assertFalse(bad_silent["ok"])
            self.assertIn("silent", bad_silent["error"].lower())

            # 2. Silent trên cùng dự án -> không còn audio trong timeline & MP4, nhưng giữ nguyên file giọng gốc
            r2 = pipe.run_batch_pipeline(
                vault_dir=vault,
                out_root=out_root,
                episodes=["tap_01"],
                backend="cpu",
                dry_run=False,
                nzm_exe=nzm_exe,
                audio_mode="silent",
            )
            self.assertTrue(r2["ok"], r2)
            ep2 = r2["results"][0]
            self.assertEqual(ep2["media_verification"]["effective_audio_mode"], "silent")
            self.assertFalse(ep2["media_verification"]["probe"]["has_audio"])
            tl2 = json.loads(Path(ep2["full_timeline"]).read_text(encoding="utf-8"))
            self.assertNotIn("audio", tl2)
            proj2 = NzmProject.open(ep2["project_dir"])
            self.assertTrue(str(proj2.artifacts.get("vocals_wav") or "").strip())

            # 3. Voiced lại trên cùng dự án -> có tiếng trở lại
            r3 = pipe.run_batch_pipeline(
                vault_dir=vault,
                out_root=out_root,
                episodes=["tap_01"],
                backend="cpu",
                dry_run=False,
                nzm_exe=nzm_exe,
                audio_mode="voiced",
                voice_synth_fn=_synth_test_wav,
            )
            self.assertTrue(r3["ok"], r3)
            ep3 = r3["results"][0]
            self.assertEqual(ep3["media_verification"]["effective_audio_mode"], "voiced")
            self.assertTrue(ep3["media_verification"]["probe"]["has_audio"])
            tl3 = json.loads(Path(ep3["full_timeline"]).read_text(encoding="utf-8"))
            self.assertIn("audio", tl3)

    def test_p0_2_character_voice_mapping_errors_and_preserve_good_mp4(self) -> None:
        pipe = _load_pipeline_module()
        nzm_exe = paths.find_nzm_exe()
        if nzm_exe is None:
            self.skipTest("Không tìm thấy nzm.exe")

        with tempfile.TemporaryDirectory(prefix="nzm_v6_p02_") as td:
            root = Path(td)
            pdir = root / "Demo.nzmproject"
            proj = NzmProject.create(pdir, name="Demo")
            with proj.lock():
                proj.characters = {
                    "mai": {"id": "mai", "name": "Mai", "voice_id": "mai_anh", "tone": "goc", "speed": 1.0},
                    "nam": {"id": "nam", "name": "Nam", "voice_id": "thien_minh", "tone": "goc", "speed": 1.0},
                }
                proj.segments = [
                    {"id": "s1", "start": 0.0, "end": 1.0, "speaker": "Mai", "src_text": "Chào Nam."},
                    {"id": "s2", "start": 1.2, "end": 2.2, "speaker": "Nam", "src_text": "Chào Mai."},
                ]
                proj.save()

            resolved = vitts_bridge.validate_project_voices(proj)
            self.assertEqual(resolved["s1"]["voice_id"], "mai_anh")
            self.assertEqual(resolved["s2"]["voice_id"], "thien_minh")

            # Tên nhân vật bị trùng -> lỗi rõ theo câu
            with proj.lock():
                proj.characters["mai_2"] = {"id": "mai_2", "name": "Mai", "voice_id": "truc_ly"}
                proj.save()
            with self.assertRaises(ValueError) as cm_dup:
                vitts_bridge.validate_project_voices(proj)
            self.assertIn("s1", str(cm_dup.exception))
            self.assertIn("trùng", str(cm_dup.exception))

            # Kiểm tra pipeline không ghi đè MP4 có tiếng tốt khi bước voice lỗi
            vault = pipe._create_mock_vault(root / "vault")
            out_root = root / "out"
            good_res = pipe.run_batch_pipeline(
                vault_dir=vault,
                out_root=out_root,
                episodes=["tap_01"],
                backend="cpu",
                dry_run=False,
                nzm_exe=nzm_exe,
                audio_mode="voiced",
                voice_synth_fn=_synth_test_wav,
            )
            self.assertTrue(good_res["ok"], good_res)
            good_mp4 = Path(good_res["results"][0]["media_verification"]["path"])
            good_sha = _sha256_file(good_mp4)

            # Làm hỏng mã giọng nhân vật Mai trong project đã từng xuất MP4 tốt và bật voice_synth_fn=None
            bad_proj = NzmProject.open(good_res["results"][0]["project_dir"])
            with bad_proj.lock():
                bad_proj.characters["mai"]["voice_id"] = "giong_khong_ton_tai"
                bad_proj.save()
            bad_res = pipe.run_batch_pipeline(
                vault_dir=vault,
                out_root=out_root,
                episodes=["tap_01"],
                backend="cpu",
                dry_run=False,
                nzm_exe=nzm_exe,
                audio_mode="voiced",
            )
            self.assertFalse(bad_res["ok"])
            ep_bad = bad_res["results"][0]
            self.assertEqual(ep_bad["job_status"], "blocked_precheck")
            self.assertIn("giong_khong_ton_tai", ep_bad["error"])
            self.assertNotIn("vieneu", ep_bad["error"].lower())
            self.assertEqual(_sha256_file(good_mp4), good_sha)

    def test_p0_3_no_ffmpeg_on_path_and_repairs_corrupt_wav(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nzm_v6_p03_") as td:
            root = Path(td)
            pdir = root / "NoFfmpeg.nzmproject"
            proj = NzmProject.create(pdir, name="NoFfmpeg")
            with proj.lock():
                proj.characters = {"mai": {"id": "mai", "name": "Mai", "voice_id": "mai_anh"}}
                proj.segments = [{"id": "s1", "start": 0.0, "end": 1.2, "speaker": "Mai", "src_text": "Xin chào."}]
                proj.save()

            # 1. PATH không có ffmpeg -> nzm_tts.synthesize_wav xuất thẳng WAV PCM16 hợp lệ
            orig_which = shutil.which
            with mock.patch("shutil.which", side_effect=lambda name, *a, **kw: None if "ffmpeg" in str(name).lower() else orig_which(name, *a, **kw)):
                res = vitts_bridge.synthesize_dirty_segments(pdir)
            self.assertEqual(res["synthesized"], ["s1"])
            wav_path = pdir / "voices" / "seg_s1.wav"
            self.assertTrue(vitts_bridge.is_valid_pcm_wav_file(wav_path))

            # 2. Ghi đè dữ liệu MP3 giả vào seg_s1.wav dù hash vẫn sạch -> phải phát hiện & tổng hợp lại
            wav_path.write_bytes(b"ID3\x04\x00\x00fake-mp3-data")
            self.assertFalse(vitts_bridge.is_valid_pcm_wav_file(wav_path))
            res_repair = vitts_bridge.synthesize_dirty_segments(pdir)
            self.assertEqual(res_repair["synthesized"], ["s1"])
            self.assertTrue(vitts_bridge.is_valid_pcm_wav_file(wav_path))

            # 3. Nhánh MP3 fallback khi không có cả PATH lẫn imageio_ffmpeg -> báo lỗi, KHÔNG ghi MP3 vào .wav
            bad_out = root / "bad.wav"
            with mock.patch.object(vitts_bridge, "find_ffmpeg", return_value=None):
                with self.assertRaises(RuntimeError):
                    vitts_bridge.convert_mp3_bytes_to_wav(b"ID3fake", bad_out)
            self.assertFalse(bad_out.exists())

    def test_real_tts_acceptance_voiced_silent_voiced_without_ffmpeg_on_path(self) -> None:
        """Bài nghiệm thu tích hợp TTS thật (không mock TTS, không ffmpeg trên PATH) và kiểm tra lại bằng Whisper."""
        pipe = _load_pipeline_module()
        nzm_exe = paths.find_nzm_exe()
        if nzm_exe is None:
            self.skipTest("Không tìm thấy nzm.exe")

        with tempfile.TemporaryDirectory(prefix="nzm_v6_accept_") as td:
            root = Path(td)
            vault = pipe._create_mock_vault(root / "vault")
            out_root = root / "out"
            orig_which = shutil.which

            def _which_no_ffmpeg(name: str, *args, **kwargs):
                if "ffmpeg" in str(name).lower():
                    return None
                return orig_which(name, *args, **kwargs)

            with mock.patch("shutil.which", side_effect=_which_no_ffmpeg):
                # 1. Voiced với TTS thật
                r1 = pipe.run_batch_pipeline(
                    vault_dir=vault,
                    out_root=out_root,
                    episodes=["tap_01"],
                    backend="gpu",
                    dry_run=False,
                    nzm_exe=nzm_exe,
                    audio_mode="voiced",
                )
                self.assertTrue(r1["ok"], r1)
                ep1 = r1["results"][0]
                self.assertTrue(ep1["media_verification"]["probe"]["has_audio"])
                mp4_v1 = Path(ep1["media_verification"]["path"])

                # Đọc lại MP4 voiced bằng Whisper để xác nhận nghe ra lời thoại
                proc_asr1 = subprocess.run(
                    [str(nzm_exe), "transcribe", str(mp4_v1), "--lang", "vi", "--json"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=180,
                    creationflags=_NO_WINDOW,
                )
                self.assertEqual(proc_asr1.returncode, 0, proc_asr1.stderr)
                asr1 = json.loads(proc_asr1.stdout)
                txt1 = " ".join(s.get("text", "") for s in (asr1.get("segments") or [])).lower()
                self.assertIn("hà nội", txt1)

                # 2. Silent trên cùng dự án -> không còn luồng audio
                r2 = pipe.run_batch_pipeline(
                    vault_dir=vault,
                    out_root=out_root,
                    episodes=["tap_01"],
                    backend="gpu",
                    dry_run=False,
                    nzm_exe=nzm_exe,
                    audio_mode="silent",
                )
                self.assertTrue(r2["ok"], r2)
                ep2 = r2["results"][0]
                self.assertEqual(ep2["media_verification"]["effective_audio_mode"], "silent")
                self.assertFalse(ep2["media_verification"]["probe"]["has_audio"])

                # 3. Voiced lại trên cùng dự án -> có tiếng trở lại
                r3 = pipe.run_batch_pipeline(
                    vault_dir=vault,
                    out_root=out_root,
                    episodes=["tap_01"],
                    backend="gpu",
                    dry_run=False,
                    nzm_exe=nzm_exe,
                    audio_mode="voiced",
                )
                self.assertTrue(r3["ok"], r3)
                ep3 = r3["results"][0]
                self.assertEqual(ep3["media_verification"]["effective_audio_mode"], "voiced")
                self.assertTrue(ep3["media_verification"]["probe"]["has_audio"])


if __name__ == "__main__":
    unittest.main()
