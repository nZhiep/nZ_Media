"""Synthesize Batch 1 Vietnamese dialogue via NZM-Voice (Doc Viet + WORLD A9),
slice individual 48kHz stereo clips, generate Vietnamese 5-viseme JSON marks,
and write part1.srt + timing_report.json.
"""
from __future__ import annotations

import json
import re
import subprocess
import unicodedata
import wave
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MEDIA_ROOT = ROOT.parents[1]
OUT_DIR = ROOT / "audio" / "part1"
RATE = 48000

NZM_VOICE = MEDIA_ROOT / "out" / "a13" / "bundle" / "NZM-Voice" / "NZM-Voice.exe"

LINES_SPEC = [
    {
        "id": "c01",
        "role": "me",
        "actor_id": "me0",
        "speaker": "Mẹ",
        "start_target": 0.55,
        "emotion": "diu-dang",
        "text": "Khăn Đỏ ơi, con mang giỏ bánh táo này sang biếu Bà nhé!",
    },
    {
        "id": "c02",
        "role": "me",
        "actor_id": "me0",
        "speaker": "Mẹ",
        "gap_after_prev": 0.45,
        "emotion": "an-ui",
        "text": "Nhớ đi thẳng đường lớn, đừng la cà vào rừng sâu nghe con!",
    },
    {
        "id": "c03",
        "role": "khan_do",
        "actor_id": "khan_do0",
        "speaker": "Khăn Đỏ",
        "gap_after_prev": 0.50,
        "emotion": "vui",
        "text": "Vâng ạ! Con đi ngay đây, con chào Mẹ ạ!",
    },
    {
        "id": "c04",
        "role": "khan_do",
        "actor_id": "khan_do1",
        "speaker": "Khăn Đỏ",
        "start_target": 15.65,
        "emotion": "vui",
        "text": "Trời hôm nay nắng đẹp quá, chim hót líu lo khắp cả khu rừng!",
    },
    {
        "id": "c05",
        "role": "khan_do",
        "actor_id": "khan_do1",
        "speaker": "Khăn Đỏ",
        "start_target": 21.70,
        "emotion": "phan-khich",
        "text": "Chắc Bà Ngoại sẽ thích bánh táo thơm phức của Mẹ lắm đây!",
        "pad_until_timeline_s": 29.92,
    },
]


def syllable_viseme(word: str) -> tuple[bool, str | None]:
    """Map a Vietnamese syllable to (starts_with_bilabial, primary_vowel_viseme)."""
    w = unicodedata.normalize("NFC", word).casefold()
    # Strip tone marks to inspect base vowels cleanly while keeping circumflex/breve/horn
    decomp = unicodedata.normalize("NFD", w)
    # Remove combining acute, grave, hook above, tilde, dot below (\u0301 \u0300 \u0309 \u0303 \u0323)
    base = "".join(ch for ch in decomp if ch not in "\u0300\u0301\u0303\u0309\u0323")
    base = unicodedata.normalize("NFC", base)

    bilabial = base.startswith(("m", "b", "p"))
    if any(v in base for v in ("uô", "ua", "ươ", "ưa", "u", "ô", "o", "ơ", "ư")):
        # Check if open diphthong like 'oa', 'oe', 'ao', 'au' -> round or open
        if any(v in base for v in ("oa", "ăn", "am", "an", "ang", "anh", "ach", "ap", "at", "ac")):
            vowel = "open"
        else:
            vowel = "round"
    elif any(v in base for v in ("iê", "ia", "yê", "i", "y", "ê", "e")):
        vowel = "flat"
    elif any(v in base for v in ("a", "ă", "â")):
        vowel = "open"
    else:
        vowel = None
    return bilabial, vowel


def build_visemes_for_clip(mono: np.ndarray, text: str) -> dict:
    """Detect voiced syllable nuclei in 48kHz mono signal and align Vietnamese syllable visemes."""
    words = re.findall(r"[\wÀ-ỹ]+", text)
    if not words or len(mono) < 2400:
        return {"version": 1, "manual": [], "aligned": []}

    hop = 480  # 10 ms
    n_blocks = len(mono) // hop
    if n_blocks < 4:
        return {"version": 1, "manual": [], "aligned": []}

    frames = mono[: n_blocks * hop].reshape(n_blocks, hop)
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    db = 20.0 * np.log10(np.maximum(rms, 1e-5))
    peak_db = float(np.percentile(db, 92))
    thr_db = max(-44.0, peak_db - 18.0)

    active = db >= thr_db
    # Group contiguous active windows into syllable-like voiced bursts (merge gaps <= 20ms)
    segs: list[list[int]] = []
    i = 0
    while i < n_blocks:
        if not active[i]:
            i += 1
            continue
        j = i + 1
        while j < n_blocks and active[j]:
            j += 1
        if segs and (i - segs[-1][1]) <= 2:
            segs[-1][1] = j
        elif (j - i) >= 3:
            segs.append([i, j])
        i = j

    # Split overly long continuous segments into sub-syllables at local energy dips
    refined: list[tuple[int, int]] = []
    for s0, s1 in segs:
        length = s1 - s0
        if length <= 26:
            refined.append((s0, s1))
        else:
            n_parts = max(2, min(len(words), round(length / 17)))
            cuts = [s0]
            step = length / n_parts
            for k in range(1, n_parts):
                center = int(round(s0 + k * step))
                lo = max(cuts[-1] + 5, center - 4)
                hi = min(s1 - 5, center + 5)
                if lo < hi:
                    dip = lo + int(np.argmin(db[lo:hi]))
                    cuts.append(dip)
            cuts.append(s1)
            for a, b in zip(cuts, cuts[1:]):
                if b - a >= 4:
                    refined.append((a, b))

    if not refined:
        return {"version": 1, "manual": [], "aligned": []}

    dur_s = len(mono) / RATE
    marks: list[dict] = []
    n_seg = len(refined)
    n_w = len(words)

    for idx, (b0, b1) in enumerate(refined):
        w_idx = min(n_w - 1, int(round(idx * (n_w - 1) / max(1, n_seg - 1))))
        bilabial, vowel = syllable_viseme(words[w_idx])
        t0 = round(b0 * 0.01, 4)
        t1 = round(min(dur_s - 0.01, b1 * 0.01), 4)
        if t1 - t0 < 0.05:
            continue

        if bilabial and (t1 - t0) >= 0.11:
            c_end = round(t0 + min(0.055, (t1 - t0) * 0.35), 4)
            marks.append({"start": t0, "end": c_end, "shape": "closed"})
            t0 = round(c_end + 0.005, 4)

        if vowel in ("round", "flat", "open") and (t1 - t0) >= 0.045:
            v_start = round(t0 + 0.01, 4)
            v_end = round(t1 - 0.01, 4)
            if v_end - v_start >= 0.035:
                marks.append({"start": v_start, "end": v_end, "shape": vowel})

    # Enforce strict ascending non-overlapping invariant
    clean: list[dict] = []
    last_end = 0.0
    for m in marks:
        s = max(last_end, round(m["start"], 4))
        e = min(round(dur_s - 0.005, 4), round(m["end"], 4))
        if e - s >= 0.032:
            clean.append({"start": s, "end": e, "shape": m["shape"]})
            last_end = e
    return {"version": 1, "manual": [], "aligned": clean}


def fmt_srt_ts(sec: float) -> str:
    ms = max(0, int(round(sec * 1000.0)))
    hh = ms // 3_600_000
    mm = (ms // 60_000) % 60
    ss = (ms // 1000) % 60
    rem = ms % 1000
    return f"{hh:02d}:{mm:02d}:{ss:02d},{rem:03d}"


def write_wav_stereo(path: Path, stereo: np.ndarray) -> None:
    pcm = np.clip(np.rint(stereo * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setparams((2, 2, RATE, len(pcm), "NONE", "not compressed"))
        wf.writeframes(pcm.tobytes())


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cache_dir = ROOT / ".nzm-cache"

    # Step 1: Run NZM-Voice once on generous spacing (every 10s on a 60s scratch canvas)
    # to synthesize all 5 lines with Doc Viet + WORLD character voices & emotions.
    scratch_wav = OUT_DIR / "_scratch_a9.wav"
    scratch_manifest = OUT_DIR / "_voices_part1_scratch.json"
    a9_project = {
        "version": 1,
        "duration": 60.0,
        "output": scratch_wav.name,
        "actors": {
            "me": {
                "label": "Mẹ",
                "tts_voice": "doan_trang",
                "tone": "goc",
                "speed": 1.0,
                "voice": "nu-am",
                "gain_db": 0.5,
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
                "start": idx * 10.0,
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

    # Step 2: Slice each clip, compute sequential/targeted timestamps, generate visemes & SRT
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

        # Build viseme marks strictly on the active speech portion (even if trailing silence is padded)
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
                "wav": f"audio/part1/{spec['id']}.wav",
                "visemes": f"audio/part1/{spec['id']}.json",
                "text": spec["text"],
            }
        )
        srt_blocks.append(
            f"{idx}\n{fmt_srt_ts(start_s)} --> {fmt_srt_ts(speech_end_s)}\n{spec['speaker']}: {spec['text']}\n"
        )
        prev_end = speech_end_s

    # Clean up temporary scratch mix
    scratch_wav.unlink(missing_ok=True)
    scratch_manifest.unlink(missing_ok=True)

    (OUT_DIR / "part1.srt").write_text("\n".join(srt_blocks), encoding="utf-8")
    (OUT_DIR / "timing_report.json").write_text(
        json.dumps(timed_clips, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(timed_clips, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
