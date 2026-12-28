"""Lọc câu Whisper "bịa" (hallucination) và đoạn lặp.

Không xóa hẳn: đánh dấu Segment.dropped = lý do, để giao diện cho xem và khôi phục.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .project import Segment

# Luôn bỏ: chữ ký phụ đề / quảng cáo kênh mà Whisper học từ dữ liệu YouTube
ALWAYS_DROP = [
    r"ghiền mì gõ", r"amara\.org", r"subtitles? by", r"sub(title)?s? (bởi|by)",
    r"vietsub", r"phụ đề (được )?(tạo|làm|dịch) bởi", r"la la school",
    r"bản quyền thuộc về", r"youtube\.com",
]
# Bỏ khi kèm dấu hiệu độ tin cậy thấp (vì người thật cũng có thể nói câu này)
SUSPICIOUS = [
    r"(hãy|nhớ) (đăng ký|subscribe)", r"đăng ký kênh", r"like,? share",
    r"cảm ơn (các bạn|mọi người|quý vị)? ?đã (theo dõi|xem|lắng nghe)",
    r"hẹn gặp lại (các bạn )?(trong|ở) (những|các)? ?video",
    r"bấm (chuông|like)", r"nhấn (chuông|like)",
]


@dataclass
class FilterOptions:
    enabled: bool = True
    max_compression_ratio: float = 2.4     # cao = chữ lặp lại bất thường
    no_speech_threshold: float = 0.6
    logprob_threshold: float = -1.0
    min_word_prob: float = 0.35            # xác suất trung bình của từ trong câu
    max_repeats: int = 2                   # cùng 1 câu lặp liên tiếp quá số lần này → bỏ phần dư
    extra_patterns: list[str] = field(default_factory=list)


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFC", text.lower())
    t = re.sub(r"[^\w\s\.]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _low_confidence(s: Segment, o: FilterOptions) -> bool:
    if s.no_speech_prob > 0.3 or s.avg_logprob < -0.7:
        return True
    if s.words:
        mean = sum(w.prob for w in s.words) / len(s.words)
        if mean < 0.55:
            return True
    return False


def drop_reason(s: Segment, o: FilterOptions) -> str:
    t = _norm(s.text)
    if not t:
        return "rỗng"
    for p in ALWAYS_DROP + list(o.extra_patterns):
        if re.search(p, t):
            return "câu bịa (chữ ký/quảng cáo)"
    for p in SUSPICIOUS:
        if re.search(p, t) and _low_confidence(s, o):
            return "câu bịa (độ tin cậy thấp)"
    if s.compression_ratio > o.max_compression_ratio:
        return "lặp chữ bất thường"
    if s.no_speech_prob > o.no_speech_threshold and s.avg_logprob < o.logprob_threshold:
        return "không phải lời nói"
    if s.words:
        mean = sum(w.prob for w in s.words) / len(s.words)
        if mean < o.min_word_prob:
            return "độ tin cậy quá thấp"
    return ""


def apply_filters(segments: list[Segment], o: FilterOptions) -> list[Segment]:
    if not o.enabled:
        return segments
    prev, run = None, 0
    for s in segments:
        if s.dropped:
            continue
        s.dropped = drop_reason(s, o)
        key = _norm(s.text)
        if key and key == prev:
            run += 1
            if run >= o.max_repeats and not s.dropped:
                s.dropped = "câu lặp liên tiếp"
        else:
            prev, run = key, 0
    return segments
