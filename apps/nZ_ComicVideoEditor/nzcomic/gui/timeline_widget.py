"""Dòng thời gian chiều ngang kiểu CapCut: thước HH:MM:SS, thẻ ảnh có thumbnail, kéo cạnh chỉnh độ dài & kim phát đỏ."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..project import ClipSegment, format_timestamp


def _fmt_hms(sec: float, show_ms: bool = False) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    if show_ms:
        return f"{h:02d}:{m:02d}:{s:05.2f}"
    return f"{h:02d}:{m:02d}:{int(s):02d}"


class _TimelineCanvas(QWidget):
    clipSelected = Signal(int)
    clipDoubleClicked = Signal(int)
    playheadMoved = Signal(float)
    boundaryChanged = Signal(int, float, bool)  # (clip_index, new_end_sec, is_final)
    zoomRequested = Signal(float, float)        # (factor, anchor_sec)

    RULER_H = 30
    VIDEO_TOP = 38
    VIDEO_H = 92
    AUDIO_TOP = 138
    AUDIO_H = 34
    TOTAL_H = 182
    LEFT_PAD = 14
    RIGHT_PAD = 40
    HANDLE_HIT_PX = 9

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(self.TOTAL_H)
        self.setMaximumHeight(self.TOTAL_H)

        self._clips: list[ClipSegment] = []
        self._total_duration: float = 0.0
        self._px_per_sec: float = 6.0
        self._playhead_sec: float = 0.0
        self._selected_idx: int = -1
        self._audio_label: str = ""
        self._thumbs: dict[str, QPixmap] = {}

        # Trạng thái kéo chuột
        self._drag_mode: Optional[str] = None      # "playhead" | "boundary"
        self._drag_clip_idx: int = -1              # Ranh giới giữa clip i (end) và clip i+1 (start)
        self._hover_boundary_idx: int = -1
        self._hover_clip_idx: int = -1

    def set_data(self, clips: list[ClipSegment], total_duration: float, audio_label: str = "") -> None:
        self._clips = clips
        self._total_duration = max(total_duration, clips[-1].end_sec if clips else 10.0)
        if audio_label:
            self._audio_label = audio_label
        if self._selected_idx >= len(clips):
            self._selected_idx = len(clips) - 1
        self._update_canvas_width()
        self.update()

    def set_px_per_sec(self, pps: float) -> None:
        self._px_per_sec = max(0.25, min(140.0, float(pps)))
        self._update_canvas_width()
        self.update()

    def px_per_sec(self) -> float:
        return self._px_per_sec

    def set_playhead(self, sec: float) -> None:
        self._playhead_sec = max(0.0, min(self._total_duration or sec, float(sec)))
        self.update()

    def playhead_x(self) -> float:
        return self._sec_to_x(self._playhead_sec)

    def set_selected_index(self, idx: int) -> None:
        if idx != self._selected_idx:
            self._selected_idx = idx
            self.update()

    def _sec_to_x(self, sec: float) -> float:
        return self.LEFT_PAD + sec * self._px_per_sec

    def _x_to_sec(self, x: float) -> float:
        return max(0.0, min(self._total_duration, (x - self.LEFT_PAD) / max(0.01, self._px_per_sec)))

    def _update_canvas_width(self) -> None:
        w = int(math.ceil(self.LEFT_PAD + self._total_duration * self._px_per_sec + self.RIGHT_PAD))
        self.setMinimumWidth(max(600, w))
        self.resize(max(600, w), self.TOTAL_H)

    def _get_thumb(self, path: str) -> Optional[QPixmap]:
        if path in self._thumbs:
            return self._thumbs[path]
        p = Path(path)
        if not p.is_file():
            return None
        pm = QPixmap(str(p))
        if pm.isNull():
            return None
        scaled = pm.scaledToHeight(self.VIDEO_H - 12, Qt.TransformationMode.SmoothTransformation)
        if len(self._thumbs) > 120:
            self._thumbs.clear()
        self._thumbs[path] = scaled
        return scaled

    def _hit_boundary(self, x: float, y: float) -> int:
        """Kiểm tra chuột có đang ở cạnh kéo dài/ngắn giữa clip i và clip i+1 không."""
        if not (self.VIDEO_TOP - 4 <= y <= self.VIDEO_TOP + self.VIDEO_H + 4):
            return -1
        best_i = -1
        best_d = self.HANDLE_HIT_PX + 1.0
        for i in range(len(self._clips) - 1):
            bx = self._sec_to_x(self._clips[i].end_sec)
            d = abs(x - bx)
            if d <= self.HANDLE_HIT_PX and d < best_d:
                best_d = d
                best_i = i
        return best_i

    def _hit_clip(self, x: float, y: float) -> int:
        if not (self.VIDEO_TOP <= y <= self.VIDEO_TOP + self.VIDEO_H):
            return -1
        for i, c in enumerate(self._clips):
            x0 = self._sec_to_x(c.start_sec)
            x1 = self._sec_to_x(c.end_sec)
            if x0 <= x <= x1:
                return i
        return -1

    # ---------------- Sự kiện chuột ----------------
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        x, y = pos.x(), pos.y()

        # 1. Kéo cạnh thẻ để tăng/giảm độ dài giống CapCut
        b_idx = self._hit_boundary(x, y)
        if b_idx >= 0:
            self._drag_mode = "boundary"
            self._drag_clip_idx = b_idx
            self._selected_idx = b_idx
            self.clipSelected.emit(b_idx)
            self.setCursor(Qt.CursorShape.SizeHorCursor)
            self.update()
            return

        # 2. Bấm vào thước thời gian hoặc dải âm thanh -> tua kim phát ngay
        if y <= self.RULER_H + 6 or y >= self.AUDIO_TOP - 4:
            self._drag_mode = "playhead"
            sec = self._x_to_sec(x)
            self._playhead_sec = sec
            self.playheadMoved.emit(sec)
            self.update()
            return

        # 3. Bấm vào thẻ ảnh -> chọn cảnh & di chuyển kim phát nhẹ nếu bấm giữ
        c_idx = self._hit_clip(x, y)
        if c_idx >= 0:
            self._selected_idx = c_idx
            self.clipSelected.emit(c_idx)
            self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        c_idx = self._hit_clip(pos.x(), pos.y())
        if c_idx >= 0:
            self._selected_idx = c_idx
            self.clipDoubleClicked.emit(c_idx)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        x, y = pos.x(), pos.y()

        if self._drag_mode == "playhead":
            sec = self._x_to_sec(x)
            self._playhead_sec = sec
            self.playheadMoved.emit(sec)
            self.update()
            return

        if self._drag_mode == "boundary" and 0 <= self._drag_clip_idx < len(self._clips) - 1:
            i = self._drag_clip_idx
            c = self._clips[i]
            nxt = self._clips[i + 1]
            raw_sec = self._x_to_sec(x)
            min_s = c.start_sec + 0.5
            max_s = nxt.end_sec - 0.5
            new_end = round(min(max_s, max(min_s, raw_sec)), 2)
            if new_end != c.end_sec:
                c.end_sec = new_end
                c.locked = True
                nxt.start_sec = new_end
                self.boundaryChanged.emit(i, new_end, False)
                self.update()
            return

        # Cập nhật con trỏ hover
        b_idx = self._hit_boundary(x, y)
        c_idx = self._hit_clip(x, y)
        if b_idx != self._hover_boundary_idx or c_idx != self._hover_clip_idx:
            self._hover_boundary_idx = b_idx
            self._hover_clip_idx = c_idx
            self.update()

        if b_idx >= 0:
            self.setCursor(Qt.CursorShape.SizeHorCursor)
            self.setToolTip("Kéo sang trái / phải để rút ngắn hoặc kéo dài thẻ ảnh này")
        elif y <= self.RULER_H + 4:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip("Bấm hoặc kéo để tua vị trí phát")
        elif c_idx >= 0:
            c = self._clips[c_idx]
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip(
                f"Cảnh #{c_idx + 1}: {c.image_name}\n"
                f"Bắt đầu: {_fmt_hms(c.start_sec, True)}  →  Kết thúc: {_fmt_hms(c.end_sec, True)}\n"
                f"Thời lượng: {_fmt_hms(c.duration_sec, True)}  (Bấm đúp để phát từ cảnh này)"
            )
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.setToolTip("")

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag_mode == "boundary" and 0 <= self._drag_clip_idx < len(self._clips) - 1:
            i = self._drag_clip_idx
            self.boundaryChanged.emit(i, self._clips[i].end_sec, True)
        self._drag_mode = None
        self._drag_clip_idx = -1
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            factor = 1.25 if delta > 0 else 0.8
            anchor = self._x_to_sec(event.position().x())
            self.zoomRequested.emit(factor, anchor)
            event.accept()
            return
        super().wheelEvent(event)

    # ---------------- Vẽ giao diện Timeline CapCut ----------------
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = self.rect()
        p.fillRect(rect, QColor("#0d1017"))

        # 1. Vẽ thước thời gian (HH:MM:SS)
        p.fillRect(QRectF(0, 0, rect.width(), self.RULER_H), QColor("#151a26"))
        p.setPen(QPen(QColor("#252f42"), 1))
        p.drawLine(0, self.RULER_H, rect.width(), self.RULER_H)

        self._draw_ruler(p, rect.width())

        # 2. Nền Track Video & Track Audio
        p.fillRect(QRectF(0, self.VIDEO_TOP - 2, rect.width(), self.VIDEO_H + 4), QColor("#111622"))
        p.fillRect(QRectF(0, self.AUDIO_TOP - 2, rect.width(), self.AUDIO_H + 4), QColor("#10171f"))

        # 3. Vẽ từng thẻ ảnh truyện ngang (giống clip video trên CapCut)
        vis_rect = event.rect()
        for i, c in enumerate(self._clips):
            x0 = self._sec_to_x(c.start_sec)
            x1 = self._sec_to_x(c.end_sec)
            if x1 < vis_rect.left() - 20 or x0 > vis_rect.right() + 20:
                continue
            self._draw_clip_card(p, i, c, x0, x1)

        # 4. Vẽ biểu tượng nút chuyển cảnh (✦) và tay nắm kéo giữa 2 thẻ
        for i in range(len(self._clips) - 1):
            bx = self._sec_to_x(self._clips[i].end_sec)
            if bx < vis_rect.left() - 20 or bx > vis_rect.right() + 20:
                continue
            is_active = (i == self._hover_boundary_idx) or (self._drag_mode == "boundary" and i == self._drag_clip_idx)
            if is_active:
                p.setPen(QPen(QColor("#38bdf8"), 3))
                p.drawLine(QPointF(bx, self.VIDEO_TOP), QPointF(bx, self.VIDEO_TOP + self.VIDEO_H))
                # Nhãn nổi hiển thị HH:MM:SS ngay cạnh con trỏ khi đang kéo
                tag_txt = f"{_fmt_hms(self._clips[i].end_sec, True)}  ({format_timestamp(self._clips[i].duration_sec, False)})"
                p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
                fm = p.fontMetrics()
                tw = fm.horizontalAdvance(tag_txt) + 14
                tx = max(6.0, min(rect.width() - tw - 6.0, bx - tw / 2.0))
                tag_rect = QRectF(tx, 3, tw, 22)
                p.setBrush(QColor("#0284c7"))
                p.setPen(QPen(QColor("#7dd3fc"), 1))
                p.drawRoundedRect(tag_rect, 5, 5)
                p.setPen(QColor("#ffffff"))
                p.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, tag_txt)
            else:
                # Viên thuốc chuyển cảnh nhỏ giữa 2 thẻ
                badge = QRectF(bx - 7, self.VIDEO_TOP + self.VIDEO_H / 2 - 7, 14, 14)
                p.setBrush(QColor("#1e293b"))
                p.setPen(QPen(QColor("#6366f1"), 1.2))
                p.drawRoundedRect(badge, 4, 4)
                p.setPen(QColor("#c7d2fe"))
                p.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
                p.drawText(badge, Qt.AlignmentFlag.AlignCenter, "↔")

        # 5. Vẽ dải Âm thanh giọng đọc phía dưới
        self._draw_audio_track(p, vis_rect)

        # 6. Vẽ Kim phát đỏ (Playhead)
        px = self._sec_to_x(self._playhead_sec)
        p.setPen(QPen(QColor("#f43f5e"), 2))
        p.drawLine(QPointF(px, 0), QPointF(px, self.TOTAL_H))
        head = QPolygonF([
            QPointF(px - 6, 0),
            QPointF(px + 6, 0),
            QPointF(px + 6, 9),
            QPointF(px, 16),
            QPointF(px - 6, 9),
        ])
        p.setBrush(QColor("#f43f5e"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(head)

    def _draw_ruler(self, p: QPainter, width: int) -> None:
        # Chọn khoảng chia mốc tự động đẹp theo mức zoom
        steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600]
        major_step = steps[-1]
        for s in steps:
            if s * self._px_per_sec >= 82:
                major_step = s
                break
        minor_step = major_step / 5.0 if major_step >= 5 else major_step / 2.0

        p.setFont(QFont("Segoe UI", 8))
        t = 0.0
        while t <= self._total_duration + major_step:
            x = self._sec_to_x(t)
            if x > width:
                break
            p.setPen(QPen(QColor("#475569"), 1))
            p.drawLine(QPointF(x, self.RULER_H - 10), QPointF(x, self.RULER_H))
            p.setPen(QColor("#94a3b8"))
            p.drawText(QRectF(x + 3, 2, 76, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, _fmt_hms(t, False))

            # Vạch phụ
            sub_t = t + minor_step
            p.setPen(QPen(QColor("#293448"), 1))
            while sub_t < t + major_step - 1e-4 and sub_t <= self._total_duration:
                sx = self._sec_to_x(sub_t)
                if sx <= width:
                    p.drawLine(QPointF(sx, self.RULER_H - 5), QPointF(sx, self.RULER_H))
                sub_t += minor_step
            t += major_step

    def _draw_clip_card(self, p: QPainter, idx: int, c: ClipSegment, x0: float, x1: float) -> None:
        w = max(6.0, x1 - x0 - 2.0)
        card = QRectF(x0 + 1.0, self.VIDEO_TOP + 2, w, self.VIDEO_H - 4)
        is_sel = idx == self._selected_idx
        is_hov = idx == self._hover_clip_idx

        path = QPainterPath()
        path.addRoundedRect(card, 7, 7)

        if is_sel:
            fill = QColor("#243154")
            border = QColor("#60a5fa")
            bw = 2.2
        elif is_hov:
            fill = QColor("#1d263b")
            border = QColor("#475569")
            bw = 1.4
        else:
            fill = QColor("#171f31") if idx % 2 == 0 else QColor("#1a2236")
            border = QColor("#2c3852")
            bw = 1.1

        p.save()
        p.setClipPath(path)
        p.fillPath(path, QBrush(fill))

        # Thanh màu độ tin cậy ở viền trên thẻ
        if c.confidence >= 0.70:
            bar_col = QColor("#22c55e")
        elif c.confidence >= 0.45:
            bar_col = QColor("#eab308")
        elif c.confidence > 0:
            bar_col = QColor("#f97316")
        else:
            bar_col = QColor("#6366f1")
        p.fillRect(QRectF(card.left(), card.top(), card.width(), 4), bar_col)

        # Thumbnail trang truyện nếu thẻ đủ rộng
        text_left = card.left() + 6
        if w >= 56:
            pm = self._get_thumb(c.image_path)
            if pm is not None:
                th_h = int(card.height() - 10)
                th_w = min(int(w * 0.42), int(pm.width() * (th_h / max(1, pm.height()))))
                if th_w >= 24:
                    target_r = QRectF(card.left() + 5, card.top() + 7, th_w, th_h)
                    p.drawPixmap(target_r, pm, QRectF(pm.rect()))
                    text_left = target_r.right() + 7

        # Tiêu đề thẻ (#1 1.png) + Thời lượng HH:MM:SS + đoạn truyện khớp
        avail_w = card.right() - text_left - 6
        if avail_w >= 22:
            p.setPen(QColor("#f8fafc"))
            p.setFont(QFont("Segoe UI", 8.5, QFont.Weight.Bold))
            title = f"#{idx + 1} {c.image_name}"
            fm = p.fontMetrics()
            p.drawText(
                QRectF(text_left, card.top() + 8, avail_w, 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                fm.elidedText(title, Qt.TextElideMode.ElideRight, int(avail_w)),
            )

            p.setPen(QColor("#93c5fd"))
            p.setFont(QFont("Segoe UI", 8))
            dur_str = f"⏱ {_fmt_hms(c.duration_sec, False)}  ({_fmt_hms(c.start_sec, False)}→{_fmt_hms(c.end_sec, False)})"
            fm2 = p.fontMetrics()
            p.drawText(
                QRectF(text_left, card.top() + 27, avail_w, 17),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                fm2.elidedText(dur_str, Qt.TextElideMode.ElideRight, int(avail_w)),
            )

            if avail_w >= 60 and (c.matched_text or c.ocr_text):
                p.setPen(QColor("#94a3b8"))
                p.setFont(QFont("Segoe UI", 7.8))
                snippet = (c.matched_text or c.ocr_text).replace("\n", " ")
                p.drawText(
                    QRectF(text_left, card.top() + 46, avail_w, 34),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                    snippet[:110],
                )

        # Tay nắm kéo sáng nhẹ ở cạnh phải của thẻ đang chọn
        if is_sel and idx < len(self._clips) - 1 and w >= 20:
            grip = QRectF(card.right() - 6, card.top() + 18, 4, card.height() - 36)
            p.fillRect(grip, QColor("#38bdf8"))

        p.restore()
        p.setPen(QPen(border, bw))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    def _draw_audio_track(self, p: QPainter, vis_rect) -> None:
        if self._total_duration <= 0:
            return
        x0 = self._sec_to_x(0.0)
        x1 = self._sec_to_x(self._total_duration)
        bar = QRectF(x0, self.AUDIO_TOP + 2, max(20.0, x1 - x0), self.AUDIO_H - 4)
        p.setBrush(QColor("#0f2933"))
        p.setPen(QPen(QColor("#0ea5e9"), 1.1))
        p.drawRoundedRect(bar, 6, 6)

        # Vẽ sóng âm trang trí theo chu kỳ mượt trong vùng nhìn thấy
        left_x = max(bar.left() + 4, float(vis_rect.left()))
        right_x = min(bar.right() - 4, float(vis_rect.right()))
        mid_y = bar.center().y()
        p.setPen(QPen(QColor("#38bdf8"), 1))
        sx = int(left_x // 4) * 4
        while sx < right_x:
            amp = 3.0 + 7.5 * abs(math.sin(sx * 0.13) * math.cos(sx * 0.047))
            p.drawLine(QPointF(sx, mid_y - amp), QPointF(sx, mid_y + amp))
            sx += 4

        lbl = f"🎙 Giọng đọc: {self._audio_label or 'Âm thanh'}  ({_fmt_hms(self._total_duration, False)})"
        p.setPen(QColor("#e0f2fe"))
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.drawText(QRectF(max(bar.left() + 8, vis_rect.left() + 8), bar.top(), 420, bar.height()), Qt.AlignmentFlag.AlignVCenter, lbl)


class CapCutTimelineWidget(QWidget):
    """Khung chứa Timeline ngang kiểu CapCut có thanh Zoom, Cuộn ngang, Kéo cạnh chỉnh độ dài & Kim phát."""

    clipSelected = Signal(int)
    clipDoubleClicked = Signal(int)
    playheadMoved = Signal(float)
    boundaryChanged = Signal(int, float, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)

        # Thanh công cụ Zoom & Điều khiển Timeline
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.lbl_info = QLabel("🎞 DÒNG THỜI GIAN NGANG (Kéo cạnh giữa 2 thẻ để chỉnh độ dài • Ctrl+Cuộn để thu phóng)")
        self.lbl_info.setStyleSheet("font-weight: 700; color: #93c5fd;")
        bar.addWidget(self.lbl_info)
        bar.addStretch(1)

        btn_fit = QPushButton("⤢ Vừa khung")
        btn_fit.setToolTip("Thu phóng để nhìn trọn toàn bộ video")
        btn_fit.clicked.connect(self.fit_to_view)

        btn_zout = QPushButton("−")
        btn_zout.setFixedWidth(30)
        btn_zout.setToolTip("Thu nhỏ dòng thời gian")
        btn_zout.clicked.connect(lambda: self._step_zoom(0.75))

        self.sld_zoom = QSlider(Qt.Orientation.Horizontal)
        self.sld_zoom.setRange(1, 100)
        self.sld_zoom.setValue(38)
        self.sld_zoom.setFixedWidth(120)
        self.sld_zoom.valueChanged.connect(self._on_zoom_slider)

        btn_zin = QPushButton("+")
        btn_zin.setFixedWidth(30)
        btn_zin.setToolTip("Phóng to dòng thời gian")
        btn_zin.clicked.connect(lambda: self._step_zoom(1.35))

        bar.addWidget(btn_fit)
        bar.addWidget(btn_zout)
        bar.addWidget(self.sld_zoom)
        bar.addWidget(btn_zin)
        lay.addLayout(bar)

        # Vùng cuộn ngang chứa Canvas Timeline
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(False)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.scroll.setFixedHeight(_TimelineCanvas.TOTAL_H + 20)
        self.scroll.setStyleSheet("QScrollArea { border: 1px solid #242c3d; border-radius: 8px; background: #0d1017; }")

        self.canvas = _TimelineCanvas(self)
        self.canvas.clipSelected.connect(self.clipSelected)
        self.canvas.clipDoubleClicked.connect(self.clipDoubleClicked)
        self.canvas.playheadMoved.connect(self.playheadMoved)
        self.canvas.boundaryChanged.connect(self.boundaryChanged)
        self.canvas.zoomRequested.connect(self._on_wheel_zoom)
        self.scroll.setWidget(self.canvas)
        lay.addWidget(self.scroll)

        self._total_duration = 0.0

    def set_data(self, clips: list[ClipSegment], total_duration: float, audio_label: str = "") -> None:
        first_load = self._total_duration <= 0 and total_duration > 0
        self._total_duration = max(total_duration, clips[-1].end_sec if clips else 10.0)
        self.canvas.set_data(clips, self._total_duration, audio_label)
        self.lbl_info.setText(
            f"🎞 DÒNG THỜI GIAN NGANG ({len(clips)} cảnh | Tổng: {_fmt_hms(self._total_duration, False)}) — Kéo cạnh giữa 2 thẻ để chỉnh độ dài"
        )
        if first_load:
            # Mặc định zoom vừa mắt để mỗi thẻ hiện rõ ảnh thu nhỏ và dễ kéo cạnh ngay lập tức
            avg_clip = self._total_duration / max(1, len(clips))
            ideal_pps = max(1.6, min(14.0, 145.0 / max(8.0, avg_clip)))
            self._apply_pps(ideal_pps)

    def set_selected_index(self, idx: int, ensure_visible: bool = False) -> None:
        self.canvas.set_selected_index(idx)
        if ensure_visible and 0 <= idx < len(self.canvas._clips):
            cx = int(self.canvas._sec_to_x(self.canvas._clips[idx].start_sec))
            self.scroll.ensureVisible(cx, 60, 120, 20)

    def set_playhead(self, sec: float, follow: bool = False) -> None:
        self.canvas.set_playhead(sec)
        if follow:
            px = int(self.canvas.playhead_x())
            hbar = self.scroll.horizontalScrollBar()
            vp_w = self.scroll.viewport().width()
            if px < hbar.value() + 20 or px > hbar.value() + vp_w - 40:
                hbar.setValue(max(0, px - vp_w // 4))

    def refresh(self) -> None:
        self.canvas.update()

    def fit_to_view(self) -> None:
        if self._total_duration <= 0:
            return
        vp_w = max(500, self.scroll.viewport().width() - 60)
        pps = max(0.3, min(60.0, vp_w / self._total_duration))
        self._apply_pps(pps)

    def _slider_to_pps(self, val: int) -> float:
        # Thang log mượt từ 0.3 px/s (nhìn trọn 1 giờ) tới 80 px/s (chỉnh từng 0.1 giây)
        t = (val - 1) / 99.0
        return 0.3 * ((80.0 / 0.3) ** t)

    def _pps_to_slider(self, pps: float) -> int:
        pps = max(0.3, min(80.0, pps))
        t = math.log(pps / 0.3) / math.log(80.0 / 0.3)
        return int(round(1 + t * 99))

    def _apply_pps(self, pps: float) -> None:
        self.canvas.set_px_per_sec(pps)
        self.sld_zoom.blockSignals(True)
        self.sld_zoom.setValue(self._pps_to_slider(pps))
        self.sld_zoom.blockSignals(False)

    def _on_zoom_slider(self, val: int) -> None:
        self.canvas.set_px_per_sec(self._slider_to_pps(val))

    def _step_zoom(self, factor: float) -> None:
        self._apply_pps(self.canvas.px_per_sec() * factor)

    def _on_wheel_zoom(self, factor: float, anchor_sec: float) -> None:
        old_x = self.canvas._sec_to_x(anchor_sec)
        hbar = self.scroll.horizontalScrollBar()
        rel_vp = old_x - hbar.value()
        self._apply_pps(self.canvas.px_per_sec() * factor)
        new_x = self.canvas._sec_to_x(anchor_sec)
        hbar.setValue(max(0, int(new_x - rel_vp)))
