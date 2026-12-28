"""Danh sách phụ đề + khung sửa câu đang chọn."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDoubleSpinBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from ..audio_classify import KIND_LABELS
from ..doc import CaptionDoc
from ..segmenter import SegmentOptions

KIND_COLORS = {"speech": None, "lyrics": QColor(120, 70, 160, 90), "music": QColor(110, 110, 110, 90)}


def fmt_time(t: float) -> str:
    t = max(0.0, t)
    h, r = divmod(t, 3600)
    m, s = divmod(r, 60)
    return f"{int(h):d}:{int(m):02d}:{s:05.2f}" if h else f"{int(m):02d}:{s:05.2f}"


class CaptionsPanel(QWidget):
    seek_requested = Signal(float)
    play_range = Signal(float, float)
    doc_changed = Signal()

    def __init__(self, seg_getter: Callable[[], SegmentOptions], parent=None):
        super().__init__(parent)
        self.doc = CaptionDoc()
        self.seg_getter = seg_getter
        self._cur = -1
        self._mute = False

        # ----- bảng -----
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["#", "Bắt đầu", "Kết thúc", "Loại", "Nội dung"])
        hh = self.table.horizontalHeader()
        for c in range(4):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self._on_select)
        self.table.cellDoubleClicked.connect(lambda r, c: self._play_current())

        # tìm & thay
        self.find = QLineEdit(placeholderText="Tìm…")
        self.repl = QLineEdit(placeholderText="Thay bằng…")
        brepl = QPushButton("Thay tất cả")
        brepl.clicked.connect(self._replace_all)
        self.count = QLabel("")
        self.count.setStyleSheet("color:#8a94a6")
        top = QHBoxLayout()
        top.addWidget(self.count)
        top.addStretch(1)
        top.addWidget(self.find)
        top.addWidget(self.repl)
        top.addWidget(brepl)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addLayout(top)
        lv.addWidget(self.table)

        # ----- khung sửa -----
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(6, 0, 0, 0)
        f = QFormLayout()
        self.start = QDoubleSpinBox(decimals=2, maximum=1e6, singleStep=0.1, suffix=" s")
        self.end = QDoubleSpinBox(decimals=2, maximum=1e6, singleStep=0.1, suffix=" s")
        self.kind = QComboBox()
        for k, lab in KIND_LABELS.items():
            self.kind.addItem(lab, k)
        f.addRow("Bắt đầu", self.start)
        f.addRow("Kết thúc", self.end)
        f.addRow("Loại", self.kind)
        rv.addLayout(f)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Chọn một câu trong danh sách để sửa.\nXuống dòng = ngắt dòng phụ đề.")
        self.text.setMinimumHeight(70)
        rv.addWidget(self.text, 1)
        self.b_apply = QPushButton("Áp dụng  (Ctrl+Enter)")
        self.b_apply.setObjectName("primary")
        self.b_split = QPushButton("Tách tại con trỏ")
        self.b_merge = QPushButton("Gộp với câu sau")
        self.b_del = QPushButton("Xóa câu")
        self.b_play = QPushButton("▶ Nghe câu này")
        row1, row2 = QHBoxLayout(), QHBoxLayout()
        row1.addWidget(self.b_apply)
        row1.addWidget(self.b_play)
        row2.addWidget(self.b_split)
        row2.addWidget(self.b_merge)
        row2.addWidget(self.b_del)
        rv.addLayout(row1)
        rv.addLayout(row2)
        self.b_apply.clicked.connect(self._apply)
        self.b_split.clicked.connect(self._split)
        self.b_merge.clicked.connect(self._merge)
        self.b_del.clicked.connect(self._delete)
        self.b_play.clicked.connect(self._play_current)
        QShortcut(QKeySequence("Ctrl+Return"), self.text, activated=self._apply)

        sp = QSplitter(Qt.Orientation.Horizontal)
        sp.addWidget(left)
        sp.addWidget(right)
        sp.setStretchFactor(0, 3)
        sp.setStretchFactor(1, 1)
        sp.setSizes([900, 340])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(sp)
        self._enable_editor(False)

    # ---------- dữ liệu ----------
    def set_doc(self, doc: CaptionDoc) -> None:
        self.doc = doc
        self.refresh()

    def _fill_row(self, i: int) -> None:
        """Điền (hoặc cập nhật tại chỗ) đúng một dòng của bảng từ khung i."""
        c = self.doc.captions[i]
        vals = [str(i + 1), fmt_time(c.start), fmt_time(c.end), KIND_LABELS.get(c.kind, c.kind),
                c.text.replace("\n", "  ⏎  ")]
        color = KIND_COLORS.get(c.kind)
        brush = QBrush(color) if color is not None else QBrush()
        for col, val in enumerate(vals):
            it = self.table.item(i, col)
            if it is None:
                it = QTableWidgetItem(val)
                if col < 3:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(i, col, it)
            elif it.text() != val:
                it.setText(val)
            it.setBackground(brush)

    def _update_count(self) -> None:
        caps = self.doc.captions
        total = sum(len(c.words) for c in caps)
        self.count.setText(f"{len(caps)} câu · {total} từ" + ("  · đã sửa" if self.doc.edited else ""))

    def refresh(self, keep: int | None = None) -> None:
        """Dựng lại cả bảng (chỉ khi cấu trúc đổi: mở, tách, gộp, xóa, đổi thứ tự)."""
        self._mute = True
        self.table.setUpdatesEnabled(False)
        try:
            caps = self.doc.captions
            self.table.setRowCount(len(caps))
            for i in range(len(caps)):
                self._fill_row(i)
            self._update_count()
        finally:
            self.table.setUpdatesEnabled(True)
            self._mute = False
        if keep is not None and 0 <= keep < len(caps):
            self.select(keep)
        else:
            self._cur = -1
            self._enable_editor(False)

    def select(self, i: int, scroll: bool = True) -> None:
        if not (0 <= i < self.table.rowCount()):
            return
        self.table.selectRow(i)
        if scroll:
            self.table.scrollToItem(self.table.item(i, 0), QAbstractItemView.ScrollHint.PositionAtCenter)

    def follow(self, t: float) -> None:
        """Đang phát → tô câu hiện tại (không nhảy video)."""
        i = self.doc.index_at(t)
        if i >= 0 and i != self._cur and not self.text.hasFocus():
            self._mute = True
            self.table.selectRow(i)
            self.table.scrollToItem(self.table.item(i, 0), QAbstractItemView.ScrollHint.EnsureVisible)
            self._mute = False
            self._load_editor(i)

    # ---------- nội bộ ----------
    def _enable_editor(self, on: bool) -> None:
        for w in (self.start, self.end, self.kind, self.text, self.b_apply, self.b_split,
                  self.b_merge, self.b_del, self.b_play):
            w.setEnabled(on)
        if not on:
            self.text.clear()

    def _load_editor(self, i: int) -> None:
        self._cur = i
        c = self.doc.captions[i]
        self._enable_editor(True)
        self.start.setValue(c.start)
        self.end.setValue(c.end)
        self.kind.setCurrentIndex(max(0, self.kind.findData(c.kind)))
        self.text.setPlainText(c.text)

    def _on_select(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        i = rows[0].row()
        self._load_editor(i)
        if not self._mute:
            self.seek_requested.emit(self.doc.captions[i].start + 0.01)

    def _changed(self, keep: int | None) -> None:
        self.refresh(keep)
        self.doc_changed.emit()

    def _apply(self) -> None:
        """Áp dụng chỉnh sửa cho câu đang chọn. Chỉ cập nhật đúng dòng đó (không dựng lại cả bảng,
        không chọn lại → không tua video); dựng lại cả bảng chỉ khi số câu/thứ tự thay đổi."""
        i = self._cur
        if i < 0:
            return
        seg = self.seg_getter()
        n_before = len(self.doc)
        c = self.doc.captions[i]
        if self.kind.currentData() != c.kind:
            self.doc.set_kind(i, self.kind.currentData())
        if abs(self.start.value() - c.start) > 1e-3 or abs(self.end.value() - c.end) > 1e-3:
            self.doc.set_times(i, self.start.value(), self.end.value())
            i = self.doc.captions.index(c)
        if self.text.toPlainText().strip() != c.text.strip():
            self.doc.set_text(i, self.text.toPlainText(), seg)
        if len(self.doc) == n_before and i == self._cur and self.doc.captions[i] is c:
            self._fill_row(i)                  # đường nhanh: chỉ làm mới dòng này
            self._update_count()
            self._mute = True
            try:
                self._load_editor(i)           # chữ có thể đã được chuẩn hóa (khoảng trắng, xuống dòng)
            finally:
                self._mute = False
            self.doc_changed.emit()
        else:
            self._changed(min(i, len(self.doc) - 1))

    def _split(self) -> None:
        i = self._cur
        if i < 0:
            return
        before = self.text.toPlainText()[:self.text.textCursor().position()]
        n = len(before.split())
        if self.doc.split(i, n, self.seg_getter()):
            self._changed(i)

    def _merge(self) -> None:
        if self._cur >= 0 and self.doc.merge_next(self._cur, self.seg_getter()):
            self._changed(self._cur)

    def _delete(self) -> None:
        i = self._cur
        if i >= 0:
            self.doc.delete(i)
            self._changed(min(i, len(self.doc) - 1))

    def _play_current(self) -> None:
        if self._cur >= 0:
            c = self.doc.captions[self._cur]
            self.play_range.emit(c.start, c.end)

    def _replace_all(self) -> None:
        n_before = len(self.doc)
        n = self.doc.replace_all(self.find.text(), self.repl.text(), self.seg_getter())
        if not n:
            self.count.setText("Đã thay ở 0 câu")
            return
        if len(self.doc) == n_before and self.table.rowCount() == n_before:
            # Số câu không đổi → chỉ làm mới các dòng có chữ thay đổi
            for i, c in enumerate(self.doc.captions):
                cell = self.table.item(i, 4)
                if cell is None or cell.text() != c.text.replace("\n", "  ⏎  "):
                    self._fill_row(i)
            if 0 <= self._cur < n_before:
                self._mute = True
                try:
                    self._load_editor(self._cur)
                finally:
                    self._mute = False
            self._update_count()
        else:
            self.refresh(self._cur if self._cur >= 0 and self._cur < len(self.doc) else None)
        self.count.setText(f"Đã thay ở {n} câu")
        self.doc_changed.emit()
