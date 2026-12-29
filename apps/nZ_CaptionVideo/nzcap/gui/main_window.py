"""Cửa sổ chính nZ_CaptionVideo."""
from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QIcon, QKeySequence, QShortcut
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QProgressBar, QPushButton, QSlider, QSplitter, QTabWidget, QToolBar,
                               QToolButton, QVBoxLayout, QWidget)

from .. import APP_NAME, APP_VERSION, config, gpu_pack, media, render
from ..audio_classify import KIND_LABELS
from ..doc import CaptionDoc
from ..filters import FilterOptions
from ..paths import asset
from ..project import Transcript, default_project_path
from ..segmenter import SegmentOptions, _split_lines
from ..style import Style
from ..subtitles import AssBuilder, auto_max_chars, write_ass, write_srt
from ..transcribe import TranscribeOptions
from .captions_panel import CaptionsPanel, fmt_time
from .panels import ExportPanel, RecognizePanel, StylePanel
from .preview import OverlayEngine, PreviewView
from .workers import ClassifyWorker, ExportWorker, GpuPackWorker, TranscribeWorker

VIDEO_FILTER = "Video (*.mp4 *.mkv *.mov *.avi *.webm *.m4v *.ts *.flv *.wmv);;Tất cả (*.*)"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {APP_VERSION}")
        self.setWindowIcon(QIcon(asset("icon.ico")))
        self.resize(1440, 900)
        self.settings = QSettings("nZ", APP_NAME)

        self.video: str | None = None
        self.info: media.MediaInfo | None = None
        self.vw, self.vh = 1920, 1080
        self.transcript: Transcript | None = None
        self.nzm_project_dir: Path | None = None
        self.worker = None
        self._stop_at: float | None = None
        self._slider_drag = False

        # ---------- thành phần ----------
        self.engine = OverlayEngine(self)
        self.engine.still_ready.connect(self._on_still)
        self.preview = PreviewView()
        self.preview.position_dragged.connect(self._on_drag_pos)
        self.preview.files_dropped.connect(self.open_video)
        self.player = self.preview.player
        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.playbackStateChanged.connect(self._on_play_state)
        self.player.errorOccurred.connect(lambda e, s: self._status(f"Lỗi phát video: {s}"))

        self.has_nvidia = gpu_pack.has_nvidia()
        dev_text = self._device_text()
        encs = {k: (v, media.has_encoder(k)) for k, v in render.ENCODERS.items()}

        self.style_panel = StylePanel()
        self.rec_panel = RecognizePanel(dev_text)
        self.exp_panel = ExportPanel(encs)
        self.captions = CaptionsPanel(self._seg)

        self.style_panel.style_changed.connect(self._schedule_ass)
        self.style_panel.layout_changed.connect(self._on_layout_changed)
        self.style_panel.save_style.connect(self._save_style)
        self.style_panel.load_style.connect(self._load_style)
        self.rec_panel.policy_changed.connect(self._on_policy_changed)
        self.captions.seek_requested.connect(self._seek)
        self.captions.play_range.connect(self._play_range)
        self.captions.doc_changed.connect(self._on_doc_changed)

        # ---------- thanh điều khiển phát ----------
        self.b_play = QPushButton("▶")
        self.b_play.setFixedWidth(44)
        self.b_play.clicked.connect(self.toggle_play)
        b_prev, b_next = QToolButton(text="⏮"), QToolButton(text="⏭")
        b_prev.setToolTip("Câu trước")
        b_next.setToolTip("Câu sau")
        b_prev.clicked.connect(lambda: self._jump_caption(-1))
        b_next.clicked.connect(lambda: self._jump_caption(1))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.sliderPressed.connect(lambda: setattr(self, "_slider_drag", True))
        self.slider.sliderReleased.connect(self._slider_released)
        self.slider.sliderMoved.connect(lambda v: self.time_label.setText(self._time_text(v)))
        self.time_label = QLabel("00:00.00 / 00:00.00")
        self.time_label.setMinimumWidth(170)
        self.vol = QSlider(Qt.Orientation.Horizontal, minimum=0, maximum=100, value=80)
        self.vol.setFixedWidth(80)
        self.vol.valueChanged.connect(lambda v: self.preview.audio.setVolume(v / 100))
        self.preview.audio.setVolume(0.8)
        tr = QHBoxLayout()
        for w in (b_prev, self.b_play, b_next):
            tr.addWidget(w)
        tr.addWidget(self.slider, 1)
        tr.addWidget(self.time_label)
        tr.addWidget(QLabel("🔊"))
        tr.addWidget(self.vol)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.preview, 1)
        lv.addLayout(tr)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.style_panel, "Kiểu chữ")
        self.tabs.addTab(self.rec_panel, "Nhận dạng")
        self.tabs.addTab(self.exp_panel, "Xuất")
        self.tabs.setMinimumWidth(360)

        top = QSplitter(Qt.Orientation.Horizontal)
        top.addWidget(left)
        top.addWidget(self.tabs)
        top.setStretchFactor(0, 3)
        top.setStretchFactor(1, 1)
        top.setSizes([1040, 400])
        main = QSplitter(Qt.Orientation.Vertical)
        main.addWidget(top)
        main.addWidget(self.captions)
        main.setStretchFactor(0, 3)
        main.setStretchFactor(1, 2)
        main.setSizes([560, 320])
        self.setCentralWidget(main)

        # ---------- thanh công cụ ----------
        tb = QToolBar("Chính")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(tb)
        self.a_open = QAction("📂  Mở video", self, shortcut=QKeySequence.StandardKey.Open)
        self.a_auto = QAction("✨  Tự động tạo phụ đề", self)
        self.a_export = QAction("💾  Xuất video", self, shortcut=QKeySequence("Ctrl+E"))
        self.a_subs = QAction("📝  Xuất SRT/ASS", self)
        self.a_open.triggered.connect(self._open_dialog)
        self.a_auto.triggered.connect(self.start_transcribe)
        self.a_export.triggered.connect(self.start_export)
        self.a_subs.triggered.connect(self.export_subs)
        for a in (self.a_open, self.a_auto, self.a_export, self.a_subs):
            tb.addAction(a)
        tb.widgetForAction(self.a_auto).setObjectName("primary")
        tb.addSeparator()
        self.a_open_nzm = QAction("📦  Mở .nzmproject", self)
        self.a_save_nzm = QAction("💾  Lưu .nzmproject", self)
        self.a_open_nzm.triggered.connect(self._open_nzm_dialog)
        self.a_save_nzm.triggered.connect(self._save_nzm_dialog)
        tb.addAction(self.a_open_nzm)
        tb.addAction(self.a_save_nzm)
        self.lbl_nzm_proj = QLabel("")
        self.lbl_nzm_proj.setStyleSheet("color:#93c5fd; font-weight:600; padding:0 6px;")
        tb.addWidget(self.lbl_nzm_proj)
        self.a_gpu = QAction("⚡  Tải gói GPU", self)
        self.a_gpu.setToolTip("Tải thư viện CUDA (~1,2GB, một lần) để nhận dạng bằng card NVIDIA — nhanh hơn nhiều")
        self.a_gpu.triggered.connect(self.install_gpu_pack)
        tb.addSeparator()
        tb.addAction(self.a_gpu)
        self.a_gpu.setVisible(self.has_nvidia and not gpu_pack.installed())

        # ---------- thanh trạng thái ----------
        self.stage = QLabel("")
        self.prog = QProgressBar()
        self.prog.setFixedWidth(260)
        self.prog.setRange(0, 1000)
        self.b_cancel = QPushButton("Hủy")
        self.b_cancel.clicked.connect(self._cancel)
        sb = self.statusBar()
        sb.addWidget(self.stage, 1)
        sb.addPermanentWidget(self.prog)
        sb.addPermanentWidget(self.b_cancel)
        self._busy(False)

        # ---------- hẹn giờ ----------
        self.tick = QTimer(self, interval=33)
        self.tick.timeout.connect(self._on_tick)
        self.ass_timer = QTimer(self, singleShot=True, interval=120)
        self.ass_timer.timeout.connect(self._rebuild_ass)
        self.save_timer = QTimer(self, singleShot=True, interval=800)
        self.save_timer.timeout.connect(self.save_project)

        QShortcut(QKeySequence("Space"), self.preview, activated=self.toggle_play)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save_project)

        self._restore_settings()
        self._update_actions()
        if self.has_nvidia and not gpu_pack.installed() and not self.settings.value("gpu_later", False, bool):
            QTimer.singleShot(900, self._offer_gpu_pack)
        self._status("Mở một video để bắt đầu (kéo thả vào khung hình cũng được).")

    # ================================================================ gói GPU
    def _device_text(self) -> str:
        if config.cuda_ready():
            return f"Máy này: card NVIDIA {gpu_pack.gpu_name()} — nhận dạng bằng GPU (large-v3)."
        if self.has_nvidia:
            return (f"Máy này có card NVIDIA {gpu_pack.gpu_name()} nhưng chưa có gói GPU → đang chạy CPU. "
                    "Bấm “⚡ Tải gói GPU” trên thanh công cụ.")
        return "Máy này: không có card NVIDIA — chạy CPU (chậm hơn, model nhỏ)."

    def _offer_gpu_pack(self) -> None:
        box = QMessageBox(QMessageBox.Icon.Question, APP_NAME,
                          f"Máy có card NVIDIA {gpu_pack.gpu_name()}.\n\n"
                          f"Tải gói tăng tốc GPU (~{gpu_pack.TOTAL_SIZE / 1e9:.1f} GB, chỉ một lần) để nhận dạng "
                          "nhanh hơn nhiều và dùng mô hình chính xác nhất (large-v3)?", parent=self)
        yes = box.addButton("Tải ngay", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Để sau", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is yes:
            self.install_gpu_pack()
        else:
            self.settings.setValue("gpu_later", True)

    def install_gpu_pack(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return
        w = GpuPackWorker(self)
        w.progress.connect(self._on_progress)
        w.done.connect(self._on_gpu_done)
        w.failed.connect(self._on_failed)
        w.cancelled.connect(self._on_cancelled)
        w.finished.connect(lambda: self._busy(False))
        self.worker = w
        self._busy(True)
        w.start()

    def _on_gpu_done(self) -> None:
        self.a_gpu.setVisible(False)
        self.rec_panel.device_label.setText(self._device_text())
        ok = config.cuda_ready()
        self._status("Đã cài gói GPU." if ok else "Đã tải gói GPU nhưng chưa dùng được GPU — xem log.")
        QMessageBox.information(self, APP_NAME, "Đã cài gói GPU. Từ giờ nhận dạng sẽ chạy bằng card NVIDIA."
                                if ok else "Đã tải gói GPU nhưng card chưa dùng được. Hãy cập nhật driver NVIDIA "
                                "(RTX 50 cần driver 570 trở lên) rồi mở lại app.")

    # ================================================================ tiện ích
    def _seg(self) -> SegmentOptions:
        mc, ml = self.style_panel.seg_values()
        return SegmentOptions(max_chars=mc, max_lines=ml)

    def _status(self, text: str) -> None:
        self.stage.setText(text)

    def _busy(self, on: bool) -> None:
        self.prog.setVisible(on)
        self.b_cancel.setVisible(on)
        if not on:
            self.prog.setValue(0)
        self._update_actions()

    def _update_actions(self) -> None:
        busy = self.worker is not None and self.worker.isRunning()
        has_video = self.video is not None
        has_caps = len(self.captions.doc) > 0
        self.a_open.setEnabled(not busy)
        self.a_open_nzm.setEnabled(not busy)
        self.a_save_nzm.setEnabled((self.transcript is not None or has_caps or has_video) and not busy)
        self.a_auto.setEnabled(has_video and not busy)
        self.a_export.setEnabled(has_caps and not busy)
        self.a_subs.setEnabled(has_caps)

    def _time_text(self, ms: int) -> str:
        return f"{fmt_time(ms / 1000)} / {fmt_time(self.player.duration() / 1000)}"

    def _ui_state(self) -> dict:
        mc, ml = self.style_panel.seg_values()
        return {"style": self.style_panel.style().to_dict(), "mode": self.style_panel.mode_value(),
                "max_chars": mc, "max_lines": ml, "lyrics": self.rec_panel.lyrics.currentData(),
                "music": self.rec_panel.music.currentData()}

    def _apply_ui_state(self, ui: dict) -> None:
        if not ui:
            return
        st = Style.from_dict(ui.get("style", {}))
        self.style_panel.set_style(st, ui.get("mode"), ui.get("max_chars"), ui.get("max_lines"))
        for combo, key in ((self.rec_panel.lyrics, "lyrics"), (self.rec_panel.music, "music")):
            if key in ui:
                combo.blockSignals(True)
                combo.setCurrentIndex(max(0, combo.findData(ui[key])))
                combo.blockSignals(False)

    # ================================================================ mở video
    def _open_dialog(self) -> None:
        start = self.settings.value("last_dir", "")
        p, _ = QFileDialog.getOpenFileName(self, "Mở video", start, VIDEO_FILTER)
        if p:
            self.open_video(p)

    def open_video(self, path: str) -> None:
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(self, APP_NAME, "Đang xử lý — hãy chờ xong hoặc bấm Hủy.")
            return
        if not os.path.isfile(path):
            return
        try:
            info = media.probe(path)
        except Exception as e:
            QMessageBox.warning(self, APP_NAME, f"Không đọc được video:\n{e}")
            return
        self.save_project()
        self.player.stop()
        self.engine.stop_stream()
        self.video, self.info = path, info
        self.vw, self.vh = info.display_size if info.width else (1920, 1080)
        self.settings.setValue("last_dir", str(Path(path).parent))
        self.preview.load(path, self.vw, self.vh)
        self.engine.set_canvas(self.vw, self.vh)
        self.exp_panel.out.setText(str(Path(path).with_name(Path(path).stem + "_caption.mp4")))
        self.setWindowTitle(f"{APP_NAME} {APP_VERSION} — {Path(path).name}")

        self.transcript = None
        doc = CaptionDoc()
        # video mới: số ký tự mỗi dòng theo hướng video (dọc 24 · ngang 42)
        self.style_panel.max_chars.blockSignals(True)
        self.style_panel.max_chars.setValue(auto_max_chars(self.vw, self.vh))
        self.style_panel.max_chars.blockSignals(False)
        proj = default_project_path(path)
        if proj.exists():
            try:
                t = Transcript.load(proj)
                if t.matches(path):
                    self.transcript = t
                    ui = dict(t.ui or {})
                    if ui.get("max_chars") == 42 and auto_max_chars(self.vw, self.vh) != 42:
                        ui["max_chars"] = auto_max_chars(self.vw, self.vh)   # dự án cũ: mặc định ngang → dọc
                    self._apply_ui_state(ui)
                    doc = (CaptionDoc.from_saved(t.captions) if t.captions
                           else CaptionDoc.from_transcript(t, self._seg(), *self._policy()))
            except Exception as e:
                self._status(f"Không đọc được dự án cũ: {e}")
        self.captions.set_doc(doc)
        self._show_stats()
        self._rebuild_ass()
        self._update_actions()
        if self.transcript:
            self._status(f"Đã mở lại dự án: {len(doc)} câu phụ đề.")
            if not self.transcript.classified and self.rec_panel.classify.currentData() != "off":
                self._classify_old()
        else:
            a = info.audio[0].codec if info.audio else "không có tiếng"
            self._status(f"{Path(path).name} · {self.vw}×{self.vh} · {fmt_time(info.duration)} · âm thanh {a}"
                         " — bấm “Tự động tạo phụ đề”.")

    def _policy(self) -> tuple[str, str]:
        return self.rec_panel.lyrics.currentData(), self.rec_panel.music.currentData()

    def _show_stats(self) -> None:
        t = self.transcript
        if not t:
            self.rec_panel.stats.setText("")
            return
        parts = [f"Mô hình {t.model} ({t.device})"]
        if t.music_ratio >= 0:
            parts.append(f"nhạc nền ~{t.music_ratio * 100:.0f}%")
        parts.append("đã tách giọng" if t.separated else "không tách giọng")
        if t.classified:
            st = t.kind_stats()
            parts.append(", ".join(f"{KIND_LABELS.get(k, k)} {v:.0f}s" for k, v in st.items()))
        dropped = sum(1 for s in t.segments if s.dropped)
        if dropped:
            parts.append(f"đã lọc {dropped} câu bịa")
        self.rec_panel.stats.setText(" · ".join(parts))

    # ================================================================ phát
    def toggle_play(self) -> None:
        if not self.video:
            return
        self._stop_at = None
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _on_play_state(self, st) -> None:
        playing = st == QMediaPlayer.PlaybackState.PlayingState
        if self.preview.priming:
            return
        self.b_play.setText("⏸" if playing else "▶")
        if playing:
            self.engine.start_stream(self.player.position() / 1000)
            self.tick.start()
        else:
            self.tick.stop()
            self.engine.stop_stream()
            self.engine.request_still(self.player.position() / 1000)

    def _on_tick(self) -> None:
        t = self.player.position() / 1000
        if self._stop_at is not None and t >= self._stop_at:
            self._stop_at = None
            self.player.pause()
            return
        if not self.engine.stream_covers(t):
            self.engine.start_stream(t)
        img = self.engine.frame_at(t)
        if img is not None:
            self.preview.set_overlay(img)
        self.captions.follow(t)

    def _on_duration(self, d: int) -> None:
        self.slider.setRange(0, d)
        self.time_label.setText(self._time_text(self.player.position()))

    def _on_position(self, ms: int) -> None:
        if not self._slider_drag:
            self.slider.setValue(ms)
            self.time_label.setText(self._time_text(ms))
        if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self.engine.request_still(ms / 1000)

    def _seek(self, t: float) -> None:
        self.player.setPosition(int(t * 1000))
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.engine.start_stream(t)

    def _slider_released(self) -> None:
        self._slider_drag = False
        self._seek(self.slider.value() / 1000)

    def _play_range(self, s: float, e: float) -> None:
        self._seek(s)
        self._stop_at = e
        self.player.play()

    def _jump_caption(self, d: int) -> None:
        caps = self.captions.doc.captions
        if not caps:
            return
        t = self.player.position() / 1000
        if d > 0:
            nxt = next((i for i, c in enumerate(caps) if c.start > t + 0.05), None)
        else:
            prev = [i for i, c in enumerate(caps) if c.start < t - 0.3]
            nxt = prev[-1] if prev else 0
        if nxt is not None:
            self.captions.select(nxt)

    # ================================================================ lớp chữ
    def _schedule_ass(self) -> None:
        self.ass_timer.start()
        self.save_timer.start()

    def _build_ass_text(self) -> str:
        lyr, _ = self._policy()
        seg = self._seg()
        return AssBuilder(self.style_panel.style(), self.vw, self.vh, self.style_panel.mode_value(),
                          seg.linger, mark_lyrics=(lyr == "mark")).build(self.captions.doc.captions)

    def _rebuild_ass(self) -> None:
        if not self.video:
            return
        self.engine.set_ass(self._build_ass_text())
        t = self.player.position() / 1000
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.engine.start_stream(t)
        else:
            self.engine.request_still(t)

    def _on_still(self, version: int, img) -> None:
        if version == self.engine.version:
            self.preview.set_overlay(img)

    def _on_drag_pos(self, x: float, y: float) -> None:
        if not self.video:
            return
        self.style_panel.set_free_pos(x, y)
        self.ass_timer.start(30)

    # ================================================================ dựng lại khung phụ đề
    def _rebuild_doc(self) -> None:
        if self.transcript:
            self.captions.set_doc(CaptionDoc.from_transcript(self.transcript, self._seg(), *self._policy()))
            self._on_doc_changed()

    def _on_layout_changed(self) -> None:
        doc = self.captions.doc
        if doc.edited:     # giữ phần đã sửa: chỉ chia lại dòng trong từng khung
            seg = self._seg()
            for c in doc.captions:
                c.lines = _split_lines(c.words, seg)
            self.captions.refresh()
            self._on_doc_changed()
        else:
            self._rebuild_doc()

    def _on_policy_changed(self) -> None:
        if self.captions.doc.edited:
            r = QMessageBox.question(self, APP_NAME,
                                     "Bạn đã sửa phụ đề. Áp dụng lựa chọn mới sẽ dựng lại danh sách "
                                     "và MẤT phần đã sửa.\n\nDựng lại?")
            if r != QMessageBox.StandardButton.Yes:
                self._schedule_ass()   # chỉ đổi cách đánh dấu ♪
                return
        self._rebuild_doc()

    def _on_doc_changed(self) -> None:
        self._update_actions()
        self._schedule_ass()

    # ================================================================ dự án
    def _open_nzm_dialog(self) -> None:
        start = str(self.nzm_project_dir or self.settings.value("last_dir", ""))
        d = QFileDialog.getExistingDirectory(self, "Mở gói dự án *.nzmproject", start)
        if d:
            self.open_nzm_project(d)

    def _save_nzm_dialog(self) -> None:
        if self.nzm_project_dir is not None:
            self.save_nzm_project(self.nzm_project_dir)
            return
        start = str(self.settings.value("last_dir", ""))
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục gói *.nzmproject để lưu", start)
        if d:
            self.save_nzm_project(d)

    def open_nzm_project(self, project_dir: str | Path) -> bool:
        from .. import nzm_project_bridge as bridge
        from nz_media_sdk.project import PROJECT_FILENAME, NzmProject

        pdir = Path(project_dir)
        if pdir.name == PROJECT_FILENAME:
            pdir = pdir.parent
        proj = NzmProject.open(pdir)

        cache_json = pdir / "cache" / "nzcap_bridge.nzcap.json"
        if proj.segments:
            cache_json.parent.mkdir(parents=True, exist_ok=True)
            bridge.export_to_nzcap(pdir, cache_json)

        raw_sv = str(proj.artifacts.get("source_video") or "").strip()
        if raw_sv:
            sv = Path(raw_sv)
            if not sv.is_absolute():
                sv = (pdir / sv).resolve()
            if sv.is_file():
                self.open_video(str(sv))

        self.nzm_project_dir = pdir
        self.lbl_nzm_proj.setText(f"[{pdir.name}]")

        if cache_json.is_file():
            try:
                t = Transcript.load(cache_json)
                self.transcript = t
                doc = (
                    CaptionDoc.from_saved(t.captions)
                    if t.captions
                    else CaptionDoc.from_transcript(t, self._seg(), *self._policy())
                )
                self.captions.set_doc(doc)
                self._show_stats()
                self._rebuild_ass()
            except Exception as exc:
                self._status(f"Không nạp được phụ đề từ .nzmproject: {exc}")

        self.setWindowTitle(f"{APP_NAME} {APP_VERSION} — {pdir.name}")
        self._update_actions()
        self._status(f"Đã mở dự án {pdir.name} ({len(self.captions.doc)} câu).")
        return True

    def save_nzm_project(self, project_dir: str | Path | None = None) -> Path | None:
        from .. import nzm_project_bridge as bridge
        from ..project import Segment

        target = Path(project_dir) if project_dir is not None else self.nzm_project_dir
        if target is None:
            return None
        if target.name == "project.json":
            target = target.parent

        t = self.transcript
        if t is None:
            segs = [
                Segment(start=float(c.start), end=float(c.end), text=str(c.text))
                for c in self.captions.doc.captions
                if str(c.text).strip()
            ]
            t = Transcript(
                video=str(self.video or ""),
                video_size=os.path.getsize(self.video) if (self.video and os.path.isfile(self.video)) else 0,
                video_mtime=os.path.getmtime(self.video) if (self.video and os.path.isfile(self.video)) else 0.0,
                duration=float(self.info.duration) if self.info else 0.0,
                language=str(self.rec_panel.language.currentData() or "vi"),
                model=str(self.rec_panel.model.currentData() or "small"),
                device="cpu",
                segments=segs,
            )
            self.transcript = t
        elif not t.segments and self.captions.doc.captions:
            t.segments = [
                Segment(start=float(c.start), end=float(c.end), text=str(c.text))
                for c in self.captions.doc.captions
                if str(c.text).strip()
            ]
        t.captions = self.captions.doc.to_saved() if self.captions.doc.edited else None
        t.ui = self._ui_state()

        cache_json = target / "cache" / "nzcap_bridge.nzcap.json"
        cache_json.parent.mkdir(parents=True, exist_ok=True)
        t.save(cache_json)
        saved = bridge.sync_from_nzcap(target, cache_json)
        bridge.write_srt(target, use_dst=False)
        self.nzm_project_dir = target
        self.lbl_nzm_proj.setText(f"[{target.name}]")
        self._update_actions()
        self._status(f"Đã lưu vào {target.name}")
        return saved

    def save_project(self) -> None:
        t = self.transcript
        if not t or not self.video:
            if self.nzm_project_dir is not None:
                self.save_nzm_project(self.nzm_project_dir)
            return
        t.captions = self.captions.doc.to_saved() if self.captions.doc.edited else None
        t.ui = self._ui_state()
        try:
            t.save(default_project_path(self.video))
            if self.nzm_project_dir is not None:
                self.save_nzm_project(self.nzm_project_dir)
        except OSError as e:
            self._status(f"Không lưu được dự án: {e}")

    def _save_style(self) -> None:
        p, _ = QFileDialog.getSaveFileName(self, "Lưu kiểu chữ", "kieu_chu.json", "Kiểu chữ (*.json)")
        if p:
            self.style_panel.style().save(p)

    def _load_style(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Mở kiểu chữ", "", "Kiểu chữ (*.json)")
        if p:
            try:
                self.style_panel.set_style(Style.load(p))
                self._schedule_ass()
            except Exception as e:
                QMessageBox.warning(self, APP_NAME, f"File kiểu chữ không hợp lệ:\n{e}")

    # ================================================================ nhận dạng
    def _topts(self) -> TranscribeOptions:
        r = self.rec_panel
        return TranscribeOptions(language=r.language.currentData(), model=r.model.currentData(),
                                 device=r.device.currentData(), hotwords=r.hotwords.text(),
                                 classify=r.classify.currentData(), separate=r.separate.currentData(),
                                 filters=FilterOptions(enabled=r.filter.isChecked()))

    def start_transcribe(self) -> None:
        if not self.video:
            return
        if self.captions.doc.edited:
            r = QMessageBox.question(self, APP_NAME, "Nhận dạng lại sẽ thay toàn bộ phụ đề đã sửa. Tiếp tục?")
            if r != QMessageBox.StandardButton.Yes:
                return
        self.player.pause()
        w = TranscribeWorker(self.video, self._topts(), self)
        w.progress.connect(self._on_progress)
        w.done.connect(self._on_transcribed)
        w.failed.connect(self._on_failed)
        w.cancelled.connect(self._on_cancelled)
        w.finished.connect(lambda: self._busy(False))
        self.worker = w
        self._busy(True)
        w.start()

    def _classify_old(self) -> None:
        w = ClassifyWorker(self.transcript, self.video, self)
        w.progress.connect(self._on_progress)
        w.done.connect(self._on_classified)
        w.failed.connect(lambda e: self._status(f"Không nhận diện được lời hát: {e}"))
        w.finished.connect(lambda: self._busy(False))
        self.worker = w
        self._busy(True)
        w.start()

    def _on_progress(self, stage: str, p: float) -> None:
        self.stage.setText(stage + "…")
        self.prog.setValue(int(p * 1000))

    def _on_transcribed(self, t: Transcript) -> None:
        self.transcript = t
        self.captions.set_doc(CaptionDoc.from_transcript(t, self._seg(), *self._policy()))
        self._show_stats()
        self.save_project()
        self._on_doc_changed()
        self._status(f"Xong: {len(self.captions.doc)} câu phụ đề. Xem thử, sửa nếu cần, rồi bấm “Xuất video”.")

    def _on_classified(self, t: Transcript) -> None:
        self.transcript = t
        if not self.captions.doc.edited:
            self._rebuild_doc()
        self._show_stats()
        self.save_project()
        self._status("Đã nhận diện lời nói / lời hát / nhạc cho dự án cũ.")

    def _on_failed(self, msg: str) -> None:
        self._status("Lỗi.")
        QMessageBox.critical(self, APP_NAME, msg)

    def _on_cancelled(self) -> None:
        self._status("Đã hủy.")

    def _cancel(self) -> None:
        if self.worker is not None and hasattr(self.worker, "stop"):
            self.worker.stop()
            self._status("Đang hủy…")

    # ================================================================ xuất
    def _write_subs(self, base: Path) -> tuple[Path, Path]:
        lyr, _ = self._policy()
        mark = lyr == "mark"
        srt, ass = base.with_suffix(".srt"), base.with_suffix(".ass")
        caps = self.captions.doc.captions
        style = self.style_panel.style()
        write_srt(caps, srt, style, mark_lyrics=mark)
        write_ass(caps, ass, style, self.vw, self.vh, self.style_panel.mode_value(), self._seg(),
                  mark_lyrics=mark)
        return srt, ass

    def export_subs(self) -> None:
        if not self.video:
            return
        p, _ = QFileDialog.getSaveFileName(self, "Xuất phụ đề", str(Path(self.video).with_suffix(".srt")),
                                           "Phụ đề (*.srt)")
        if p:
            srt, ass = self._write_subs(Path(p))
            self._status(f"Đã xuất {srt.name} và {ass.name}")

    def start_export(self) -> None:
        if not self.video or not len(self.captions.doc):
            return
        out = self.exp_panel.out.text().strip()
        if not out:
            return
        if os.path.abspath(out) == os.path.abspath(self.video):
            QMessageBox.warning(self, APP_NAME, "File xuất trùng video gốc — hãy chọn tên khác.")
            return
        if os.path.exists(out):
            r = QMessageBox.question(self, APP_NAME, f"{Path(out).name} đã có. Ghi đè?")
            if r != QMessageBox.StandardButton.Yes:
                return
        self.player.pause()
        outp = Path(out)
        soft = self.exp_panel.soft.isChecked()
        if self.exp_panel.also_srt.isChecked():
            # Khi khắc chữ cứng, lưu phụ đề rời với hậu tố `_sub` để trình phát (PotPlayer, VLC, MPC…)
            # không tự động nạp file .ass/.srt cùng tên đè lên chữ đã khắc trong video.
            sub_base = outp if soft else outp.with_name(outp.stem + "_sub")
            srt, ass = self._write_subs(sub_base)
        else:
            tmp = Path(self.engine.tmp) / "export"
            srt, ass = self._write_subs(tmp)
        sub = str(ass if (not soft or outp.suffix.lower() == ".mkv") else srt)
        enc = render.EncodeOptions(
            self.exp_panel.encoder.currentData(),
            self.exp_panel.quality.value(),
            youtube_compat=self.exp_panel.youtube_compat.isChecked(),
            engine=self.exp_panel.engine.currentData() or "classic",
        )
        lyr, _ = self._policy()
        w = ExportWorker(
            soft,
            self.video,
            sub,
            out,
            enc,
            self,
            captions=list(self.captions.doc.captions),
            style=self.style_panel.style(),
            mode=self.style_panel.mode_value(),
            seg=self._seg(),
            mark_lyrics=(lyr == "mark"),
        )
        w.progress.connect(self._on_progress)
        w.done.connect(self._on_exported)
        w.failed.connect(self._on_failed)
        w.cancelled.connect(self._on_cancelled)
        w.finished.connect(lambda: self._busy(False))
        self.worker = w
        self._busy(True)
        w.start()

    def _on_exported(self, path: str, warn: str) -> None:
        self._status(f"Đã xuất: {path}")
        audio_msg = (
            "Định dạng chuẩn YouTube (H.264 + AAC 48kHz, đồng bộ khung hình)."
            if (not self.exp_panel.soft.isChecked() and self.exp_panel.youtube_compat.isChecked())
            else "Âm thanh giữ nguyên bản gốc."
        )
        msg = f"Đã xuất xong:\n{path}\n\n{audio_msg}"
        if warn:
            msg += f"\n\nLưu ý: {warn}"
        box = QMessageBox(QMessageBox.Icon.Information, APP_NAME, msg, parent=self)
        open_btn = box.addButton("Mở thư mục", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if box.clickedButton() is open_btn:
            os.startfile(str(Path(path).parent))   # type: ignore[attr-defined]

    # ================================================================ cài đặt
    def _restore_settings(self) -> None:
        g = self.settings.value("geometry")
        if g is not None:
            self.restoreGeometry(g)
        ui = self.settings.value("ui")
        if ui:
            try:
                self._apply_ui_state(json.loads(ui))
            except Exception:
                pass

    def closeEvent(self, e) -> None:
        if self.worker is not None and self.worker.isRunning():
            r = QMessageBox.question(self, APP_NAME, "Đang xử lý. Hủy và thoát?")
            if r != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
            self._cancel()
            self.worker.wait(5000)
        self.save_project()
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("ui", json.dumps(self._ui_state(), ensure_ascii=False))
        self.player.stop()
        self.engine.close()
        super().closeEvent(e)
