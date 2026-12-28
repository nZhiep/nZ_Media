"""Hộp thoại Cài đặt cho nZ VideoDownloader."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from ..config import AppConfig, save_config
from ..media_converter import build_base_name
from ..models import MediaInfo, Platform

FILENAME_PRESETS: list[tuple[str, str]] = [
    ("Tác giả + Tiêu đề ({author}_{title})", "{author}_{title}"),
    ("Chỉ Tiêu đề ({title})", "{title}"),
    ("Tác giả + Tiêu đề + ID ({author}_{title}_{id})", "{author}_{title}_{id}"),
    ("Ngày + Tiêu đề ({date}_{title})", "{date}_{title}"),
    ("Đánh số tự động (Video_{n})", "Video_{n}"),
    ("Tùy chỉnh tự nhập...", "__custom__"),
]

TEMPLATE_TOKENS: list[tuple[str, str]] = [
    ("{title}", "Tiêu đề video"),
    ("{author}", "Tên tác giả"),
    ("{id}", "ID video"),
    ("{date}", "Ngày tải (YYYYMMDD)"),
    ("{time}", "Giờ tải (HHMMSS)"),
    ("{n}", "Số thứ tự (01, 02...)"),
    ("{platform}", "Nền tảng (douyin...)"),
]

_SAMPLE_INFO = MediaInfo(
    platform=Platform.DOUYIN,
    item_id="7345678901",
    title="Review món ngon đường phố",
    author="nZCreator",
)


class SettingsDialog(QDialog):
    def __init__(self, config: AppConfig, parent=None):
        super().__init__(parent)
        self.config = config
        self.setWindowTitle("Cài đặt — nZ VideoDownloader")
        self.setMinimumWidth(540)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(12)
        root.setContentsMargins(16, 16, 16, 16)

        form = QFormLayout()
        form.setSpacing(10)

        # Thư mục lưu
        dir_row = QHBoxLayout()
        self.ed_out = QLineEdit(str(self.config.resolved_output_dir()))
        btn_browse = QPushButton("Chọn...")
        btn_browse.clicked.connect(self._browse_dir)
        dir_row.addWidget(self.ed_out, 1)
        dir_row.addWidget(btn_browse)
        form.addRow("Thư mục lưu tệp:", dir_row)

        # Bitrate MP3
        self.cmb_bitrate = QComboBox()
        for br in ("128k", "192k", "256k", "320k"):
            self.cmb_bitrate.addItem(f"{br}bps", br)
        idx = self.cmb_bitrate.findData(self.config.mp3_bitrate)
        if idx >= 0:
            self.cmb_bitrate.setCurrentIndex(idx)
        form.addRow("Chất lượng MP3:", self.cmb_bitrate)

        # Số luồng song song
        self.spn_conc = QSpinBox()
        self.spn_conc.setRange(1, 4)
        self.spn_conc.setValue(max(1, min(4, self.config.max_concurrent)))
        form.addRow("Số lượt tải song song:", self.spn_conc)

        # Mẫu đặt tên có sẵn
        self.cmb_tpl = QComboBox()
        for label, value in FILENAME_PRESETS:
            self.cmb_tpl.addItem(label, value)
        current_tpl = (self.config.filename_template or "{author}_{title}").strip()
        tidx = self.cmb_tpl.findData(current_tpl)
        if tidx >= 0:
            self.cmb_tpl.setCurrentIndex(tidx)
        else:
            self.cmb_tpl.setCurrentIndex(self.cmb_tpl.findData("__custom__"))
        self.cmb_tpl.currentIndexChanged.connect(self._on_preset_changed)
        form.addRow("Mẫu đặt tên nhanh:", self.cmb_tpl)

        # Ô tự nhập tên / mẫu tùy ý
        name_box = QVBoxLayout()
        name_box.setSpacing(6)

        self.ed_template = QLineEdit(current_tpl)
        self.ed_template.setPlaceholderText("Nhập tên tùy ý hoặc mẫu (vd: ClipHay_{n}, {date}_{title}, MyVideo...)")
        self.ed_template.textChanged.connect(self._on_template_edited)
        name_box.addWidget(self.ed_template)

        # Nút chèn nhanh biến
        token_row = QHBoxLayout()
        token_row.setSpacing(4)
        for token, tip in TEMPLATE_TOKENS:
            btn = QPushButton(token)
            btn.setToolTip(f"Chèn {tip}")
            btn.setStyleSheet("padding: 3px 7px; font-size: 11px;")
            btn.clicked.connect(lambda _=False, t=token: self._insert_token(t))
            token_row.addWidget(btn)
        token_row.addStretch(1)
        name_box.addLayout(token_row)

        self.lbl_preview = QLabel()
        self.lbl_preview.setObjectName("SubtitleLabel")
        self.lbl_preview.setWordWrap(True)
        name_box.addWidget(self.lbl_preview)

        form.addRow("Tên tệp tùy ý:", name_box)

        # Hỏi tên trước khi tải
        self.chk_ask_name = QCheckBox("Hỏi tên tệp tùy ý mỗi khi bấm Tải ngay")
        self.chk_ask_name.setToolTip(
            "Khi bật, ứng dụng sẽ hiện ô nhập tên tệp ngay trước khi bắt đầu tải để bạn đặt tên riêng cho từng video hoặc cả lô."
        )
        self.chk_ask_name.setChecked(self.config.ask_filename_before_download)
        form.addRow("", self.chk_ask_name)

        # Nhúng ảnh bìa MP3
        self.chk_cover = QCheckBox("Tự nhúng ảnh bìa & thẻ tiêu đề/tác giả vào tệp MP3")
        self.chk_cover.setChecked(self.config.save_cover_in_mp3)
        form.addRow("", self.chk_cover)

        root.addLayout(form)

        # Nút lưu / hủy
        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_cancel = QPushButton("Hủy")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("Lưu cài đặt")
        btn_save.setObjectName("PrimaryBtn")
        btn_save.clicked.connect(self._on_save)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_save)
        root.addLayout(btns)

        self._update_preview()

    def _on_preset_changed(self) -> None:
        val = self.cmb_tpl.currentData()
        if val and val != "__custom__":
            self.ed_template.blockSignals(True)
            self.ed_template.setText(val)
            self.ed_template.blockSignals(False)
            self._update_preview()

    def _on_template_edited(self, text: str) -> None:
        stripped = text.strip()
        idx = self.cmb_tpl.findData(stripped)
        self.cmb_tpl.blockSignals(True)
        if idx >= 0:
            self.cmb_tpl.setCurrentIndex(idx)
        else:
            self.cmb_tpl.setCurrentIndex(self.cmb_tpl.findData("__custom__"))
        self.cmb_tpl.blockSignals(False)
        self._update_preview()

    def _insert_token(self, token: str) -> None:
        self.ed_template.insert(token)
        self.ed_template.setFocus()

    def _update_preview(self) -> None:
        tpl = self.ed_template.text().strip() or "{author}_{title}"
        sample = build_base_name(_SAMPLE_INFO, template=tpl, seq_index=1)
        self.lbl_preview.setText(f"Xem trước: {sample}.mp4")

    def _browse_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu tải về", self.ed_out.text())
        if chosen:
            self.ed_out.setText(chosen)

    def _on_save(self) -> None:
        self.config.output_dir = self.ed_out.text().strip()
        self.config.mp3_bitrate = self.cmb_bitrate.currentData()
        self.config.max_concurrent = self.spn_conc.value()
        self.config.filename_template = self.ed_template.text().strip() or "{author}_{title}"
        self.config.ask_filename_before_download = self.chk_ask_name.isChecked()
        self.config.save_cover_in_mp3 = self.chk_cover.isChecked()
        save_config(self.config)
        self.accept()
