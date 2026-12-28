"""Đọc tiến độ từ các dòng log của các bước (ffmpeg, dịch, đọc, OCR, tách nhạc…). Hàm thuần, dễ kiểm thử."""
from __future__ import annotations

import re
from typing import Optional

_FF = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")
_FRAC = re.compile(r"(Đã dịch|Chuốt lời thoại|Đã đọc|OCR|Mô tả cảnh|Mặt nạ|Ranh giới)\s+(\d+)/(\d+)")
_PCT = re.compile(r"Tách nhạc\s+(\d+)%")
_STAGE = re.compile(r"^\[(\d)/5\]")
STAGE_NAMES = {1: "Câu nguồn", 2: "Dịch", 3: "Giọng đọc", 4: "Quét chữ", 5: "Dựng video"}


def stage_of(line: str) -> Optional[int]:
    m = _STAGE.match(line.strip())
    return int(m.group(1)) if m else None


def parse(line: str, duration: float = 0.0) -> Optional[tuple[str, float]]:
    """Trả (nhãn, phần trăm 0..1) nếu dòng chứa tiến độ, ngược lại None."""
    m = _FF.search(line)
    if m and duration > 0:
        t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        return "Dựng video", max(0.0, min(1.0, t / duration))
    m = _FRAC.search(line)
    if m and int(m.group(3)) > 0:
        return m.group(1), max(0.0, min(1.0, int(m.group(2)) / int(m.group(3))))
    m = _PCT.search(line)
    if m:
        return "Tách nhạc", min(1.0, int(m.group(1)) / 100)
    return None


def is_noise(line: str) -> bool:
    """Dòng tiến độ lặp liên tục (ffmpeg time=…) — không cần ghi vào nhật ký."""
    return bool(_FF.search(line))


def overall(stage: int, frac: float, stages: int = 5) -> float:
    """Tiến độ tổng của chuỗi nhiều bước: bước 1..stages, mỗi bước chiếm phần bằng nhau."""
    return max(0.0, min(1.0, ((stage - 1) + max(0.0, min(1.0, frac))) / stages))
