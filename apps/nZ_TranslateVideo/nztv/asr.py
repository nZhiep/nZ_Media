"""Nhận dạng lời nói tiếng Trung bằng nZ_CaptionVideo (faster-whisper) — gọi qua CLI `nzcap transcribe`."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Callable, Optional

from . import proc, env, nzm_render
from .project import Project, Segment

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
Log = Optional[Callable[[str], None]]


def _has_speech_chars(text: str) -> bool:
    return any(ch.isalnum() for ch in str(text or ""))


def split_by_words(words: list[dict], max_gap: float = 1.2, max_chars: int = 18, max_dur: float = 7.0) -> list[tuple[float, float, str]]:
    """Tách một đoạn dài thành các câu theo khoảng lặng giữa các từ / độ dài tối đa. Hàm thuần."""
    out: list[tuple[float, float, str]] = []
    cur: list[dict] = []

    def flush():
        if cur:
            txt = "".join(str(w.get("text", "")) for w in cur).strip()
            if txt and _has_speech_chars(txt):
                out.append((float(cur[0]["start"]), float(cur[-1]["end"]), txt))
            cur.clear()

    for w in words:
        if cur:
            gap = float(w["start"]) - float(cur[-1]["end"])
            chars = sum(len(str(x.get("text", ""))) for x in cur)
            if gap > max_gap or chars >= max_chars or float(w["end"]) - float(cur[0]["start"]) > max_dur:
                flush()
        cur.append(w)
    flush()
    return out


def segments_from_nzcap(data: dict, min_len: float = 0.2) -> list[Segment]:
    """Chuyển kết quả `.nzcap.json` thành danh sách Segment (bỏ câu bị lọc, nhạc, câu quá ngắn). Hàm thuần."""
    out: list[Segment] = []
    for s in data.get("segments", []):
        text = str(s.get("text", "")).strip()
        if not text or not _has_speech_chars(text) or s.get("dropped") or s.get("kind") in ("music", "noise"):
            continue
        start, end = float(s.get("start", 0.0)), float(s.get("end", 0.0))
        words = [w for w in s.get("words", []) if w.get("kind", "speech") == "speech"]
        parts = split_by_words(words) if words and (end - start > 7.0 or len(text) > 24) else [(start, end, text)]
        for a, b, t in parts:
            if not _has_speech_chars(t):
                continue
            if b - a < min_len and len(parts) == 1:
                continue
            b = max(b, a + 0.6)  # câu cực ngắn vẫn cần đủ thời gian hiển thị
            out.append(Segment(id=len(out) + 1, start=round(a, 3), end=round(b, 3), zh=t))
    return out


def speech_quality(data: dict) -> dict:
    """Đánh giá nhanh kết quả nhận dạng: số từ/phút, độ tin cậy trung bình. Cảnh báo khi giống 'đoán bừa'. Hàm thuần."""
    words = [w for s in data.get("segments", []) for w in s.get("words", []) if w.get("kind", "speech") == "speech"]
    dur = float(data.get("duration") or 0.0) or max((float(s.get("end", 0)) for s in data.get("segments", [])), default=0.0)
    wpm = len(words) / (dur / 60) if dur > 0 else 0.0
    spoken = sum(max(0.0, float(w["end"]) - float(w["start"])) for w in words)
    coverage = spoken / dur if dur > 0 else 0.0   # tỷ lệ thời lượng có người nói
    probs = [float(w["prob"]) for w in words if "prob" in w]
    mean_p = sum(probs) / len(probs) if probs else 1.0
    low = [p for p in probs if p < 0.5]
    warn = ""
    if dur >= 10 and (wpm < 15 or coverage < 0.2):
        warn = f"Video gần như không có lời nói ({len(words)} từ, chỉ ~{coverage:.0%} thời lượng có tiếng nói)."
    elif probs and (mean_p < 0.55 or len(low) / len(probs) > 0.4):
        warn = f"Nhận dạng kém tin cậy (độ tin cậy trung bình {mean_p:.0%}, {len(low)}/{len(probs)} từ dưới 50%)."
    if warn:
        warn += " Nếu video có phụ đề cứng trong hình, hãy dùng nguồn “Phụ đề trong hình (OCR)”."
    return {"words": len(words), "wpm": round(wpm, 1), "coverage": round(coverage, 3), "mean_prob": round(mean_p, 3), "warning": warn}


def transcribe(project: Project, language: str = "zh", model: str | None = None, device: str = "auto",
               force: bool = False, log: Log = None) -> list[Segment]:
    want_asr = os.environ.get("NZ_CAPTION_ASR", "").strip().lower()
    if want_asr != "legacy" and nzm_render.find_nzm() is not None:
        py = env.shared_python() or env.require_python()
    else:
        py = env.require_python("faster_whisper")
    cap = env.require_partner("caption_video")
    out_json = project.path("asr.nzcap.json")
    cmd = [str(py), str(cap / "cli.py"), "transcribe", project.video, "--language", language,
           "--device", device, "--project", str(out_json)]
    if model:
        cmd += ["--model", model]
    if force:
        cmd.append("--force")
    if log:
        log("$ " + " ".join(cmd))
    rc, tail = proc.stream(cmd, cwd=str(cap), env=proc.clean_env(), log=log)
    if rc != 0:
        raise RuntimeError("nzcap transcribe thất bại:\n" + "\n".join(tail))
    if not out_json.is_file():
        raise RuntimeError(f"nzcap không tạo file kết quả: {out_json}")
    data = json.loads(out_json.read_text(encoding="utf-8"))
    q = speech_quality(data)
    project.settings["asr_quality"] = q
    if q["warning"] and log:
        log("⚠ " + q["warning"])
    segs = segments_from_nzcap(data)
    if not segs:
        raise RuntimeError("Không nhận dạng được lời nói nào trong video (kiểm tra ngôn ngữ/âm thanh).")
    # giữ bản dịch cũ nếu câu nguồn không đổi (chạy lại nhận dạng không mất công dịch tay)
    old = {(s.start, s.end, s.zh): s for s in project.segments}
    for s in segs:
        prev = old.get((s.start, s.end, s.zh))
        if prev:
            s.vi, s.skip, s.locked = prev.vi, prev.skip, prev.locked
    project.segments = segs
    project.save()
    return segs
