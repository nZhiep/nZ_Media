"""Synthesize Batch 3 Vietnamese dialogue (8 lines: Outside Grandma's Cottage +
Three Classic Questions with Wolf faking Grandma's high voice then dropping to real roar),
generate 5-viseme JSON marks, and write part3.srt + timing_report.json.
"""
from __future__ import annotations

import json
import subprocess
import wave
from pathlib import Path
import numpy as np

from build_audio_part1 import (
    NZM_VOICE,
    RATE,
    ROOT,
    build_visemes_for_clip,
    fmt_srt_ts,
    write_wav_stereo,
)

OUT_DIR = ROOT / "audio" / "part3"

LINES_SPEC = [
    {
        "id": "c01",
        "role": "khan_do",
        "actor_id": "khan_do0",
        "speaker": "Khăn Đỏ",
        "start_target": 0.45,
        "emotion": "to-mo",
        "text": "Bà ơi, cháu đến thăm Bà đây! Ơ, sao cửa mở sẵn thế nhỉ?",
    },
    {
        "id": "c02",
        "role": "soi_gia",
        "actor_id": "soi_vong0",
        "speaker": "Sói (giả Bà)",
        "gap_after_prev": 0.32,
        "emotion": "ngai-ngu",
        "text": "Cháu yêu đấy à, đẩy cửa vào đi con, Bà mệt nằm trên giường đây!",
    },
    {
        "id": "c03",
        "role": "khan_do",
        "actor_id": "khan_do1",
        "speaker": "Khăn Đỏ",
        "scene1_first": True,
        "emotion": "ngac-nhien",
        "text": "Bà ơi, sao hôm nay tai Bà to thế ạ?",
    },
    {
        "id": "c04",
        "role": "soi_gia",
        "actor_id": "soi_ba",
        "speaker": "Sói (giả Bà)",
        "gap_after_prev": 0.25,
        "emotion": "diu-dang",
        "text": "Tai Bà to để nghe giọng cháu rõ hơn đấy mà!",
    },
    {
        "id": "c05",
        "role": "khan_do",
        "actor_id": "khan_do1",
        "speaker": "Khăn Đỏ",
        "gap_after_prev": 0.30,
        "emotion": "to-mo",
        "text": "Thế sao mắt Bà lại to và sáng quắc thế ạ?",
    },
    {
        "id": "c06",
        "role": "soi_gia",
        "actor_id": "soi_ba",
        "speaker": "Sói (giả Bà)",
        "gap_after_prev": 0.25,
        "emotion": "tinh-nghich",
        "text": "Mắt Bà to để nhìn cháu yêu rõ hơn chứ sao!",
    },
    {
        "id": "c07",
        "role": "khan_do",
        "actor_id": "khan_do1",
        "speaker": "Khăn Đỏ",
        "gap_after_prev": 0.32,
        "emotion": "so-hai",
        "text": "Ơ, còn miệng Bà sao hôm nay rộng và nhiều răng thế?!",
    },
    {
        "id": "c08",
        "role": "soi_that",
        "actor_id": "soi_ba",
        "speaker": "Sói Xám",
        "gap_after_prev": 0.22,
        "emotion": "tuc-gian",
        "text": "Là để ta lấy hết giỏ bánh ngon của cháu đấy!",
    },
]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cache_dir = ROOT / ".nzm-cache"

    scratch_wav = OUT_DIR / "_scratch_a9_p3.wav"
    scratch_manifest = OUT_DIR / "_voices_part3_scratch.json"
    a9_project = {
        "version": 1,
        "duration": 96.0,
        "output": scratch_wav.name,
        "actors": {
            "khan_do": {
                "label": "Khăn Đỏ",
                "tts_voice": "truc_ly",
                "tone": "goc",
                "speed": 1.0,
                "voice": "be-gai",
                "gain_db": 0.5,
            },
            "soi_gia": {
                "label": "Sói giả giọng Bà",
                "tts_voice": "thanh_binh",
                "tone": "goc",
                "speed": 1.0,
                "voice": "nguoi-gia",
                "pitch": 3.2,
                "formant": 1.07,
                "breath": 1.15,
                "gain_db": 0.6,
            },
            "soi_that": {
                "label": "Sói Xám lộ giọng thật",
                "tts_voice": "thanh_binh",
                "tone": "goc",
                "speed": 1.0,
                "voice": "nam-tram",
                "pitch": -1.2,
                "formant": 0.94,
                "gain_db": 1.5,
            },
        },
        "lines": [
            {
                "actor": item["role"],
                "start": idx * 11.0,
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

    # Extract clips first so we know exact durations of all 8 lines before laying out timestamps!
    extracted = []
    for spec, line_rep in zip(LINES_SPEC, rep["lines"]):
        sf = int(line_rep["start_frame"])
        nf = int(line_rep["frames"])
        clip_stereo = raw[sf : sf + nf].copy()
        extracted.append((spec, clip_stereo, nf / RATE))

    # Compute adaptive gap scale if total speech is long so everything lands <= 29.25s cleanly
    s0_speech = extracted[0][2] + extracted[1][2]
    s1_speech = sum(x[2] for x in extracted[2:])
    default_s1_gaps = sum(float(x[0].get("gap_after_prev", 0.0)) for x in extracted[3:])
    scene0_dur = round(max(8.6, 0.45 + s0_speech + 0.32 + 1.35), 2)
    c03_earliest = round(scene0_dur + 0.45, 2)
    projected_end = c03_earliest + s1_speech + default_s1_gaps
    gap_scale = 1.0
    if projected_end > 29.15:
        avail_gaps = max(0.55, 29.15 - c03_earliest - s1_speech)
        gap_scale = min(1.0, avail_gaps / max(0.01, default_s1_gaps))

    timed_clips = []
    srt_blocks = []
    prev_end = 0.0

    for idx, (spec, clip_stereo, speech_dur) in enumerate(extracted, 1):
        if "start_target" in spec:
            start_s = round(float(spec["start_target"]), 3)
        elif spec.get("scene1_first"):
            start_s = c03_earliest
        else:
            gap = float(spec["gap_after_prev"]) * (gap_scale if idx >= 4 else 1.0)
            start_s = round(prev_end + max(0.12, gap), 3)
        speech_end_s = round(start_s + speech_dur, 3)

        vis_obj = build_visemes_for_clip(clip_stereo.mean(axis=1), spec["text"])

        if idx == len(extracted):
            target_end = 29.90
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
                "wav": f"audio/part3/{spec['id']}.wav",
                "visemes": f"audio/part3/{spec['id']}.json",
                "text": spec["text"],
            }
        )
        srt_blocks.append(
            f"{idx}\n{fmt_srt_ts(start_s)} --> {fmt_srt_ts(speech_end_s)}\n{spec['speaker']}: {spec['text']}\n"
        )
        prev_end = speech_end_s

    scratch_wav.unlink(missing_ok=True)
    scratch_manifest.unlink(missing_ok=True)

    (OUT_DIR / "part3.srt").write_text("\n".join(srt_blocks), encoding="utf-8")
    (OUT_DIR / "timing_report.json").write_text(
        json.dumps({"scene0_dur": scene0_dur, "clips": timed_clips}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps({"scene0_dur": scene0_dur, "clips": timed_clips}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
