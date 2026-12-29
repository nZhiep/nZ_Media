"""Cửa sổ chính nZ ComicVideoEditor — Kéo thả tiếng Việt, Thanh Play xem trước, Chỉnh HH:MM:SS & Timeline ngang CapCut."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from PIL import Image
from PySide6.QtCore import Qt, QTime, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDragEnterEvent, QDropEvent, QImage, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTimeEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, APP_VERSION, config, exporters, handoff, media, nzm_render, ocr, render
from ..project import (
    ClipSegment,
    ComicProject,
    OutputTargets,
    SyncSettings,
    TransitionSettings,
    VideoSettings,
    format_timestamp,
)
from ..transitions import (
    ENCODER_PRESETS,
    FIT_MODES,
    KEN_BURNS_MODES,
    OCR_MODES,
    RESOLUTION_PRESETS,
    SYNC_MODES,
    TRANSITION_PRESETS,
    resolve_xfade_name,
    transition_label,
)
from .timeline_widget import CapCutTimelineWidget, _fmt_hms
from .workers import ExportWorker, SyncWorker


def pil_to_qpixmap(im: Image.Image) -> QPixmap:
    rgb = im.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    qimg = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888)
    return QPixmap.fromImage(qimg.copy())


def sec_to_qtime(sec: float) -> QTime:
    ms = max(0, min(86_399_999, int(round(sec * 1000.0))))
    return QTime(0, 0, 0, 0).addMSecs(ms)


def qtime_to_sec(t: QTime) -> float:
    return round(QTime(0, 0, 0, 0).msecsTo(t) / 1000.0, 3)


class DropZoneBanner(QFrame):
    filesDropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMinimumHeight(74)
        self._set_hover(False)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(3)
        title = QLabel("📥 KÉO & THẢ THƯ MỤC TRUYỆN HOẶC TỆP VÀO ĐÂY")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-weight: 700; font-size: 10.5pt; color: #c7d2fe; background: transparent; border: none;")
        sub = QLabel("Hỗ trợ thả nguyên thư mục dự án (Ảnh + MP3/WAV + TXT), nhiều ảnh lẻ hoặc file .nzcomic.json")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setWordWrap(True)
        sub.setStyleSheet("font-size: 8.8pt; color: #94a3b8; background: transparent; border: none;")
        lay.addWidget(title)
        lay.addWidget(sub)

    def _set_hover(self, active: bool) -> None:
        if active:
            self.setStyleSheet("QFrame { background: #1e294b; border: 2px dashed #6366f1; border-radius: 10px; }")
        else:
            self.setStyleSheet("QFrame { background: #121724; border: 2px dashed #334155; border-radius: 10px; }")

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            self._set_hover(True)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:
        self._set_hover(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_hover(False)
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.filesDropped.emit(paths)
            event.acceptProposedAction()


class PreviewCanvas(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(420, 240)
        self.setStyleSheet(
            "background: #090b10; border: 1px solid #242c3d; border-radius: 10px; color: #64748b;"
        )
        self.setText("Chưa có khung hình xem trước\nHãy nạp dữ liệu mẫu hoặc kéo thả ảnh truyện vào ứng dụng")
        self._source_pixmap: Optional[QPixmap] = None

    def set_pil_image(self, im: Image.Image) -> None:
        self._source_pixmap = pil_to_qpixmap(im)
        self._refresh_scaled()

    def _refresh_scaled(self) -> None:
        if self._source_pixmap is None:
            return
        scaled = self._source_pixmap.scaled(
            max(64, self.width() - 12),
            max(64, self.height() - 12),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.setPixmap(scaled)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh_scaled()


class MainWindow(QMainWindow):
    def __init__(
        self,
        initial_path: Optional[Path] = None,
        handoff_data: Optional[dict] = None,
        nzm_project: Optional[Path] = None,
    ):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION} — Dựng Video Đọc Truyện Tranh Tự Động (nZ System)")
        self.resize(1420, 880)
        self.setAcceptDrops(True)

        self.project = ComicProject(output_dir=str(config.output_root_dir()))
        self.nzm_project_dir: Path | None = None
        self._last_exported_video: str = ""
        self._image_paths: list[Path] = []
        self._frame_cache: dict[tuple[str, int, int, str], Image.Image] = {}
        self._sync_worker: Optional[SyncWorker] = None
        self._export_worker: Optional[ExportWorker] = None
        self._updating_ui = False
        self._selected_idx: int = -1
        self._playhead_sec: float = 0.0
        self._user_dragging_slider = False

        # Trình phát âm thanh & đồng bộ Preview + Timeline ngang
        self._player = QMediaPlayer(self)
        self._audio_out = QAudioOutput(self)
        self._audio_out.setVolume(0.95)
        self._player.setAudioOutput(self._audio_out)
        self._player.positionChanged.connect(self._on_audio_position)
        self._player.playbackStateChanged.connect(self._on_playback_state_changed)
        self._play_stop_ms: int = 0

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)
        self._anim_timer.timeout.connect(self._tick_manual_transition)
        self._anim_state: Optional[tuple[Image.Image, Image.Image, str, int, int]] = None

        self._build_ui()

        h_proj = (handoff_data or {}).get("project_path") if isinstance(handoff_data, dict) else None
        if nzm_project:
            self.open_nzm_project(nzm_project)
        elif h_proj and (str(h_proj).endswith(".nzmproject") or Path(str(h_proj)).is_dir()):
            self.open_nzm_project(str(h_proj))
        elif handoff_data:
            self.apply_handoff(handoff_data)
        elif initial_path and initial_path.exists():
            if initial_path.name.endswith(".nzmproject") or (initial_path / "project.json").is_file():
                self.open_nzm_project(initial_path)
            else:
                self._handle_dropped_paths([str(initial_path)])
        elif config.DEFAULT_SAMPLE_DIR.is_dir():
            self._load_sample_nuhoangmeo(silent=True)

    # ---------------- Xây dựng giao diện ----------------
    def _build_ui(self) -> None:
        tb = QToolBar("Thanh công cụ chính", self)
        tb.setMovable(False)
        self.addToolBar(tb)

        act_sample = QAction("⚡ Nạp mẫu Nữ Hoàng Mèo", self)
        act_sample.triggered.connect(lambda: self._load_sample_nuhoangmeo(silent=False))
        tb.addAction(act_sample)

        act_open_folder = QAction("📁 Mở thư mục truyện", self)
        act_open_folder.triggered.connect(self._pick_project_folder)
        tb.addAction(act_open_folder)

        act_load_proj = QAction("📂 Mở dự án (.nzcomic)", self)
        act_load_proj.triggered.connect(self._open_project_json)
        tb.addAction(act_load_proj)

        act_save_proj = QAction("💾 Lưu dự án", self)
        act_save_proj.triggered.connect(self._save_project_json)
        tb.addAction(act_save_proj)

        self.act_open_nzm = QAction("📦 Mở .nzmproject", self)
        self.act_open_nzm.triggered.connect(self._pick_open_nzm_project)
        tb.addAction(self.act_open_nzm)

        self.act_save_nzm = QAction("💾 Lưu .nzmproject", self)
        self.act_save_nzm.triggered.connect(lambda: self.save_nzm_project())
        tb.addAction(self.act_save_nzm)

        tb.addSeparator()
        gpu_lbl = "GPU CUDA Sẵn sàng" if config.cuda_ready() else "Chế độ CPU"
        nvenc_lbl = "NVENC Bật" if media.has_encoder("h264_nvenc") else "x264"
        qwen_lbl = "Qwen3-VL-4B: Sẵn sàng" if ocr.qwen3vl_available() else "Qwen3-VL: Chưa cài"
        badge = QLabel(f"  🟢 {gpu_lbl}  |  🎞 {nvenc_lbl}  |  🧠 {qwen_lbl}  ")
        badge.setStyleSheet("color: #86efac; font-weight: 600;")
        tb.addWidget(badge)

        central = QWidget(self)
        self.setCentralWidget(central)
        root_lay = QVBoxLayout(central)
        root_lay.setContentsMargins(10, 8, 10, 8)
        root_lay.setSpacing(8)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        root_lay.addWidget(splitter, 1)

        # ---- Cột Trái: 3 Tab Cấu hình ----
        left_tabs = QTabWidget(self)
        left_tabs.setMinimumWidth(430)
        left_tabs.setMaximumWidth(520)
        left_tabs.addTab(self._wrap_scroll(self._build_tab_inputs()), "1. Nguồn & Đồng bộ".replace("&", "&&"))
        left_tabs.addTab(self._wrap_scroll(self._build_tab_visuals()), "2. Khung & Hiệu ứng".replace("&", "&&"))
        left_tabs.addTab(self._wrap_scroll(self._build_tab_outputs()), "3. Dữ liệu đầu ra")
        splitter.addWidget(left_tabs)

        # ---- Cột Phải: Preview + Thanh Play + Inspector HH:MM:SS + Timeline ngang CapCut ----
        right_panel = self._build_right_panel()
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)

        # ---- Thanh Tiến trình Dưới cùng ----
        bottom_bar = QHBoxLayout()
        self.lbl_status = QLabel("Sẵn sàng. Kéo thả thư mục truyện hoặc bấm 'Tự động Phân tích & Đồng bộ Timeline'.")
        self.lbl_status.setStyleSheet("color: #cbd5e1;")
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("%p%")
        self.progress_bar.setFixedWidth(250)

        self.btn_cancel_job = QPushButton("✖ Huỷ tác vụ")
        self.btn_cancel_job.setObjectName("danger")
        self.btn_cancel_job.setEnabled(False)
        self.btn_cancel_job.clicked.connect(self._cancel_active_job)

        bottom_bar.addWidget(self.lbl_status, 1)
        bottom_bar.addWidget(self.progress_bar)
        bottom_bar.addWidget(self.btn_cancel_job)
        root_lay.addLayout(bottom_bar)

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        sc = QScrollArea(self)
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setWidget(inner)
        return sc

    def _build_tab_inputs(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        self.drop_banner = DropZoneBanner(self)
        self.drop_banner.filesDropped.connect(self._handle_dropped_paths)
        lay.addWidget(self.drop_banner)

        grp_src = QGroupBox("Dữ liệu đầu vào (Có thể kéo thả từng mục)")
        fl = QVBoxLayout(grp_src)
        fl.setSpacing(8)

        for lbl_txt, row_lay in ():
            pass
        lbl_img = QLabel("🖼 Thư mục ảnh truyện tranh (tự xếp 1, 2, ..., 10, 25):")
        lbl_img.setWordWrap(True)
        fl.addWidget(lbl_img)
        row_img = QHBoxLayout()
        self.edt_img_dir = QLineEdit()
        self.edt_img_dir.setPlaceholderText("Đường dẫn thư mục chứa ảnh truyện...")
        self.edt_img_dir.editingFinished.connect(self._on_img_dir_edited)
        btn_img_dir = QPushButton("Thư mục")
        btn_img_dir.clicked.connect(self._pick_image_dir)
        btn_img_files = QPushButton("Ảnh lẻ")
        btn_img_files.clicked.connect(self._pick_image_files)
        row_img.addWidget(self.edt_img_dir, 1)
        row_img.addWidget(btn_img_dir)
        row_img.addWidget(btn_img_files)
        fl.addLayout(row_img)
        self.lbl_img_summary = QLabel("Chưa nạp ảnh nào.")
        self.lbl_img_summary.setStyleSheet("color: #93c5fd; font-size: 9pt;")
        fl.addWidget(self.lbl_img_summary)

        lbl_aud = QLabel("🎙 Âm thanh giọng đọc (.mp3, .wav, .m4a, .flac):")
        lbl_aud.setWordWrap(True)
        fl.addWidget(lbl_aud)
        row_aud = QHBoxLayout()
        self.edt_audio = QLineEdit()
        self.edt_audio.setPlaceholderText("Đường dẫn file giọng đọc...")
        self.edt_audio.editingFinished.connect(self._on_audio_edited)
        btn_aud = QPushButton("Chọn...")
        btn_aud.clicked.connect(self._pick_audio_file)
        row_aud.addWidget(self.edt_audio, 1)
        row_aud.addWidget(btn_aud)
        fl.addLayout(row_aud)
        self.lbl_audio_summary = QLabel("Chưa chọn tệp âm thanh.")
        self.lbl_audio_summary.setStyleSheet("color: #93c5fd; font-size: 9pt;")
        fl.addWidget(self.lbl_audio_summary)

        lbl_txt = QLabel("📄 Văn bản truyện chuẩn (.txt / .md — tùy chọn):")
        lbl_txt.setWordWrap(True)
        fl.addWidget(lbl_txt)
        row_txt = QHBoxLayout()
        self.edt_script = QLineEdit()
        self.edt_script.setPlaceholderText("Tùy chọn: Đường dẫn file text kịch bản truyện...")
        btn_txt = QPushButton("Chọn...")
        btn_txt.clicked.connect(self._pick_script_file)
        btn_clr_txt = QPushButton("Xoá")
        btn_clr_txt.clicked.connect(lambda: self.edt_script.clear())
        row_txt.addWidget(self.edt_script, 1)
        row_txt.addWidget(btn_txt)
        row_txt.addWidget(btn_clr_txt)
        fl.addLayout(row_txt)

        lay.addWidget(grp_src)

        grp_sync = QGroupBox("Thuật toán AI Xác định Vị trí Ghép ảnh")
        sf = QFormLayout(grp_sync)
        sf.setSpacing(8)

        self.cmb_sync_mode = QComboBox()
        self.cmb_sync_mode.setMinimumContentsLength(12)
        self.cmb_sync_mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for k, lbl in SYNC_MODES:
            self.cmb_sync_mode.addItem(lbl, k)
        sf.addRow("Chế độ khớp:", self.cmb_sync_mode)

        self.cmb_whisper = QComboBox()
        self.cmb_whisper.setMinimumContentsLength(12)
        self.cmb_whisper.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_whisper.addItem("small — Nhanh & Chính xác (GPU/CPU)", "small")
        self.cmb_whisper.addItem("medium — Độ chính xác cao hơn", "medium")
        self.cmb_whisper.addItem("large-v3 — Tối đa cho GPU RTX 8GB+", "large-v3")
        self.cmb_whisper.addItem("tiny — Siêu nhẹ nháp nhanh", "tiny")
        sf.addRow("Mô hình Whisper:", self.cmb_whisper)

        self.cmb_ocr_mode = QComboBox()
        self.cmb_ocr_mode.setMinimumContentsLength(12)
        self.cmb_ocr_mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for k, lbl in OCR_MODES:
            self.cmb_ocr_mode.addItem(lbl, k)
        sf.addRow("Bộ đọc chữ ảnh:", self.cmb_ocr_mode)

        self.chk_snap_silence = QCheckBox("Tự hút điểm chuyển vào khoảng nghỉ (VAD)")
        self.chk_snap_silence.setChecked(True)
        sf.addRow("", self.chk_snap_silence)

        self.chk_ai_reasoning = QCheckBox("Suy luận ngữ cảnh lời đọc bằng Qwen3-VL (Intro / Cảnh / Outro)")
        self.chk_ai_reasoning.setChecked(ocr.qwen3vl_available())
        self.chk_ai_reasoning.setToolTip("AI đọc text của file âm thanh để hiểu đoạn nào là Intro mở đầu, diễn biến cảnh nào, Outro kết thúc")
        sf.addRow("", self.chk_ai_reasoning)

        lay.addWidget(grp_sync)

        self.btn_run_sync = QPushButton("🔍 Tự động Phân tích && Đồng bộ Timeline")
        self.btn_run_sync.setObjectName("primary")
        self.btn_run_sync.setMinimumHeight(42)
        self.btn_run_sync.clicked.connect(self._start_sync)
        lay.addWidget(self.btn_run_sync)

        lay.addStretch(1)
        return w

    def _build_tab_visuals(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        grp_res = QGroupBox("Kích thước Khung hình Video")
        rf = QFormLayout(grp_res)
        rf.setSpacing(8)

        self.cmb_res_preset = QComboBox()
        for pid, lbl, rw, rh in RESOLUTION_PRESETS:
            self.cmb_res_preset.addItem(lbl, (pid, rw, rh))
        self.cmb_res_preset.currentIndexChanged.connect(self._on_res_preset_changed)
        rf.addRow("Tỷ lệ mẫu:", self.cmb_res_preset)

        wh_row = QHBoxLayout()
        self.spn_width = QSpinBox()
        self.spn_width.setRange(320, 7680)
        self.spn_width.setSingleStep(16)
        self.spn_width.setValue(1920)
        self.spn_width.setSuffix(" px")
        self.spn_width.valueChanged.connect(self._on_visual_param_changed)

        self.spn_height = QSpinBox()
        self.spn_height.setRange(320, 7680)
        self.spn_height.setSingleStep(16)
        self.spn_height.setValue(1080)
        self.spn_height.setSuffix(" px")
        self.spn_height.valueChanged.connect(self._on_visual_param_changed)

        wh_row.addWidget(self.spn_width, 1)
        wh_row.addWidget(QLabel("×"))
        wh_row.addWidget(self.spn_height, 1)
        rf.addRow("Rộng × Cao:", wh_row)

        self.cmb_fit_mode = QComboBox()
        for k, lbl in FIT_MODES:
            self.cmb_fit_mode.addItem(lbl, k)
        self.cmb_fit_mode.currentIndexChanged.connect(self._on_visual_param_changed)
        rf.addRow("Chế độ dàn trang:", self.cmb_fit_mode)

        self.cmb_fps = QComboBox()
        for fval, flbl in ((24, "24 FPS — Điện ảnh nhẹ"), (30, "30 FPS — Chuẩn YouTube / TikTok"), (60, "60 FPS — Siêu mượt")):
            self.cmb_fps.addItem(flbl, fval)
        self.cmb_fps.setCurrentIndex(1)
        rf.addRow("Tốc độ khung:", self.cmb_fps)

        lay.addWidget(grp_res)

        grp_tr = QGroupBox("Hiệu ứng Chuyển cảnh Mượt & Chuyển động")
        tf = QFormLayout(grp_tr)
        tf.setSpacing(8)

        self.cmb_transition = QComboBox()
        for k, lbl in TRANSITION_PRESETS:
            self.cmb_transition.addItem(lbl, k)
        self.cmb_transition.currentIndexChanged.connect(self._refresh_views_keep_selection)
        tf.addRow("Kiểu chuyển cảnh:", self.cmb_transition)

        self.spn_trans_dur = QDoubleSpinBox()
        self.spn_trans_dur.setRange(0.20, 2.50)
        self.spn_trans_dur.setSingleStep(0.10)
        self.spn_trans_dur.setValue(0.65)
        self.spn_trans_dur.setSuffix(" giây")
        tf.addRow("Độ dài chuyển cảnh:", self.spn_trans_dur)

        self.cmb_ken_burns = QComboBox()
        for k, lbl in KEN_BURNS_MODES:
            self.cmb_ken_burns.addItem(lbl, k)
        tf.addRow("Động tác máy quay:", self.cmb_ken_burns)

        self.chk_fade_ends = QCheckBox("Mờ êm mở đầu (Fade-in) & kết thúc video (Fade-out)")
        self.chk_fade_ends.setChecked(True)
        tf.addRow("", self.chk_fade_ends)

        btn_preview_tr = QPushButton("✨ Chạy thử Hiệu ứng chuyển cảnh trên màn Xem trước")
        btn_preview_tr.clicked.connect(self._preview_transition_only)
        tf.addRow("", btn_preview_tr)

        lay.addWidget(grp_tr)
        lay.addStretch(1)
        return w

    def _build_tab_outputs(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        grp_dest = QGroupBox("Vị trí Lưu & Chuẩn Mã hóa Video")
        df = QFormLayout(grp_dest)
        df.setSpacing(8)

        row_odir = QHBoxLayout()
        self.edt_out_dir = QLineEdit(self.project.output_dir)
        btn_odir = QPushButton("Chọn...")
        btn_odir.clicked.connect(self._pick_output_dir)
        row_odir.addWidget(self.edt_out_dir, 1)
        row_odir.addWidget(btn_odir)
        df.addRow("Thư mục lưu:", row_odir)

        self.edt_out_name = QLineEdit("NuHoangMeo_Full")
        df.addRow("Tên tệp gốc:", self.edt_out_name)

        self.cmb_container = QComboBox()
        self.cmb_container.addItem("MP4 (.mp4) — Chuẩn phổ biến YouTube / TikTok / Điện thoại", "mp4")
        self.cmb_container.addItem("MKV (.mkv) — An toàn cho file dài nhiều giờ", "mkv")
        self.cmb_container.addItem("MOV (.mov) — Dựng hậu kỳ Apple / Premiere", "mov")
        df.addRow("Định dạng Video:", self.cmb_container)

        self.cmb_encoder = QComboBox()
        for k, lbl in ENCODER_PRESETS:
            self.cmb_encoder.addItem(lbl, k)
        df.addRow("Bộ mã hóa:", self.cmb_encoder)

        # Bộ dựng video: luồng hiện tại (FFmpeg) hoặc nzm mới (GPU, dựng một lượt, chỉ MP4 H.264)
        self.cmb_engine = QComboBox()
        self.cmb_engine.setToolTip(
            "Hiện tại: dàn khung bằng Pillow + FFmpeg từng cảnh (đủ codec HEVC/AV1, MKV/MOV, mọi chế độ dàn trang).\n"
            "nzm mới: dựng cả video một lượt trên GPU, mã hóa H.264 phần cứng — chỉ MP4/H.264, không có 'kéo giãn',\n"
            "âm thanh .wav/.mp3, không xuất thử một phần. Ngoài phạm vi đó tự dùng luồng hiện tại (có ghi chú sau khi xuất)."
        )
        nzm_ok = nzm_render.available()
        for k, lbl in nzm_render.ENGINES:
            self.cmb_engine.addItem(lbl if (k != "nzm" or nzm_ok) else lbl + " (chưa cài nzm)", k)
            if k == "nzm" and not nzm_ok:
                self.cmb_engine.model().item(self.cmb_engine.count() - 1).setEnabled(False)
        self.cmb_engine.setCurrentIndex(max(0, self.cmb_engine.findData(nzm_render.load_engine_pref())))
        self.cmb_engine.currentIndexChanged.connect(lambda _i: nzm_render.save_engine_pref(self.cmb_engine.currentData() or "classic"))
        df.addRow("Bộ dựng video:", self.cmb_engine)

        self.spn_quality = QSpinBox()
        self.spn_quality.setRange(15, 30)
        self.spn_quality.setValue(20)
        df.addRow("Chất lượng (CQ/CRF):", self.spn_quality)

        self.chk_faststart = QCheckBox("Chuẩn hóa YouTube / TikTok (+faststart, AAC 192kbps 48kHz)")
        self.chk_faststart.setChecked(True)
        df.addRow("", self.chk_faststart)

        lay.addWidget(grp_dest)

        grp_targets = QGroupBox("Chọn Các Dữ liệu Đầu ra Muốn Xuất")
        tl = QVBoxLayout(grp_targets)
        tl.setSpacing(7)

        self.chk_out_video = QCheckBox("🎬 Video đọc truyện hoàn chỉnh (có hiệu ứng chuyển cảnh & âm thanh)")
        self.chk_out_video.setChecked(True)
        self.chk_out_concat_txt = QCheckBox("📜 Tệp danh sách ghép chuẩn FFmpeg Concat (_concat.txt)")
        self.chk_out_concat_txt.setChecked(True)
        self.chk_out_timeline = QCheckBox("📊 Bảng dữ liệu Timeline chi tiết (_timeline.json & .csv mở Excel)")
        self.chk_out_timeline.setChecked(True)
        self.chk_out_srt = QCheckBox("💬 Phụ đề rời (.srt — tắt mặc định để trình phát không tự hiện chữ đè lên tranh)")
        self.chk_out_srt.setChecked(False)
        self.chk_out_frames = QCheckBox("🖼 Xuất kèm bộ ảnh trang truyện đã dàn khung nền mờ (_frames/)")
        self.chk_out_frames.setChecked(False)

        for cb in (
            self.chk_out_video,
            self.chk_out_concat_txt,
            self.chk_out_timeline,
            self.chk_out_srt,
            self.chk_out_frames,
        ):
            tl.addWidget(cb)
        lay.addWidget(grp_targets)

        row_exp = QHBoxLayout()
        self.btn_export_sample = QPushButton("🧪 Xuất thử nhanh (3 cảnh đầu)")
        self.btn_export_sample.setMinimumHeight(40)
        self.btn_export_sample.clicked.connect(lambda: self._start_export(max_clips=3))

        self.btn_export_full = QPushButton("🎬 Xuất Video & Dữ liệu Hoàn chỉnh")
        self.btn_export_full.setObjectName("accent")
        self.btn_export_full.setMinimumHeight(40)
        self.btn_export_full.clicked.connect(lambda: self._start_export(max_clips=None))

        row_exp.addWidget(self.btn_export_sample)
        row_exp.addWidget(self.btn_export_full, 1)
        lay.addLayout(row_exp)

        btn_open_out = QPushButton("📂 Mở thư mục chứa kết quả đầu ra")
        btn_open_out.clicked.connect(self._open_output_folder)
        lay.addWidget(btn_open_out)

        grp_next = QGroupBox("Bước tiếp theo trong hệ sinh thái nZ")
        nl = QVBoxLayout(grp_next)
        nl.setSpacing(6)
        self.btn_send_caption = QPushButton("💬 Chuyển Video sang Lồng Phụ Đề (nZ Caption) →")
        self.btn_send_caption.setMinimumHeight(36)
        self.btn_send_caption.setEnabled(False)
        self.btn_send_caption.clicked.connect(self._send_to_caption_video)
        self.chk_close_after_handoff = QCheckBox("Tự đóng nZ Comic sau khi chuyển để nhả 100% VRAM")
        self.chk_close_after_handoff.setChecked(True)
        nl.addWidget(self.btn_send_caption)
        nl.addWidget(self.chk_close_after_handoff)
        lay.addWidget(grp_next)

        lay.addStretch(1)
        return w

    def _build_right_panel(self) -> QWidget:
        panel = QWidget(self)
        vlay = QVBoxLayout(panel)
        vlay.setContentsMargins(4, 0, 0, 0)
        vlay.setSpacing(8)

        vsplit = QSplitter(Qt.Orientation.Vertical, panel)
        vlay.addWidget(vsplit, 1)

        # ---- Nửa trên: Màn hình Xem trước + Thanh Play/Seek + Tinh chỉnh HH:MM:SS ----
        top_box = QWidget()
        top_lay = QHBoxLayout(top_box)
        top_lay.setContentsMargins(0, 0, 0, 0)
        top_lay.setSpacing(10)

        prev_col = QVBoxLayout()
        prev_col.setSpacing(6)
        self.preview_canvas = PreviewCanvas(self)
        prev_col.addWidget(self.preview_canvas, 1)

        # Thanh Timeline Play / Seek trực tiếp ngay dưới màn hình hiển thị
        play_frame = QFrame()
        play_frame.setStyleSheet("QFrame { background: #141925; border: 1px solid #242c3d; border-radius: 8px; }")
        pf_lay = QVBoxLayout(play_frame)
        pf_lay.setContentsMargins(10, 6, 10, 6)
        pf_lay.setSpacing(5)

        seek_row = QHBoxLayout()
        self.lbl_play_now = QLabel("00:00:00")
        self.lbl_play_now.setStyleSheet("color: #38bdf8; font-weight: 700; font-family: Consolas, monospace; border: none;")
        self.sld_playhead = QSlider(Qt.Orientation.Horizontal)
        self.sld_playhead.setRange(0, 1000)
        self.sld_playhead.setValue(0)
        self.sld_playhead.sliderPressed.connect(self._on_play_slider_pressed)
        self.sld_playhead.sliderMoved.connect(self._on_play_slider_moved)
        self.sld_playhead.sliderReleased.connect(self._on_play_slider_released)
        self.lbl_play_total = QLabel("00:00:00")
        self.lbl_play_total.setStyleSheet("color: #94a3b8; font-weight: 600; font-family: Consolas, monospace; border: none;")

        seek_row.addWidget(self.lbl_play_now)
        seek_row.addWidget(self.sld_playhead, 1)
        seek_row.addWidget(self.lbl_play_total)
        pf_lay.addLayout(seek_row)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(5)
        self.btn_play_toggle = QPushButton("▶ Phát")
        self.btn_play_toggle.setObjectName("primary")
        self.btn_play_toggle.clicked.connect(self._toggle_play_pause)

        btn_back5 = QPushButton("⏪ -5s")
        btn_back5.clicked.connect(lambda: self._seek_relative(-5.0))
        btn_fwd5 = QPushButton("⏩ +5s")
        btn_fwd5.clicked.connect(lambda: self._seek_relative(5.0))

        self.btn_play_clip = QPushButton("▶ Nghe cảnh này")
        self.btn_play_clip.clicked.connect(self._play_selected_clip_audio)

        self.btn_play_transition = QPushButton("✨ Xem điểm chuyển")
        self.btn_play_transition.clicked.connect(self._play_transition_boundary)

        self.btn_set_cut_here = QPushButton("📍 Đặt kết thúc tại đây")
        self.btn_set_cut_here.setToolTip("Đặt mốc kết thúc của cảnh đang chọn đúng tại vị trí kim phát hiện tại")
        self.btn_set_cut_here.clicked.connect(self._set_clip_end_to_playhead)

        ctrl_row.addWidget(self.btn_play_toggle)
        ctrl_row.addWidget(btn_back5)
        ctrl_row.addWidget(btn_fwd5)
        ctrl_row.addWidget(self.btn_play_clip)
        ctrl_row.addWidget(self.btn_play_transition)
        ctrl_row.addStretch(1)
        ctrl_row.addWidget(self.btn_set_cut_here)
        pf_lay.addLayout(ctrl_row)

        prev_col.addWidget(play_frame)
        top_lay.addLayout(prev_col, 3)

        # Hộp chỉnh chi tiết cảnh đang chọn (dùng Giờ:Phút:Giây trực quan!)
        insp_grp = QGroupBox("Chi tiết && Tinh chỉnh Mốc thời gian (Giờ:Phút:Giây)")
        insp_lay = QVBoxLayout(insp_grp)
        insp_lay.setSpacing(6)

        self.lbl_clip_title = QLabel("Chưa chọn cảnh")
        self.lbl_clip_title.setStyleSheet("font-weight: 700; color: #f8fafc;")
        insp_lay.addWidget(self.lbl_clip_title)

        edit_form = QFormLayout()
        edit_form.setSpacing(6)

        self.lbl_clip_start_hms = QLabel("00:00:00.00")
        self.lbl_clip_start_hms.setStyleSheet("color: #93c5fd; font-weight: 600; font-family: Consolas, monospace;")
        edit_form.addRow("Bắt đầu (G:P:G):", self.lbl_clip_start_hms)

        self.time_clip_end = QTimeEdit()
        self.time_clip_end.setDisplayFormat("HH:mm:ss.zz")
        self.time_clip_end.setTime(QTime(0, 0, 0, 0))
        self.time_clip_end.setToolTip("Chỉnh trực tiếp Giờ : Phút : Giây . Phần trăm giây")
        btn_apply_end = QPushButton("Áp dụng")
        btn_apply_end.setObjectName("primary")
        btn_apply_end.clicked.connect(self._apply_manual_clip_end)
        end_row = QHBoxLayout()
        end_row.addWidget(self.time_clip_end, 1)
        end_row.addWidget(btn_apply_end)
        edit_form.addRow("Kết thúc (G:P:G):", end_row)

        # Nút tinh chỉnh nhanh ±giây
        nudge_row = QHBoxLayout()
        nudge_row.setSpacing(4)
        for lbl, delta in (("-2s", -2.0), ("-0.5s", -0.5), ("+0.5s", 0.5), ("+2s", 2.0)):
            b = QPushButton(lbl)
            b.setStyleSheet("padding: 3px 7px; font-size: 8.8pt;")
            b.clicked.connect(lambda _=False, d=delta: self._nudge_selected_clip_end(d))
            nudge_row.addWidget(b)
        edit_form.addRow("Chỉnh nhanh:", nudge_row)

        self.lbl_clip_dur_hms = QLabel("00:00:00.00")
        self.lbl_clip_dur_hms.setStyleSheet("color: #4ade80; font-weight: 600; font-family: Consolas, monospace;")
        edit_form.addRow("Thời lượng cảnh:", self.lbl_clip_dur_hms)

        self.cmb_clip_trans = QComboBox()
        self.cmb_clip_trans.addItem("Theo hiệu ứng mặc định chung", "default")
        for k, lbl in TRANSITION_PRESETS:
            self.cmb_clip_trans.addItem(lbl, k)
        self.cmb_clip_trans.currentIndexChanged.connect(self._on_clip_transition_changed)
        edit_form.addRow("Chuyển cảnh:", self.cmb_clip_trans)
        insp_lay.addLayout(edit_form)

        insp_lay.addWidget(QLabel("Chữ OCR đọc từ trang truyện:"))
        self.txt_ocr_view = QPlainTextEdit()
        self.txt_ocr_view.setReadOnly(True)
        self.txt_ocr_view.setMaximumHeight(64)
        insp_lay.addWidget(self.txt_ocr_view)

        insp_lay.addWidget(QLabel("Đoạn văn / lời đọc đã khớp:"))
        self.txt_match_view = QPlainTextEdit()
        self.txt_match_view.setReadOnly(True)
        insp_lay.addWidget(self.txt_match_view, 1)

        top_lay.addWidget(insp_grp, 2)
        vsplit.addWidget(top_box)

        # ---- Nửa dưới: Timeline Ngang kiểu CapCut (Mặc định) + Tab Danh sách Chi tiết ----
        bottom_tabs = QTabWidget(self)

        # Tab 1: CapCut Horizontal Timeline
        capcut_tab = QWidget()
        cc_lay = QVBoxLayout(capcut_tab)
        cc_lay.setContentsMargins(8, 8, 8, 8)
        cc_lay.setSpacing(6)

        cc_actions = QHBoxLayout()
        btn_left = QPushButton("⬅ Đưa ảnh sang trái")
        btn_left.clicked.connect(lambda: self._move_selected_clip(-1))
        btn_right = QPushButton("➡ Đưa ảnh sang phải")
        btn_right.clicked.connect(lambda: self._move_selected_clip(1))
        btn_even = QPushButton("⚖ Chia đều thời lượng nháp")
        btn_even.clicked.connect(self._distribute_evenly_fallback)
        cc_actions.addWidget(btn_left)
        cc_actions.addWidget(btn_right)
        cc_actions.addWidget(btn_even)
        cc_actions.addStretch(1)
        hint = QLabel("💡 Mẹo: Kéo thanh ngăn giữa 2 thẻ ảnh để rút ngắn / kéo dài độ dài cảnh • Bấm đúp thẻ để phát ngay")
        hint.setStyleSheet("color: #94a3b8; font-size: 8.8pt;")
        cc_actions.addWidget(hint)
        cc_lay.addLayout(cc_actions)

        self.timeline = CapCutTimelineWidget(self)
        self.timeline.clipSelected.connect(self._on_timeline_clip_selected)
        self.timeline.clipDoubleClicked.connect(self._on_timeline_clip_double_clicked)
        self.timeline.playheadMoved.connect(self._on_timeline_playhead_scrubbed)
        self.timeline.boundaryChanged.connect(self._on_timeline_boundary_dragged)
        cc_lay.addWidget(self.timeline, 1)

        bottom_tabs.addTab(capcut_tab, "🎞 Dòng thời gian Ngang (CapCut)")

        # Tab 2: Bảng danh sách chi tiết (đồng bộ 2 chiều, hiển thị HH:MM:SS)
        list_tab = QWidget()
        lt_lay = QVBoxLayout(list_tab)
        lt_lay.setContentsMargins(8, 8, 8, 8)
        self.table = QTableWidget(0, 8, self)
        self.table.setHorizontalHeaderLabels(
            ["#", "Trang ảnh", "Bắt đầu", "Kết thúc", "Thời lượng", "Độ khớp", "Chuyển cảnh", "Nội dung khớp với giọng đọc"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        for col_i in range(7):
            hh.setSectionResizeMode(col_i, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        lt_lay.addWidget(self.table)
        bottom_tabs.addTab(list_tab, "📋 Bảng danh sách Chi tiết")

        vsplit.addWidget(bottom_tabs)
        vsplit.setStretchFactor(0, 6)
        vsplit.setStretchFactor(1, 4)
        return panel

    # ---------------- Xử lý Kéo thả toàn cửa sổ ----------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self._handle_dropped_paths(paths)
            event.acceptProposedAction()

    def _handle_dropped_paths(self, raw_paths: list[str]) -> None:
        for rp in raw_paths:
            if rp.lower().endswith(".nzcomic.json") and Path(rp).is_file():
                self._load_project_file(Path(rp))
                return

        disc = media.discover_project_inputs(raw_paths)
        changed = False
        if disc.images:
            self._image_paths = disc.images
            if disc.image_dir:
                self.edt_img_dir.setText(str(disc.image_dir))
            self.lbl_img_summary.setText(
                f"✓ Đã nạp {len(self._image_paths)} ảnh ({self._image_paths[0].name} → {self._image_paths[-1].name})"
            )
            changed = True

        if disc.audio_path:
            self.edt_audio.setText(str(disc.audio_path))
            self._probe_and_update_audio_label(disc.audio_path)
            stem = disc.audio_path.stem
            self.edt_out_name.setText(f"{stem}_ComicVideo")
            self.project.title = stem
            changed = True

        if disc.script_path:
            self.edt_script.setText(str(disc.script_path))
            changed = True

        if changed:
            if self._image_paths:
                self._populate_initial_preview_clips()
            self._set_status(
                f"Đã nhận dữ liệu kéo thả: {len(self._image_paths)} ảnh"
                + (f", âm thanh {Path(self.edt_audio.text()).name}" if self.edt_audio.text() else "")
                + (f", văn bản {Path(self.edt_script.text()).name}" if self.edt_script.text() else "")
                + ". Bấm 'Tự động Phân tích & Đồng bộ Timeline' để căn mốc chính xác!"
            )

    def _load_sample_nuhoangmeo(self, silent: bool = False) -> None:
        sample = config.DEFAULT_SAMPLE_DIR
        if not sample.is_dir():
            if not silent:
                QMessageBox.warning(self, APP_NAME, f"Không tìm thấy thư mục mẫu:\n{sample}")
            return
        # Nếu đã có file dự án đồng bộ sẵn trong Output_Video thì nạp luôn để thấy ngay mốc chuẩn
        saved_proj = sample / "Output_Video" / "NuHoangMeo_ComicVideo.nzcomic.json"
        if saved_proj.is_file():
            self._load_project_file(saved_proj)
            if not silent:
                self._set_status("Đã nạp trọn bộ dự án mẫu Nữ Hoàng Mèo (đã đồng bộ sẵn 25 cảnh)!")
            return
        self._handle_dropped_paths([str(sample)])
        self.edt_out_dir.setText(str(sample / "Output_Video"))
        self.edt_out_name.setText("NuHoangMeo_ComicVideo")
        if not silent:
            self._set_status("Đã nạp trọn bộ dữ liệu mẫu Nữ Hoàng Mèo (25 trang ảnh + MP3 57 phút + TXT)!")

    def _probe_and_update_audio_label(self, audio_p: Path) -> None:
        try:
            info = media.probe_audio(audio_p)
            self.project.audio_duration = info.duration
            self.lbl_audio_summary.setText(
                f"✓ Thời lượng: {_fmt_hms(info.duration, False)} | {info.codec.upper()} {info.sample_rate}Hz"
            )
            self.lbl_play_total.setText(_fmt_hms(info.duration, False))
            self.sld_playhead.setRange(0, max(100, int(round(info.duration * 100))))
            self._player.setSource(QUrl.fromLocalFile(str(audio_p)))
        except Exception as exc:
            self.lbl_audio_summary.setText(f"⚠ Lỗi đọc âm thanh: {exc}")

    def _populate_initial_preview_clips(self) -> None:
        if not self._image_paths:
            return
        dur = self.project.audio_duration if self.project.audio_duration > 0 else len(self._image_paths) * 5.0
        step = dur / len(self._image_paths)
        self.project.clips = [
            ClipSegment(
                index=i,
                image_path=str(p),
                start_sec=round(i * step, 3),
                end_sec=round(dur if i == len(self._image_paths) - 1 else (i + 1) * step, 3),
                matched_text="(Chưa chạy đồng bộ AI — đang chia đều tạm thời)",
                confidence=0.0,
            )
            for i, p in enumerate(self._image_paths)
        ]
        self._frame_cache.clear()
        self._refresh_all_views()
        if self.project.clips:
            self._select_clip(0)

    # ---------------- Chọn Tệp / Thư mục ----------------
    def _pick_project_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục dự án truyện (chứa Ảnh, Audio, Text)")
        if d:
            self._handle_dropped_paths([d])

    def _pick_image_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa ảnh truyện tranh")
        if d:
            self.edt_img_dir.setText(d)
            self._on_img_dir_edited()

    def _pick_image_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "Chọn các ảnh truyện tranh", "", "Ảnh truyện (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if files:
            self._image_paths = media.list_images_natural(files)
            self.edt_img_dir.setText(str(self._image_paths[0].parent))
            self.lbl_img_summary.setText(f"✓ Đã chọn {len(self._image_paths)} ảnh lẻ.")
            self._populate_initial_preview_clips()

    def _on_img_dir_edited(self) -> None:
        p = Path(self.edt_img_dir.text().strip())
        if p.is_dir():
            imgs = media.list_images_natural(p)
            if imgs:
                self._image_paths = imgs
                self.lbl_img_summary.setText(f"✓ Đã nạp {len(imgs)} ảnh ({imgs[0].name} → {imgs[-1].name})")
                self._populate_initial_preview_clips()

    def _pick_audio_file(self) -> None:
        f, _ = QFileDialog.getOpenFileName(
            self, "Chọn tệp giọng đọc truyện", "", "Âm thanh (*.mp3 *.wav *.m4a *.flac *.aac *.ogg *.opus)"
        )
        if f:
            self.edt_audio.setText(f)
            self._on_audio_edited()

    def _on_audio_edited(self) -> None:
        p = Path(self.edt_audio.text().strip())
        if p.is_file():
            self._probe_and_update_audio_label(p)

    def _pick_script_file(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Chọn tệp văn bản truyện gốc", "", "Văn bản (*.txt *.md)")
        if f:
            self.edt_script.setText(f)

    def _pick_output_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu kết quả đầu ra", self.edt_out_dir.text())
        if d:
            self.edt_out_dir.setText(d)

    def _open_output_folder(self) -> None:
        out_p = Path(self.edt_out_dir.text().strip() or str(config.output_root_dir()))
        out_p.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(out_p))  # type: ignore[attr-defined]

    # ---------------- Tương tác Kích thước & Xem trước ----------------
    def _on_res_preset_changed(self) -> None:
        pid, rw, rh = self.cmb_res_preset.currentData()
        is_custom = pid == "custom"
        self.spn_width.setEnabled(is_custom)
        self.spn_height.setEnabled(is_custom)
        if not is_custom and rw > 0 and rh > 0:
            self.spn_width.blockSignals(True)
            self.spn_height.blockSignals(True)
            self.spn_width.setValue(rw)
            self.spn_height.setValue(rh)
            self.spn_width.blockSignals(False)
            self.spn_height.blockSignals(False)
        self._on_visual_param_changed()

    def _on_visual_param_changed(self) -> None:
        self._frame_cache.clear()
        self._render_preview_at_time(self._playhead_sec)

    def _get_preview_pil(self, clip_idx: int) -> Optional[Image.Image]:
        if clip_idx < 0 or clip_idx >= len(self.project.clips):
            return None
        c = self.project.clips[clip_idx]
        w, h = self.spn_width.value(), self.spn_height.value()
        scale = min(1.0, 960.0 / max(w, h))
        pw = max(160, int(round(w * scale / 2) * 2))
        ph = max(160, int(round(h * scale / 2) * 2))
        fit = self.cmb_fit_mode.currentData()
        key = (c.image_path, pw, ph, fit)
        if key not in self._frame_cache:
            if len(self._frame_cache) > 32:
                self._frame_cache.clear()
            self._frame_cache[key] = render.compose_comic_frame(c.image_path, pw, ph, fit)
        return self._frame_cache[key]

    def _clip_index_at_time(self, sec: float) -> int:
        clips = self.project.clips
        if not clips:
            return -1
        for i, c in enumerate(clips):
            if c.start_sec <= sec < c.end_sec:
                return i
        return len(clips) - 1

    def _render_preview_at_time(self, sec: float) -> None:
        """Hiển thị đúng khung hình (kể cả hiệu ứng chuyển cảnh mượt tại ranh giới) theo vị trí kim phát."""
        clips = self.project.clips
        if not clips:
            return
        idx = self._clip_index_at_time(sec)
        if idx < 0:
            return

        tdur = self.spn_trans_dur.value()
        half = tdur * 0.5
        def_tr = self.cmb_transition.currentData() or "fade"

        # Kiểm tra nếu đang nằm trong vùng chuyển cảnh với cảnh trước (idx - 1 -> idx)
        if idx > 0 and tdur > 0.05 and (sec - clips[idx].start_sec) < half:
            prev_c = clips[idx - 1]
            eff = prev_c.transition if prev_c.transition != "default" else def_tr
            xf = resolve_xfade_name(eff, idx - 1, clips[idx].is_new_chapter)
            if xf != "none":
                im_a = self._get_preview_pil(idx - 1)
                im_b = self._get_preview_pil(idx)
                if im_a and im_b:
                    alpha = (sec - (clips[idx].start_sec - half)) / tdur
                    self.preview_canvas.set_pil_image(render.blend_transition_preview(im_a, im_b, xf, alpha))
                    return

        # Kiểm tra nếu đang nằm trong vùng chuyển cảnh với cảnh sau (idx -> idx + 1)
        if idx < len(clips) - 1 and tdur > 0.05 and (clips[idx].end_sec - sec) < half:
            cur_c = clips[idx]
            eff = cur_c.transition if cur_c.transition != "default" else def_tr
            xf = resolve_xfade_name(eff, idx, clips[idx + 1].is_new_chapter)
            if xf != "none":
                im_a = self._get_preview_pil(idx)
                im_b = self._get_preview_pil(idx + 1)
                if im_a and im_b:
                    alpha = (sec - (clips[idx].end_sec - half)) / tdur
                    self.preview_canvas.set_pil_image(render.blend_transition_preview(im_a, im_b, xf, alpha))
                    return

        im = self._get_preview_pil(idx)
        if im is not None:
            self.preview_canvas.set_pil_image(im)

    # ---------------- Đồng bộ Timeline Ngang, Bảng & Inspector HH:MM:SS ----------------
    def _refresh_all_views(self) -> None:
        self._updating_ui = True
        clips = self.project.clips
        total_dur = self.project.audio_duration or (clips[-1].end_sec if clips else 0.0)
        aud_name = Path(self.project.audio_path).name if self.project.audio_path else ""
        self.timeline.set_data(clips, total_dur, aud_name)
        self.lbl_play_total.setText(_fmt_hms(total_dur, False))
        self.sld_playhead.setRange(0, max(100, int(round(total_dur * 100))))

        self.table.setRowCount(len(clips))
        def_tr = self.cmb_transition.currentData() or "fade"
        for i, c in enumerate(clips):
            eff = c.transition if c.transition != "default" else def_tr
            xf = resolve_xfade_name(eff, i, i + 1 < len(clips) and clips[i + 1].is_new_chapter)
            tr_txt = "—" if i == len(clips) - 1 else transition_label(xf)
            conf_pct = f"{int(round(c.confidence * 100))}%" if c.confidence > 0 else "Tạm chia"

            vals = [
                str(i + 1),
                c.image_name,
                _fmt_hms(c.start_sec, True),
                _fmt_hms(c.end_sec, True),
                _fmt_hms(c.duration_sec, True),
                conf_pct,
                tr_txt,
                c.matched_text or c.ocr_text,
            ]
            for col, text in enumerate(vals):
                item = QTableWidgetItem(text)
                if col in (0, 2, 3, 4, 5):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == 5 and c.confidence > 0:
                    if c.confidence >= 0.70:
                        item.setForeground(QColor("#4ade80"))
                    elif c.confidence >= 0.45:
                        item.setForeground(QColor("#facc15"))
                    else:
                        item.setForeground(QColor("#fb923c"))
                self.table.setItem(i, col, item)
        self._updating_ui = False

    def _refresh_views_keep_selection(self) -> None:
        sel = self._selected_idx
        self._refresh_all_views()
        if 0 <= sel < len(self.project.clips):
            self._select_clip(sel, move_playhead=False)

    def _select_clip(self, idx: int, move_playhead: bool = False) -> None:
        if idx < 0 or idx >= len(self.project.clips):
            return
        self._selected_idx = idx
        c = self.project.clips[idx]

        self._updating_ui = True
        self.timeline.set_selected_index(idx)
        self.table.selectRow(idx)
        self._update_inspector_for_clip(idx)
        self._updating_ui = False

        if move_playhead:
            self._seek_to_sec(c.start_sec, follow_timeline=False)
        else:
            im = self._get_preview_pil(idx)
            if im is not None:
                self.preview_canvas.set_pil_image(im)

    def _update_inspector_for_clip(self, idx: int) -> None:
        if idx < 0 or idx >= len(self.project.clips):
            return
        c = self.project.clips[idx]
        self.lbl_clip_title.setText(f"Cảnh #{idx + 1}/{len(self.project.clips)}: {c.image_name}")
        self.lbl_clip_start_hms.setText(_fmt_hms(c.start_sec, True))
        self.lbl_clip_dur_hms.setText(_fmt_hms(c.duration_sec, True))

        self.time_clip_end.blockSignals(True)
        self.time_clip_end.setTime(sec_to_qtime(c.end_sec))
        self.time_clip_end.setEnabled(idx < len(self.project.clips) - 1)
        self.time_clip_end.blockSignals(False)

        self.cmb_clip_trans.blockSignals(True)
        t_idx = self.cmb_clip_trans.findData(c.transition)
        self.cmb_clip_trans.setCurrentIndex(max(0, t_idx))
        self.cmb_clip_trans.setEnabled(idx < len(self.project.clips) - 1)
        self.cmb_clip_trans.blockSignals(False)

        self.txt_ocr_view.setPlainText(c.ocr_text or "(Không phát hiện chữ trên ảnh này)")
        match_body = (f"{c.ai_reason}\n\n" if c.ai_reason else "") + (c.matched_text or "")
        self.txt_match_view.setPlainText(match_body)

    def _on_timeline_clip_selected(self, idx: int) -> None:
        if not self._updating_ui:
            self._select_clip(idx, move_playhead=False)

    def _on_timeline_clip_double_clicked(self, idx: int) -> None:
        self._select_clip(idx, move_playhead=True)
        self._play_selected_clip_audio()

    def _on_table_selection_changed(self) -> None:
        if self._updating_ui:
            return
        rows = self.table.selectionModel().selectedRows()
        if rows:
            idx = rows[0].row()
            self._select_clip(idx, move_playhead=False)
            self.timeline.set_selected_index(idx, ensure_visible=True)

    def _on_timeline_boundary_dragged(self, idx: int, new_end: float, is_final: bool) -> None:
        """Cập nhật trực tiếp HH:MM:SS + Bảng danh sách khi người dùng kéo cạnh thẻ trên Timeline ngang CapCut."""
        self._update_inspector_for_clip(idx)
        # Cập nhật nhanh 2 dòng tương ứng trong bảng danh sách
        if 0 <= idx < self.table.rowCount() - 1:
            c = self.project.clips[idx]
            nxt = self.project.clips[idx + 1]
            self.table.item(idx, 3).setText(_fmt_hms(c.end_sec, True))
            self.table.item(idx, 4).setText(_fmt_hms(c.duration_sec, True))
            self.table.item(idx + 1, 2).setText(_fmt_hms(nxt.start_sec, True))
            self.table.item(idx + 1, 4).setText(_fmt_hms(nxt.duration_sec, True))
        if is_final:
            self._set_status(
                f"Đã chỉnh độ dài Cảnh #{idx + 1} → kết thúc tại {_fmt_hms(new_end, True)} (Thời lượng: {_fmt_hms(self.project.clips[idx].duration_sec, True)})."
            )

    def _apply_new_clip_end(self, idx: int, new_end: float) -> bool:
        if idx < 0 or idx >= len(self.project.clips) - 1:
            return False
        c = self.project.clips[idx]
        nxt = self.project.clips[idx + 1]
        min_v = c.start_sec + 0.5
        max_v = nxt.end_sec - 0.5
        if new_end < min_v or new_end > max_v:
            QMessageBox.warning(
                self,
                APP_NAME,
                f"Mốc kết thúc phải nằm trong khoảng ({_fmt_hms(min_v, True)} .. {_fmt_hms(max_v, True)}) để không đè cảnh kế tiếp.",
            )
            self._update_inspector_for_clip(idx)
            return False
        c.end_sec = round(new_end, 3)
        c.locked = True
        nxt.start_sec = c.end_sec
        self._refresh_views_keep_selection()
        self._set_status(
            f"Đã cập nhật mốc chuyển Cảnh #{idx + 1} → #{idx + 2} tại {_fmt_hms(c.end_sec, True)}."
        )
        return True

    def _apply_manual_clip_end(self) -> None:
        if self._selected_idx < 0:
            return
        new_end = qtime_to_sec(self.time_clip_end.time())
        self._apply_new_clip_end(self._selected_idx, new_end)

    def _nudge_selected_clip_end(self, delta_sec: float) -> None:
        if self._selected_idx < 0 or self._selected_idx >= len(self.project.clips) - 1:
            return
        cur = self.project.clips[self._selected_idx].end_sec
        self._apply_new_clip_end(self._selected_idx, cur + delta_sec)

    def _set_clip_end_to_playhead(self) -> None:
        idx = self._selected_idx
        if idx < 0:
            idx = self._clip_index_at_time(self._playhead_sec)
        if idx < 0 or idx >= len(self.project.clips) - 1:
            return
        self._apply_new_clip_end(idx, self._playhead_sec)

    def _on_clip_transition_changed(self) -> None:
        if self._selected_idx < 0 or self._updating_ui:
            return
        self.project.clips[self._selected_idx].transition = self.cmb_clip_trans.currentData() or "default"
        self._refresh_views_keep_selection()

    def _move_selected_clip(self, delta: int) -> None:
        idx = self._selected_idx
        if idx < 0:
            return
        new_idx = idx + delta
        if new_idx < 0 or new_idx >= len(self.project.clips):
            return
        a, b = self.project.clips[idx], self.project.clips[new_idx]
        a.image_path, b.image_path = b.image_path, a.image_path
        a.ocr_text, b.ocr_text = b.ocr_text, a.ocr_text
        self._image_paths = [Path(c.image_path) for c in self.project.clips]
        self._frame_cache.clear()
        self._refresh_all_views()
        self._select_clip(new_idx, move_playhead=False)

    def _distribute_evenly_fallback(self) -> None:
        if not self.project.clips:
            return
        dur = self.project.audio_duration or (len(self.project.clips) * 5.0)
        step = dur / len(self.project.clips)
        for i, c in enumerate(self.project.clips):
            c.start_sec = round(i * step, 3)
            c.end_sec = round(dur if i == len(self.project.clips) - 1 else (i + 1) * step, 3)
        self._refresh_views_keep_selection()
        self._set_status("Đã chia đều thời lượng cho tất cả các cảnh.")

    # ---------------- Điều khiển Thanh Play / Seek & Đồng bộ Kim phát ----------------
    def _seek_to_sec(self, sec: float, follow_timeline: bool = True) -> None:
        total = self.project.audio_duration or (self.project.clips[-1].end_sec if self.project.clips else 0.0)
        sec = max(0.0, min(total, float(sec)))
        self._playhead_sec = sec
        self.lbl_play_now.setText(_fmt_hms(sec, False))
        if not self._user_dragging_slider:
            self.sld_playhead.blockSignals(True)
            self.sld_playhead.setValue(int(round(sec * 100)))
            self.sld_playhead.blockSignals(False)
        self.timeline.set_playhead(sec, follow=follow_timeline)
        self._render_preview_at_time(sec)
        if self.edt_audio.text().strip():
            self._player.setPosition(int(round(sec * 1000)))

    def _seek_relative(self, delta_sec: float) -> None:
        self._play_stop_ms = 0
        self._seek_to_sec(self._playhead_sec + delta_sec)

    def _toggle_play_pause(self) -> None:
        if not self.edt_audio.text().strip():
            return
        self._anim_timer.stop()
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        else:
            self._play_stop_ms = 0
            self._player.setPosition(int(round(self._playhead_sec * 1000)))
            self._player.play()

    def _on_playback_state_changed(self, state) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.btn_play_toggle.setText("⏸ Tạm dừng" if playing else "▶ Phát")

    def _on_play_slider_pressed(self) -> None:
        self._user_dragging_slider = True
        self._play_stop_ms = 0

    def _on_play_slider_moved(self, val: int) -> None:
        sec = val / 100.0
        self._playhead_sec = sec
        self.lbl_play_now.setText(_fmt_hms(sec, False))
        self.timeline.set_playhead(sec, follow=True)
        self._render_preview_at_time(sec)

    def _on_play_slider_released(self) -> None:
        self._user_dragging_slider = False
        sec = self.sld_playhead.value() / 100.0
        self._seek_to_sec(sec, follow_timeline=True)

    def _on_timeline_playhead_scrubbed(self, sec: float) -> None:
        self._play_stop_ms = 0
        self._playhead_sec = sec
        self.lbl_play_now.setText(_fmt_hms(sec, False))
        self.sld_playhead.blockSignals(True)
        self.sld_playhead.setValue(int(round(sec * 100)))
        self.sld_playhead.blockSignals(False)
        self._render_preview_at_time(sec)
        if self.edt_audio.text().strip():
            self._player.setPosition(int(round(sec * 1000)))

    def _play_selected_clip_audio(self) -> None:
        idx = self._selected_idx
        if idx < 0 or not self.edt_audio.text().strip():
            return
        self._anim_timer.stop()
        c = self.project.clips[idx]
        self._play_stop_ms = int(c.end_sec * 1000)
        self._seek_to_sec(c.start_sec, follow_timeline=True)
        self._player.play()
        self._set_status(f"Đang phát Cảnh #{idx + 1} ({_fmt_hms(c.start_sec, False)} → {_fmt_hms(c.end_sec, False)})...")

    def _play_transition_boundary(self) -> None:
        idx = self._selected_idx
        if idx < 0:
            return
        if idx >= len(self.project.clips) - 1:
            QMessageBox.information(self, APP_NAME, "Đây là cảnh cuối cùng nên không có cảnh kế tiếp để chuyển.")
            return
        if not self.edt_audio.text().strip():
            self._preview_transition_only()
            return
        self._anim_timer.stop()
        c = self.project.clips[idx]
        start_t = max(0.0, c.end_sec - 2.5)
        end_t = min(self.project.audio_duration or (c.end_sec + 2.5), c.end_sec + 2.5)
        self._play_stop_ms = int(end_t * 1000)
        self._seek_to_sec(start_t, follow_timeline=True)
        self._player.play()
        self._set_status(f"Đang xem & nghe điểm chuyển Cảnh #{idx + 1} → #{idx + 2} quanh mốc {_fmt_hms(c.end_sec, True)}...")

    def _on_audio_position(self, pos_ms: int) -> None:
        if self._user_dragging_slider:
            return
        sec = pos_ms / 1000.0
        self._playhead_sec = sec
        self.lbl_play_now.setText(_fmt_hms(sec, False))
        self.sld_playhead.blockSignals(True)
        self.sld_playhead.setValue(int(round(sec * 100)))
        self.sld_playhead.blockSignals(False)
        self.timeline.set_playhead(sec, follow=True)
        self._render_preview_at_time(sec)

        # Tự làm nổi bật cảnh đang phát trên Timeline
        cur_idx = self._clip_index_at_time(sec)
        if cur_idx >= 0 and cur_idx != self._selected_idx and self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._selected_idx = cur_idx
            self._updating_ui = True
            self.timeline.set_selected_index(cur_idx)
            self._update_inspector_for_clip(cur_idx)
            self._updating_ui = False

        if self._play_stop_ms > 0 and pos_ms >= self._play_stop_ms:
            self._player.pause()
            self._play_stop_ms = 0

    def _preview_transition_only(self) -> None:
        idx = max(0, self._selected_idx)
        if len(self.project.clips) < 2:
            QMessageBox.information(self, APP_NAME, "Cần ít nhất 2 ảnh truyện để xem thử hiệu ứng chuyển cảnh.")
            return
        if idx >= len(self.project.clips) - 1:
            idx = len(self.project.clips) - 2
        im_a = self._get_preview_pil(idx)
        im_b = self._get_preview_pil(idx + 1)
        if not im_a or not im_b:
            return
        c = self.project.clips[idx]
        eff = c.transition if c.transition != "default" else (self.cmb_transition.currentData() or "fade")
        xf = resolve_xfade_name(eff, idx, self.project.clips[idx + 1].is_new_chapter)
        steps = max(8, int(round(self.spn_trans_dur.value() * 30)))
        self._anim_state = (im_a, im_b, xf, 0, steps)
        self._anim_timer.start()

    def _tick_manual_transition(self) -> None:
        if self._anim_state is None:
            self._anim_timer.stop()
            return
        im_a, im_b, xf, cur, total = self._anim_state
        alpha = cur / float(max(1, total))
        self.preview_canvas.set_pil_image(render.blend_transition_preview(im_a, im_b, xf, alpha))
        if cur >= total:
            self._anim_timer.stop()
            self._anim_state = None
        else:
            self._anim_state = (im_a, im_b, xf, cur + 1, total)

    def _stop_preview_playback(self) -> None:
        self._anim_timer.stop()
        self._anim_state = None
        self._play_stop_ms = 0
        self._player.pause()

    # ---------------- Đồng bộ AI & Xuất Video ----------------
    def _collect_ui_into_project(self) -> ComicProject:
        pid, _, _ = self.cmb_res_preset.currentData()
        self.project.image_dir = self.edt_img_dir.text().strip()
        self.project.audio_path = self.edt_audio.text().strip()
        self.project.script_path = self.edt_script.text().strip()
        self.project.output_dir = self.edt_out_dir.text().strip() or str(config.output_root_dir())
        self.project.output_basename = self.edt_out_name.text().strip() or "comic_video"

        self.project.video = VideoSettings(
            preset_id=pid,
            width=self.spn_width.value(),
            height=self.spn_height.value(),
            fps=int(self.cmb_fps.currentData() or 30),
            fit_mode=self.cmb_fit_mode.currentData() or "blur_bg",
            encoder=self.cmb_encoder.currentData() or "auto",
            quality_cq=self.spn_quality.value(),
            container=self.cmb_container.currentData() or "mp4",
            youtube_faststart=self.chk_faststart.isChecked(),
            render_engine=self.cmb_engine.currentData() or "classic",
        )
        self.project.transitions = TransitionSettings(
            transition_type=self.cmb_transition.currentData() or "fade",
            duration_sec=round(self.spn_trans_dur.value(), 2),
            ken_burns=self.cmb_ken_burns.currentData() or "none",
            fade_in_start=self.chk_fade_ends.isChecked(),
            fade_out_end=self.chk_fade_ends.isChecked(),
        )
        self.project.sync = SyncSettings(
            sync_mode=self.cmb_sync_mode.currentData() or "ai_whisper",
            ocr_mode=self.cmb_ocr_mode.currentData() or "qwen3vl",
            whisper_model=self.cmb_whisper.currentData() or "small",
            snap_silence=self.chk_snap_silence.isChecked(),
            ai_reasoning=self.chk_ai_reasoning.isChecked(),
        )
        self.project.outputs = OutputTargets(
            export_video=self.chk_out_video.isChecked(),
            export_ffmpeg_concat=self.chk_out_concat_txt.isChecked(),
            export_timeline_json=self.chk_out_timeline.isChecked(),
            export_subtitles_srt=self.chk_out_srt.isChecked(),
            export_framed_images=self.chk_out_frames.isChecked(),
        )
        return self.project

    def _set_busy(self, busy: bool) -> None:
        self.btn_run_sync.setEnabled(not busy)
        self.btn_export_full.setEnabled(not busy)
        self.btn_export_sample.setEnabled(not busy)
        self.btn_cancel_job.setEnabled(busy)

    def _set_status(self, msg: str, pct: Optional[float] = None) -> None:
        self.lbl_status.setText(msg)
        if pct is not None:
            self.progress_bar.setValue(int(round(min(1.0, max(0.0, pct)) * 1000)))

    def _start_sync(self) -> None:
        self._stop_preview_playback()
        self._collect_ui_into_project()
        if not self._image_paths:
            self._on_img_dir_edited()
        if not self._image_paths:
            QMessageBox.warning(self, APP_NAME, "Vui lòng kéo thả hoặc chọn thư mục ảnh truyện tranh trước.")
            return
        aud_p = Path(self.project.audio_path)
        if not self.project.audio_path or not aud_p.is_file():
            QMessageBox.warning(self, APP_NAME, "Vui lòng chọn tệp âm thanh giọng đọc truyện (.mp3 / .wav...).")
            return
        scr_p = Path(self.project.script_path) if self.project.script_path else None
        if scr_p and not scr_p.is_file():
            scr_p = None

        self._set_busy(True)
        self._set_status("Bắt đầu phân tích chữ trên ảnh & đồng bộ giọng đọc...", 0.01)
        self._sync_worker = SyncWorker(
            image_paths=list(self._image_paths),
            audio_path=aud_p,
            script_path=scr_p,
            settings=self.project.sync,
            parent=self,
        )
        self._sync_worker.progress.connect(lambda m, p: self._set_status(m, p))
        self._sync_worker.finished_ok.connect(self._on_sync_done)
        self._sync_worker.failed.connect(self._on_job_failed)
        self._sync_worker.cancelled.connect(self._on_job_cancelled)
        self._sync_worker.start()

    def _on_sync_done(self, clips: list[ClipSegment], duration: float) -> None:
        self._set_busy(False)
        self.project.clips = clips
        self.project.audio_duration = duration
        self._frame_cache.clear()
        self._refresh_all_views()
        if clips:
            self._select_clip(0, move_playhead=True)
        avg_conf = sum(c.confidence for c in clips) / max(1, len(clips))
        self._set_status(
            f"✓ Đã đồng bộ xong {len(clips)} trang truyện với {_fmt_hms(duration, False)} giọng đọc (Độ khớp TB: {int(avg_conf * 100)}%)!",
            1.0,
        )

    def _start_export(self, max_clips: Optional[int] = None) -> None:
        self._stop_preview_playback()
        proj = self._collect_ui_into_project()
        if not proj.clips:
            QMessageBox.warning(self, APP_NAME, "Chưa có dữ liệu Timeline. Hãy nạp ảnh và chạy Đồng bộ trước.")
            return
        if proj.outputs.export_video and (not proj.audio_path or not Path(proj.audio_path).is_file()):
            QMessageBox.warning(self, APP_NAME, "Cần tệp âm thanh hợp lệ để xuất Video.")
            return
        if not any(
            (
                proj.outputs.export_video,
                proj.outputs.export_ffmpeg_concat,
                proj.outputs.export_timeline_json,
                proj.outputs.export_subtitles_srt,
                proj.outputs.export_framed_images,
            )
        ):
            QMessageBox.warning(self, APP_NAME, "Vui lòng tick chọn ít nhất 1 loại dữ liệu đầu ra ở Tab 3.")
            return

        self._set_busy(True)
        self._set_status("Đang chuẩn bị kết xuất video & dữ liệu đầu ra...", 0.01)
        self._export_worker = ExportWorker(project=proj, max_clips=max_clips, parent=self)
        self._export_worker.progress.connect(lambda m, p: self._set_status(m, p))
        self._export_worker.finished_ok.connect(self._on_export_done)
        self._export_worker.failed.connect(self._on_job_failed)
        self._export_worker.cancelled.connect(self._on_job_cancelled)
        self._export_worker.start()

    def apply_handoff(self, data: dict) -> None:
        """Tự động nạp âm thanh giọng đọc & kịch bản được bàn giao từ nZ VN Speker."""
        paths_to_load: list[str] = []
        for k in ("image_dir", "audio_path", "script_path"):
            v = str(data.get(k) or "").strip()
            if v and Path(v).exists():
                paths_to_load.append(v)
        if paths_to_load:
            self._handle_dropped_paths(paths_to_load)
        title = str(data.get("title") or "").strip()
        if title and hasattr(self, "edt_basename"):
            self.edt_basename.setText(title)
        src_app = str(data.get("source_app") or "nZ System")
        self._set_status(
            f"✓ Đã nạp sẵn giọng đọc & kịch bản từ {src_app} — chỉ cần kéo thả thư mục ảnh truyện rồi bấm Đồng bộ!",
            0.0,
        )

    def _send_to_caption_video(self) -> None:
        vpath = self._last_exported_video
        if not vpath or not Path(vpath).is_file():
            QMessageBox.warning(self, APP_NAME, "Hãy xuất video hoàn chỉnh trước khi chuyển sang nZ CaptionVideo.")
            return
        ok, msg = handoff.launch_handoff("caption_video", {
            "video_path": vpath,
            "source_app": APP_NAME,
        })
        if not ok:
            QMessageBox.warning(self, APP_NAME, msg)
            return
        self._set_status(f"✓ {msg}")
        if self.chk_close_after_handoff.isChecked():
            QTimer.singleShot(250, self.close)

    def _on_export_done(self, rep: render.ExportReport) -> None:
        self._set_busy(False)
        self._set_status("✓ Đã xuất thành công toàn bộ dữ liệu đầu ra!", 1.0)
        if rep.video_path and Path(rep.video_path).is_file():
            self._last_exported_video = rep.video_path
            self.btn_send_caption.setEnabled(True)
            self.btn_send_caption.setObjectName("accent")
            self.btn_send_caption.style().unpolish(self.btn_send_caption)
            self.btn_send_caption.style().polish(self.btn_send_caption)

        lines = ["Đã hoàn tất xuất dữ liệu đầu ra:"]
        if rep.video_path:
            lines.append(f"• Video ({rep.encoder_used}): {rep.video_path}")
        if rep.ffmpeg_concat_path:
            lines.append(f"• FFmpeg Concat: {rep.ffmpeg_concat_path}")
        if rep.timeline_json_path:
            lines.append(f"• Timeline JSON/CSV: {rep.timeline_json_path}")
        if rep.srt_path:
            lines.append(f"• Phụ đề SRT: {rep.srt_path}")
        if rep.framed_images_dir:
            lines.append(f"• Bộ ảnh dàn khung: {rep.framed_images_dir}")
        for note in rep.notes:
            lines.append(f"ⓘ {note}")

        box = QMessageBox(self)
        box.setWindowTitle(f"{APP_NAME} — Xuất hoàn tất")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText("\n".join(lines))
        btn_cap = None
        if rep.video_path and Path(rep.video_path).is_file():
            btn_cap = box.addButton("💬 Chuyển sang Lồng Phụ Đề (nZ Caption)", QMessageBox.ButtonRole.AcceptRole)
        btn_dir = box.addButton("📂 Mở thư mục kết quả", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Đóng", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if btn_cap is not None and clicked == btn_cap:
            self._send_to_caption_video()
        elif clicked == btn_dir:
            self._open_output_folder()

    def _cancel_active_job(self) -> None:
        if self._sync_worker and self._sync_worker.isRunning():
            self._sync_worker.request_stop()
        if self._export_worker and self._export_worker.isRunning():
            self._export_worker.request_stop()
        self._set_status("Đang yêu cầu dừng tác vụ...")

    def _on_job_failed(self, err_msg: str) -> None:
        self._set_busy(False)
        self._set_status("⚠ Có lỗi xảy ra trong quá trình xử lý.", 0.0)
        QMessageBox.critical(self, f"{APP_NAME} — Lỗi xử lý", err_msg)

    def _on_job_cancelled(self) -> None:
        self._set_busy(False)
        self._set_status("Đã huỷ tác vụ theo yêu cầu.", 0.0)

    # ---------------- Lưu / Mở File Dự án ----------------
    def _pick_open_nzm_project(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Mở gói dự án *.nzmproject", str(self.nzm_project_dir or ""))
        if d:
            self.open_nzm_project(d)

    def open_nzm_project(self, project_dir: str | Path) -> bool:
        from .. import nzm_project_bridge as bridge
        from nz_media_sdk.project import PROJECT_FILENAME

        pdir = Path(project_dir)
        if pdir.name == PROJECT_FILENAME:
            pdir = pdir.parent
        self.nzm_project_dir = pdir
        cache_json = pdir / "cache" / "comic_bridge.nzcomic.json"
        cache_json.parent.mkdir(parents=True, exist_ok=True)
        bridge.export_to_nzcomic(pdir, cache_json)
        self._load_project_file(cache_json)
        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION} — {pdir.name}")
        self._set_status(f"Đã mở .nzmproject: {pdir.name} ({len(self.project.clips)} cảnh).")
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

        proj = self._collect_ui_into_project()
        cache_json = target / "cache" / "comic_bridge.nzcomic.json"
        cache_json.parent.mkdir(parents=True, exist_ok=True)
        proj.save_json(cache_json)
        saved = bridge.sync_from_nzcomic(target, cache_json)
        self.nzm_project_dir = target
        self._set_status(f"Đã lưu vào {target.name}")
        return saved

    def _save_project_json(self) -> None:
        proj = self._collect_ui_into_project()
        default_p = str(Path(proj.output_dir) / f"{proj.output_basename}.nzcomic.json")
        f, _ = QFileDialog.getSaveFileName(self, "Lưu dự án nZ ComicVideoEditor", default_p, "Dự án nZ Comic (*.nzcomic.json)")
        if f:
            if not f.lower().endswith(".nzcomic.json"):
                f += ".nzcomic.json"
            proj.save_json(f)
            if self.nzm_project_dir is not None:
                from .. import nzm_project_bridge as bridge

                bridge.sync_from_nzcomic(self.nzm_project_dir, f)
            self._set_status(f"Đã lưu dự án tại: {f}")

    def _open_project_json(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Mở dự án nZ ComicVideoEditor", "", "Dự án nZ Comic (*.nzcomic.json *.json)")
        if f:
            self._load_project_file(Path(f))

    def _load_project_file(self, p: Path) -> None:
        try:
            proj = ComicProject.load_json(p)
            self.project = proj
            self.edt_img_dir.setText(proj.image_dir)
            self.edt_audio.setText(proj.audio_path)
            self.edt_script.setText(proj.script_path)
            self.edt_out_dir.setText(proj.output_dir)
            self.edt_out_name.setText(proj.output_basename)
            self._image_paths = [Path(c.image_path) for c in proj.clips]
            if self._image_paths:
                self.lbl_img_summary.setText(
                    f"✓ Đã nạp {len(self._image_paths)} ảnh ({self._image_paths[0].name} → {self._image_paths[-1].name})"
                )
            if proj.audio_path and Path(proj.audio_path).is_file():
                self._probe_and_update_audio_label(Path(proj.audio_path))
            self._frame_cache.clear()
            self._refresh_all_views()
            if proj.clips:
                self._select_clip(0, move_playhead=True)
            self._set_status(f"Đã mở dự án {p.name} ({len(proj.clips)} cảnh).")
        except Exception as exc:
            QMessageBox.critical(self, APP_NAME, f"Không đọc được file dự án:\n{exc}")
