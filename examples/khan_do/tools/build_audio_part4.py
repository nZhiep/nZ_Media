"""Synthesize Batch 4 Vietnamese dialogue (5 lines: Forest Ranger rescue + Grandma tea party
& Red Riding Hood's moral lesson) via NZM-Voice, generate 5-viseme JSON marks,
and write part4.srt + timing_report.json.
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

OUT_DIR = ROOT / "audio" / "part4"

LINES_SPEC = [
    {
        "id": "c01",
        "role": "khan_do",
        "actor_id": "khan_do0",
        "speaker": "Khăn Đỏ",
        "start_target": 0.45,
        "emotion": "hot-hoang",
        "text": "Á! Bác Kiểm Lâm ơi cứu cháu với, có Sói Xám giả làm Bà!",
    },
    {
        "id": "c02",
        "role": "kiem_lam",
        "actor_id": "kiem_lam0",
        "speaker": "Bác Kiểm Lâm",
        "start_target": 4.85,
        "emotion": "quyet-tam",
        "text": "Đứng lại ngay Sói Xám! Dám lẻn vào nhà dân dọa trẻ nhỏ hả?!",
    },
    {
        "id": "c03",
        "role": "soi",
        "actor_id": "soi0",
        "speaker": "Sói Xám",
        "start_target": 9.55,
        "emotion": "hoang_so_fallback",
        "text": "Ối, Bác Kiểm Lâm! Tôi chừa rồi, tôi không dám bén mảng tới đây nữa đâu!",
    },
    {
        "id": "c04",
        "role": "ba",
        "actor_id": "ba1",
        "speaker": "Bà Ngoại",
        "start_target": 15.85,
        "emotion": "triu-men",
        "text": "May nhờ Bác Kiểm Lâm kịp mở cửa tủ cứu Bà! Cháu của Bà bình an là tốt rồi.",
    },
    {
        "id": "c05",
        "role": "khan_do",
        "actor_id": "khan_do1",
        "speaker": "Khăn Đỏ",
        "start_target": 21.80,
        "emotion": "vui",
        "text": "Từ nay cháu xin nhớ kỹ lời Mẹ dặn, không la cà hay nghe lời người lạ nữa ạ!",
        "pad_until_timeline_s": 29.90,
    },
]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cache_dir = ROOT / ".nzm-cache"

    # Replace emotion placeholder with valid A9 emotion `khiep-so`
    for item in LINES_SPEC:
        if item["emotion"] == "hoang_so_fallback":
            item["emotion"] = "khiep-so"

    scratch_wav = OUT_DIR / "_scratch_a9_p4.wav"
    scratch_manifest = OUT_DIR / "_voices_part4_scratch.json"
    a9_project = {
        "version": 1,
        "duration": 65.0,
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
            "kiem_lam": {
                "label": "Bác Kiểm Lâm",
                "tts_voice": "quoc_tuan",
                "tone": "goc",
                "speed": 1.0,
                "voice": "nam",
                "pitch": -0.4,
                "gain_db": 1.2,
            },
            "soi": {
                "label": "Sói Xám",
                "tts_voice": "thanh_binh",
                "tone": "goc",
                "speed": 1.0,
                "voice": "nam-tram",
                "gain_db": 0.8,
            },
            "ba": {
                "label": "Bà Ngoại",
                "tts_voice": "ngoc_huyen",
                "tone": "goc",
                "speed": 1.0,
                "voice": "nguoi-gia",
                "pitch": 0.6,
                "gain_db": 0.8,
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

        start_s = max(round(prev_end + 0.35, 3), round(float(spec["start_target"]), 3)) if idx > 1 else round(float(spec["start_target"]), 3)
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
                "wav": f"audio/part4/{spec['id']}.wav",
                "visemes": f"audio/part4/{spec['id']}.json",
                "text": spec["text"],
            }
        )
        srt_blocks.append(
            f"{idx}\n{fmt_srt_ts(start_s)} --> {fmt_srt_ts(speech_end_s)}\n{spec['speaker']}: {spec['text']}\n"
        )
        prev_end = speech_end_s

    scratch_wav.unlink(missing_ok=True)
    scratch_manifest.unlink(missing_ok=True)

    (OUT_DIR / "part4.srt").write_text("\n".join(srt_blocks), encoding="utf-8")
    (OUT_DIR / "timing_report.json").write_text(
        json.dumps(timed_clips, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(timed_clips, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
