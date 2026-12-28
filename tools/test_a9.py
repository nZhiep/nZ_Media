"""Kiểm thử độc lập hợp đồng CLI của A9 (voice_a9.py) bằng Python stdlib unittest."""

import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

VOICE_A9 = Path(__file__).resolve().parent / "voice_a9.py"


def write_mono16_wav(path: Path, dur_s: float, base_hz: float, rate: int = 22050, amp: float = 0.4) -> None:
    """Tạo tệp WAV mono 16-bit 22050 Hz có hài bậc 1–3 và bao biên độ ngắn."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(round(dur_s * rate))
    fade = max(1, int(0.015 * rate))
    frames = bytearray()
    for i in range(n):
        t = i / rate
        env = 1.0
        if i < fade:
            env = i / fade
        elif i >= n - fade:
            env = (n - 1 - i) / fade
        val = (
            0.60 * math.sin(2.0 * math.pi * base_hz * t)
            + 0.25 * math.sin(2.0 * math.pi * (2.0 * base_hz) * t)
            + 0.15 * math.sin(2.0 * math.pi * (3.0 * base_hz) * t)
        )
        sample = max(-32767, min(32767, int(round(amp * env * val * 32767))))
        frames += struct.pack("<h", sample)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(bytes(frames))


def read_wav(path: Path) -> tuple[int, int, int, int, tuple[int, ...]]:
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        rate = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    samples = struct.unpack(f"<{len(raw) // 2}h", raw) if sw == 2 else ()
    return ch, sw, rate, nframes, samples


def slice_stereo(samples: tuple[int, ...], start_s: float, end_s: float, rate: int = 48000) -> tuple[int, ...]:
    i0 = max(0, int(round(start_s * rate))) * 2
    i1 = min(len(samples), int(round(end_s * rate)) * 2)
    return samples[i0:i1]


def rms(samples: tuple[int, ...]) -> float:
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def run_voice_a9(manifest: Path, cache_dir: Path, cwd: Path) -> tuple[int, dict]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, str(VOICE_A9), "render", str(manifest), "--cache", str(cache_dir)],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"stdout không phải JSON UTF-8 hợp lệ (rc={proc.returncode}): {exc}\n"
            f"stdout={proc.stdout!r}\nstderr={proc.stderr!r}"
        ) from exc
    return proc.returncode, payload


class VoiceA9CliTests(unittest.TestCase):
    def test_distinct_voices_relative_paths_and_stereo_48k_output(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nz_a9_voices_") as tmp:
            root = Path(tmp)
            proj = root / "sub"
            cache_dir = root / "cache"
            # Dùng chung một nguồn mono16 22050Hz cho hai nhân vật khác giọng để kiểm chứng biến đổi giọng riêng.
            write_mono16_wav(proj / "same.wav", 0.45, 220.0)
            manifest = proj / "manifest.json"
            write_json(
                manifest,
                {
                    "version": 1,
                    "output": "out/mix.wav",
                    "duration": 2.5,
                    "actors": {
                        "mai": {"voice": "be-gai"},
                        "gau": {"voice": "nam-tram"},
                    },
                    "lines": [
                        {"actor": "mai", "file": "same.wav", "start": 0.2},
                        {"actor": "gau", "file": "same.wav", "start": 1.4, "emotion": "goc"},
                    ],
                },
            )

            # Chạy từ `root` (khác `proj`) để chắc chắn đường dẫn tương đối tính từ manifest.
            rc, res = run_voice_a9(manifest, cache_dir, cwd=root)
            self.assertEqual(rc, 0, res)
            self.assertIs(res.get("ok"), True)
            self.assertEqual((res.get("hits"), res.get("misses")), (0, 2))

            lines = res.get("lines")
            self.assertIsInstance(lines, list)
            self.assertEqual(len(lines), 2)
            self.assertEqual(
                [(x["actor"], x["voice"], x["emotion"]) for x in lines],
                [("mai", "be-gai", "goc"), ("gau", "nam-tram", "goc")],
            )
            for item in lines:
                self.assertIsInstance(item["frames"], int)
                self.assertGreater(item["frames"], 0)

            out_wav = proj / "out" / "mix.wav"
            self.assertTrue(out_wav.is_file(), "phải tạo tệp output theo đường dẫn tương đối từ manifest")
            ch, sw, rate, nframes, samples = read_wav(out_wav)
            self.assertEqual((ch, sw, rate), (2, 2, 48000))
            self.assertAlmostEqual(nframes, int(round(2.5 * 48000)), delta=2)

            mai_seg = slice_stereo(samples, 0.2, 0.55)
            gap_seg = slice_stereo(samples, 0.9, 1.15)
            gau_seg = slice_stereo(samples, 1.4, 1.75)
            self.assertGreater(rms(mai_seg), 500.0, "đoạn giọng mai phải có tiếng")
            self.assertGreater(rms(gau_seg), 500.0, "đoạn giọng gau phải có tiếng")
            self.assertLess(max(abs(s) for s in gap_seg), 50, "khoảng trống giữa hai câu phải im")
            self.assertNotEqual(mai_seg, gau_seg, "hai giọng be-gai và nam-tram trên cùng nguồn phải khác nhau")

    def test_warm_cache_and_changing_one_emotion_misses_only_one_line(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nz_a9_cache_") as tmp:
            root = Path(tmp)
            cache_dir = root / "cache"
            write_mono16_wav(root / "a.wav", 0.45, 240.0)
            write_mono16_wav(root / "b.wav", 0.45, 190.0)
            manifest = root / "manifest.json"
            base = {
                "version": 1,
                "output": "mix.wav",
                "duration": 2.5,
                "actors": {
                    "mai": {"voice": "be-gai"},
                    "gau": {"voice": "nam-tram"},
                },
                "lines": [
                    {"actor": "mai", "file": "a.wav", "start": 0.2, "emotion": "vui"},
                    {"actor": "gau", "file": "b.wav", "start": 1.3},
                ],
            }
            write_json(manifest, base)

            # Lần 1 (cache lạnh): miss cả 2 câu.
            rc, r1 = run_voice_a9(manifest, cache_dir, cwd=root)
            self.assertEqual(rc, 0, r1)
            self.assertEqual((r1["ok"], r1["hits"], r1["misses"]), (True, 0, 2))
            self.assertEqual([x["emotion"] for x in r1["lines"]], ["vui", "goc"])
            wav_vui = (root / "mix.wav").read_bytes()
            _, _, _, _, samples_vui = read_wav(root / "mix.wav")

            # Lần 2 (cache ấm): hit cả 2 câu, tệp output khớp từng byte.
            rc, r2 = run_voice_a9(manifest, cache_dir, cwd=root)
            self.assertEqual(rc, 0, r2)
            self.assertEqual((r2["ok"], r2["hits"], r2["misses"]), (True, 2, 0))
            self.assertEqual((root / "mix.wav").read_bytes(), wav_vui)

            # Lần 3: chỉ đổi emotion của `mai` từ `vui` sang `goc` -> chỉ miss 1 câu (`mai`), `gau` vẫn hit.
            changed = json.loads(json.dumps(base))
            changed["lines"][0]["emotion"] = "goc"
            write_json(manifest, changed)

            rc, r3 = run_voice_a9(manifest, cache_dir, cwd=root)
            self.assertEqual(rc, 0, r3)
            self.assertEqual((r3["ok"], r3["hits"], r3["misses"]), (True, 1, 1))
            self.assertEqual([x["emotion"] for x in r3["lines"]], ["goc", "goc"])
            _, _, _, _, samples_goc = read_wav(root / "mix.wav")
            self.assertNotEqual(
                slice_stereo(samples_vui, 0.2, 0.55),
                slice_stereo(samples_goc, 0.2, 0.55),
                "đổi emotion vui -> goc phải làm thay đổi tín hiệu câu của mai",
            )
            self.assertEqual(
                slice_stereo(samples_vui, 1.3, 1.65),
                slice_stereo(samples_goc, 1.3, 1.65),
                "câu không đổi của gau phải giữ nguyên hoàn toàn",
            )

            # Lần 4: chạy lại cấu hình mới -> hit cả 2; quay về `vui` -> cũng hit cả 2.
            rc, r4 = run_voice_a9(manifest, cache_dir, cwd=root)
            self.assertEqual((rc, r4["hits"], r4["misses"]), (0, 2, 0))

            write_json(manifest, base)
            rc, r5 = run_voice_a9(manifest, cache_dir, cwd=root)
            self.assertEqual((rc, r5["hits"], r5["misses"]), (0, 2, 0))
            self.assertEqual((root / "mix.wav").read_bytes(), wav_vui)

    def test_validation_errors_do_not_overwrite_existing_output_or_input(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nz_a9_err_") as tmp:
            root = Path(tmp)
            cache_dir = root / "cache"
            write_mono16_wav(root / "a.wav", 0.4, 220.0)
            write_mono16_wav(root / "b.wav", 0.4, 180.0)
            a_original = (root / "a.wav").read_bytes()

            sentinel = b"EXISTING_MIX_MUST_NOT_BE_OVERWRITTEN"
            out_path = root / "mix.wav"
            out_path.write_bytes(sentinel)

            base = {
                "version": 1,
                "output": "mix.wav",
                "duration": 3.0,
                "actors": {
                    "mai": {"voice": "be-gai"},
                    "gau": {"voice": "nam-tram"},
                },
                "lines": [
                    {"actor": "mai", "file": "a.wav", "start": 0.2, "emotion": "vui"},
                    {"actor": "gau", "file": "b.wav", "start": 1.3},
                ],
            }

            cases: list[tuple[str, dict]] = []

            def add_case(name: str, mutator) -> None:
                m = json.loads(json.dumps(base))
                mutator(m)
                cases.append((name, m))

            add_case("giong_khong_ton_tai", lambda m: m["actors"]["mai"].__setitem__("voice", "giong-la"))
            add_case("actor_khong_ton_tai", lambda m: m["lines"][0].__setitem__("actor", "nguoi-la"))
            add_case("emotion_khong_ton_tai", lambda m: m["lines"][0].__setitem__("emotion", "cam-xuc-la"))
            add_case("tep_dau_vao_thieu", lambda m: m["lines"][0].__setitem__("file", "khong_co.wav"))
            add_case("trung_output_voi_input", lambda m: m.__setitem__("output", "a.wav"))
            add_case("trung_output_duong_dan_cham", lambda m: m.__setitem__("output", "./a.wav"))
            add_case("start_am", lambda m: m["lines"][0].__setitem__("start", -0.1))
            add_case("start_qua_duration", lambda m: m["lines"][0].__setitem__("start", 3.5))
            add_case("version_la", lambda m: m.__setitem__("version", 2))

            manifest = root / "manifest.json"
            for name, bad in cases:
                with self.subTest(case=name):
                    write_json(manifest, bad)
                    rc, res = run_voice_a9(manifest, cache_dir, cwd=root)
                    self.assertNotEqual(rc, 0, f"{name}: phải trả mã thoát khác 0, nhận {res}")
                    self.assertIs(res.get("ok"), False, f"{name}: {res}")
                    self.assertIsInstance(res.get("error"), str, f"{name}: {res}")
                    self.assertTrue(res["error"].strip(), f"{name}: thông báo lỗi không được rỗng")
                    self.assertEqual(
                        out_path.read_bytes(),
                        sentinel,
                        f"{name}: lỗi không được đè tệp output cũ",
                    )
                    self.assertEqual(
                        (root / "a.wav").read_bytes(),
                        a_original,
                        f"{name}: lỗi không được đè tệp đầu vào a.wav",
                    )


if __name__ == "__main__":
    unittest.main()
