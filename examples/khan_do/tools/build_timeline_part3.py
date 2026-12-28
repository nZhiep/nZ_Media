"""Assemble examples/khan_do/part3.json (30.0s = 900 frames @ 30fps, 1:00-1:30):
- Scene 0: Outside Grandma's Cottage (door ajar, fake-Grandma voice calling from inside)
- Scene 1: Inside Grandma's Bedroom (Wolf in Grandma's nightcap & glasses under patchwork quilt,
  3 classic Q&A exchanges ending with Wolf lunging & dropping disguise!)
"""
from __future__ import annotations

import json
from pathlib import Path

from build_timeline_part1 import ROOT, adjust_c05_tail, fmt_srt_ts

AUDIO_DIR = ROOT / "audio" / "part3"


def main() -> None:
    report = json.loads((AUDIO_DIR / "timing_report.json").read_text(encoding="utf-8"))
    clips = report["clips"]
    by_id = {c["id"]: c for c in clips}
    c01, c02, c03, c04, c05, c06, c07, c08 = [by_id[f"c0{i}"] for i in range(1, 9)]

    trans_dur = 0.7
    # Space out the 8 lines with dramatic suspense beats across the 30.0s canvas
    starts = {
        "c01": 0.70,
        "c02": 4.35,
        "c03": 10.55,
        "c04": 12.80,
        "c05": 16.00,
        "c06": 18.50,
        "c07": 21.90,
        "c08": 25.10,
    }
    scene0_dur = 10.0
    slot1_start = round(scene0_dur - trans_dur, 2)  # 9.30s
    scene1_dur = round(30.0 - slot1_start, 2)       # 20.70s

    srt_blocks = []
    for idx, c in enumerate(clips, 1):
        c["start"] = starts[c["id"]]
        c["speech_end"] = round(c["start"] + c["speech_dur"], 3)
        c["file_end"] = c["speech_end"]
        srt_blocks.append(
            f"{idx}\n{fmt_srt_ts(c['start'])} --> {fmt_srt_ts(c['speech_end'])}\n{c['speaker']}: {c['text']}\n"
        )

    # Ensure c08 tail ends cleanly at 29.90s (< 30.0s) so BGM stays alive through cliffhanger fade-out
    desired_c08_total = max(c08["speech_dur"] + 0.08, 29.90 - c08["start"])
    actual_c08_dur = adjust_c05_tail(ROOT / c08["wav"], desired_c08_total, c08["speech_dur"])
    c08["file_end"] = round(c08["start"] + actual_c08_dur, 4)

    (AUDIO_DIR / "part3.srt").write_text("\n".join(srt_blocks), encoding="utf-8")
    (AUDIO_DIR / "timing_report.json").write_text(
        json.dumps({"scene0_dur": scene0_dur, "clips": clips}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # Scene 0 choreography: Khăn Đỏ walks up to Grandma's ajar door, stops puzzled, then steps toward door
    kd0_stop1 = round(c01["start"] + 1.5, 2)
    kd0_enter_door = round(c02["speech_end"] - 0.3, 2)

    # Scene 1 choreography: Khăn Đỏ steps tentatively closer on Q1/Q2, then recoils scared on Q3/c08!
    q1_step_end = round(c03["start"] + 0.9, 2)
    q2_step_start = round(c05["start"] - 0.1, 2)
    q2_step_end = round(c05["start"] + 0.8, 2)
    recoil_start = round(c08["start"] - 0.05, 2)
    recoil_end = round(min(29.8, c08["start"] + 0.65), 2)

    timeline = {
        "name": "Cô Bé Quàng Khăn Đỏ — Đợt 3 (1:00–1:30): Nhà Bà Dưới Gốc Sồi & Ba Câu Hỏi Kinh Điển",
        "output": "../../out/khan_do/part3.mp4",
        "video": {
            "width": 1920,
            "height": 1080,
            "fps": 30,
            "video_bitrate_kbps": 7000,
            "audio_bitrate_kbps": 160,
        },
        "scenes": [
            {
                "image": "assets/backgrounds/05_ngoai_nha_ba.png",
                "duration": scene0_dur,
                "fit": "cover",
                "effects": [
                    {"op": "fade_in", "duration": 0.4, "color": "#000000"},
                    {
                        "op": "ken_burns",
                        "start_scale": 1.0,
                        "end_scale": 1.05,
                        "from_x": 0.46,
                        "from_y": 0.52,
                        "to_x": 0.55,
                        "to_y": 0.52,
                    },
                ],
            },
            {
                "image": "assets/backgrounds/06_phong_ba.png",
                "duration": scene1_dur,
                "fit": "cover",
                "transition_in": {"type": "fade", "duration": trans_dur},
                "effects": [
                    {"op": "vignette", "strength": 0.36, "softness": 0.55},
                    {
                        "op": "ken_burns",
                        "start_scale": 1.0,
                        "end_scale": 1.08,
                        "from_x": 0.50,
                        "from_y": 0.52,
                        "to_x": 0.56,
                        "to_y": 0.50,
                    },
                    {
                        "op": "camera_shake",
                        "amplitude_px": 10.0,
                        "start": round(c08["start"] - slot1_start, 2),
                        "duration": 0.55,
                    },
                    {"op": "fade_out", "duration": 0.35, "color": "#000000"},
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
                for c in clips
            ],
            "pipeline": [
                {"op": "audio_voice_polish", "trim_silence": False, "target_lufs": -16.0},
                {
                    "op": "audio_bgm_ducking",
                    "file": "assets/bgm/bgm_hoi_hop.wav",
                    "bgm_gain_db": -9.0,
                    "duck_db": -12.5,
                    "loop": True,
                },
            ],
        },
        "captions": {
            "srt": "audio/part3/part3.srt",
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
            "seed": 2028,
            "actors": [
                {
                    "id": "soi_vong0",
                    "rig": "assets/rigs/soi_gia_ba/rig.json",
                    "scene": 0,
                    "z": 1,
                    "start": 0.0,
                    "end": scene0_dur,
                    "opacity": 0.0,
                    "path": [[0.0, 1260, 760]],
                },
                {
                    "id": "khan_do0",
                    "rig": "assets/rigs/khan_do/rig.json",
                    "scene": 0,
                    "z": 5,
                    "start": 0.0,
                    "end": scene0_dur,
                    "scale": 0.76,
                    "facing": "right",
                    "path": [
                        [0.0, 230, 902],
                        [kd0_stop1, 780, 902],
                        [kd0_enter_door, 780, 902],
                        [scene0_dur, 1135, 875],
                    ],
                    "actions": [
                        {"name": "walk", "start": 0.0, "end": kd0_stop1},
                        {"name": "walk", "start": kd0_enter_door, "end": scene0_dur},
                    ],
                    "expressions": [
                        {"t": round(c01["start"] + 1.3, 2), "name": "surprised"},
                        {"t": round(c02["start"] + 0.6, 2), "name": "default"},
                    ],
                    "blink": {"mode": "auto", "at": [2.4, 6.2]},
                },
                {
                    "id": "soi_ba",
                    "rig": "assets/rigs/soi_gia_ba/rig.json",
                    "scene": 1,
                    "z": 4,
                    "start": slot1_start,
                    "end": 30.0,
                    "scale": 0.88,
                    "facing": "left",
                    "path": [[slot1_start, 1475, 725]],
                    "actions": [
                        {"name": "lunge", "start": round(c08["start"] - 0.05, 2), "end": 30.0},
                    ],
                    "expressions": [
                        {"t": round(c04["start"], 2), "name": "happy"},
                        {"t": round(c05["start"], 2), "name": "default"},
                        {"t": round(c06["start"], 2), "name": "happy"},
                        {"t": round(c07["start"], 2), "name": "default"},
                        {"t": round(c08["start"] - 0.08, 2), "name": "fierce"},
                    ],
                    "blink": {"mode": "auto", "at": [12.0, 17.5, 22.8]},
                },
                {
                    "id": "khan_do1",
                    "rig": "assets/rigs/khan_do/rig.json",
                    "scene": 1,
                    "z": 6,
                    "start": slot1_start,
                    "end": 30.0,
                    "scale": 0.78,
                    "facing": "right",
                    "path": [
                        [slot1_start, 390, 902],
                        [q1_step_end, 575, 902],
                        [q2_step_start, 575, 902],
                        [q2_step_end, 710, 902],
                        [recoil_start, 710, 902],
                        [recoil_end, 535, 902],
                    ],
                    "actions": [
                        {"name": "walk", "start": slot1_start, "end": q1_step_end},
                        {"name": "walk", "start": q2_step_start, "end": q2_step_end},
                        {"name": "scared", "start": recoil_start, "end": 30.0},
                    ],
                    "expressions": [
                        {"t": round(c03["start"], 2), "name": "surprised"},
                        {"t": round(c05["start"], 2), "name": "surprised"},
                        {"t": round(c07["start"], 2), "name": "scared"},
                    ],
                    "blink": {"mode": "auto", "at": [13.2, 18.8, 24.0]},
                },
            ],
        },
    }

    (ROOT / "part3.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"OK: Wrote part3.json (scene0={scene0_dur}s, scene1={scene1_dur}s, slot1_start={slot1_start}s, total=30.0s)")


if __name__ == "__main__":
    main()
