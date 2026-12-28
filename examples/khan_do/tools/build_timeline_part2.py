"""Assemble examples/khan_do/part2.json (30.0s = 900 frames @ 30fps, 0:30-1:00)
from measured TTS clip durations in audio/part2/timing_report.json.
"""
from __future__ import annotations

import json
from pathlib import Path

from build_timeline_part1 import ROOT, adjust_c05_tail, fmt_srt_ts

AUDIO_DIR = ROOT / "audio" / "part2"


def main() -> None:
    clips = json.loads((AUDIO_DIR / "timing_report.json").read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in clips}
    c01, c02, c03, c04, c05 = by_id["c01"], by_id["c02"], by_id["c03"], by_id["c04"], by_id["c05"]

    trans_dur = 0.8
    c03_end = float(c03["speech_end"])
    # Leave ~1.4s after Wolf's flower suggestion so Khăn Đỏ nods happily before fading to flower hill
    scene0_dur = round(max(16.0, min(18.0, c03_end + 1.4)), 2)
    slot1_start = round(scene0_dur - trans_dur, 2)
    scene1_dur = round(30.0 - slot1_start, 2)

    min_c04_start = round(scene0_dur + 0.55, 2)
    if c04["start"] < min_c04_start:
        c04["start"] = min_c04_start
    c04["speech_end"] = round(c04["start"] + c04["speech_dur"], 3)
    c04["file_end"] = c04["speech_end"]

    min_c05_start = round(c04["speech_end"] + 0.65, 2)
    if c05["start"] < min_c05_start:
        c05["start"] = min_c05_start
    c05["speech_end"] = round(c05["start"] + c05["speech_dur"], 3)

    # Pad c05.wav to 29.90s so BGM plays smoothly to the very end of the 30.0s batch
    desired_c05_total = max(c05["speech_dur"] + 0.1, 29.90 - c05["start"])
    actual_c05_dur = adjust_c05_tail(ROOT / c05["wav"], desired_c05_total, c05["speech_dur"])
    c05["file_end"] = round(c05["start"] + actual_c05_dur, 4)

    # Rewrite part2.srt & timing_report.json
    srt_blocks = []
    for idx, c in enumerate([c01, c02, c03, c04, c05], 1):
        srt_blocks.append(
            f"{idx}\n{fmt_srt_ts(c['start'])} --> {fmt_srt_ts(c['speech_end'])}\n{c['speaker']}: {c['text']}\n"
        )
    (AUDIO_DIR / "part2.srt").write_text("\n".join(srt_blocks), encoding="utf-8")
    (AUDIO_DIR / "timing_report.json").write_text(json.dumps(clips, ensure_ascii=False, indent=2), encoding="utf-8")

    # Scene 0 choreography: Forest Crossroads (Khăn Đỏ meets Sói Xám)
    kd_enter_end = round(c01["start"] + 0.6, 2)
    soi_enter_end = round(c01["start"] + 0.25, 2)
    soi_wave_start = round(soi_enter_end + 0.05, 2)
    soi_wave_end = round(min(c01["speech_end"], soi_wave_start + 2.0), 2)
    soi_point_start = round(c03["start"] + 0.35, 2)
    soi_point_end = round(min(c03_end, soi_point_start + 1.8), 2)
    kd_nod_start = round(max(c03_end - 0.3, soi_point_end + 0.1), 2)
    kd_nod_end = round(min(scene0_dur - 0.1, kd_nod_start + 1.4), 2)

    # Scene 1 choreography: Flower Hill Foreground + Wolf Sprinting on Upper Ridge Shortcut
    s1_kd_walk1_end = round(c04["start"] + 1.8, 2)
    s1_kd_jump_start = round(s1_kd_walk1_end + 0.1, 2)
    s1_kd_jump_end = round(s1_kd_jump_start + 1.4, 2)
    s1_kd_nod_start = round(c05["start"] + 0.8, 2)
    s1_kd_nod_end = round(s1_kd_nod_start + 1.6, 2)

    soi_run_start = round(max(slot1_start + 0.4, c05["start"] - 0.35), 2)
    soi_run_end = 29.65

    timeline = {
        "name": "Cô Bé Quàng Khăn Đỏ — Đợt 2 (0:30–1:00): Gặp Sói Xám & Cái Bẫy Đồi Hoa",
        "output": "../../out/khan_do/part2.mp4",
        "video": {
            "width": 1920,
            "height": 1080,
            "fps": 30,
            "video_bitrate_kbps": 7000,
            "audio_bitrate_kbps": 160,
        },
        "scenes": [
            {
                "image": "assets/backgrounds/03_nga_re_rung.png",
                "duration": scene0_dur,
                "fit": "cover",
                "effects": [
                    {"op": "fade_in", "duration": 0.4, "color": "#000000"},
                    {
                        "op": "ken_burns",
                        "start_scale": 1.0,
                        "end_scale": 1.045,
                        "from_x": 0.50,
                        "from_y": 0.52,
                        "to_x": 0.50,
                        "to_y": 0.54,
                    },
                ],
            },
            {
                "image": "assets/backgrounds/04_doi_hoa.png",
                "duration": scene1_dur,
                "fit": "cover",
                "transition_in": {"type": "fade", "duration": trans_dur},
                "effects": [
                    {
                        "op": "ken_burns",
                        "start_scale": 1.0,
                        "end_scale": 1.05,
                        "from_x": 0.46,
                        "from_y": 0.52,
                        "to_x": 0.54,
                        "to_y": 0.50,
                    },
                    {"op": "fade_out", "duration": 0.4, "color": "#000000"},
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
                    "file": "assets/bgm/bgm_hoi_hop.wav",
                    "bgm_gain_db": -9.5,
                    "duck_db": -12.0,
                    "loop": True,
                },
            ],
        },
        "captions": {
            "srt": "audio/part2/part2.srt",
            "font": "C:\\Windows\\Fonts\\arialbd.ttf",
            "size_px": 44,
            "color": "#FFFFFF",
            "stroke_px": 4,
            "y": 0.955,
            "max_width": 0.90,
            "backdrop": True,
            "karaoke": False,
        },
        "animation": {
            "version": 1,
            "seed": 2027,
            "actors": [
                {
                    "id": "khan_do0",
                    "rig": "assets/rigs/khan_do/rig.json",
                    "scene": 0,
                    "z": 4,
                    "start": 0.0,
                    "end": scene0_dur,
                    "scale": 0.76,
                    "facing": "right",
                    "path": [
                        [0.0, 210, 900],
                        [kd_enter_end, 615, 900],
                    ],
                    "actions": [
                        {"name": "walk", "start": 0.0, "end": kd_enter_end},
                        {"name": "nod", "start": kd_nod_start, "end": kd_nod_end},
                    ],
                    "expressions": [
                        {"t": round(c01["start"] + 0.3, 2), "name": "surprised"},
                        {"t": round(c02["start"], 2), "name": "happy"},
                        {"t": round(c02["speech_end"] + 0.3, 2), "name": "default"},
                        {"t": round(c03["start"] + 1.0, 2), "name": "happy"},
                    ],
                    "blink": {"mode": "auto", "at": [2.9, 7.6, 12.8]},
                },
                {
                    "id": "soi0",
                    "rig": "assets/rigs/soi/rig.json",
                    "scene": 0,
                    "z": 5,
                    "start": 0.0,
                    "end": scene0_dur,
                    "scale": 0.86,
                    "facing": "left",
                    "path": [
                        [0.0, 1650, 902],
                        [soi_enter_end, 1310, 902],
                    ],
                    "actions": [
                        {"name": "walk", "start": 0.0, "end": soi_enter_end},
                        {"name": "wave", "start": soi_wave_start, "end": soi_wave_end},
                        {"name": "point", "start": soi_point_start, "end": soi_point_end},
                    ],
                    "expressions": [
                        {"t": round(c01["start"] + 1.2, 2), "name": "happy"},
                        {"t": round(c02["start"] + 0.2, 2), "name": "default"},
                        {"t": round(c03["start"] + 0.5, 2), "name": "happy"},
                    ],
                    "blink": {"mode": "auto", "at": [3.5, 8.9, 14.1]},
                },
                {
                    "id": "soi_xa",
                    "rig": "assets/rigs/soi/rig.json",
                    "scene": 1,
                    "z": 1,
                    "start": slot1_start,
                    "end": 30.0,
                    "scale": 0.36,
                    "facing": "right",
                    "path": [
                        [slot1_start, -180, 650],
                        [soi_run_start, -140, 650],
                        [soi_run_end, 1745, 622],
                    ],
                    "actions": [
                        {"name": "run", "start": soi_run_start, "end": soi_run_end},
                    ],
                    "expressions": [
                        {"t": soi_run_start, "name": "happy"},
                    ],
                    "blink": {"mode": "off"},
                },
                {
                    "id": "khan_do1",
                    "rig": "assets/rigs/khan_do/rig.json",
                    "scene": 1,
                    "z": 6,
                    "start": slot1_start,
                    "end": 30.0,
                    "scale": 0.78,
                    "facing": "auto",
                    "path": [
                        [slot1_start, 220, 912],
                        [s1_kd_walk1_end, 680, 912],
                        [round(s1_kd_jump_end + 0.3, 2), 680, 912],
                        [round(s1_kd_nod_start - 0.1, 2), 890, 914],
                        [round(s1_kd_nod_end + 0.5, 2), 890, 914],
                        [29.6, 760, 914],
                    ],
                    "actions": [
                        {"name": "walk", "start": slot1_start, "end": s1_kd_walk1_end},
                        {"name": "jump", "start": s1_kd_jump_start, "end": s1_kd_jump_end},
                        {"name": "walk", "start": round(s1_kd_jump_end + 0.3, 2), "end": round(s1_kd_nod_start - 0.1, 2)},
                        {"name": "nod", "start": s1_kd_nod_start, "end": s1_kd_nod_end},
                        {"name": "walk", "start": round(s1_kd_nod_end + 0.5, 2), "end": 29.6},
                    ],
                    "expressions": [
                        {"t": round(c04["start"], 2), "name": "surprised"},
                        {"t": round(c04["start"] + 1.1, 2), "name": "happy"},
                    ],
                    "blink": {"mode": "auto", "at": [19.5, 23.8, 27.6]},
                },
                {
                    "id": "buom1",
                    "rig": "assets/rigs/props/buom/rig.json",
                    "scene": 1,
                    "z": 9,
                    "start": round(slot1_start + 0.2, 2),
                    "end": 29.8,
                    "scale": 0.86,
                    "facing": "auto",
                    "fade_in": 0.4,
                    "fade_out": 0.5,
                    "path": [
                        [round(slot1_start + 0.2, 2), 540, 620],
                        [20.5, 790, 520],
                        [24.5, 990, 630],
                        [29.8, 720, 560],
                    ],
                },
                {
                    "id": "buom2",
                    "rig": "assets/rigs/props/buom/rig.json",
                    "scene": 1,
                    "z": 8,
                    "start": round(slot1_start + 0.5, 2),
                    "end": 29.6,
                    "scale": 0.70,
                    "facing": "auto",
                    "fade_in": 0.4,
                    "fade_out": 0.5,
                    "path": [
                        [round(slot1_start + 0.5, 2), 1160, 590],
                        [21.8, 980, 505],
                        [26.2, 1210, 580],
                        [29.6, 1080, 515],
                    ],
                },
            ],
        },
    }

    (ROOT / "part2.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"OK: Wrote part2.json (scene0={scene0_dur}s, scene1={scene1_dur}s, slot1_start={slot1_start}s, total=30.0s)")


if __name__ == "__main__":
    main()
