"""Hộp thoại quản lý Cookie 3 tầng (Tự động trình duyệt / Mở đăng nhập / Dán thủ công)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from ..config import AppConfig, save_config
from ..cookie_manager import CookieManager, SUPPORTED_BROWSERS
from ..models import CookieMode


class CookieDialog(QDialog):
    def __init__(self, config: AppConfig, cookie_manager: CookieManager, parent=None):
        super().__init__(parent)
        self.config = config
        self.cookie_manager = cookie_manager
        self.setWindowTitle("Quản lý Cookie Douyin — nZ VideoDownloader")
        self.setMinimumWidth(560)
        self._build_ui()
        self._refresh_status()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(12)
        root.setContentsMargins(16, 16, 16, 16)

        title = QLabel("Quản lý Cookie thông minh (3 tầng)")
        title.setObjectName("TitleLabel")
        root.addWidget(title)

        desc = QLabel(
            "Chế độ Tự động sẽ tải không cần cookie trước; khi Douyin yêu cầu phiên, "
            "ứng dụng tự lấy cookie từ trình duyệt (Edge/Chrome/Brave/Firefox)."
        )
        desc.setWordWrap(True)
        desc.setObjectName("SubtitleLabel")
        root.addWidget(desc)

        # Trạng thái hiện tại
        status_card = QFrame()
        status_card.setObjectName("Card")
        s_lay = QHBoxLayout(status_card)
        self.lbl_status = QLabel()
        self.lbl_status.setWordWrap(True)
        s_lay.addWidget(self.lbl_status, 1)
        root.addWidget(status_card)

        # Chế độ & Trình duyệt
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Chế độ Cookie:"))
        self.cmb_mode = QComboBox()
        self.cmb_mode.addItem("Tự động khi cần (Khuyên dùng)", CookieMode.AUTO.value)
        self.cmb_mode.addItem("Luôn lấy từ trình duyệt", CookieMode.BROWSER.value)
        self.cmb_mode.addItem("Chỉ dùng Cookie dán thủ công", CookieMode.MANUAL.value)
        self.cmb_mode.addItem("Tắt Cookie", CookieMode.OFF.value)
        idx = self.cmb_mode.findData(self.config.cookie_mode)
        if idx >= 0:
            self.cmb_mode.setCurrentIndex(idx)
        row1.addWidget(self.cmb_mode, 1)

        row1.addWidget(QLabel("Trình duyệt:"))
        self.cmb_browser = QComboBox()
        for b in SUPPORTED_BROWSERS:
            self.cmb_browser.addItem(b.title(), b)
        bidx = self.cmb_browser.findData(self.config.preferred_browser)
        if bidx >= 0:
            self.cmb_browser.setCurrentIndex(bidx)
        row1.addWidget(self.cmb_browser)
        root.addLayout(row1)

        # Hành động nhanh Tầng 2 & Tầng 3
        act_row = QHBoxLayout()
        btn_sync = QPushButton("Đồng bộ Cookie từ trình duyệt ngay")
        btn_sync.setObjectName("PrimaryBtn")
        btn_sync.clicked.connect(self._on_sync_browser)
        act_row.addWidget(btn_sync)

        btn_open = QPushButton("Mở Douyin để đăng nhập / xác minh")
        btn_open.clicked.connect(self.cookie_manager.open_douyin_for_login)
        act_row.addWidget(btn_open)
        root.addLayout(act_row)

        # Dán thủ công
        lbl_manual = QLabel("Cookie thủ công (tùy chọn — hỗ trợ chuỗi Header `k=v; k2=v2` hoặc Netscape cookies.txt):")
        lbl_manual.setObjectName("SectionTitle")
        root.addWidget(lbl_manual)

        self.txt_manual = QPlainTextEdit()
        self.txt_manual.setPlaceholderText("Dán chuỗi Cookie từ DevTools (Network -> Request Headers -> cookie) tại đây...")
        self.txt_manual.setMaximumHeight(110)
        root.addWidget(self.txt_manual)

        # Nút đáy
        bottom = QHBoxLayout()
        btn_clear = QPushButton("Xóa Cookie đã lưu")
        btn_clear.setObjectName("WarnBtn")
        btn_clear.clicked.connect(self._on_clear)
        bottom.addWidget(btn_clear)

        bottom.addStretch(1)

        btn_save_manual = QPushButton("Lưu Cookie thủ công")
        btn_save_manual.clicked.connect(self._on_save_manual)
        bottom.addWidget(btn_save_manual)

        btn_ok = QPushButton("Lưu cấu hình & Đóng")
        btn_ok.setObjectName("PrimaryBtn")
        btn_ok.clicked.connect(self._on_save_close)
        bottom.addWidget(btn_ok)
        root.addLayout(bottom)

    def _refresh_status(self) -> None:
        st = self.cookie_manager.state
        color = "#4ade80" if st.valid else "#fbbf24"
        prefix = "Sẵn sàng" if st.valid else "Chưa kích hoạt"
        self.lbl_status.setText(f"<b style='color:{color}'>{prefix}:</b> {st.message}")
        self.lbl_status.setTextFormat(Qt.TextFormat.RichText)

    def _apply_mode_to_config(self) -> None:
        self.config.cookie_mode = self.cmb_mode.currentData()
        self.config.preferred_browser = self.cmb_browser.currentData()
        save_config(self.config)

    def _on_sync_browser(self) -> None:
        self._apply_mode_to_config()
        browser = self.cmb_browser.currentData()
        st = self.cookie_manager.extract_from_browser(browser)
        if not st.valid and self.config.cookie_mode == CookieMode.AUTO.value:
            st = self.cookie_manager.ensure_auto_cookie(force_refresh=True)
        self._refresh_status()

    def _on_save_manual(self) -> None:
        raw = self.txt_manual.toPlainText().strip()
        self.cookie_manager.save_manual_cookie(raw)
        if raw:
            self.cmb_mode.setCurrentIndex(self.cmb_mode.findData(CookieMode.MANUAL.value))
            self._apply_mode_to_config()
        self._refresh_status()

    def _on_clear(self) -> None:
        self.cookie_manager.clear_cookies()
        self.txt_manual.clear()
        self._refresh_status()

    def _on_save_close(self) -> None:
        self._apply_mode_to_config()
        if self.txt_manual.toPlainText().strip():
            self.cookie_manager.save_manual_cookie(self.txt_manual.toPlainText().strip())
        self.accept()
