"""Cửa sổ chính nZ TranslateVideo."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import json
import time
from dataclasses import asdict

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtGui import QAction, QColor, QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QDialog, QDialogButtonBox, QMainWindow, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea, QSlider, QSpinBox, QSplitter, QTableWidget,
                               QTableWidgetItem, QTabWidget, QToolBar, QVBoxLayout, QWidget)

from .. import APP_NAME, APP_VERSION, covers as covers_mod, media, nzm_render, pipeline, proc, progress, script as script_mod, sublayout, subs, translate
from ..project import COVER_EXPAND_DEFAULT, Cover, Project, Segment, expand_rect
from .frame_view import FrameView
from .timeline import TimelineWidget
from .workers import Task

TONES = [("goc", "Gốc"), ("tram", "Trầm"), ("ratram", "Rất trầm"), ("cao", "Cao"), ("ratcao", "Rất cao"),
         ("am", "Ấm áp"), ("mami", "Ma mị")]
DEFAULT_VOICE = "ngoc_huyen"
COVER_COLS = ["#", "X", "Y", "Rộng", "Cao", "Từ (s)", "Đến (s)", "Kiểu", "Màu", "Luôn hiện", "Nới"]
COL_ALWAYS, COL_PAD = 9, 10


def fmt_time(t: float) -> str:
    m, s = divmod(max(0.0, t), 60)
    return f"{int(m):02d}:{s:05.2f}"


def parse_float(txt: str, default: float) -> float:
    try:
        return float(txt.strip().replace(",", "."))
    except ValueError:
        return default


def cover_row(c: Cover) -> list[str]:
    end = "" if c.end >= 1e8 else f"{c.end:.2f}"
    return [str(c.id), str(c.x), str(c.y), str(c.w), str(c.h), f"{c.start:.2f}", end, c.mode, c.color]


class _CollapsibleSection(QWidget):
    """Nhóm cài đặt có thể thu gọn / mở ra (tab menu ẩn hiện) để tiết kiệm chỗ cho khung xem & Timeline."""

    def __init__(self, title: str, collapsed: bool = True, parent=None) -> None:
        super().__init__(parent)
        self._title = title
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(3)
        self.btn = QPushButton()
        self.btn.setProperty("sectionToggle", True)
        self.btn.setCheckable(True)
        self.btn.setChecked(not collapsed)
        v.addWidget(self.btn)
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(6, 4, 6, 4)
        self.body_layout.setSpacing(4)
        v.addWidget(self.body)
        self.btn.toggled.connect(self._sync)
        self._sync(not collapsed)

    def _sync(self, expanded: bool) -> None:
        self.body.setVisible(expanded)
        self.btn.setText(f"{'▾' if expanded else '▸'} {self._title}")

    def set_title(self, title: str) -> None:
        self._title = title
        self._sync(self.btn.isChecked())

    def set_expanded(self, on: bool) -> None:
        self.btn.setChecked(on)


class RunAllDialog(QDialog):
    """Hộp "Chạy trọn gói": gom tuỳ chọn của bước 1–4 để chỉnh một lần, bấm Xác nhận mới bắt đầu."""

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win)
        self.setWindowTitle("Chạy trọn gói — chỉnh trước khi bắt đầu")
        self.setMinimumWidth(560)
        s = win.proj.settings
        v = QVBoxLayout(self)

        def clone(src: QComboBox, cur) -> QComboBox:
            c = QComboBox()
            for i in range(src.count()):
                c.addItem(src.itemText(i), src.itemData(i))
            c.setCurrentIndex(max(0, c.findData(cur)))
            return c

        def spin(lo, hi, step, val, suffix=""):
            w = QDoubleSpinBox()
            w.setRange(lo, hi)
            w.setSingleStep(step)
            w.setValue(val)
            if suffix:
                w.setSuffix(suffix)
            return w

        g_mode = QGroupBox("Chọn việc cần làm (1 hoặc nhiều)")
        ml = QHBoxLayout(g_mode)
        self.do_covers = QCheckBox("Xoá / che chữ")
        self.do_covers.setChecked(s.get("with_covers", True))
        self.do_subs = QCheckBox("Dịch && gắn phụ đề")
        self.do_subs.setChecked(s.get("with_subs", True))
        self.do_voice = QCheckBox("Đổi giọng (lồng giọng Việt)")
        self.do_voice.setChecked(s.get("with_voice", True))
        for cb in (self.do_covers, self.do_subs, self.do_voice):
            ml.addWidget(cb)
        v.addWidget(g_mode)

        g = QGroupBox("1 · Lấy câu nguồn")
        self._grp_source = g
        f = QFormLayout(g)
        self.source = clone(win.source, s.get("source", "ocr"))
        self.lang = QComboBox()
        self.lang.setEditable(True)
        self.lang.addItems(["zh", "en", "ja", "ko", "vi"])
        self.lang.setCurrentText(s.get("language", "zh"))
        self.ocr_interval = spin(0.1, 5.0, 0.1, s.get("ocr_interval", 0.2), " giây")
        f.addRow("Lấy câu từ:", self.source)
        f.addRow("Ngôn ngữ nói:", self.lang)
        f.addRow("Quét chữ mỗi:", self.ocr_interval)
        v.addWidget(g)

        g = QGroupBox("2 · Dịch")
        self._grp_trans = g
        f = QFormLayout(g)
        self.style = clone(win.trans_style, s.get("style", translate.DEFAULT_STYLE))
        self.context = QPlainTextEdit(s.get("context", ""))
        self.context.setMaximumHeight(60)
        self.context.setPlaceholderText("Bối cảnh/thể loại để dịch đúng ngữ cảnh (bỏ trống nếu không cần)")
        self.use_scene = QCheckBox("Cho AI xem vài khung hình để hiểu cảnh khi dịch")
        self.use_scene.setChecked(s.get("use_scene", True))
        f.addRow("Phong cách:", self.style)
        f.addRow("Ngữ cảnh:", self.context)
        f.addRow("", self.use_scene)
        v.addWidget(g)

        g = QGroupBox("3 · Giọng đọc")
        self._grp_voice = g
        f = QFormLayout(g)
        self.voice = clone(win.voice, s.get("voice", DEFAULT_VOICE))
        self.tone = clone(win.tone, s.get("tone", "goc"))
        self.speed = spin(0.5, 2.0, 0.05, s.get("speed", 1.0))
        self.auto_shorten = QCheckBox("Tự nhờ AI rút gọn câu đọc không kịp khung thời gian")
        self.auto_shorten.setChecked(s.get("auto_shorten", True))
        f.addRow("Giọng:", self.voice)
        f.addRow("Sắc thái:", self.tone)
        f.addRow("Tốc độ:", self.speed)
        f.addRow("", self.auto_shorten)
        v.addWidget(g)

        g = QGroupBox("4 · Che chữ Trung")
        self._grp_covers = g
        f = QFormLayout(g)
        self.detect = QCheckBox("Quét và che chữ Trung trong video")
        self.detect.setChecked(s.get("detect_covers", True))
        self.scope = clone(win.cover_scope, s.get("cover_scope", "bottom"))
        self.cover_interval = spin(0.1, 5.0, 0.1, s.get("cover_interval", 0.2), " giây")
        self.cover_expand = QSpinBox()
        self.cover_expand.setRange(0, 60)
        self.cover_expand.setValue(int(s.get("cover_expand", COVER_EXPAND_DEFAULT)))
        self.cover_expand.setSuffix(" px")
        self.full_scan = QCheckBox("Quét đầy đủ (chậm hơn; bắt chữ nhỏ, font lạ, chữ không viền)")
        self.full_scan.setChecked(s.get("full_scan", False))
        f.addRow("", self.detect)
        f.addRow("Phạm vi:", self.scope)
        f.addRow("Quét mỗi:", self.cover_interval)
        f.addRow("Mở rộng vùng:", self.cover_expand)
        f.addRow("", self.full_scan)
        v.addWidget(g)

        note = QLabel("Làm xong bước chuẩn bị, app sẽ DỪNG để bạn kiểm tra câu dịch, vùng che chữ và vị trí phụ đề; "
                      "bấm “Tiếp tục dựng” thì mới dựng video (bước 5).")
        note.setWordWrap(True)
        note.setStyleSheet("color:#8a93a6")
        v.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self._ok_btn = bb.button(QDialogButtonBox.StandardButton.Ok)
        self._ok_btn.setText("Xác nhận và bắt đầu")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        for cb in (self.do_covers, self.do_subs, self.do_voice):
            cb.toggled.connect(self._sync_groups)
        self._sync_groups()

    def _sync_groups(self) -> None:
        cov, sub, voi = self.do_covers.isChecked(), self.do_subs.isChecked(), self.do_voice.isChecked()
        need_text = sub or voi
        self._grp_source.setEnabled(need_text)
        self._grp_trans.setEnabled(need_text)
        self._grp_voice.setEnabled(voi)
        self._grp_covers.setEnabled(cov)
        self._ok_btn.setEnabled(cov or sub or voi)

    def values(self) -> dict:
        cov, sub, voi = self.do_covers.isChecked(), self.do_subs.isChecked(), self.do_voice.isChecked()
        return dict(source=self.source.currentData(), language=self.lang.currentText().strip() or "zh",
                    ocr_interval=self.ocr_interval.value(), style=self.style.currentData() or translate.DEFAULT_STYLE,
                    context=self.context.toPlainText().strip(), use_scene=self.use_scene.isChecked(),
                    voice=self.voice.currentData() or DEFAULT_VOICE, tone=self.tone.currentData(), speed=self.speed.value(),
                    auto_shorten=self.auto_shorten.isChecked(),
                    with_covers=cov, with_subs=sub, with_voice=voi,
                    detect_covers=self.detect.isChecked() if cov else False,
                    cover_scope=self.scope.currentData(), cover_interval=self.cover_interval.value(),
                    cover_expand=self.cover_expand.value(), full_scan=self.full_scan.isChecked())


class MainWindow(QMainWindow):
    DEFAULT_COVER_LEN = 1.0

    def __init__(self, video: str | None = None, nzm_project: str | Path | None = None):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {APP_VERSION}")
        self.resize(1420, 880)
        self.proj: Project | None = None
        self.nzm_project_dir: Path | None = None
        self.task: Task | None = None
        self._silent_task: Task | None = None
        self._loading = False
        self._frame_cache: dict[int, str] = {}
        self._voices_loaded = False
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(QAudioOutput(self))
        self._dur = 0.0
        self._cur_t = 0.0
        self._tl_sel: tuple[str, int | None] = ("", None)
        self._live_active_covers: tuple[int, ...] | None = None
        self._pinned_cover_id: int | None = None
        self._undo: list[str] = []
        self._redo: list[str] = []
        self._undo_key = ""
        self._undo_t = 0.0
        self._stage = 0
        self._chain = False
        self._frame_timer = QTimer(self)
        self._frame_timer.setSingleShot(True)
        self._frame_timer.setInterval(120)
        self._frame_timer.timeout.connect(self._refresh_frame)
        self._build_ui()
        # Phát video ngay trong khung xem (hình + tiếng gốc), vùng che & phụ đề Việt chạy theo thời gian
        self._live = False
        self._play_stop_at: float | None = None
        self._play_seek_target: float | None = None
        self._play_seek_deadline: float = 0.0
        self._log_dlg: QDialog | None = None
        self._log_dlg_edit: QPlainTextEdit | None = None
        self._vaudio = QAudioOutput(self)
        self._vaudio.setVolume(0.8)
        self._vplayer = QMediaPlayer(self)
        self._vplayer.setAudioOutput(self._vaudio)
        self._vplayer.setVideoOutput(self.view.video_item)
        self._vplayer.positionChanged.connect(self._on_vpos)
        self._vplayer.playbackStateChanged.connect(self._on_vstate)
        self._vplayer.errorOccurred.connect(lambda _e, msg: self.log.appendPlainText(f"(Phát video: {msg})"))
        # Giọng Việt của từng câu phát chồng lên video, đúng lúc câu bắt đầu
        self._voice_audio = QAudioOutput(self)
        self._voice_audio.setVolume(1.0)
        self._voice = QMediaPlayer(self)
        self._voice.setAudioOutput(self._voice_audio)
        self._voice_key = None
        self.size.valueChanged.connect(self._on_sub_style)
        self.font.currentTextChanged.connect(lambda _t: self._on_sub_style())
        self.sub_pos.currentIndexChanged.connect(lambda _i: self._on_sub_layout())
        for _sp in (self.sub_x, self.sub_y, self.sub_wd):
            _sp.valueChanged.connect(lambda _v: self._on_sub_layout())
        self.view.sub_moved.connect(self._on_sub_dragged)
        QShortcut(QKeySequence(Qt.Key.Key_Space), self, activated=self._on_space)
        QShortcut(QKeySequence("["), self, activated=self._shortcut_set_start)
        QShortcut(QKeySequence("]"), self, activated=self._shortcut_set_end)
        QShortcut(QKeySequence(","), self, activated=lambda: self._step_frame(-1))
        QShortcut(QKeySequence("."), self, activated=lambda: self._step_frame(1))
        self._set_enabled(False)
        if nzm_project:
            self.open_nzm_project(nzm_project)
        elif video:
            self.open_video(video)
        else:
            self._refresh_frame()

    # ================= dựng giao diện =================
    def _build_ui(self) -> None:
        tb = QToolBar("Chính")
        tb.setMovable(False)
        self.addToolBar(tb)
        self.act_open = QAction("📂 Mở video", self, triggered=self.choose_video)
        self.act_save = QAction("💾 Lưu", self, triggered=self.save_project)
        self.act_open_nzm = QAction("📦 Mở .nzmproject", self, triggered=self.choose_nzm_project)
        self.act_save_nzm = QAction("💾 Lưu .nzmproject", self, triggered=lambda: self.save_nzm_project())
        self.act_all = QAction("▶ Chạy trọn gói", self, triggered=self.run_all)
        self.act_open_out = QAction("🎬 Mở video kết quả", self, triggered=self.open_output)
        self.act_batch = QAction("📚 Hàng đợi…", self, triggered=self.run_batch)
        self.act_stop = QAction("⏹ Dừng", self, triggered=self.stop_task)
        self.act_undo = QAction("↶ Hoàn tác", self, triggered=self.undo)
        self.act_redo = QAction("↷ Làm lại", self, triggered=self.redo)
        self.act_panel = QAction("◧ Bảng", self)
        self.act_panel.setCheckable(True)
        self.act_panel.setChecked(True)
        self.act_panel.setToolTip("Ẩn / hiện bảng công cụ bên phải để mở rộng khung xem")
        self.act_panel.toggled.connect(self.set_right_panel_visible)
        self.act_log = QAction("📋 Nhật ký", self, triggered=self.show_wide_log)
        self.act_log.setToolTip("Mở cửa sổ nhật ký rộng để theo dõi chi tiết")
        self.act_undo.setShortcut(QKeySequence.StandardKey.Undo)
        self.act_redo.setShortcut(QKeySequence.StandardKey.Redo)
        self.act_stop.setEnabled(False)
        for a in (self.act_open, self.act_save, self.act_open_nzm, self.act_save_nzm, self.act_all, self.act_batch, self.act_stop):
            tb.addAction(a)
        tb.addSeparator()
        for a in (self.act_undo, self.act_redo, self.act_open_out):
            tb.addAction(a)
        tb.addSeparator()
        tb.addAction(self.act_panel)
        tb.addAction(self.act_log)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(6, 4, 4, 2)
        lv.setSpacing(3)
        self.view = FrameView()
        self.view.setMinimumSize(360, 200)
        self.view.rect_drawn.connect(self.on_rect_drawn)
        self.view.cover_moved.connect(self.on_cover_moved)
        self.view.cover_resized.connect(self.on_cover_resized)
        self.view.cover_clicked.connect(self.select_cover)
        lv.addWidget(self.view, 1)

        # Thanh tua nhanh + đồng hồ thời gian kiểu CapCut
        scrub_row = QHBoxLayout()
        scrub_row.setContentsMargins(2, 0, 2, 0)
        scrub_row.setSpacing(8)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.valueChanged.connect(self._on_slider)
        self.time_lbl = QLabel("00:00.00 / 00:00.00")
        self.time_lbl.setStyleSheet("font-family: Consolas, monospace; font-size: 12px; color: #cbd5e1;")
        scrub_row.addWidget(self.slider, 1)
        scrub_row.addWidget(self.time_lbl)
        lv.addLayout(scrub_row)

        # Thanh điều khiển phát video kiểu CapCut
        pbar = QWidget()
        pbar.setObjectName("playerBar")
        row = QHBoxLayout(pbar)
        row.setContentsMargins(6, 4, 6, 4)
        row.setSpacing(6)
        self.btn_step_back = QPushButton("◀ 1f")
        self.btn_step_back.setProperty("compact", True)
        self.btn_step_back.setFixedWidth(52)
        self.btn_step_back.setToolTip("Lùi 1 khung hình (phím ,)")
        self.btn_step_back.clicked.connect(lambda: self._step_frame(-1))
        self.btn_play = QPushButton("▶ Phát")
        self.btn_play.setFixedWidth(84)
        self.btn_play.setToolTip("Phát / dừng video (phím Space). Khi dừng, khung xem hiện đúng hình tại vị trí đó để vẽ vùng che.")
        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_step_fwd = QPushButton("1f ▶")
        self.btn_step_fwd.setProperty("compact", True)
        self.btn_step_fwd.setFixedWidth(52)
        self.btn_step_fwd.setToolTip("Tiến 1 khung hình (phím .)")
        self.btn_step_fwd.clicked.connect(lambda: self._step_frame(1))
        self.play_rate = QComboBox()
        self.play_rate.setFixedWidth(62)
        for rv, rlab in ((0.5, "0.5×"), (1.0, "1.0×"), (1.5, "1.5×"), (2.0, "2.0×")):
            self.play_rate.addItem(rlab, rv)
        self.play_rate.setCurrentIndex(1)
        self.play_rate.setToolTip("Tốc độ phát xem trước")
        self.play_rate.currentIndexChanged.connect(self._on_play_rate)
        self.chk_preview_erased = QCheckBox("👁 Xem đã che")
        self.chk_preview_erased.setToolTip("Bật để xem thử trực tiếp video đã xoá/che chữ ngay trên khung phát (0 giây chờ)")
        self.chk_preview_erased.toggled.connect(self._on_preview_erased)
        self.view_size = QDoubleSpinBox()
        self.view_size.setRange(2.0, 12.0)
        self.view_size.setSingleStep(0.2)
        self.view_size.setDecimals(1)
        self.view_size.setSuffix(" %")
        self.view_size.setFixedWidth(70)
        self.view_size.setToolTip("Cỡ chữ phụ đề (% chiều cao khung). Cùng giá trị với ô “Cỡ chữ” ở tab ④ nên video dựng ra đúng như đang thấy.")
        self.view_size.valueChanged.connect(lambda v: self.size.setValue(v))
        self.chk_vi_voice = QCheckBox("🔊 Giọng Việt")
        self.chk_vi_voice.setChecked(True)
        self.chk_vi_voice.setToolTip("Nghe giọng đọc Việt của từng câu khi phát video (gần đúng; nghe đúng bản dựng thì dùng “Xem thử 10 giây”).")
        row.addWidget(self.btn_step_back)
        row.addWidget(self.btn_play)
        row.addWidget(self.btn_step_fwd)
        row.addWidget(self.play_rate)
        row.addWidget(self.chk_preview_erased)
        row.addStretch(1)
        row.addWidget(QLabel("Cỡ chữ"))
        row.addWidget(self.view_size)
        row.addWidget(self.chk_vi_voice)
        lv.addWidget(pbar)
        hint = QLabel("Kéo trên hình để vẽ vùng che (mặc định 1s) · Phím: Space (phát), , / . (1 khung), [ / ] (Đặt Từ / Đến).")
        hint.setStyleSheet("color:#7e889b; font-size:11px;")
        lv.addWidget(hint)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._tab_text(), "① Dịch")
        self.tabs.addTab(self._tab_voice(), "② Giọng")
        self.tabs.addTab(self._tab_covers(), "③ Xoá chữ")
        self.tabs.addTab(self._tab_render(), "④ Dựng")
        self.tabs.currentChanged.connect(lambda _i: self._on_tab_changed())
        self.btn_hide_panel = QPushButton("▸ Ẩn")
        self.btn_hide_panel.setProperty("compact", True)
        self.btn_hide_panel.setToolTip("Thu gọn bảng điều khiển thành thanh menu dọc bên phải")
        self.btn_hide_panel.clicked.connect(lambda: self.set_right_panel_visible(False))
        self.tabs.setCornerWidget(self.btn_hide_panel, Qt.Corner.TopRightCorner)

        # Ô Log thu gọn đặt ở đáy cột phải (dành toàn bộ phần dưới cho Timeline)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setObjectName("log")
        self.log.setMaximumBlockCount(3000)
        self.log.setFixedHeight(54)
        self.log.textChanged.connect(self._sync_wide_log)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(14)
        self.btn_wide_log = QPushButton("⤢ Show rộng")
        self.btn_wide_log.setProperty("compact", True)
        self.btn_wide_log.setToolTip("Mở cửa sổ nhật ký lớn để đọc dễ hơn")
        self.btn_wide_log.clicked.connect(self.show_wide_log)

        self.mini_log_box = QWidget()
        self.mini_log_box.setObjectName("miniLogBox")
        ml = QVBoxLayout(self.mini_log_box)
        ml.setContentsMargins(4, 3, 4, 3)
        ml.setSpacing(3)
        pr_row = QHBoxLayout()
        pr_row.setContentsMargins(0, 0, 0, 0)
        pr_row.setSpacing(4)
        pr_row.addWidget(self.progress, 1)
        pr_row.addWidget(self.btn_wide_log)
        ml.addLayout(pr_row)
        ml.addWidget(self.log)

        self.right_panel = QWidget()
        rp = QVBoxLayout(self.right_panel)
        rp.setContentsMargins(0, 4, 4, 2)
        rp.setSpacing(4)
        rp.addWidget(self.tabs, 1)
        rp.addWidget(self.mini_log_box)

        # Thanh menu tab thu gọn khi ẩn bảng bên phải
        self.side_rail = QWidget()
        self.side_rail.setObjectName("sideRail")
        self.side_rail.setFixedWidth(34)
        self.side_rail.setVisible(False)
        sr = QVBoxLayout(self.side_rail)
        sr.setContentsMargins(3, 6, 3, 6)
        sr.setSpacing(4)
        self.btn_show_panel = QPushButton("◂")
        self.btn_show_panel.setProperty("railTab", True)
        self.btn_show_panel.setToolTip("Hiện lại bảng điều khiển")
        self.btn_show_panel.clicked.connect(lambda: self.set_right_panel_visible(True))
        sr.addWidget(self.btn_show_panel)
        self._rail_btns: list[QPushButton] = []
        for idx, (sym, tip) in enumerate((("①", "① Câu thoại & Dịch"), ("②", "② Giọng đọc"),
                                          ("③", "③ Xoá / che chữ"), ("④", "④ Dựng video"))):
            rb = QPushButton(sym)
            rb.setProperty("railTab", True)
            rb.setToolTip(tip)
            rb.clicked.connect(lambda _c=False, i=idx: self._open_rail_tab(i))
            sr.addWidget(rb)
            self._rail_btns.append(rb)
        sr.addStretch(1)
        self.btn_rail_log = QPushButton("📋")
        self.btn_rail_log.setProperty("railTab", True)
        self.btn_rail_log.setToolTip("Mở rộng nhật ký")
        self.btn_rail_log.clicked.connect(self.show_wide_log)
        sr.addWidget(self.btn_rail_log)

        top = QSplitter(Qt.Orientation.Horizontal)
        top.addWidget(left)
        top.addWidget(self.right_panel)
        top.setStretchFactor(0, 7)
        top.setStretchFactor(1, 4)
        top.setSizes([880, 440])

        top_host = QWidget()
        th = QHBoxLayout(top_host)
        th.setContentsMargins(0, 0, 0, 0)
        th.setSpacing(0)
        th.addWidget(top, 1)
        th.addWidget(self.side_rail)

        # Timeline nhiều layer kiểu CapCut + thanh công cụ vùng che tích hợp
        self.timeline = TimelineWidget(self)
        self.timeline.setMinimumHeight(210)
        self.timeline.seek_requested.connect(self._on_timeline_seek)
        self.timeline.edit_started.connect(self._on_timeline_edit_started)
        self.timeline.segment_selected.connect(self._on_timeline_seg_selected)
        self.timeline.cover_selected.connect(self._on_timeline_cover_selected)
        self.timeline.cover_play_requested.connect(self._on_timeline_cover_play)
        self.timeline.segment_time_changed.connect(self._on_timeline_seg_time)
        self.timeline.cover_time_changed.connect(self._on_timeline_cover_time)
        self.timeline.set_start_clicked.connect(self.timeline_set_start)
        self.timeline.set_end_clicked.connect(self.timeline_set_end)
        self.timeline.jump_start_clicked.connect(self.timeline_jump_start)
        self.timeline.jump_end_clicked.connect(self.timeline_jump_end)
        self.timeline.nudge_start_clicked.connect(self.timeline_nudge_start)
        self.timeline.nudge_end_clicked.connect(self.timeline_nudge_end)
        self.timeline.delete_clicked.connect(self.timeline_delete)
        self.cover_bar = self._build_cover_bar()
        self.timeline.set_cover_bar(self.cover_bar)

        main = QSplitter(Qt.Orientation.Vertical)
        main.addWidget(top_host)
        main.addWidget(self.timeline)
        main.setSizes([450, 390])
        main.setStretchFactor(0, 1)
        main.setStretchFactor(1, 1)
        self.setCentralWidget(main)
        self._sync_rail_active()
        self._sync_timeline_modes()
        self.statusBar().showMessage("Mở một video để bắt đầu")

    def _build_cover_bar(self) -> QWidget:
        """Thanh thao tác vùng che thu gọn, tích hợp ngay phía trên Timeline."""
        bar = QWidget()
        bar.setObjectName("coverBar")
        r = QHBoxLayout(bar)
        r.setContentsMargins(8, 2, 8, 2)
        r.setSpacing(5)
        lbl = QLabel("Vùng che:")
        lbl.setStyleSheet("color:#94a3b8; font-size:11px;")
        r.addWidget(lbl)
        self.cmb_cover_mode = QComboBox()
        for m in ("erase", "solid", "blur", "delogo", "logo"):
            self.cmb_cover_mode.addItem(m, m)
        self.cmb_cover_mode.setFixedWidth(74)
        self.cmb_cover_mode.setToolTip("Kiểu xoá/che của vùng đang chọn")
        self.cmb_cover_mode.currentIndexChanged.connect(self._on_cover_mode_changed)
        r.addWidget(self.cmb_cover_mode)

        self.btn_cover_always = QPushButton("∞ Luôn hiện")
        self.btn_cover_always.setCheckable(True)
        self.btn_cover_always.setToolTip("Bật/tắt xoá liên tục từ đầu đến cuối cho vùng đang chọn")
        self.btn_cover_always.clicked.connect(lambda ch: self.bulk_cover("always", ch))

        self.btn_cover_pad = QPushButton("Nới")
        self.btn_cover_pad.setCheckable(True)
        self.btn_cover_pad.setToolTip("Bật/tắt nới thời gian sớm/muộn cho vùng đang chọn")
        self.btn_cover_pad.clicked.connect(lambda ch: self.bulk_cover("pad", ch))

        self.btn_focus = QPushButton("📌 Vùng quét")
        self.btn_focus.setToolTip("Đánh dấu vùng đang chọn thành vùng chọn cố định để quét ẩn/hiện")
        self.btn_focus.clicked.connect(self.set_focus_from_selected)

        self.btn_expand_covers = QPushButton("⤢ +px")
        self.btn_expand_covers.setToolTip("Mở rộng kích thước vùng đang chọn thêm số pixel ở ô Mở rộng")
        self.btn_expand_covers.clicked.connect(self.expand_selected_covers)

        self.btn_track = QPushButton("🎯 Logo")
        self.btn_track.setToolTip("Dò vật chuyển động trong khoảng Từ–Đến của vùng đang chọn và dán logo kênh")
        self.btn_track.clicked.connect(self.track_selected)

        self.btn_clear_covers = QPushButton("Xoá hết")
        self.btn_clear_covers.setToolTip("Xoá tất cả vùng che hiện có")
        self.btn_clear_covers.clicked.connect(self.clear_covers)

        self.btn_preview_erase = QPushButton("▶ Thử xoá cả video")
        self.btn_preview_erase.setObjectName("accent")
        self.btn_preview_erase.setToolTip("Dựng bản nháp nhanh CHỈ xoá/che chữ trên toàn bộ video để kiểm tra trước khi build bản cuối.")
        self.btn_preview_erase.clicked.connect(self.step_preview_erase)

        for b in (self.btn_cover_always, self.btn_cover_pad, self.btn_focus,
                  self.btn_expand_covers, self.btn_track, self.btn_clear_covers, self.btn_preview_erase):
            b.setProperty("compact", True)
        for b in (self.btn_cover_always, self.btn_cover_pad, self.btn_focus,
                  self.btn_expand_covers, self.btn_track, self.btn_clear_covers):
            r.addWidget(b)
        r.addStretch(1)
        r.addWidget(self.btn_preview_erase)
        return bar

    def _tab_text(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(5)
        r = QHBoxLayout()
        r.setSpacing(5)
        self.btn_source = QPushButton("① Lấy câu nguồn")
        self.btn_translate = QPushButton("② Dịch sang tiếng Việt")
        self.btn_source.setProperty("compact", True)
        self.btn_translate.setProperty("compact", True)
        self.btn_source.clicked.connect(self.step_source)
        self.btn_translate.clicked.connect(self.step_translate)
        r.addWidget(self.btn_source)
        r.addWidget(self.btn_translate)
        v.addLayout(r)

        sec = _CollapsibleSection("⚙ Cài đặt nguồn & dịch", collapsed=True)
        f = QFormLayout()
        f.setContentsMargins(0, 0, 0, 0)
        f.setSpacing(4)
        self.source = QComboBox()
        self.source.addItem("Phụ đề Trung cứng (OCR)", "ocr")
        self.source.addItem("Nhận dạng giọng nói (Whisper)", "speech")
        self.lang = QComboBox()
        self.lang.setEditable(True)
        self.lang.addItems(["zh", "en", "ja", "ko", "vi"])
        self.ocr_interval = QDoubleSpinBox()
        self.ocr_interval.setRange(0.1, 5.0)
        self.ocr_interval.setSingleStep(0.1)
        self.ocr_interval.setValue(0.2)
        self.ocr_interval.setSuffix(" s")
        r_lang = QHBoxLayout()
        r_lang.setSpacing(4)
        r_lang.addWidget(self.lang, 1)
        r_lang.addWidget(QLabel("Mỗi:"))
        r_lang.addWidget(self.ocr_interval)
        self.trans_style = QComboBox()
        for k, label in translate.STYLES:
            self.trans_style.addItem(label, k)
        self.context = QPlainTextEdit()
        self.context.setPlaceholderText("Bối cảnh/thể loại để dịch đúng ngữ cảnh…")
        self.context.setMaximumHeight(48)
        self.overwrite = QCheckBox("Dịch lại cả câu đã có bản dịch")
        self.use_scene = QCheckBox("Cho AI xem vài khung hình hiểu cảnh")
        self.use_scene.setChecked(True)
        f.addRow("Nguồn:", self.source)
        f.addRow("Ngôn ngữ:", r_lang)
        f.addRow("Phong cách:", self.trans_style)
        f.addRow("Ngữ cảnh:", self.context)
        f.addRow("", self.use_scene)
        f.addRow("", self.overwrite)
        sec.body_layout.addLayout(f)
        v.addWidget(sec)

        self.seg_table = QTableWidget(0, 6)
        self.seg_table.setHorizontalHeaderLabels(["#", "Bắt đầu", "Kết thúc", "Tiếng Trung", "Tiếng Việt", "Bỏ qua"])
        h = self.seg_table.horizontalHeader()
        h.setSectionResizeMode(3, h.ResizeMode.Stretch)
        h.setSectionResizeMode(4, h.ResizeMode.Stretch)
        self.seg_table.verticalHeader().setVisible(False)
        self.seg_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.seg_table.setWordWrap(True)
        self.seg_table.itemChanged.connect(self.on_seg_changed)
        self.seg_table.itemSelectionChanged.connect(self.on_seg_selected)
        v.addWidget(self.seg_table, 1)
        r = QHBoxLayout()
        r.setSpacing(4)
        for text, tip, fn in (
            ("＋ Câu", "Thêm câu mới tại vị trí hiện tại", self.add_segment),
            ("🗑 Xoá", "Xoá câu đang chọn", self.del_segment),
            ("✎ Kịch bản…", "Nhập lời thoại tiếng Việt của tôi", self.edit_script),
            ("🔓 Mở khoá", "Cho phép dịch lại các câu đang chọn", self.unlock_segments),
        ):
            b = QPushButton(text)
            b.setProperty("compact", True)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            r.addWidget(b)
        v.addLayout(r)
        return w

    def _tab_voice(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(6)
        g = QGroupBox("Giọng đọc tiếng Việt (nZ VN Speker)")
        f = QFormLayout(g)
        f.setSpacing(4)
        self.voice = QComboBox()
        self.voice.addItem("Ngọc Huyền (nữ · Bắc · đọc tự nhiên)", DEFAULT_VOICE)
        self.btn_voices = QPushButton("↻")
        self.btn_voices.setProperty("compact", True)
        self.btn_voices.setFixedWidth(30)
        self.btn_voices.setToolTip("Tải danh sách giọng đọc")
        self.btn_voices.clicked.connect(lambda: self.load_voices())
        rv = QHBoxLayout()
        rv.setSpacing(4)
        rv.addWidget(self.voice, 1)
        rv.addWidget(self.btn_voices)
        self.tone = QComboBox()
        for k, n in TONES:
            self.tone.addItem(n, k)
        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.5, 2.0)
        self.speed.setSingleStep(0.05)
        self.speed.setValue(1.0)
        self.speed.setSuffix("×")
        rt = QHBoxLayout()
        rt.setSpacing(4)
        rt.addWidget(self.tone, 1)
        rt.addWidget(self.speed)
        f.addRow("Giọng:", rv)
        f.addRow("Sắc thái / Tốc:", rt)
        self.auto_shorten = QCheckBox("Tự nhờ AI rút gọn câu vượt khung")
        self.auto_shorten.setChecked(True)
        f.addRow("", self.auto_shorten)
        v.addWidget(g)
        r = QHBoxLayout()
        r.setSpacing(5)
        self.btn_speak = QPushButton("③ Tạo giọng đọc")
        self.btn_speak.setProperty("compact", True)
        self.btn_speak.clicked.connect(self.step_speak)
        self.btn_play_seg = QPushButton("▶ Nghe câu đang chọn")
        self.btn_play_seg.setProperty("compact", True)
        self.btn_play_seg.clicked.connect(self.play_selected)
        r.addWidget(self.btn_speak)
        r.addWidget(self.btn_play_seg)
        v.addLayout(r)
        self.voice_info = QLabel("")
        self.voice_info.setWordWrap(True)
        v.addWidget(self.voice_info)
        v.addStretch(1)
        return w

    def _tab_covers(self) -> QWidget:
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(6)
        r = QHBoxLayout()
        r.setSpacing(4)
        self.cover_scope = QComboBox()
        self.cover_scope.addItem("Các vùng đã chọn (chỉ dò giờ, giữ đúng khung)", "zones")
        self.cover_scope.addItem("Chỉ dải phụ đề phía dưới", "bottom")
        self.cover_scope.addItem("Mọi chữ chồng lên video (phụ đề, tiêu đề, logo)", "all")
        self.cover_scope.addItem("Cả chữ trong cảnh (biển hiệu, in trên áo...)", "every")
        self.cover_scope.addItem("Chỉ trong vùng tập trung (kiểu cũ)", "roi")
        self.cover_scope.setCurrentIndex(1)
        self.btn_detect = QPushButton("④ Quét chữ")
        self.btn_detect.setObjectName("primary")
        self.btn_detect.setProperty("compact", True)
        self.btn_detect.clicked.connect(self.step_covers)
        r.addWidget(self.cover_scope, 1)
        r.addWidget(self.btn_detect)
        v.addLayout(r)

        r2 = QHBoxLayout()
        r2.setSpacing(4)
        self.cover_interval = QDoubleSpinBox()
        self.cover_interval.setRange(0.1, 5.0)
        self.cover_interval.setSingleStep(0.1)
        self.cover_interval.setValue(0.2)
        self.cover_interval.setSuffix(" s")
        self.cover_interval.setFixedWidth(64)
        self.cover_interval.setToolTip("Chu kỳ quét khung hình (giây). Nhỏ hơn = bắt điểm đầu/cuối chính xác hơn.")
        self.cover_expand = QSpinBox()
        self.cover_expand.setRange(0, 60)
        self.cover_expand.setValue(COVER_EXPAND_DEFAULT)
        self.cover_expand.setSuffix(" px")
        self.cover_expand.setFixedWidth(68)
        self.cover_expand.setToolTip("Mở rộng thêm số pixel mỗi cạnh của vùng chọn/vùng che khi quét để không sót viền, bóng đổ chữ.")
        self.cover_expand.valueChanged.connect(lambda _v: self._show_focus())
        self.ocr_cpu = QCheckBox("Chỉ CPU")
        self.ocr_cpu.setToolTip("Bỏ chọn = tự dùng GPU qua DirectML nếu đã cài. Chỉ tick khi card đồ họa lỗi hoặc đang bận.")
        self.ocr_cpu.toggled.connect(self._apply_ocr_device)
        r2.addWidget(QLabel("Mỗi:"))
        r2.addWidget(self.cover_interval)
        r2.addWidget(QLabel("Nới hộp:"))
        r2.addWidget(self.cover_expand)
        r2.addStretch(1)
        r2.addWidget(self.ocr_cpu)
        v.addLayout(r2)

        # Vùng chọn cố định (thu gọn được)
        self.sec_zones = _CollapsibleSection("📌 Vùng quét cố định", collapsed=True)
        rz = QHBoxLayout()
        rz.setSpacing(4)
        self.focus_always = QCheckBox("Mặc định Luôn hiện")
        self.focus_always.setToolTip("Khi thêm vùng mới, tự bật Luôn hiện (xoá từ đầu đến cuối không cần dò thời gian).")
        self.btn_del_zone = QPushButton("Xoá")
        self.btn_del_zone.setProperty("compact", True)
        self.btn_del_zone.clicked.connect(self.del_zone)
        self.btn_clear_zones = QPushButton("Xoá hết")
        self.btn_clear_zones.setProperty("compact", True)
        self.btn_clear_zones.clicked.connect(self.clear_zones)
        rz.addWidget(self.focus_always, 1)
        rz.addWidget(self.btn_del_zone)
        rz.addWidget(self.btn_clear_zones)
        self.sec_zones.body_layout.addLayout(rz)
        self.zone_table = QTableWidget(0, 5)
        self.zone_table.setHorizontalHeaderLabels(["#", "Hộp (x, y, w×h)", "Khoảng (s)", "Kiểu", "Luôn hiện"])
        self.zone_table.verticalHeader().setVisible(False)
        self.zone_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.zone_table.setMaximumHeight(84)
        zh = self.zone_table.horizontalHeader()
        zh.setSectionResizeMode(1, zh.ResizeMode.Stretch)
        zh.setSectionResizeMode(2, zh.ResizeMode.ResizeToContents)
        self.zone_table.itemChanged.connect(self.on_zone_changed)
        self.sec_zones.body_layout.addWidget(self.zone_table)
        self.lbl_focus = QLabel("")
        self.lbl_focus.setWordWrap(True)
        self.lbl_focus.setStyleSheet("color:#38bdf8; font-size:11px;")
        self.sec_zones.body_layout.addWidget(self.lbl_focus)
        v.addWidget(self.sec_zones)

        # Tuỳ chọn quét & nới thời gian (thu gọn được)
        self.sec_cover_opts = _CollapsibleSection("⚙ Tuỳ chọn quét & nới thời gian", collapsed=True)
        from .. import nzm_scan
        re_eng = QHBoxLayout()
        re_eng.setSpacing(4)
        re_eng.addWidget(QLabel("Bộ đọc OCR:"))
        self.ocr_engine = QComboBox()
        for k, lbl in nzm_scan.OCR_ENGINES:
            self.ocr_engine.addItem(lbl, k)
        self.ocr_engine.setToolTip("Auto: tự dùng nzm GPU + WinRT/RapidOCR. WinRT OCR: cực nhanh (0 MB model thêm).")
        self.ocr_engine.currentIndexChanged.connect(self._apply_ocr_device)
        re_eng.addWidget(self.ocr_engine, 1)
        self.sec_cover_opts.body_layout.addLayout(re_eng)
        self.full_scan = QCheckBox("Quét đầy đủ (bắt chữ nhỏ, font lạ, chữ không viền)")
        self.full_scan.setToolTip("Tắt lọc màu viền và tăng độ nhạy OCR để không bỏ sót chữ nhỏ, chữ mảnh, font lạ.")
        self.sec_cover_opts.body_layout.addWidget(self.full_scan)
        rp = QHBoxLayout()
        rp.setSpacing(4)
        self.pad_before = QDoubleSpinBox()
        self.pad_after = QDoubleSpinBox()
        for sp, tip in ((self.pad_before, "Che sớm hơn lúc chữ hiện bao nhiêu giây"), (self.pad_after, "Che muộn hơn lúc chữ tắt bao nhiêu giây")):
            sp.setRange(0.0, 2.0)
            sp.setSingleStep(0.05)
            sp.setDecimals(2)
            sp.setSuffix(" s")
            sp.setValue(0.1)
            sp.setToolTip(tip)
            sp.valueChanged.connect(self._on_cover_pad_changed)
        rp.addWidget(QLabel("Nới sớm:"))
        rp.addWidget(self.pad_before)
        rp.addWidget(QLabel("Muộn:"))
        rp.addWidget(self.pad_after)
        rp.addStretch(1)
        self.sec_cover_opts.body_layout.addLayout(rp)
        v.addWidget(self.sec_cover_opts)

        tip = QLabel("Bảng toạ độ rườm rà đã được ẩn — vẽ trên hình (mặc định 1s) và chỉnh/xem trực tiếp bằng Timeline & thanh công cụ bên dưới.")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#7e889b; font-size:11px;")
        v.addWidget(tip)
        v.addStretch(1)

        # Giữ bảng vùng che ẩn để đồng bộ dữ liệu nội bộ & tương thích kiểm thử
        self.cover_table = QTableWidget(0, len(COVER_COLS), self)
        self.cover_table.setHorizontalHeaderLabels(COVER_COLS)
        self.cover_table.verticalHeader().setVisible(False)
        self.cover_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.cover_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.cover_table.itemChanged.connect(self.on_cover_changed)
        self.cover_table.itemSelectionChanged.connect(self.on_cover_selected)
        self.cover_table.currentCellChanged.connect(self._on_cover_cell_changed)
        self.cover_table.setVisible(False)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        return scroll

    def _tab_render(self) -> QWidget:
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(6)
        g_mode = QGroupBox("Thành phần khi dựng")
        ml = QHBoxLayout(g_mode)
        ml.setContentsMargins(6, 4, 6, 4)
        self.with_covers = QCheckBox("Xoá / che chữ")
        self.with_covers.setChecked(True)
        self.with_covers.setToolTip("Áp dụng các vùng xoá/che chữ Trung và logo khi dựng video")
        self.with_subs = QCheckBox("Phụ đề dịch")
        self.with_subs.setChecked(True)
        self.with_subs.setToolTip("Khắc phụ đề tiếng Việt đã dịch lên video")
        self.with_voice = QCheckBox("Giọng Việt")
        self.with_voice.setChecked(True)
        self.with_voice.setToolTip("Trộn giọng đọc tiếng Việt vào video")
        for cb in (self.with_covers, self.with_subs, self.with_voice):
            cb.toggled.connect(self._update_render_groups)
            ml.addWidget(cb)
        v.addWidget(g_mode)

        ra = QHBoxLayout()
        ra.setSpacing(6)
        ra.addWidget(QLabel("Tiếng gốc:"))
        self.keep = QComboBox()
        self.keep.addItem("Nhỏ tiếng gốc khi có giọng Việt", "duck")
        self.keep.addItem("Tiếng gốc nhỏ cố định", "low")
        self.keep.addItem("Bỏ giọng gốc, GIỮ NHẠC NỀN (AI)", "music")
        self.keep.addItem("Tắt hẳn tiếng gốc", "none")
        ra.addWidget(self.keep, 1)
        v.addLayout(ra)

        self.sec_subs = _CollapsibleSection("Phụ đề Việt (vị trí, phông, cỡ)", collapsed=True)
        self.grp_subs = self.sec_subs
        f = QFormLayout()
        f.setContentsMargins(0, 0, 0, 0)
        f.setSpacing(4)
        self.sub_pos = QComboBox()
        self.sub_pos.addItem("Tự động (vào vùng che ở dưới nếu có)", "auto")
        self.sub_pos.addItem("Giữa phía dưới", "bottom")
        self.sub_pos.addItem("Đúng vùng che chữ Trung", "cover")
        self.sub_pos.addItem("Tự chỉnh (kéo phụ đề trên khung hình)", "manual")
        self.font = QComboBox()
        self.font.setEditable(True)
        self.font.addItems(["Arial", "Segoe UI", "Tahoma", "Verdana", "Times New Roman"])
        self.size = QDoubleSpinBox()
        self.size.setRange(2.0, 12.0)
        self.size.setSingleStep(0.2)
        self.size.setValue(4.6)
        self.size.setSuffix(" %")
        self.sub_box = QCheckBox("Nền đen mờ sau chữ")
        f.addRow("Vị trí:", self.sub_pos)
        lay = QHBoxLayout()
        self.sub_x, self.sub_y, self.sub_wd = QDoubleSpinBox(), QDoubleSpinBox(), QDoubleSpinBox()
        for sp, lo, hi, tip in ((self.sub_x, 0.0, 100.0, "Tâm ngang của khối phụ đề (% chiều rộng khung)"),
                                (self.sub_y, 0.0, 100.0, "Tâm dọc của khối phụ đề (% chiều cao khung)"),
                                (self.sub_wd, 30.0, 95.0, "Độ rộng tối đa của khối phụ đề trước khi xuống dòng (% chiều rộng khung)")):
            sp.setRange(lo, hi)
            sp.setDecimals(1)
            sp.setSingleStep(0.5)
            sp.setSuffix(" %")
            sp.setToolTip(tip)
            lay.addWidget(sp)
        self.btn_sub_snap = QPushButton("Dán vào chữ Trung")
        self.btn_sub_snap.setProperty("compact", True)
        self.btn_sub_snap.setToolTip("Đặt phụ đề đúng giữa hàng chữ Trung đã che (rồi chỉnh tiếp bằng cách kéo)")
        self.btn_sub_snap.clicked.connect(self._snap_sub_to_cover)
        f.addRow("Ngang/dọc/rộng:", lay)
        f.addRow("", self.btn_sub_snap)
        f.addRow("Phông:", self.font)
        f.addRow("Cỡ chữ:", self.size)
        f.addRow("", self.sub_box)
        self.sec_subs.body_layout.addLayout(f)
        v.addWidget(self.sec_subs)

        self.sec_export = _CollapsibleSection("⚙ Xuất & mã hoá", collapsed=True)
        f = QFormLayout()
        f.setContentsMargins(0, 0, 0, 0)
        f.setSpacing(4)
        self.engine = QComboBox()
        self.engine.setToolTip(
            "Hiện tại: dựng bằng FFmpeg + ASS (hỗ trợ xem thử 10s và mọi codec).\n"
            "nzm mới: GPU VRAM một lượt (chỉ MP4 H.264)."
        )
        nzm_ok = nzm_render.available()
        for k, lab in nzm_render.ENGINES:
            self.engine.addItem(lab if (k != "nzm" or nzm_ok) else lab + " (chưa cài nzm)", k)
            if k == "nzm" and not nzm_ok:
                self.engine.model().item(self.engine.count() - 1).setEnabled(False)
        self.engine.setCurrentIndex(max(0, self.engine.findData(nzm_render.load_engine_pref())))
        self.engine.currentIndexChanged.connect(
            lambda _i: (not self._loading) and nzm_render.save_engine_pref(self.engine.currentData() or nzm_render.load_engine_pref())
        )
        self.encoder = QComboBox()
        self.encoder.addItem("Tự chọn (NVENC nếu có)", "auto")
        self.encoder.addItem("h264_nvenc (GPU NVIDIA)", "h264_nvenc")
        self.encoder.addItem("libx264 (CPU)", "libx264")
        self.quality = QSpinBox()
        self.quality.setRange(10, 35)
        self.quality.setValue(20)
        self.quality.setToolTip("Càng nhỏ càng nét, file càng nặng (nzm tự giữ bitrate tối thiểu ngang video gốc khi <= 22)")
        self.preset = QComboBox()
        self.preset.addItem("Nhanh (ưu tiên tốc độ dựng)", "fast")
        self.preset.addItem("Cân bằng (mặc định)", "balanced")
        self.preset.addItem("Nét cao (chậm hơn)", "quality")
        self.preset.setCurrentIndex(1)
        self.preset.setToolTip("Tốc độ mã hoá FFmpeg (NVENC p3/p4/p5 hoặc libx264 veryfast/faster/medium)")
        self.out_edit = QPlainTextEdit()
        self.out_edit.setMaximumHeight(30)
        self.out_edit.setPlaceholderText("Mặc định: <tên video>_vi.mp4")
        f.addRow("Bộ dựng:", self.engine)
        f.addRow("Mã hóa:", self.encoder)
        f.addRow("Chất lượng:", self.quality)
        f.addRow("Tốc độ:", self.preset)
        f.addRow("File xuất:", self.out_edit)
        self.sec_export.body_layout.addLayout(f)
        v.addWidget(self.sec_export)

        r = QHBoxLayout()
        r.setSpacing(4)
        self.btn_preview = QPushButton("👁 10s")
        self.btn_preview.setProperty("compact", True)
        self.btn_preview.setToolTip("Dựng thử 10 giây từ vị trí kim phát hiện tại")
        self.btn_preview.clicked.connect(self.step_preview)
        self.btn_preview_erase_r = QPushButton("▶ Thử xoá")
        self.btn_preview_erase_r.setObjectName("accent")
        self.btn_preview_erase_r.setProperty("compact", True)
        self.btn_preview_erase_r.setToolTip("Dựng bản nháp nhanh CHỈ xoá chữ trên toàn bộ video để kiểm tra trước khi build bản cuối.")
        self.btn_preview_erase_r.clicked.connect(self.step_preview_erase)
        self.btn_render = QPushButton("⑤ Dựng video")
        self.btn_render.setObjectName("primary")
        self.btn_render.setProperty("compact", True)
        self.btn_render.clicked.connect(self.step_render)
        r.addWidget(self.btn_preview)
        r.addWidget(self.btn_preview_erase_r)
        r.addWidget(self.btn_render, 1)
        v.addLayout(r)
        v.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        return scroll

    # ================= dự án =================
    def _set_enabled(self, on: bool) -> None:
        for w in (self.tabs, self.slider, self.btn_play, self.btn_step_back, self.btn_step_fwd,
                  self.play_rate, self.chk_preview_erased, self.timeline):
            w.setEnabled(on)
        for a in (self.act_save, self.act_all, self.act_open_out):
            a.setEnabled(on)

    def choose_video(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Chọn video", "", "Video (*.mp4 *.mov *.mkv *.avi *.webm *.flv);;Tất cả (*.*)")
        if f:
            self.open_video(f)

    def open_video(self, path: str) -> None:
        if self.proj:
            self.save_project()
        try:
            self.proj = Project.load_or_create(path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, APP_NAME, f"Không mở được video:\n{e}")
            return
        self._frame_cache.clear()
        self._end_live()
        self._cur_t = 0.0
        self._tl_sel = ("", None)
        self._live_active_covers = None
        self._pinned_cover_id = None
        self._vplayer.setSource(QUrl.fromLocalFile(str(Path(path).resolve())))
        self.setWindowTitle(f"{APP_NAME} — {Path(path).name}")
        self.slider.blockSignals(True)
        self.slider.setRange(0, max(1, int(self.proj.duration * 10)))
        self.slider.setValue(0)
        self.slider.blockSignals(False)
        self._update_time_label()
        self._load_settings()
        self._fill_segments()
        self._fill_covers()
        self._fill_zones()
        self._show_focus()
        self._set_enabled(True)
        self._refresh_timeline()
        self.timeline.fit_to_view()
        QTimer.singleShot(0, self.timeline.fit_to_view)
        self._refresh_frame()
        self.statusBar().showMessage(f"{self.proj.width}×{self.proj.height} · {self.proj.duration:.1f}s · dự án: {self.proj.dir}")
        if not self._voices_loaded:
            self.load_voices(silent=True)

    def _load_settings(self) -> None:
        s = self.proj.settings
        self._loading = True

        def pick(combo: QComboBox, val):
            i = combo.findData(val)
            if i >= 0:
                combo.setCurrentIndex(i)

        pick(self.source, s.get("source", "ocr"))
        self.lang.setCurrentText(s.get("language", "zh"))
        self.ocr_interval.setValue(s.get("ocr_interval", 0.2))
        pick(self.trans_style, s.get("style", translate.DEFAULT_STYLE))
        self.context.setPlainText(s.get("context", ""))
        pick(self.tone, s.get("tone", "goc"))
        self.speed.setValue(s.get("speed", 1.0))
        v = s.get("voice", DEFAULT_VOICE)
        if self.voice.findData(v) < 0:
            self.voice.addItem(v, v)
        pick(self.voice, v)
        self.with_covers.setChecked(s.get("with_covers", True))
        self.with_subs.setChecked(s.get("with_subs", True))
        self.with_voice.setChecked(s.get("with_voice", True))
        self._update_render_groups()
        pick(self.keep, s.get("keep_original", "duck"))
        pick(self.sub_pos, s.get("sub_position", "auto"))
        m = sublayout.manual_from_settings(s) or {"x": 0.5, "y": 0.9, "w": 0.9}
        for sp, v in ((self.sub_x, m["x"]), (self.sub_y, m["y"]), (self.sub_wd, m["w"])):
            sp.setValue(round(v * 100, 1))
        self._update_sub_enabled()
        self.font.setCurrentText(s.get("font", "Arial"))
        self.size.setValue(s.get("size_pct", 4.6))
        self.sub_box.setChecked(s.get("sub_box", False))
        pick(self.engine, s.get("engine", nzm_render.load_engine_pref()))
        pick(self.encoder, s.get("encoder", "auto"))
        self.quality.setValue(s.get("quality", 20))
        pick(self.preset, s.get("preset", "balanced"))
        self.out_edit.setPlainText(s.get("out", ""))
        self.cover_interval.setValue(s.get("cover_interval", 0.2))
        self.cover_expand.setValue(int(s.get("cover_expand", COVER_EXPAND_DEFAULT)))
        pick(self.cover_scope, s.get("cover_scope", "bottom"))
        self.full_scan.setChecked(bool(s.get("full_scan", False)))
        self.use_scene.setChecked(s.get("use_scene", True))
        self.auto_shorten.setChecked(s.get("auto_shorten", True))
        self.pad_before.setValue(s.get("cover_pad_before", 0.1))
        self.pad_after.setValue(s.get("cover_pad_after", 0.1))
        self.timeline.set_cover_pad(self.pad_before.value(), self.pad_after.value())
        self.view.set_cover_pad(self.pad_before.value(), self.pad_after.value())
        self.focus_always.setChecked(bool(s.get("scan_always", False)))
        pick(self.ocr_engine, s.get("ocr_engine", "auto"))
        self.ocr_cpu.setChecked(bool(s.get("ocr_cpu", False)))
        self._apply_ocr_device()
        self._loading = False

    def _apply_ocr_device(self, *_a) -> None:
        """Chọn thiết bị & bộ đọc OCR cho các tiến trình quét sau đó (mặc định tự dùng GPU nếu có)."""
        os.environ["NZTV_OCR_DEVICE"] = "cpu" if self.ocr_cpu.isChecked() else "auto"
        os.environ["NZTV_OCR_ENGINE"] = self.ocr_engine.currentData() or "auto"

    def _collect_settings(self) -> None:
        if self.proj:
            self.proj.settings.update(self._widget_settings())
            self.proj.settings["sub_manual"] = self._manual_dict()

    def _widget_settings(self) -> dict:
        return dict(
            source=self.source.currentData(), language=self.lang.currentText().strip() or "zh",
            ocr_interval=self.ocr_interval.value(), style=self.trans_style.currentData() or translate.DEFAULT_STYLE,
            context=self.context.toPlainText().strip(),
            tone=self.tone.currentData(), speed=self.speed.value(),
            voice=self.voice.currentData() or DEFAULT_VOICE,
            with_covers=self.with_covers.isChecked(), with_subs=self.with_subs.isChecked(),
            with_voice=self.with_voice.isChecked(),
            keep_original=self.keep.currentData(), sub_position=self.sub_pos.currentData(),
            font=self.font.currentText().strip() or "Arial", size_pct=self.size.value(),
            sub_box=self.sub_box.isChecked(), engine=self.engine.currentData() or nzm_render.load_engine_pref(),
            encoder=self.encoder.currentData(), quality=self.quality.value(),
            preset=self.preset.currentData() or "balanced",
            out=self.out_edit.toPlainText().strip(), cover_interval=self.cover_interval.value(),
            cover_expand=self.cover_expand.value(), full_scan=self.full_scan.isChecked(),
            cover_scope=self.cover_scope.currentData(), use_scene=self.use_scene.isChecked(),
            auto_shorten=self.auto_shorten.isChecked(),
            cover_pad_before=self.pad_before.value(), cover_pad_after=self.pad_after.value(),
            scan_always=self.focus_always.isChecked(), ocr_engine=self.ocr_engine.currentData() or "auto",
            ocr_cpu=self.ocr_cpu.isChecked())

    def choose_nzm_project(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Mở gói dự án *.nzmproject", str(self.nzm_project_dir or ""))
        if d:
            self.open_nzm_project(d)

    def open_nzm_project(self, project_dir: str | Path) -> bool:
        from .. import nzm_project_bridge as bridge
        from nz_media_sdk.project import PROJECT_FILENAME, NzmProject

        pdir = Path(project_dir)
        if pdir.name == PROJECT_FILENAME:
            pdir = pdir.parent
        nzm_proj = NzmProject.open(pdir)
        self.nzm_project_dir = pdir

        raw_sv = str(nzm_proj.artifacts.get("source_video") or "").strip()
        sv: Path | None = None
        if raw_sv:
            cand = Path(raw_sv)
            sv = cand if cand.is_absolute() else (pdir / cand).resolve()

        if sv is not None and sv.is_file():
            bridge.export_to_nztv(pdir, sv.with_name(sv.stem + ".nztv"))
            self.open_video(str(sv))
        else:
            nztv_dir = pdir / "cache" / "nztv_bridge.nztv"
            bridge.export_to_nztv(pdir, nztv_dir)
            self.proj = Project.load_dir(nztv_dir) if hasattr(Project, "load_dir") else Project(video=str(sv or nztv_dir / "video.mp4"), dir=nztv_dir)
            if not hasattr(Project, "load_dir"):
                raw_json = json.loads((nztv_dir / "project.json").read_text(encoding="utf-8-sig"))
                self.proj = Project.from_dict(raw_json, nztv_dir) if hasattr(Project, "from_dict") else self.proj
            self._load_settings()
            self._fill_segments()
            self._fill_covers()
            self._fill_zones()
            self._set_enabled(True)
            self._refresh_timeline()
            self._refresh_frame()

        self.setWindowTitle(f"{APP_NAME} — {pdir.name}")
        self.statusBar().showMessage(f"Đã mở .nzmproject: {pdir.name}", 4000)
        return True

    def save_nzm_project(self, project_dir: str | Path | None = None) -> Path | None:
        from .. import nzm_project_bridge as bridge

        target = Path(project_dir) if project_dir is not None else self.nzm_project_dir
        if target is None:
            d = QFileDialog.getExistingDirectory(self, "Chọn thư mục gói *.nzmproject để lưu", "")
            if not d:
                return None
            target = Path(d)
        if target.name == "project.json":
            target = target.parent
        if self.proj is None:
            return None
        self._collect_settings()
        self.proj.save()
        saved = bridge.sync_from_nztv(target, self.proj.dir)
        self.nzm_project_dir = target
        self.statusBar().showMessage(f"Đã lưu vào {target.name}", 3000)
        return saved

    def save_project(self) -> None:
        if self.proj:
            self._collect_settings()
            self.proj.save()
            if self.nzm_project_dir is not None:
                from .. import nzm_project_bridge as bridge

                bridge.sync_from_nztv(self.nzm_project_dir, self.proj.dir)
            self.statusBar().showMessage("Đã lưu dự án", 3000)

    def _reload_from_disk(self) -> None:
        """Các bước ghi thẳng vào project.json → nạp lại để hiển thị."""
        if not self.proj:
            return
        self.proj = Project.load(self.proj.video)
        self._fill_segments()
        self._fill_covers()
        self._fill_zones()
        self._show_focus()
        self._refresh_timeline()
        self._refresh_frame()

    # ================= chạy tác vụ nền =================
    def _run(self, title: str, fn, after=None, chain: bool = False, duration: float = 0.0) -> None:
        if self.task is not None or not self.proj:
            return
        self._pause_video()
        self._collect_settings()
        self._push_undo()   # để hoàn tác được kết quả của bước (vd dịch nhầm cả bảng)
        self.proj.save()
        self.log.appendPlainText(f"\n=== {title} ===")
        self._chain, self._stage, self._dur = chain, 0, duration or self.proj.duration
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        self.progress.setFormat(title + " — %p%")
        proc.reset()
        self._busy(True)
        self.task = Task(fn, self)
        self.task.log.connect(self._on_log)
        self.task.done.connect(lambda r: self._finished(title, "ok", "", r, after))
        self.task.failed.connect(lambda m: self._finished(title, "fail", m, None, after))
        self.task.cancelled.connect(lambda: self._finished(title, "stop", "", None, after))
        self.task.start()

    def _on_log(self, line: str) -> None:
        """Dòng log của tác vụ: cập nhật thanh tiến độ %, rồi ghi vào nhật ký (trừ dòng ffmpeg lặp liên tục)."""
        st = progress.stage_of(line)
        if st:
            self._stage = st
            self.progress.setFormat(f"[{st}/5] {progress.STAGE_NAMES.get(st, '')} — %p%")
        pr = progress.parse(line, self._dur)
        if pr:
            label, frac = pr
            if self._chain and self._stage:
                frac = progress.overall(self._stage, frac)
            self.progress.setValue(int(frac * 1000))
            self.statusBar().showMessage(f"{label}: {int(pr[1] * 100)}%")
        if not progress.is_noise(line):
            self.log.appendPlainText(line)

    def _finished(self, title: str, status: str, msg: str, result, after) -> None:
        t, self.task = self.task, None
        if t:
            t.wait()
            t.deleteLater()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self._busy(False)
        if status == "ok":
            self.log.appendPlainText(f"✓ {title}: xong")
            self.statusBar().showMessage(f"✓ {title}: xong", 5000)
        elif status == "stop":
            self.log.appendPlainText(f"⏹ {title}: đã dừng")
            self.statusBar().showMessage(f"⏹ {title}: đã dừng", 5000)
        else:
            self.log.appendPlainText(f"✗ {title}: LỖI — {msg}")
            QMessageBox.warning(self, title, msg)
        self._reload_from_disk()
        if status == "ok":
            w = (self.proj.settings.get("asr_quality") or {}).get("warning") if self.proj and title == "Lấy câu nguồn" else ""
            if w:
                QMessageBox.information(self, "Chất lượng nhận dạng", w)
            if after:
                after(result)

    def _busy(self, on: bool) -> None:
        for b in (self.btn_source, self.btn_translate, self.btn_speak, self.btn_detect, self.btn_render,
                  self.btn_voices, self.btn_preview, self.btn_preview_erase, self.btn_preview_erase_r,
                  self.btn_track, self.btn_focus, self.btn_expand_covers, self.btn_clear_covers):
            b.setEnabled(not on)
        for a in (self.act_all, self.act_open, self.act_batch, self.act_undo, self.act_redo):
            a.setEnabled(not on)
        self.act_stop.setEnabled(on)

    def stop_task(self) -> None:
        if self.task is not None:
            self.log.appendPlainText("⏹ Đang dừng…")
            proc.cancel()

    def _source_step(self, log) -> None:
        s = self.proj.settings
        if s.get("source", "ocr") == "ocr":
            pipeline.step_ocr_source(self.proj.video, s.get("ocr_interval", 0.2), log=log)
        else:
            pipeline.step_transcribe(self.proj.video, language=s.get("language", "zh"), log=log)

    def step_source(self) -> None:
        self._collect_settings()
        self._run("Lấy câu nguồn", self._source_step)

    def step_translate(self) -> None:
        self._collect_settings()
        s, video, over = self.proj.settings, self.proj.video, self.overwrite.isChecked()
        self._run("Dịch", lambda log: pipeline.step_translate(video, overwrite=over, context=s.get("context", ""),
                                                              use_scene=s.get("use_scene", False),
                                                              style=s.get("style", translate.DEFAULT_STYLE), log=log))

    def step_speak(self) -> None:
        self._collect_settings()
        s, video = self.proj.settings, self.proj.video
        self._run("Tạo giọng đọc", lambda log: pipeline.step_speak(video, s["voice"], s["tone"], s["speed"],
                                                                    s.get("auto_shorten", True), log=log),
                  after=lambda _r: self._show_voice_info())

    def step_covers(self) -> None:
        self._collect_settings()
        iv, video, scope = self.cover_interval.value(), self.proj.video, self.cover_scope.currentData()
        exp, full = self.cover_expand.value(), self.full_scan.isChecked()
        self._run("Quét chữ Trung", lambda log: pipeline.step_covers(video, interval=iv, scope=scope,
                                                                     full_scan=full, expand_px=exp, log=log))

    def _sync_timeline_modes(self) -> None:
        """Hiển thị đúng layer Timeline của chế độ (tab) đang chọn; ở tab Dựng hiện theo các mục được tích."""
        if not hasattr(self, "timeline") or not hasattr(self, "tabs"):
            return
        idx = self.tabs.currentIndex()
        if idx == 0:
            modes: tuple[str, ...] = ("sub",)
        elif idx == 1:
            modes = ("voice",)
        elif idx == 2:
            modes = ("cover",)
        else:
            m = []
            if self.with_subs.isChecked():
                m.append("sub")
            if self.with_voice.isChecked():
                m.append("voice")
            if self.with_covers.isChecked():
                m.append("cover")
            modes = tuple(m)
        self.timeline.set_visible_modes(modes)
        if hasattr(self, "cover_bar"):
            self.cover_bar.setVisible("cover" in modes)

    def _on_tab_changed(self) -> None:
        self._sync_timeline_modes()
        self._sync_rail_active()

    def _sync_rail_active(self) -> None:
        if not hasattr(self, "_rail_btns"):
            return
        cur = self.tabs.currentIndex()
        for i, b in enumerate(self._rail_btns):
            b.setProperty("active", i == cur)
            b.style().unpolish(b)
            b.style().polish(b)

    def set_right_panel_visible(self, visible: bool) -> None:
        vis = bool(visible)
        if hasattr(self, "right_panel"):
            self.right_panel.setVisible(vis)
        if hasattr(self, "side_rail"):
            self.side_rail.setVisible(not vis)
        if hasattr(self, "act_panel"):
            self.act_panel.blockSignals(True)
            self.act_panel.setChecked(vis)
            self.act_panel.blockSignals(False)
        self._sync_rail_active()

    def _open_rail_tab(self, idx: int) -> None:
        self.tabs.setCurrentIndex(idx)
        self.set_right_panel_visible(True)

    def _update_render_groups(self) -> None:
        if hasattr(self, "grp_subs"):
            self.grp_subs.setEnabled(self.with_subs.isChecked())
        self._sync_timeline_modes()

    def _check_render_selection(self, s: dict) -> bool:
        if s.get("with_covers", True) or s.get("with_subs", True) or s.get("with_voice", True):
            return True
        QMessageBox.information(self, APP_NAME,
                                "Chọn ít nhất 1 mục khi dựng: Xoá / che chữ, Gắn phụ đề dịch, hoặc Đổi giọng.")
        return False

    def _ensure_zones_applied_before_render(self) -> bool:
        """Nếu người dùng đã đánh dấu vùng chọn cố định nhưng quên bấm Quét (bảng vùng che đang trống), hỏi áp dụng ngay."""
        if not self.proj or not self.proj.settings.get("with_covers", True):
            return True
        zones = self.proj.scan_zones()
        if not zones or self.proj.covers:
            return True
        ans = QMessageBox.question(
            self, APP_NAME,
            f"Bạn đã đánh dấu {len(zones)} vùng chọn cố định nhưng chưa bấm Quét để tạo vùng che.\n\n"
            "Áp dụng ngay các vùng đã chọn (xoá toàn đoạn đã đặt, đã mở rộng biên) trước khi dựng?",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return False
        exp = self.cover_expand.value()
        for z in zones:
            ex, ey, ew, eh = expand_rect(z["x"], z["y"], z["w"], z["h"], exp, self.proj.width, self.proj.height)
            self.proj.covers.append(Cover(
                id=self.proj.next_cover_id(), x=ex, y=ey, w=ew, h=eh,
                start=z["start"], end=z["end"], mode=z["mode"], color=z.get("color") or "#000000",
                note=f"vùng chọn #{z['id']}" + (" (luôn hiện)" if z["always"] else ""),
                always=z["always"], fixed_box=True,
            ))
        self.proj.save()
        self._fill_covers()
        self._refresh_timeline()
        return True

    def step_render(self) -> None:
        self._collect_settings()
        if not self._check_render_selection(self.proj.settings):
            return
        if not self._ensure_zones_applied_before_render():
            return
        kw, video = pipeline.render_kwargs(self.proj.settings), self.proj.video
        self._run("Dựng video", lambda log: pipeline.step_render(video, log=log, **kw),
                  after=self._offer_open)

    def step_preview_erase(self) -> None:
        """Dựng thử nhanh phần xoá/che chữ trên CẢ VIDEO để kiểm tra chất lượng xoá trước khi build bản cuối."""
        self._collect_settings()
        if not self.proj:
            return
        if not self.proj.covers:
            if self.proj.scan_zones():
                if not self._ensure_zones_applied_before_render():
                    return
            else:
                QMessageBox.information(self, APP_NAME, "Chưa có vùng che/xoá chữ nào để xem thử.")
                return
        kw, video = pipeline.render_kwargs(self.proj.settings), self.proj.video
        self._run("Xem thử xoá chữ cả video", lambda log: pipeline.step_preview_erase(video, log=log, **kw),
                  after=lambda out: self.play_video(out))

    def step_preview(self) -> None:
        """Dựng thử 10 giây từ vị trí thanh kéo rồi phát ngay trong app."""
        self._collect_settings()
        if not self._check_render_selection(self.proj.settings):
            return
        kw, video = pipeline.render_kwargs(self.proj.settings), self.proj.video
        start = self._cur_t
        if kw["with_voice"] and not any(sg.audio and (self.proj.dir / sg.audio).is_file() for sg in self.proj.segments):
            self.log.appendPlainText("(Chưa tạo giọng đọc — xem thử sẽ không có giọng Việt)")
            kw["with_voice"] = False
            if kw["keep_original"] == "music":
                kw["keep_original"] = "none"
        kw.pop("out", None)
        self._run("Xem thử", lambda log: pipeline.step_preview(video, start, 10.0, log=log, **kw),
                  after=lambda out: self.play_video(out), duration=10.0)

    def run_all(self) -> None:
        """Chạy trọn gói: hộp chỉnh tuỳ chọn bước 1–4 → xác nhận → làm bước 1–4 → DỪNG cho người dùng kiểm tra → (bấm Tiếp tục) dựng."""
        if self.task is not None or not self.proj:
            return
        self._collect_settings()
        dlg = RunAllDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        vals = dlg.values()
        if vals["detect_covers"] and vals["cover_scope"] in ("roi", "zones") and not self.proj.scan_zones():
            QMessageBox.information(self, APP_NAME, "Phạm vi vùng chọn cố định cần đánh dấu vùng trước: vẽ một hoặc nhiều hộp lên chữ, "
                                    "chọn rồi bấm “📌 Đánh dấu vùng đang chọn → Vùng quét”, sau đó chạy lại.")
            return
        self.proj.settings.update(vals)
        self._load_settings()
        s, video = dict(self.proj.settings), self.proj.video
        self._run("Chuẩn bị (bước 1–4)", lambda log: pipeline.run_prepare(video, s, log=log),
                  after=lambda _r: self._ask_before_render(), chain=True)

    def _ask_before_render(self) -> None:
        """Bước 1–4 xong: hộp KHÔNG chặn cửa sổ chính để người dùng xem/sửa bảng câu, bảng vùng che, khung xem rồi mới cho dựng."""
        p = self.proj
        s = p.settings
        n_seg, n_cov = len(p.segments), len([c for c in p.covers if c.mode != "logo"])
        modes = [lbl for k, lbl in (("with_covers", "xoá/che chữ"), ("with_subs", "phụ đề dịch"), ("with_voice", "đổi giọng"))
                 if s.get(k, True)]
        mode_txt = " + ".join(modes) if modes else "không chọn mục nào"
        box = QMessageBox(self)
        box.setWindowTitle("Kiểm tra trước khi dựng")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(f"<b>Đã xong bước chuẩn bị.</b> {n_seg} câu, {n_cov} vùng che chữ.\nThành phần dựng: <b>{mode_txt}</b>.")
        box.setInformativeText("Hãy kiểm tra trước khi dựng: câu dịch (tab Câu), vùng che chữ (tab Che chữ, kéo thanh thời gian để "
                               "xem từng khung) và vị trí phụ đề. Cửa sổ chính vẫn thao tác được khi hộp này đang mở.\n\n"
                               "Bấm “Tiếp tục dựng” khi đã ổn. Nếu đóng hộp này, bạn có thể bấm “Dựng video” bất cứ lúc nào.")
        go = box.addButton("▶ Tiếp tục dựng", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Để tôi kiểm tra/chỉnh trước", QMessageBox.ButtonRole.RejectRole)
        box.setModal(False)
        box.buttonClicked.connect(lambda b: self._render_after_check() if b is go else None)
        self._pause_box = box   # giữ tham chiếu để hộp không bị thu hồi
        box.show()

    def _render_after_check(self) -> None:
        if self.task is not None or not self.proj:
            return
        self._collect_settings()
        if not self._check_render_selection(self.proj.settings):
            return
        kw, video = pipeline.render_kwargs(self.proj.settings), self.proj.video
        self._run("Dựng video", lambda log: pipeline.step_render(video, log=log, **kw),
                  after=self._offer_open, chain=True)

    def run_batch(self) -> None:
        if self.task is not None:
            return
        s = self._widget_settings()
        if not self._check_render_selection(s):
            return
        files, _ = QFileDialog.getOpenFileNames(self, "Chọn các video cần xử lý", "",
                                                "Video (*.mp4 *.mov *.mkv *.avi *.webm *.flv);;Tất cả (*.*)")
        if not files:
            return
        if self.proj:
            s["context"] = ""   # ngữ cảnh là của riêng video đang mở, không áp cho cả lô
        if QMessageBox.question(self, APP_NAME, f"Xử lý lần lượt {len(files)} video với cấu hình hiện tại "
                                "(nguồn câu, giọng, che chữ, âm thanh…)?\nMột video lỗi sẽ không làm dừng cả hàng đợi.") \
                != QMessageBox.StandardButton.Yes:
            return
        if not self.proj:  # _run cần một dự án để lưu/nạp lại; dùng video đầu tiên làm "dự án hiện tại"
            self.open_video(files[0])
        self._run("Hàng đợi", lambda log: pipeline.run_batch(files, s, log=log), after=self._batch_done, chain=True)

    def _batch_done(self, results) -> None:
        ok = [r for r in results if r[1] == "ok"]
        bad = [r for r in results if r[1] != "ok"]
        msg = f"Thành công {len(ok)}/{len(results)} video."
        if bad:
            msg += "\n\nKhông xong:\n" + "\n".join(f"• {Path(v).name}: {info[:120]}" for v, _s, info in bad)
        QMessageBox.information(self, "Hàng đợi", msg)

    def _offer_open(self, out) -> None:
        if out and QMessageBox.question(self, APP_NAME, f"Đã dựng xong:\n{out}\n\nXem video kết quả?") == QMessageBox.StandardButton.Yes:
            self.play_video(out)

    def open_output(self) -> None:
        if not self.proj:
            return
        out = Path(self.proj.settings.get("out") or Path(self.proj.video).with_name(Path(self.proj.video).stem + "_vi.mp4"))
        if out.is_file():
            self.play_video(out)
        else:
            QMessageBox.information(self, APP_NAME, "Chưa có video kết quả — hãy dựng video trước.")

    def play_video(self, path) -> None:
        """Trình phát ngay trong app (có âm thanh)."""
        dlg = QDialog(self)
        dlg.setWindowTitle(Path(str(path)).name)
        dlg.resize(900, 640)
        v = QVBoxLayout(dlg)
        vw = QVideoWidget()
        v.addWidget(vw, 1)
        player = QMediaPlayer(dlg)
        out = QAudioOutput(dlg)
        player.setAudioOutput(out)
        player.setVideoOutput(vw)
        player.setSource(QUrl.fromLocalFile(str(path)))
        row = QHBoxLayout()
        play = QPushButton("⏯ Phát / Tạm dừng")
        play.clicked.connect(lambda: player.pause() if player.playbackState() == QMediaPlayer.PlaybackState.PlayingState else player.play())
        pos = QSlider(Qt.Orientation.Horizontal)
        player.durationChanged.connect(lambda d: pos.setRange(0, d))
        player.positionChanged.connect(lambda p_: (pos.blockSignals(True), pos.setValue(p_), pos.blockSignals(False)))
        pos.sliderMoved.connect(player.setPosition)
        ext = QPushButton("Mở bằng trình phát khác")
        ext.clicked.connect(lambda: os.startfile(str(path)))  # noqa: S606
        row.addWidget(play)
        row.addWidget(pos, 1)
        row.addWidget(ext)
        v.addLayout(row)
        dlg.finished.connect(lambda _r: (player.stop(), player.setSource(QUrl())))
        player.play()
        dlg.exec()

    def load_voices(self, silent: bool = False) -> None:
        if self.task is not None:
            return
        cur = self.voice.currentData()

        def after(items):
            self.voice.blockSignals(True)
            self.voice.clear()
            for vid, label in items:
                self.voice.addItem(label, vid)
            self.voice.setCurrentIndex(max(0, self.voice.findData(cur or DEFAULT_VOICE)))
            self.voice.blockSignals(False)
            self._voices_loaded = True

        fn = lambda _log: pipeline.list_voices()  # noqa: E731
        if silent:  # nền, im lặng: nếu lỗi vẫn còn giọng mặc định
            t = Task(fn, self)
            t.done.connect(after)
            t.failed.connect(lambda _m: None)
            t.start()
            self._silent_task = t
        elif self.proj:
            self._run("Tải danh sách giọng", fn, after=after)

    # ================= hoàn tác / làm lại =================
    UNDO_MAX = 60

    def _snapshot(self) -> str:
        return json.dumps({
            "segments": [asdict(x) for x in self.proj.segments],
            "covers": [asdict(x) for x in self.proj.covers],
            "scan_zones": self.proj.scan_zones(),
        }, ensure_ascii=False)

    def _push_undo(self, key: str = "", coalesce: float = 0.0) -> None:
        """Lưu trạng thái TRƯỚC khi sửa. Cùng `key` trong `coalesce` giây (vd kéo ô che) chỉ tính một bước."""
        if not self.proj:
            return
        now = time.monotonic()
        if key and key == self._undo_key and now - self._undo_t < coalesce:
            self._undo_t = now
            return
        self._undo.append(self._snapshot())
        del self._undo[:-self.UNDO_MAX]
        self._redo.clear()
        self._undo_key, self._undo_t = key, now

    def _restore(self, snap: str) -> None:
        d = json.loads(snap)
        self.proj.segments = [Segment(**x) for x in d["segments"]]
        self.proj.covers = [Cover(**x) for x in d["covers"]]
        if "scan_zones" in d:
            self.proj.set_scan_zones(d["scan_zones"])
        self._fill_segments()
        self._fill_covers()
        self._fill_zones()
        self._show_focus()
        self._refresh_timeline()
        self._sync_cover_bar()
        self._frame_timer.start()

    def undo(self) -> None:
        if self.proj and self._undo and self.task is None:
            self._redo.append(self._snapshot())
            self._restore(self._undo.pop())
            self._undo_key = ""
            self.statusBar().showMessage("Đã hoàn tác", 2500)

    def redo(self) -> None:
        if self.proj and self._redo and self.task is None:
            self._undo.append(self._snapshot())
            self._restore(self._redo.pop())
            self._undo_key = ""
            self.statusBar().showMessage("Đã làm lại", 2500)

    # ================= bảng câu thoại =================
    def _fill_segments(self) -> None:
        self._loading = True
        t = self.seg_table
        t.setRowCount(0)
        for s in (self.proj.segments if self.proj else []):
            r = t.rowCount()
            t.insertRow(r)
            for c, txt in enumerate([str(s.id), f"{s.start:.2f}", f"{s.end:.2f}", s.zh, s.vi, ""]):
                it = QTableWidgetItem(txt)
                if c == 0:
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if c == 5:
                    it.setFlags((it.flags() & ~Qt.ItemFlag.ItemIsEditable) | Qt.ItemFlag.ItemIsUserCheckable)
                    it.setCheckState(Qt.CheckState.Checked if s.skip else Qt.CheckState.Unchecked)
                if s.locked and c == 4:
                    it.setForeground(QColor("#6fe39a"))
                    it.setToolTip("Lời thoại do bạn viết (đã khóa)")
                if s.overflow > 0.05 and c == 4:
                    it.setBackground(QColor("#4a2a2a"))
                    it.setToolTip(f"Giọng đọc vượt khung {s.overflow:.1f}s — nên rút gọn câu này")
                t.setItem(r, c, it)
        t.resizeRowsToContents()
        self._loading = False

    def on_seg_changed(self, it: QTableWidgetItem) -> None:
        if self._loading or not self.proj:
            return
        r, c = it.row(), it.column()
        self._push_undo()
        s = self.proj.segments[r]
        if c == 1:
            s.start = parse_float(it.text(), s.start)
        elif c == 2:
            s.end = max(parse_float(it.text(), s.end), s.start + 0.2)
        elif c == 3:
            s.zh = it.text()
        elif c == 4:
            if it.text() != s.vi:
                s.vi = it.text()
                s.audio = ""   # lời đổi → giọng đọc cũ không còn đúng
                s.locked = bool(s.vi.strip())  # tự viết → khóa, không để dịch lại đè mất
                self._loading = True   # đổi màu chữ cũng phát itemChanged — không để nó chạy lại logic sửa (làm hỏng hoàn tác)
                it.setForeground(QColor("#6fe39a") if s.locked else QColor("#dfe5ef"))
                self._loading = False
        elif c == 5:
            s.skip = it.checkState() == Qt.CheckState.Checked
        self.seg_table.resizeRowToContents(r)
        self._refresh_timeline()
        self._frame_timer.start()

    def on_seg_selected(self) -> None:
        rows = self.seg_table.selectionModel().selectedRows()
        if rows and self.proj:
            s = self.proj.segments[rows[0].row()]
            self._tl_sel = ("sub", s.id)
            self.timeline.set_selection("sub", s.id, f"Câu #{s.id} · {fmt_time(s.start)} → {fmt_time(s.end)}")
            if self.seg_table.hasFocus():
                self._set_time(s.start + 0.05)

    def _renumber_segments(self) -> None:
        self.proj.segments.sort(key=lambda s: s.start)
        for i, s in enumerate(self.proj.segments, 1):
            s.id = i
        self._fill_segments()
        self._refresh_timeline()

    def add_segment(self) -> None:
        if not self.proj:
            return
        t = self.slider.value() / 10
        self._push_undo()
        self.proj.segments.append(Segment(id=0, start=t, end=min(t + 2, self.proj.duration), zh="", vi=""))
        self._renumber_segments()

    def del_segment(self) -> None:
        if not self.proj:
            return
        self._push_undo()
        for r in sorted({i.row() for i in self.seg_table.selectedIndexes()}, reverse=True):
            del self.proj.segments[r]
        self._renumber_segments()
        self._frame_timer.start()

    def edit_script(self) -> None:
        """Hộp soạn lời thoại: mỗi dòng = một câu theo thứ tự; dòng thừa tạo câu mới."""
        if not self.proj:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Lời thoại của tôi")
        dlg.resize(620, 480)
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel("Mỗi dòng là lời thoại tiếng Việt của một câu, theo đúng thứ tự bảng. Dòng trống = giữ nguyên câu đó. "
                           "Viết thêm dòng ở cuối để tạo câu mới. Câu bạn đổi sẽ được khóa."))
        v.itemAt(0).widget().setWordWrap(True)
        ed = QPlainTextEdit()
        ed.setPlainText("\n".join(s.vi for s in self.proj.segments))
        v.addWidget(ed, 1)
        hint = QLabel("Gợi ý chữ gốc (để đối chiếu):\n" + "\n".join(f"{s.id}. {s.zh}" for s in self.proj.segments if s.zh))
        hint.setStyleSheet("color:#8a93a6")
        hint.setWordWrap(True)
        v.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self._push_undo()
        changed, added = script_mod.apply_script(self.proj.segments, ed.toPlainText(), self.proj.duration)
        self._fill_segments()
        self._frame_timer.start()
        self.statusBar().showMessage(f"Đã cập nhật {changed} câu, thêm {added} câu", 5000)

    def unlock_segments(self) -> None:
        if not self.proj:
            return
        rows = {i.row() for i in self.seg_table.selectedIndexes()}
        self._push_undo()
        for r in rows:
            self.proj.segments[r].locked = False
        self._fill_segments()
        self.statusBar().showMessage("Đã mở khóa — bấm “Dịch” để dịch lại các câu đó", 5000)

    def _show_voice_info(self) -> None:
        over = [s for s in self.proj.segments if s.overflow > 0.05]
        self.voice_info.setText("Tất cả câu đều vừa khung thời gian." if not over else
                                f"{len(over)} câu đọc vượt khung (đã tăng tốc tối đa): "
                                + ", ".join(f"#{s.id}" for s in over[:20]) + ". Nên rút gọn bản dịch các câu này (ô đỏ ở tab ①).")

    def play_selected(self) -> None:
        rows = self.seg_table.selectionModel().selectedRows()
        if not rows or not self.proj:
            QMessageBox.information(self, APP_NAME, "Chọn một câu ở tab ① trước.")
            return
        s = self.proj.segments[rows[0].row()]
        f = self.proj.dir / s.audio if s.audio else None
        if not f or not f.is_file():
            QMessageBox.information(self, APP_NAME, "Câu này chưa có giọng đọc — bấm “Tạo giọng đọc” trước.")
            return
        self._pause_video()
        self._player.setSource(QUrl.fromLocalFile(str(f)))
        self._player.play()

    # ================= bảng vùng che =================
    def _fill_covers(self) -> None:
        self._loading = True
        t = self.cover_table
        t.setRowCount(0)
        for c in (self.proj.covers if self.proj else []):
            r = t.rowCount()
            t.insertRow(r)
            for col, txt in enumerate(cover_row(c)):
                it = QTableWidgetItem(txt)
                if col == 0:
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                t.setItem(r, col, it)
            self._set_check_cells(r, c)
        self._loading = False
        self._sync_cover_bar()

    def _refresh_cover_row(self, r: int) -> None:
        self._loading = True
        for col, txt in enumerate(cover_row(self.proj.covers[r])):
            self.cover_table.item(r, col).setText(txt)
        self._set_check_cells(r, self.proj.covers[r])
        self._loading = False
        self._sync_cover_bar()

    def _set_check_cells(self, r: int, c: Cover) -> None:
        """Hai cột tích: “Luôn hiện” (= c.always) và “Nới” (= không phải c.nopad). Gọi khi `_loading` đang bật."""
        for col, on in ((COL_ALWAYS, c.always), (COL_PAD, not c.nopad)):
            it = self.cover_table.item(r, col)
            if it is None:
                it = QTableWidgetItem("")
                self.cover_table.setItem(r, col, it)
            it.setFlags((it.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsEditable)
            it.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def _selected_cover_rows(self) -> list[int]:
        """Các chỉ số dòng của vùng che đang chọn (ưu tiên bảng, không có thì lấy mục đang chọn trên Timeline)."""
        if not self.proj:
            return []
        rows = sorted({i.row() for i in self.cover_table.selectedIndexes()})
        if rows:
            return [r for r in rows if 0 <= r < len(self.proj.covers)]
        kind, iid = getattr(self, "_tl_sel", ("", None))
        if kind == "cover" and iid is not None:
            for r, c in enumerate(self.proj.covers):
                if c.id == iid:
                    return [r]
        return []

    def _sync_cover_bar(self) -> None:
        if not hasattr(self, "cmb_cover_mode"):
            return
        rows = self._selected_cover_rows()
        has = bool(self.proj and rows)
        for w in (self.cmb_cover_mode, self.btn_cover_always, self.btn_cover_pad,
                  self.btn_focus, self.btn_expand_covers, self.btn_track):
            w.setEnabled(has)
        if not has:
            self.btn_cover_pad.setText("Nới")
            self.btn_cover_pad.setToolTip("Bật/tắt nới thời gian sớm/muộn cho vùng đang chọn")
            for b in (self.btn_cover_always, self.btn_cover_pad):
                b.blockSignals(True)
                b.setChecked(False)
                b.blockSignals(False)
            return
        c = self.proj.covers[rows[0]]
        self.cmb_cover_mode.blockSignals(True)
        idx = self.cmb_cover_mode.findData(c.mode)
        if idx >= 0:
            self.cmb_cover_mode.setCurrentIndex(idx)
        self.cmb_cover_mode.blockSignals(False)
        self.btn_cover_always.blockSignals(True)
        self.btn_cover_always.setChecked(all(self.proj.covers[r].always for r in rows))
        self.btn_cover_always.blockSignals(False)
        pb, pa = self.pad_before.value(), self.pad_after.value()
        pad_on = all(not self.proj.covers[r].nopad for r in rows)
        skip_pad = all(self.proj.covers[r].always or self.proj.covers[r].mode == "logo" for r in rows)
        self.btn_cover_pad.blockSignals(True)
        self.btn_cover_pad.setChecked(pad_on)
        if skip_pad:
            self.btn_cover_pad.setText("Nới —")
            self.btn_cover_pad.setToolTip("Vùng “Luôn hiện” hoặc “logo” không áp dụng nới thời gian")
        elif pad_on:
            self.btn_cover_pad.setText(f"Nới ✓ (−{pb:g}/+{pa:g}s)")
            self.btn_cover_pad.setToolTip(f"Đang BẬT nới thời gian (−{pb:g}s sớm / +{pa:g}s muộn). Bấm để TẮT riêng cho vùng đang chọn.")
        else:
            self.btn_cover_pad.setText("Nới ✕ (Tắt)")
            self.btn_cover_pad.setToolTip(f"Đang TẮT nới thời gian cho vùng đang chọn. Bấm để BẬT lại (−{pb:g}s sớm / +{pa:g}s muộn).")
        self.btn_cover_pad.blockSignals(False)

    def _on_cover_mode_changed(self) -> None:
        if self._loading or not self.proj:
            return
        rows = self._selected_cover_rows()
        if not rows:
            return
        mode = self.cmb_cover_mode.currentData()
        if not mode:
            return
        self._push_undo()
        for r in rows:
            self.proj.covers[r].mode = mode
            self._mark_cover_manual_edit(self.proj.covers[r], preserve_mode=True)
            self._refresh_cover_row(r)
        self._refresh_timeline()
        self._frame_timer.start()

    def bulk_cover(self, what: str, value: bool) -> None:
        """Đặt `luôn hiện` / `nới` cho TẤT CẢ vùng đang chọn."""
        if not self.proj:
            return
        rows = self._selected_cover_rows()
        if not rows:
            QMessageBox.information(self, APP_NAME, "Chọn một hoặc nhiều vùng che trên Timeline trước.")
            return
        self._push_undo()
        for r in rows:
            c = self.proj.covers[r]
            if what == "always":
                c.always = value
            else:
                c.nopad = not value
            self._refresh_cover_row(r)
        self._refresh_timeline()
        self._frame_timer.start()

    def _mark_cover_manual_edit(self, c: Cover, *, preserve_mode: bool = False) -> None:
        """Đánh dấu vùng che đã chỉnh tay để khi xuất giữ đúng kích thước & thời gian đã chỉnh (không co về hộp OCR cũ)."""
        if not c.fixed_box and c.note.startswith("tự phát hiện") and not preserve_mode and c.mode == "solid":
            c.mode = "erase"
        c.fixed_box = True

    def on_cover_changed(self, it: QTableWidgetItem) -> None:
        if self._loading or not self.proj:
            return
        r, col = it.row(), it.column()
        self._push_undo()
        c = self.proj.covers[r]
        txt = it.text().strip()
        if col in (COL_ALWAYS, COL_PAD):
            on = it.checkState() == Qt.CheckState.Checked
            if col == COL_ALWAYS:
                c.always = on
            else:
                c.nopad = not on
            self._refresh_timeline()
            self._sync_cover_bar()
            self._frame_timer.start()
            return
        if col in (1, 2, 3, 4):
            attr = "xywh"[col - 1]
            setattr(c, attr, max(0 if col < 3 else 2, int(parse_float(txt, getattr(c, attr)))))
            self._mark_cover_manual_edit(c)
        elif col == 5:
            c.start = max(0.0, parse_float(txt, c.start))
            self._mark_cover_manual_edit(c)
        elif col == 6:
            c.end = 1e9 if not txt or txt.lower() in ("hết", "het") else parse_float(txt, c.end)
            self._mark_cover_manual_edit(c)
        elif col == 7 and txt in ("erase", "solid", "blur", "delogo", "logo"):
            c.mode = txt
            self._mark_cover_manual_edit(c, preserve_mode=True)
        elif col == 8 and (not txt or (txt.startswith("#") and len(txt) == 7)):
            c.color = txt
            self._mark_cover_manual_edit(c, preserve_mode=True)
        self._refresh_cover_row(r)
        self._refresh_timeline()
        self._frame_timer.start()

    def on_cover_selected(self) -> None:
        cid = self._selected_cover_id()
        if cid is not None and self.proj:
            c = next((x for x in self.proj.covers if x.id == cid), None)
            if c is not None:
                self._tl_sel = ("cover", cid)
                end_s = "hết" if c.end >= 1e8 else fmt_time(c.end)
                self.timeline.set_selection("cover", cid, f"Vùng che #{cid} ({c.mode}) · {fmt_time(c.start)} → {end_s}")
        self._sync_cover_bar()
        self._frame_timer.start()

    def _on_cover_cell_changed(self, row: int, col: int, _pr: int, _pc: int) -> None:
        """Người dùng bấm/dùng phím mũi tên trên một vùng → nhảy tới giây bắt đầu của vùng đó. Không nhảy khi app tự chọn
        (bảng không giữ tiêu điểm), khi chọn nhiều vùng, hay khi bấm vào hai cột tích."""
        if self._loading or not self.proj or row < 0 or col in (COL_ALWAYS, COL_PAD) or not self.cover_table.hasFocus():
            return
        if len({i.row() for i in self.cover_table.selectedIndexes()}) != 1:
            return
        self.jump_to_cover_start(row)

    def jump_to_cover_start(self, row: int) -> None:
        """Đưa thanh thời gian và khung xem tới đúng mốc bắt đầu mà công cụ đã xác định cho vùng ở dòng `row`."""
        if not self.proj or not (0 <= row < len(self.proj.covers)):
            return
        self._pause_video()
        v = int(round(max(0.0, self.proj.covers[row].start) * 10))
        self.slider.setValue(min(v, self.slider.maximum()))   # đổi giá trị → _on_slider tự làm mới khung

    def _selected_cover_id(self) -> int | None:
        rows = self._selected_cover_rows()
        return self.proj.covers[rows[0]].id if rows and self.proj else None

    def _selected_cover_ids(self) -> set[int]:
        if not self.proj:
            return set()
        return {self.proj.covers[r].id for r in self._selected_cover_rows() if 0 <= r < len(self.proj.covers)}

    def _cover_eff_range(self, c: Cover) -> tuple[float, float]:
        dur = float(self.proj.duration or 0.0) if self.proj else 0.0
        ce = dur if (c.end >= 1e8 and dur > 0) else float(c.end)
        if c.always or c.nopad or c.mode == "logo":
            return max(0.0, float(c.start)), ce
        pb, pa = self.pad_before.value(), self.pad_after.value()
        return max(0.0, float(c.start) - pb), (ce if c.end >= 1e8 else ce + pa)

    def _on_cover_pad_changed(self) -> None:
        if self._loading:
            return
        pb, pa = self.pad_before.value(), self.pad_after.value()
        if self.proj:
            self.proj.settings["cover_pad_before"] = pb
            self.proj.settings["cover_pad_after"] = pa
        self.timeline.set_cover_pad(pb, pa)
        self.view.set_cover_pad(pb, pa)
        self._sync_cover_bar()
        if self.proj:
            if self._live:
                self._refresh_frame()
            else:
                self._frame_timer.start()

    def _active_cover_ids_at(self, t: float) -> list[int]:
        if not self.proj:
            return []
        out: list[int] = []
        for c in self.proj.covers:
            cs, ce = self._cover_eff_range(c)
            if cs <= t <= ce:
                out.append(c.id)
        return out

    def _sync_live_cover_selection(self, t: float, force: bool = False) -> list[int]:
        """Khi video demo đang chạy: tự động chọn trên Timeline tất cả miếng che đang chạm playhead (hỗ trợ nhiều miếng)."""
        active_ids = self._active_cover_ids_at(t)
        key = tuple(active_ids)
        if not force and key == self._live_active_covers:
            return active_ids
        self._live_active_covers = key
        id_set = set(active_ids)

        # Đồng bộ bảng vùng che nội bộ (không kích hoạt seek ngược)
        from PySide6.QtCore import QItemSelectionModel
        self.cover_table.blockSignals(True)
        sm = self.cover_table.selectionModel()
        self.cover_table.clearSelection()
        if sm is not None and self.proj and id_set:
            model = self.cover_table.model()
            flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
            for r, c in enumerate(self.proj.covers):
                if c.id in id_set:
                    sm.select(model.index(r, 0), flags)
        self.cover_table.blockSignals(False)

        if active_ids and self.proj:
            first_id = active_ids[0]
            self._tl_sel = ("cover", first_id)
            if len(active_ids) == 1:
                c = next((x for x in self.proj.covers if x.id == first_id), None)
                if c is not None:
                    end_s = "hết" if c.end >= 1e8 else fmt_time(c.end)
                    info = f"Vùng che #{c.id} ({c.mode}) · {fmt_time(c.start)} → {end_s}"
                else:
                    info = f"Vùng che #{first_id}"
            else:
                info = f"Đang chọn {len(active_ids)} vùng che: " + ", ".join(f"#{i}" for i in active_ids)
            self.timeline.set_selection("cover", first_id, info, item_ids=active_ids)
        else:
            self._tl_sel = ("", None)
            self.timeline.set_selection("", None)
        self._sync_cover_bar()
        return active_ids

    def _select_single_cover_state(self, cid: int, *, refresh_frame: bool = True) -> None:
        """Chọn duy nhất 1 miếng che `cid` trên bảng + Timeline + thanh công cụ (không bị dính multi-select cũ)."""
        if not self.proj:
            return
        for r, c in enumerate(self.proj.covers):
            if c.id == cid:
                self._tl_sel = ("cover", cid)
                self._live_active_covers = (cid,)
                self.cover_table.blockSignals(True)
                self.cover_table.clearSelection()
                self.cover_table.selectRow(r)
                self.cover_table.blockSignals(False)
                end_s = "hết" if c.end >= 1e8 else fmt_time(c.end)
                self.timeline.set_selection("cover", cid, f"Vùng che #{cid} ({c.mode}) · {fmt_time(c.start)} → {end_s}", item_ids=[cid])
                self._sync_cover_bar()
                if refresh_frame and not getattr(self.view, "_dragging_cover", False):
                    self._frame_timer.start()
                return

    def select_cover(self, cid: int) -> None:
        if not self.proj:
            return
        self._pinned_cover_id = cid
        dragging = bool(getattr(self.view, "_dragging_cover", False))
        self._select_single_cover_state(cid, refresh_frame=not dragging)

    def on_rect_drawn(self, x: int, y: int, w: int, h: int) -> None:
        if not self.proj:
            return
        self._push_undo()
        color = ""
        f = self._frame_path()
        if f:
            try:
                color = covers_mod.sample_color(f, x, y, w, h)
            except Exception:  # noqa: BLE001
                pass
        dur = float(self.proj.duration)
        start = round(max(0.0, self._cur_t), 2)
        if dur > 0:
            start = min(start, max(0.0, round(dur - 0.1, 2)))
            end = round(min(dur, start + self.DEFAULT_COVER_LEN), 2)
            if end <= start:
                end = round(min(dur, start + 0.1), 2)
        else:
            end = round(start + self.DEFAULT_COVER_LEN, 2)
        self.proj.covers.append(
            Cover(id=self.proj.next_cover_id(), x=x, y=y, w=w, h=h, start=start, end=end, mode="solid", color=color, note="thủ công", fixed_box=True)
        )
        self._fill_covers()
        self._refresh_timeline()
        self.tabs.setCurrentIndex(2)
        self.cover_table.selectRow(self.cover_table.rowCount() - 1)

    def on_cover_moved(self, cid: int, x: int, y: int) -> None:
        for r, c in enumerate(self.proj.covers):
            if c.id == cid:
                self._pinned_cover_id = cid
                self._push_undo(f"move{cid}", 1.0)
                c.x, c.y = max(0, x), max(0, y)
                self._mark_cover_manual_edit(c)
                self._refresh_cover_row(r)
                return

    def on_cover_resized(self, cid: int, x: int, y: int, w: int, h: int) -> None:
        for r, c in enumerate(self.proj.covers):
            if c.id == cid:
                self._pinned_cover_id = cid
                self._push_undo(f"resize{cid}", 1.0)
                c.x, c.y, c.w, c.h = max(0, x), max(0, y), max(4, w), max(4, h)
                self._mark_cover_manual_edit(c)
                self._refresh_cover_row(r)
                return

    def expand_selected_covers(self) -> None:
        """Mở rộng kích thước hộp các vùng che đang chọn thêm đúng số pixel ở ô “Mở rộng”."""
        if not self.proj:
            return
        rows = self._selected_cover_rows()
        if not rows:
            QMessageBox.information(self, APP_NAME, "Chọn một hoặc nhiều vùng che trước.")
            return
        exp = self.cover_expand.value()
        if exp <= 0:
            QMessageBox.information(self, APP_NAME, "Đặt ô “Mở rộng” lớn hơn 0 px trước.")
            return
        self._push_undo()
        for r in rows:
            c = self.proj.covers[r]
            c.x, c.y, c.w, c.h = expand_rect(c.x, c.y, c.w, c.h, exp, self.proj.width, self.proj.height)
            self._mark_cover_manual_edit(c)
            self._refresh_cover_row(r)
        self._frame_timer.start()
        self.statusBar().showMessage(f"Đã mở rộng {len(rows)} vùng che thêm +{exp}px mỗi cạnh", 3500)

    def _fill_zones(self) -> None:
        self._loading = True
        t = self.zone_table
        t.setRowCount(0)
        zones = self.proj.scan_zones() if self.proj else []
        for z in zones:
            r = t.rowCount()
            t.insertRow(r)
            end_s = "hết" if z["end"] >= 1e8 else f"{z['end']:.1f}s"
            vals = [f"#{z['id']}", f"{z['x']},{z['y']} · {z['w']}×{z['h']}", f"{z['start']:.1f}→{end_s}", z["mode"], ""]
            for col, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                if col in (0, 1, 2):
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if col == 4:
                    it.setFlags((it.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsEditable)
                    it.setCheckState(Qt.CheckState.Checked if z["always"] else Qt.CheckState.Unchecked)
                t.setItem(r, col, it)
        self._loading = False

    def on_zone_changed(self, it: QTableWidgetItem) -> None:
        if self._loading or not self.proj:
            return
        r, col = it.row(), it.column()
        zones = self.proj.scan_zones()
        if not (0 <= r < len(zones)):
            return
        self._push_undo()
        if col == 3:
            txt = it.text().strip().lower()
            if txt in ("erase", "blur", "solid", "delogo", "logo"):
                zones[r]["mode"] = txt
        elif col == 4:
            zones[r]["always"] = it.checkState() == Qt.CheckState.Checked
        self.proj.set_scan_zones(zones)
        self._fill_zones()
        self._show_focus()
        self._refresh_timeline()
        self._frame_timer.start()

    def del_zone(self) -> None:
        if not self.proj:
            return
        rows = sorted({i.row() for i in self.zone_table.selectedIndexes()}, reverse=True)
        if not rows:
            return
        zones = self.proj.scan_zones()
        self._push_undo()
        for r in rows:
            if 0 <= r < len(zones):
                del zones[r]
        self.proj.set_scan_zones(zones)
        self._fill_zones()
        self._show_focus()
        self._refresh_timeline()
        self._frame_timer.start()

    def clear_zones(self) -> None:
        if not self.proj or not self.proj.scan_zones():
            return
        self._push_undo()
        self.proj.set_scan_zones([])
        self._fill_zones()
        self._show_focus()
        self._refresh_timeline()
        self._frame_timer.start()

    def _show_focus(self) -> None:
        zones = self.proj.scan_zones() if self.proj else []
        if hasattr(self, "sec_zones"):
            self.sec_zones.set_title(f"📌 Vùng quét cố định ({len(zones)})" if zones else "📌 Vùng quét cố định")
        if not zones:
            self.lbl_focus.setText("Chưa có vùng quét cố định (vẽ hộp trên video → bấm 📌 Vùng quét).")
            return
        n_alw = sum(1 for z in zones if z["always"])
        self.lbl_focus.setText(
            f"{len(zones)} vùng ({n_alw} luôn hiện) · Mở rộng +{self.cover_expand.value()}px khi quét."
        )

    def set_focus_from_selected(self) -> None:
        """Thêm 1 hoặc nhiều hộp đang chọn vào danh sách vùng chọn cố định (`scan_zones`)."""
        if not self.proj:
            return
        rows = self._selected_cover_rows()
        if not rows:
            QMessageBox.information(self, APP_NAME, "Vẽ một hộp lên nơi có chữ rồi chọn nó trước.")
            return
        self._push_undo()
        zones = self.proj.scan_zones()
        chosen_ids: set[int] = set()
        for r in rows:
            c = self.proj.covers[r]
            chosen_ids.add(c.id)
            mode = "erase" if c.mode == "solid" and c.note == "thủ công" else c.mode
            zones.append({
                "id": len(zones) + 1, "x": int(c.x), "y": int(c.y), "w": int(c.w), "h": int(c.h),
                "start": float(c.start), "end": float(c.end),
                "always": bool(c.always or self.focus_always.isChecked()),
                "mode": mode, "color": c.color, "ref_t": round(self._cur_t, 3),
            })
        self.proj.set_scan_zones(zones)
        self.proj.covers = [x for x in self.proj.covers if x.id not in chosen_ids]
        for i, x in enumerate(self.proj.covers, 1):
            x.id = i
        self._fill_covers()
        self._fill_zones()
        pick = self.cover_scope.findData("zones")
        if pick >= 0:
            self.cover_scope.setCurrentIndex(pick)
        self._show_focus()
        self._refresh_timeline()
        self._frame_timer.start()
        self.statusBar().showMessage(f"Đã thêm {len(rows)} vùng vào danh sách vùng quét cố định (tổng {len(zones)} vùng)", 4000)

    def track_selected(self) -> None:
        """Dò vật mà vùng đang chọn bao ở khung đang xem; ghi đường đi và chuyển vùng sang kiểu logo."""
        cid = self._selected_cover_id()
        if cid is None:
            QMessageBox.information(self, APP_NAME, "Chọn một vùng che (hoặc vẽ hộp lên vật cần theo dõi) trước.")
            return
        self._collect_settings()
        video, t0 = self.proj.video, self._cur_t
        c = next(c for c in self.proj.covers if c.id == cid)
        if not (c.start - 0.05 <= t0 <= min(c.end, self.proj.duration) + 0.05):
            QMessageBox.information(self, APP_NAME, f"Khung đang xem ({t0:.1f}s) nằm ngoài khoảng Từ–Đến của vùng #{cid}. "
                                    "Kéo thanh về đúng lúc vật nằm trong hộp, hoặc sửa cột Từ/Đến.")
            return

        def job(log):
            from .. import track
            track.track_cover(Project.load(video), cid, t0, log=log)

        self._run("Theo dõi vật chuyển động", job, after=lambda _r: self._frame_timer.start())

    def del_cover(self) -> None:
        if not self.proj:
            return
        rows = self._selected_cover_rows()
        if not rows:
            return
        self._push_undo()
        for r in sorted(rows, reverse=True):
            del self.proj.covers[r]
        for i, c in enumerate(self.proj.covers, 1):
            c.id = i
        self._fill_covers()
        self._refresh_timeline()
        self._frame_timer.start()

    def clear_covers(self) -> None:
        if self.proj and self.proj.covers and QMessageBox.question(self, APP_NAME, "Xóa tất cả vùng che?") == QMessageBox.StandardButton.Yes:
            self._push_undo()
            self.proj.covers = []
            self._fill_covers()
            self._refresh_timeline()
            self._frame_timer.start()

    # ================= Timeline & trình phát kiểu CapCut =================
    def show_wide_log(self) -> None:
        """Mở cửa sổ nhật ký lớn (không chặn cửa sổ chính) và tự đồng bộ theo thời gian thực."""
        if self._log_dlg is None:
            dlg = QDialog(self)
            dlg.setWindowTitle(f"Nhật ký xử lý — {APP_NAME}")
            dlg.resize(780, 500)
            v = QVBoxLayout(dlg)
            v.setContentsMargins(8, 8, 8, 8)
            v.setSpacing(6)
            ed = QPlainTextEdit()
            ed.setReadOnly(True)
            ed.setObjectName("log")
            v.addWidget(ed, 1)
            row = QHBoxLayout()
            btn_copy = QPushButton("Sao chép")
            btn_copy.setProperty("compact", True)
            btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(ed.toPlainText()))
            btn_clr = QPushButton("Xoá nhật ký")
            btn_clr.setProperty("compact", True)
            btn_clr.clicked.connect(self.log.clear)
            btn_close = QPushButton("Đóng")
            btn_close.setProperty("compact", True)
            btn_close.clicked.connect(dlg.close)
            row.addWidget(btn_copy)
            row.addWidget(btn_clr)
            row.addStretch(1)
            row.addWidget(btn_close)
            v.addLayout(row)
            self._log_dlg = dlg
            self._log_dlg_edit = ed
        self._log_dlg.show()
        self._log_dlg.raise_()
        self._log_dlg.activateWindow()
        self._sync_wide_log()

    def _sync_wide_log(self) -> None:
        if self._log_dlg is not None and self._log_dlg.isVisible() and self._log_dlg_edit is not None:
            self._log_dlg_edit.setPlainText(self.log.toPlainText())
            sb = self._log_dlg_edit.verticalScrollBar()
            sb.setValue(sb.maximum())

    def _update_time_label(self) -> None:
        dur = self.proj.duration if self.proj else 0.0
        self.time_lbl.setText(f"{fmt_time(self._cur_t)} / {fmt_time(dur)}")

    def _refresh_timeline(self) -> None:
        if not self.proj:
            self.timeline.set_data(0.0, [], [])
            self.view.set_scan_zones([])
            return
        self.view.set_scan_zones(self.proj.scan_zones())
        pb, pa = self.pad_before.value(), self.pad_after.value()
        self.timeline.set_cover_pad(pb, pa)
        self.view.set_cover_pad(pb, pa)
        self.timeline.set_data(self.proj.duration, self.proj.segments, self.proj.covers)
        self.timeline.set_time(self._cur_t)

    def _set_time(self, t: float, *, from_slider: bool = False, from_timeline: bool = False, from_player: bool = False) -> None:
        dur = self.proj.duration if self.proj else 0.0
        t = max(0.0, min(dur if dur > 0 else 1e9, float(t)))
        self._cur_t = t
        self._update_time_label()
        if not from_slider:
            self.slider.blockSignals(True)
            self.slider.setValue(max(0, min(self.slider.maximum(), int(round(t * 10)))))
            self.slider.blockSignals(False)
        if not from_timeline:
            self.timeline.set_time(t, follow=from_player)
        if not from_player:
            if self._live:
                self._play_stop_at = None
                self._play_seek_target = None
                self._voice_stop()
                self._vplayer.setPosition(int(round(t * 1000)))
            else:
                self._frame_timer.start()

    def _on_slider(self, v: int) -> None:
        self._set_time(v / 10.0, from_slider=True)

    def _on_timeline_seek(self, t: float) -> None:
        self._set_time(t, from_timeline=True)

    def _step_frame(self, delta: int) -> None:
        if not self.proj or self._is_typing_focus():
            return
        self._pause_video()
        fps = self.proj.fps if (self.proj.fps and self.proj.fps > 1.0) else 25.0
        step = 1.0 / fps
        self._set_time(self._cur_t + delta * step)

    def _on_play_rate(self) -> None:
        r = float(self.play_rate.currentData() or 1.0)
        self._vplayer.setPlaybackRate(r)

    def _on_preview_erased(self, on: bool) -> None:
        self.view.set_preview_erased(on)
        if self.proj:
            if self._live:
                self._refresh_frame()
            else:
                self._frame_timer.start()

    def _on_timeline_seg_selected(self, sid: int) -> None:
        if not self.proj:
            return
        self._pinned_cover_id = None
        self._tl_sel = ("sub", sid)
        for r, s in enumerate(self.proj.segments):
            if s.id == sid:
                self.seg_table.blockSignals(True)
                self.seg_table.selectRow(r)
                self.seg_table.blockSignals(False)
                self.timeline.set_selection("sub", sid, f"Câu #{sid} · {fmt_time(s.start)} → {fmt_time(s.end)}")
                return

    def _on_timeline_edit_started(self) -> None:
        self._pause_video()
        self._push_undo()

    def _on_timeline_cover_selected(self, cid: int) -> None:
        if not self.proj:
            return
        self._pinned_cover_id = cid
        self._select_single_cover_state(cid, refresh_frame=True)

    def _on_timeline_cover_play(self, cid: int) -> None:
        if not self.proj:
            return
        c = next((x for x in self.proj.covers if x.id == cid), None)
        if c is not None:
            self.play_cover_range(c)

    def play_cover_range(self, cover: Cover) -> None:
        """Nhảy tới đầu vùng che và phát cho đến hết đoạn che đó rồi tự dừng (giữ ưu tiên đúng miếng đang chọn)."""
        if not self.proj:
            return
        self._pinned_cover_id = cover.id
        self._select_single_cover_state(cover.id, refresh_frame=False)
        dur = float(self.proj.duration)
        start = max(0.0, float(cover.start))
        end = dur if cover.end >= 1e8 else float(cover.end)
        if dur > 0:
            start = min(start, dur)
            end = min(dur, end)
        self._player.stop()
        self._voice_stop()
        if end <= start + 1e-3:
            self._pause_video()
            self._set_time(start)
            return
        if self._live:
            self._vplayer.pause()
        self._play_stop_at = end
        self._play_seek_target = start
        self._play_seek_deadline = time.monotonic() + 0.5
        self._cur_t = start
        self.slider.blockSignals(True)
        self.slider.setValue(max(0, min(self.slider.maximum(), int(round(start * 10)))))
        self.slider.blockSignals(False)
        self._update_time_label()
        self.timeline.set_time(start, follow=True)
        self._vplayer.setPlaybackRate(float(self.play_rate.currentData() or 1.0))
        self._vplayer.setPosition(int(round(start * 1000)))
        self._live = True
        self._live_active_covers = None
        self.view.set_live(True)
        self._apply_sub_style()
        self.view.update_live(self.proj.covers, start, self._subtitle_at(start),
                              cover.id, selected_ids={cover.id})
        self._vplayer.play()

    def _on_timeline_seg_time(self, sid: int, start: float, end: float) -> None:
        if not self.proj:
            return
        for r, s in enumerate(self.proj.segments):
            if s.id == sid:
                s.start, s.end = start, max(start + 0.1, end)
                self._loading = True
                if self.seg_table.item(r, 1):
                    self.seg_table.item(r, 1).setText(f"{s.start:.2f}")
                if self.seg_table.item(r, 2):
                    self.seg_table.item(r, 2).setText(f"{s.end:.2f}")
                self._loading = False
                self.timeline.set_selection("sub", sid, f"Câu #{sid} · {fmt_time(s.start)} → {fmt_time(s.end)}")
                self.timeline.set_data(self.proj.duration, self.proj.segments, self.proj.covers)
                self._frame_timer.start()
                return

    def _on_timeline_cover_time(self, cid: int, start: float, end: float) -> None:
        if not self.proj:
            return
        for r, c in enumerate(self.proj.covers):
            if c.id == cid:
                c.start = max(0.0, start)
                c.end = max(c.start + 0.1, end)
                self._mark_cover_manual_edit(c)
                self._refresh_cover_row(r)
                self.timeline.set_selection("cover", cid, f"Vùng che #{cid} ({c.mode}) · {fmt_time(c.start)} → {fmt_time(c.end)}")
                self.timeline.set_data(self.proj.duration, self.proj.segments, self.proj.covers)
                self._frame_timer.start()
                return

    def _active_timeline_target(self) -> tuple[str, int | None]:
        """Xác định mục đang chọn để áp dụng nút/phím `[` `]` / Đầu / Cuối / Xoá."""
        kind, item_id = self._tl_sel
        if kind == "cover" and item_id is not None and any(c.id == item_id for c in (self.proj.covers if self.proj else [])):
            return kind, item_id
        if kind == "sub" and item_id is not None and any(s.id == item_id for s in (self.proj.segments if self.proj else [])):
            return kind, item_id
        cid = self._selected_cover_id()
        if cid is not None:
            return "cover", cid
        rows = self.seg_table.selectionModel().selectedRows()
        if rows and self.proj:
            return "sub", self.proj.segments[rows[0].row()].id
        return "", None

    def timeline_set_start(self) -> None:
        if not self.proj:
            return
        kind, iid = self._active_timeline_target()
        if iid is None:
            return
        t = round(self._cur_t, 2)
        self._push_undo()
        if kind == "cover":
            for r, c in enumerate(self.proj.covers):
                if c.id == iid:
                    end = self.proj.duration if c.end >= 1e8 else c.end
                    c.start = min(t, max(0.0, end - 0.1))
                    self._mark_cover_manual_edit(c)
                    self._refresh_cover_row(r)
                    break
        else:
            for s in self.proj.segments:
                if s.id == iid:
                    s.start = min(t, max(0.0, s.end - 0.1))
                    self._fill_segments()
                    break
        self._refresh_timeline()
        self._frame_timer.start()

    def timeline_set_end(self) -> None:
        if not self.proj:
            return
        kind, iid = self._active_timeline_target()
        if iid is None:
            return
        t = round(self._cur_t, 2)
        self._push_undo()
        if kind == "cover":
            for r, c in enumerate(self.proj.covers):
                if c.id == iid:
                    c.end = max(t, c.start + 0.1)
                    self._mark_cover_manual_edit(c)
                    self._refresh_cover_row(r)
                    break
        else:
            for s in self.proj.segments:
                if s.id == iid:
                    s.end = max(t, s.start + 0.1)
                    self._fill_segments()
                    break
        self._refresh_timeline()
        self._frame_timer.start()

    def timeline_nudge_start(self, delta: float) -> None:
        """Tăng/giảm điểm bắt đầu của vùng che / câu đang chọn theo bước (0.1s / 0.2s)."""
        if not self.proj:
            return
        kind, iid = self._active_timeline_target()
        if iid is None:
            return
        dur = float(self.proj.duration)
        self._push_undo()
        if kind == "cover":
            for r, c in enumerate(self.proj.covers):
                if c.id == iid:
                    end = dur if (c.end >= 1e8 and dur > 0) else c.end
                    c.start = round(max(0.0, min(c.start + delta, max(0.0, end - 0.1))), 2)
                    self._mark_cover_manual_edit(c)
                    self._refresh_cover_row(r)
                    end_s = "hết" if c.end >= 1e8 else fmt_time(c.end)
                    self.timeline.set_selection("cover", iid, f"Vùng che #{iid} ({c.mode}) · {fmt_time(c.start)} → {end_s}")
                    break
        else:
            for s in self.proj.segments:
                if s.id == iid:
                    s.start = round(max(0.0, min(s.start + delta, max(0.0, s.end - 0.1))), 2)
                    self._fill_segments()
                    self.timeline.set_selection("sub", iid, f"Câu #{iid} · {fmt_time(s.start)} → {fmt_time(s.end)}")
                    break
        self._refresh_timeline()
        self._frame_timer.start()

    def timeline_nudge_end(self, delta: float) -> None:
        """Tăng/giảm điểm kết thúc của vùng che / câu đang chọn theo bước (0.1s / 0.2s)."""
        if not self.proj:
            return
        kind, iid = self._active_timeline_target()
        if iid is None:
            return
        dur = float(self.proj.duration)
        self._push_undo()
        if kind == "cover":
            for r, c in enumerate(self.proj.covers):
                if c.id == iid:
                    cur_end = dur if (c.end >= 1e8 and dur > 0) else c.end
                    new_end = max(c.start + 0.1, cur_end + delta)
                    if dur > 0:
                        new_end = min(dur, new_end)
                    c.end = round(new_end, 2)
                    self._mark_cover_manual_edit(c)
                    self._refresh_cover_row(r)
                    self.timeline.set_selection("cover", iid, f"Vùng che #{iid} ({c.mode}) · {fmt_time(c.start)} → {fmt_time(c.end)}")
                    break
        else:
            for s in self.proj.segments:
                if s.id == iid:
                    new_end = max(s.start + 0.1, s.end + delta)
                    if dur > 0:
                        new_end = min(dur, new_end)
                    s.end = round(new_end, 2)
                    self._fill_segments()
                    self.timeline.set_selection("sub", iid, f"Câu #{iid} · {fmt_time(s.start)} → {fmt_time(s.end)}")
                    break
        self._refresh_timeline()
        self._frame_timer.start()

    def timeline_jump_start(self) -> None:
        if not self.proj:
            return
        kind, iid = self._active_timeline_target()
        if kind == "cover":
            c = next((x for x in self.proj.covers if x.id == iid), None)
            if c:
                self._pause_video()
                self._set_time(c.start)
        elif kind == "sub":
            s = next((x for x in self.proj.segments if x.id == iid), None)
            if s:
                self._pause_video()
                self._set_time(s.start)

    def timeline_jump_end(self) -> None:
        if not self.proj:
            return
        kind, iid = self._active_timeline_target()
        if kind == "cover":
            c = next((x for x in self.proj.covers if x.id == iid), None)
            if c:
                self._pause_video()
                self._set_time(self.proj.duration if c.end >= 1e8 else c.end)
        elif kind == "sub":
            s = next((x for x in self.proj.segments if x.id == iid), None)
            if s:
                self._pause_video()
                self._set_time(s.end)

    def timeline_delete(self) -> None:
        if not self.proj:
            return
        kind, iid = self._active_timeline_target()
        if iid is None:
            return
        self._push_undo()
        if kind == "cover":
            self.proj.covers = [c for c in self.proj.covers if c.id != iid]
            for i, c in enumerate(self.proj.covers, 1):
                c.id = i
            self._fill_covers()
        else:
            self.proj.segments = [s for s in self.proj.segments if s.id != iid]
            self._renumber_segments()
        self._tl_sel = ("", None)
        self._pinned_cover_id = None
        self._live_active_covers = None
        self.timeline.set_selection("", None)
        self._refresh_timeline()
        self._sync_cover_bar()
        self._frame_timer.start()

    def _is_typing_focus(self) -> bool:
        fw = QApplication.focusWidget()
        return isinstance(fw, (QPlainTextEdit, QLineEdit, QAbstractSpinBox))

    def _shortcut_set_start(self) -> None:
        if not self._is_typing_focus():
            self.timeline_set_start()

    def _shortcut_set_end(self) -> None:
        if not self._is_typing_focus():
            self.timeline_set_end()

    # ================= phát / dừng video =================
    def _manual_dict(self) -> dict:
        return {"x": round(self.sub_x.value() / 100, 4), "y": round(self.sub_y.value() / 100, 4),
                "w": round(self.sub_wd.value() / 100, 4)}

    def _sub_placement(self):
        """Vị trí phụ đề đang chọn — đúng hàm `sublayout.resolve` mà bản xuất (ASS và nzm) dùng."""
        return sublayout.resolve(self.proj, self.sub_pos.currentData() or "auto", self._manual_dict())

    def _update_sub_enabled(self) -> None:
        manual = self.sub_pos.currentData() == "manual"
        for w in (self.sub_x, self.sub_y, self.sub_wd, self.btn_sub_snap):
            w.setEnabled(manual)

    def _on_sub_layout(self) -> None:
        self._update_sub_enabled()
        if self.proj and not self._loading:
            self._frame_timer.start()
            if self._live:
                self._refresh_frame()

    def _set_manual_widgets(self, m: dict) -> None:
        for sp, v in ((self.sub_x, m["x"]), (self.sub_y, m["y"]), (self.sub_wd, m["w"])):
            sp.blockSignals(True)
            sp.setValue(round(v * 100, 1))
            sp.blockSignals(False)

    def _switch_to_manual(self) -> None:
        i = self.sub_pos.findData("manual")
        if i >= 0 and self.sub_pos.currentIndex() != i:
            self.sub_pos.blockSignals(True)
            self.sub_pos.setCurrentIndex(i)
            self.sub_pos.blockSignals(False)
        self._update_sub_enabled()

    def _on_sub_dragged(self, cx: float, cy: float) -> None:
        """Người dùng kéo hộp phụ đề trên khung hình: lưu thành vị trí tự chỉnh (không dựng lại lớp phủ giữa lúc kéo)."""
        if not self.proj:
            return
        m = self._manual_dict()
        if self.sub_pos.currentData() != "manual":      # kéo từ vị trí tự động: giữ độ rộng đang dùng
            m["w"] = round(self._sub_placement().w, 4)
        m["x"], m["y"] = round(cx, 4), round(cy, 4)
        self._switch_to_manual()
        self._set_manual_widgets(m)
        self.proj.settings["sub_manual"] = m
        self.view.sub_placement = sublayout.resolve(self.proj, "manual", m)   # không đặt `_live_key`: giữ item đang kéo

    def _snap_sub_to_cover(self) -> None:
        if not self.proj:
            return
        pl = sublayout.resolve(self.proj, "cover")
        if pl.mode != "cover":
            self.log.appendPlainText("(Chưa có vùng che chữ Trung ở nửa dưới để dán phụ đề vào.)")
            return
        self._set_manual_widgets(sublayout.as_manual(pl))
        self._on_sub_layout()

    def _subtitle_at(self, t: float) -> str:
        sub = next((s.vi for s in self.proj.segments if not s.skip and s.start <= t <= s.end and s.vi.strip()), "")
        if not sub and self.sub_pos.currentData() == "manual":
            sub = "Phụ đề Việt — kéo để đặt vị trí"       # luôn có hộp để kéo ngay cả lúc chưa có câu nào
        if sub:   # cùng công thức ngắt dòng với subs.build_ass
            size = max(1, int(self.proj.height * self.size.value() / 100))
            w = self._sub_placement().w
            sub = "\n".join(subs.wrap(sub, max(12, int(self.proj.width * w / (size * 0.52)))))
        return sub

    def _apply_sub_style(self) -> None:
        self.view.set_sub_style(self.size.value(), self.font.currentText())
        if self.proj:
            self.view.set_sub_placement(self._sub_placement())
        if abs(self.view_size.value() - self.size.value()) > 1e-6:
            self.view_size.blockSignals(True)
            self.view_size.setValue(self.size.value())
            self.view_size.blockSignals(False)

    def _on_sub_style(self) -> None:
        self._apply_sub_style()
        if self.proj:
            self._frame_timer.start()
            if self._live:
                self._refresh_frame()

    # ---- giọng Việt khi phát ----
    def _voice_stop(self) -> None:
        self._voice.stop()
        self._voice_key = None

    def _voiced_segment(self, t: float):
        """Câu đang đọc ở thời điểm t (theo độ dài giọng đọc sau khi tăng tốc), kèm file giọng."""
        for s in self.proj.segments:
            if s.skip or not s.audio:
                continue
            f = self.proj.dir / s.audio
            if not f.is_file():
                continue
            rate = s.rate if s.rate and s.rate > 0 else 1.0
            if s.start <= t < s.start + (s.tts_dur or s.slot) / rate:
                return s, f, rate
        return None

    def _has_voices(self) -> bool:
        return bool(self.proj) and any(s.audio and not s.skip and (self.proj.dir / s.audio).is_file() for s in self.proj.segments)

    def _set_orig_volume(self, voice_on: bool) -> None:
        """Tiếng gốc theo chế độ đã chọn ở tab ④ (xấp xỉ: chế độ giữ nhạc nền cần tách AI nên ở đây tắt tiếng gốc)."""
        base = 0.8
        if self.chk_vi_voice.isChecked() and self._has_voices():
            mode = self.keep.currentData()
            if mode == "duck":
                base *= 0.12 if voice_on else 1.0
            elif mode == "low":
                base *= 0.15
            else:
                base = 0.0
        self._vaudio.setVolume(base)

    def _voice_sync(self, t: float) -> None:
        cur = self._voiced_segment(t) if self.chk_vi_voice.isChecked() else None
        if cur is None:
            if self._voice_key is not None:
                self._voice_stop()
            self._set_orig_volume(False)
            return
        s, f, rate = cur
        key = (s.id, s.audio)
        if key != self._voice_key:
            self._voice_key = key
            self._voice.stop()
            self._voice.setSource(QUrl.fromLocalFile(str(f)))
            self._voice.setPlaybackRate(min(3.0, max(0.5, rate)))
            self._voice.play()
            offset = int((t - s.start) * rate * 1000)
            if offset > 150:            # tua giữa câu (kéo thanh): vào đúng chỗ đang đọc
                self._voice.setPosition(offset)
        self._set_orig_volume(True)

    def toggle_play(self) -> None:
        if not self.proj:
            return
        if self._live:
            self._pause_video()
            return
        self._player.stop()                 # đang nghe thử giọng đọc thì dừng, tránh chồng tiếng
        self._play_stop_at = None
        self._play_seek_target = None
        self._pinned_cover_id = None
        start = int(round(self._cur_t * 1000))
        if start >= max(0, int(round(self.proj.duration * 1000)) - 200):      # đang ở cuối → phát lại từ đầu
            start = 0
            self._cur_t = 0.0
        self._vplayer.setPlaybackRate(float(self.play_rate.currentData() or 1.0))
        self._vplayer.setPosition(start)
        self._live = True
        self._live_active_covers = None
        self.view.set_live(True)
        self._apply_sub_style()
        active_ids = self._sync_live_cover_selection(self._cur_t, force=True)
        self.view.update_live(self.proj.covers, self._cur_t, self._subtitle_at(self._cur_t),
                              active_ids[0] if active_ids else None, selected_ids=active_ids)
        self._vplayer.play()

    def _pause_video(self, stop_at: float | None = None) -> None:
        """Dừng phát và quay về ảnh tĩnh đúng tại vị trí dừng (để vẽ/đặt vùng che chính xác)."""
        self._play_stop_at = None
        self._play_seek_target = None
        if not self._live:
            return
        self._vplayer.pause()
        self._end_live(stop_at=stop_at)

    def _end_live(self, stop_at: float | None = None) -> None:
        self._play_stop_at = None
        self._play_seek_target = None
        if self._live:
            pos = self._vplayer.position()
            self._live = False
            self._cur_t = stop_at if stop_at is not None else pos / 1000.0
            if stop_at is not None:
                self._vplayer.setPosition(int(round(stop_at * 1000)))
            self.slider.blockSignals(True)
            self.slider.setValue(max(0, min(self.slider.maximum(), int(round(self._cur_t * 10)))))
            self.slider.blockSignals(False)
            self._update_time_label()
            self.timeline.set_time(self._cur_t)
        else:
            self._vplayer.stop()
        self._voice_stop()
        self._vaudio.setVolume(0.8)
        self._live_active_covers = None
        pinned = self._pinned_cover_id
        self.view.set_live(False)
        if pinned is not None and self.proj and any(c.id == pinned for c in self.proj.covers):
            self._select_single_cover_state(pinned, refresh_frame=False)
        self.btn_play.setText("▶ Phát")
        if self.proj:
            self._frame_timer.start()

    def _on_vpos(self, ms: int) -> None:
        if not self._live or not self.proj:
            return
        t = ms / 1000.0
        if self._play_seek_target is not None:
            span = (self._play_stop_at - self._play_seek_target) if self._play_stop_at is not None else 1.0
            tol = max(0.08, min(0.4, span * 0.5))
            if abs(t - self._play_seek_target) <= tol or time.monotonic() >= self._play_seek_deadline:
                self._play_seek_target = None
            else:
                return
        if self._play_stop_at is not None and t >= self._play_stop_at:
            self._pause_video(stop_at=self._play_stop_at)
            return
        self._cur_t = t
        self.slider.blockSignals(True)
        self.slider.setValue(int(ms / 100))
        self.slider.blockSignals(False)
        self._update_time_label()
        self.timeline.set_time(t, follow=True)
        self._apply_sub_style()
        if self._pinned_cover_id is not None and any(c.id == self._pinned_cover_id for c in self.proj.covers):
            pid = self._pinned_cover_id
            self.view.update_live(self.proj.covers, t, self._subtitle_at(t), pid, selected_ids={pid})
        else:
            active_ids = self._sync_live_cover_selection(t)
            self.view.update_live(self.proj.covers, t, self._subtitle_at(t),
                                  active_ids[0] if active_ids else None, selected_ids=active_ids)
        self._voice_sync(t)

    def _on_vstate(self, state) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.btn_play.setText("⏸ Dừng" if playing else "▶ Phát")
        if self._live and state == QMediaPlayer.PlaybackState.StoppedState:     # hết video
            self._end_live()

    def _on_space(self) -> None:
        """Space = phát/dừng, trừ khi đang gõ chữ hoặc đang đứng trên một nút (khi đó Space là bấm nút)."""
        if self._is_typing_focus():
            return
        fw = QApplication.focusWidget()
        if isinstance(fw, QAbstractButton) and fw is not self.btn_play:
            fw.click()
            return
        self.toggle_play()

    def _frame_path(self) -> str | None:
        if not self.proj:
            return None
        key = int(round(self._cur_t * 25))   # độ mịn 40ms (~25fps) để bước từng khung hình mượt
        if key in self._frame_cache and Path(self._frame_cache[key]).is_file():
            return self._frame_cache[key]
        out = self.proj.path("preview", f"p_{key:06d}.png")
        try:
            r = subprocess.run([media.find_ffmpeg(), "-y", "-v", "error", "-ss", f"{self._cur_t:.3f}", "-i", self.proj.video,
                                "-frames:v", "1", str(out)], capture_output=True, timeout=30,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:  # noqa: BLE001
            return None
        if r.returncode != 0 or not out.is_file():
            return None
        self._frame_cache[key] = str(out)
        return str(out)

    def _refresh_frame(self) -> None:
        if not self.proj:
            self.view.show_frame(None, [], 0)
            return
        t = self._cur_t
        self._apply_sub_style()
        sel_ids = self._selected_cover_ids()
        primary_id = self._pinned_cover_id if (self._pinned_cover_id in sel_ids) else self._selected_cover_id()
        if self._live:                      # đang phát: chỉ làm mới vùng che/phụ đề, giữ nguyên video
            t = self._cur_t if self._play_seek_target is not None else self._vplayer.position() / 1000.0
            self.view.update_live(self.proj.covers, t, self._subtitle_at(t), primary_id, selected_ids=sel_ids)
            return
        self.view.show_frame(self._frame_path(), self.proj.covers, t, self._subtitle_at(t), primary_id, selected_ids=sel_ids)

    def closeEvent(self, e) -> None:
        if self.task is not None:
            if QMessageBox.question(self, APP_NAME, "Đang chạy một tác vụ. Dừng và đóng cửa sổ?") != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
            proc.cancel()
            self.task.wait(8000)
        if self._silent_task is not None and self._silent_task.isRunning():
            self._silent_task.wait(1500)
        if self._log_dlg is not None:
            self._log_dlg.close()
        self._vplayer.stop()
        self._voice.stop()
        self.save_project()
        super().closeEvent(e)
