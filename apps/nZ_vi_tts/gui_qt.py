"""nZ VN Speker - Giao dien thuan Python (PySide6 / Qt6), 100% Local Offline.

Khong mo web server, khong dung pywebview. Phat am thanh truc tiep bang QtMultimedia.
"""
import html
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal, QObject, QSize
from PySide6.QtGui import (
    QBrush, QColor, QFont, QIcon, QPainter, QAction, QKeySequence, QShortcut,
    QTextBlockFormat, QTextCharFormat, QTextCursor,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QRadioButton, QScrollArea, QSlider,
    QSpinBox, QStackedWidget, QTextBrowser, QVBoxLayout, QWidget, QButtonGroup,
)

import tts_engine
import nzm_post
import textnorm
import server as core_srv
import text_tools
import audio_stream
import nz_handoff
from appinfo import APP_NAME, VERSION

ROOT = core_srv.ROOT
SETTINGS_FILE = core_srv.SETTINGS_FILE
HISTORY_FILE = ROOT / "data" / "history.json"
TEMP_AUDIO_DIR = Path(tempfile.gettempdir()) / "nz_vn_speker_play"
TEMP_AUDIO_DIR.mkdir(parents=True, exist_ok=True)


# ==============================================================================
# Style Sheet hien dai, sang sua, can doi
# ==============================================================================
APP_QSS = """
QMainWindow, QWidget {
    font-family: "Segoe UI", system-ui, sans-serif;
    font-size: 13px;
    color: #1f2937;
}
QMainWindow {
    background: #f3f4f6;
}
QFrame#HeaderBar {
    background: #ffffff;
    border-bottom: 1px solid #e5e7eb;
}
QFrame#MenuBar {
    background: #ffffff;
    border-bottom: 1px solid #e5e7eb;
}
QFrame#PanelHost {
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
}
QFrame#TextCard, QFrame#PlayerBar {
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
}
QPushButton {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 5px 11px;
    color: #1f2937;
}
QPushButton:hover {
    background: #f1f5f9;
    border-color: #94a3b8;
}
QPushButton:pressed {
    background: #e2e8f0;
}
QPushButton:disabled {
    color: #94a3b8;
    background: #f8fafc;
    border-color: #e2e8f0;
}
QPushButton#PrimaryBtn {
    background: #2563eb;
    color: #ffffff;
    border: 1px solid #2563eb;
    font-weight: 600;
}
QPushButton#PrimaryBtn:hover {
    background: #1d4ed8;
    border-color: #1d4ed8;
}
QPushButton#SuccessBtn {
    background: #16a34a;
    color: #ffffff;
    border: 1px solid #16a34a;
    font-weight: 600;
}
QPushButton#SuccessBtn:hover {
    background: #15803d;
}
QPushButton#MenuTab {
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 7px;
    padding: 6px 14px;
    font-weight: 600;
    color: #475569;
}
QPushButton#MenuTab:hover {
    background: #eff6ff;
    border-color: #93c5fd;
    color: #1d4ed8;
}
QPushButton#MenuTab:checked {
    background: #2563eb;
    border-color: #2563eb;
    color: #ffffff;
}
QPushButton#FilterBtn {
    padding: 3px 10px;
    border-radius: 12px;
    font-size: 12px;
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    color: #475569;
}
QPushButton#FilterBtn:checked {
    background: #dbeafe;
    border-color: #3b82f6;
    color: #1d4ed8;
    font-weight: 600;
}
QPushButton#StarBtn {
    border: none;
    background: transparent;
    font-size: 16px;
    padding: 0px;
    color: #cbd5e1;
}
QPushButton#StarBtn:hover {
    color: #f59e0b;
}
QPushButton#StarBtn[starred="true"] {
    color: #f59e0b;
}
QPushButton#MiniBtn {
    padding: 3px 8px;
    font-size: 12px;
}
QPushButton#ToolBtn {
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12.5px;
}
QPushButton#ToolBtn:hover {
    background: #eff6ff;
    border-color: #93c5fd;
    color: #1d4ed8;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 4px 8px;
    min-height: 20px;
}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {
    border-color: #2563eb;
}
QPlainTextEdit#SrcEditor {
    background: #ffffff;
    border: none;
    font-size: 15px;
    padding: 8px;
    selection-background-color: #bfdbfe;
}
QTextBrowser#ReaderView {
    background: #ffffff;
    border: none;
    font-size: 16px;
    padding: 8px;
}
QLabel#BadgeOk {
    background: #dcfce7;
    color: #166534;
    border: 1px solid #86efac;
    border-radius: 11px;
    padding: 2px 10px;
    font-size: 12px;
    font-weight: 600;
}
QLabel#BadgeWarn {
    background: #fef3c7;
    color: #92400e;
    border: 1px solid #fcd34d;
    border-radius: 11px;
    padding: 2px 10px;
    font-size: 12px;
    font-weight: 600;
}
QLabel#GenderNu {
    background: #ffe4e6;
    color: #be123c;
    border-radius: 11px;
    font-weight: 700;
    font-size: 13px;
}
QLabel#GenderNam {
    background: #dbeafe;
    color: #1d4ed8;
    border-radius: 11px;
    font-weight: 700;
    font-size: 13px;
}
QLabel#PitchPill {
    background: #f1f5f9;
    color: #475569;
    border-radius: 5px;
    padding: 2px 7px;
    font-size: 11.5px;
    font-weight: 600;
}
QFrame#VoiceRow {
    background: #ffffff;
    border: 1px solid #eef2f7;
    border-radius: 7px;
}
QFrame#VoiceRow:hover {
    background: #f8fafc;
    border-color: #cbd5e1;
}
QFrame#VoiceRow[selected="true"] {
    background: #eff6ff;
    border: 1px solid #3b82f6;
}
QScrollArea {
    border: none;
    background: transparent;
}
"""


# ==============================================================================
# Widget thanh tien do 2 lop (da tai / da doc) click de tua
# ==============================================================================
class DualProgressBar(QWidget):
    seekRequested = Signal(float)  # ti le 0.0 -> 1.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(14)
        self.setCursor(Qt.PointingHandCursor)
        self._loaded = 0.0
        self._played = 0.0

    def set_progress(self, loaded: float, played: float):
        self._loaded = max(0.0, min(1.0, loaded))
        self._played = max(0.0, min(1.0, played))
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect()
        rad = r.height() / 2
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#e5e7eb"))
        p.drawRoundedRect(r, rad, rad)
        if self._loaded > 0:
            w = max(int(r.width() * self._loaded), 6)
            p.setBrush(QColor("#93c5fd"))
            p.drawRoundedRect(0, 0, w, r.height(), rad, rad)
        if self._played > 0:
            w = max(int(r.width() * self._played), 6)
            p.setBrush(QColor("#2563eb"))
            p.drawRoundedRect(0, 0, w, r.height(), rad, rad)
        p.end()

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.width() > 0:
            frac = max(0.0, min(1.0, ev.position().x() / self.width()))
            self.seekRequested.emit(frac)


# ==============================================================================
# Hop thoai Doi nhieu ky tu giong nhau (Sua nhanh)
# ==============================================================================
class ReplaceRepeatedDialog(QDialog):
    def __init__(self, sample_text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Đổi nhiều ký tự giống nhau")
        self.setMinimumWidth(420)
        self._sample = sample_text

        lay = QVBoxLayout(self)
        grid = QGridLayout()
        grid.addWidget(QLabel("Ký tự / chuỗi lặp:"), 0, 0)
        self.ed_target = QLineEdit()
        self.ed_target.setPlaceholderText("Ví dụ: -  hoặc  *  hoặc  .  (để trống = mọi ký tự lặp)")
        grid.addWidget(self.ed_target, 0, 1)

        grid.addWidget(QLabel("Lặp tối thiểu:"), 1, 0)
        self.sp_min = QSpinBox()
        self.sp_min.setRange(2, 50)
        self.sp_min.setValue(2)
        self.sp_min.setSuffix(" lần liên tiếp")
        grid.addWidget(self.sp_min, 1, 1)

        grid.addWidget(QLabel("Đổi thành:"), 2, 0)
        self.ed_rep = QLineEdit()
        self.ed_rep.setPlaceholderText("Ví dụ: khoảng trắng, dấu phẩy, hoặc để trống để xóa")
        grid.addWidget(self.ed_rep, 2, 1)
        lay.addLayout(grid)

        self.lbl_preview = QLabel("")
        self.lbl_preview.setStyleSheet("color: #2563eb; font-size: 12px; padding: 4px 0;")
        lay.addWidget(self.lbl_preview)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Ok).setText("Áp dụng")
        btns.button(QDialogButtonBox.Cancel).setText("Hủy")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

        self.ed_target.textChanged.connect(self._update_preview)
        self.sp_min.valueChanged.connect(self._update_preview)
        self.ed_rep.textChanged.connect(self._update_preview)
        self._update_preview()

    def _update_preview(self):
        _, n = text_tools.replace_repeated_chars(
            self._sample, self.ed_target.text(), self.ed_rep.text(), self.sp_min.value()
        )
        self.lbl_preview.setText(f"Tìm thấy {n} vị trí khớp trong văn bản hiện tại.")

    def values(self):
        return self.ed_target.text(), self.ed_rep.text(), self.sp_min.value()


# ==============================================================================
# Hop thoai Lich su file text da doc (Memory)
# ==============================================================================
class HistoryDialog(QDialog):
    selectedEntry = Signal(dict)

    def __init__(self, history: text_tools.TextHistory, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Lịch sử văn bản đã đọc")
        self.resize(620, 460)
        self.history = history

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.lbl_info = QLabel("")
        self.lbl_info.setStyleSheet("color: #64748b;")
        top.addWidget(self.lbl_info)
        top.addStretch()
        btn_clear = QPushButton("🗑 Xóa toàn bộ lịch sử")
        btn_clear.clicked.connect(self._clear_all)
        top.addWidget(btn_clear)
        lay.addLayout(top)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.box = QWidget()
        self.box_lay = QVBoxLayout(self.box)
        self.box_lay.setSpacing(6)
        self.box_lay.setContentsMargins(2, 2, 2, 2)
        self.scroll.setWidget(self.box)
        lay.addWidget(self.scroll)

        self._render()

    def _render(self):
        while self.box_lay.count():
            it = self.box_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        items = self.history.load()
        self.lbl_info.setText(f"Đang lưu {len(items)} mục gần nhất (tối đa {self.history.max_items}).")
        if not items:
            lbl = QLabel("Chưa có lịch sử văn bản nào. Khi bạn mở file hoặc bấm Đọc, văn bản sẽ tự lưu ở đây.")
            lbl.setStyleSheet("color: #94a3b8; padding: 24px;")
            lbl.setAlignment(Qt.AlignCenter)
            self.box_lay.addWidget(lbl)
            self.box_lay.addStretch()
            return
        for item in items:
            row = QFrame()
            row.setObjectName("VoiceRow")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 7, 10, 7)

            info_col = QVBoxLayout()
            info_col.setSpacing(2)
            t = QLabel(item.get("title", ""))
            t.setStyleSheet("font-weight: 600; color: #1e293b;")
            meta_parts = [item.get("ts", ""), f"{item.get('chars', 0):,} ký tự"]
            if item.get("file_path"):
                meta_parts.append(Path(item["file_path"]).name)
            m = QLabel(" · ".join(p for p in meta_parts if p))
            m.setStyleSheet("color: #64748b; font-size: 11.5px;")
            info_col.addWidget(t)
            info_col.addWidget(m)
            rl.addLayout(info_col, 1)

            btn_open = QPushButton("Mở lại")
            btn_open.setObjectName("PrimaryBtn")
            btn_open.setFixedWidth(74)
            btn_open.clicked.connect(lambda _=False, x=item: self._pick(x))
            btn_del = QPushButton("✕")
            btn_del.setFixedWidth(30)
            btn_del.setToolTip("Xóa khỏi lịch sử")
            btn_del.clicked.connect(lambda _=False, eid=item["id"]: self._del(eid))
            rl.addWidget(btn_open)
            rl.addWidget(btn_del)
            self.box_lay.addWidget(row)
        self.box_lay.addStretch()

    def _pick(self, item: dict):
        self.selectedEntry.emit(item)
        self.accept()

    def _del(self, eid: str):
        self.history.delete(eid)
        self._render()

    def _clear_all(self):
        self.history.clear()
        self._render()


# ==============================================================================
# Hop thoai Xuat MP3 (mo khi bam nut '💾 Xuất MP3' o goc duoi ben phai)
# ==============================================================================
class ExportMp3Dialog(QDialog):
    def __init__(self, export_widget: QWidget, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Xuất file MP3 (100% Local · GPU Batch)")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.addWidget(export_widget)


# ==============================================================================
# Tin hieu an toan luong (Background -> Main UI Thread)
# ==============================================================================
class WorkerSignals(QObject):
    chunkReady = Signal(int, int, object)    # build_id, chunk_idx, float32 PCM ndarray
    chunkError = Signal(int, int, str)       # build_id, chunk_idx, error_msg
    previewReady = Signal(str, str)          # voice_id, mp3_path
    previewError = Signal(str)
    customVoiceDone = Signal(bool, str, str) # ok, voice_id_or_empty, message
    exportProgress = Signal(int, int, int)   # done, total, cached
    exportDone = Signal(bool, str, str)      # ok, file_path, err_or_msg
    engineSwitched = Signal(bool, str)       # ok, err_or_label


# ==============================================================================
# Cua so chinh nZ VN Speker (PySide6)
# ==============================================================================
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1180, 780)
        self.setMinimumSize(880, 580)

        icon_path = ROOT / "assets" / "icon.ico"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        elif (ROOT / "static" / "logo.png").exists():
            self.setWindowIcon(QIcon(str(ROOT / "static" / "logo.png")))

        self.sig = WorkerSignals()
        self.sig.chunkReady.connect(self._on_chunk_ready)
        self.sig.chunkError.connect(self._on_chunk_error)
        self.sig.previewReady.connect(self._on_preview_ready)
        self.sig.previewError.connect(self._on_preview_error)
        self.sig.customVoiceDone.connect(self._on_custom_voice_done)
        self.sig.exportProgress.connect(self._on_export_progress)
        self.sig.exportDone.connect(self._on_export_done)
        self.sig.engineSwitched.connect(self._on_engine_switched)

        # Quan ly du lieu & cai dat
        self.history = text_tools.TextHistory(HISTORY_FILE)
        self.settings = self._load_settings()
        self.favorites: list[str] = self._load_favorites()
        self.speakers: list[dict] = self._load_speakers()
        self.gdr_on: bool = self._load_gdr_on()
        self.cur_voice: str = tts_engine.resolve_voice_id(self.settings.get("voice", "mai_anh")) or "mai_anh"
        self.cur_tone: str = self.settings.get("tone", "goc")
        if self.cur_tone not in tts_engine.TONES:
            self.cur_tone = "goc"
        self.cur_rate: float = self._safe_float(self.settings.get("rate", "1.0"), 1.0, 0.5, 2.5)
        self.cur_file_path: str = ""
        self.undo_stack: list[str] = []
        self.voice_filter: str = "all"

        # Trang thai trinh doc & audio player
        self.sents: list[str] = []
        self.spk: list[str] = []
        self.hdr: list[bool] = []
        self.lin: list[bool] = []
        self.sk: list[bool] = []
        self.chunks: list[dict] = []
        self.pre: list[int] = []
        self.total_chars: int = 0
        self.chunk_state: list[int] = []   # 0 chua tai, 1 dang tai, 2 xong, 3 loi
        self.chunk_pcms: dict[int, object] = {}
        self.build_id: int = 0
        self.cur_chunk: int = 0
        self.cur_sent: int = 0
        self.prev_highlighted_sent: int = -1
        self.sent_ranges: list[tuple[int, int]] = []
        self.sent_to_chunk: list[int] = []
        self.playing: bool = False
        self.loading_on: bool = False
        self.waiting_chunk: int = -1
        self.waiting_frac: float = 0.0
        self.active_workers: int = 0
        self.base_cps: float = 14.0

        # Bo phat lien mach Gapless Continuous PCM Stream (1 QAudioSink WASAPI duy nhat -> 0ms khung!)
        self.gplayer = audio_stream.GaplessPlayer(self)
        self.gplayer.set_volume(0.95)
        self.gplayer.chunkChanged.connect(self._on_stream_chunk_changed)
        self.gplayer.positionUpdated.connect(self._on_stream_pos)
        self.gplayer.bufferingChanged.connect(self._on_stream_buffering)
        self.gplayer.finishedAll.connect(self._on_stream_finished)

        self._rate_timer = QTimer(self)
        self._rate_timer.setSingleShot(True)
        self._rate_timer.setInterval(70)
        self._rate_timer.timeout.connect(lambda: self.gplayer.set_rate_live(self.cur_rate))

        self.prev_out = QAudioOutput(self)
        self.prev_out.setVolume(0.95)
        self.prev_player = QMediaPlayer(self)
        self.prev_player.setAudioOutput(self.prev_out)

        # Trang thai xuat MP3
        self.exporting: bool = False
        self.export_cancel: bool = False
        self.export_file_path: str = ""

        # Tu dien
        self.dict_cfg = textnorm.load_config()
        self.dict_builtins = textnorm.builtin_info(self.dict_cfg)

        # Dung giao dien
        self._build_ui()
        self._bind_shortcuts()
        self._refresh_all_voice_views()
        self._render_speakers_grid()
        self._render_dict_ui()

        # Khoi dong nap model ngam (100% offline local)
        tts_engine.start_warmup()
        self.eng_timer = QTimer(self)
        self.eng_timer.timeout.connect(self._poll_engine_status)
        self.eng_timer.start(800)
        self._poll_engine_status()

    # ------------------------------------------------------------------
    # Doc / luu cai dat tuong thich nguoc voi data/settings.json
    # ------------------------------------------------------------------
    @staticmethod
    def _safe_float(val, default, lo, hi):
        try:
            return max(lo, min(hi, float(val)))
        except Exception:
            return default

    def _load_settings(self) -> dict:
        try:
            d = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            return core_srv._migrate_settings_dict(d)
        except Exception:
            return {}

    def _save_settings(self):
        self.settings["voice"] = self.cur_voice
        self.settings["tone"] = self.cur_tone
        self.settings["rate"] = f"{self.cur_rate:.2f}"
        self.settings["favorites"] = json.dumps(self.favorites, ensure_ascii=False)
        self.settings["speakers"] = json.dumps({"on": self.gdr_on, "list": self.speakers}, ensure_ascii=False)
        self.settings["engine_mode"] = tts_engine.get_mode()
        self.settings[nzm_post.SETTINGS_KEY] = nzm_post.get_mode()
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.settings, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(SETTINGS_FILE)

    def _load_favorites(self) -> list[str]:
        try:
            raw = self.settings.get("favorites")
            if raw:
                arr = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(arr, list):
                    return [v for v in arr if tts_engine.resolve_voice_id(v)]
        except Exception:
            pass
        # Mac dinh danh dau sao 4 giong noi bat
        return ["mai_anh", "truc_ly", "thien_minh_nhanh", "nam_tram_ma_mi"]

    def _load_speakers(self) -> list[dict]:
        try:
            sp = json.loads(self.settings.get("speakers", "{}"))
            lst = sp.get("list", [])
            out = []
            for x in lst:
                if isinstance(x, dict) and x.get("name"):
                    vid = tts_engine.resolve_voice_id(x.get("voice", "")) or "mai_anh"
                    tone = x.get("tone", "goc")
                    if tone not in tts_engine.TONES:
                        tone = "goc"
                    out.append({"name": str(x["name"]).strip(), "voice": vid, "tone": tone})
            if out:
                return out
        except Exception:
            pass
        return [
            {"name": "nam", "voice": "thien_minh", "tone": "goc"},
            {"name": "nữ", "voice": "mai_anh", "tone": "goc"},
        ]

    def _load_gdr_on(self) -> bool:
        try:
            sp = json.loads(self.settings.get("speakers", "{}"))
            return bool(sp.get("on", False))
        except Exception:
            return False

    def _sorted_voices(self) -> list[dict]:
        """Sap xep: giong danh dau sao len tren dau (theo thu tu danh dau), con lai giu thu tu goc."""
        all_v = tts_engine.list_all_voices()
        fav_set = {v: i for i, v in enumerate(self.favorites)}
        items = list(all_v.values())
        items.sort(key=lambda p: (0 if p["id"] in fav_set else 1, fav_set.get(p["id"], 9999)))
        return items

    # ------------------------------------------------------------------
    # Dung giao dien chinh
    # ------------------------------------------------------------------
    def _build_ui(self):
        cw = QWidget()
        self.setCentralWidget(cw)
        root = QVBoxLayout(cw)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 1. HEADER BAR
        header = QFrame()
        header.setObjectName("HeaderBar")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(14, 8, 14, 8)
        hl.setSpacing(10)

        logo_lbl = QLabel()
        lp = ROOT / "static" / "logo.png"
        if lp.exists():
            logo_lbl.setPixmap(QIcon(str(lp)).pixmap(QSize(28, 28)))
        hl.addWidget(logo_lbl)

        title = QLabel(f"<b>{APP_NAME}</b> <span style='color:#94a3b8;font-size:11.5px'>v{VERSION}</span>")
        title.setStyleSheet("font-size: 16px;")
        hl.addWidget(title)

        self.lbl_engine = QLabel("● Đang nạp model Local…")
        self.lbl_engine.setObjectName("BadgeWarn")
        hl.addWidget(self.lbl_engine)

        hl.addStretch()

        hl.addWidget(QLabel("Chế độ:"))
        self.cb_mode = QComboBox()
        self.cb_mode.setMinimumWidth(220)
        cuda_ok = tts_engine.detect_cuda()["available"]
        for k, lbl in tts_engine.ENGINE_MODES.items():
            self.cb_mode.addItem(lbl if (k != "gpu_turbo" or cuda_ok) else lbl + " (không có GPU)", k)
            if k == "gpu_turbo" and not cuda_ok:
                idx = self.cb_mode.count() - 1
                self.cb_mode.model().item(idx).setEnabled(False)
        self._select_combo_data(self.cb_mode, tts_engine.get_mode())
        self.cb_mode.currentIndexChanged.connect(self._on_mode_changed)
        hl.addWidget(self.cb_mode)

        # Hau ky am thanh: luong hien tai (Python) hoac nzm moi (Rust: cat lang + EQ + nen + -16 LUFS)
        hl.addWidget(QLabel("Hậu kỳ:"))
        self.cb_post = QComboBox()
        self.cb_post.setMinimumWidth(200)
        self.cb_post.setToolTip(
            "Hiện tại: chuẩn hóa đỉnh + cắt lặng bằng Python (như trước).\n"
            "nzm mới: cắt lặng + EQ giọng + nén + chuẩn hóa -16 LUFS + limiter (độ lớn đều giữa các đoạn).\n"
            "Đổi áp dụng cho đoạn tạo mới; đoạn đã tạo theo luồng kia được lưu cache riêng."
        )
        nzm_ok = nzm_post.available()
        for k, lbl in nzm_post.MODES.items():
            self.cb_post.addItem(lbl if (k != "nzm" or nzm_ok) else lbl + " (chưa cài nzm)", k)
            if k == "nzm" and not nzm_ok:
                self.cb_post.model().item(self.cb_post.count() - 1).setEnabled(False)
        self._select_combo_data(self.cb_post, nzm_post.get_mode())
        self.cb_post.currentIndexChanged.connect(self._on_post_changed)
        hl.addWidget(self.cb_post)

        self.lbl_cur_voice = QLabel("")
        self.lbl_cur_voice.setStyleSheet(
            "background:#eff6ff; color:#1e40af; border:1px solid #bfdbfe; border-radius:6px; padding:4px 10px; font-weight:600;"
        )
        hl.addWidget(self.lbl_cur_voice)
        root.addWidget(header)

        # 2. MENU NGANG CAN PHAI (3 tab: Giong doc | Phan biet giong | Tu dien — Hide/Show One cot phai)
        mbar = QFrame()
        mbar.setObjectName("MenuBar")
        ml = QHBoxLayout(mbar)
        ml.setContentsMargins(14, 6, 14, 6)
        ml.setSpacing(6)

        # Thanh cong cu phan Text (nam ben trai cung hang -> tiet kiem chieu doc, sang gon)
        btn_open = QPushButton("📂 Mở file")
        btn_open.setObjectName("ToolBtn")
        btn_open.clicked.connect(self._open_text_file)
        ml.addWidget(btn_open)

        self.nzm_project_dir: Path | None = None
        self._nzm_segment_ids: list[str] = []
        self.btn_open_nzm = QPushButton("📦 Mở .nzmproject")
        self.btn_open_nzm.setObjectName("ToolBtn")
        self.btn_open_nzm.clicked.connect(self._pick_open_nzm_project)
        ml.addWidget(self.btn_open_nzm)

        self.btn_save_nzm = QPushButton("💾 Lưu .nzmproject")
        self.btn_save_nzm.setObjectName("ToolBtn")
        self.btn_save_nzm.clicked.connect(self._pick_save_nzm_project)
        ml.addWidget(self.btn_save_nzm)

        self.btn_history = QPushButton("🕘 Lịch sử")
        self.btn_history.setObjectName("ToolBtn")
        self.btn_history.setToolTip("Xem & mở lại các file/văn bản đã đọc gần đây (Ctrl+H)")
        self.btn_history.clicked.connect(self._open_history)
        ml.addWidget(self.btn_history)

        self.btn_edit = QPushButton("✎ Sửa văn bản")
        self.btn_edit.setObjectName("ToolBtn")
        self.btn_edit.setVisible(False)
        self.btn_edit.clicked.connect(self._switch_to_editor)
        ml.addWidget(self.btn_edit)

        btn_clear = QPushButton("🗑 Xóa hết")
        btn_clear.setObjectName("ToolBtn")
        btn_clear.clicked.connect(self._clear_text)
        ml.addWidget(btn_clear)

        sep = QFrame()
        sep.setFrameShape(QFrame.VLine)
        sep.setStyleSheet("color:#cbd5e1;")
        ml.addWidget(sep)

        btn_blank = QPushButton("✂ Xóa hàng trống")
        btn_blank.setObjectName("ToolBtn")
        btn_blank.setToolTip("Xóa toàn bộ các dòng trống trong văn bản")
        btn_blank.clicked.connect(self._quick_remove_blank_lines)
        ml.addWidget(btn_blank)

        btn_rep_del = QPushButton("🧹 Xóa ký tự lặp ▾")
        btn_rep_del.setObjectName("ToolBtn")
        btn_rep_del.setToolTip("Xóa nhiều ký tự giống nhau đứng liên tiếp (--- === *** ...)")
        rep_menu = QMenu(self)
        act_sym = rep_menu.addAction("Xóa ký tự đặc biệt lặp (---, ===, ***, ...)")
        act_sym.triggered.connect(lambda: self._quick_remove_repeated("symbols", 3))
        act_sp = rep_menu.addAction("Gộp nhiều khoảng trắng liên tiếp thành 1")
        act_sp.triggered.connect(lambda: self._quick_remove_repeated("spaces", 2))
        act_any = rep_menu.addAction("Xóa mọi ký tự giống nhau lặp ≥ 3 lần")
        act_any.triggered.connect(lambda: self._quick_remove_repeated("any", 3))
        btn_rep_del.setMenu(rep_menu)
        ml.addWidget(btn_rep_del)

        btn_rep_chg = QPushButton("🔁 Đổi ký tự lặp")
        btn_rep_chg.setObjectName("ToolBtn")
        btn_rep_chg.setToolTip("Đổi chuỗi nhiều ký tự giống nhau thành ký tự/chuỗi mới")
        btn_rep_chg.clicked.connect(self._quick_replace_repeated)
        ml.addWidget(btn_rep_chg)

        self.btn_undo = QPushButton("↶ Hoàn tác")
        self.btn_undo.setObjectName("ToolBtn")
        self.btn_undo.setEnabled(False)
        self.btn_undo.setToolTip("Khôi phục văn bản trước thao tác sửa nhanh")
        self.btn_undo.clicked.connect(self._quick_undo)
        ml.addWidget(self.btn_undo)

        ml.addStretch()

        # 3 nut menu ngang can phai (thang hang tren dau cot ben phai)
        self.menu_btns: list[QPushButton] = []
        tab_defs = [
            ("🎙 Giọng đọc", 0),
            ("👥 Phân biệt giọng", 1),
            ("📖 Từ điển", 2),
        ]
        for label, tab_idx in tab_defs:
            btn = QPushButton(label)
            btn.setObjectName("MenuTab")
            btn.setCheckable(True)
            btn.setToolTip("Bấm để mở ở cột bên phải · bấm lại lần nữa để thu gọn")
            btn.clicked.connect(lambda checked, i=tab_idx: self._toggle_menu_tab(i, checked))
            ml.addWidget(btn)
            self.menu_btns.append(btn)
        root.addWidget(mbar)

        # 3. BODY CONTAINER (Tren: Trai = Text, Phai = Cot Panel an/hien · Duoi: Player Bar)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(14, 10, 14, 10)
        bl.setSpacing(10)

        # Hang giua: Trai (TextCard gian het cho) + Phai (PanelHost cot doc 460px)
        mid_row = QHBoxLayout()
        mid_row.setContentsMargins(0, 0, 0, 0)
        mid_row.setSpacing(10)

        # 3a. KHU VUC VAN BAN & TRINH DOC (ben trai)
        text_card = QFrame()
        text_card.setObjectName("TextCard")
        tc_lay = QVBoxLayout(text_card)
        tc_lay.setContentsMargins(10, 8, 10, 8)
        tc_lay.setSpacing(4)

        self.text_stack = QStackedWidget()
        self.ed_src = QPlainTextEdit()
        self.ed_src.setObjectName("SrcEditor")
        self.ed_src.setPlaceholderText("Dán văn bản tiếng Việt hoặc bấm '📂 Mở file' để bắt đầu đọc (không tự tải, bấm Đọc khi bạn sẵn sàng)...")
        self.ed_src.textChanged.connect(self._on_src_changed)
        self.text_stack.addWidget(self.ed_src)

        self.reader = QTextBrowser()
        self.reader.setObjectName("ReaderView")
        self.reader.setOpenLinks(False)
        self.reader.anchorClicked.connect(self._on_reader_anchor)
        self.text_stack.addWidget(self.reader)
        tc_lay.addWidget(self.text_stack, 1)

        # Hang thong tin nho goc duoi khung text
        tfoot = QHBoxLayout()
        tfoot.setContentsMargins(4, 0, 4, 0)
        tfoot.addStretch()
        self.lbl_chars = QLabel("0 ký tự")
        self.lbl_chars.setStyleSheet("color:#94a3b8; font-size:11.5px;")
        tfoot.addWidget(self.lbl_chars)
        tc_lay.addLayout(tfoot)

        mid_row.addWidget(text_card, 1)

        # 3b. COT PANEL BEN PHAI (an mac dinh; mo doc tu tren xuong duoi khi bam 1 trong 3 tab goc phai)
        self.panel_host = QFrame()
        self.panel_host.setObjectName("PanelHost")
        self.panel_host.setFixedWidth(470)
        self.panel_host.setVisible(False)
        ph_lay = QVBoxLayout(self.panel_host)
        ph_lay.setContentsMargins(12, 10, 12, 10)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_tab_voices())
        self.stack.addWidget(self._build_tab_speakers())
        self.stack.addWidget(self._build_tab_dict())
        ph_lay.addWidget(self.stack)
        mid_row.addWidget(self.panel_host)

        # Hop thoai Xuat MP3 (mo khi bam nut o goc duoi ben phai)
        self.export_widget = self._build_tab_export()
        self.export_dlg = ExportMp3Dialog(self.export_widget, self)

        bl.addLayout(mid_row, 1)

        # 3c. THANH DIEU KHIEN PHAT (BOTTOM PLAYER BAR — co nut '💾 Xuất MP3' o goc phai)
        pbar = QFrame()
        pbar.setObjectName("PlayerBar")
        pl = QVBoxLayout(pbar)
        pl.setContentsMargins(12, 8, 12, 8)
        pl.setSpacing(6)

        self.prog_bar = DualProgressBar()
        self.prog_bar.seekRequested.connect(self._on_seek_fraction)
        pl.addWidget(self.prog_bar)

        info_row = QHBoxLayout()
        self.lbl_pt1 = QLabel("Chưa có văn bản")
        self.lbl_pt1.setStyleSheet("color:#475569; font-size:12px;")
        self.lbl_pt2 = QLabel("")
        self.lbl_pt2.setStyleSheet("color:#64748b; font-size:12px;")
        info_row.addWidget(self.lbl_pt1)
        info_row.addStretch()
        info_row.addWidget(self.lbl_pt2)
        pl.addLayout(info_row)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(8)
        self.btn_prev = QPushButton("⏮")
        self.btn_prev.setFixedWidth(38)
        self.btn_prev.setToolTip("Câu trước (←)")
        self.btn_prev.clicked.connect(self._prev_sent)
        ctrl.addWidget(self.btn_prev)

        self.btn_preload = QPushButton("⬇ Tải trước")
        self.btn_preload.setToolTip("Tạo trước toàn bộ âm thanh (không phát)")
        self.btn_preload.clicked.connect(self._toggle_preload)
        ctrl.addWidget(self.btn_preload)

        self.btn_play = QPushButton("▶ Đọc")
        self.btn_play.setObjectName("PrimaryBtn")
        self.btn_play.setMinimumWidth(104)
        self.btn_play.clicked.connect(self._toggle_play)
        ctrl.addWidget(self.btn_play)

        self.btn_next = QPushButton("⏭")
        self.btn_next.setFixedWidth(38)
        self.btn_next.setToolTip("Câu sau (→)")
        self.btn_next.clicked.connect(self._next_sent)
        ctrl.addWidget(self.btn_next)

        ctrl.addSpacing(8)
        ctrl.addWidget(QLabel("Tốc độ:"))
        self.sl_rate = QSlider(Qt.Horizontal)
        self.sl_rate.setRange(50, 250)
        self.sl_rate.setSingleStep(5)
        self.sl_rate.setValue(int(round(self.cur_rate * 100)))
        self.sl_rate.setFixedWidth(150)
        self.sl_rate.valueChanged.connect(self._on_rate_changed)
        ctrl.addWidget(self.sl_rate)
        self.lbl_rate = QLabel(f"{self.cur_rate:.2f}x")
        self.lbl_rate.setFixedWidth(44)
        self.lbl_rate.setStyleSheet("font-weight:600;")
        ctrl.addWidget(self.lbl_rate)

        ctrl.addSpacing(6)
        ctrl.addWidget(QLabel("🔊"))
        self.sl_vol = QSlider(Qt.Horizontal)
        self.sl_vol.setRange(0, 100)
        self.sl_vol.setValue(95)
        self.sl_vol.setFixedWidth(80)
        self.sl_vol.valueChanged.connect(self._on_vol_changed)
        ctrl.addWidget(self.sl_vol)

        ctrl.addStretch()
        self.lbl_status = QLabel("Sẵn sàng.")
        self.lbl_status.setStyleSheet("color:#475569; font-size:12.5px;")
        ctrl.addWidget(self.lbl_status)

        ctrl.addSpacing(8)
        self.btn_export_open = QPushButton("💾 Xuất MP3")
        self.btn_export_open.setObjectName("MenuTab")
        self.btn_export_open.setToolTip("Xuất toàn bộ văn bản thành file MP3 (GPU Batch)")
        self.btn_export_open.clicked.connect(self._open_export_dialog)
        ctrl.addWidget(self.btn_export_open)

        pl.addLayout(ctrl)
        bl.addWidget(pbar)
        root.addWidget(body, 1)

    # ------------------------------------------------------------------
    # TAB 1: GIONG DOC (Xep doc cho cot ben phai: Tren = danh sach giong rong rai, Duoi = thu gon Tao giong)
    # ------------------------------------------------------------------
    def _build_tab_voices(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        # Hang loc + sac thai mac dinh
        ftop = QHBoxLayout()
        ftop.setSpacing(4)
        self.filter_grp = QButtonGroup(self)
        for fid, flbl in [("all", "Tất cả"), ("fav", "★ Sao"), ("nu", "♀ Nữ"), ("nam", "♂ Nam")]:
            b = QPushButton(flbl)
            b.setObjectName("FilterBtn")
            b.setCheckable(True)
            if fid == "all":
                b.setChecked(True)
            b.clicked.connect(lambda _=False, k=fid: self._set_voice_filter(k))
            self.filter_grp.addButton(b)
            ftop.addWidget(b)
        ftop.addStretch()
        self.cb_tone = QComboBox()
        self.cb_tone.setFixedWidth(135)
        self.cb_tone.setToolTip("Sắc thái mặc định")
        for tk, tv in tts_engine.TONES.items():
            self.cb_tone.addItem(tv[0], tk)
        self._select_combo_data(self.cb_tone, self.cur_tone)
        self.cb_tone.currentIndexChanged.connect(self._on_default_tone_changed)
        ftop.addWidget(self.cb_tone)
        lay.addLayout(ftop)

        # Danh sach giong Bac (chiem phan lon chieu cao cot phai)
        self.v_scroll = QScrollArea()
        self.v_scroll.setWidgetResizable(True)
        self.v_list_box = QWidget()
        self.v_list_lay = QVBoxLayout(self.v_list_box)
        self.v_list_lay.setSpacing(4)
        self.v_list_lay.setContentsMargins(0, 0, 4, 0)
        self.v_scroll.setWidget(self.v_list_box)
        lay.addWidget(self.v_scroll, 1)

        # Khung thu gon Tao giong Bac tuy chinh / Clone giong mau o day cot phai
        self.btn_toggle_cv = QPushButton("✦ Tạo giọng Bắc tùy chỉnh / Clone giọng mẫu ▾")
        self.btn_toggle_cv.setCheckable(True)
        self.btn_toggle_cv.setStyleSheet(
            "text-align:left; font-weight:600; color:#1d4ed8; background:#eff6ff; border:1px solid #bfdbfe; padding:6px 10px;"
        )
        lay.addWidget(self.btn_toggle_cv)

        self.cv_panel = QFrame()
        self.cv_panel.setVisible(False)
        self.cv_panel.setStyleSheet("QFrame { background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; }")
        self.btn_toggle_cv.toggled.connect(self.cv_panel.setVisible)

        right = QVBoxLayout(self.cv_panel)
        right.setContentsMargins(10, 8, 10, 8)
        right.setSpacing(6)

        fg = QGridLayout()
        fg.setHorizontalSpacing(8)
        fg.setVerticalSpacing(5)

        fg.addWidget(QLabel("Tên giọng:"), 0, 0)
        r0 = QHBoxLayout()
        self.ed_cv_name = QLineEdit()
        self.ed_cv_name.setPlaceholderText("Vd: Ông lão kể chuyện")
        self.cb_cv_gdr = QComboBox()
        self.cb_cv_gdr.addItem("♀ Nữ", "nu")
        self.cb_cv_gdr.addItem("♂ Nam", "nam")
        self.cb_cv_gdr.setFixedWidth(78)
        r0.addWidget(self.ed_cv_name, 1)
        r0.addWidget(self.cb_cv_gdr)
        fg.addLayout(r0, 0, 1)

        fg.addWidget(QLabel("Nguồn:"), 1, 0)
        r1 = QHBoxLayout()
        self.rb_cv_base = QRadioButton("Giọng gốc")
        self.rb_cv_base.setChecked(True)
        self.rb_cv_clone = QRadioButton("Clone file (3–10s)")
        self.rb_cv_base.toggled.connect(self._toggle_cv_source)
        r1.addWidget(self.rb_cv_base)
        r1.addWidget(self.rb_cv_clone)
        r1.addStretch()
        fg.addLayout(r1, 1, 1)

        self.lbl_cv_src = QLabel("Giọng gốc:")
        fg.addWidget(self.lbl_cv_src, 2, 0)
        self.cb_cv_base = QComboBox()
        for bid, blbl in tts_engine.BASE_NORTH_VOICES:
            self.cb_cv_base.addItem(blbl, bid)
        fg.addWidget(self.cb_cv_base, 2, 1)

        self.cv_file_row = QWidget()
        cfl = QHBoxLayout(self.cv_file_row)
        cfl.setContentsMargins(0, 0, 0, 0)
        self.ed_cv_file = QLineEdit()
        self.ed_cv_file.setReadOnly(True)
        self.ed_cv_file.setPlaceholderText("Chọn file .wav / .mp3 mẫu...")
        btn_cf = QPushButton("Chọn…")
        btn_cf.setFixedWidth(60)
        btn_cf.clicked.connect(self._pick_clone_file)
        cfl.addWidget(self.ed_cv_file, 1)
        cfl.addWidget(btn_cf)
        self.cv_file_row.setVisible(False)
        fg.addWidget(self.cv_file_row, 2, 1)

        fg.addWidget(QLabel("Cao độ:"), 3, 0)
        p_row = QHBoxLayout()
        self.sl_cv_pitch = QSlider(Qt.Horizontal)
        self.sl_cv_pitch.setRange(-20, 20)
        self.sl_cv_pitch.setValue(0)
        self.lbl_cv_pitch = QLabel("0.00")
        self.lbl_cv_pitch.setFixedWidth(40)
        self.sl_cv_pitch.valueChanged.connect(lambda v: self.lbl_cv_pitch.setText(f"{v/4:+.2f}"))
        p_row.addWidget(self.sl_cv_pitch, 1)
        p_row.addWidget(self.lbl_cv_pitch)
        fg.addLayout(p_row, 3, 1)

        fg.addWidget(QLabel("Tốc độ:"), 4, 0)
        s_row = QHBoxLayout()
        self.sl_cv_speed = QSlider(Qt.Horizontal)
        self.sl_cv_speed.setRange(70, 150)
        self.sl_cv_speed.setValue(100)
        self.lbl_cv_speed = QLabel("1.00x")
        self.lbl_cv_speed.setFixedWidth(40)
        self.sl_cv_speed.valueChanged.connect(lambda v: self.lbl_cv_speed.setText(f"{v/100:.2f}x"))
        s_row.addWidget(self.sl_cv_speed, 1)
        s_row.addWidget(self.lbl_cv_speed)
        fg.addLayout(s_row, 4, 1)

        fg.addWidget(QLabel("Vang tối:"), 5, 0)
        rv_row = QHBoxLayout()
        self.sl_cv_rev = QSlider(Qt.Horizontal)
        self.sl_cv_rev.setRange(0, 100)
        self.sl_cv_rev.setValue(0)
        self.lbl_cv_rev = QLabel("0.00")
        self.lbl_cv_rev.setFixedWidth(40)
        self.sl_cv_rev.valueChanged.connect(lambda v: self.lbl_cv_rev.setText(f"{v/100:.2f}"))
        rv_row.addWidget(self.sl_cv_rev, 1)
        rv_row.addWidget(self.lbl_cv_rev)
        fg.addLayout(rv_row, 5, 1)

        right.addLayout(fg)

        self.btn_cv_add = QPushButton("+ Lưu giọng & tạo file nghe thử")
        self.btn_cv_add.setObjectName("PrimaryBtn")
        self.btn_cv_add.clicked.connect(self._create_custom_voice)
        right.addWidget(self.btn_cv_add)

        self.lbl_cv_msg = QLabel("Tạo xong sẽ tự lưu file MP3 nghe thử sẵn.")
        self.lbl_cv_msg.setStyleSheet("color:#64748b; font-size:11.5px;")
        right.addWidget(self.lbl_cv_msg)

        lay.addWidget(self.cv_panel)
        return w

    # ------------------------------------------------------------------
    # TAB 2: PHAN BIET GIONG (Bang 4 cot thang tap, doi xung, hop mat)
    # ------------------------------------------------------------------
    def _build_tab_speakers(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        top = QVBoxLayout()
        top.setSpacing(2)
        self.chk_gdr = QCheckBox("Bật phân biệt giọng theo tiền tố: (nam), (nữ), (tên)…")
        self.chk_gdr.setStyleSheet("font-weight:600;")
        self.chk_gdr.setChecked(self.gdr_on)
        self.chk_gdr.toggled.connect(self._on_gdr_toggled)
        top.addWidget(self.chk_gdr)
        lbl_d = QLabel("Không có tiền tố hoặc (chung) → dùng giọng mặc định")
        lbl_d.setStyleSheet("color:#64748b; font-size:11.5px; padding-left:20px;")
        top.addWidget(lbl_d)
        lay.addLayout(top)

        # Tieu de 4 cot can doi (khop do rong cot ben phai 470px)
        hdr = QHBoxLayout()
        hdr.setContentsMargins(6, 0, 16, 0)
        hdr.setSpacing(6)
        for txt, width, stretch in [("Tiền tố", 96, 0), ("Giọng Bắc", 0, 1), ("Sắc thái", 108, 0), ("", 62, 0)]:
            lb = QLabel(txt)
            lb.setStyleSheet("color:#64748b; font-size:11.5px; font-weight:600;")
            if width:
                lb.setFixedWidth(width)
            hdr.addWidget(lb, stretch)
        lay.addLayout(hdr)

        self.sp_scroll = QScrollArea()
        self.sp_scroll.setWidgetResizable(True)
        self.sp_box = QWidget()
        self.sp_grid = QVBoxLayout(self.sp_box)
        self.sp_grid.setSpacing(5)
        self.sp_grid.setContentsMargins(0, 0, 4, 0)
        self.sp_scroll.setWidget(self.sp_box)
        lay.addWidget(self.sp_scroll, 1)

        # Hang them + xuat/nhap doi xung
        bot = QHBoxLayout()
        bot.setSpacing(6)
        self.ed_new_sp = QLineEdit()
        self.ed_new_sp.setMaxLength(30)
        self.ed_new_sp.setPlaceholderText("Thêm tiền tố mới, ví dụ: Lan, ông Tư, hệ thống…")
        self.ed_new_sp.returnPressed.connect(self._add_speaker)
        bot.addWidget(self.ed_new_sp, 1)

        btn_add = QPushButton("+ Thêm")
        btn_add.setObjectName("PrimaryBtn")
        btn_add.clicked.connect(self._add_speaker)
        bot.addWidget(btn_add)

        btn_exp = QPushButton("⬇ Xuất")
        btn_exp.setToolTip("Xuất danh sách tiền tố ra file JSON")
        btn_exp.clicked.connect(self._export_speakers_json)
        bot.addWidget(btn_exp)

        btn_imp = QPushButton("⬆ Nhập")
        btn_imp.setToolTip("Nhập danh sách tiền tố từ file JSON")
        btn_imp.clicked.connect(self._import_speakers_json)
        bot.addWidget(btn_imp)
        lay.addLayout(bot)
        return w

    # ------------------------------------------------------------------
    # TAB 3: TU DIEN DOC (Gon gang, 2 phan ro rang, thu nhanh truc tiep)
    # ------------------------------------------------------------------
    def _build_tab_dict(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(7)

        top = QVBoxLayout()
        top.setSpacing(6)
        self.chk_dskip = QCheckBox("Bỏ qua câu chỉ có ký hiệu (+-\\, ***, ...)")
        self.chk_dskip.setChecked(bool(self.dict_cfg.get("skipSymbols", True)))
        self.chk_dskip.toggled.connect(self._save_dict_from_ui)
        top.addWidget(self.chk_dskip)

        top2 = QHBoxLayout()
        top2.setSpacing(6)
        self.btn_builtins = QPushButton("⚙ Chuẩn hóa dựng sẵn ▾")
        self.btn_builtins.setCheckable(True)
        self.btn_builtins.toggled.connect(lambda on: self.builtins_frame.setVisible(on))
        top2.addWidget(self.btn_builtins)
        top2.addStretch()
        btn_dexp = QPushButton("⬇ Xuất")
        btn_dexp.clicked.connect(self._export_dict_json)
        btn_dimp = QPushButton("⬆ Nhập")
        btn_dimp.clicked.connect(self._import_dict_json)
        top2.addWidget(btn_dexp)
        top2.addWidget(btn_dimp)
        top.addLayout(top2)
        lay.addLayout(top)

        # Khung chuan hoa dung san (thu gon mac dinh, cuon gon trong cot phai)
        self.builtins_frame = QScrollArea()
        self.builtins_frame.setWidgetResizable(True)
        self.builtins_frame.setMaximumHeight(175)
        self.builtins_frame.setVisible(False)
        self.builtins_frame.setStyleSheet("QScrollArea { background:#f8fafc; border:1px solid #e2e8f0; border-radius:7px; }")
        self._bi_inner = QWidget()
        self.builtins_grid = QVBoxLayout(self._bi_inner)
        self.builtins_grid.setContentsMargins(8, 6, 8, 6)
        self.builtins_grid.setSpacing(4)
        self.builtins_frame.setWidget(self._bi_inner)
        self.builtin_chks: dict[str, QCheckBox] = {}
        lay.addWidget(self.builtins_frame)

        # Danh sach luat nguoi dung
        self.d_scroll = QScrollArea()
        self.d_scroll.setWidgetResizable(True)
        self.d_box = QWidget()
        self.d_lay = QVBoxLayout(self.d_box)
        self.d_lay.setSpacing(4)
        self.d_lay.setContentsMargins(0, 0, 4, 0)
        self.d_scroll.setWidget(self.d_box)
        lay.addWidget(self.d_scroll, 1)

        # Hang them nhanh + thu nhanh 1 dong gon
        add_r = QHBoxLayout()
        add_r.setSpacing(6)
        self.ed_dfind = QLineEdit()
        self.ed_dfind.setPlaceholderText("Tìm, vd: 500/500")
        self.ed_drep = QLineEdit()
        self.ed_drep.setPlaceholderText("Đọc thành, vd: 500 trên 500")
        self.ed_drep.returnPressed.connect(self._add_dict_rule)
        btn_dadd = QPushButton("+ Thêm luật")
        btn_dadd.setObjectName("PrimaryBtn")
        btn_dadd.clicked.connect(self._add_dict_rule)
        add_r.addWidget(self.ed_dfind, 1)
        add_r.addWidget(QLabel("→"))
        add_r.addWidget(self.ed_drep, 1)
        add_r.addWidget(btn_dadd)
        lay.addLayout(add_r)

        test_r = QVBoxLayout()
        test_r.setSpacing(4)
        self.ed_dtest = QLineEdit()
        self.ed_dtest.setPlaceholderText("Gõ thử một câu để xem bản sẽ đọc…")
        self.ed_dtest.textChanged.connect(self._run_dict_test)
        self.lbl_dout = QLabel("Kết quả chuẩn hóa sẽ hiện ở đây.")
        self.lbl_dout.setWordWrap(True)
        self.lbl_dout.setStyleSheet("background:#f1f5f9; border-radius:6px; padding:5px 8px; color:#334155;")
        test_r.addWidget(self.ed_dtest)
        test_r.addWidget(self.lbl_dout)
        lay.addLayout(test_r)
        return w

    # ------------------------------------------------------------------
    # TAB 4: XUAT MP3 (Dung GPU Batching sieu toc + hop thoai luu native)
    # ------------------------------------------------------------------
    def _build_tab_export(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(10)

        r1 = QHBoxLayout()
        r1.addWidget(QLabel("Tốc độ xuất MP3:"))
        self.sp_espeed = QDoubleSpinBox()
        self.sp_espeed.setRange(0.5, 2.0)
        self.sp_espeed.setSingleStep(0.05)
        self.sp_espeed.setValue(min(2.0, max(0.5, self.cur_rate)))
        self.sp_espeed.setSuffix(" x")
        self.sp_espeed.setFixedWidth(82)
        self.sl_espeed = QSlider(Qt.Horizontal)
        self.sl_espeed.setRange(50, 200)
        self.sl_espeed.setValue(int(round(self.sp_espeed.value() * 100)))
        self.sl_espeed.setFixedWidth(220)
        self.sp_espeed.valueChanged.connect(lambda v: self.sl_espeed.setValue(int(round(v * 100))))
        self.sl_espeed.valueChanged.connect(lambda v: self.sp_espeed.setValue(v / 100.0))
        r1.addWidget(self.sp_espeed)
        r1.addWidget(self.sl_espeed)

        self.chk_reuse = QCheckBox("Ở 1.0x: dùng lại các đoạn đã tạo trong cache")
        self.chk_reuse.setChecked(True)
        r1.addSpacing(12)
        r1.addWidget(self.chk_reuse)
        r1.addStretch()
        lay.addLayout(r1)

        r2 = QHBoxLayout()
        self.btn_make_mp3 = QPushButton("🎙 Tạo MP3 (GPU Batch)")
        self.btn_make_mp3.setObjectName("PrimaryBtn")
        self.btn_make_mp3.clicked.connect(self._start_export_mp3)
        r2.addWidget(self.btn_make_mp3)

        self.btn_cancel_mp3 = QPushButton("✕ Hủy")
        self.btn_cancel_mp3.setVisible(False)
        self.btn_cancel_mp3.clicked.connect(self._cancel_export_mp3)
        r2.addWidget(self.btn_cancel_mp3)

        self.btn_save_mp3 = QPushButton("💾 Lưu file MP3…")
        self.btn_save_mp3.setEnabled(False)
        self.btn_save_mp3.clicked.connect(self._save_exported_mp3)
        r2.addWidget(self.btn_save_mp3)

        self.btn_play_mp3 = QPushButton("▶ Nghe thử file vừa tạo")
        self.btn_play_mp3.setEnabled(False)
        self.btn_play_mp3.clicked.connect(self._play_exported_mp3)
        r2.addWidget(self.btn_play_mp3)
        r2.addStretch()
        lay.addLayout(r2)

        self.exp_prog = QProgressBar()
        self.exp_prog.setFixedHeight(16)
        self.exp_prog.setValue(0)
        lay.addWidget(self.exp_prog)

        self.lbl_exp_st = QLabel("Chọn tốc độ và bấm 'Tạo MP3' để xuất toàn bộ văn bản (hỗ trợ cả phân biệt giọng nam/nữ).")
        self.lbl_exp_st.setStyleSheet("color:#475569;")
        self.lbl_exp_st.setWordWrap(True)
        lay.addWidget(self.lbl_exp_st)

        # Hàng chuyển tiếp liền mạch sang nZ ComicVideoEditor
        r_next = QHBoxLayout()
        r_next.setSpacing(10)
        self.btn_send_comic = QPushButton("📚 Làm Video Truyện Tranh (nZ Comic) →")
        self.btn_send_comic.setEnabled(False)
        self.btn_send_comic.setToolTip("Chuyển thẳng file MP3 vừa tạo cùng kịch bản văn bản sang nZ ComicVideoEditor")
        self.btn_send_comic.clicked.connect(self._send_to_comic_editor)
        r_next.addWidget(self.btn_send_comic)

        self.chk_close_after_send = QCheckBox("Đóng app này để nhả 100% VRAM")
        self.chk_close_after_send.setChecked(True)
        r_next.addWidget(self.chk_close_after_send)
        r_next.addStretch()
        lay.addLayout(r_next)
        lay.addStretch()
        return w

    # ------------------------------------------------------------------
    # Menu ngang Hide / Show One
    # ------------------------------------------------------------------
    def _toggle_menu_tab(self, idx: int, checked: bool):
        if checked:
            for i, b in enumerate(self.menu_btns):
                if i != idx:
                    b.setChecked(False)
            self.stack.setCurrentIndex(idx)
            self.panel_host.setVisible(True)
        else:
            self.panel_host.setVisible(False)

    # ------------------------------------------------------------------
    # Quan ly danh sach giong, sao yeu thich & preview MP3 san
    # ------------------------------------------------------------------
    @staticmethod
    def _select_combo_data(cb: QComboBox, val):
        idx = cb.findData(val)
        if idx >= 0:
            cb.blockSignals(True)
            cb.setCurrentIndex(idx)
            cb.blockSignals(False)

    def _set_voice_filter(self, fid: str):
        self.voice_filter = fid
        self._render_voice_rows()

    def _refresh_all_voice_views(self):
        self._render_voice_rows()
        self._update_cur_voice_badge()
        self._render_speakers_grid()

    def _open_export_dialog(self):
        self.export_dlg.show()
        self.export_dlg.raise_()
        self.export_dlg.activateWindow()

    def _update_cur_voice_badge(self):
        all_v = tts_engine.list_all_voices()
        prof = all_v.get(self.cur_voice)
        if not prof:
            self.cur_voice = "mai_anh"
            prof = all_v["mai_anh"]
        base_lbl = tts_engine.compact_label(prof, self.cur_voice in self.favorites)
        if self.cur_tone != "goc":
            t_lbl = tts_engine.TONES.get(self.cur_tone, tts_engine.TONES["goc"])[0]
            self.lbl_cur_voice.setText(f"{base_lbl} · {t_lbl}")
        else:
            self.lbl_cur_voice.setText(base_lbl)

    def _render_voice_rows(self):
        while self.v_list_lay.count():
            it = self.v_list_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        voices = self._sorted_voices()
        fav_set = set(self.favorites)
        shown = 0
        for prof in voices:
            vid = prof["id"]
            is_fav = vid in fav_set
            gender = prof.get("gender", "nu")
            if self.voice_filter == "fav" and not is_fav:
                continue
            if self.voice_filter == "nu" and gender != "nu":
                continue
            if self.voice_filter == "nam" and gender != "nam":
                continue
            shown += 1

            row = QFrame()
            row.setObjectName("VoiceRow")
            row.setProperty("selected", "true" if vid == self.cur_voice else "false")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(8, 4, 8, 4)
            rl.setSpacing(8)

            # Nut sao danh dau yeu thich (day len dau)
            btn_star = QPushButton("★" if is_fav else "☆")
            btn_star.setObjectName("StarBtn")
            btn_star.setProperty("starred", "true" if is_fav else "false")
            btn_star.setFixedSize(24, 24)
            btn_star.setCursor(Qt.PointingHandCursor)
            btn_star.setToolTip("Đánh dấu sao để đẩy giọng lên trên đầu")
            btn_star.clicked.connect(lambda _=False, v=vid: self._toggle_favorite(v))
            rl.addWidget(btn_star)

            # Icon Nam / Nu ro rang
            g_lbl = QLabel("♂" if gender == "nam" else "♀")
            g_lbl.setObjectName("GenderNam" if gender == "nam" else "GenderNu")
            g_lbl.setFixedSize(22, 22)
            g_lbl.setAlignment(Qt.AlignCenter)
            g_lbl.setToolTip("Giọng Nam miền Bắc" if gender == "nam" else "Giọng Nữ miền Bắc")
            rl.addWidget(g_lbl)

            # Ten gon (khong ruom ra)
            name_lbl = QLabel(tts_engine.short_name(prof))
            name_lbl.setStyleSheet("font-weight: 600; color: #0f172a;" if vid == self.cur_voice else "color: #1e293b;")
            rl.addWidget(name_lbl, 1)

            # Cao do gon
            p_lbl = QLabel(tts_engine.pitch_tag(prof))
            p_lbl.setObjectName("PitchPill")
            p_lbl.setFixedWidth(48)
            p_lbl.setAlignment(Qt.AlignCenter)
            p_lbl.setToolTip("Cao độ mặc định của giọng")
            rl.addWidget(p_lbl)

            # Nut nghe thu tuc thi tu file MP3 luu san
            btn_prev = QPushButton("▶")
            btn_prev.setObjectName("MiniBtn")
            btn_prev.setFixedWidth(30)
            btn_prev.setToolTip("Nghe thử ngay (file MP3 lưu sẵn)")
            btn_prev.clicked.connect(lambda _=False, v=vid: self._play_voice_preview(v))
            rl.addWidget(btn_prev)

            # Nut chon lam giong mac dinh
            btn_sel = QPushButton("Đang chọn" if vid == self.cur_voice else "Chọn")
            btn_sel.setObjectName("PrimaryBtn" if vid == self.cur_voice else "MiniBtn")
            btn_sel.setFixedWidth(74)
            btn_sel.clicked.connect(lambda _=False, v=vid: self._select_default_voice(v))
            rl.addWidget(btn_sel)

            # Nut xoa (chi hien voi giong custom)
            if not prof.get("builtin", True):
                btn_del = QPushButton("✕")
                btn_del.setObjectName("MiniBtn")
                btn_del.setFixedWidth(26)
                btn_del.setToolTip("Xóa giọng tùy chỉnh này")
                btn_del.clicked.connect(lambda _=False, v=vid: self._delete_custom_voice(v))
                rl.addWidget(btn_del)

            self.v_list_lay.addWidget(row)

        if shown == 0:
            emp = QLabel("Không có giọng nào trong mục lọc này.")
            emp.setStyleSheet("color:#94a3b8; padding:16px;")
            emp.setAlignment(Qt.AlignCenter)
            self.v_list_lay.addWidget(emp)
        self.v_list_lay.addStretch()

    def _toggle_favorite(self, vid: str):
        if vid in self.favorites:
            self.favorites.remove(vid)
        else:
            self.favorites.insert(0, vid)
        self._save_settings()
        self._refresh_all_voice_views()

    def _select_default_voice(self, vid: str):
        if self.cur_voice == vid:
            return
        self.cur_voice = vid
        self._save_settings()
        self._render_voice_rows()
        self._update_cur_voice_badge()
        self._invalidate_loaded_audio()

    def _on_default_tone_changed(self):
        self.cur_tone = self.cb_tone.currentData() or "goc"
        self._save_settings()
        self._update_cur_voice_badge()
        self._invalidate_loaded_audio()

    def _play_voice_preview(self, vid: str, tone: str = "goc"):
        """Phat file MP3 nghe thu luu san tuc thi (0ms); neu chon sac thai khac goc thi tao 1 lan."""
        if tone == "goc":
            p = tts_engine.preview_path(vid)
            if p.exists() and p.stat().st_size > 1000:
                self._play_preview_file(str(p))
                return
        self.lbl_status.setText("Đang tạo mẫu nghe thử…")

        def _work():
            try:
                if tone == "goc":
                    path = tts_engine.ensure_preview(vid, force=False)
                    self.sig.previewReady.emit(vid, str(path))
                else:
                    mp3 = core_srv.get_audio(tts_engine.PREVIEW_TEXT_DEFAULT, vid, tone=tone, speed=1.0)
                    tmp = TEMP_AUDIO_DIR / f"prev_{vid}_{tone}.mp3"
                    tmp.write_bytes(mp3)
                    self.sig.previewReady.emit(vid, str(tmp))
            except Exception as e:
                self.sig.previewError.emit(str(e))

        threading.Thread(target=_work, daemon=True).start()

    def _play_preview_file(self, path_str: str):
        self.prev_player.stop()
        self.prev_player.setSource(QUrl.fromLocalFile(path_str))
        self.prev_player.play()

    def _on_preview_ready(self, _vid: str, path_str: str):
        self.lbl_status.setText("Đang phát mẫu nghe thử.")
        self._play_preview_file(path_str)

    def _on_preview_error(self, msg: str):
        self.lbl_status.setText(f"Lỗi nghe thử: {msg}")

    # ---- Tao / xoa giong custom ----
    def _toggle_cv_source(self):
        is_clone = self.rb_cv_clone.isChecked()
        self.lbl_cv_src.setText("File mẫu:" if is_clone else "Giọng gốc:")
        self.cb_cv_base.setVisible(not is_clone)
        self.cv_file_row.setVisible(is_clone)

    def _pick_clone_file(self):
        f, _ = QFileDialog.getOpenFileName(
            self, "Chọn file âm thanh giọng mẫu (3–10 giây)", "",
            "Âm thanh (*.wav *.mp3 *.flac *.ogg *.m4a)"
        )
        if f:
            self.ed_cv_file.setText(f)

    def _create_custom_voice(self):
        name = self.ed_cv_name.text().strip()
        if not name:
            self.lbl_cv_msg.setText("Vui lòng nhập tên giọng mới.")
            return
        is_clone = self.rb_cv_clone.isChecked()
        ref_bytes, ref_name = None, ""
        if is_clone:
            fp = self.ed_cv_file.text().strip()
            if not fp or not Path(fp).exists():
                self.lbl_cv_msg.setText("Vui lòng chọn file âm thanh mẫu (3–10 giây).")
                return
            ref_bytes = Path(fp).read_bytes()
            ref_name = Path(fp).name

        gender = self.cb_cv_gdr.currentData()
        base = self.cb_cv_base.currentData()
        pitch = self.sl_cv_pitch.value() / 4.0
        speed = self.sl_cv_speed.value() / 100.0
        reverb = self.sl_cv_rev.value() / 100.0

        self.btn_cv_add.setEnabled(False)
        self.lbl_cv_msg.setText("Đang lưu giọng & tự tạo file MP3 nghe thử…")

        def _work():
            try:
                prof = tts_engine.add_custom_voice(
                    name=name, gender=gender, base=base,
                    pitch=pitch, speed=speed, reverb=reverb,
                    ref_audio_bytes=ref_bytes, ref_filename=ref_name,
                    generate_preview=True,
                )
                self.sig.customVoiceDone.emit(True, prof["id"], f"Đã tạo giọng '{name}' + file nghe thử sẵn!")
            except Exception as e:
                self.sig.customVoiceDone.emit(False, "", f"Lỗi: {e}")

        threading.Thread(target=_work, daemon=True).start()

    def _on_custom_voice_done(self, ok: bool, vid: str, msg: str):
        self.btn_cv_add.setEnabled(True)
        self.lbl_cv_msg.setText(msg)
        if ok and vid:
            self.ed_cv_name.clear()
            self.ed_cv_file.clear()
            if vid not in self.favorites:
                self.favorites.insert(0, vid)
            self.cur_voice = vid
            self._save_settings()
            self._refresh_all_voice_views()
            self._play_voice_preview(vid)

    def _delete_custom_voice(self, vid: str):
        if tts_engine.delete_custom_voice(vid):
            if vid in self.favorites:
                self.favorites.remove(vid)
            if self.cur_voice == vid:
                self.cur_voice = "mai_anh"
            for sp in self.speakers:
                if sp["voice"] == vid:
                    sp["voice"] = "mai_anh"
            self._save_settings()
            self._refresh_all_voice_views()

    # ------------------------------------------------------------------
    # TAB 2: PHAN BIET GIONG (Doi xung 4 cot)
    # ------------------------------------------------------------------
    @staticmethod
    def _speaker_color(name: str) -> str:
        k = text_tools.norm_speaker_key(name)
        h = 0
        for ch in k:
            h = (h * 31 + ord(ch)) % 360
        return f"hsl({h}, 60%, 36%)"

    def _populate_voice_combo(self, cb: QComboBox, selected_vid: str):
        cb.blockSignals(True)
        cb.clear()
        fav_set = set(self.favorites)
        for prof in self._sorted_voices():
            vid = prof["id"]
            cb.addItem(tts_engine.compact_label(prof, vid in fav_set), vid)
        idx = cb.findData(selected_vid)
        if idx >= 0:
            cb.setCurrentIndex(idx)
        cb.blockSignals(False)

    def _render_speakers_grid(self):
        while self.sp_grid.count():
            it = self.sp_grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        for i, sp in enumerate(self.speakers):
            row = QFrame()
            row.setObjectName("VoiceRow")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(6, 4, 6, 4)
            rl.setSpacing(8)

            # Cot 1: Badge ten tien to co dinh do rong -> thang hang tuyet doi
            tag = QLabel(f"({sp['name']})")
            tag.setFixedWidth(96)
            tag.setAlignment(Qt.AlignCenter)
            c = self._speaker_color(sp["name"])
            tag.setStyleSheet(
                f"color:{c}; background:#f8fafc; border:1px solid #e2e8f0; border-radius:6px; padding:3px 4px; font-weight:600; font-size:12px;"
            )
            rl.addWidget(tag)

            # Cot 2: Dropdown giong Bac gon (co sao & icon Nam/Nu)
            cb_v = QComboBox()
            self._populate_voice_combo(cb_v, sp["voice"])
            cb_v.currentIndexChanged.connect(lambda _idx, idx=i, combo=cb_v: self._on_sp_changed(idx, "voice", combo.currentData()))
            rl.addWidget(cb_v, 1)

            # Cot 3: Sac thai co dinh do rong
            cb_t = QComboBox()
            cb_t.setFixedWidth(108)
            for tk, tv in tts_engine.TONES.items():
                cb_t.addItem(tv[0], tk)
            self._select_combo_data(cb_t, sp["tone"])
            cb_t.currentIndexChanged.connect(lambda _idx, idx=i, combo=cb_t: self._on_sp_changed(idx, "tone", combo.currentData()))
            rl.addWidget(cb_t)

            # Cot 4: Nut thu + nut xoa co dinh do rong
            btn_p = QPushButton("▶")
            btn_p.setObjectName("MiniBtn")
            btn_p.setFixedWidth(28)
            btn_p.setToolTip("Nghe thử giọng của nhân vật này")
            btn_p.clicked.connect(lambda _=False, idx=i: self._play_voice_preview(self.speakers[idx]["voice"], self.speakers[idx]["tone"]))
            rl.addWidget(btn_p)

            btn_d = QPushButton("✕")
            btn_d.setObjectName("MiniBtn")
            btn_d.setFixedWidth(28)
            btn_d.setToolTip("Xóa tiền tố này")
            btn_d.clicked.connect(lambda _=False, idx=i: self._del_speaker(idx))
            rl.addWidget(btn_d)

            self.sp_grid.addWidget(row)
        self.sp_grid.addStretch()

    def _on_gdr_toggled(self, on: bool):
        self.gdr_on = on
        self._save_settings()
        if self.sents:
            self._stop_playback()
            self._switch_to_editor()

    def _on_sp_changed(self, idx: int, field: str, val):
        if 0 <= idx < len(self.speakers) and val:
            self.speakers[idx][field] = val
            self._save_settings()
            self._invalidate_loaded_audio()

    def _add_speaker(self):
        nm = self.ed_new_sp.text().strip().strip("()[]（）")
        if not nm:
            return
        if text_tools.norm_speaker_key(nm) == "chung":
            QMessageBox.information(self, APP_NAME, "“chung” là tiền tố có sẵn (giọng mặc định).")
            return
        if any(text_tools.norm_speaker_key(x["name"]) == text_tools.norm_speaker_key(nm) for x in self.speakers):
            QMessageBox.information(self, APP_NAME, f"Tiền tố ({nm}) đã tồn tại.")
            return
        self.speakers.append({"name": nm, "voice": self.cur_voice, "tone": self.cur_tone})
        self.ed_new_sp.clear()
        self._save_settings()
        self._render_speakers_grid()

    def _del_speaker(self, idx: int):
        if 0 <= idx < len(self.speakers):
            self.speakers.pop(idx)
            self._save_settings()
            self._render_speakers_grid()

    def _export_speakers_json(self):
        fp, _ = QFileDialog.getSaveFileName(self, "Xuất danh sách tiền tố", "doc-viet-tien-to.json", "JSON (*.json)")
        if not fp:
            return
        data = {
            "app": "doc-viet", "type": "tien-to", "version": 2,
            "enabled": self.gdr_on,
            "heads": self.speakers,
            "defaults": {"voice": self.cur_voice, "tone": self.cur_tone},
        }
        Path(fp).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        self.lbl_status.setText(f"Đã xuất {len(self.speakers)} tiền tố.")

    def _import_speakers_json(self):
        fp, _ = QFileDialog.getOpenFileName(self, "Nhập danh sách tiền tố", "", "JSON (*.json)")
        if not fp:
            return
        try:
            d = json.loads(Path(fp).read_text(encoding="utf-8"))
            L = d.get("heads") if isinstance(d.get("heads"), list) else (d.get("speakers", {}).get("list") or d.get("list") or [])
            added = 0
            for x in L:
                nm = str(x.get("name", "")).strip()
                vid = tts_engine.resolve_voice_id(str(x.get("voice", ""))) or "mai_anh"
                tone = str(x.get("tone", "goc")).lower()
                if tone not in tts_engine.TONES:
                    tone = "goc"
                if not nm or text_tools.norm_speaker_key(nm) == "chung":
                    continue
                cur = next((s for s in self.speakers if text_tools.norm_speaker_key(s["name"]) == text_tools.norm_speaker_key(nm)), None)
                if cur:
                    cur.update({"name": nm, "voice": vid, "tone": tone})
                else:
                    self.speakers.append({"name": nm, "voice": vid, "tone": tone})
                    added += 1
            if "enabled" in d:
                self.gdr_on = bool(d["enabled"])
                self.chk_gdr.setChecked(self.gdr_on)
            self._save_settings()
            self._render_speakers_grid()
            self.lbl_status.setText(f"Đã nhập tiền tố thành công (thêm mới {added}).")
        except Exception as e:
            QMessageBox.warning(self, APP_NAME, f"Không nhập được file JSON: {e}")

    # ------------------------------------------------------------------
    # TAB 3: TU DIEN DOC
    # ------------------------------------------------------------------
    def _render_dict_ui(self):
        # Builtins 1 cot trong scroll gon
        while self.builtins_grid.count():
            it = self.builtins_grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.builtin_chks.clear()
        for info in self.dict_builtins:
            k = info["key"]
            chk = QCheckBox(f"{info['label']}  ({info['example']})")
            chk.setStyleSheet("font-size:12px;")
            chk.setChecked(bool(self.dict_cfg.get("builtins", {}).get(k, True)))
            chk.toggled.connect(self._save_dict_from_ui)
            self.builtin_chks[k] = chk
            self.builtins_grid.addWidget(chk)

        # User rules
        while self.d_lay.count():
            it = self.d_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        rules = self.dict_cfg.get("rules", [])
        if not rules:
            lb = QLabel("(Chưa có luật riêng — thêm luật nhanh ở dòng bên dưới)")
            lb.setStyleSheet("color:#94a3b8; font-size:12px; padding:8px;")
            self.d_lay.addWidget(lb)
        else:
            for i, r in enumerate(rules):
                row = QFrame()
                row.setObjectName("VoiceRow")
                rl = QHBoxLayout(row)
                rl.setContentsMargins(6, 3, 6, 3)
                rl.setSpacing(6)

                c_on = QCheckBox()
                c_on.setChecked(r.get("on", True) is not False)
                c_on.toggled.connect(lambda v, idx=i: self._edit_dict_rule(idx, "on", v))
                rl.addWidget(c_on)

                e_f = QLineEdit(r.get("find", ""))
                e_f.editingFinished.connect(lambda idx=i, ed=e_f: self._edit_dict_rule(idx, "find", ed.text()))
                rl.addWidget(e_f, 1)
                rl.addWidget(QLabel("→"))

                e_r = QLineEdit(r.get("replace", ""))
                e_r.editingFinished.connect(lambda idx=i, ed=e_r: self._edit_dict_rule(idx, "replace", ed.text()))
                rl.addWidget(e_r, 1)

                for key, lbl in [("regex", "regex"), ("case", "Aa"), ("whole", "từ")]:
                    ck = QCheckBox(lbl)
                    ck.setChecked(bool(r.get(key, False)))
                    ck.toggled.connect(lambda v, idx=i, k=key: self._edit_dict_rule(idx, k, v))
                    rl.addWidget(ck)

                b_up = QPushButton("↑")
                b_up.setObjectName("MiniBtn")
                b_up.setFixedWidth(26)
                b_up.setEnabled(i > 0)
                b_up.clicked.connect(lambda _=False, idx=i: self._move_dict_rule(idx))
                rl.addWidget(b_up)

                b_del = QPushButton("✕")
                b_del.setObjectName("MiniBtn")
                b_del.setFixedWidth(26)
                b_del.clicked.connect(lambda _=False, idx=i: self._del_dict_rule(idx))
                rl.addWidget(b_del)
                self.d_lay.addWidget(row)
        self.d_lay.addStretch()
        self._run_dict_test()

    def _save_dict_from_ui(self):
        self.dict_cfg["skipSymbols"] = self.chk_dskip.isChecked()
        bi = self.dict_cfg.setdefault("builtins", {})
        for k, ck in self.builtin_chks.items():
            bi[k] = ck.isChecked()
        cfg, errs = textnorm.save_config(self.dict_cfg)
        if not errs:
            self.dict_cfg = cfg
            self._run_dict_test()

    def _edit_dict_rule(self, idx: int, key: str, val):
        rules = self.dict_cfg.get("rules", [])
        if 0 <= idx < len(rules):
            rules[idx][key] = val
            self._save_dict_from_ui()

    def _add_dict_rule(self):
        f = self.ed_dfind.text()
        p = self.ed_drep.text()
        if not f.strip():
            return
        rules = self.dict_cfg.setdefault("rules", [])
        ex = next((r for r in rules if not r.get("regex") and r.get("find") == f), None)
        if ex:
            ex["replace"] = p
        else:
            rules.append({"find": f, "replace": p, "regex": False, "case": False, "whole": False, "on": True, "note": ""})
        self.ed_dfind.clear()
        self.ed_drep.clear()
        self._save_dict_from_ui()
        self._render_dict_ui()

    def _move_dict_rule(self, idx: int):
        rules = self.dict_cfg.get("rules", [])
        if 0 < idx < len(rules):
            rules[idx - 1], rules[idx] = rules[idx], rules[idx - 1]
            self._save_dict_from_ui()
            self._render_dict_ui()

    def _del_dict_rule(self, idx: int):
        rules = self.dict_cfg.get("rules", [])
        if 0 <= idx < len(rules):
            rules.pop(idx)
            self._save_dict_from_ui()
            self._render_dict_ui()

    def _run_dict_test(self):
        t = self.ed_dtest.text()
        if not t.strip():
            self.lbl_dout.setText("Kết quả chuẩn hóa sẽ hiện ở đây.")
            return
        res = textnorm.prepare([t])[0]
        self.lbl_dout.setText("(bỏ qua — chỉ có ký hiệu)" if res["skip"] else "→ " + res["spoken"])

    def _export_dict_json(self):
        fp, _ = QFileDialog.getSaveFileName(self, "Xuất từ điển", "doc-viet-tu-dien.json", "JSON (*.json)")
        if fp:
            Path(fp).write_text(json.dumps(self.dict_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            self.lbl_status.setText("Đã xuất từ điển.")

    def _import_dict_json(self):
        fp, _ = QFileDialog.getOpenFileName(self, "Nhập từ điển", "", "JSON (*.json)")
        if not fp:
            return
        try:
            d = json.loads(Path(fp).read_text(encoding="utf-8"))
            cfg, errs = textnorm.save_config(d)
            if errs:
                raise ValueError("; ".join(errs))
            self.dict_cfg = cfg
            self.chk_dskip.setChecked(bool(cfg.get("skipSymbols", True)))
            self._render_dict_ui()
            self.lbl_status.setText(f"Đã nhập từ điển ({len(cfg.get('rules', []))} luật).")
        except Exception as e:
            QMessageBox.warning(self, APP_NAME, f"Không nhập được từ điển: {e}")

    # ------------------------------------------------------------------
    # CONG CU PHAN TEXT: MO FILE, LICH SU (MEMORY), SUA NHANH
    # ------------------------------------------------------------------
    def _on_src_changed(self):
        n = len(self.ed_src.toPlainText())
        self.lbl_chars.setText(f"{n:,} ký tự")

    def _open_text_file(self):
        fp, _ = QFileDialog.getOpenFileName(self, "Mở file văn bản", "", "Văn bản (*.txt *.md);;Tất cả (*.*)")
        if not fp:
            return
        try:
            txt = Path(fp).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            txt = Path(fp).read_text(encoding="utf-16", errors="replace")
        self._switch_to_editor()
        self.ed_src.setPlainText(txt)
        self.cur_file_path = fp
        self.history.add(txt, title=Path(fp).name, file_path=fp)
        self.lbl_status.setText(f"Đã mở file: {Path(fp).name}")

    def _open_history(self):
        dlg = HistoryDialog(self.history, self)
        dlg.selectedEntry.connect(self._load_history_entry)
        dlg.exec()

    def _load_history_entry(self, item: dict):
        self._switch_to_editor()
        self.ed_src.setPlainText(item.get("text", ""))
        self.cur_file_path = item.get("file_path", "")
        self.lbl_status.setText(f"Đã mở lại từ lịch sử: {item.get('title', '')}")

    def _clear_text(self):
        self._switch_to_editor()
        self.ed_src.clear()
        self.cur_file_path = ""
        self.lbl_status.setText("Đã xóa văn bản.")

    def _push_undo(self):
        cur = self.ed_src.toPlainText()
        if not self.undo_stack or self.undo_stack[-1] != cur:
            self.undo_stack.append(cur)
            if len(self.undo_stack) > 15:
                self.undo_stack.pop(0)
        self.btn_undo.setEnabled(True)

    def _quick_undo(self):
        if not self.undo_stack:
            return
        self._switch_to_editor()
        self.ed_src.setPlainText(self.undo_stack.pop())
        self.btn_undo.setEnabled(bool(self.undo_stack))
        self.lbl_status.setText("Đã hoàn tác thao tác sửa nhanh.")

    def _quick_remove_blank_lines(self):
        self._switch_to_editor()
        txt = self.ed_src.toPlainText()
        if not txt:
            return
        new_t, n = text_tools.remove_blank_lines(txt)
        if n > 0:
            self._push_undo()
            self.ed_src.setPlainText(new_t)
            self.lbl_status.setText(f"Đã xóa {n} hàng trống.")
        else:
            self.lbl_status.setText("Không có hàng trống nào.")

    def _quick_remove_repeated(self, mode: str, min_count: int):
        self._switch_to_editor()
        txt = self.ed_src.toPlainText()
        if not txt:
            return
        new_t, n = text_tools.remove_repeated_chars(txt, mode=mode, min_count=min_count)
        if n > 0:
            self._push_undo()
            self.ed_src.setPlainText(new_t)
            self.lbl_status.setText(f"Đã xử lý {n} cụm ký tự lặp.")
        else:
            self.lbl_status.setText("Không tìm thấy cụm ký tự lặp nào phù hợp.")

    def _quick_replace_repeated(self):
        self._switch_to_editor()
        txt = self.ed_src.toPlainText()
        if not txt:
            return
        dlg = ReplaceRepeatedDialog(txt, self)
        if dlg.exec() == QDialog.Accepted:
            target, rep, min_c = dlg.values()
            new_t, n = text_tools.replace_repeated_chars(txt, target, rep, min_c)
            if n > 0:
                self._push_undo()
                self.ed_src.setPlainText(new_t)
                self.lbl_status.setText(f"Đã đổi {n} cụm ký tự lặp.")
            else:
                self.lbl_status.setText("Không có vị trí nào khớp để đổi.")

    # ------------------------------------------------------------------
    # CHE DO ENGINE (4 che do tang toc cuc bo)
    # ------------------------------------------------------------------
    def _poll_engine_status(self):
        s = tts_engine.engine_status()
        hw = (
            s["cuda"]["name"].replace("NVIDIA GeForce ", "")
            if s["mode"] == "gpu_turbo" and s["cuda"]["available"]
            else {"cpu_int8": "CPU int8", "cpu_nano": "CPU Nano", "cpu_fp32": "CPU fp32"}.get(s["mode"], s["mode"])
        )
        if s["ready"]:
            spd = f" · {s['last_ms']}ms" if s.get("last_ms") else ""
            self.lbl_engine.setText(f"● 100% Local · {hw}{spd}")
            self.lbl_engine.setObjectName("BadgeOk")
            self.eng_timer.setInterval(3000)
        elif s["error"]:
            self.lbl_engine.setText(f"● Lỗi model: {s['error'][:40]}")
            self.lbl_engine.setObjectName("BadgeWarn")
        else:
            self.lbl_engine.setText(f"● Đang nạp {hw}…")
            self.lbl_engine.setObjectName("BadgeWarn")
        self.lbl_engine.style().unpolish(self.lbl_engine)
        self.lbl_engine.style().polish(self.lbl_engine)

    def _on_mode_changed(self):
        mode = self.cb_mode.currentData()
        if not mode or mode == tts_engine.get_mode():
            return
        self.cb_mode.setEnabled(False)
        self.lbl_status.setText("Đang chuyển chế độ xử lý…")

        def _work():
            try:
                tts_engine.set_mode(mode, warmup=True)
                self.sig.engineSwitched.emit(True, tts_engine.ENGINE_MODES.get(mode, mode))
            except Exception as e:
                self.sig.engineSwitched.emit(False, str(e))

        threading.Thread(target=_work, daemon=True).start()

    def _on_post_changed(self):
        mode = self.cb_post.currentData()
        if not mode or mode == nzm_post.get_mode():
            return
        try:
            nzm_post.set_mode(mode)
        except Exception as e:
            self._select_combo_data(self.cb_post, nzm_post.get_mode())
            QMessageBox.warning(self, APP_NAME, f"Không đổi được hậu kỳ: {e}")
            return
        self._save_settings()
        self.lbl_status.setText(f"Hậu kỳ âm thanh: {nzm_post.MODES[mode]}")

    def _on_engine_switched(self, ok: bool, msg: str):
        self.cb_mode.setEnabled(True)
        if ok:
            self._save_settings()
            self.lbl_status.setText(f"Đã chuyển sang: {msg}")
            self.eng_timer.setInterval(800)
            self._poll_engine_status()
        else:
            self._select_combo_data(self.cb_mode, tts_engine.get_mode())
            QMessageBox.warning(self, APP_NAME, f"Không đổi được chế độ: {msg}")

    # ------------------------------------------------------------------
    # TRINH DOC, TONG HOP NEN & PHAT AM THANH TRUC TIEP (QtMultimedia)
    # ------------------------------------------------------------------
    def _voice_for(self, sp_key: str) -> tuple[str, str]:
        if self.gdr_on and sp_key != "chung":
            for x in self.speakers:
                if text_tools.norm_speaker_key(x["name"]) == sp_key:
                    return x["voice"], x["tone"]
        return self.cur_voice, self.cur_tone

    def _on_vol_changed(self, v: int):
        self.gplayer.set_volume(v / 100.0)

    def _build_reader(self) -> bool:
        raw_txt = self.ed_src.toPlainText().strip()
        if not raw_txt:
            self.lbl_status.setText("Chưa có văn bản.")
            return False

        # Luu vao bo nho lich su file text da doc
        title = Path(self.cur_file_path).name if self.cur_file_path else ""
        self.history.add(raw_txt, title=title, file_path=self.cur_file_path)

        sp_keys = {text_tools.norm_speaker_key(x["name"]) for x in self.speakers}
        parsed = text_tools.parse_text_with_speakers(raw_txt, self.gdr_on, sp_keys)
        if not parsed["S"]:
            self.lbl_status.setText("Không có câu nào để đọc.")
            return False

        prep = textnorm.prepare(parsed["S"])
        sk = [bool(x["skip"]) for x in prep]
        if all(sk):
            self.lbl_status.setText("Văn bản chỉ toàn ký hiệu (đã bật bỏ qua ký hiệu).")
            return False

        self.sents = parsed["S"]
        self.spk = parsed["K"]
        self.hdr = parsed["H"]
        self.lin = parsed["L"]
        self.sk = sk
        self.chunks, self.pre, self.total_chars = text_tools.build_chunks(self.sents, self.spk, self.sk)
        self.sent_to_chunk = [-1] * len(self.sents)
        for ci, c in enumerate(self.chunks):
            for si in range(c["a"], c["b"] + 1):
                self.sent_to_chunk[si] = ci
        self._reset_load_state()
        self.cur_chunk = 0
        self.cur_sent = 0
        self.prev_highlighted_sent = -1
        self.text_stack.setCurrentIndex(1)
        self.btn_edit.setVisible(True)
        self._populate_reader_doc()
        self._update_progress_ui()
        return True

    def _reset_load_state(self):
        self.build_id += 1
        self.chunk_state = [0] * len(self.chunks)
        self.chunk_pcms.clear()
        self.gplayer.clear_cache()
        self.gplayer.set_total_chunks(len(self.chunks))
        self.waiting_chunk = -1
        self.waiting_frac = 0.0

    def _invalidate_loaded_audio(self):
        if not self.chunks:
            return
        was_playing = self.playing
        self._stop_playback()
        self._reset_load_state()
        for ci in range(len(self.chunks)):
            self._style_chunk(ci)
        self._update_progress_ui()
        if was_playing:
            self._go_chunk(self.cur_chunk, self.cur_sent)

    def _switch_to_editor(self):
        self._stop_playback()
        self.loading_on = False
        self.build_id += 1
        self.sents, self.chunks, self.sent_ranges, self.sent_to_chunk = [], [], [], []
        self.prev_highlighted_sent = -1
        self.text_stack.setCurrentIndex(0)
        self.btn_edit.setVisible(False)
        self.prog_bar.set_progress(0, 0)
        self.lbl_pt1.setText("Chưa có văn bản")
        self.lbl_pt2.setText("")
        self.btn_preload.setText("⬇ Tải trước")

    def _populate_reader_doc(self):
        """Dung QTextDocument 1 LAN DUY NHAT de doi mau vang tuc thi (<0.1ms), khong bao gio setHtml lai."""
        self.reader.clear()
        self.sent_ranges = []
        if not self.sents:
            return

        doc = self.reader.document()
        cur = QTextCursor(doc)
        cur.beginEditBlock()

        bf = QTextBlockFormat()
        bf.setLineHeight(175.0, QTextBlockFormat.ProportionalHeight.value)
        bf.setBottomMargin(4.0)
        cur.setBlockFormat(bf)

        base_font = QFont("Segoe UI", 12)
        sp_name_map = {text_tools.norm_speaker_key(x["name"]): x["name"] for x in self.speakers}

        for i, s in enumerate(self.sents):
            if self.lin[i] and i > 0:
                cur.insertBlock(bf)

            # Prefix nhan vat (neu co) — giu mau rieng, khong doi mau chu khi highlight
            if self.hdr[i]:
                sp_name = sp_name_map.get(self.spk[i], self.spk[i])
                pf = QTextCharFormat()
                pf.setFont(base_font)
                pf.setFontWeight(QFont.Bold)
                pf.setForeground(QBrush(QColor(self._speaker_qcolor(sp_name))))
                pf.setAnchor(True)
                pf.setAnchorHref(f"sent:{i}")
                cur.insertText(f"[{sp_name}] ", pf)

            start_pos = cur.position()
            cf = QTextCharFormat()
            cf.setFont(base_font)
            cf.setAnchor(True)
            cf.setAnchorHref(f"sent:{i}")
            cf.setFontUnderline(False)
            if self.sk[i]:
                cf.setForeground(QBrush(QColor("#94a3b8")))
                cf.setFontStrikeOut(True)
            else:
                cf.setForeground(QBrush(QColor("#1e293b")))
            cur.insertText(s, cf)
            end_pos = cur.position()
            self.sent_ranges.append((start_pos, end_pos))

            # Dau cach giua cac cau (khong boi nen)
            sp_fmt = QTextCharFormat()
            sp_fmt.setFont(base_font)
            cur.insertText(" ", sp_fmt)

        cur.endEditBlock()

    @staticmethod
    def _speaker_qcolor(name: str) -> QColor:
        k = text_tools.norm_speaker_key(name)
        h = 0
        for ch in k:
            h = (h * 31 + ord(ch)) % 360
        return QColor.fromHsl(h, int(255 * 0.60), int(255 * 0.36))

    def _style_sentence(self, si: int):
        """Cap nhat mau nen/chu cho DUNG 1 cau bang QTextCursor (khong load lai DOM, 0ms giat)."""
        if si < 0 or si >= len(self.sent_ranges):
            return
        start, end = self.sent_ranges[si]
        ci = self.sent_to_chunk[si] if si < len(self.sent_to_chunk) else -1
        cst = self.chunk_state[ci] if 0 <= ci < len(self.chunk_state) else 0

        cf = QTextCharFormat()
        if self.sk[si]:
            cf.setForeground(QBrush(QColor("#94a3b8")))
            cf.setBackground(QBrush(Qt.transparent))
        elif si == self.cur_sent and (self.playing or self.cur_sent > 0):
            cf.setForeground(QBrush(QColor("#0f172a")))
            cf.setBackground(QBrush(QColor("#fef08a")))  # vang dang doc
        elif si < self.cur_sent:
            cf.setForeground(QBrush(QColor("#64748b")))
            cf.setBackground(QBrush(QColor("#ecfdf5") if cst == 2 else Qt.transparent))
        elif cst == 2:
            cf.setForeground(QBrush(QColor("#1e293b")))
            cf.setBackground(QBrush(QColor("#dcfce7")))  # xanh nhat da tai
        elif cst == 1:
            cf.setForeground(QBrush(QColor("#1e293b")))
            cf.setBackground(QBrush(QColor("#eff6ff")))  # xanh duong nhat dang tai
        elif cst == 3:
            cf.setForeground(QBrush(QColor("#991b1b")))
            cf.setBackground(QBrush(QColor("#fee2e2")))  # do nhat loi
        else:
            cf.setForeground(QBrush(QColor("#1e293b")))
            cf.setBackground(QBrush(Qt.transparent))

        cur = QTextCursor(self.reader.document())
        cur.setPosition(start)
        cur.setPosition(end, QTextCursor.KeepAnchor)
        cur.mergeCharFormat(cf)

    def _style_chunk(self, ci: int):
        if ci < 0 or ci >= len(self.chunks):
            return
        c = self.chunks[ci]
        for si in range(c["a"], c["b"] + 1):
            self._style_sentence(si)

    def _set_current_sent(self, new_sent: int, scroll: bool = True):
        """Nhay highlight vang sang cau moi chi sua dung cau thay doi, khong ngat am thanh."""
        old = self.prev_highlighted_sent
        self.cur_sent = new_sent
        self.prev_highlighted_sent = new_sent

        if old < 0:
            for si in range(0, min(len(self.sents), new_sent + 1)):
                self._style_sentence(si)
        elif abs(new_sent - old) <= 4:
            lo, hi = min(old, new_sent), max(old, new_sent)
            for si in range(lo, hi + 1):
                self._style_sentence(si)
        else:
            lo, hi = min(old, new_sent), max(old, new_sent)
            for si in range(lo, hi + 1):
                self._style_sentence(si)

        if scroll and 0 <= new_sent < len(self.sent_ranges):
            self._scroll_to_sent_smooth(new_sent)

    def _scroll_to_sent_smooth(self, si: int):
        start, _ = self.sent_ranges[si]
        cur = QTextCursor(self.reader.document())
        cur.setPosition(start)
        rect = self.reader.cursorRect(cur)
        vh = self.reader.viewport().height()
        # Chi cuon nhe khi cau sap vuot ra khoi vung nhin thay (khong giat man hinh)
        if rect.top() < 16 or rect.bottom() > vh - 36:
            sb = self.reader.verticalScrollBar()
            target = sb.value() + rect.top() - int(vh * 0.32)
            sb.setValue(max(sb.minimum(), min(sb.maximum(), target)))

    def _on_reader_anchor(self, url: QUrl):
        s = url.toString()
        if s.startswith("sent:"):
            try:
                si = int(s.split(":", 1)[1])
                ci = self._chunk_of_sent(si)
                if ci >= 0:
                    self._go_chunk(ci, si)
            except Exception:
                pass

    def _chunk_of_sent(self, si: int) -> int:
        if 0 <= si < len(self.sent_to_chunk):
            return self.sent_to_chunk[si]
        return -1

    def _pump_workers(self):
        if not self.loading_on or not self.chunks:
            return
        max_w = 2 if tts_engine.is_gpu_active() else 1
        while self.active_workers < max_w:
            nxt = -1
            for k in range(self.cur_chunk, len(self.chunks)):
                if self.chunk_state[k] == 0:
                    nxt = k
                    break
            if nxt < 0:
                if not self.playing:
                    for k in range(0, self.cur_chunk):
                        if self.chunk_state[k] == 0:
                            nxt = k
                            break
            if nxt < 0:
                return
            self._start_chunk_worker(nxt)

    def _start_chunk_worker(self, ci: int):
        self.chunk_state[ci] = 1
        self.active_workers += 1
        bid = self.build_id
        c = self.chunks[ci]
        vid, tone = self._voice_for(c["sp"])
        txt = c["text"]
        self._style_chunk(ci)

        def _work():
            try:
                mp3 = core_srv.get_audio(txt, vid, tone=tone, speed=1.0, raw=False)
                pcm = audio_stream.decode_mp3_to_float32(mp3, sr=audio_stream.STREAM_SR)
                self.sig.chunkReady.emit(bid, ci, pcm)
            except Exception as e:
                self.sig.chunkError.emit(bid, ci, str(e))

        threading.Thread(target=_work, daemon=True).start()

    def _on_chunk_ready(self, bid: int, ci: int, pcm):
        self.active_workers = max(0, self.active_workers - 1)
        if bid != self.build_id:
            return
        self.chunk_state[ci] = 2
        self.chunk_pcms[ci] = pcm
        self.gplayer.register_chunk_pcm(ci, pcm)
        self._style_chunk(ci)
        self._update_progress_ui()
        if self.playing and self.waiting_chunk == ci:
            wf = self.waiting_frac
            self.waiting_chunk = -1
            self.waiting_frac = 0.0
            self.gplayer.start_from(ci, self.cur_rate, start_frac=wf)
            self.lbl_status.setText(f"Đang đọc đoạn {ci+1}/{len(self.chunks)}")
        self._pump_workers()

    def _on_chunk_error(self, bid: int, ci: int, msg: str):
        self.active_workers = max(0, self.active_workers - 1)
        if bid != self.build_id:
            return
        self.chunk_state[ci] = 3
        self.lbl_status.setText(f"Lỗi đoạn {ci+1}: {msg}")
        self._style_chunk(ci)
        if self.playing and self.waiting_chunk == ci:
            self._stop_playback()
        self._pump_workers()

    def _sent_frac_in_chunk(self, ci: int, sent_idx: int) -> float:
        c = self.chunks[ci]
        tot = sum(0 if self.sk[k] else len(self.sents[k]) for k in range(c["a"], c["b"] + 1))
        if tot <= 0 or sent_idx <= c["a"]:
            return 0.0
        before = sum(0 if self.sk[k] else len(self.sents[k]) for k in range(c["a"], min(sent_idx, c["b"] + 1)))
        return max(0.0, min(0.95, before / tot))

    def _go_chunk(self, ci: int, sent_idx: int | None = None):
        if ci < 0 or ci >= len(self.chunks):
            self._stop_playback()
            self.cur_chunk = 0
            self._set_current_sent(0, scroll=True)
            self.lbl_status.setText("Đã đọc xong.")
            return
        self.cur_chunk = ci
        target_sent = sent_idx if sent_idx is not None else self.chunks[ci]["a"]
        start_frac = self._sent_frac_in_chunk(ci, target_sent)
        self.playing = True
        self.loading_on = True
        self.btn_play.setText("⏸ Tạm dừng")
        self.gplayer.stop()
        self._set_current_sent(target_sent, scroll=True)

        if self.chunk_state[ci] == 2 and ci in self.chunk_pcms:
            self.waiting_chunk = -1
            self.waiting_frac = 0.0
            self.gplayer.start_from(ci, self.cur_rate, start_frac=start_frac)
            self.lbl_status.setText(f"Đang đọc đoạn {ci+1}/{len(self.chunks)}")
            self._pump_workers()
        else:
            if self.chunk_state[ci] == 3:
                self.chunk_state[ci] = 0
            self.waiting_chunk = ci
            self.waiting_frac = start_frac
            self.lbl_status.setText(f"Đang tạo đoạn {ci+1}/{len(self.chunks)}…")
            self._pump_workers()

    def _on_stream_chunk_changed(self, ci: int):
        if not self.playing or ci < 0 or ci >= len(self.chunks):
            return
        self.cur_chunk = ci
        self.lbl_status.setText(f"Đang đọc đoạn {ci+1}/{len(self.chunks)}")
        self._pump_workers()

    def _on_stream_buffering(self, is_buf: bool, wait_ci: int):
        if not self.playing:
            return
        if is_buf and 0 <= wait_ci < len(self.chunks):
            self.lbl_status.setText(f"Đang chờ tạo đoạn {wait_ci+1}/{len(self.chunks)}…")
            self._pump_workers()
        else:
            self.lbl_status.setText(f"Đang đọc đoạn {self.cur_chunk+1}/{len(self.chunks)}")

    def _on_stream_finished(self):
        self._stop_playback()
        self.cur_chunk = 0
        self._set_current_sent(0, scroll=True)
        self._update_progress_ui()
        self.lbl_status.setText("Đã đọc xong.")

    def _on_stream_pos(self, ci: int, frac: float):
        if not self.playing or not self.chunks or ci < 0 or ci >= len(self.chunks):
            return
        self.cur_chunk = ci
        c = self.chunks[ci]
        tot = sum(0 if self.sk[k] else len(self.sents[k]) for k in range(c["a"], c["b"] + 1))
        if tot > 0:
            f = frac * tot
            s = c["a"]
            while s < c["b"] and f >= (0 if self.sk[s] else len(self.sents[s])):
                f -= (0 if self.sk[s] else len(self.sents[s]))
                s += 1
            if s != self.cur_sent:
                self._set_current_sent(s, scroll=True)
        self._update_progress_ui(frac)

    def _update_progress_ui(self, chunk_frac: float = 0.0):
        if not self.chunks or self.total_chars <= 0:
            return
        loaded_chars = sum(c["n"] for k, c in enumerate(self.chunks) if self.chunk_state[k] == 2)
        c = self.chunks[self.cur_chunk]
        pos_chars = self.pre[c["a"]] + chunk_frac * c["n"]
        self.prog_bar.set_progress(loaded_chars / self.total_chars, pos_chars / self.total_chars)
        n_ok = sum(1 for x in self.chunk_state if x == 2)
        pct_ld = int(round(100 * loaded_chars / self.total_chars))
        pct_pl = int(round(100 * min(pos_chars, self.total_chars) / self.total_chars))
        rem_s = max(0, int((self.total_chars - pos_chars) / max(1.0, self.base_cps * self.cur_rate)))
        self.lbl_pt1.setText(f"Đã tạo {pct_ld}% ({n_ok}/{len(self.chunks)} đoạn) · Đã đọc {pct_pl}%")
        self.lbl_pt2.setText(f"Còn ~{rem_s // 60}:{rem_s % 60:02d}")

        if n_ok == len(self.chunks):
            self.btn_preload.setText("✓ Đã tạo xong")
        elif self.loading_on:
            self.btn_preload.setText(f"⏸ Đang tạo {n_ok}/{len(self.chunks)}")
        else:
            self.btn_preload.setText("⬇ Tải trước")

    def _toggle_play(self):
        if self.playing:
            self.playing = False
            self.gplayer.pause()
            self.btn_play.setText("▶ Đọc")
            self.lbl_status.setText("Tạm dừng.")
            return
        if self.text_stack.currentIndex() == 0 or not self.chunks:
            if not self._build_reader():
                return
            self._go_chunk(0)
            return
        if self.gplayer.is_paused():
            self.playing = True
            self.gplayer.resume()
            self.btn_play.setText("⏸ Tạm dừng")
            self.lbl_status.setText(f"Đang đọc đoạn {self.cur_chunk+1}/{len(self.chunks)}")
        else:
            self._go_chunk(self.cur_chunk, self.cur_sent)

    def _stop_playback(self):
        self.playing = False
        self.waiting_chunk = -1
        self.waiting_frac = 0.0
        self.gplayer.stop()
        self.btn_play.setText("▶ Đọc")

    def _toggle_preload(self):
        if self.text_stack.currentIndex() == 0 or not self.chunks:
            if not self._build_reader():
                return
        if all(x == 2 for x in self.chunk_state):
            self.lbl_status.setText("Đã tạo xong toàn bộ.")
            return
        if self.loading_on and not self.playing:
            self.loading_on = False
            self.lbl_status.setText("Đã dừng tải trước.")
            self._update_progress_ui()
            return
        for k, st in enumerate(self.chunk_state):
            if st == 3:
                self.chunk_state[k] = 0
        self.loading_on = True
        self.lbl_status.setText("Đang tạo trước âm thanh cục bộ…")
        self._pump_workers()
        self._update_progress_ui()

    def _prev_sent(self):
        if self.sents and self.cur_sent > 0:
            si = self.cur_sent - 1
            self._go_chunk(self._chunk_of_sent(si), si)

    def _next_sent(self):
        if self.sents and self.cur_sent < len(self.sents) - 1:
            si = self.cur_sent + 1
            self._go_chunk(self._chunk_of_sent(si), si)

    def _on_seek_fraction(self, frac: float):
        if not self.chunks or self.total_chars <= 0:
            return
        target = frac * self.total_chars
        si = 0
        while si < len(self.sents) - 1 and self.pre[si + 1] <= target:
            si += 1
        self._go_chunk(self._chunk_of_sent(si), si)

    def _on_rate_changed(self, val: int):
        self.cur_rate = val / 100.0
        self.lbl_rate.setText(f"{self.cur_rate:.2f}x")
        self._rate_timer.start()
        self._save_settings()

    # ------------------------------------------------------------------
    # TAB 4: XUAT MP3 (GPU Static Batching)
    # ------------------------------------------------------------------
    def _start_export_mp3(self):
        if self.exporting:
            return
        txt = self.ed_src.toPlainText().strip()
        if not txt:
            self.lbl_exp_st.setText("Chưa có văn bản để xuất MP3.")
            return
        speed = round(self.sp_espeed.value(), 2)
        exact = self.chk_reuse.isChecked() and abs(speed - 1.0) < 0.005

        sp_keys = {text_tools.norm_speaker_key(x["name"]) for x in self.speakers}
        parsed = text_tools.parse_text_with_speakers(txt, self.gdr_on, sp_keys)
        if not parsed["S"]:
            self.lbl_exp_st.setText("Không có nội dung đọc được.")
            return
        prep = textnorm.prepare(parsed["S"])
        sk = [bool(x["skip"]) for x in prep]
        if all(sk):
            self.lbl_exp_st.setText("Văn bản chỉ toàn ký hiệu.")
            return

        if exact:
            chunks, _, _ = text_tools.build_chunks(parsed["S"], parsed["K"], sk)
            segs = [(c["text"], *self._voice_for(c["sp"])) for c in chunks]
        else:
            segs = []
            for i, s in enumerate(parsed["S"]):
                if sk[i]:
                    continue
                vid, tone = self._voice_for(parsed["K"][i])
                if segs and segs[-1][1] == vid and segs[-1][2] == tone:
                    segs[-1] = (segs[-1][0] + " " + s, vid, tone)
                else:
                    segs.append((s, vid, tone))

        tasks = []
        for seg_txt, vid, tone in segs:
            for c in ([seg_txt] if exact else core_srv.split_chunks(seg_txt, 240)):
                tasks.append((c, vid, tone, speed))

        self.exporting = True
        self.export_cancel = False
        self.export_file_path = ""
        self.btn_make_mp3.setEnabled(False)
        self.btn_cancel_mp3.setVisible(True)
        self.btn_save_mp3.setEnabled(False)
        self.btn_play_mp3.setEnabled(False)
        self.btn_send_comic.setEnabled(False)
        self.exp_prog.setMaximum(max(1, len(tasks)))
        self.exp_prog.setValue(0)
        self.lbl_exp_st.setText(f"Đang xuất {len(tasks)} đoạn ({tts_engine.get_mode()})…")

        def _work():
            t0 = time.perf_counter()
            done = [0]
            cached = sum(1 for t in tasks if core_srv.cache_has(*t)) if exact else 0
            try:
                out_parts = []
                i = 0
                while i < len(tasks):
                    if self.export_cancel:
                        raise RuntimeError("Đã hủy")
                    _, vid, tone, spd = tasks[i]
                    j = i + 1
                    while j < len(tasks) and tasks[j][1] == vid and tasks[j][2] == tone and tasks[j][3] == spd:
                        j += 1
                    g_txts = [tasks[k][0] for k in range(i, j)]

                    def _prog(n):
                        done[0] += n
                        self.sig.exportProgress.emit(done[0], len(tasks), cached)

                    mp3s = core_srv.get_audio_batch(
                        g_txts, vid, tone=tone, speed=spd, raw=False,
                        on_progress=_prog, cancel_check=lambda: self.export_cancel
                    )
                    out_parts.extend(mp3s)
                    i = j

                data = b"".join(out_parts)
                out_dir = ROOT / "output"
                out_dir.mkdir(exist_ok=True)
                fpath = out_dir / f"docviet_{uuid.uuid4().hex[:10]}_{speed}x.mp3"
                fpath.write_bytes(data)
                dt = time.perf_counter() - t0
                mb = len(data) / (1024 * 1024)
                self.sig.exportDone.emit(True, str(fpath), f"Xong {len(tasks)} đoạn trong {dt:.1f}s ({mb:.2f} MB). Bản sao: {fpath}")
            except Exception as e:
                self.sig.exportDone.emit(False, "", str(e))

        threading.Thread(target=_work, daemon=True).start()

    def _cancel_export_mp3(self):
        self.export_cancel = True
        self.lbl_exp_st.setText("Đang hủy…")

    def _on_export_progress(self, done: int, total: int, cached: int):
        self.exp_prog.setMaximum(max(1, total))
        self.exp_prog.setValue(done)
        extra = f" (dùng lại {cached} đoạn cache)" if cached else ""
        self.lbl_exp_st.setText(f"Đang xuất {done}/{total} đoạn{extra}…")

    def _on_export_done(self, ok: bool, fpath: str, msg: str):
        self.exporting = False
        self.btn_make_mp3.setEnabled(True)
        self.btn_cancel_mp3.setVisible(False)
        if ok:
            self.export_file_path = fpath
            self.btn_save_mp3.setEnabled(True)
            self.btn_save_mp3.setObjectName("SuccessBtn")
            self.btn_save_mp3.style().unpolish(self.btn_save_mp3)
            self.btn_save_mp3.style().polish(self.btn_save_mp3)
            self.btn_play_mp3.setEnabled(True)
            self.btn_send_comic.setEnabled(True)
            self.btn_send_comic.setObjectName("PrimaryBtn")
            self.btn_send_comic.style().unpolish(self.btn_send_comic)
            self.btn_send_comic.style().polish(self.btn_send_comic)
            self.lbl_exp_st.setText(msg)
        else:
            self.lbl_exp_st.setText(f"Lỗi xuất MP3: {msg}")

    def _save_exported_mp3(self):
        if not self.export_file_path or not Path(self.export_file_path).exists():
            return
        fp, _ = QFileDialog.getSaveFileName(self, "Lưu file MP3", Path(self.export_file_path).name, "MP3 (*.mp3)")
        if fp:
            shutil.copy2(self.export_file_path, fp)
            self.export_file_path = fp
            self.lbl_exp_st.setText(f"Đã lưu thành công: {fp}")

    def _send_to_comic_editor(self):
        if not self.export_file_path or not Path(self.export_file_path).is_file():
            QMessageBox.warning(self, APP_NAME, "Hãy tạo file MP3 trước khi chuyển sang nZ ComicVideoEditor.")
            return
        aud_p = Path(self.export_file_path)
        script_txt = self.ed_src.toPlainText().strip()
        script_p = ""
        if script_txt:
            cand = aud_p.with_name(f"{aud_p.stem}_kichban.txt")
            try:
                cand.write_text(script_txt, encoding="utf-8")
                script_p = str(cand)
            except OSError:
                if self.cur_file_path and Path(self.cur_file_path).is_file():
                    script_p = self.cur_file_path
        elif self.cur_file_path and Path(self.cur_file_path).is_file():
            script_p = self.cur_file_path

        ok, msg = nz_handoff.launch_handoff("comic_video_editor", {
            "audio_path": str(aud_p),
            "script_path": script_p,
            "title": aud_p.stem,
            "source_app": APP_NAME,
        })
        if not ok:
            QMessageBox.warning(self, APP_NAME, msg)
            return
        self.lbl_exp_st.setText(f"✓ {msg}")
        if self.chk_close_after_send.isChecked():
            if getattr(self, "export_dlg", None) is not None:
                self.export_dlg.close()
            QTimer.singleShot(250, self.close)

    def _pick_open_nzm_project(self):
        d = QFileDialog.getExistingDirectory(self, "Mở gói dự án *.nzmproject", str(self.nzm_project_dir or ""))
        if d:
            self.open_nzm_project(d)

    def _pick_save_nzm_project(self):
        if self.nzm_project_dir is not None:
            self.save_nzm_project(self.nzm_project_dir)
            return
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục gói *.nzmproject để lưu", "")
        if d:
            self.save_nzm_project(d)

    def open_nzm_project(self, project_dir: str | Path) -> bool:
        import nzm_project_bridge
        from nz_media_sdk.project import PROJECT_FILENAME, NzmProject

        pdir = Path(project_dir)
        if pdir.name == PROJECT_FILENAME:
            pdir = pdir.parent
        proj = NzmProject.open(pdir)
        self.nzm_project_dir = pdir
        self._nzm_segment_ids = [str(s["id"]) for s in proj.segments]

        lines: list[str] = []
        for seg in proj.segments:
            txt = str(seg.get("dst_text") or seg.get("src_text") or "").strip()
            if not txt:
                continue
            spk = str(seg.get("speaker") or "").strip()
            lines.append(f"({spk}) {txt}" if spk else txt)
        if lines:
            self.ed_src.setPlainText("\n".join(lines))

        for cid, ch in (proj.characters or {}).items():
            if not isinstance(ch, dict):
                continue
            nm = str(ch.get("name") or cid).strip()
            vid = tts_engine.resolve_voice_id(str(ch.get("voice_id") or "")) or "mai_anh"
            tone = str(ch.get("tone") or "goc").lower()
            if tone not in tts_engine.TONES:
                tone = "goc"
            if nm and not any(text_tools.norm_speaker_key(x["name"]) == text_tools.norm_speaker_key(nm) for x in self.speakers):
                self.speakers.append({"name": nm, "voice": vid, "tone": tone})

        pending = nzm_project_bridge.pending_tts_segments(pdir)
        self.setWindowTitle(f"{APP_NAME} — {proj.name} ({pdir.name})")
        self.lbl_status.setText(f"Đã mở {pdir.name}: {len(proj.segments)} câu ({len(pending)} câu cần tạo giọng).")
        return True

    def save_nzm_project(self, project_dir: str | Path | None = None, *, synth_fn=None) -> Path | None:
        import re
        import nzm_project_bridge
        from nz_media_sdk.project import PROJECT_FILENAME, NzmProject

        target = Path(project_dir) if project_dir is not None else self.nzm_project_dir
        if target is None:
            return None
        if target.name == PROJECT_FILENAME:
            target = target.parent

        proj = NzmProject.open(target) if (target / PROJECT_FILENAME).is_file() else NzmProject.create(target)
        raw_lines = [ln.strip() for ln in self.ed_src.toPlainText().splitlines() if ln.strip()]
        spk_re = re.compile(r"^\(([^)]+)\)\s*(.+)$")

        with proj.lock():
            for idx, raw_ln in enumerate(raw_lines):
                m = spk_re.match(raw_ln)
                spk = m.group(1).strip() if m else ""
                txt = m.group(2).strip() if m else raw_ln
                if idx < len(self._nzm_segment_ids):
                    sid = self._nzm_segment_ids[idx]
                    seg = proj._find_segment(sid)
                    if spk and spk != seg.get("speaker", ""):
                        seg["speaker"] = spk
                        seg.setdefault("hashes", {})["voice"] = ""
                    proj.update_segment_text(sid, dst_text=txt)
                elif idx < len(proj.segments):
                    sid = str(proj.segments[idx]["id"])
                    if spk:
                        proj.segments[idx]["speaker"] = spk
                    proj.update_segment_text(sid, dst_text=txt)
                else:
                    new_id = f"seg_{len(proj.segments)}"
                    start_t = float(proj.segments[-1]["end"]) + 0.1 if proj.segments else 0.0
                    proj.segments.append({
                        "id": new_id,
                        "start": round(start_t, 2),
                        "end": round(start_t + 2.5, 2),
                        "speaker": spk,
                        "src_text": txt,
                        "dst_text": txt,
                        "voice_file": "",
                        "viseme_file": "",
                        "scene_id": proj.scenes[0]["id"] if proj.scenes else "",
                        "hashes": {},
                    })
                    self._nzm_segment_ids.append(new_id)
            saved = proj.save()

        if synth_fn is not None:
            nzm_project_bridge.synthesize_dirty_segments(target, synth_fn=synth_fn)
        self.nzm_project_dir = target
        self.lbl_status.setText(f"Đã lưu thay đổi vào {target.name}")
        return saved

    def apply_handoff(self, data: dict):
        """Tự động nạp văn bản hoặc gói `*.nzmproject/` được bàn giao từ nZ SQL 2 hoặc ứng dụng khác."""
        if not data:
            return
        p_raw = str(data.get("project_path") or "").strip()
        if p_raw and (p_raw.endswith(".nzmproject") or Path(p_raw).is_dir() or Path(p_raw).name == "project.json"):
            self.open_nzm_project(p_raw)
            return
        txt = str(data.get("text") or "").strip()
        tfile = str(data.get("text_file") or "").strip()
        if not txt and tfile and Path(tfile).is_file():
            try:
                txt = Path(tfile).read_text(encoding="utf-8-sig", errors="replace").strip()
            except OSError:
                txt = ""
        if txt:
            self.ed_src.setPlainText(txt)
            if tfile and Path(tfile).is_file():
                self.cur_file_path = tfile
            src_app = data.get("source_app") or "nZ System"
            title = data.get("title") or ""
            self.setWindowTitle(f"{APP_NAME} — Nhận từ {src_app}" + (f" ({title})" if title else ""))

    def _play_exported_mp3(self):
        if self.export_file_path and Path(self.export_file_path).exists():
            self._play_preview_file(self.export_file_path)

    # ------------------------------------------------------------------
    # Phim tat
    # ------------------------------------------------------------------
    def _bind_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+O"), self).activated.connect(self._open_text_file)
        QShortcut(QKeySequence("Ctrl+H"), self).activated.connect(self._open_history)

    def keyPressEvent(self, ev):
        if not isinstance(self.focusWidget(), (QPlainTextEdit, QLineEdit)):
            if ev.key() == Qt.Key_Space:
                self._toggle_play()
                return
            if ev.key() == Qt.Key_Left:
                self._prev_sent()
                return
            if ev.key() == Qt.Key_Right:
                self._next_sent()
                return
        super().keyPressEvent(ev)

    def closeEvent(self, ev):
        self._stop_playback()
        self.prev_player.stop()
        self._save_settings()
        super().closeEvent(ev)


def run_app(selftest: bool = False, handoff_data: dict | None = None) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(APP_QSS)
    win = MainWindow()
    hdata = handoff_data if handoff_data is not None else nz_handoff.parse_handoff_from_argv()
    if hdata:
        win.apply_handoff(hdata)
    win.show()

    if selftest:
        res = {}

        def _check():
            res["title"] = win.windowTitle()
            res["voices"] = len(tts_engine.list_all_voices())
            res["favorites"] = len(win.favorites)
            res["speakers"] = len(win.speakers)
            res["menu_tabs"] = len(win.menu_btns)
            res["panel_hidden_initially"] = not win.panel_host.isVisible()
            # Test mo tab Giong doc -> chuyen tab Phan biet -> thu gon
            win.menu_btns[0].click()
            res["tab0_open"] = win.panel_host.isVisible() and win.stack.currentIndex() == 0
            win.menu_btns[1].click()
            res["tab1_open"] = win.panel_host.isVisible() and win.stack.currentIndex() == 1 and not win.menu_btns[0].isChecked()
            win.menu_btns[1].click()
            res["tab_hidden_again"] = not win.panel_host.isVisible()
            print("QT_SELFTEST", res, flush=True)
            win.close()
            app.quit()

        QTimer.singleShot(1200, _check)
        app.exec()
        ok = (
            res.get("title") == APP_NAME
            and res.get("voices", 0) >= 18
            and res.get("panel_hidden_initially")
            and res.get("tab0_open")
            and res.get("tab1_open")
            and res.get("tab_hidden_again")
        )
        return 0 if ok else 2

    return app.exec()


if __name__ == "__main__":
    sys.exit(run_app("--selftest" in sys.argv))
