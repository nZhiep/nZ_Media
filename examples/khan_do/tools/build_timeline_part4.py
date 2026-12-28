"""Assemble examples/khan_do/part4.json (30.0s = 900 frames @ 30fps, 1:30-2:00):
- Scene 0: Forest Ranger bursts into Grandma's bedroom, shields Red Riding Hood, and chases Wolf out!
- Scene 1: Warm sunlit tea table reunion with Grandma, Ranger, and Red Riding Hood waving goodbye.
"""
from __future__ import annotations

import json
from pathlib import Path

from build_timeline_part1 import ROOT, adjust_c05_tail, fmt_srt_ts

AUDIO_DIR = ROOT / "audio" / "part4"


def main() -> None:
    clips = json.loads((AUDIO_DIR / "timing_report.json").read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in clips}
    c01, c02, c03, c04, c05 = [by_id[f"c0{i}"] for i in range(1, 6)]

    trans_dur = 0.8
    c03_end = float(c03["speech_end"])
    scene0_dur = round(max(15.2, min(16.8, c03_end + 1.35)), 2)
    slot1_start = round(scene0_dur - trans_dur, 2)
    scene1_dur = round(30.0 - slot1_start, 2)

    min_c04_start = round(scene0_dur + 0.65, 2)
    if c04["start"] < min_c04_start:
        c04["start"] = min_c04_start
    c04["speech_end"] = round(c04["start"] + c04["speech_dur"], 3)
    c04["file_end"] = c04["speech_end"]

    min_c05_start = round(c04["speech_end"] + 0.55, 2)
    if c05["start"] < min_c05_start:
        c05["start"] = min_c05_start
    c05["speech_end"] = round(c05["start"] + c05["speech_dur"], 3)

    desired_c05_total = max(c05["speech_dur"] + 0.08, 29.90 - c05["start"])
    actual_c05_dur = adjust_c05_tail(ROOT / c05["wav"], desired_c05_total, c05["speech_dur"])
    c05["file_end"] = round(c05["start"] + actual_c05_dur, 4)

    srt_blocks = []
    for idx, c in enumerate([c01, c02, c03, c04, c05], 1):
        srt_blocks.append(
            f"{idx}\n{fmt_srt_ts(c['start'])} --> {fmt_srt_ts(c['speech_end'])}\n{c['speaker']}: {c['text']}\n"
        )
    (AUDIO_DIR / "part4.srt").write_text("\n".join(srt_blocks), encoding="utf-8")
    (AUDIO_DIR / "timing_report.json").write_text(json.dumps(clips, ensure_ascii=False, indent=2), encoding="utf-8")

    # Scene 0 choreography: Ranger Rescue!
    kl_enter_start = round(max(3.6, c02["start"] - 1.05), 2)
    kl_enter_end = round(c02["start"] - 0.05, 2)
    kl_point_start = round(c02["start"] + 0.15, 2)
    kl_point_end = round(min(c02["speech_end"], kl_point_start + 1.8), 2)

    soi_flee_jump_start = round(c03["start"] - 0.15, 2)
    soi_flee_run_start = round(c03["start"] + 0.65, 2)
    soi_flee_end = round(min(scene0_dur - 0.1, c03_end + 0.85), 2)

    # Scene 1 choreography: Tea-Party Finale!
    kd_nod_start = round(c05["start"] + 0.35, 2)
    kd_nod_end = round(kd_nod_start + 1.6, 2)
    finale_wave_start = round(max(kd_nod_end + 0.3, c05["speech_end"] - 0.3), 2)
    kl_wave_end = round(min(29.8, finale_wave_start + 2.0), 2)
    kd_wave_end = round(min(29.85, finale_wave_start + 2.0), 2)

    timeline = {
        "name": "Cô Bé Quàng Khăn Đỏ — Đợt 4 (1:30–2:00): Bác Kiểm Lâm Giải Cứu & Tiệc Trà Bên Bà Ngoại",
        "output": "../../out/khan_do/part4.mp4",
        "video": {
            "width": 1920,
            "height": 1080,
            "fps": 30,
            "video_bitrate_kbps": 7000,
            "audio_bitrate_kbps": 160,
        },
        "scenes": [
            {
                "image": "assets/backgrounds/06_phong_ba.png",
                "duration": scene0_dur,
                "fit": "cover",
                "effects": [
                    {"op": "fade_in", "duration": 0.35, "color": "#000000"},
                    {"op": "camera_shake", "amplitude_px": 11.0, "start": 0.25, "duration": 0.45},
                    {"op": "camera_shake", "amplitude_px": 12.0, "start": kl_enter_end, "duration": 0.45},
                ],
            },
            {
                "image": "assets/backgrounds/07_ban_tra.png",
                "duration": scene1_dur,
                "fit": "cover",
                "transition_in": {"type": "fade", "duration": trans_dur},
                "effects": [
                    {
                        "op": "ken_burns",
                        "start_scale": 1.04,
                        "end_scale": 1.0,
                        "from_x": 0.50,
                        "from_y": 0.50,
                        "to_x": 0.50,
                        "to_y": 0.50,
                    },
                    {"op": "fade_out", "duration": 0.85, "color": "#000000"},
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
            "srt": "audio/part4/part4.srt",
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
            "seed": 2029,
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
                        [0.0, 560, 902],
                        [1.2, 415, 902],
                        [kl_enter_start, 415, 902],
                        [kl_enter_end, 345, 902],
                    ],
                    "actions": [
                        {"name": "scared", "start": 0.0, "end": kl_enter_end},
                        {"name": "wave", "start": round(soi_flee_run_start + 1.2, 2), "end": round(min(scene0_dur, soi_flee_run_start + 3.2), 2)},
                    ],
                    "expressions": [
                        {"t": 0.0, "name": "scared"},
                        {"t": kl_enter_end, "name": "surprised"},
                        {"t": round(soi_flee_run_start + 0.8, 2), "name": "happy"},
                    ],
                    "blink": {"mode": "auto", "at": [2.4, 7.2, 12.6]},
                },
                {
                    "id": "soi0",
                    "rig": "assets/rigs/soi/rig.json",
                    "scene": 0,
                    "z": 5,
                    "start": 0.0,
                    "end": scene0_dur,
                    "scale": 0.86,
                    "facing": "auto",
                    "path": [
                        [0.0, 1360, 902],
                        [2.4, 1140, 902],
                        [soi_flee_run_start, 1135, 902],
                        [soi_flee_end, 2140, 902],
                    ],
                    "actions": [
                        {"name": "walk", "start": 0.0, "end": 2.4},
                        {"name": "scared", "start": soi_flee_jump_start, "end": soi_flee_run_start},
                        {"name": "run", "start": soi_flee_run_start, "end": soi_flee_end},
                    ],
                    "expressions": [
                        {"t": 0.0, "name": "happy"},
                        {"t": kl_enter_end, "name": "scared"},
                    ],
                    "blink": {"mode": "auto", "at": [2.0, 6.8]},
                },
                {
                    "id": "kiem_lam0",
                    "rig": "assets/rigs/bac_kiem_lam/rig.json",
                    "scene": 0,
                    "z": 7,
                    "start": 0.0,
                    "end": scene0_dur,
                    "scale": 0.88,
                    "facing": "right",
                    "path": [
                        [0.0, -220, 900],
                        [kl_enter_start, -180, 900],
                        [kl_enter_end, 715, 900],
                    ],
                    "actions": [
                        {"name": "run", "start": kl_enter_start, "end": kl_enter_end},
                        {"name": "point", "start": kl_point_start, "end": kl_point_end},
                        {"name": "nod", "start": round(soi_flee_run_start + 1.4, 2), "end": round(min(scene0_dur, soi_flee_run_start + 3.0), 2)},
                    ],
                    "expressions": [
                        {"t": round(soi_flee_run_start + 1.0, 2), "name": "happy"},
                    ],
                    "blink": {"mode": "auto", "at": [7.5, 12.2]},
                },
                {
                    "id": "kiem_lam1",
                    "rig": "assets/rigs/bac_kiem_lam/rig.json",
                    "scene": 1,
                    "z": 4,
                    "start": slot1_start,
                    "end": 30.0,
                    "scale": 0.86,
                    "facing": "right",
                    "path": [[slot1_start, 340, 884]],
                    "actions": [
                        {"name": "nod", "start": round(c04["start"] + 1.2, 2), "end": round(c04["start"] + 2.8, 2)},
                        {"name": "wave", "start": finale_wave_start, "end": kl_wave_end},
                    ],
                    "expressions": [
                        {"t": round(slot1_start + 0.3, 2), "name": "happy"},
                    ],
                    "blink": {"mode": "auto", "at": [17.8, 23.4, 28.0]},
                },
                {
                    "id": "khan_do1",
                    "rig": "assets/rigs/khan_do/rig.json",
                    "scene": 1,
                    "z": 6,
                    "start": slot1_start,
                    "end": 30.0,
                    "scale": 0.76,
                    "facing": "right",
                    "path": [[slot1_start, 635, 888]],
                    "actions": [
                        {"name": "nod", "start": kd_nod_start, "end": kd_nod_end},
                        {"name": "wave", "start": finale_wave_start, "end": kd_wave_end},
                    ],
                    "expressions": [
                        {"t": round(slot1_start + 0.2, 2), "name": "happy"},
                    ],
                    "blink": {"mode": "auto", "at": [18.5, 24.2, 28.4]},
                },
                {
                    "id": "ba1",
                    "rig": "assets/rigs/ba/rig.json",
                    "scene": 1,
                    "z": 5,
                    "start": slot1_start,
                    "end": 30.0,
                    "scale": 0.86,
                    "facing": "left",
                    "path": [[slot1_start, 1435, 886]],
                    "actions": [
                        {"name": "wave", "start": finale_wave_start, "end": 29.85},
                    ],
                    "expressions": [
                        {"t": round(c04["start"] + 1.8, 2), "name": "happy"},
                    ],
                    "blink": {"mode": "auto", "at": [17.0, 22.6, 27.5]},
                },
            ],
        },
    }

    (ROOT / "part4.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"OK: Wrote part4.json (scene0={scene0_dur}s, scene1={scene1_dur}s, slot1_start={slot1_start}s, total=30.0s)")


if __name__ == "__main__":
    main()
