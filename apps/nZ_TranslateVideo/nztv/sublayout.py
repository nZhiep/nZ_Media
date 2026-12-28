"""Vị trí phụ đề Việt — MỘT nơi tính duy nhất, dùng chung cho khung xem trước, luồng classic (ASS) và luồng nzm.

Trước đây mỗi nơi tự đặt một kiểu (ASS căn giữa theo tâm vùng che, nzm neo đáy ở 88% vùng che và ép x = giữa khung, khung
xem trước luôn ở 95% chiều cao) nên phụ đề không nằm đúng chỗ chữ Trung bị che và xem trước không khớp bản xuất.

Chế độ:
  auto   — vào hàng chữ Trung đã che ở nửa dưới nếu có, không thì "bottom"
  bottom — giữa, sát đáy khung
  cover  — đúng hàng chữ Trung đã che (tâm khối chữ = tâm hàng che)
  manual — người dùng tự kéo/nhập (project.settings["sub_manual"] = {x, y, w})
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .project import Cover, Project

MODES = ("auto", "bottom", "cover", "manual")
BOTTOM_MARGIN = 0.05            # chừa 5% chiều cao dưới chân khung ở chế độ "bottom"
MIN_W, MAX_W = 0.30, 0.95       # độ rộng khối chữ cho phép (tỉ lệ chiều rộng khung)
COVER_MIN_W, COVER_MAX_W = 0.55, 0.92


@dataclass(frozen=True)
class SubPlacement:
    cx: float        # tâm ngang, tỉ lệ khung (0..1)
    cy: float        # anchor "center": tâm dọc; anchor "bottom": đáy khối chữ (tỉ lệ khung)
    w: float         # độ rộng tối đa của khối chữ (tỉ lệ khung)
    anchor: str      # "center" | "bottom"
    mode: str        # chế độ đã quy đổi: "bottom" | "cover" | "manual"

    def px(self, width: int, height: int) -> tuple[float, float, float]:
        """(x, y, w) tính bằng pixel."""
        return self.cx * width, self.cy * height, self.w * width


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def bottom_row(covers: list[Cover], width: int, height: int) -> Optional[tuple[int, int, int, int]]:
    """Hàng chữ Trung đã che ở nửa dưới: vùng che lớn nhất + mọi vùng che cùng hàng (chồng dọc ≥50%, cách ngang ≤15% khung).

    Trả `(x, y, w, h)` của hình chữ nhật hợp, hoặc `None`.
    """
    cand = [c for c in covers if c.y + c.h / 2 > height * 0.6]
    if not cand:
        return None
    seed = max(cand, key=lambda c: c.w * c.h)
    x0, y0, x1, y1 = seed.x, seed.y, seed.x + seed.w, seed.y + seed.h
    changed = True
    used = {seed.id}
    while changed:
        changed = False
        for c in cand:
            if c.id in used:
                continue
            ov = min(y1, c.y + c.h) - max(y0, c.y)
            if ov < 0.5 * min(y1 - y0, c.h):
                continue
            gap = max(c.x - x1, x0 - (c.x + c.w))
            if gap > 0.15 * width:
                continue
            x0, y0, x1, y1 = min(x0, c.x), min(y0, c.y), max(x1, c.x + c.w), max(y1, c.y + c.h)
            used.add(c.id)
            changed = True
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(width, x1), min(height, y1)
    if x1 <= x0 or y1 <= y0:
        return None
    return int(x0), int(y0), int(x1 - x0), int(y1 - y0)


def manual_from_settings(settings: dict) -> Optional[dict]:
    m = (settings or {}).get("sub_manual")
    if not isinstance(m, dict):
        return None
    try:
        return {"x": float(m["x"]), "y": float(m["y"]), "w": float(m["w"])}
    except (KeyError, TypeError, ValueError):
        return None


def resolve(project: Project, mode: str = "auto", manual: Optional[dict] = None) -> SubPlacement:
    """Vị trí phụ đề theo chế độ; `manual` = {x, y, w} (tỉ lệ khung, tâm khối chữ) cho chế độ "manual"."""
    W, H = max(project.width, 16), max(project.height, 16)
    mode = mode if mode in MODES else "auto"
    if mode == "manual":
        m = manual or manual_from_settings(project.settings)
        if m is not None:
            w = _clamp(m["w"], MIN_W, MAX_W)
            return SubPlacement(_clamp(m["x"], w / 2, 1 - w / 2), _clamp(m["y"], 0.02, 0.98), w, "center", "manual")
        mode = "auto"  # chưa kéo lần nào: dùng vị trí tự động làm điểm xuất phát
    row = bottom_row(project.covers, W, H) if mode in ("auto", "cover") else None
    if row is not None:
        x, y, w, h = row
        pw = _clamp(w / W, COVER_MIN_W, COVER_MAX_W)
        cx = _clamp((x + w / 2) / W, pw / 2, 1 - pw / 2)
        return SubPlacement(cx, (y + h / 2) / H, pw, "center", "cover")
    return SubPlacement(0.5, 1.0 - BOTTOM_MARGIN, 0.9, "bottom", "bottom")


def as_manual(p: SubPlacement, block_h_frac: float = 0.0) -> dict:
    """Quy một vị trí bất kỳ về dạng chỉnh tay (tâm khối chữ) để người dùng kéo tiếp từ đó."""
    cy = p.cy - block_h_frac / 2 if p.anchor == "bottom" else p.cy
    return {"x": round(p.cx, 4), "y": round(cy, 4), "w": round(p.w, 4)}
