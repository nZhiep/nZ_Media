"""Timeline nhiều layer kiểu CapCut cho nZ TranslateVideo:
- Thước thời gian + kim phát (Playhead) kéo mượt, phóng to/thu nhỏ (`Ctrl + cuộn chuột`).
- Layer Phụ đề (Việt), Layer Giọng đọc (báo đỏ nếu tràn khung), và nhiều Layer Vùng che chữ tự chia tầng theo vị trí.
- Kéo trực tiếp mép trái / mép phải của từng thanh để canh đúng điểm đầu & điểm cuối; kéo thân để dời; bám nam châm vào kim phát.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QPushButton, QScrollBar, QSlider, QVBoxLayout, QWidget)

from ..project import Cover, Segment

_ZONE_NOTE_RE = re.compile(r"vùng chọn\s*#(\d+)", re.IGNORECASE)

# Bảng màu tối đồng bộ theme nZ, phân tách rõ từng tầng che chữ
_COVER_PALETTES = [
    ("#5c2026", "#7a2a33", "#f87171", "#ffe4e6"),  # đỏ san hô
    ("#573612", "#754918", "#fbbf24", "#fef3c7"),  # vàng hổ phách
    ("#3b235c", "#51307d", "#a78bfa", "#ede9fe"),  # tím dịu
    ("#134652", "#1a5f70", "#22d3ee", "#cffafe"),  # xanh ngọc
    ("#591f40", "#782b57", "#f472b6", "#fce7f3"),  # hồng đậm
]


def fmt_tc(t: float) -> str:
    t = max(0.0, float(t))
    m, s = divmod(t, 60.0)
    return f"{int(m):02d}:{s:05.2f}"


def fmt_ruler(t: float, show_frac: bool = False) -> str:
    t = max(0.0, float(t))
    m, s = divmod(t, 60.0)
    if show_frac:
        return f"{int(m):02d}:{s:04.1f}"
    return f"{int(m):02d}:{int(round(s)):02d}"


def _nice_step(px_per_sec: float) -> tuple[float, int]:
    """Chọn bước chia vạch chính (giây) và số vạch phụ sao cho vạch chính cách nhau ~70..130px."""
    for step, sub in ((0.2, 2), (0.5, 5), (1.0, 5), (2.0, 4), (5.0, 5), (10.0, 5), (15.0, 3), (30.0, 6), (60.0, 6), (120.0, 4)):
        if step * px_per_sec >= 68:
            return step, sub
    return 300.0, 5


def assign_cover_lanes(covers: list[Cover], duration: float) -> list[tuple[str, list[Cover]]]:
    """Xếp các vùng che vào các layer không bao giờ chồng thời gian.

    - Nếu 1 vùng che mới chèn trùng/chồng khoảng thời gian với vùng đã có ở layer dưới → tự động nhảy lên layer mới.
    - Các vùng cùng nhóm không chồng nhau nằm gọn trên cùng 1 layer. Hàm thuần.
    """
    if not covers:
        return [("Che chữ", [])]
    dur = max(0.1, float(duration or 1.0))

    def _end(c: Cover) -> float:
        return dur if c.end >= 1e8 else min(dur, float(c.end))

    def _overlaps(s1: float, e1: float, s2: float, e2: float) -> bool:
        return not (e1 <= s2 + 1e-3 or s1 >= e2 - 1e-3)

    def _lane_free(items: list[Cover], cs: float, ce: float) -> bool:
        return all(not _overlaps(cs, ce, max(0.0, float(x.start)), _end(x)) for x in items)

    def _group_key(c: Cover) -> str:
        m = _ZONE_NOTE_RE.search(c.note or "")
        if m:
            return f"zone:{m.group(1)}"
        return f"band:{int((c.y + c.h / 2) // 48)}:{int((c.x + c.w / 2) // 160)}"

    lanes: list[dict] = []
    # Duyệt theo `c.id` để vùng cũ luôn giữ yên ở layer dưới, còn vùng mới chèn vào sẽ nhảy lên layer trên.
    for c in sorted(covers, key=lambda x: (x.id, x.start)):
        gk = _group_key(c)
        cs, ce = max(0.0, float(c.start)), _end(c)
        placed = False
        # 1. Ưu tiên đặt vào layer cùng vùng/dải nếu hoàn toàn KHÔNG chồng thời gian với mọi clip trong layer đó
        for ln in lanes:
            if ln["key"] == gk and _lane_free(ln["items"], cs, ce):
                ln["items"].append(c)
                placed = True
                break
        # 2. Với vùng thường (không phải vùng chọn đặt tên riêng), ghép vào layer gần nhất không chồng thời gian
        if not placed and not gk.startswith("zone:"):
            for ln in lanes:
                if not ln["key"].startswith("zone:") and _lane_free(ln["items"], cs, ce):
                    ref = ln["items"][0]
                    if abs((c.y + c.h / 2) - (ref.y + ref.h / 2)) <= 56:
                        ln["items"].append(c)
                        placed = True
                        break
        # 3. Bị chèn trùng thời gian (hoặc khác vùng) -> tự nhảy lên tạo layer mới!
        if not placed:
            m = _ZONE_NOTE_RE.search(c.note or "")
            label = f"Che · Vùng #{m.group(1)}" if m else ""
            lanes.append({"key": gk, "label": label, "items": [c]})

    out: list[tuple[str, list[Cover]]] = []
    generic_idx = 0
    seen_names: dict[str, int] = {}
    for ln in lanes:
        lab = ln["label"]
        if not lab:
            generic_idx += 1
            lab = "Che chữ" if (len(lanes) == 1 and generic_idx == 1) else f"Che · Tầng {generic_idx}"
        else:
            seen_names[lab] = seen_names.get(lab, 0) + 1
            if seen_names[lab] > 1:
                lab = f"{lab} ({seen_names[lab]})"
        out.append((lab, sorted(ln["items"], key=lambda x: (x.start, x.id))))
    return out


@dataclass
class _ClipRect:
    kind: str        # "sub" | "voice" | "cover"
    item_id: int
    rect: QRectF
    start: float
    end: float
    editable: bool


class _TimelineCanvas(QWidget):
    """Vùng vẽ thước thời gian, các layer, thanh clip và kim phát (Playhead)."""

    seek_requested = Signal(float)
    edit_started = Signal()
    segment_selected = Signal(int)
    cover_selected = Signal(int)
    cover_play_requested = Signal(int)
    segment_time_changed = Signal(int, float, float)
    cover_time_changed = Signal(int, float, float)
    zoom_changed = Signal(float)
    scroll_range_changed = Signal(int, int, int, int)  # max_x, page_x, max_y, page_y

    HEADER_W = 122
    RULER_H = 24
    ROW_H = 26
    HANDLE_PX = 7
    SNAP_PX = 7

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(140)
        self.duration: float = 0.0
        self.current_t: float = 0.0
        self.px_per_sec: float = 48.0
        self._pending_fit: bool = False
        self.scroll_x: float = 0.0
        self.scroll_y: int = 0
        self.segments: list[Segment] = []
        self.covers: list[Cover] = []
        self.cover_pad: tuple[float, float] = (0.0, 0.0)
        self.cover_lanes: list[tuple[str, list[Cover]]] = [("Che chữ", [])]
        self.visible_modes: tuple[str, ...] = ("sub", "voice", "cover")
        self.selected_kind: str = ""          # "sub" | "cover" | ""
        self.selected_id: Optional[int] = None
        self.selected_ids: set[int] = set()
        self._clips: list[_ClipRect] = []
        self._hover_clip: Optional[_ClipRect] = None
        self._hover_edge: str = ""            # "left" | "right" | "body" | ""
        self._drag_mode: str = ""             # "scrub" | "left" | "right" | "move" | ""
        self._drag_clip: Optional[_ClipRect] = None
        self._drag_origin_x: float = 0.0
        self._drag_orig_start: float = 0.0
        self._drag_orig_end: float = 0.0
        self._drag_notified: bool = False
        self._drag_tip: str = ""
        self._drag_tip_pos: Optional[QPointF] = None

    # ---- dữ liệu ----
    def set_data(self, duration: float, segments: list[Segment], covers: list[Cover]) -> None:
        self.duration = max(0.0, float(duration or 0.0))
        self.segments = list(segments or [])
        self.covers = list(covers or [])
        self.cover_lanes = assign_cover_lanes(self.covers, self.duration)
        self._clamp_scroll()
        self._emit_scroll_ranges()
        self.update()

    def set_cover_pad(self, before: float, after: float) -> None:
        val = (max(0.0, float(before)), max(0.0, float(after)))
        if val != self.cover_pad:
            self.cover_pad = val
            self.update()

    def set_time(self, t: float, follow: bool = False) -> None:
        t = max(0.0, min(self.duration if self.duration > 0 else 1e9, float(t)))
        if abs(t - self.current_t) < 1e-4 and not follow:
            return
        self.current_t = t
        if follow and self.duration > 0:
            view_w = max(1, self.width() - self.HEADER_W)
            px = self.t_to_x(t)
            if px < self.HEADER_W + 12 or px > self.width() - 24:
                self.scroll_x = max(0.0, t * self.px_per_sec - view_w * 0.25)
                self._clamp_scroll()
                self._emit_scroll_ranges()
        self.update()

    def set_selection(self, kind: str, item_id: Optional[int] = None,
                      item_ids: Optional[set[int] | list[int]] = None) -> None:
        if item_ids is not None:
            new_ids = {int(i) for i in item_ids}
            primary = item_id if (item_id is not None and item_id in new_ids) else (min(new_ids) if new_ids else None)
            new_kind = kind if new_ids else ""
        else:
            new_ids = {int(item_id)} if item_id is not None else set()
            primary = item_id
            new_kind = kind if item_id is not None else ""
        if self.selected_kind != new_kind or self.selected_id != primary or self.selected_ids != new_ids:
            self.selected_kind = new_kind
            self.selected_id = primary
            self.selected_ids = new_ids
            self.update()

    def set_zoom(self, pps: float, anchor_x: Optional[float] = None) -> None:
        pps = max(8.0, min(360.0, float(pps)))
        if abs(pps - self.px_per_sec) < 0.05:
            return
        if anchor_x is not None and anchor_x > self.HEADER_W:
            t_anchor = self.x_to_t(anchor_x)
            self.px_per_sec = pps
            self.scroll_x = max(0.0, t_anchor * pps - (anchor_x - self.HEADER_W))
        else:
            self.px_per_sec = pps
        self._clamp_scroll()
        self._emit_scroll_ranges()
        self.zoom_changed.emit(self.px_per_sec)
        self.update()

    def fit_to_view(self) -> None:
        if self.duration <= 0:
            return
        if self.width() < self.HEADER_W + 200:
            self._pending_fit = True
            return
        self._pending_fit = False
        view_w = max(120, self.width() - self.HEADER_W - 28)
        self.scroll_x = 0.0
        self.set_zoom(view_w / self.duration)

    def set_scroll_x(self, val: int) -> None:
        self.scroll_x = max(0.0, float(val))
        self._clamp_scroll()
        self.update()

    def set_scroll_y(self, val: int) -> None:
        self.scroll_y = max(0, int(val))
        self._clamp_scroll()
        self.update()

    # ---- quy đổi toạ độ ----
    def t_to_x(self, t: float) -> float:
        return self.HEADER_W + t * self.px_per_sec - self.scroll_x

    def x_to_t(self, x: float) -> float:
        t = (x - self.HEADER_W + self.scroll_x) / max(1e-3, self.px_per_sec)
        return max(0.0, min(self.duration if self.duration > 0 else 0.0, t))

    def set_visible_modes(self, modes: tuple[str, ...]) -> None:
        clean = tuple(m for m in ("sub", "voice", "cover") if m in modes)
        if clean != self.visible_modes:
            self.visible_modes = clean
            self.scroll_y = 0
            self._clamp_scroll()
            self._emit_scroll_ranges()
            self.update()

    def _visible_rows(self) -> list[tuple[str, str, int]]:
        """Danh sách các hàng đang hiển thị: `(kind, label, lane_idx)`.

        Ở chế độ che chữ, các layer xếp từ dưới lên (layer mới bị chèn chồng sẽ nhảy LÊN phía trên layer cũ giống CapCut).
        """
        rows: list[tuple[str, str, int]] = []
        if "sub" in self.visible_modes:
            rows.append(("sub", "Phụ đề", 0))
        if "voice" in self.visible_modes:
            rows.append(("voice", "Giọng đọc", 0))
        if "cover" in self.visible_modes:
            for lane_idx in range(len(self.cover_lanes) - 1, -1, -1):
                rows.append(("cover", self.cover_lanes[lane_idx][0], lane_idx))
        return rows

    def _total_rows(self) -> int:
        return max(1, len(self._visible_rows()))

    def _content_w(self) -> int:
        return int(math.ceil(self.duration * self.px_per_sec)) + 40

    def _content_h(self) -> int:
        return self._total_rows() * self.ROW_H

    def _clamp_scroll(self) -> None:
        view_w = max(1, self.width() - self.HEADER_W)
        max_x = max(0, self._content_w() - view_w)
        self.scroll_x = max(0.0, min(float(max_x), self.scroll_x))
        view_h = max(1, self.height() - self.RULER_H)
        max_y = max(0, self._content_h() - view_h)
        self.scroll_y = max(0, min(max_y, self.scroll_y))

    def _emit_scroll_ranges(self) -> None:
        view_w = max(1, self.width() - self.HEADER_W)
        view_h = max(1, self.height() - self.RULER_H)
        max_x = max(0, self._content_w() - view_w)
        max_y = max(0, self._content_h() - view_h)
        self.scroll_range_changed.emit(max_x, view_w, max_y, view_h)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self._pending_fit and self.width() >= self.HEADER_W + 200:
            self.fit_to_view()
            return
        self._clamp_scroll()
        self._emit_scroll_ranges()

    # ---- vẽ ----
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        W, H = self.width(), self.height()
        hw, rh, row_h = self.HEADER_W, self.RULER_H, self.ROW_H
        self._clips = []

        # 1. Nền chung
        p.fillRect(0, 0, W, H, QColor("#0f1219"))

        # 2. Các hàng track (bên phải HEADER_W, bên dưới RULER_H)
        p.save()
        p.setClipRect(hw, rh, max(0, W - hw), max(0, H - rh))
        rows = self._visible_rows()
        for r_idx, _row_def in enumerate(rows):
            y = rh + r_idx * row_h - self.scroll_y
            if y + row_h < rh or y > H:
                continue
            bg = QColor("#131722") if r_idx % 2 == 0 else QColor("#10141e")
            p.fillRect(hw, int(y), W - hw, row_h, bg)
            p.setPen(QPen(QColor("#1e2433"), 1))
            p.drawLine(hw, int(y + row_h - 1), W, int(y + row_h - 1))

        # Lưới dọc theo vạch thước chính
        if self.duration > 0:
            step, _sub = _nice_step(self.px_per_sec)
            t0 = max(0.0, math.floor(self.x_to_t(hw) / step) * step)
            t1 = min(self.duration, self.x_to_t(W) + step)
            p.setPen(QPen(QColor("#1b2130"), 1))
            t = t0
            while t <= t1 + 1e-6:
                gx = int(round(self.t_to_x(t)))
                p.drawLine(gx, rh, gx, H)
                t += step
            # Vùng vượt quá thời lượng video (tối hơn)
            end_x = self.t_to_x(self.duration)
            if end_x < W:
                p.fillRect(QRectF(end_x, rh, W - end_x, H - rh), QColor(8, 10, 14, 150))

        # 3. Vẽ các thanh clip theo đúng các layer của chế độ đang chọn
        font_clip = QFont("Segoe UI", 8)
        p.setFont(font_clip)
        fm = p.fontMetrics()
        dur_cap = max(0.1, self.duration)

        for r_idx, (r_kind, _r_label, lane_idx) in enumerate(rows):
            y_row = rh + r_idx * row_h - self.scroll_y
            if y_row + row_h < rh or y_row > H:
                continue
            if r_kind == "sub":
                for s in self.segments:
                    x0, x1 = self.t_to_x(s.start), self.t_to_x(s.end)
                    if x1 < hw - 2 or x0 > W + 2:
                        continue
                    rect = QRectF(x0, y_row + 3, max(6.0, x1 - x0), row_h - 6)
                    self._clips.append(_ClipRect("sub", s.id, rect, s.start, s.end, True))
                    sel = (self.selected_kind == "sub" and s.id in self.selected_ids)
                    if s.skip:
                        fill, accent, fg = QColor("#1c202b"), QColor("#4b5563"), QColor("#6b7280")
                    else:
                        fill = QColor("#2563eb") if sel else QColor("#1d3b66")
                        accent, fg = QColor("#60a5fa"), QColor("#eef5ff")
                    self._draw_clip(p, rect, fill, accent, fg, sel, s.vi or s.zh or f"Câu #{s.id}", fm, dashed=s.skip)
            elif r_kind == "voice":
                for s in self.segments:
                    if s.skip or not s.audio:
                        continue
                    rate = s.rate if (s.rate and s.rate > 0) else 1.0
                    dur_v = (s.tts_dur or s.slot) / rate
                    v_end = s.start + dur_v
                    x0, x1 = self.t_to_x(s.start), self.t_to_x(v_end)
                    if x1 < hw - 2 or x0 > W + 2:
                        continue
                    rect = QRectF(x0, y_row + 4, max(5.0, x1 - x0), row_h - 8)
                    self._clips.append(_ClipRect("voice", s.id, rect, s.start, v_end, False))
                    sel = (self.selected_kind == "sub" and s.id in self.selected_ids)
                    over = s.overflow > 0.05
                    fill = QColor("#7f1d1d" if over else ("#059669" if sel else "#124d39"))
                    accent = QColor("#f87171" if over else "#34d399")
                    fg = QColor("#fee2e2" if over else "#d1fae5")
                    tag = f"⚠ +{s.overflow:.1f}s" if over else f"🔊 {rate:.2g}×"
                    self._draw_clip(p, rect, fill, accent, fg, sel, tag, fm)
            elif r_kind == "cover":
                _lname, lane_covers = self.cover_lanes[lane_idx]
                bg_hex, sel_hex, acc_hex, fg_hex = _COVER_PALETTES[lane_idx % len(_COVER_PALETTES)]
                for c in lane_covers:
                    cs = max(0.0, float(c.start))
                    ce = dur_cap if c.end >= 1e8 else min(dur_cap, float(c.end))
                    x0, x1 = self.t_to_x(cs), self.t_to_x(ce)
                    pad_b, pad_a = self.cover_pad
                    has_pad = not (c.nopad or c.always or c.mode == "logo") and (pad_b > 0.0 or pad_a > 0.0)
                    ps = max(0.0, cs - pad_b) if has_pad else cs
                    pe = (dur_cap if c.end >= 1e8 else min(dur_cap, ce + pad_a)) if has_pad else ce
                    px0, px1 = self.t_to_x(ps), self.t_to_x(pe)
                    if px1 < hw - 2 or px0 > W + 2:
                        continue
                    if has_pad:
                        wing_fill = QColor(acc_hex)
                        wing_fill.setAlpha(60)
                        wing_pen = QPen(QColor(acc_hex), 1.0, Qt.PenStyle.DashLine)
                        p.setBrush(QBrush(wing_fill))
                        p.setPen(wing_pen)
                        if x0 - px0 >= 1.5:
                            p.drawRoundedRect(QRectF(px0, y_row + 5, x0 - px0 + 2.0, row_h - 10), 2, 2)
                        if px1 - x1 >= 1.5:
                            p.drawRoundedRect(QRectF(x1 - 2.0, y_row + 5, px1 - x1 + 2.0, row_h - 10), 2, 2)
                    rect = QRectF(x0, y_row + 3, max(6.0, x1 - x0), row_h - 6)
                    self._clips.append(_ClipRect("cover", c.id, rect, cs, ce, True))
                    sel = (self.selected_kind == "cover" and c.id in self.selected_ids)
                    prefix = "∞ " if c.always else ("🎯 " if c.mode == "logo" else "")
                    lbl = f"{prefix}#{c.id} {c.mode}"
                    self._draw_clip(p, rect, QColor(sel_hex if sel else bg_hex), QColor(acc_hex), QColor(fg_hex), sel, lbl, fm)
        p.restore()

        # 4. Cột tiêu đề layer cố định bên trái
        p.fillRect(0, rh, hw, H - rh, QColor("#151a24"))
        p.save()
        p.setClipRect(0, rh, hw, max(0, H - rh))
        font_hdr = QFont("Segoe UI", 8)
        font_hdr.setWeight(QFont.Weight.DemiBold)
        p.setFont(font_hdr)
        for r_idx, (r_kind, label, lane_idx) in enumerate(rows):
            y = rh + r_idx * row_h - self.scroll_y
            if y + row_h < rh or y > H:
                continue
            # Chấm màu nhận diện tầng
            if r_kind == "sub":
                dot = QColor("#60a5fa")
            elif r_kind == "voice":
                dot = QColor("#34d399")
            else:
                dot = QColor(_COVER_PALETTES[lane_idx % len(_COVER_PALETTES)][2])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(dot)
            p.drawEllipse(QPointF(12, y + row_h / 2), 3.5, 3.5)
            p.setPen(QColor("#cbd5e1"))
            p.drawText(QRectF(22, y, hw - 26, row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            p.setPen(QPen(QColor("#222938"), 1))
            p.drawLine(0, int(y + row_h - 1), hw, int(y + row_h - 1))
        p.restore()
        p.setPen(QPen(QColor("#2a3244"), 1))
        p.drawLine(hw - 1, 0, hw - 1, H)

        # 5. Thước thời gian cố định trên cùng
        p.fillRect(0, 0, W, rh, QColor("#181d29"))
        p.setPen(QPen(QColor("#2a3244"), 1))
        p.drawLine(0, rh - 1, W, rh - 1)
        p.setFont(QFont("Consolas", 8))
        p.setPen(QColor("#94a3b8"))
        p.drawText(QRectF(8, 0, hw - 12, rh), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fmt_tc(self.current_t))

        if self.duration > 0:
            p.save()
            p.setClipRect(hw, 0, max(0, W - hw), rh)
            step, sub = _nice_step(self.px_per_sec)
            sub_step = step / sub
            t0 = max(0.0, math.floor(self.x_to_t(hw) / step) * step)
            t1 = min(self.duration, self.x_to_t(W) + step)
            show_frac = step < 1.0
            t = t0
            while t <= t1 + 1e-6:
                gx = self.t_to_x(t)
                p.setPen(QPen(QColor("#475569"), 1))
                p.drawLine(QPointF(gx, rh - 10), QPointF(gx, rh - 1))
                p.setPen(QColor("#94a3b8"))
                p.drawText(QRectF(gx + 3, 2, 56, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                           fmt_ruler(t, show_frac))
                p.setPen(QPen(QColor("#2e374a"), 1))
                for k in range(1, sub):
                    sx = self.t_to_x(t + k * sub_step)
                    if t + k * sub_step <= self.duration + 1e-6:
                        p.drawLine(QPointF(sx, rh - 5), QPointF(sx, rh - 1))
                t += step
            p.restore()

        # 6. Kim phát (Playhead) màu đỏ kiểu CapCut
        if self.duration > 0:
            px = self.t_to_x(self.current_t)
            if hw - 6 <= px <= W + 6:
                p.save()
                p.setClipRect(hw - 1, 0, max(0, W - hw + 1), H)
                p.setPen(QPen(QColor("#ef4444"), 1.6))
                p.drawLine(QPointF(px, 12), QPointF(px, H))
                # Mũ kim phát trên thước
                cap = QPainterPath()
                cap.moveTo(px - 6, 3)
                cap.lineTo(px + 6, 3)
                cap.lineTo(px + 6, 12)
                cap.lineTo(px, 19)
                cap.lineTo(px - 6, 12)
                cap.closeSubpath()
                p.setBrush(QColor("#ef4444"))
                p.setPen(QPen(QColor("#fecaca"), 1))
                p.drawPath(cap)
                p.restore()

        # 7. Nhãn nổi hiển thị thời gian khi đang kéo chỉnh mép clip
        if self._drag_tip and self._drag_tip_pos is not None:
            p.setFont(QFont("Consolas", 8))
            tw = p.fontMetrics().horizontalAdvance(self._drag_tip) + 14
            tx = max(hw + 4, min(W - tw - 4, self._drag_tip_pos.x() - tw / 2))
            ty = max(4, self._drag_tip_pos.y() - 26)
            box = QRectF(tx, ty, tw, 20)
            p.setBrush(QColor("#0b0f17"))
            p.setPen(QPen(QColor("#fbbf24"), 1))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor("#fef3c7"))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, self._drag_tip)

    def _track_defs(self) -> list[str]:
        return [label for _k, label, _idx in self._visible_rows()]

    def _draw_clip(self, p: QPainter, rect: QRectF, fill: QColor, accent: QColor, fg: QColor,
                   selected: bool, text: str, fm, dashed: bool = False) -> None:
        p.setBrush(QBrush(fill))
        if selected:
            p.setPen(QPen(QColor("#ffffff"), 1.8))
        else:
            pen = QPen(accent, 1.0)
            if dashed:
                pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
        p.drawRoundedRect(rect, 4, 4)
        # Thanh nhấn màu bên trái clip
        if rect.width() >= 8:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(accent)
            p.drawRoundedRect(QRectF(rect.left() + 1, rect.top() + 1, 3.0, rect.height() - 2), 1.5, 1.5)
        # Tay nắm kéo trái/phải khi đang chọn
        if selected and rect.width() >= 18:
            p.setBrush(QColor("#ffffff"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(rect.left() + 1, rect.top() + 3, 4, rect.height() - 6), 2, 2)
            p.drawRoundedRect(QRectF(rect.right() - 5, rect.top() + 3, 4, rect.height() - 6), 2, 2)
        # Chữ bên trong clip
        pad_l = 9 if selected else 7
        pad_r = 8 if selected else 4
        avail = int(rect.width() - pad_l - pad_r)
        if avail >= 14:
            elided = fm.elidedText(text.replace("\n", " "), Qt.TextElideMode.ElideRight, avail)
            p.setPen(fg)
            p.drawText(QRectF(rect.left() + pad_l, rect.top(), avail, rect.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

    # ---- tương tác chuột ----
    def _hit_test(self, pos: QPointF) -> tuple[Optional[_ClipRect], str]:
        if pos.x() < self.HEADER_W or pos.y() < self.RULER_H:
            return None, ""
        # Duyệt ngược để ưu tiên clip đang chọn / vẽ sau cùng
        for cl in reversed(self._clips):
            if cl.rect.contains(pos):
                if not cl.editable:
                    return cl, "body"
                if cl.rect.width() >= 14:
                    if pos.x() - cl.rect.left() <= self.HANDLE_PX:
                        return cl, "left"
                    if cl.rect.right() - pos.x() <= self.HANDLE_PX:
                        return cl, "right"
                return cl, "body"
        return None, ""

    def _snap_t(self, t: float) -> float:
        if abs(self.t_to_x(t) - self.t_to_x(self.current_t)) <= self.SNAP_PX:
            return self.current_t
        return t

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton or self.duration <= 0:
            return super().mousePressEvent(e)
        pos = e.position()
        if pos.x() >= self.HEADER_W and pos.y() <= self.RULER_H:
            self._drag_mode = "scrub"
            t = self.x_to_t(pos.x())
            self.set_time(t)
            self.seek_requested.emit(t)
            return
        cl, edge = self._hit_test(pos)
        if cl is not None:
            if cl.kind in ("sub", "voice"):
                self.set_selection("sub", cl.item_id)
                self.segment_selected.emit(cl.item_id)
            else:
                self.set_selection("cover", cl.item_id)
                self.cover_selected.emit(cl.item_id)
            if cl.editable:
                self._drag_mode = "move" if edge == "body" else edge
                self._drag_clip = cl
                self._drag_origin_x = pos.x()
                self._drag_orig_start = cl.start
                self._drag_orig_end = cl.end
                self._drag_notified = False
            return
        if pos.x() >= self.HEADER_W:
            # Bấm vào khoảng trống track → tua kim phát đến vị trí đó (rất tiện như CapCut)
            self._drag_mode = "scrub"
            t = self.x_to_t(pos.x())
            self.set_time(t)
            self.seek_requested.emit(t)

    def mouseDoubleClickEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.duration > 0:
            cl, _ = self._hit_test(e.position())
            if cl is not None:
                if cl.kind == "cover":
                    self.set_selection("cover", cl.item_id)
                    self.cover_play_requested.emit(cl.item_id)
                else:
                    self.set_time(cl.start)
                    self.seek_requested.emit(cl.start)
                return
        super().mouseDoubleClickEvent(e)

    def mouseMoveEvent(self, e) -> None:
        pos = e.position()
        if self._drag_mode == "scrub":
            t = self.x_to_t(pos.x())
            self.set_time(t)
            self.seek_requested.emit(t)
            return
        if self._drag_mode in ("left", "right", "move") and self._drag_clip is not None:
            dx = pos.x() - self._drag_origin_x
            if not self._drag_notified and abs(dx) < 3:
                return
            if not self._drag_notified:
                self._drag_notified = True
                self.edit_started.emit()
            dt = dx / max(1e-3, self.px_per_sec)
            s0, e0 = self._drag_orig_start, self._drag_orig_end
            min_len = 0.1
            if self._drag_mode == "left":
                ns = self._snap_t(max(0.0, min(e0 - min_len, s0 + dt)))
                ne = e0
            elif self._drag_mode == "right":
                ns = s0
                ne = self._snap_t(max(s0 + min_len, min(self.duration, e0 + dt)))
            else:
                length = max(min_len, e0 - s0)
                ns = max(0.0, min(self.duration - length, s0 + dt))
                ns = self._snap_t(ns)
                ne = min(self.duration, ns + length)
                ns = max(0.0, ne - length)
            ns, ne = round(ns, 2), round(ne, 2)
            self._drag_tip = f"{fmt_tc(ns)} → {fmt_tc(ne)} ({ne - ns:.2f}s)"
            self._drag_tip_pos = pos
            if self._drag_clip.kind == "cover":
                self.cover_time_changed.emit(self._drag_clip.item_id, ns, ne)
            else:
                self.segment_time_changed.emit(self._drag_clip.item_id, ns, ne)
            self.update()
            return

        # Cập nhật con trỏ khi rê chuột
        if pos.x() >= self.HEADER_W and pos.y() <= self.RULER_H:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            return
        cl, edge = self._hit_test(pos)
        self._hover_clip, self._hover_edge = cl, edge
        if cl is not None and cl.editable and edge in ("left", "right"):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        elif cl is not None:
            self.setCursor(Qt.CursorShape.OpenHandCursor if cl.editable else Qt.CursorShape.PointingHandCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, e) -> None:
        if self._drag_mode:
            clicked_cover_id = (
                self._drag_clip.item_id
                if self._drag_clip is not None and self._drag_clip.kind == "cover" and not self._drag_notified
                else None
            )
            self._drag_mode = ""
            self._drag_clip = None
            self._drag_tip = ""
            self._drag_tip_pos = None
            self.update()
            if clicked_cover_id is not None:
                self.cover_play_requested.emit(clicked_cover_id)
            return
        super().mouseReleaseEvent(e)

    def wheelEvent(self, e) -> None:
        dy = e.angleDelta().y()
        if dy == 0:
            return super().wheelEvent(e)
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            factor = 1.2 if dy > 0 else (1.0 / 1.2)
            self.set_zoom(self.px_per_sec * factor, anchor_x=e.position().x())
            e.accept()
            return
        if e.position().x() < self.HEADER_W or (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.set_scroll_y(self.scroll_y - int(dy / 4))
        else:
            self.set_scroll_x(int(self.scroll_x - dy * 0.6))
        self._emit_scroll_ranges()
        e.accept()


class TimelineWidget(QWidget):
    """Khối Timeline hoàn chỉnh gồm thanh công cụ CapCut + canvas nhiều layer + thanh cuộn ngang/dọc."""

    seek_requested = Signal(float)
    edit_started = Signal()
    segment_selected = Signal(int)
    cover_selected = Signal(int)
    cover_play_requested = Signal(int)
    segment_time_changed = Signal(int, float, float)
    cover_time_changed = Signal(int, float, float)
    set_start_clicked = Signal()
    set_end_clicked = Signal()
    jump_start_clicked = Signal()
    jump_end_clicked = Signal()
    nudge_start_clicked = Signal(float)
    nudge_end_clicked = Signal(float)
    delete_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(0)

        # Thanh công cụ Timeline gọn gàng kiểu CapCut
        bar = QWidget()
        bar.setObjectName("timelineBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(8, 3, 8, 3)
        bl.setSpacing(4)

        self.btn_set_start = QPushButton("Từ [")
        self.btn_set_start.setToolTip("Đặt điểm BẮT ĐẦU của vùng che / câu đang chọn về đúng kim phát (phím [)")
        self.btn_set_end = QPushButton("Đến ]")
        self.btn_set_end.setToolTip("Đặt điểm KẾT THÚC của vùng che / câu đang chọn về đúng kim phát (phím ])")
        self.btn_jump_start = QPushButton("⇤")
        self.btn_jump_start.setToolTip("Nhảy kim phát tới điểm bắt đầu của mục đang chọn")
        self.btn_jump_end = QPushButton("⇥")
        self.btn_jump_end.setToolTip("Nhảy kim phát tới điểm kết thúc của mục đang chọn")

        self.nudge_step = QComboBox()
        self.nudge_step.addItem("0.1s", 0.1)
        self.nudge_step.addItem("0.2s", 0.2)
        self.nudge_step.setFixedWidth(56)
        self.nudge_step.setToolTip("Bước tăng/giảm thời gian mỗi lần bấm (0.1s hoặc 0.2s)")
        self.btn_start_minus = QPushButton("Đầu −")
        self.btn_start_minus.setToolTip("Giảm thời điểm bắt đầu theo bước đã chọn (sớm hơn)")
        self.btn_start_plus = QPushButton("Đầu +")
        self.btn_start_plus.setToolTip("Tăng thời điểm bắt đầu theo bước đã chọn (muộn hơn)")
        self.btn_end_minus = QPushButton("Cuối −")
        self.btn_end_minus.setToolTip("Giảm thời điểm kết thúc theo bước đã chọn (ngắn lại)")
        self.btn_end_plus = QPushButton("Cuối +")
        self.btn_end_plus.setToolTip("Tăng thời điểm kết thúc theo bước đã chọn (dài thêm)")

        self.btn_del = QPushButton("🗑")
        self.btn_del.setToolTip("Xoá vùng che hoặc câu thoại đang chọn")
        for b in (self.btn_set_start, self.btn_set_end, self.btn_jump_start, self.btn_jump_end):
            b.setProperty("compact", True)
            bl.addWidget(b)
        bl.addSpacing(4)
        bl.addWidget(self.nudge_step)
        for b in (self.btn_start_minus, self.btn_start_plus, self.btn_end_minus, self.btn_end_plus, self.btn_del):
            b.setProperty("compact", True)
            bl.addWidget(b)

        self.lbl_info = QLabel("Kéo mép trên Timeline · Ctrl+Cuộn để zoom")
        self.lbl_info.setStyleSheet("color:#8a93a6; font-size:11px;")
        bl.addSpacing(6)
        bl.addWidget(self.lbl_info, 1)

        self.btn_zout = QPushButton("−")
        self.btn_zout.setFixedWidth(24)
        self.btn_zout.setToolTip("Thu nhỏ trục thời gian")
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(8, 300)
        self.zoom_slider.setValue(48)
        self.zoom_slider.setFixedWidth(76)
        self.zoom_slider.setToolTip("Phóng to / thu nhỏ trục thời gian (px/giây)")
        self.btn_zin = QPushButton("+")
        self.btn_zin.setFixedWidth(24)
        self.btn_zin.setToolTip("Phóng to trục thời gian")
        self.btn_fit = QPushButton("Vừa")
        self.btn_fit.setToolTip("Thu gọn toàn bộ video vừa khít khung Timeline")
        for b in (self.btn_zout, self.btn_zin, self.btn_fit):
            b.setProperty("compact", True)
        bl.addWidget(self.btn_zout)
        bl.addWidget(self.zoom_slider)
        bl.addWidget(self.btn_zin)
        bl.addWidget(self.btn_fit)
        self._root.addWidget(bar)
        self._cover_bar_slot = QVBoxLayout()
        self._cover_bar_slot.setContentsMargins(0, 0, 0, 0)
        self._cover_bar_slot.setSpacing(0)
        self._root.addLayout(self._cover_bar_slot)

        # Vùng canvas + thanh cuộn dọc
        mid = QHBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(0)
        self.canvas = _TimelineCanvas(self)
        self.vscroll = QScrollBar(Qt.Orientation.Vertical)
        self.vscroll.setVisible(False)
        mid.addWidget(self.canvas, 1)
        mid.addWidget(self.vscroll)
        self._root.addLayout(mid, 1)

        # Thanh cuộn ngang
        self.hscroll = QScrollBar(Qt.Orientation.Horizontal)
        self.hscroll.setRange(0, 0)
        self._root.addWidget(self.hscroll)

        # Nối tín hiệu
        self.canvas.seek_requested.connect(self.seek_requested)
        self.canvas.edit_started.connect(self.edit_started)
        self.canvas.segment_selected.connect(self.segment_selected)
        self.canvas.cover_selected.connect(self.cover_selected)
        self.canvas.cover_play_requested.connect(self.cover_play_requested)
        self.canvas.segment_time_changed.connect(self.segment_time_changed)
        self.canvas.cover_time_changed.connect(self.cover_time_changed)
        self.canvas.zoom_changed.connect(self._on_canvas_zoom)
        self.canvas.scroll_range_changed.connect(self._on_scroll_ranges)
        self.hscroll.valueChanged.connect(self.canvas.set_scroll_x)
        self.vscroll.valueChanged.connect(self.canvas.set_scroll_y)
        self.zoom_slider.valueChanged.connect(lambda v: self.canvas.set_zoom(float(v)))
        self.btn_zout.clicked.connect(lambda: self.canvas.set_zoom(self.canvas.px_per_sec / 1.35))
        self.btn_zin.clicked.connect(lambda: self.canvas.set_zoom(self.canvas.px_per_sec * 1.35))
        self.btn_fit.clicked.connect(self.canvas.fit_to_view)
        self.btn_set_start.clicked.connect(self.set_start_clicked)
        self.btn_set_end.clicked.connect(self.set_end_clicked)
        self.btn_jump_start.clicked.connect(self.jump_start_clicked)
        self.btn_jump_end.clicked.connect(self.jump_end_clicked)
        self.btn_start_minus.clicked.connect(lambda: self.nudge_start_clicked.emit(-self.nudge_step_value()))
        self.btn_start_plus.clicked.connect(lambda: self.nudge_start_clicked.emit(self.nudge_step_value()))
        self.btn_end_minus.clicked.connect(lambda: self.nudge_end_clicked.emit(-self.nudge_step_value()))
        self.btn_end_plus.clicked.connect(lambda: self.nudge_end_clicked.emit(self.nudge_step_value()))
        self.btn_del.clicked.connect(self.delete_clicked)

    def nudge_step_value(self) -> float:
        return float(self.nudge_step.currentData() or 0.1)

    def set_cover_bar(self, widget: QWidget) -> None:
        self._cover_bar_slot.addWidget(widget)

    def _on_canvas_zoom(self, pps: float) -> None:
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(max(8, min(300, int(round(pps)))))
        self.zoom_slider.blockSignals(False)

    def _on_scroll_ranges(self, max_x: int, page_x: int, max_y: int, page_y: int) -> None:
        self.hscroll.blockSignals(True)
        self.hscroll.setRange(0, max_x)
        self.hscroll.setPageStep(max(20, page_x))
        self.hscroll.setValue(int(round(self.canvas.scroll_x)))
        self.hscroll.blockSignals(False)

        self.vscroll.blockSignals(True)
        self.vscroll.setVisible(max_y > 0)
        self.vscroll.setRange(0, max_y)
        self.vscroll.setPageStep(max(20, page_y))
        self.vscroll.setValue(self.canvas.scroll_y)
        self.vscroll.blockSignals(False)

    def set_data(self, duration: float, segments: list[Segment], covers: list[Cover]) -> None:
        self.canvas.set_data(duration, segments, covers)

    def set_cover_pad(self, before: float, after: float) -> None:
        self.canvas.set_cover_pad(before, after)

    def set_time(self, t: float, follow: bool = False) -> None:
        self.canvas.set_time(t, follow=follow)

    def set_selection(self, kind: str, item_id: Optional[int] = None, info: str = "",
                      item_ids: Optional[set[int] | list[int]] = None) -> None:
        self.canvas.set_selection(kind, item_id, item_ids=item_ids)
        if info:
            self.lbl_info.setText(info)
        elif not kind or (item_ids is not None and not item_ids):
            self.lbl_info.setText("Kéo mép trái/phải trên Timeline để chỉnh thời gian · Ctrl+Cuộn để phóng to")

    def set_visible_modes(self, modes: tuple[str, ...]) -> None:
        self.canvas.set_visible_modes(modes)

    def fit_to_view(self) -> None:
        self.canvas.fit_to_view()
