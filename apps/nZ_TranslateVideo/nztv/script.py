"""Nhập lời thoại tự viết: mỗi dòng văn bản ứng với một câu theo thứ tự."""
from __future__ import annotations

from .project import Segment

NEW_SEG_LEN = 2.0


def apply_script(segments: list[Segment], text: str, duration: float = 0.0) -> tuple[int, int]:
    """Gán từng dòng (bỏ dòng trống ở cuối) vào câu tương ứng theo thứ tự; dòng thừa tạo câu mới nối đuôi.

    Dòng khác bản hiện có → ghi vào `vi`, khoá lại (locked) và xoá giọng đọc cũ. Dòng trống ở giữa = giữ nguyên câu đó.
    Trả (số câu đổi, số câu thêm). Hàm thuần.
    """
    lines = text.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    changed = added = 0
    for i, raw in enumerate(lines):
        line = raw.strip()
        if i < len(segments):
            s = segments[i]
            if line and line != s.vi:
                s.vi, s.locked, s.audio, s.skip = line, True, "", False
                s.tts_dur, s.rate, s.overflow = 0.0, 1.0, 0.0
                changed += 1
        elif line:
            start = segments[-1].end + 0.1 if segments else 0.0
            end = start + NEW_SEG_LEN
            if duration:
                end = min(end, duration)
                start = min(start, max(0.0, end - 0.5))
            segments.append(Segment(id=len(segments) + 1, start=round(start, 3), end=round(end, 3), vi=line, locked=True))
            added += 1
    return changed, added
