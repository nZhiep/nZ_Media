"""Khung xem hình: hiện khung hình/video trực tiếp, các vùng che (kéo để di chuyển & kéo 4 cạnh/góc để đổi cỡ),
hiển thị các vùng chọn cố định (scan_zones), chế độ xem trước đã che tức thì, và phụ đề Việt."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import (QGraphicsItem, QGraphicsPathItem, QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsScene,
                               QGraphicsView)

from ..project import Cover


def _sample_border_qcolor(pm: QPixmap, x: int, y: int, w: int, h: int) -> QColor:
    """Lấy màu trung bình viền ngoài vùng che bằng thuần Qt (không cần PIL)."""
    img = pm.toImage()
    W, H = img.width(), img.height()
    if W <= 0 or H <= 0:
        return QColor("#181c25")
    rs, gs, bs = [], [], []
    step_x = max(1, w // 12)
    step_y = max(1, h // 8)
    for xx in range(max(0, x - 3), min(W, x + w + 3), step_x):
        for yy in (max(0, y - 3), min(H - 1, y + h + 2)):
            c = img.pixelColor(xx, yy)
            rs.append(c.red()); gs.append(c.green()); bs.append(c.blue())
    for yy in range(max(0, y), min(H, y + h), step_y):
        for xx in (max(0, x - 3), min(W - 1, x + w + 2)):
            c = img.pixelColor(xx, yy)
            rs.append(c.red()); gs.append(c.green()); bs.append(c.blue())
    if not rs:
        return QColor("#181c25")
    rs.sort(); gs.sort(); bs.sort()
    mid = len(rs) // 2
    return QColor(rs[mid], gs[mid], bs[mid])


def _qt_inpaint_patch(pm: QPixmap, x: int, y: int, w: int, h: int, pad: int = 12) -> QPixmap:
    """Mô phỏng nhanh Push-Pull inpaint bằng thuần Qt (mất <2ms) để xem trước vết xoá ngay trên khung dừng."""
    W, H = pm.width(), pm.height()
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(W, x + w + pad), min(H, y + h + pad)
    rw, rh = max(4, x1 - x0), max(4, y1 - y0)
    ix, iy = x - x0, y - y0
    # Cắt vùng kèm vành đai nền ngoài, xoá trong suốt phần chữ bên trong rồi nội suy nhiều tầng từ viền vào
    base = QImage(rw, rh, QImage.Format.Format_ARGB32_Premultiplied)
    base.fill(Qt.GlobalColor.transparent)
    p = QPainter(base)
    p.drawPixmap(0, 0, pm, x0, y0, rw, rh)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    p.fillRect(ix, iy, w, h, Qt.GlobalColor.transparent)
    p.end()

    # Tháp thu nhỏ rồi phóng ngược (tương tự Push-Pull, dùng premultiplied alpha để đẩy màu viền vào lỗ trống)
    cur = base
    for _ in range(5):
        nw, nh = max(1, cur.width() // 2), max(1, cur.height() // 2)
        nxt = cur.scaled(nw, nh, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        # Bù alpha cho các điểm đã nhận được màu viền
        cur = nxt
        if nw <= 4 and nh <= 4:
            break
    # Phóng ngược nhiều bước để mượt
    filled = cur.scaled(rw, rh, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    # Khử độ trong suốt bằng nền màu viền trung vị để không bị tối biên
    bg_col = _sample_border_qcolor(pm, x, y, w, h)
    out = QPixmap(w, h)
    out.fill(bg_col)
    p2 = QPainter(out)
    p2.drawImage(0, 0, filled, ix, iy, w, h)
    p2.end()
    return out


def _qt_blur_patch(pm: QPixmap, x: int, y: int, w: int, h: int) -> QPixmap:
    """Làm mờ nhanh vùng `(x, y, w, h)` bằng thuần Qt."""
    sub = pm.copy(x, y, w, h)
    sw, sh = max(2, w // 9), max(2, h // 9)
    small = sub.scaled(sw, sh, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return small.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)


def _eff_span(c: Cover, cover_pad: tuple[float, float]) -> tuple[float, float]:
    pb, pa = cover_pad
    if c.always or c.nopad or c.mode == "logo" or (pb <= 0.0 and pa <= 0.0):
        return float(c.start), float(c.end)
    return max(0.0, float(c.start) - pb), (float(c.end) if c.end >= 1e8 else float(c.end) + pa)


def apply_erased_preview(pm: QPixmap, covers: list[Cover], t: float,
                         cover_pad: tuple[float, float] = (0.0, 0.0)) -> QPixmap:
    """Vẽ bản xem trước đã xoá/che chữ lên ảnh tĩnh `pm` tại thời điểm `t` (thuần PySide6)."""
    active = [c for c in covers if (lambda s, e: s <= t <= e)(*_eff_span(c, cover_pad))]
    if not active or pm.isNull():
        return pm
    out = QPixmap(pm)
    W, H = out.width(), out.height()
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    for c in active:
        x = max(0, min(W - 2, int(c.x)))
        y = max(0, min(H - 2, int(c.y)))
        w = max(2, min(int(c.w), W - x))
        h = max(2, min(int(c.h), H - y))
        if c.mode == "logo":
            from .. import logo as _logo
            lp = _logo.resolve_logo()
            if lp is not None:
                lpm = QPixmap(str(lp))
                if not lpm.isNull():
                    side = max(2, min(w, h))
                    lpm = lpm.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                    p.drawPixmap(int(x + (w - lpm.width()) / 2), int(y + (h - lpm.height()) / 2), lpm)
                    continue
        if c.mode == "solid":
            col = QColor(c.color) if (c.color and QColor(c.color).isValid()) else _sample_border_qcolor(pm, x, y, w, h)
            p.fillRect(x, y, w, h, col)
        elif c.mode == "blur":
            p.drawPixmap(x, y, _qt_blur_patch(pm, x, y, w, h))
        else:  # erase | delogo
            p.drawPixmap(x, y, _qt_inpaint_patch(pm, x, y, w, h))
    p.end()
    return out


class _CoverItem(QGraphicsRectItem):
    """Hộp vùng che: kéo thân để dời vị trí, kéo 4 cạnh/góc (khi đang chọn) để thay đổi kích thước."""

    HANDLE_SZ = 9.0

    def __init__(self, cover: Cover, active: bool, selected: bool, on_moved, on_resized=None,
                 preview_erased: bool = False, scene_bounds: tuple[int, int] = (0, 0), playing: bool = False):
        super().__init__(0, 0, cover.w, cover.h)
        self.cover_id = cover.id
        self._cover = cover
        self._active = active
        self._selected = selected
        self._preview_erased = preview_erased
        self._on_moved = on_moved
        self._on_resized = on_resized
        self._bounds = scene_bounds
        self._ready = False
        self._resizing = ""
        self._r_orig_pos = QPointF()
        self._r_orig_rect = QRectF()
        self._r_press_scene = QPointF()

        self.setPos(cover.x, cover.y)
        self.setAcceptHoverEvents(True)
        if preview_erased:
            if active:
                if cover.mode == "logo":
                    self.setPen(Qt.PenStyle.NoPen)
                    self.setBrush(Qt.BrushStyle.NoBrush)
                    self._add_logo_preview(cover, True)
                else:
                    col = QColor(cover.color) if (cover.color and QColor(cover.color).isValid()) else QColor("#181c25")
                    alpha = 255 if cover.mode == "solid" else 235
                    self.setPen(QPen(QColor(255, 255, 255, 45), 1, Qt.PenStyle.DotLine) if selected else Qt.PenStyle.NoPen)
                    self.setBrush(QBrush(QColor(col.red(), col.green(), col.blue(), alpha)))
            else:
                self.setPen(Qt.PenStyle.NoPen)
                self.setBrush(Qt.BrushStyle.NoBrush)
        else:
            if playing and active:
                pen = QPen(QColor("#ffffff") if selected else QColor("#b91c1c"), 2.2 if selected else 1.5)
                self.setPen(pen)
                if cover.mode == "logo":
                    self.setBrush(QBrush(QColor(0, 0, 0, 0)))
                    self._add_logo_preview(cover, True)
                else:
                    # Khi phát chạm đúng đoạn che: tô đỏ đậm không trong suốt để thấy rõ vùng bị che hoàn toàn
                    self.setBrush(QBrush(QColor(220, 38, 38, 255)))
            else:
                col = QColor("#ff4d4d") if active else QColor("#8a8f9c")
                pen = QPen(QColor("#ffffff") if selected else col, 2.2 if selected else (1.6 if active else 1.2))
                if not active:
                    pen.setStyle(Qt.PenStyle.DashLine)
                self.setPen(pen)
                # Khi đứng yên hoặc ngoài đoạn che: chỉ hiện khung viền (nền trong suốt hoàn toàn)
                self.setBrush(QBrush(QColor(0, 0, 0, 0)))
                if cover.mode == "logo":
                    self._add_logo_preview(cover, active)
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                      | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setToolTip(f"Vùng che #{cover.id} ({cover.mode}) — kéo để dời, kéo cạnh/góc để đổi cỡ")
        self._ready = True

    def _add_logo_preview(self, cover: Cover, active: bool) -> None:
        """Vùng kiểu `logo`: vẽ thử logo kênh vừa khung (đúng như sẽ dán khi dựng)."""
        from .. import logo as _logo
        lp = _logo.resolve_logo()
        if lp is None:
            return
        pm = QPixmap(str(lp))
        if pm.isNull():
            return
        side = max(2, min(cover.w, cover.h))
        pm = pm.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        item = QGraphicsPixmapItem(pm, self)
        item.setPos((cover.w - pm.width()) / 2, (cover.h - pm.height()) / 2)
        item.setOpacity(1.0 if (active and self._preview_erased) else (0.95 if active else 0.35))
        item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        super().paint(painter, option, widget)
        if self._selected and not self._preview_erased:
            r = self.rect()
            s = max(4.0, min(8.0, min(r.width(), r.height()) * 0.25))
            painter.setBrush(QColor("#ffffff"))
            painter.setPen(QPen(QColor("#ef4444"), 1.0))
            for cx, cy in ((r.left(), r.top()), (r.right(), r.top()), (r.left(), r.bottom()), (r.right(), r.bottom())):
                painter.drawRect(QRectF(cx - s / 2, cy - s / 2, s, s))

    def _edge_at(self, pt: QPointF) -> str:
        r = self.rect()
        m = min(self.HANDLE_SZ, max(4.0, min(r.width(), r.height()) * 0.28))
        left = abs(pt.x() - r.left()) <= m
        right = abs(pt.x() - r.right()) <= m
        top = abs(pt.y() - r.top()) <= m
        bot = abs(pt.y() - r.bottom()) <= m
        if top and left:
            return "tl"
        if top and right:
            return "tr"
        if bot and left:
            return "bl"
        if bot and right:
            return "br"
        if left:
            return "l"
        if right:
            return "r"
        if top:
            return "t"
        if bot:
            return "b"
        return ""

    def hoverMoveEvent(self, e) -> None:
        if self._on_resized and not self._preview_erased:
            edge = self._edge_at(e.pos())
            cur_map = {
                "tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
                "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
                "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
                "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
            }
            self.setCursor(cur_map.get(edge, Qt.CursorShape.SizeAllCursor))
        super().hoverMoveEvent(e)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self._on_resized and not self._preview_erased:
            edge = self._edge_at(e.pos())
            if edge:
                self._resizing = edge
                self._r_orig_pos = self.pos()
                self._r_orig_rect = QRectF(self.rect())
                self._r_press_scene = e.scenePos()
                e.accept()
                return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self._resizing:
            d = e.scenePos() - self._r_press_scene
            x = self._r_orig_pos.x()
            y = self._r_orig_pos.y()
            w = self._r_orig_rect.width()
            h = self._r_orig_rect.height()
            W, H = self._bounds
            if "l" in self._resizing:
                nx = max(0.0, min(x + w - 8.0, x + d.x()))
                w = w + (x - nx)
                x = nx
            if "r" in self._resizing:
                w = max(8.0, min((W - x) if W else 1e6, w + d.x()))
            if "t" in self._resizing:
                ny = max(0.0, min(y + h - 8.0, y + d.y()))
                h = h + (y - ny)
                y = ny
            if "b" in self._resizing:
                h = max(8.0, min((H - y) if H else 1e6, h + d.y()))
            self._ready = False
            self.setPos(x, y)
            self.setRect(0, 0, w, h)
            self._ready = True
            self._on_resized(self.cover_id, int(round(x)), int(round(y)), int(round(w)), int(round(h)))
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if self._resizing:
            self._resizing = ""
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged and self._ready and not self._resizing:
            p: QPointF = value
            self._on_moved(self.cover_id, int(p.x()), int(p.y()))
        return super().itemChange(change, value)


class _ZoneGuideItem(QGraphicsRectItem):
    """Khung đánh dấu vùng chọn cố định (scan_zone): viền nét đứt màu xanh lam kèm nhãn để dễ nhận diện."""

    def __init__(self, zone: dict):
        super().__init__(0, 0, max(2, int(zone["w"])), max(2, int(zone["h"])))
        self.setPos(int(zone["x"]), int(zone["y"]))
        self._label = f"Vùng #{zone.get('id', '?')}" + (" · ∞" if zone.get("always") else "")
        pen = QPen(QColor("#38bdf8"), 2.0, Qt.PenStyle.DashLine)
        self.setPen(pen)
        self.setBrush(QBrush(QColor(56, 189, 248, 28)))
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        super().paint(painter, option, widget)
        f = QFont("Segoe UI", 9)
        f.setBold(True)
        painter.setFont(f)
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(self._label) + 10
        th = fm.height() + 4
        tag = QRectF(0, -th - 2 if self.pos().y() > th + 4 else 2, tw, th)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(14, 116, 144, 215))
        painter.drawRoundedRect(tag, 3, 3)
        painter.setPen(QColor("#f0f9ff"))
        painter.drawText(tag, Qt.AlignmentFlag.AlignCenter, self._label)


class _SubItem(QGraphicsPathItem):
    """Khối phụ đề Việt xem trước: chữ trắng viền đen, các dòng căn giữa quanh gốc (0, 0) của item; kéo để đặt vị trí."""

    def __init__(self, lines: list[str], font: QFont, outline: float, on_moved):
        super().__init__()
        self._lines = list(lines)
        self._font = QFont(font)
        self._on_moved = on_moved
        self._ready = False
        fm = QFontMetricsF(font)
        lh = fm.lineSpacing()
        path = QPainterPath()
        total = lh * len(lines)
        for i, line in enumerate(lines):
            w = fm.horizontalAdvance(line)
            path.addText(-w / 2.0, -total / 2.0 + i * lh + fm.ascent(), font, line)
        self.setPath(path)
        self.block_h = total
        self.setBrush(QBrush(QColor("white")))
        self.setPen(QPen(QColor("black"), outline))
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                      | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setToolTip("Phụ đề Việt — kéo để đặt vị trí (chuyển sang chế độ tự chỉnh)")
        self._ready = True

    def text(self) -> str:
        return "\n".join(self._lines)

    def font(self) -> QFont:
        return self._font

    def place(self, x: float, y: float) -> None:
        """Đặt vị trí từ code (KHÔNG báo như người dùng vừa kéo)."""
        self._ready = False
        self.setPos(x, y)
        self._ready = True

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged and self._ready:
            p: QPointF = value
            self._on_moved(p.x(), p.y())
        return super().itemChange(change, value)


class FrameView(QGraphicsView):
    rect_drawn = Signal(int, int, int, int)       # x, y, w, h (pixel ảnh gốc)
    cover_moved = Signal(int, int, int)           # id, x, y
    cover_resized = Signal(int, int, int, int, int)  # id, x, y, w, h
    cover_clicked = Signal(int)
    sub_moved = Signal(float, float)              # tâm khối phụ đề: x, y (tỉ lệ khung 0..1) khi người dùng kéo

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setBackgroundBrush(QColor("#0b0d12"))
        self.setMinimumSize(420, 260)
        self._pix = None
        self._size = (0, 0)
        self._rubber: QGraphicsRectItem | None = None
        self._origin: QPointF | None = None
        self.sub_pct = 4.6              # cỡ chữ phụ đề xem trước (% chiều cao), cùng ô "Cỡ chữ" khi dựng
        self.sub_font = "Arial"
        self.sub_placement = None       # `sublayout.SubPlacement`: nơi đặt phụ đề (cùng công thức với bản xuất)
        self.preview_erased = False     # True: ẩn khung vẽ, hiển thị mô phỏng kết quả đã xoá/che chữ
        self.cover_pad: tuple[float, float] = (0.0, 0.0)
        self.scan_zones: list[dict] = []
        self._items: list = []          # ảnh nền + chữ báo (do show_frame tạo)
        self._overlay: list = []        # vùng che + vùng quét + phụ đề (dựng lại khi phát video)
        self._focused_cover_id: int | None = None
        self._dragging_cover: bool = False
        self._live_key = None
        self._is_live = False
        # Lớp video phát trực tiếp: nằm trên ảnh nền, dưới vùng che/phụ đề; chỉ hiện khi đang phát
        self.video_item = QGraphicsVideoItem()
        self.video_item.setZValue(1)
        self.video_item.setAspectRatioMode(Qt.AspectRatioMode.IgnoreAspectRatio)
        self.video_item.setVisible(False)
        self._scene.addItem(self.video_item)
        self.setRenderHint(self.renderHints().__class__.Antialiasing, False)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)

    def set_preview_erased(self, on: bool) -> None:
        if bool(on) != self.preview_erased:
            self.preview_erased = bool(on)
            self._live_key = None

    def set_scan_zones(self, zones: list[dict]) -> None:
        self.scan_zones = list(zones or [])
        self._live_key = None

    def set_cover_pad(self, before: float, after: float) -> None:
        val = (max(0.0, float(before)), max(0.0, float(after)))
        if val != self.cover_pad:
            self.cover_pad = val
            self._live_key = None

    def _cover_eff_span(self, c: Cover) -> tuple[float, float]:
        return _eff_span(c, self.cover_pad)

    # ---- hiển thị ----
    def _drop(self, items: list) -> None:
        for it in items:
            if it.scene() is self._scene:
                self._scene.removeItem(it)
        items.clear()

    def _cover_z(self, cover_id: int, active: bool, selected: bool, focused_id: int | None) -> float:
        """Xếp tầng Z để miếng che đang ưu tiên điều chỉnh luôn nổi lên trên cùng, không bị miếng trùng đè mất."""
        if focused_id is not None and cover_id == focused_id:
            return 2.6
        if selected:
            return 2.3
        return 2.1 if active else 2.0

    def _apply_cover_focus_in_place(self, cid: int) -> None:
        """Đổi miếng ưu tiên ngay trên scene hiện tại (không xoá/dựng lại item để không làm đứt thao tác kéo chuột)."""
        self._focused_cover_id = cid
        for it in self._overlay:
            if not isinstance(it, _CoverItem):
                continue
            is_focus = (it.cover_id == cid)
            it._selected = is_focus
            if not it._preview_erased:
                if self._is_live and it._active:
                    it.setPen(QPen(QColor("#ffffff") if is_focus else QColor("#b91c1c"), 2.2 if is_focus else 1.5))
                else:
                    col = QColor("#ff4d4d") if it._active else QColor("#8a8f9c")
                    pen = QPen(QColor("#ffffff") if is_focus else col, 2.2 if is_focus else (1.6 if it._active else 1.2))
                    if not it._active:
                        pen.setStyle(Qt.PenStyle.DashLine)
                    it.setPen(pen)
            it.setZValue(self._cover_z(it.cover_id, it._active, is_focus, cid))
            it.update()

    def _focused_cover_item(self) -> _CoverItem | None:
        if self._focused_cover_id is None:
            return None
        for it in self._overlay:
            if isinstance(it, _CoverItem) and it.cover_id == self._focused_cover_id:
                return it
        return None

    def _build_overlay(self, covers: list[Cover], t: float, subtitle: str, selected_id: int | None,
                       still_applied: bool = False, selected_ids: set[int] | list[int] | None = None) -> None:
        """Vùng che + vùng quét cố định + phụ đề Việt tại thời điểm t, đè lên ảnh/video."""
        self._drop(self._overlay)
        h = self._size[1]
        sel_set: set[int] = set(selected_ids) if selected_ids is not None else set()
        if selected_id is not None:
            sel_set.add(selected_id)
        focused_id = selected_id if (selected_id is not None and len(sel_set) <= 1) else None
        self._focused_cover_id = focused_id
        if not self.preview_erased:
            for z in self.scan_zones:
                zi = _ZoneGuideItem(z)
                zi.setZValue(1.8)
                self._scene.addItem(zi)
                self._overlay.append(zi)
        if not (self.preview_erased and still_applied):
            for c in covers:
                cs, ce = self._cover_eff_span(c)
                active = cs <= t <= ce
                if self.preview_erased and not active:
                    continue
                is_sel = c.id in sel_set
                it = _CoverItem(
                    c, active, is_sel,
                    lambda i, x, y: self.cover_moved.emit(i, x, y),
                    lambda i, x, y, w, h_: self.cover_resized.emit(i, x, y, w, h_),
                    preview_erased=self.preview_erased,
                    scene_bounds=self._size,
                    playing=self._is_live,
                )
                it.setZValue(self._cover_z(c.id, active, is_sel, focused_id))
                self._scene.addItem(it)
                self._overlay.append(it)
        if subtitle and h:
            f = QFont(self.sub_font or "Arial")
            px = max(8, int(h * self.sub_pct / 100))
            f.setPixelSize(px)
            f.setBold(True)
            item = _SubItem(subtitle.split("\n"), f, max(1.0, h / 220.0), self._on_sub_item_moved)
            pl = self.sub_placement
            W = self._size[0]
            if pl is not None:
                cy = pl.cy * h - (item.block_h / 2.0 if pl.anchor == "bottom" else 0.0)
                item.place(pl.cx * W, cy)
            else:
                item.place(W / 2.0, h * 0.95 - item.block_h / 2.0)
            item.setZValue(3)
            self._scene.addItem(item)
            self._overlay.append(item)

    def _on_sub_item_moved(self, x: float, y: float) -> None:
        W, h = self._size
        if W and h:
            self.sub_moved.emit(max(0.0, min(1.0, x / W)), max(0.0, min(1.0, y / h)))

    def set_sub_placement(self, pl) -> None:
        """Vị trí phụ đề xem trước (đổi thì lớp phủ được dựng lại ở lần cập nhật kế tiếp)."""
        if pl != self.sub_placement:
            self.sub_placement = pl
            self._live_key = None

    def show_frame(self, path: str | None, covers: list[Cover], t: float, subtitle: str = "",
                   selected_id: int | None = None, selected_ids: set[int] | list[int] | None = None) -> None:
        self._drop(self._items)
        self._drop(self._overlay)
        self._rubber = None
        self._live_key = None
        self._is_live = False
        pm = QPixmap(path) if path else QPixmap()
        if pm.isNull():
            self._items.append(self._scene.addText("Chưa có khung hình — mở video"))
            self._items[-1].setDefaultTextColor(QColor("#6b7385"))
            self._size = (0, 0)
            self.set_live(False)
            return
        self._size = (pm.width(), pm.height())
        still_applied = False
        if self.preview_erased and covers:
            pm = apply_erased_preview(pm, covers, t, cover_pad=self.cover_pad)
            still_applied = True
        pix = self._scene.addPixmap(pm)
        pix.setZValue(0)
        self._items.append(pix)
        self._scene.setSceneRect(QRectF(0, 0, pm.width(), pm.height()))
        self.video_item.setPos(0, 0)
        self.video_item.setSize(QSizeF(pm.width(), pm.height()))
        self._build_overlay(covers, t, subtitle, selected_id, still_applied=still_applied, selected_ids=selected_ids)
        self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def set_sub_style(self, pct: float, font: str) -> None:
        """Cỡ chữ + phông của phụ đề xem trước; đổi thì lớp phủ được dựng lại ở lần cập nhật kế tiếp."""
        font = (font or "Arial").strip() or "Arial"
        if abs(pct - self.sub_pct) > 1e-6 or font != self.sub_font:
            self.sub_pct, self.sub_font = pct, font
            self._live_key = None

    # ---- phát video trực tiếp ----
    def set_live(self, on: bool) -> None:
        """Bật/tắt lớp video đang phát (ảnh tĩnh nằm dưới, hiện lại khi dừng)."""
        val = bool(on)
        if val != self._is_live:
            self._is_live = val
            self._live_key = None
        self.video_item.setVisible(val and self._size[0] > 0)

    def update_live(self, covers: list[Cover], t: float, subtitle: str, selected_id: int | None = None,
                    selected_ids: set[int] | list[int] | None = None) -> None:
        """Khi đang phát: cập nhật vùng che/phụ đề theo thời gian, chỉ dựng lại khi có gì thay đổi."""
        sel_key = tuple(sorted(set(selected_ids) | ({selected_id} if selected_id is not None else set()))) if selected_ids is not None else (
            (selected_id,) if selected_id is not None else ()
        )
        key = (
            tuple((c.id, (lambda s, e: s <= t <= e)(*self._cover_eff_span(c)), c.x, c.y, c.w, c.h, c.mode, c.color, c.nopad, c.always) for c in covers),
            subtitle, sel_key, self.sub_placement, self.sub_pct, self.sub_font, self.preview_erased,
            self._is_live, len(self.scan_zones), self.cover_pad,
        )
        if key != self._live_key:
            self._live_key = key
            self._build_overlay(covers, t, subtitle, selected_id, still_applied=False, selected_ids=selected_ids)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._size[0]:
            self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    # ---- vẽ vùng mới / chọn vùng ----
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._size[0]:
            pt = e.position().toPoint()
            scene_pt = self.mapToScene(pt)
            item = self.itemAt(pt)
            focused = self._focused_cover_item()
            if focused is not None and not self.preview_erased and not isinstance(item, _SubItem):
                if focused.rect().contains(focused.mapFromScene(scene_pt)):
                    self._dragging_cover = True
                    super().mousePressEvent(e)
                    return

            if isinstance(item, _CoverItem):
                self._dragging_cover = True
                if item.cover_id != self._focused_cover_id:
                    self._apply_cover_focus_in_place(item.cover_id)
                    self.cover_clicked.emit(item.cover_id)
            elif isinstance(item, _SubItem):
                pass  # kéo phụ đề: để QGraphicsView xử lý (item tự di chuyển)
            elif item is not None:  # bấm lên ảnh nền (hoặc chữ) → bắt đầu vẽ
                self._origin = scene_pt
                self._rubber = self._scene.addRect(QRectF(self._origin, self._origin), QPen(QColor("#ffd24d"), 2, Qt.PenStyle.DashLine))
                self._rubber.setZValue(5)
                return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._rubber is not None and self._origin is not None:
            self._rubber.setRect(QRectF(self._origin, self.mapToScene(e.position().toPoint())).normalized())
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._dragging_cover = False
        if self._rubber is not None:
            r = self._rubber.rect().intersected(self._scene.sceneRect())
            self._scene.removeItem(self._rubber)
            self._rubber = self._origin = None
            if r.width() >= 8 and r.height() >= 8:
                self.rect_drawn.emit(int(r.x()), int(r.y()), int(r.width()), int(r.height()))
            return
        super().mouseReleaseEvent(e)
