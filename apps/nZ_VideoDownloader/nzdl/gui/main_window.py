"""Cửa sổ chính PySide6 của nZ VideoDownloader."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .. import __app_name__, __version__
from ..config import app_root, load_config, save_config
from ..cookie_manager import CookieManager
from ..download_manager import DownloadManager
from ..models import DownloadFormat, DownloadTask, QualityPreset, TaskStatus
from ..url_parser import extract_links_from_text
from .cookie_dialog import CookieDialog
from .settings_dialog import SettingsDialog


def _open_path_in_explorer(path: str, select_file: bool = False) -> None:
    p = Path(path)
    if select_file and p.is_file():
        subprocess.Popen(["explorer", "/select,", str(p)])
    else:
        target = p if p.is_dir() else p.parent
        if target.exists():
            os.startfile(str(target))  # type: ignore[attr-defined]


class TaskCard(QFrame):
    """Thẻ hiển thị một tác vụ tải trong hàng đợi."""

    def __init__(self, task: DownloadTask, on_retry, on_cancel, on_open_cookie, parent=None):
        super().__init__(parent)
        self.task_id = task.task_id
        self._task = task
        self._on_retry = on_retry
        self._on_cancel = on_cancel
        self._on_open_cookie = on_open_cookie
        self.setObjectName("TaskCard")

        root = QVBoxLayout(self)
        root.setSpacing(6)
        root.setContentsMargins(12, 10, 12, 10)

        # Hàng trên: Badge nền tảng + Định dạng + Tiêu đề
        top = QHBoxLayout()
        top.setSpacing(8)

        self.lbl_platform = QLabel(task.platform.value.upper())
        self.lbl_platform.setObjectName("BadgePlatform")
        top.addWidget(self.lbl_platform)

        self.lbl_fmt = QLabel(task.fmt.value.upper())
        self.lbl_fmt.setObjectName("BadgeFormat")
        top.addWidget(self.lbl_fmt)

        self.lbl_title = QLabel(task.title or task.url)
        self.lbl_title.setStyleSheet("font-weight: 600; color: #f8fafc;")
        self.lbl_title.setWordWrap(False)
        top.addWidget(self.lbl_title, 1)

        self.lbl_author = QLabel("")
        self.lbl_author.setObjectName("SubtitleLabel")
        top.addWidget(self.lbl_author)
        root.addLayout(top)

        # Thanh tiến trình
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        root.addWidget(self.progress)

        # Hàng dưới: Trạng thái + Nút hành động
        bottom = QHBoxLayout()
        bottom.setSpacing(8)

        self.lbl_status = QLabel(task.status_text)
        self.lbl_status.setObjectName("SubtitleLabel")
        self.lbl_status.setWordWrap(True)
        bottom.addWidget(self.lbl_status, 1)

        self.btn_cookie = QPushButton("Cấu hình Cookie")
        self.btn_cookie.setObjectName("WarnBtn")
        self.btn_cookie.clicked.connect(self._on_open_cookie)
        self.btn_cookie.hide()
        bottom.addWidget(self.btn_cookie)

        self.btn_open_file = QPushButton("Mở tệp")
        self.btn_open_file.clicked.connect(self._open_first_file)
        self.btn_open_file.hide()
        bottom.addWidget(self.btn_open_file)

        self.btn_open_dir = QPushButton("Mở thư mục")
        self.btn_open_dir.clicked.connect(self._open_folder)
        self.btn_open_dir.hide()
        bottom.addWidget(self.btn_open_dir)

        self.btn_retry = QPushButton("Thử lại")
        self.btn_retry.clicked.connect(lambda: self._on_retry(self.task_id))
        self.btn_retry.hide()
        bottom.addWidget(self.btn_retry)

        self.btn_cancel = QPushButton("Hủy")
        self.btn_cancel.clicked.connect(lambda: self._on_cancel(self.task_id))
        bottom.addWidget(self.btn_cancel)

        root.addLayout(bottom)
        self.update_task(task)

    def _open_first_file(self) -> None:
        if self._task.output_paths:
            p = Path(self._task.output_paths[0])
            if p.exists():
                os.startfile(str(p))  # type: ignore[attr-defined]

    def _open_folder(self) -> None:
        if self._task.output_paths:
            _open_path_in_explorer(self._task.output_paths[0], select_file=True)
        elif self._task.output_dir:
            _open_path_in_explorer(self._task.output_dir, select_file=False)

    def update_task(self, task: DownloadTask) -> None:
        self._task = task
        title_display = task.title or task.url
        if len(title_display) > 78:
            title_display = title_display[:75] + "..."
        self.lbl_title.setText(title_display)
        self.lbl_title.setToolTip(task.title or task.url)

        self.lbl_author.setText(f"@{task.author}" if task.author else "")
        self.progress.setValue(int(max(0.0, min(100.0, task.progress))))

        cookie_tag = f"  •  Cookie: {task.used_cookie}" if task.used_cookie else ""
        status_msg = task.status_text + cookie_tag
        if task.status == TaskStatus.DONE:
            self.lbl_status.setStyleSheet("color: #4ade80; font-size: 12px;")
        elif task.status == TaskStatus.NEED_COOKIE:
            self.lbl_status.setStyleSheet("color: #fb923c; font-size: 12px;")
            status_msg = task.error_message or task.status_text
        elif task.status == TaskStatus.ERROR:
            self.lbl_status.setStyleSheet("color: #f87171; font-size: 12px;")
            status_msg = task.error_message or task.status_text
        else:
            self.lbl_status.setStyleSheet("color: #94a3b8; font-size: 12px;")
        self.lbl_status.setText(status_msg)

        is_active = task.status in (
            TaskStatus.QUEUED,
            TaskStatus.RESOLVING,
            TaskStatus.DOWNLOADING,
            TaskStatus.CONVERTING,
        )
        self.btn_cancel.setVisible(is_active)
        self.btn_open_file.setVisible(task.status == TaskStatus.DONE and bool(task.output_paths))
        self.btn_open_dir.setVisible(task.status == TaskStatus.DONE)
        self.btn_retry.setVisible(task.status in (TaskStatus.ERROR, TaskStatus.NEED_COOKIE, TaskStatus.CANCELLED))
        self.btn_cookie.setVisible(task.status == TaskStatus.NEED_COOKIE)


class MainWindow(QMainWindow):
    task_updated = Signal(object)

    def __init__(self, initial_url: str | None = None, nzm_project: str | Path | None = None):
        super().__init__()
        self.config = load_config()
        self.cookie_manager = CookieManager(self.config)
        self.download_manager = DownloadManager(
            self.config,
            self.cookie_manager,
            on_update=lambda t: self.task_updated.emit(t),
        )
        self._cards: dict[str, TaskCard] = {}
        self.nzm_project_dir: Path | None = None
        self._registered_nzm_tasks: set[str] = set()

        self.setWindowTitle(f"{__app_name__} v{__version__}")
        self.resize(860, 660)
        self.setMinimumSize(720, 520)

        logo_path = app_root() / "assets" / "logo.png"
        if logo_path.exists():
            self.setWindowIcon(QIcon(str(logo_path)))

        self.task_updated.connect(self._handle_task_update)
        self._build_ui(logo_path)
        self._refresh_cookie_pill()

        if nzm_project:
            self.open_nzm_project(nzm_project)
        if initial_url:
            self.txt_urls.setPlainText(initial_url)

    def _build_ui(self, logo_path: Path) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setSpacing(12)
        root.setContentsMargins(18, 16, 18, 16)

        # Header
        header = QHBoxLayout()
        header.setSpacing(10)

        if logo_path.exists():
            lbl_logo = QLabel()
            lbl_logo.setPixmap(QPixmap(str(logo_path)).scaled(34, 34, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            header.addWidget(lbl_logo)

        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        lbl_app = QLabel(__app_name__)
        lbl_app.setObjectName("TitleLabel")
        lbl_sub = QLabel("Douyin không logo • MP4 / MP3 / Bộ ảnh • Tự động Cookie")
        lbl_sub.setObjectName("SubtitleLabel")
        title_box.addWidget(lbl_app)
        title_box.addWidget(lbl_sub)
        header.addLayout(title_box)

        header.addStretch(1)

        self.btn_cookie = QPushButton("Cookie: Tự động")
        self.btn_cookie.setObjectName("CookiePill")
        self.btn_cookie.clicked.connect(self._open_cookie_dialog)
        header.addWidget(self.btn_cookie)

        btn_folder = QPushButton("Thư mục tải")
        btn_folder.clicked.connect(lambda: _open_path_in_explorer(str(self.config.resolved_output_dir())))
        header.addWidget(btn_folder)

        btn_settings = QPushButton("Cài đặt")
        btn_settings.clicked.connect(self._open_settings_dialog)
        header.addWidget(btn_settings)

        self.btn_open_nzm = QPushButton("📦 Chọn .nzmproject")
        self.btn_open_nzm.clicked.connect(self._pick_nzm_project)
        header.addWidget(self.btn_open_nzm)

        self.btn_save_nzm = QPushButton("💾 Lưu .nzmproject")
        self.btn_save_nzm.clicked.connect(self._save_latest_to_nzm)
        header.addWidget(self.btn_save_nzm)

        root.addLayout(header)

        # Card nhập link & tùy chọn
        input_card = QFrame()
        input_card.setObjectName("Card")
        in_lay = QVBoxLayout(input_card)
        in_lay.setSpacing(10)
        in_lay.setContentsMargins(14, 12, 14, 12)

        in_head = QHBoxLayout()
        lbl_in = QLabel("Dán link hoặc đoạn văn bản chia sẻ từ Douyin (hỗ trợ dán nhiều link cùng lúc):")
        lbl_in.setObjectName("SectionTitle")
        in_head.addWidget(lbl_in, 1)

        self.lbl_link_count = QLabel("0 liên kết")
        self.lbl_link_count.setObjectName("SubtitleLabel")
        in_head.addWidget(self.lbl_link_count)
        in_lay.addLayout(in_head)

        self.txt_urls = QPlainTextEdit()
        self.txt_urls.setPlaceholderText(
            "Ví dụ: 7.48 复制打开抖音，看看... https://v.douyin.com/xxxx/\n"
            "Hoặc dán mỗi dòng một liên kết Douyin / TikTok / YouTube / Bilibili..."
        )
        self.txt_urls.setFixedHeight(92)
        self.txt_urls.textChanged.connect(self._update_link_count)
        in_lay.addWidget(self.txt_urls)

        # Thanh tùy chọn tải
        ctrl = QHBoxLayout()
        ctrl.setSpacing(10)

        ctrl.addWidget(QLabel("Định dạng:"))
        self.cmb_format = QComboBox()
        self.cmb_format.addItem("MP4 (Không logo)", DownloadFormat.MP4.value)
        self.cmb_format.addItem("MP3 (Âm thanh)", DownloadFormat.MP3.value)
        self.cmb_format.addItem("Cả MP4 + MP3", DownloadFormat.BOTH.value)
        self.cmb_format.addItem("Bộ ảnh Slide + Nhạc", DownloadFormat.SLIDES.value)
        fidx = self.cmb_format.findData(self.config.default_format)
        if fidx >= 0:
            self.cmb_format.setCurrentIndex(fidx)
        self.cmb_format.currentIndexChanged.connect(self._save_quick_prefs)
        ctrl.addWidget(self.cmb_format)

        ctrl.addWidget(QLabel("Chất lượng:"))
        self.cmb_quality = QComboBox()
        self.cmb_quality.addItem("Gốc cao nhất", QualityPreset.BEST.value)
        self.cmb_quality.addItem("1080p", QualityPreset.P1080.value)
        self.cmb_quality.addItem("720p", QualityPreset.P720.value)
        qidx = self.cmb_quality.findData(self.config.default_quality)
        if qidx >= 0:
            self.cmb_quality.setCurrentIndex(qidx)
        self.cmb_quality.currentIndexChanged.connect(self._save_quick_prefs)
        ctrl.addWidget(self.cmb_quality)

        ctrl.addStretch(1)

        btn_paste = QPushButton("Dán Clipboard")
        btn_paste.clicked.connect(self._paste_clipboard)
        ctrl.addWidget(btn_paste)

        btn_clear_in = QPushButton("Xóa ô nhập")
        btn_clear_in.clicked.connect(self.txt_urls.clear)
        ctrl.addWidget(btn_clear_in)

        self.btn_download = QPushButton("Tải ngay")
        self.btn_download.setObjectName("PrimaryBtn")
        self.btn_download.clicked.connect(self._start_downloads)
        ctrl.addWidget(self.btn_download)

        in_lay.addLayout(ctrl)
        root.addWidget(input_card)

        # Hàng tiêu đề danh sách tải
        q_head = QHBoxLayout()
        lbl_q = QLabel("Hàng đợi tải xuống")
        lbl_q.setObjectName("SectionTitle")
        q_head.addWidget(lbl_q, 1)

        self.lbl_out_hint = QLabel(f"Lưu tại: {self.config.resolved_output_dir()}")
        self.lbl_out_hint.setObjectName("SubtitleLabel")
        q_head.addWidget(self.lbl_out_hint)

        btn_clear_done = QPushButton("Dọn mục đã xong")
        btn_clear_done.clicked.connect(self._clear_finished_cards)
        q_head.addWidget(btn_clear_done)
        root.addLayout(q_head)

        # Vùng cuộn hàng đợi
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.queue_container = QWidget()
        self.queue_container.setObjectName("QueueContainer")
        self.queue_layout = QVBoxLayout(self.queue_container)
        self.queue_layout.setSpacing(8)
        self.queue_layout.setContentsMargins(10, 10, 10, 10)
        self.queue_layout.addStretch(1)

        self.lbl_empty = QLabel("Chưa có tác vụ nào. Dán link Douyin ở trên và bấm \"Tải ngay\".")
        self.lbl_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty.setObjectName("SubtitleLabel")
        self.lbl_empty.setContentsMargins(0, 48, 0, 48)
        self.queue_layout.insertWidget(0, self.lbl_empty)

        self.scroll.setWidget(self.queue_container)
        root.addWidget(self.scroll, 1)

    def _update_link_count(self) -> None:
        links = extract_links_from_text(self.txt_urls.toPlainText())
        self.lbl_link_count.setText(f"{len(links)} liên kết hợp lệ")

    def _save_quick_prefs(self) -> None:
        self.config.default_format = self.cmb_format.currentData()
        self.config.default_quality = self.cmb_quality.currentData()
        save_config(self.config)

    def _paste_clipboard(self) -> None:
        text = QApplication.clipboard().text()
        if not text:
            return
        current = self.txt_urls.toPlainText().strip()
        self.txt_urls.setPlainText((current + "\n" + text).strip() if current else text)

    def _refresh_cookie_pill(self) -> None:
        st = self.cookie_manager.state
        mode = self.config.cookie_mode
        if st.valid:
            self.btn_cookie.setText(f"Cookie: {st.message}")
        elif mode == "auto":
            self.btn_cookie.setText("Cookie: Tự động khi cần")
        elif mode == "off":
            self.btn_cookie.setText("Cookie: Đang tắt")
        else:
            self.btn_cookie.setText(f"Cookie: {mode.title()}")

    def _open_cookie_dialog(self) -> None:
        dlg = CookieDialog(self.config, self.cookie_manager, self)
        dlg.exec()
        self._refresh_cookie_pill()

    def _open_settings_dialog(self) -> None:
        dlg = SettingsDialog(self.config, self)
        if dlg.exec():
            self.lbl_out_hint.setText(f"Lưu tại: {self.config.resolved_output_dir()}")

    def _start_downloads(self) -> None:
        raw = self.txt_urls.toPlainText()
        links = extract_links_from_text(raw)
        if not links:
            QMessageBox.information(
                self,
                __app_name__,
                "Không tìm thấy liên kết hợp lệ nào trong ô nhập.\nHãy dán link chia sẻ Douyin (vd: https://v.douyin.com/...).",
            )
            return

        fmt = DownloadFormat(self.cmb_format.currentData())
        quality = QualityPreset(self.cmb_quality.currentData())
        out_dir = str(self.config.resolved_output_dir())

        custom_name = ""
        if self.config.ask_filename_before_download:
            prompt = (
                "Nhập tên tệp muốn lưu (để trống để dùng mẫu trong Cài đặt):"
                if len(links) == 1
                else f"Nhập tên/tiền tố cho {len(links)} liên kết (hỗ trợ {{n}}, để trống để dùng mẫu Cài đặt):"
            )
            entered, ok = QInputDialog.getText(self, "Đặt tên tệp tải về", prompt)
            if not ok:
                return
            custom_name = entered.strip()
            if custom_name and len(links) > 1 and not any(tok in custom_name for tok in ("{n}", "{index}", "{title}", "{id}")):
                custom_name = f"{custom_name}_{{n}}"

        self.lbl_empty.hide()
        for idx, lk in enumerate(links, start=1):
            task = self.download_manager.enqueue(
                lk.raw_url,
                fmt=fmt,
                quality=quality,
                output_dir=out_dir,
                mp3_bitrate=self.config.mp3_bitrate,
                custom_name=custom_name,
                seq_index=idx if custom_name else None,
            )
            self._ensure_card(task)

        self.txt_urls.clear()

    def _ensure_card(self, task: DownloadTask) -> TaskCard:
        card = self._cards.get(task.task_id)
        if card is None:
            card = TaskCard(
                task,
                on_retry=self.download_manager.retry,
                on_cancel=self.download_manager.cancel,
                on_open_cookie=self._open_cookie_dialog,
            )
            self._cards[task.task_id] = card
            self.queue_layout.insertWidget(0, card)
            self.lbl_empty.hide()
        return card

    def _pick_nzm_project(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        d = QFileDialog.getExistingDirectory(self, "Chọn gói dự án *.nzmproject", str(self.nzm_project_dir or ""))
        if d:
            self.open_nzm_project(d)

    def _save_latest_to_nzm(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        if self.nzm_project_dir is None:
            d = QFileDialog.getExistingDirectory(self, "Chọn thư mục *.nzmproject để lưu", "")
            if not d:
                return
            self.open_nzm_project(d)
        self.save_nzm_project()

    def open_nzm_project(self, project_dir: str | Path) -> bool:
        pdir = Path(project_dir)
        if pdir.name == "project.json":
            pdir = pdir.parent
        self.nzm_project_dir = pdir
        self.btn_open_nzm.setText(f"📦 {pdir.name}")
        self.setWindowTitle(f"{__app_name__} v{__version__} — {pdir.name}")
        return True

    def save_nzm_project(
        self,
        video_path: str | Path | None = None,
        *,
        project_dir: str | Path | None = None,
        title: str = "",
        copy_into_assets: bool = False,
    ) -> Path | None:
        from .. import nzm_project_bridge as bridge

        target = Path(project_dir) if project_dir is not None else self.nzm_project_dir
        if target is None:
            return None
        if target.name == "project.json":
            target = target.parent

        chosen = Path(video_path) if video_path is not None else None
        chosen_title = title
        if chosen is None:
            for card in self._cards.values():
                t = card._task
                if t.status == TaskStatus.DONE and t.output_paths:
                    chosen = Path(t.output_paths[0])
                    chosen_title = chosen_title or t.title
                    break
        if chosen is None:
            return None
        self.nzm_project_dir = target
        return bridge.register_download(
            target,
            chosen,
            title=chosen_title,
            copy_into_assets=copy_into_assets,
        )

    def _handle_task_update(self, task: DownloadTask) -> None:
        card = self._ensure_card(task)
        card.update_task(task)
        self._refresh_cookie_pill()
        if (
            task.status == TaskStatus.DONE
            and self.nzm_project_dir is not None
            and task.output_paths
            and task.task_id not in self._registered_nzm_tasks
        ):
            self._registered_nzm_tasks.add(task.task_id)
            self.save_nzm_project(task.output_paths[0], title=task.title)

    def _clear_finished_cards(self) -> None:
        to_remove = [
            tid
            for tid, card in self._cards.items()
            if card._task.status in (TaskStatus.DONE, TaskStatus.CANCELLED)
        ]
        for tid in to_remove:
            card = self._cards.pop(tid)
            self.queue_layout.removeWidget(card)
            card.deleteLater()
        if not self._cards:
            self.lbl_empty.show()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self.download_manager.shutdown()
        super().closeEvent(event)
