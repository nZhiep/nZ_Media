"""Các bảng bên phải: Kiểu chữ · Nhận dạng · Xuất."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFontComboBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QRadioButton, QScrollArea, QSlider,
                               QSpinBox, QToolButton, QVBoxLayout, QWidget)

from .. import nzm_render
from ..style import MODE_LABELS, PRESETS, Style, get_preset

PRESET_LABELS = {"classic": "Cổ điển", "movie": "Phim", "tiktok": "TikTok", "news": "Tin tức",
                 "karaoke": "Karaoke"}
ALIGN_LABELS = {1: "Dưới trái", 2: "Dưới giữa", 3: "Dưới phải", 4: "Giữa trái", 5: "Chính giữa",
                6: "Giữa phải", 7: "Trên trái", 8: "Trên giữa", 9: "Trên phải"}
ANIM_LABELS = {"none": "Không", "fade": "Mờ dần", "pop": "Nảy"}


class ColorButton(QPushButton):
    changed = Signal(str)

    def __init__(self, color="#FFFFFF", parent=None):
        super().__init__(parent)
        self.setFixedSize(46, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._c = color
        self._paint()
        self.clicked.connect(self._pick)

    def color(self) -> str:
        return self._c

    def set_color(self, c: str) -> None:
        self._c = c
        self._paint()

    def _paint(self):
        self.setStyleSheet(f"QPushButton{{background:{self._c};border:1px solid #556;border-radius:4px}}")
        self.setToolTip(self._c)

    def _pick(self):
        c = QColorDialog.getColor(QColor(self._c), self, "Chọn màu")
        if c.isValid():
            self.set_color(c.name().upper())
            self.changed.emit(self._c)


def _scroll(inner: QWidget) -> QScrollArea:
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QScrollArea.Shape.NoFrame)
    sa.setWidget(inner)
    return sa


def _row(*ws) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    for x in ws:
        if isinstance(x, int):
            lay.addSpacing(x)
        else:
            lay.addWidget(x)
    lay.addStretch(1)
    return w


# ======================================================================
class StylePanel(QWidget):
    style_changed = Signal()      # đổi kiểu chữ / cách hiện → vẽ lại
    layout_changed = Signal()     # đổi chia dòng → dựng lại khung phụ đề
    save_style = Signal()
    load_style = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mute = False
        inner = QWidget()
        v = QVBoxLayout(inner)

        # --- mẫu + cách hiện ---
        g0 = QGroupBox("Mẫu và cách hiện chữ")
        f0 = QFormLayout(g0)
        self.preset = QComboBox()
        for k in PRESETS:
            self.preset.addItem(PRESET_LABELS.get(k, k), k)
        bsave, bload = QPushButton("Lưu kiểu…"), QPushButton("Mở kiểu…")
        bsave.clicked.connect(self.save_style)
        bload.clicked.connect(self.load_style)
        f0.addRow("Áp mẫu có sẵn", self.preset)
        f0.addRow("", _row(bsave, bload))
        self.mode = QComboBox()
        for k, lab in MODE_LABELS.items():
            self.mode.addItem(lab, k)
        f0.addRow("Cách hiện", self.mode)
        self.anim = QComboBox()
        for k, lab in ANIM_LABELS.items():
            self.anim.addItem(lab, k)
        f0.addRow("Hiệu ứng vào", self.anim)
        v.addWidget(g0)

        # --- chữ ---
        g1 = QGroupBox("Chữ")
        f1 = QFormLayout(g1)
        self.font = QFontComboBox()
        self.size = QDoubleSpinBox(minimum=10, maximum=250, decimals=0, singleStep=2, suffix=" px")
        self.bold, self.italic, self.upper = QToolButton(text="B"), QToolButton(text="I"), QToolButton(text="AA")
        for b, tip in ((self.bold, "Đậm"), (self.italic, "Nghiêng"), (self.upper, "IN HOA")):
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setFixedWidth(32)
        bf = QFont()
        bf.setBold(True)
        self.bold.setFont(bf)
        itf = QFont()
        itf.setItalic(True)
        self.italic.setFont(itf)
        self.spacing = QDoubleSpinBox(minimum=-5, maximum=30, decimals=1, singleStep=0.5)
        f1.addRow("Font", self.font)
        f1.addRow("Cỡ chữ", _row(self.size, 8, self.bold, self.italic, self.upper))
        f1.addRow("Giãn chữ", self.spacing)
        self.color, self.highlight = ColorButton(), ColorButton()
        f1.addRow("Màu chữ", _row(self.color, 12, QLabel("Từ đang đọc"), self.highlight))
        self.hl_current = QCheckBox("Tô màu từ đang đọc (cách hiện dần từng từ)")
        f1.addRow("", self.hl_current)
        v.addWidget(g1)

        # --- viền, bóng, nền ---
        g2 = QGroupBox("Viền · bóng · khung nền")
        f2 = QFormLayout(g2)
        self.outline_color = ColorButton()
        self.outline = QDoubleSpinBox(minimum=0, maximum=20, decimals=1, singleStep=0.5)
        f2.addRow("Viền", _row(self.outline_color, self.outline))
        self.shadow_color = ColorButton()
        self.shadow = QDoubleSpinBox(minimum=0, maximum=20, decimals=1, singleStep=0.5)
        self.shadow_op = QSlider(Qt.Orientation.Horizontal, minimum=0, maximum=100)
        self.shadow_op.setFixedWidth(90)
        f2.addRow("Bóng", _row(self.shadow_color, self.shadow, QLabel("đậm"), self.shadow_op))
        self.box = QCheckBox("Bật")
        self.box_color = ColorButton()
        self.box_op = QSlider(Qt.Orientation.Horizontal, minimum=0, maximum=100)
        self.box_op.setFixedWidth(90)
        f2.addRow("Khung nền", _row(self.box, self.box_color, QLabel("đậm"), self.box_op))
        v.addWidget(g2)

        # --- vị trí ---
        g3 = QGroupBox("Vị trí  (hoặc kéo chữ trên khung hình)")
        f3 = QFormLayout(g3)
        self.align = QComboBox()
        for k, lab in ALIGN_LABELS.items():
            self.align.addItem(lab, k)
        self.margin_v = QSpinBox(minimum=0, maximum=900, singleStep=5, suffix=" px")
        self.margin_h = QSpinBox(minimum=0, maximum=900, singleStep=5, suffix=" px")
        f3.addRow("Neo chữ", self.align)
        f3.addRow("Lề dọc", _row(self.margin_v, 8, QLabel("Lề ngang"), self.margin_h))
        self.pos_label = QLabel("—")
        self.pos_reset = QPushButton("Bỏ vị trí tự do")
        self.pos_reset.clicked.connect(self._reset_pos)
        f3.addRow("Vị trí tự do", _row(self.pos_label, self.pos_reset))
        self.portrait_safe = QCheckBox("Video dọc: đẩy chữ lên khỏi vùng nút TikTok/Reels")
        f3.addRow("", self.portrait_safe)
        v.addWidget(g3)

        # --- chia dòng ---
        g4 = QGroupBox("Chia dòng")
        f4 = QFormLayout(g4)
        self.max_chars = QSpinBox(minimum=8, maximum=100)
        self.max_lines = QComboBox()
        self.max_lines.addItem("1 dòng", 1)
        self.max_lines.addItem("2 dòng", 2)
        f4.addRow("Ký tự mỗi dòng", self.max_chars)
        f4.addRow("Số dòng tối đa", self.max_lines)
        v.addWidget(g4)
        v.addStretch(1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(_scroll(inner))

        self._pos: tuple[float, float] | None = None
        self.set_style(Style(), "line", 42, 2)

        # tín hiệu
        self.preset.activated.connect(self._apply_preset)
        for w in (self.mode, self.anim, self.align):
            w.currentIndexChanged.connect(self._changed)
        self.font.currentFontChanged.connect(self._changed)
        for w in (self.size, self.spacing, self.outline, self.shadow, self.margin_v, self.margin_h):
            w.valueChanged.connect(self._changed)
        for w in (self.bold, self.italic, self.upper):
            w.toggled.connect(self._changed)
        for w in (self.hl_current, self.box, self.portrait_safe):
            w.toggled.connect(self._changed)
        for w in (self.color, self.highlight, self.outline_color, self.shadow_color, self.box_color):
            w.changed.connect(self._changed)
        for w in (self.shadow_op, self.box_op):
            w.valueChanged.connect(self._changed)
        self.max_chars.valueChanged.connect(self._layout)
        self.max_lines.currentIndexChanged.connect(self._layout)

    # ---------- đọc / ghi ----------
    def style(self) -> Style:
        return Style(
            font=self.font.currentFont().family(), size=self.size.value(),
            bold=self.bold.isChecked(), italic=self.italic.isChecked(), uppercase=self.upper.isChecked(),
            color=self.color.color(), highlight=self.highlight.color(),
            highlight_current=self.hl_current.isChecked(),
            outline_color=self.outline_color.color(), outline=self.outline.value(),
            shadow=self.shadow.value(), shadow_color=self.shadow_color.color(),
            shadow_opacity=self.shadow_op.value() / 100,
            box=self.box.isChecked(), box_color=self.box_color.color(), box_opacity=self.box_op.value() / 100,
            spacing=self.spacing.value(), align=self.align.currentData(),
            margin_v=self.margin_v.value(), margin_h=self.margin_h.value(),
            pos_x=self._pos[0] if self._pos else None, pos_y=self._pos[1] if self._pos else None,
            anim=self.anim.currentData(), portrait_safe=self.portrait_safe.isChecked())

    def mode_value(self) -> str:
        return self.mode.currentData()

    def seg_values(self) -> tuple[int, int]:
        return self.max_chars.value(), self.max_lines.currentData()

    def set_style(self, s: Style, mode: str | None = None, max_chars: int | None = None,
                  max_lines: int | None = None) -> None:
        self._mute = True
        try:
            self.font.setCurrentFont(QFont(s.font))
            self.size.setValue(s.size)
            self.bold.setChecked(s.bold)
            self.italic.setChecked(s.italic)
            self.upper.setChecked(s.uppercase)
            self.color.set_color(s.color)
            self.highlight.set_color(s.highlight)
            self.hl_current.setChecked(s.highlight_current)
            self.outline_color.set_color(s.outline_color)
            self.outline.setValue(s.outline)
            self.shadow.setValue(s.shadow)
            self.shadow_color.set_color(s.shadow_color)
            self.shadow_op.setValue(round(s.shadow_opacity * 100))
            self.box.setChecked(s.box)
            self.box_color.set_color(s.box_color)
            self.box_op.setValue(round(s.box_opacity * 100))
            self.spacing.setValue(s.spacing)
            self.align.setCurrentIndex(self.align.findData(s.align))
            self.margin_v.setValue(int(s.margin_v))
            self.margin_h.setValue(int(s.margin_h))
            self.anim.setCurrentIndex(max(0, self.anim.findData(s.anim)))
            self.portrait_safe.setChecked(s.portrait_safe)
            self._pos = (s.pos_x, s.pos_y) if s.pos_x is not None and s.pos_y is not None else None
            self._show_pos()
            if mode:
                self.mode.setCurrentIndex(max(0, self.mode.findData(mode)))
            if max_chars:
                self.max_chars.setValue(max_chars)
            if max_lines:
                self.max_lines.setCurrentIndex(max(0, self.max_lines.findData(max_lines)))
        finally:
            self._mute = False

    def set_free_pos(self, x: float, y: float) -> None:
        self._pos = (x, y)
        self._show_pos()
        self._changed()

    # ---------- nội bộ ----------
    def _show_pos(self):
        if self._pos:
            self.pos_label.setText(f"x {self._pos[0]:.0f}%  ·  y {self._pos[1]:.0f}%")
            self.pos_reset.setEnabled(True)
        else:
            self.pos_label.setText("— (theo neo + lề)")
            self.pos_reset.setEnabled(False)

    def _reset_pos(self):
        self._pos = None
        self._show_pos()
        self._changed()

    def _apply_preset(self):
        s = get_preset(self.preset.currentData())
        self.set_style(s)
        self._changed()

    def _changed(self, *_):
        if not self._mute:
            self.style_changed.emit()

    def _layout(self, *_):
        if not self._mute:
            self.layout_changed.emit()


# ======================================================================
class RecognizePanel(QWidget):
    policy_changed = Signal()     # lời hát / chữ trên nhạc → dựng lại khung phụ đề

    def __init__(self, device_text: str, parent=None):
        super().__init__(parent)
        inner = QWidget()
        v = QVBoxLayout(inner)

        g = QGroupBox("Nhận dạng lời nói")
        f = QFormLayout(g)
        self.language = QComboBox()
        for code, lab in (("vi", "Tiếng Việt"), ("en", "Tiếng Anh"), ("", "Tự nhận biết")):
            self.language.addItem(lab, code)
        self.model = QComboBox()
        for m, lab in ((None, "Tự động (mặc định: large-v3-turbo-q5 · dự phòng: small-q5)"),
                       ("large-v3-turbo-q5", "large-v3-turbo-q5 — chính xác cao (mặc định)"),
                       ("small-q5", "small-q5 — dự phòng nhẹ"),
                       ("tiny-q5", "tiny-q5 — dự phòng siêu nhẹ"),
                       ("large-v3", "large-v3 (legacy)"),
                       ("medium", "medium (legacy)"),
                       ("small", "small (legacy)"),
                       ("base", "base (legacy)")):
            self.model.addItem(lab, m)
        self.device = QComboBox()
        for d, lab in (("auto", "Tự động"), ("cuda", "Card NVIDIA (GPU)"), ("cpu", "CPU")):
            self.device.addItem(lab, d)
        self.hotwords = QLineEdit()
        self.hotwords.setPlaceholderText("Tên riêng, thuật ngữ… cách nhau dấu phẩy")
        self.filter = QCheckBox("Lọc câu bịa (\"hãy đăng ký kênh…\" lúc im lặng)")
        self.filter.setChecked(True)
        f.addRow("Ngôn ngữ", self.language)
        f.addRow("Mô hình", self.model)
        f.addRow("Thiết bị", self.device)
        dl = QLabel(device_text)
        dl.setStyleSheet("color:#8a94a6")
        dl.setWordWrap(True)
        self.device_label = dl
        f.addRow("", dl)
        f.addRow("Từ khóa", self.hotwords)
        f.addRow("", self.filter)
        v.addWidget(g)

        g2 = QGroupBox("Nhạc nền và lời bài hát")
        f2 = QFormLayout(g2)
        self.separate = QComboBox()
        for d, lab in (("auto", "Tự động (khi nhạc nền nhiều)"), ("on", "Luôn tách giọng"), ("off", "Không tách")):
            self.separate.addItem(lab, d)
        self.classify = QComboBox()
        for d, lab in (("auto", "Tự động"), ("on", "Bật"), ("off", "Tắt")):
            self.classify.addItem(lab, d)
        f2.addRow("Tách giọng khỏi nhạc", self.separate)
        f2.addRow("Nhận diện lời hát", self.classify)
        self.lyrics = QComboBox()
        for d, lab in (("skip", "Bỏ qua"), ("keep", "Giữ như lời nói"), ("mark", "Giữ + nghiêng + ♪")):
            self.lyrics.addItem(lab, d)
        self.music = QComboBox()
        for d, lab in (("drop", "Bỏ (thường là chữ bịa)"), ("keep", "Giữ")):
            self.music.addItem(lab, d)
        f2.addRow("Lời bài hát", self.lyrics)
        f2.addRow("Chữ trên đoạn chỉ có nhạc", self.music)
        self.stats = QLabel("")
        self.stats.setWordWrap(True)
        self.stats.setStyleSheet("color:#8a94a6")
        f2.addRow("", self.stats)
        v.addWidget(g2)
        v.addStretch(1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(_scroll(inner))
        self.lyrics.currentIndexChanged.connect(lambda *_: self.policy_changed.emit())
        self.music.currentIndexChanged.connect(lambda *_: self.policy_changed.emit())


# ======================================================================
class ExportPanel(QWidget):
    def __init__(self, encoders: dict[str, tuple[str, bool]], parent=None):
        super().__init__(parent)
        inner = QWidget()
        v = QVBoxLayout(inner)
        g = QGroupBox("Kiểu xuất")
        gl = QVBoxLayout(g)
        self.burn = QRadioButton("Khắc chữ vào hình (chữ luôn hiện, đủ hiệu ứng)")
        self.soft = QRadioButton("Phụ đề rời — bật/tắt được, không nén lại hình (MKV giữ kiểu chữ)")
        self.burn.setChecked(True)
        grp = QButtonGroup(self)
        grp.addButton(self.burn)
        grp.addButton(self.soft)
        gl.addWidget(self.burn)
        gl.addWidget(self.soft)
        self.note = QLabel("Chuẩn YouTube đang bật: H.264 High + AAC 48kHz + đồng bộ khung hình (tránh kẹt 99%).")
        self.note.setStyleSheet("color:#6fcf97")
        self.note.setWordWrap(True)
        gl.addWidget(self.note)
        v.addWidget(g)

        g2 = QGroupBox("Chất lượng hình (khi khắc chữ)")
        f2 = QFormLayout(g2)
        self.encoder = QComboBox()
        self.encoder.addItem("Tự động (NVENC nếu có card NVIDIA)", "auto")
        for k, (lab, ok) in encoders.items():
            self.encoder.addItem(lab + ("" if ok else "  — máy này không có"), k)

        self.engine = QComboBox()
        self.engine.setToolTip(
            "Hiện tại: khắc phụ đề ASS bằng FFmpeg/libass (đủ 5 cách hiện chữ, mọi hiệu ứng ASS, HEVC/AV1/MKV, -c:a copy).\n"
            "nzm mới: dựng khung + chữ trên GPU (D3D11), mã hóa H.264 phần cứng trực tiếp — chỉ MP4 H.264, chuẩn YouTube,\n"
            "chữ căn giữa, cách hiện cả câu / karaoke / từng từ một. Ngoài phạm vi đó tự dùng luồng hiện tại (có ghi chú)."
        )
        nzm_ok = nzm_render.available()
        for k, lab in nzm_render.ENGINES:
            self.engine.addItem(lab if (k != "nzm" or nzm_ok) else lab + " (chưa cài nzm)", k)
            if k == "nzm" and not nzm_ok:
                self.engine.model().item(self.engine.count() - 1).setEnabled(False)
        self.engine.setCurrentIndex(max(0, self.engine.findData(nzm_render.load_engine_pref())))
        self.engine.currentIndexChanged.connect(
            lambda _i: nzm_render.save_engine_pref(self.engine.currentData() or "classic")
        )

        self.quality = QSpinBox(minimum=12, maximum=35, value=19)
        self.quality.setToolTip("Càng nhỏ càng đẹp, file càng nặng. 17–21 là hợp lý.")
        self.youtube_compat = QCheckBox("Chuẩn YouTube / mạng xã hội (tránh kẹt 99%)")
        self.youtube_compat.setChecked(True)
        self.youtube_compat.setToolTip(
            "Bật: xuất H.264 High + AAC 192k 48kHz + khung hình đều (CFR) + xoá metadata rác.\n"
            "Tắt: chép nguyên âm thanh gốc (-c:a copy) không nén lại."
        )
        self.youtube_compat.toggled.connect(self._update_note)
        self.soft.toggled.connect(self._update_note)
        f2.addRow("Bộ dựng video", self.engine)
        f2.addRow("Bộ mã hóa", self.encoder)
        f2.addRow("Chất lượng (CQ)", _row(self.quality, QLabel("nhỏ = đẹp hơn")))
        f2.addRow("", self.youtube_compat)
        v.addWidget(g2)

        g3 = QGroupBox("File xuất")
        f3 = QFormLayout(g3)
        self.out = QLineEdit()
        b = QPushButton("Chọn…")
        b.clicked.connect(self._browse)
        f3.addRow("Video", _row(self.out, b))
        self.out.setMinimumWidth(220)
        self.also_srt = QCheckBox("Kèm file .srt và .ass cạnh video (hậu tố _sub khi khắc chữ)")
        self.also_srt.setChecked(True)
        self.also_srt.setToolTip(
            "Khi khắc chữ cứng vào video, file phụ đề lưu thành <tên>_sub.srt và <tên>_sub.ass "
            "để trình phát (PotPlayer, VLC, MPC…) không tự nạp đè chữ lên video."
        )
        f3.addRow("", self.also_srt)
        v.addWidget(g3)
        v.addStretch(1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(_scroll(inner))

    def _update_note(self):
        if self.soft.isChecked() or not self.youtube_compat.isChecked():
            self.note.setText("Âm thanh được chép nguyên bản gốc (-c:a copy) — không nén lại.")
        else:
            self.note.setText("Chuẩn YouTube đang bật: H.264 High + AAC 48kHz + đồng bộ khung hình (tránh kẹt 99%).")

    def _browse(self):
        p, _ = QFileDialog.getSaveFileName(self, "Lưu video", self.out.text(),
                                           "Video (*.mp4 *.mkv *.mov)")
        if p:
            self.out.setText(p)
