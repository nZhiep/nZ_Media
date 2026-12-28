"""Build the 120.0-second (2-minute) Master Soundtrack, batch.json, film.json,
full 2-minute SRT (`out/khan_do/Khan-Do-2p.srt`), and stream-copy assemble
`out/khan_do/Khan-Do-2p.mp4` via `nzm.exe film`.
"""
from __future__ import annotations

import json
import subprocess
import wave
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MEDIA_ROOT = ROOT.parents[1]
NZM_EXE = MEDIA_ROOT / "target" / "release" / "nzm.exe"
OUT_FILM_DIR = MEDIA_ROOT / "out" / "khan_do"
RATE = 48000
PART_SEC = 30.0
TOTAL_SEC = 120.0
TOTAL_FRAMES = int(TOTAL_SEC * RATE)  # 5,760,000 stereo frames


def read_wav_f32(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        n = wf.getnframes()
        raw = np.frombuffer(wf.readframes(n), dtype="<i2").reshape(-1, ch).astype(np.float32) / 32768.0
    if ch == 1:
        raw = np.repeat(raw, 2, axis=1)
    return raw


def write_wav_pcm16(path: Path, stereo: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(np.rint(stereo * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setparams((2, 2, RATE, len(pcm), "NONE", "not compressed"))
        wf.writeframes(pcm.tobytes())


def loop_to_len(buf: np.ndarray, target_len: int) -> np.ndarray:
    reps = (target_len + len(buf) - 1) // len(buf)
    return np.tile(buf, (reps, 1))[:target_len].copy()


def fmt_srt_ts(sec: float) -> str:
    ms = max(0, int(round(sec * 1000.0)))
    hh = ms // 3_600_000
    mm = (ms // 60_000) % 60
    ss = (ms // 1000) % 60
    rem = ms % 1000
    return f"{hh:02d}:{mm:02d}:{ss:02d},{rem:03d}"


def main() -> None:
    audio_root = ROOT / "audio"

    # 1. Assemble 120.0s master dialogue track from all 4 parts + unified 2-minute SRT
    voice_mix = np.zeros((TOTAL_FRAMES, 2), dtype=np.float32)
    master_srt_blocks = []
    cue_idx = 1
    p4_slot1_global_s = 104.4  # updated dynamically from part4.json

    p4_spec = json.loads((ROOT / "part4.json").read_text(encoding="utf-8"))
    s0_dur = float(p4_spec["scenes"][0]["duration"])
    tr_dur = float(p4_spec["scenes"][1]["transition_in"]["duration"])
    p4_slot1_global_s = 90.0 + (s0_dur - tr_dur)

    for part_idx in range(1, 5):
        offset_s = (part_idx - 1) * PART_SEC
        part_json = json.loads((ROOT / f"part{part_idx}.json").read_text(encoding="utf-8"))
        rep_path = audio_root / f"part{part_idx}" / "timing_report.json"
        rep_data = json.loads(rep_path.read_text(encoding="utf-8"))
        clips_meta = rep_data["clips"] if isinstance(rep_data, dict) else rep_data

        for c_spec, c_meta in zip(part_json["audio"]["clips"], clips_meta):
            g_start_s = offset_s + float(c_spec["start"])
            g_speech_end_s = offset_s + float(c_meta["speech_end"])
            clip_buf = read_wav_f32(ROOT / c_spec["file"])
            # Only copy active speech duration (avoid copying silence tail padding beyond speech_dur)
            speech_samples = min(len(clip_buf), int(round(float(c_meta["speech_dur"]) * RATE)) + 1200)
            s0 = int(round(g_start_s * RATE))
            s1 = min(TOTAL_FRAMES, s0 + speech_samples)
            if s1 > s0:
                voice_mix[s0:s1] += clip_buf[: s1 - s0]

            master_srt_blocks.append(
                f"{cue_idx}\n{fmt_srt_ts(g_start_s)} --> {fmt_srt_ts(g_speech_end_s)}\n{c_meta['speaker']}: {c_meta['text']}\n"
            )
            cue_idx += 1

    OUT_FILM_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_FILM_DIR / "Khan-Do-2p.srt").write_text("\n".join(master_srt_blocks), encoding="utf-8")

    raw_voice_path = audio_root / "_master_voice_raw.wav"
    write_wav_pcm16(raw_voice_path, voice_mix)

    # 2. Build 120.0s Master BGM Bed with smooth 1.5s crossfades between acts:
    #    - 0:00 -> 0:30: Sunny fairy-tale BGM (Act 1)
    #    - 0:30 -> 1:44.4: Sneaky suspense BGM (Acts 2, 3, and Act 4 Wolf rescue)
    #    - 1:44.4 -> 2:00: Sunny celebratory tea-party BGM + gentle 1.0s fade-out
    bgm_sunny = loop_to_len(read_wav_f32(ROOT / "assets" / "bgm" / "bgm_vui_tuoi.wav"), TOTAL_FRAMES)
    bgm_sneaky = loop_to_len(read_wav_f32(ROOT / "assets" / "bgm" / "bgm_hoi_hop.wav"), TOTAL_FRAMES)

    w_sneaky = np.zeros(TOTAL_FRAMES, dtype=np.float32)
    cf = int(1.5 * RATE)
    cut1 = int(30.0 * RATE)
    cut2 = int(round(p4_slot1_global_s * RATE))
    w_sneaky[cut1 - cf // 2 : cut1 + cf // 2] = np.linspace(0.0, 1.0, cf, dtype=np.float32)
    w_sneaky[cut1 + cf // 2 : cut2 - cf // 2] = 1.0
    w_sneaky[cut2 - cf // 2 : cut2 + cf // 2] = np.linspace(1.0, 0.0, cf, dtype=np.float32)

    bgm_master = bgm_sunny * (1.0 - w_sneaky[:, None]) + bgm_sneaky * w_sneaky[:, None]
    # Smooth 0.9s fade-in at 0:00 and 1.1s fade-out at 2:00
    fi = int(0.9 * RATE)
    fo = int(1.1 * RATE)
    bgm_master[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
    bgm_master[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]

    bgm_bed_path = audio_root / "_master_bgm_bed.wav"
    write_wav_pcm16(bgm_bed_path, bgm_master)

    # 3. Run NZM's Rust DSP audio recipe (`audio_voice_polish` + `audio_bgm_ducking`) to produce `out/khan_do/master_mix.wav`
    OUT_FILM_DIR.mkdir(parents=True, exist_ok=True)
    master_mix_path = OUT_FILM_DIR / "master_mix.wav"
    recipe_path = audio_root / "_master_audio_recipe.json"
    recipe = {
        "name": "Master 2-minute soundtrack for Cô Bé Quàng Khăn Đỏ",
        "input": raw_voice_path.name,
        "pipeline": [
            {"op": "audio_voice_polish", "trim_silence": False, "target_lufs": -16.0, "ceiling_db": -1.5},
            {
                "op": "audio_bgm_ducking",
                "file": bgm_bed_path.name,
                "bgm_gain_db": -9.0,
                "duck_db": -12.0,
                "loop": False,
                "ceiling_db": -1.5,
            },
        ],
        "output": "../../out/khan_do/master_mix.wav",
    }
    recipe_path.write_text(json.dumps(recipe, indent=2), encoding="utf-8")

    proc_aud = subprocess.run([str(NZM_EXE), "run", str(recipe_path), "--json"], capture_output=True, text=True, encoding="utf-8")
    if proc_aud.returncode != 0:
        raise RuntimeError(f"Master audio recipe failed: {proc_aud.stdout}\n{proc_aud.stderr}")

    raw_voice_path.unlink(missing_ok=True)
    bgm_bed_path.unlink(missing_ok=True)
    recipe_path.unlink(missing_ok=True)

    # 4. Write `batch.json` & `film.json`, then execute `nzm.exe film` (zero video re-encoding!)
    batch_spec = {
        "version": 1,
        "episodes": ["part1.json", "part2.json", "part3.json", "part4.json"],
    }
    (ROOT / "batch.json").write_text(json.dumps(batch_spec, indent=2) + "\n", encoding="utf-8")

    film_spec = {
        "version": 1,
        "output": "../../out/khan_do/Khan-Do-2p.mp4",
        "audio": "../../out/khan_do/master_mix.wav",
        "shots": [
            "../../out/khan_do/part1.mp4",
            "../../out/khan_do/part2.mp4",
            "../../out/khan_do/part3.mp4",
            "../../out/khan_do/part4.mp4",
        ],
    }
    film_path = ROOT / "film.json"
    film_path.write_text(json.dumps(film_spec, indent=2) + "\n", encoding="utf-8")

    proc_film = subprocess.run([str(NZM_EXE), "film", str(film_path), "--json"], capture_output=True, text=True, encoding="utf-8")
    if proc_film.returncode != 0:
        raise RuntimeError(f"nzm film join failed: {proc_film.stdout}\n{proc_film.stderr}")

    print("AUDIO REPORT:", proc_aud.stdout.strip())
    print("FILM REPORT:", proc_film.stdout.strip())


if __name__ == "__main__":
    main()
