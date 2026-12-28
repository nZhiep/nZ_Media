"""Lớp AI tiếng Việt nhẹ cho hệ sinh thái nZ Media (NZM 0.4 — V0/V1/V2/V3).

Ràng buộc kiến trúc:
- 0% PyTorch / 0% CUDA (chỉ dùng stdlib + NumPy + `wave` + import lười `nzvision.client`).
- Mọi hàm biến đổi dữ liệu đều trả về bản sao, không mutate list/dict đầu vào.
- Mọi tài nguyên file/`wave`/`subprocess` được đóng gọn (0 `ResourceWarning`).
"""
from __future__ import annotations

import copy
import difflib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
import wave
from pathlib import Path
from typing import Any, Callable

import numpy as np

# ── Đường dẫn mặc định ────────────────────────────────────────────────────────
_SDK_DIR = Path(__file__).resolve().parent
_SHARED_CODE_DIR = _SDK_DIR.parent
_MEDIA_ROOT = _SHARED_CODE_DIR.parent
DEFAULT_NZM_EXE = Path(os.environ.get("NZM_EXE") or (_MEDIA_ROOT / "dist" / "nzm.exe"))
_VISION_AI_DIR = _SHARED_CODE_DIR / "nZ_VisionAI"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ── Hằng số V2 (Cảm xúc -> sắc thái DSP A9) ──────────────────────────────────
EMOTION_TO_TONE_SPEED: dict[str, tuple[str, float]] = {
    "neutral": ("goc", 1.00),
    "happy": ("vui", 1.05),
    "sad": ("buon", 0.92),
    "angry": ("gian", 1.08),
    "excited": ("hao_hung", 1.10),
    "whisper": ("thi_tham", 0.90),
    "serious": ("nghiem_tuc", 0.96),
}

DEFAULT_VISION_PROMPT = (
    "Phân tích khung hình/trang truyện này cho sản xuất video tiếng Việt. "
    "Trả về DUY NHẤT một JSON hợp lệ với các khóa:\n"
    '"panels": danh sách vùng khung/bố cục (mảng object hoặc chuỗi),\n'
    '"characters": danh sách nhân vật xuất hiện (mảng chuỗi hoặc object),\n'
    '"active_speaker": tên nhân vật đang nói (chuỗi, có thể rỗng),\n'
    '"subtitle_occluded": true nếu vùng phụ đề dưới cùng dễ bị che khuất bởi chữ/nhân vật,\n'
    '"camera_hint": gợi ý chuyển động camera ("hold"|"ken_burns"|"zoom_in"|"zoom_out"|"pan_lr").'
)


# ── Tiện ích chuẩn hóa văn bản tiếng Việt ────────────────────────────────────
def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", str(text or ""))


def _collapse_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _strip_accents(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text)
    cleaned = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    cleaned = cleaned.replace("đ", "d").replace("Đ", "D")
    return unicodedata.normalize("NFC", cleaned)


def _normalize_for_wer(text: str) -> str:
    """Chuẩn hóa NFC + lowercase + bỏ dấu câu (giữ chữ tiếng Việt, số, khoảng trắng)."""
    s = _nfc(text).lower()
    chars: list[str] = []
    for ch in s:
        cat = unicodedata.category(ch)
        if cat[0] in ("L", "N", "M"):
            chars.append(ch)
        else:
            chars.append(" ")
    return _collapse_ws("".join(chars))


def _levenshtein_ops(ref: list[str] | str, hyp: list[str] | str) -> tuple[int, int, int, int]:
    """Tính khoảng cách Levenshtein + (substitutions, deletions, insertions)."""
    n = len(ref)
    m = len(hyp)
    if n == 0:
        return m, 0, 0, m
    if m == 0:
        return n, 0, n, 0

    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = i
    for j in range(1, m + 1):
        dp[0][j] = j

    for i in range(1, n + 1):
        ri = ref[i - 1]
        row = dp[i]
        prev = dp[i - 1]
        for j in range(1, m + 1):
            cost = 0 if ri == hyp[j - 1] else 1
            sub = prev[j - 1] + cost
            dele = prev[j] + 1
            ins = row[j - 1] + 1
            best = sub if sub <= dele else dele
            if ins < best:
                best = ins
            row[j] = best

    i, j = n, m
    subs = dels = inss = 0
    while i > 0 or j > 0:
        if i > 0 and j > 0:
            cost = 0 if ref[i - 1] == hyp[j - 1] else 1
            if dp[i][j] == dp[i - 1][j - 1] + cost:
                if cost:
                    subs += 1
                i -= 1
                j -= 1
                continue
        if i > 0 and dp[i][j] == dp[i - 1][j] + 1:
            dels += 1
            i -= 1
        else:
            inss += 1
            j -= 1
    return dp[n][m], subs, dels, inss


def _to_finite_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _extract_segment_text(seg: dict[str, Any]) -> str:
    raw = seg.get("text")
    if raw is not None and str(raw).strip():
        return str(raw).strip()
    dst = seg.get("dst_text")
    if dst is not None and str(dst).strip():
        return str(dst).strip()
    src = seg.get("src_text")
    if src is not None and str(src).strip():
        return str(src).strip()
    return ""


def _extract_glossary_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple, set)):
        out: list[str] = []
        for item in value:
            out.extend(_extract_glossary_strings(item))
        return out
    if isinstance(value, dict):
        out = []
        for k, v in value.items():
            extracted = _extract_glossary_strings(v)
            if isinstance(v, dict):
                out.extend(extracted)
            elif extracted:
                if isinstance(k, str):
                    out.append(k)
                out.extend(extracted)
        return out
    return []


# ── V0: ASR Quality, Hotwords, Re-decode, WER/CER ────────────────────────────
def build_asr_hotwords(
    glossary: dict[str, Any] | None,
    extra_terms: list[str] | None = None,
    *,
    max_chars: int = 240,
) -> str:
    """Tạo chuỗi `--hotwords` từ `NzmProject.glossary` + thuật ngữ bổ sung.

    Chuẩn hóa NFC, loại trùng không phân biệt hoa/thường (giữ casing xuất hiện đầu),
    cắt gọn đúng ranh giới thuật ngữ để không vượt quá `max_chars`.
    """
    if max_chars <= 0:
        return ""

    candidates: list[str] = []
    if glossary:
        for k, v in glossary.items():
            extracted = _extract_glossary_strings(v)
            if isinstance(v, dict):
                # Chỉ lấy các cặp bên trong dict con, tránh thêm tên nhóm làm hotword.
                candidates.extend(extracted)
            elif extracted:
                if isinstance(k, str):
                    candidates.append(k)
                candidates.extend(extracted)
    if extra_terms:
        for term in extra_terms:
            if isinstance(term, str):
                candidates.append(term)

    seen: set[str] = set()
    selected: list[str] = []
    cur_len = 0

    for raw in candidates:
        term = _collapse_ws(_nfc(raw).strip(" \t\r\n,;"))
        if not term:
            continue
        key = term.casefold()
        if key in seen:
            continue
        seen.add(key)

        sep_len = 2 if selected else 0
        if cur_len + sep_len + len(term) > max_chars:
            break
        selected.append(term)
        cur_len += sep_len + len(term)

    return ", ".join(selected)


def flag_low_confidence_segments(
    segments: list[dict[str, Any]],
    *,
    min_logprob: float = -0.65,
    max_no_speech: float = 0.60,
    max_compression: float = 2.40,
    min_word_prob: float = 0.55,
    segment_extras: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Đánh dấu các đoạn ASR có độ tin cậy thấp hoặc văn bản rỗng.

    Đọc metric trực tiếp từ từng `seg` hoặc fallback sang `segment_extras[seg["id"]]`
    (đúng cấu trúc lưu của `NzmProject.import_nzcap`). Chỉ kiểm tra metric nào có mặt.
    """
    extras_map = segment_extras or {}
    flagged: list[dict[str, Any]] = []

    for idx, seg in enumerate(segments):
        sid = str(seg.get("id", f"seg_{idx}"))
        extra = extras_map.get(sid) or {}

        def _get_metric(name: str) -> Any:
            if name in seg and seg[name] is not None:
                return seg[name]
            if name in extra and extra[name] is not None:
                return extra[name]
            return None

        avg_logprob = _to_finite_float(_get_metric("avg_logprob"))
        no_speech_prob = _to_finite_float(_get_metric("no_speech_prob"))
        compression_ratio = _to_finite_float(_get_metric("compression_ratio"))
        words_raw = _get_metric("words")

        min_wp: float | None = None
        if isinstance(words_raw, list):
            probs: list[float] = []
            for w in words_raw:
                if not isinstance(w, dict):
                    continue
                wp = _to_finite_float(
                    w.get("prob") if "prob" in w else (
                        w.get("probability") if "probability" in w else w.get("confidence")
                    )
                )
                if wp is not None:
                    probs.append(wp)
            if probs:
                min_wp = min(probs)

        text = _extract_segment_text(seg)
        reasons: list[str] = []

        if not text:
            reasons.append("empty_text")
        if avg_logprob is not None and avg_logprob < min_logprob:
            reasons.append(f"low_avg_logprob:{avg_logprob:.3f}<{min_logprob:.3f}")
        if no_speech_prob is not None and no_speech_prob > max_no_speech:
            reasons.append(f"high_no_speech:{no_speech_prob:.3f}>{max_no_speech:.3f}")
        if compression_ratio is not None and compression_ratio > max_compression:
            reasons.append(f"high_compression:{compression_ratio:.3f}>{max_compression:.3f}")
        if min_wp is not None and min_wp < min_word_prob:
            reasons.append(f"low_word_prob:{min_wp:.3f}<{min_word_prob:.3f}")

        if reasons:
            flagged.append(
                {
                    "id": sid,
                    "index": idx,
                    "start": float(seg.get("start", 0.0)),
                    "end": float(seg.get("end", 0.0)),
                    "text": text,
                    "reasons": reasons,
                    "avg_logprob": avg_logprob,
                    "no_speech_prob": no_speech_prob,
                    "compression_ratio": compression_ratio,
                    "min_word_prob": min_wp,
                }
            )

    return flagged


def _slice_audio_to_wav(audio_path: Path, start_s: float, end_s: float, out_wav: Path) -> None:
    start = max(0.0, float(start_s))
    end = max(start + 0.05, float(end_s))

    if audio_path.suffix.lower() == ".wav":
        try:
            with wave.open(str(audio_path), "rb") as src:
                params = src.getparams()
                sr = params.framerate
                n_frames = params.nframes
                f_start = max(0, min(n_frames, int(round(start * sr))))
                f_end = max(f_start, min(n_frames, int(round(end * sr))))
                src.setpos(f_start)
                raw = src.readframes(max(0, f_end - f_start))
            with wave.open(str(out_wav), "wb") as dst:
                dst.setnchannels(params.nchannels)
                dst.setsampwidth(params.sampwidth)
                dst.setframerate(params.framerate)
                dst.writeframes(raw)
            return
        except (wave.Error, EOFError, OSError):
            pass

    import imageio_ffmpeg  # noqa: PLC0415

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [
        ffmpeg_exe,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{start:.3f}",
        "-to",
        f"{end:.3f}",
        "-i",
        str(audio_path),
        "-ac",
        "1",
        "-ar",
        "16000",
        str(out_wav),
    ]
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        creationflags=_NO_WINDOW,
    )
    if res.returncode != 0 or not out_wav.is_file():
        raise RuntimeError(f"Không cắt được đoạn audio [{start:.2f}s..{end:.2f}s]: {res.stderr.strip()}")


def _default_nzm_redecode(
    audio_path: Path,
    start_s: float,
    end_s: float,
    fallback_model: str,
    hotwords: str,
    *,
    lang: str = "vi",
) -> dict[str, Any]:
    if not DEFAULT_NZM_EXE.is_file():
        raise FileNotFoundError(f"Không tìm thấy nzm.exe tại {DEFAULT_NZM_EXE}")

    with tempfile.TemporaryDirectory(prefix="nzm_redecode_") as tmp:
        slice_wav = Path(tmp) / "span.wav"
        _slice_audio_to_wav(audio_path, start_s, end_s, slice_wav)
        cmd = [
            str(DEFAULT_NZM_EXE),
            "transcribe",
            str(slice_wav),
            "--model",
            fallback_model,
            "--lang",
            lang,
            "--json",
        ]
        if hotwords:
            cmd.extend(["--hotwords", hotwords])
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            creationflags=_NO_WINDOW,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"nzm transcribe thất bại (code {proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
            )
        raw_out = (proc.stdout or "").strip()
        payload = json.loads(raw_out) if raw_out else {}

    segs = payload.get("segments") or []
    if segs:
        text = " ".join(str(s.get("text", "")).strip() for s in segs if str(s.get("text", "")).strip()).strip()
        lps = [_to_finite_float(s.get("avg_logprob")) for s in segs]
        lps_valid = [x for x in lps if x is not None]
        nsps = [_to_finite_float(s.get("no_speech_prob")) for s in segs]
        nsps_valid = [x for x in nsps if x is not None]
        crs = [_to_finite_float(s.get("compression_ratio")) for s in segs]
        crs_valid = [x for x in crs if x is not None]
        words: list[dict[str, Any]] = []
        for s in segs:
            if isinstance(s.get("words"), list):
                words.extend(s["words"])
        return {
            "text": text,
            "avg_logprob": (sum(lps_valid) / len(lps_valid)) if lps_valid else None,
            "no_speech_prob": (max(nsps_valid) if nsps_valid else None),
            "compression_ratio": (max(crs_valid) if crs_valid else None),
            "words": words,
        }

    return {
        "text": str(payload.get("text", "")).strip(),
        "avg_logprob": _to_finite_float(payload.get("avg_logprob")),
        "no_speech_prob": _to_finite_float(payload.get("no_speech_prob")),
        "compression_ratio": _to_finite_float(payload.get("compression_ratio")),
        "words": list(payload.get("words") or []),
    }


def redecode_flagged_segments(
    audio_path: str | Path,
    segments: list[dict[str, Any]],
    *,
    flagged: list[dict[str, Any]] | None = None,
    redecode_fn: Callable[[Path, float, float, str, str], dict[str, Any]] | None = None,
    fallback_model: str = "large-v3-turbo-q5",
    hotwords: str = "",
    lang: str = "vi",
) -> dict[str, Any]:
    """Giải mã lại chỉ các đoạn đã bị gắn cờ và hợp nhất bản dịch/chữ cải thiện.

    Không mutate danh sách `segments` đầu vào.
    """
    out_segments = [copy.deepcopy(s) for s in segments]
    flagged_list = list(flagged) if flagged is not None else flag_low_confidence_segments(out_segments)
    audio = Path(audio_path)

    id_to_idx: dict[str, int] = {
        str(seg.get("id", f"seg_{i}")): i for i, seg in enumerate(out_segments)
    }

    runner = redecode_fn
    if runner is None:
        def _runner(p: Path, s: float, e: float, m: str, hw: str) -> dict[str, Any]:
            return _default_nzm_redecode(p, s, e, m, hw, lang=lang)
        runner = _runner

    updated_count = 0
    changes: list[dict[str, Any]] = []

    for item in flagged_list:
        idx = item.get("index")
        if not isinstance(idx, int) or idx < 0 or idx >= len(out_segments):
            sid = str(item.get("id", ""))
            idx = id_to_idx.get(sid, -1)
        if idx < 0 or idx >= len(out_segments):
            continue

        seg = out_segments[idx]
        start_s = float(item.get("start", seg.get("start", 0.0)))
        end_s = float(item.get("end", seg.get("end", 0.0)))
        old_text = _extract_segment_text(seg)
        old_lp = _to_finite_float(
            seg.get("avg_logprob") if seg.get("avg_logprob") is not None else item.get("avg_logprob")
        )

        res = runner(audio, start_s, end_s, fallback_model, hotwords) or {}
        new_text = str(res.get("text", "")).strip()
        new_lp = _to_finite_float(res.get("avg_logprob"))

        improved = bool(new_text) and (
            not old_text
            or (new_lp is not None and (old_lp is None or new_lp > old_lp))
        )
        if not improved:
            continue

        updated_keys = False
        for key in ("text", "dst_text", "src_text"):
            if key in seg:
                seg[key] = new_text
                updated_keys = True
        if not updated_keys:
            seg["text"] = new_text

        for mkey in ("avg_logprob", "no_speech_prob", "compression_ratio", "words"):
            if mkey in res and res[mkey] is not None:
                seg[mkey] = copy.deepcopy(res[mkey])

        updated_count += 1
        changes.append(
            {
                "id": str(seg.get("id", f"seg_{idx}")),
                "index": idx,
                "start": start_s,
                "end": end_s,
                "old_text": old_text,
                "new_text": new_text,
                "old_logprob": old_lp,
                "new_logprob": new_lp,
                "model": fallback_model,
            }
        )

    return {
        "updated_count": updated_count,
        "total_flagged": len(flagged_list),
        "segments": out_segments,
        "changes": changes,
    }


def compute_wer(reference: str, hypothesis: str) -> dict[str, Any]:
    """Tính WER/CER tiếng Việt sau chuẩn hóa NFC + lowercase + bỏ dấu câu."""
    ref_norm = _normalize_for_wer(reference)
    hyp_norm = _normalize_for_wer(hypothesis)

    ref_words = ref_norm.split() if ref_norm else []
    hyp_words = hyp_norm.split() if hyp_norm else []

    w_dist, subs, dels, inss = _levenshtein_ops(ref_words, hyp_words)
    wer = (0.0 if not hyp_words else 1.0) if not ref_words else (w_dist / len(ref_words))

    c_dist, _, _, _ = _levenshtein_ops(ref_norm, hyp_norm)
    cer = (0.0 if not hyp_norm else 1.0) if not ref_norm else (c_dist / len(ref_norm))

    return {
        "wer": round(float(wer), 6),
        "cer": round(float(cer), 6),
        "substitutions": subs,
        "deletions": dels,
        "insertions": inss,
        "ref_words": len(ref_words),
        "hyp_words": len(hyp_words),
        "ref_chars": len(ref_norm),
        "hyp_chars": len(hyp_norm),
    }


def compare_asr_models(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Tổng hợp WER, CER, RTF trung bình theo từng mô hình ASR."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        model = str(rec.get("model", "unknown"))
        reference = str(rec.get("reference", ""))
        hypothesis = str(rec.get("hypothesis", ""))
        audio_s = _to_finite_float(rec.get("audio_s")) or 0.0
        elapsed_s = _to_finite_float(rec.get("elapsed_s")) or 0.0
        metrics = compute_wer(reference, hypothesis)
        rtf = (elapsed_s / audio_s) if audio_s > 0.0 else None

        grouped.setdefault(model, []).append(
            {
                "clip_id": str(rec.get("clip_id", "")),
                "reference": reference,
                "hypothesis": hypothesis,
                "wer": metrics["wer"],
                "cer": metrics["cer"],
                "substitutions": metrics["substitutions"],
                "deletions": metrics["deletions"],
                "insertions": metrics["insertions"],
                "audio_s": audio_s,
                "elapsed_s": elapsed_s,
                "rtf": round(rtf, 6) if rtf is not None else None,
            }
        )

    out: dict[str, Any] = {}
    for model, samples in grouped.items():
        n = len(samples)
        mean_wer = sum(s["wer"] for s in samples) / n if n else 0.0
        mean_cer = sum(s["cer"] for s in samples) / n if n else 0.0
        rtfs = [s["rtf"] for s in samples if s["rtf"] is not None]
        mean_rtf = sum(rtfs) / len(rtfs) if rtfs else None
        out[model] = {
            "mean_wer": round(mean_wer, 6),
            "mean_cer": round(mean_cer, 6),
            "mean_rtf": round(mean_rtf, 6) if mean_rtf is not None else None,
            "count": n,
            "samples": samples,
        }
    return out


# ── V1: Diarization nhẹ (0% PyTorch) & Forced Alignment ──────────────────────
def _read_wav_mono_float32(audio_path: Path) -> tuple[np.ndarray, int]:
    """Đọc WAV PCM (8/16/24/32-bit, mono hoặc stereo) thành float32 mono [-1, 1]."""
    with wave.open(str(audio_path), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        n = wf.getnframes()
        raw = wf.readframes(n)

    if n == 0 or ch <= 0 or sr <= 0:
        return np.zeros(0, dtype=np.float32), max(1, sr)

    if sw == 1:
        arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sw == 2:
        arr = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        signed = (
            b[:, 0].astype(np.int32)
            | (b[:, 1].astype(np.int32) << 8)
            | (b[:, 2].astype(np.int32) << 16)
        )
        signed = np.where(signed & 0x800000, signed - 0x1000000, signed)
        arr = signed.astype(np.float32) / 8388608.0
    elif sw == 4:
        arr = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Độ rộng mẫu PCM không hỗ trợ: {sw} bytes")

    if ch > 1:
        usable = (arr.size // ch) * ch
        arr = arr[:usable].reshape(-1, ch).mean(axis=1)
    return np.ascontiguousarray(arr, dtype=np.float32), int(sr)


def _extract_speaker_feature(chunk: np.ndarray, sr: int) -> np.ndarray | None:
    """Trích vector đặc trưng âm sắc 11 chiều: [log_rms, zcr, centroid, 8 log-FFT bands]."""
    if chunk.size < 64:
        return None
    rms = float(np.sqrt(np.mean(chunk * chunk)))
    if rms < 1e-6:
        return None

    log_rms = math.log1p(rms * 100.0)
    zcr = float(np.mean(np.abs(np.diff(np.signbit(chunk).astype(np.float32)))))

    # Lấy tối đa 2048*8 mẫu để giữ tính ổn định & nhanh.
    sig = chunk - float(np.mean(chunk))
    n_fft = 1024 if sig.size >= 1024 else int(2 ** max(6, math.floor(math.log2(sig.size))))
    win = np.hanning(n_fft).astype(np.float32)

    if sig.size <= n_fft:
        padded = np.zeros(n_fft, dtype=np.float32)
        padded[: sig.size] = sig
        mag = np.abs(np.fft.rfft(padded * win))
    else:
        hop = max(1, n_fft // 2)
        starts = range(0, sig.size - n_fft + 1, hop)
        mags = [np.abs(np.fft.rfft(sig[st:st + n_fft] * win)) for st in starts]
        mag = np.mean(np.stack(mags, axis=0), axis=0)

    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
    mag_sum = float(np.sum(mag)) + 1e-9
    nyq = max(1.0, sr / 2.0)
    centroid = float(np.sum(freqs * mag) / mag_sum) / nyq

    # 8 dải tần logarithm (từ 80 Hz đến min(nyq, 8000 Hz)).
    f_lo = 80.0
    f_hi = max(f_lo * 2.0, min(nyq, 8000.0))
    edges = np.geomspace(f_lo, f_hi, num=9)
    bands = np.zeros(8, dtype=np.float32)
    for b in range(8):
        mask = (freqs >= edges[b]) & (freqs < edges[b + 1])
        if np.any(mask):
            band_energy = float(np.mean(mag[mask] ** 2))
            bands[b] = math.log1p(band_energy * 1e4)
        else:
            idx_near = int(np.argmin(np.abs(freqs - 0.5 * (edges[b] + edges[b + 1]))))
            bands[b] = math.log1p(float(mag[idx_near] ** 2) * 1e4)

    vec = np.concatenate([np.array([log_rms, zcr, centroid], dtype=np.float32), bands])
    if not np.all(np.isfinite(vec)):
        return None
    return vec


def _cosine_kmeans_deterministic(x: np.ndarray, k: int, max_iter: int = 30) -> np.ndarray:
    """Phân cụm k-means cosine tất định (khởi tạo farthest-point)."""
    n = x.shape[0]
    if n <= 1 or k <= 1:
        return np.zeros(n, dtype=np.int32)
    k = min(k, n)

    norms = np.linalg.norm(x, axis=1, keepdims=True)
    xn = x / np.maximum(norms, 1e-8)

    # Nếu mọi điểm gần như trùng nhau -> 1 người nói duy nhất.
    sim_mat = xn @ xn.T
    if float(1.0 - np.min(sim_mat)) < 1e-4:
        return np.zeros(n, dtype=np.int32)

    # Khởi tạo tất định farthest-point: điểm xa tâm nhất -> các điểm xa tập centroid nhất.
    mean_vec = xn.mean(axis=0)
    mean_norm = float(np.linalg.norm(mean_vec))
    if mean_norm > 1e-8:
        mean_vec = mean_vec / mean_norm
        first_idx = int(np.argmin(xn @ mean_vec))
    else:
        first_idx = 0

    chosen = [first_idx]
    for _ in range(1, k):
        centroids_cur = xn[chosen]
        max_sim = np.max(xn @ centroids_cur.T, axis=1)
        for ci in chosen:
            max_sim[ci] = np.inf
        next_idx = int(np.argmin(max_sim))
        chosen.append(next_idx)

    centroids = xn[chosen].copy()
    labels = np.zeros(n, dtype=np.int32)

    for _ in range(max_iter):
        sims = xn @ centroids.T
        new_labels = np.argmax(sims, axis=1).astype(np.int32)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for c in range(k):
            mask = labels == c
            if np.any(mask):
                cv = xn[mask].mean(axis=0)
                cn = float(np.linalg.norm(cv))
                if cn > 1e-8:
                    centroids[c] = cv / cn

    return labels


def diarize_segments_lightweight(
    audio_path: str | Path | None,
    segments: list[dict[str, Any]],
    *,
    num_speakers: int = 2,
) -> list[dict[str, Any]]:
    """Phân biệt người nói siêu nhẹ bằng `wave` + `numpy` (0% PyTorch).

    Trả về bản sao danh sách `segments` đã gắn `speaker` (`SPK_0`, `SPK_1`, ...
    theo thứ tự xuất hiện đầu tiên). Fallback an toàn nếu thiếu/không đọc được WAV.
    """
    out = [copy.deepcopy(s) for s in segments]
    if not out:
        return out

    def _fallback() -> list[dict[str, Any]]:
        for seg in out:
            if not str(seg.get("speaker", "")).strip():
                seg["speaker"] = "SPK_0"
        return out

    if not audio_path or num_speakers <= 1:
        return _fallback()

    p = Path(audio_path)
    if not p.is_file() or p.suffix.lower() != ".wav":
        return _fallback()

    try:
        samples, sr = _read_wav_mono_float32(p)
    except Exception:
        return _fallback()

    if samples.size < 64 or sr <= 0:
        return _fallback()

    valid_indices: list[int] = []
    feats: list[np.ndarray] = []

    for idx, seg in enumerate(out):
        s_t = max(0.0, float(seg.get("start", 0.0)))
        e_t = max(s_t, float(seg.get("end", 0.0)))
        i0 = max(0, min(samples.size, int(round(s_t * sr))))
        i1 = max(i0, min(samples.size, int(round(e_t * sr))))
        fv = _extract_speaker_feature(samples[i0:i1], sr)
        if fv is not None:
            valid_indices.append(idx)
            feats.append(fv)

    if not feats:
        return _fallback()

    mat = np.stack(feats, axis=0)
    if mat.shape[0] == 1:
        raw_labels = np.zeros(1, dtype=np.int32)
    else:
        mu = mat.mean(axis=0, keepdims=True)
        sd = mat.std(axis=0, keepdims=True)
        sd = np.where(sd < 1e-6, 1.0, sd)
        z = (mat - mu) / sd
        raw_labels = _cosine_kmeans_deterministic(z, max(1, int(num_speakers)))

    # Ánh xạ nhãn cụm theo thứ tự xuất hiện đầu tiên -> SPK_0, SPK_1, ...
    remap: dict[int, str] = {}
    valid_assign: dict[int, str] = {}
    for pos, seg_idx in enumerate(valid_indices):
        cid = int(raw_labels[pos])
        if cid not in remap:
            remap[cid] = f"SPK_{len(remap)}"
        valid_assign[seg_idx] = remap[cid]

    last_spk = next(iter(remap.values()), "SPK_0")
    for idx, seg in enumerate(out):
        if idx in valid_assign:
            seg["speaker"] = valid_assign[idx]
            last_spk = valid_assign[idx]
        elif not str(seg.get("speaker", "")).strip():
            seg["speaker"] = last_spk

    return out


def _alignment_similarity(asr_text: str, script_text: str) -> float:
    a = _normalize_for_wer(asr_text)
    b = _normalize_for_wer(script_text)
    if not a or not b:
        return 0.0

    def _score(x: str, y: str) -> float:
        seq = difflib.SequenceMatcher(None, x, y).ratio()
        tx = set(x.split())
        ty = set(y.split())
        if not tx or not ty:
            return seq
        inter = len(tx & ty)
        f1 = (2.0 * inter) / (len(tx) + len(ty))
        return 0.65 * seq + 0.35 * f1

    exact = _score(a, b)
    folded = _score(_strip_accents(a), _strip_accents(b))
    return max(exact, 0.92 * folded)


def align_transcript_to_script(
    segments: list[dict[str, Any]],
    script_lines: list[str],
    *,
    min_similarity: float = 0.42,
) -> list[dict[str, Any]]:
    """Căn chỉnh đơn điệu transcript ASR theo kịch bản chuẩn (giữ nguyên timestamp)."""
    out = [copy.deepcopy(s) for s in segments]
    cleaned_lines: list[tuple[int, str]] = [
        (i, _nfc(line).strip()) for i, line in enumerate(script_lines) if str(line or "").strip()
    ]
    n = len(out)
    m = len(cleaned_lines)

    if n == 0:
        return out
    if m == 0:
        for seg in out:
            seg["alignment"] = {
                "matched_line": "",
                "script_index": -1,
                "similarity": 0.0,
                "applied": False,
            }
        return out

    sim = [[0.0] * m for _ in range(n)]
    for i, seg in enumerate(out):
        txt = _extract_segment_text(seg)
        for j, (_, sline) in enumerate(cleaned_lines):
            sim[i][j] = _alignment_similarity(txt, sline)

    # Quy hoạch động đơn điệu: mỗi segment khớp tối đa 1 dòng kịch bản theo thứ tự tăng dần.
    skip_penalty = 0.0
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    bt = [[0] * (m + 1) for _ in range(n + 1)]  # 1: match(i-1,j-1), 2: skip seg, 3: skip script

    for i in range(1, n + 1):
        for j in range(1, m + 1):
            sc = sim[i - 1][j - 1]
            best = dp[i - 1][j] - skip_penalty
            act = 2
            if dp[i][j - 1] - skip_penalty > best:
                best = dp[i][j - 1] - skip_penalty
                act = 3
            if sc >= min_similarity and (dp[i - 1][j - 1] + sc) > best:
                best = dp[i - 1][j - 1] + sc
                act = 1
            dp[i][j] = best
            bt[i][j] = act

    matches: dict[int, tuple[int, str, float]] = {}
    i, j = n, m
    while i > 0 and j > 0:
        act = bt[i][j]
        if act == 1:
            orig_idx, line_text = cleaned_lines[j - 1]
            matches[i - 1] = (orig_idx, line_text, sim[i - 1][j - 1])
            i -= 1
            j -= 1
        elif act == 2:
            i -= 1
        else:
            j -= 1

    for idx, seg in enumerate(out):
        if idx in matches:
            orig_idx, line_text, score = matches[idx]
            seg["dst_text"] = line_text
            if "text" in seg:
                seg["text"] = line_text
            seg["alignment"] = {
                "matched_line": line_text,
                "script_index": orig_idx,
                "similarity": round(score, 4),
                "applied": True,
            }
        else:
            best_sim = max(sim[idx]) if m else 0.0
            seg["alignment"] = {
                "matched_line": "",
                "script_index": -1,
                "similarity": round(best_sim, 4),
                "applied": False,
            }

    return out


# ── V2: Thư viện giọng nhân vật, phát âm, cảm xúc, khớp thời lượng ──────────
def apply_pronunciation_dict(text: str, pronunciations: dict[str, str] | None) -> str:
    """Thay thế từ điển phát âm ưu tiên khóa dài nhất, an toàn ranh giới từ Unicode."""
    normalized = _nfc(text)
    if not pronunciations or not normalized:
        return normalized

    clean_pairs: list[tuple[str, str]] = []
    lookup: dict[str, str] = {}
    for k, v in pronunciations.items():
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        kn = _nfc(k).strip()
        vn = _nfc(v).strip()
        if not kn:
            continue
        clean_pairs.append((kn, vn))
        lookup[kn.casefold()] = vn

    if not clean_pairs:
        return normalized

    clean_pairs.sort(key=lambda kv: -len(kv[0]))
    alternation = "|".join(re.escape(k) for k, _ in clean_pairs)
    pattern = re.compile(rf"(?<!\w)(?:{alternation})(?!\w)", flags=re.IGNORECASE | re.UNICODE)
    return pattern.sub(lambda m: lookup.get(m.group(0).casefold(), m.group(0)), normalized)


def format_tts_utterance(
    text: str,
    *,
    emotion: str = "neutral",
    pause_before_ms: int = 0,
    pause_after_ms: int = 0,
    pronunciations: dict[str, str] | None = None,
    speed: float = 1.0,
) -> dict[str, Any]:
    """Chuẩn bị câu đọc TTS với từ điển phát âm, ánh xạ cảm xúc -> sắc thái DSP và nhịp nghỉ."""
    original_text = _nfc(text)
    processed_text = apply_pronunciation_dict(original_text, pronunciations)

    emo_key = str(emotion or "neutral").strip().lower()
    if emo_key not in EMOTION_TO_TONE_SPEED:
        emo_key = "neutral"
    tone, emo_speed = EMOTION_TO_TONE_SPEED[emo_key]

    base_speed = float(speed)
    if not math.isfinite(base_speed) or base_speed <= 0.0:
        base_speed = 1.0
    final_speed = round(max(0.50, min(2.20, base_speed * emo_speed)), 4)

    return {
        "text": processed_text,
        "original_text": original_text,
        "emotion": emo_key,
        "tone": tone,
        "speed": final_speed,
        "pause_before_ms": max(0, int(pause_before_ms)),
        "pause_after_ms": max(0, int(pause_after_ms)),
    }


def fit_speech_duration(
    actual_dur_s: float,
    target_slot_s: float,
    *,
    min_speed: float = 0.90,
    max_speed: float = 1.18,
) -> dict[str, Any]:
    """Tính tốc độ co giãn kẹp trong `[min_speed, max_speed]` để vừa khe thời gian."""
    actual = max(0.0, float(actual_dur_s))
    target = max(0.0, float(target_slot_s))
    lo = float(min_speed)
    hi = max(lo, float(max_speed))

    if target <= 0.0:
        return {
            "actual_dur_s": round(actual, 4),
            "target_slot_s": round(target, 4),
            "raw_speed": 1.0,
            "clamped_speed": 1.0,
            "speed": 1.0,
            "fitted_dur_s": round(actual, 4),
            "overflow_s": round(actual, 4),
            "needs_shorten": actual > 0.05,
            "warning": (
                f"Khe thời gian bằng 0s nhưng câu đọc dài {actual:.2f}s (cần rút gọn lời)."
                if actual > 0.05
                else ""
            ),
        }

    if actual <= 0.0:
        return {
            "actual_dur_s": 0.0,
            "target_slot_s": round(target, 4),
            "raw_speed": 1.0,
            "clamped_speed": 1.0,
            "speed": 1.0,
            "fitted_dur_s": 0.0,
            "overflow_s": 0.0,
            "needs_shorten": False,
            "warning": "",
        }

    raw_speed = actual / target
    clamped = min(max(raw_speed, lo), hi)
    fitted = actual / clamped
    overflow = max(0.0, fitted - target)
    needs_shorten = overflow > 0.05
    warning = (
        f"Câu đọc dài hơn khe thời gian {overflow:.2f}s sau khi tăng tốc tối đa {hi:.2f}x (cần rút gọn lời)."
        if needs_shorten
        else ""
    )
    return {
        "actual_dur_s": round(actual, 4),
        "target_slot_s": round(target, 4),
        "raw_speed": round(raw_speed, 4),
        "clamped_speed": round(clamped, 4),
        "speed": round(clamped, 4),
        "fitted_dur_s": round(fitted, 4),
        "overflow_s": round(overflow, 4),
        "needs_shorten": needs_shorten,
        "warning": warning,
    }


class CharacterVoiceLibrary:
    """Quản lý hồ sơ giọng nhân vật và từ điển phát âm gắn với `NzmProject`."""

    def __init__(self, project: Any) -> None:
        self.project = project

    def upsert_character(
        self,
        char_id: str,
        *,
        name: str = "",
        voice_id: str = "mai_anh",
        tone: str = "goc",
        speed: float = 1.0,
        ref_audio: str = "",
        default_emotion: str = "neutral",
        notes: str = "",
    ) -> dict[str, Any]:
        cid = _nfc(char_id).strip()
        if not cid:
            raise ValueError("char_id không được rỗng.")
        emo = str(default_emotion or "neutral").strip().lower()
        if emo not in EMOTION_TO_TONE_SPEED:
            emo = "neutral"
        profile: dict[str, Any] = {
            "char_id": cid,
            "name": _nfc(name).strip() or cid,
            "voice_id": str(voice_id or "mai_anh").strip(),
            "tone": str(tone or "goc").strip(),
            "speed": round(float(speed), 4),
            "ref_audio": str(ref_audio or ""),
            "default_emotion": emo,
            "notes": _nfc(notes).strip(),
        }
        self.project.characters[cid] = profile
        return copy.deepcopy(profile)

    def list_characters(self) -> dict[str, Any]:
        return copy.deepcopy(dict(self.project.characters))

    def resolve_voice(self, speaker: str, *, default_voice: str = "mai_anh") -> dict[str, Any]:
        key = _nfc(speaker).strip()
        key_cf = key.casefold()
        chars = self.project.characters

        if key in chars:
            prof = copy.deepcopy(chars[key])
            prof.setdefault("char_id", key)
            prof["matched"] = True
            return prof

        for cid, data in chars.items():
            if not isinstance(data, dict):
                continue
            cname = _nfc(data.get("name", "")).strip()
            if cid.casefold() == key_cf or (cname and cname.casefold() == key_cf):
                prof = copy.deepcopy(data)
                prof.setdefault("char_id", cid)
                prof["matched"] = True
                return prof

        return {
            "char_id": "",
            "name": key,
            "voice_id": str(default_voice or "mai_anh"),
            "tone": "goc",
            "speed": 1.0,
            "ref_audio": "",
            "default_emotion": "neutral",
            "notes": "",
            "matched": False,
        }

    def set_pronunciation(self, term: str, reading: str) -> dict[str, str]:
        t = _nfc(term).strip()
        r = _nfc(reading).strip()
        if not t:
            raise ValueError("term không được rỗng.")
        prons = self.project.metadata.setdefault("pronunciations", {})
        prons[t] = r
        # Đồng bộ vào project.glossary để giữ thống nhất với hotwords/ASR.
        self.project.glossary[t] = r
        return dict(prons)

    def get_pronunciations(self) -> dict[str, str]:
        raw = self.project.metadata.get("pronunciations")
        if not isinstance(raw, dict):
            return {}
        return {str(k): str(v) for k, v in raw.items()}


# ── V3: QA bố cục phụ đề tất định, gợi ý camera, phân tích ảnh VisionAI ──────
def _normalize_cover_box(box: dict[str, Any], width: int, height: int) -> tuple[float, float, float, float] | None:
    try:
        x = float(box.get("x", 0.0))
        y = float(box.get("y", 0.0))
        w = float(box.get("w", 0.0))
        h = float(box.get("h", 0.0))
    except (TypeError, ValueError):
        return None
    if w <= 0.0 or h <= 0.0:
        return None
    if max(abs(x), abs(y), abs(w), abs(h)) <= 1.5:
        x *= width
        w *= width
        y *= height
        h *= height
    return (x, y, x + w, y + h)


def _boxes_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return (a[0] < b[2]) and (a[2] > b[0]) and (a[1] < b[3]) and (a[3] > b[1])


def check_subtitle_layout(
    segments: list[dict[str, Any]],
    *,
    width: int = 1920,
    height: int = 1080,
    font_size_px: int = 52,
    y_norm: float = 0.90,
    safe_margin_pct: float = 0.06,
    max_chars_per_line: int = 42,
    max_lines: int = 2,
    cover_boxes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """QA bố cục phụ đề tất định (không cần GPU/render)."""
    w_px = max(1, int(width))
    h_px = max(1, int(height))
    fs = max(1, int(font_size_px))
    margin_x = w_px * float(safe_margin_pct)
    margin_y = h_px * float(safe_margin_pct)
    char_w = fs * 0.56
    line_h = fs * 1.25
    cy = float(y_norm) * h_px

    norm_covers: list[tuple[int, tuple[float, float, float, float]]] = []
    for ci, cb in enumerate(cover_boxes or []):
        rect = _normalize_cover_box(cb, w_px, h_px)
        if rect is not None:
            norm_covers.append((ci, rect))

    issues: list[dict[str, Any]] = []
    counts_by_type: dict[str, int] = {}

    def _add_issue(kind: str, seg_id: str, index: int, message: str, detail: dict[str, Any] | None = None) -> None:
        counts_by_type[kind] = counts_by_type.get(kind, 0) + 1
        item: dict[str, Any] = {
            "type": kind,
            "id": seg_id,
            "index": index,
            "message": message,
        }
        if detail:
            item["detail"] = detail
        issues.append(item)

    timed_entries: list[tuple[float, float, int, str]] = []

    for idx, seg in enumerate(segments):
        sid = str(seg.get("id", f"seg_{idx}"))
        start_s = float(seg.get("start", 0.0))
        end_s = float(seg.get("end", 0.0))
        timed_entries.append((start_s, end_s, idx, sid))

        text = _extract_segment_text(seg)
        if not text:
            continue

        lines = [ln.strip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
        while lines and not lines[-1]:
            lines.pop()
        if not lines:
            continue

        num_lines = len(lines)
        max_len = max(len(ln) for ln in lines)
        box_w = max_len * char_w
        box_h = num_lines * line_h
        x0 = (w_px - box_w) / 2.0
        x1 = x0 + box_w
        y0 = cy - box_h / 2.0
        y1 = y0 + box_h
        sub_box = (x0, y0, x1, y1)

        if num_lines > max_lines:
            _add_issue(
                "line_count_overflow",
                sid,
                idx,
                f"Phụ đề có {num_lines} dòng, vượt giới hạn {max_lines} dòng.",
                {"lines": num_lines, "max_lines": max_lines},
            )

        if max_len > max_chars_per_line or box_w > (w_px - 2.0 * margin_x):
            _add_issue(
                "line_width_overflow",
                sid,
                idx,
                f"Dòng dài {max_len} ký tự (~{box_w:.0f}px), vượt khung an toàn ({max_chars_per_line} ký tự).",
                {"max_line_chars": max_len, "max_chars_per_line": max_chars_per_line, "box_width_px": round(box_w, 1)},
            )

        if x0 < margin_x or x1 > (w_px - margin_x) or y0 < margin_y or y1 > (h_px - margin_y):
            _add_issue(
                "safe_margin_violation",
                sid,
                idx,
                "Khung phụ đề vượt ngoài vùng biên an toàn.",
                {
                    "bbox_px": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
                    "safe_rect_px": [round(margin_x, 1), round(margin_y, 1), round(w_px - margin_x, 1), round(h_px - margin_y, 1)],
                },
            )

        for ci, crect in norm_covers:
            if _boxes_overlap(sub_box, crect):
                _add_issue(
                    "cover_box_occlusion",
                    sid,
                    idx,
                    f"Phụ đề giao nhau với hộp che #{ci}.",
                    {
                        "cover_index": ci,
                        "bbox_px": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
                        "cover_px": [round(v, 1) for v in crect],
                    },
                )

    timed_entries.sort(key=lambda t: (t[0], t[1], t[2]))
    for i in range(1, len(timed_entries)):
        p_start, p_end, p_idx, p_id = timed_entries[i - 1]
        c_start, c_end, c_idx, c_id = timed_entries[i]
        if c_start < p_end - 1e-3:
            overlap_s = p_end - c_start
            _add_issue(
                "timestamp_overlap",
                c_id,
                c_idx,
                f"Đoạn {c_id} ({c_start:.2f}s–{c_end:.2f}s) chồng lấn {overlap_s:.2f}s với {p_id} ({p_start:.2f}s–{p_end:.2f}s).",
                {"prev_id": p_id, "prev_index": p_idx, "overlap_s": round(overlap_s, 4)},
            )

    return {
        "ok": len(issues) == 0,
        "issue_count": len(issues),
        "issues": issues,
        "summary": {
            "total_segments": len(segments),
            "issue_counts": counts_by_type,
            "width": w_px,
            "height": h_px,
            "font_size_px": fs,
            "y_norm": float(y_norm),
        },
    }


def suggest_camera_moves(
    scenes: list[dict[str, Any]],
    segments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Gợi ý chuyển động camera theo mật độ thoại, nhịp đọc, số nhân vật và dấu câu."""
    seg_by_id = {str(s.get("id", "")): s for s in segments}
    suggestions: list[dict[str, Any]] = []

    for sc in scenes:
        sc_id = str(sc.get("id", ""))
        sc_seg_ids = {str(x) for x in (sc.get("segment_ids") or [])}
        sc_segs = [
            s for s in segments
            if str(s.get("id", "")) in sc_seg_ids or (sc_id and str(s.get("scene_id", "")) == sc_id)
        ]
        # Đảm bảo giữ đúng thứ tự nếu chỉ tra từ segment_ids.
        if not sc_segs and sc_seg_ids:
            sc_segs = [seg_by_id[sid] for sid in sc_seg_ids if sid in seg_by_id]

        if not sc_segs:
            suggestions.append(
                {
                    "scene_id": sc_id,
                    "move": "ken_burns",
                    "intensity": 0.25,
                    "reason": "Cảnh không có thoại; dùng ken_burns nhẹ để giữ nhịp hình ảnh.",
                }
            )
            continue

        texts = [_extract_segment_text(s) for s in sc_segs]
        combined = " ".join(texts)
        word_count = len(combined.split())
        t_start = min(float(s.get("start", 0.0)) for s in sc_segs)
        t_end = max(float(s.get("end", 0.0)) for s in sc_segs)
        duration = max(0.1, t_end - t_start)
        wps = word_count / duration
        speakers = {str(s.get("speaker", "")).strip() for s in sc_segs if str(s.get("speaker", "")).strip()}
        exclam = combined.count("!")
        quest = combined.count("?")

        if exclam >= 2 or (exclam >= 1 and wps >= 3.2):
            move = "zoom_in"
            intensity = round(min(0.90, 0.55 + 0.08 * exclam + 0.05 * max(0.0, wps - 2.5)), 2)
            reason = f"Nhịp cao/cảm xúc mạnh ({exclam} dấu '!', {wps:.1f} từ/s); zoom_in nhấn mạnh."
        elif len(speakers) >= 2:
            move = "pan_lr"
            intensity = round(min(0.75, 0.40 + 0.08 * (len(speakers) - 1)), 2)
            reason = f"Đối thoại {len(speakers)} nhân vật; pan_lr dẫn mắt giữa các người nói."
        elif quest >= 1 and wps < 2.8:
            move = "zoom_out"
            intensity = 0.40
            reason = f"Câu hỏi mở/nghi vấn ({quest} dấu '?'); zoom_out tạo độ lắng."
        elif duration >= 6.0 and wps <= 2.2:
            move = "ken_burns"
            intensity = 0.35
            reason = f"Cảnh dài nhịp chậm ({duration:.1f}s, {wps:.1f} từ/s); ken_burns giữ chuyển động mượt."
        else:
            move = "hold"
            intensity = 0.10
            reason = f"Thoại ngắn gọn, ổn định ({duration:.1f}s, {wps:.1f} từ/s); hold tránh rối mắt."

        suggestions.append(
            {
                "scene_id": sc_id,
                "move": move,
                "intensity": intensity,
                "reason": reason,
            }
        )

    return suggestions


def analyze_scene_visuals(
    image_path: str | Path,
    *,
    prompt: str = "",
    vision_fn: Callable[[Path, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Phân tích khung hình/trang truyện qua `nzvision.client` (hoặc `vision_fn` giả lập)."""
    img = Path(image_path)
    eff_prompt = str(prompt or "").strip() or DEFAULT_VISION_PROMPT

    if vision_fn is not None:
        raw_obj = vision_fn(img, eff_prompt)
        parsed = raw_obj if isinstance(raw_obj, dict) else {}
    else:
        if _VISION_AI_DIR.is_dir() and str(_VISION_AI_DIR) not in sys.path:
            sys.path.insert(0, str(_VISION_AI_DIR))
        from nzvision import client as nv_client  # noqa: PLC0415

        raw_str = nv_client.chat_image(img, eff_prompt, json_mode=True)
        parsed = nv_client.extract_json_object(raw_str) or {}

    panels = parsed.get("panels")
    characters = parsed.get("characters")
    valid_moves = {"hold", "ken_burns", "zoom_in", "zoom_out", "pan_lr"}
    hint = str(parsed.get("camera_hint", "") or "").strip().lower()
    if hint not in valid_moves:
        hint = "hold"

    return {
        "panels": list(panels) if isinstance(panels, list) else [],
        "characters": list(characters) if isinstance(characters, list) else [],
        "active_speaker": str(parsed.get("active_speaker", "") or "").strip(),
        "subtitle_occluded": bool(parsed.get("subtitle_occluded", False)),
        "camera_hint": hint,
        "raw": copy.deepcopy(parsed),
    }


__all__ = [
    # V0
    "build_asr_hotwords",
    "flag_low_confidence_segments",
    "redecode_flagged_segments",
    "compute_wer",
    "compare_asr_models",
    # V1
    "diarize_segments_lightweight",
    "align_transcript_to_script",
    # V2
    "EMOTION_TO_TONE_SPEED",
    "apply_pronunciation_dict",
    "format_tts_utterance",
    "fit_speech_duration",
    "CharacterVoiceLibrary",
    # V3
    "check_subtitle_layout",
    "suggest_camera_moves",
    "analyze_scene_visuals",
]
