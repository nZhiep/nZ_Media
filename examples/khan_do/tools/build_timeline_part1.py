"""Assemble examples/khan_do/part1.json (30.0s = 900 frames @ 30fps) from measured
TTS clip durations in audio/part1/timing_report.json, adjusting intervals if needed
so all clips fit cleanly inside scene slots with zero transition overlap.
"""
from __future__ import annotations

import json
import wave
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
AUDIO_DIR = ROOT / "audio" / "part1"
RATE = 48000


def fmt_srt_ts(sec: float) -> str:
    ms = max(0, int(round(sec * 1000.0)))
    hh = ms // 3_600_000
    mm = (ms // 60_000) % 60
    ss = (ms // 1000) % 60
    rem = ms % 1000
    return f"{hh:02d}:{mm:02d}:{ss:02d},{rem:03d}"


def adjust_c05_tail(wav_path: Path, target_dur_s: float, speech_dur_s: float) -> float:
    with wave.open(str(wav_path), "rb") as wf:
        frames = wf.getnframes()
        raw = np.frombuffer(wf.readframes(frames), dtype="<i2").reshape(-1, 2)
    speech_frames = min(len(raw), int(round(speech_dur_s * RATE)))
    target_frames = max(speech_frames + int(0.05 * RATE), int(round(target_dur_s * RATE)))
    speech_part = raw[:speech_frames]
    if target_frames > len(speech_part):
        pad = np.zeros((target_frames - len(speech_part), 2), dtype="<i2")
        out = np.vstack([speech_part, pad])
    else:
        out = speech_part
    with wave.open(str(wav_path), "wb") as wf:
        wf.setparams((2, 2, RATE, len(out), "NONE", "not compressed"))
        wf.writeframes(out.tobytes())
    return len(out) / RATE


def main() -> None:
    clips = json.loads((AUDIO_DIR / "timing_report.json").read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in clips}

    c01, c02, c03, c04, c05 = by_id["c01"], by_id["c02"], by_id["c03"], by_id["c04"], by_id["c05"]

    # Compute Scene 0 & Scene 1 durations so total visual duration == 30.0s exact
    # and Khăn Đỏ has ~2.5s after c03 finishes to turn and walk off the porch.
    trans_dur = 0.8
    c03_end = float(c03["speech_end"])
    scene0_dur = round(max(15.0, min(17.2, c03_end + 2.6)), 2)
    slot1_start = round(scene0_dur - trans_dur, 2)
    scene1_dur = round(30.0 - slot1_start, 2)  # slot0_end - trans_dur + scene1_dur == 30.0

    # Ensure c04 starts at least 0.75s after transition completes (scene0_dur + 0.75)
    min_c04_start = round(scene0_dur + 0.65, 2)
    if c04["start"] < min_c04_start:
        c04["start"] = min_c04_start
        c04["speech_end"] = round(c04["start"] + c04["speech_dur"], 3)
        c04["file_end"] = c04["speech_end"]

    min_c05_start = round(c04["speech_end"] + 1.45, 2)
    if c05["start"] < min_c05_start:
        c05["start"] = min_c05_start
    c05["speech_end"] = round(c05["start"] + c05["speech_dur"], 3)

    # Re-pad c05.wav so it ends cleanly at 29.90s (< 30.0s actor end), keeping BGM alive to the end!
    desired_c05_total = max(c05["speech_dur"] + 0.1, 29.90 - c05["start"])
    actual_c05_dur = adjust_c05_tail(ROOT / c05["wav"], desired_c05_total, c05["speech_dur"])
    c05["file_end"] = round(c05["start"] + actual_c05_dur, 4)

    # Rewrite part1.srt & timing_report.json with final synchronized timestamps
    srt_blocks = []
    for idx, c in enumerate([c01, c02, c03, c04, c05], 1):
        srt_blocks.append(
            f"{idx}\n{fmt_srt_ts(c['start'])} --> {fmt_srt_ts(c['speech_end'])}\n{c['speaker']}: {c['text']}\n"
        )
    (AUDIO_DIR / "part1.srt").write_text("\n".join(srt_blocks), encoding="utf-8")
    (AUDIO_DIR / "timing_report.json").write_text(json.dumps(clips, ensure_ascii=False, indent=2), encoding="utf-8")

    # Choreograph Scene 0 (Porch: Mẹ & Khăn Đỏ)
    nod1_start = round(c01["speech_end"] - 0.6, 2)
    nod1_end = round(min(c02["speech_end"] - 0.2, nod1_start + 1.6), 2)
    kd_wave_start = round(c03["start"] + 0.15, 2)
    kd_wave_end = round(min(c03_end + 0.15, kd_wave_start + 2.0), 2)
    kd_walk_start = round(kd_wave_end + 0.08, 2)
    me_wave_start = round(max(c02["speech_end"] + 0.25, c03["start"] + 0.8), 2)

    # Choreograph Scene 1 (Forest Trail: Khăn Đỏ + 2 Golden Butterflies)
    s1_walk1_end = round(c04["speech_end"] + 0.15, 2)
    s1_jump_start = round(s1_walk1_end + 0.12, 2)
    s1_jump_end = round(s1_jump_start + 1.4, 2)
    s1_walk2_start = round(s1_jump_end + 0.08, 2)

    timeline = {
        "name": "Cô Bé Quàng Khăn Đỏ — Đợt 1 (0:00–0:30): Lời Dặn Của Mẹ & Đường Vào Rừng",
        "output": "../../out/khan_do/part1.mp4",
        "video": {
            "width": 1920,
            "height": 1080,
            "fps": 30,
            "video_bitrate_kbps": 7000,
            "audio_bitrate_kbps": 160,
        },
        "scenes": [
            {
                "image": "assets/backgrounds/01_hien_nha.png",
                "duration": scene0_dur,
                "fit": "cover",
                "effects": [
                    {"op": "fade_in", "duration": 0.45, "color": "#000000"},
                    {
                        "op": "ken_burns",
                        "start_scale": 1.0,
                        "end_scale": 1.05,
                        "from_x": 0.46,
                        "from_y": 0.52,
                        "to_x": 0.54,
                        "to_y": 0.52,
                    },
                ],
            },
            {
                "image": "assets/backgrounds/02_bia_rung.png",
                "duration": scene1_dur,
                "fit": "cover",
                "transition_in": {"type": "slide_left", "duration": trans_dur},
                "effects": [
                    {
                        "op": "ken_burns",
                        "start_scale": 1.0,
                        "end_scale": 1.055,
                        "from_x": 0.44,
                        "from_y": 0.50,
                        "to_x": 0.56,
                        "to_y": 0.52,
                    },
                    {"op": "fade_out", "duration": 0.45, "color": "#000000"},
                ],
            },
        ],
        "audio": {
            "clips": [
                {
                    "actor_id": c["actor_id"],
                    "start": c["start"],
                    "file": c["wav"],
                    "visemes": c["visemes"],
                }
                for c in [c01, c02, c03, c04, c05]
            ],
            "pipeline": [
                {"op": "audio_voice_polish", "trim_silence": False, "target_lufs": -16.0},
                {
                    "op": "audio_bgm_ducking",
                    "file": "assets/bgm/bgm_vui_tuoi.wav",
                    "bgm_gain_db": -9.0,
                    "duck_db": -12.0,
                    "loop": True,
                },
            ],
        },
        "captions": {
            "srt": "audio/part1/part1.srt",
            "font": "C:\\Windows\\Fonts\\arialbd.ttf",
            "size_px": 46,
            "color": "#FFFFFF",
            "stroke_px": 4,
            "y": 0.94,
            "max_width": 0.88,
            "backdrop": True,
            "karaoke": False,
        },
        "animation": {
            "version": 1,
            "seed": 2026,
            "actors": [
                {
                    "id": "me0",
                    "rig": "assets/rigs/me/rig.json",
                    "scene": 0,
                    "z": 2,
                    "start": 0.0,
                    "end": scene0_dur,
                    "scale": 0.86,
                    "facing": "right",
                    "path": [[0.0, 445, 920]],
                    "actions": [
                        {"name": "wave", "start": me_wave_start, "end": scene0_dur},
                    ],
                    "expressions": [
                        {"t": me_wave_start, "name": "happy"},
                    ],
                    "blink": {"mode": "auto", "at": [2.2, 6.8, 11.4]},
                },
                {
                    "id": "khan_do0",
                    "rig": "assets/rigs/khan_do/rig.json",
                    "scene": 0,
                    "z": 4,
                    "start": 0.0,
                    "end": scene0_dur,
                    "scale": 0.74,
                    "facing": "auto",
                    "path": [
                        [0.0, 825, 926],
                        [0.08, 815, 926],
                        [kd_walk_start, 815, 926],
                        [scene0_dur, 1760, 926],
                    ],
                    "actions": [
                        {"name": "nod", "start": nod1_start, "end": nod1_end},
                        {"name": "wave", "start": kd_wave_start, "end": kd_wave_end},
                        {"name": "walk", "start": kd_walk_start, "end": scene0_dur},
                    ],
                    "expressions": [
                        {"t": round(c03["start"], 2), "name": "happy"},
                        {"t": round(c03_end + 0.6, 2), "name": "default"},
                    ],
                    "blink": {"mode": "auto", "at": [1.8, 5.9, 10.6]},
                },
                {
                    "id": "khan_do1",
                    "rig": "assets/rigs/khan_do/rig.json",
                    "scene": 1,
                    "z": 5,
                    "start": slot1_start,
                    "end": 30.0,
                    "scale": 0.76,
                    "facing": "right",
                    "path": [
                        [slot1_start, 150, 928],
                        [s1_walk1_end, 850, 928],
                        [s1_walk2_start, 880, 928],
                        [29.85, 1690, 928],
                    ],
                    "actions": [
                        {"name": "walk", "start": slot1_start, "end": s1_walk1_end},
                        {"name": "jump", "start": s1_jump_start, "end": s1_jump_end},
                        {"name": "walk", "start": s1_walk2_start, "end": 30.0},
                    ],
                    "expressions": [
                        {"t": round(c04["start"] + 0.2, 2), "name": "surprised"},
                        {"t": round(c04["start"] + 1.8, 2), "name": "happy"},
                        {"t": round(s1_walk2_start + 1.5, 2), "name": "default"},
                        {"t": round(c05["start"] + 0.4, 2), "name": "happy"},
                    ],
                    "blink": {"mode": "auto", "at": [17.4, 21.1, 26.2, 28.9]},
                },
                {
                    "id": "buom1",
                    "rig": "assets/rigs/props/buom/rig.json",
                    "scene": 1,
                    "z": 10,
                    "start": round(slot1_start + 0.3, 2),
                    "end": 29.7,
                    "scale": 0.85,
                    "facing": "auto",
                    "fade_in": 0.4,
                    "fade_out": 0.5,
                    "path": [
                        [round(slot1_start + 0.3, 2), 340, 420],
                        [18.0, 690, 310],
                        [21.5, 1020, 410],
                        [25.5, 1340, 290],
                        [29.7, 1740, 360],
                    ],
                },
                {
                    "id": "buom2",
                    "rig": "assets/rigs/props/buom/rig.json",
                    "scene": 1,
                    "z": 9,
                    "start": round(slot1_start + 0.8, 2),
                    "end": 29.5,
                    "scale": 0.68,
                    "facing": "auto",
                    "fade_in": 0.5,
                    "fade_out": 0.5,
                    "path": [
                        [round(slot1_start + 0.8, 2), 1180, 350],
                        [19.2, 920, 260],
                        [23.4, 1190, 340],
                        [27.0, 1480, 240],
                        [29.5, 1690, 310],
                    ],
                },
            ],
        },
    }

    (ROOT / "part1.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"OK: Wrote part1.json (scene0={scene0_dur}s, scene1={scene1_dur}s, slot1_start={slot1_start}s, total=30.0s)")


if __name__ == "__main__":
    main()
