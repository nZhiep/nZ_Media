"""Synthesize Batch 2 Vietnamese dialogue via NZM-Voice (Doc Viet + WORLD A9),
slice individual 48kHz stereo clips, generate Vietnamese 5-viseme JSON marks,
and write part2.srt + timing_report.json.
"""
from __future__ import annotations

import json
import subprocess
import wave
from pathlib import Path
import numpy as np

from build_audio_part1 import (
    MEDIA_ROOT,
    NZM_VOICE,
    RATE,
    ROOT,
    build_visemes_for_clip,
    fmt_srt_ts,
    write_wav_stereo,
)

OUT_DIR = ROOT / "audio" / "part2"

LINES_SPEC = [
    {
        "id": "c01",
        "role": "soi",
        "actor_id": "soi0",
        "speaker": "Sói Xám",
        "start_target": 1.20,
        "emotion": "tinh-nghich",
        "text": "Chào cô bé quàng khăn đỏ! Cháu mang giỏ gì thơm thế, đi đâu một mình vậy?",
    },
    {
        "id": "c02",
        "role": "khan_do",
        "actor_id": "khan_do0",
        "speaker": "Khăn Đỏ",
        "gap_after_prev": 0.42,
        "emotion": "vui",
        "text": "Cháu mang bánh táo sang biếu Bà Ngoại ở ngôi nhà gỗ dưới gốc sồi cuối đường ạ!",
    },
    {
        "id": "c03",
        "role": "soi",
        "actor_id": "soi0",
        "speaker": "Sói Xám",
        "gap_after_prev": 0.42,
        "emotion": "diu-dang",
        "text": "Ồ, bên đồi kia có bao nhiêu hoa cúc vàng đẹp lắm, cháu hái tặng Bà một bó đi!",
    },
    {
        "id": "c04",
        "role": "khan_do",
        "actor_id": "khan_do1",
        "speaker": "Khăn Đỏ",
        "start_target": 17.10,
        "emotion": "phan-khich",
        "text": "Oa, đồi hoa rực rỡ quá! Mình hái nhanh một bó nhỏ chắc không muộn đâu!",
    },
    {
        "id": "c05",
        "role": "soi",
        "actor_id": "soi_xa",
        "speaker": "Sói Xám",
        "start_target": 23.20,
        "emotion": "dac-y",
        "text": "Hì hì, cứ mải hái hoa đi nhé, ta chạy đường tắt đến nhà Bà trước đây!",
        "pad_until_timeline_s": 29.90,
    },
]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cache_dir = ROOT / ".nzm-cache"

    scratch_wav = OUT_DIR / "_scratch_a9_p2.wav"
    scratch_manifest = OUT_DIR / "_voices_part2_scratch.json"
    a9_project = {
        "version": 1,
        "duration": 65.0,
        "output": scratch_wav.name,
        "actors": {
            "soi": {
                "label": "Sói Xám",
                "tts_voice": "thanh_binh",
                "tone": "goc",
                "speed": 1.0,
                "voice": "nam-tram",
                "gain_db": 0.8,
            },
            "khan_do": {
                "label": "Khăn Đỏ",
                "tts_voice": "truc_ly",
                "tone": "goc",
                "speed": 1.0,
                "voice": "be-gai",
                "gain_db": 0.5,
            },
        },
        "lines": [
            {
                "actor": item["role"],
                "start": idx * 12.0,
                "text": item["text"],
                "emotion": item["emotion"],
            }
            for idx, item in enumerate(LINES_SPEC)
        ],
    }
    scratch_manifest.write_text(json.dumps(a9_project, ensure_ascii=False, indent=2), encoding="utf-8")

    proc = subprocess.run(
        [str(NZM_VOICE), "render", str(scratch_manifest), "--cache", str(cache_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"NZM-Voice failed ({proc.returncode}): {proc.stdout}\n{proc.stderr}")
    rep = json.loads(proc.stdout)
    if not rep.get("ok"):
        raise RuntimeError(f"NZM-Voice error: {rep}")

    with wave.open(str(scratch_wav), "rb") as wf:
        raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").reshape(-1, 2).astype(np.float32) / 32768.0

    timed_clips = []
    srt_blocks = []
    prev_end = 0.0

    for idx, (spec, line_rep) in enumerate(zip(LINES_SPEC, rep["lines"]), 1):
        sf = int(line_rep["start_frame"])
        nf = int(line_rep["frames"])
        clip_stereo = raw[sf : sf + nf].copy()
        speech_dur = nf / RATE

        if "start_target" in spec:
            start_s = round(float(spec["start_target"]), 3)
        else:
            start_s = round(prev_end + float(spec["gap_after_prev"]), 3)
        speech_end_s = round(start_s + speech_dur, 3)

        vis_obj = build_visemes_for_clip(clip_stereo.mean(axis=1), spec["text"])

        if "pad_until_timeline_s" in spec:
            target_end = float(spec["pad_until_timeline_s"])
            need_frames = int(round((target_end - start_s) * RATE))
            if need_frames > len(clip_stereo):
                pad = np.zeros((need_frames - len(clip_stereo), 2), dtype=np.float32)
                clip_stereo = np.vstack([clip_stereo, pad])

        wav_path = OUT_DIR / f"{spec['id']}.wav"
        vis_path = OUT_DIR / f"{spec['id']}.json"
        write_wav_stereo(wav_path, clip_stereo)
        vis_path.write_text(json.dumps(vis_obj, indent=2) + "\n", encoding="utf-8")

        file_dur = len(clip_stereo) / RATE
        timed_clips.append(
            {
                "id": spec["id"],
                "actor_id": spec["actor_id"],
                "speaker": spec["speaker"],
                "start": start_s,
                "speech_end": speech_end_s,
                "speech_dur": round(speech_dur, 4),
                "file_end": round(start_s + file_dur, 4),
                "viseme_count": len(vis_obj["aligned"]),
                "wav": f"audio/part2/{spec['id']}.wav",
                "visemes": f"audio/part2/{spec['id']}.json",
                "text": spec["text"],
            }
        )
        srt_blocks.append(
            f"{idx}\n{fmt_srt_ts(start_s)} --> {fmt_srt_ts(speech_end_s)}\n{spec['speaker']}: {spec['text']}\n"
        )
        prev_end = speech_end_s

    scratch_wav.unlink(missing_ok=True)
    scratch_manifest.unlink(missing_ok=True)

    (OUT_DIR / "part2.srt").write_text("\n".join(srt_blocks), encoding="utf-8")
    (OUT_DIR / "timing_report.json").write_text(
        json.dumps(timed_clips, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(timed_clips, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
