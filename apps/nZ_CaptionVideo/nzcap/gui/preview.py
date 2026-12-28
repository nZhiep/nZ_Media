"""Khung xem trước: video (Qt Multimedia) + lớp chữ do libass của ffmpeg vẽ.

Lớp chữ được vẽ bằng ĐÚNG bộ lọc `ass` mà lúc xuất dùng, trên nền trong suốt → xem trước = kết quả xuất.
- Đang dừng / kéo chữ: vẽ 1 khung (one-shot).
- Đang phát: một tiến trình ffmpeg phát luồng khung chữ 25 hình/giây từ vị trí hiện tại.
"""
from __future__ import annotations

import collections
import os
import shutil
import subprocess
import tempfile
import threading

from PySide6.QtCore import QObject, QPointF, QRectF, QSizeF, Qt, QTimer, Signal, QUrl
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import (QGraphicsPixmapItem, QGraphicsScene, QGraphicsSimpleTextItem,
                               QGraphicsView)

from .. import media

FPS = 25
MAX_W = 1280      # lớp chữ vẽ tối đa rộng 1280px rồi co theo khung xem


class OverlayEngine(QObject):
    """Vẽ lớp chữ trong suốt bằng ffmpeg + libass."""
    still_ready = Signal(int, QImage)          # (phiên bản, ảnh)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tmp = tempfile.mkdtemp(prefix="nzcap_prev_")
        self.version = 0
        self.ass_file = ""
        self.w, self.h = 640, 360
        self._stream_proc: subprocess.Popen | None = None
        self._stream_thread: threading.Thread | None = None
        self._frames: collections.deque = collections.deque()
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self.stream_t0 = -1.0
        self._still_busy = False
        self._still_pending: float | None = None

    # ---------- cấu hình ----------
    def set_canvas(self, video_w: int, video_h: int) -> None:
        k = min(1.0, MAX_W / max(1, video_w))
        self.w = max(2, int(video_w * k) // 2 * 2)
        self.h = max(2, int(video_h * k) // 2 * 2)

    def set_ass(self, text: str) -> None:
        """Cập nhật nội dung ASS (mỗi lần một file mới để ffmpeg đang chạy không đọc nhầm)."""
        self.version += 1
        name = f"sub{self.version}.ass"
        with open(os.path.join(self.tmp, name), "w", encoding="utf-8") as f:
            f.write(text)
        old = self.ass_file
        self.ass_file = name
        if old and old != name:
            try:
                os.remove(os.path.join(self.tmp, old))
            except OSError:
                pass

    def _cmd(self, t: float, frames: int | None) -> list[str]:
        vf = (f"color=c=black@0.0:s={self.w}x{self.h}:r={FPS},format=rgba,"
              f"setpts=PTS+{t:.3f}/TB,ass={self.ass_file}:alpha=1")
        cmd = [media.ffmpeg_exe(), "-v", "error", "-nostdin", "-f", "lavfi", "-i", vf]
        if frames:
            cmd += ["-frames:v", str(frames)]
        return cmd + ["-f", "rawvideo", "-pix_fmt", "rgba", "-"]

    # ---------- 1 khung ----------
    def request_still(self, t: float) -> None:
        if not self.ass_file:
            return
        if self._still_busy:
            self._still_pending = t      # chỉ giữ yêu cầu mới nhất
            return
        self._still_busy = True
        threading.Thread(target=self._still_job, args=(t, self.version), daemon=True).start()

    def _still_job(self, t: float, version: int) -> None:
        try:
            r = subprocess.run(self._cmd(t, 1), cwd=self.tmp, capture_output=True,
                               creationflags=media.CREATE_NO_WINDOW, timeout=20)
            n = self.w * self.h * 4
            if len(r.stdout) >= n:
                img = QImage(r.stdout[:n], self.w, self.h, self.w * 4,
                             QImage.Format.Format_RGBA8888).copy()
                self.still_ready.emit(version, img)
        except Exception:
            pass
        finally:
            self._still_busy = False
            nxt, self._still_pending = self._still_pending, None
            if nxt is not None:
                self.request_still(nxt)

    # ---------- luồng khi đang phát ----------
    def start_stream(self, t: float) -> None:
        self.stop_stream()
        if not self.ass_file:
            return
        self.stream_t0 = t
        proc = subprocess.Popen(self._cmd(t, None), cwd=self.tmp, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, creationflags=media.CREATE_NO_WINDOW)
        self._stream_proc = proc
        th = threading.Thread(target=self._reader, args=(proc, t, self.w, self.h), daemon=True)
        self._stream_thread = th
        th.start()

    def _reader(self, proc: subprocess.Popen, t0: float, w: int, h: int) -> None:
        n = w * h * 4
        i = 0
        assert proc.stdout is not None
        while True:
            buf = proc.stdout.read(n)
            if not buf or len(buf) < n:
                break
            img = QImage(buf, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
            with self._cond:
                if self._stream_proc is not proc:
                    break
                while len(self._frames) >= FPS * 2 and self._stream_proc is proc:
                    self._cond.wait(0.2)    # đã đủ 2 giây phía trước → chờ
                self._frames.append((t0 + i / FPS, img))
            i += 1

    def frame_at(self, t: float) -> QImage | None:
        """Khung chữ cho thời điểm t (bỏ các khung cũ hơn)."""
        with self._cond:
            best = None
            while self._frames and self._frames[0][0] <= t + 0.5 / FPS:
                best = self._frames.popleft()[1]
            self._cond.notify_all()
            return best

    def stream_covers(self, t: float) -> bool:
        with self._lock:
            if self._stream_proc is None or t < self.stream_t0 - 0.05:
                return False
            if self._frames and t > self._frames[-1][0] + 3.0:
                return False
            return True

    def stop_stream(self) -> None:
        with self._cond:
            proc, self._stream_proc = self._stream_proc, None
            self._frames.clear()
            self._cond.notify_all()
        if proc:
            try:
                proc.kill()
            except Exception:
                pass

    def close(self) -> None:
        self.stop_stream()
        shutil.rmtree(self.tmp, ignore_errors=True)


class PreviewView(QGraphicsView):
    """Video + lớp chữ. Kéo chuột trên khung hình để đặt vị trí chữ."""
    position_dragged = Signal(float, float)    # (x%, y%)
    files_dropped = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setBackgroundBrush(QColor("#0d0f14"))
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)

        self.video_item = QGraphicsVideoItem()
        self.video_item.setAspectRatioMode(Qt.AspectRatioMode.IgnoreAspectRatio)
        self.scene().addItem(self.video_item)
        self.overlay = QGraphicsPixmapItem()
        self.overlay.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.overlay.setZValue(1)
        self.scene().addItem(self.overlay)
        self.hint = QGraphicsSimpleTextItem("Kéo thả video vào đây\nhoặc bấm  “Mở video”")
        f = QFont()
        f.setPointSize(15)
        self.hint.setFont(f)
        self.hint.setBrush(QColor("#7d8799"))
        self.scene().addItem(self.hint)

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video_item)
        self.player.mediaStatusChanged.connect(self._on_status)
        self._prime = False

        self.vw, self.vh = 16, 9
        self.rect_v = QRectF()
        self._dragging = False
        self._drag_timer = QTimer(self, singleShot=True, interval=60)
        self._drag_pt: QPointF | None = None
        self.priming = False
        self._drag_timer.timeout.connect(self._emit_drag)

    # ---------- nạp ----------
    def load(self, path: str, w: int, h: int) -> None:
        self.vw, self.vh = max(1, w), max(1, h)
        self.hint.setVisible(False)
        self.overlay.setPixmap(QPixmap())
        self._prime = True
        self.player.setSource(QUrl.fromLocalFile(path))
        self._layout()

    def _on_status(self, st) -> None:
        """Qt không vẽ khung hình đầu khi chưa phát → phát tắt tiếng 1 nhịp rồi dừng để hiện hình."""
        if st == QMediaPlayer.MediaStatus.LoadedMedia and self._prime:
            self._prime = False
            self.priming = True
            self.audio.setMuted(True)
            self.player.play()
            QTimer.singleShot(120, self._end_prime)

    def _end_prime(self) -> None:
        self.player.pause()
        self.player.setPosition(0)
        self.audio.setMuted(False)
        self.priming = False

    def set_overlay(self, img: QImage | None) -> None:
        if img is None:
            return
        self.overlay.setPixmap(QPixmap.fromImage(img))
        self._fit_overlay()

    def clear_overlay(self) -> None:
        self.overlay.setPixmap(QPixmap())

    # ---------- bố cục ----------
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._layout()

    def _layout(self) -> None:
        vp = self.viewport().rect()
        self.scene().setSceneRect(0, 0, vp.width(), vp.height())
        k = min(vp.width() / self.vw, vp.height() / self.vh)
        w, h = self.vw * k, self.vh * k
        self.rect_v = QRectF((vp.width() - w) / 2, (vp.height() - h) / 2, w, h)
        self.video_item.setPos(self.rect_v.topLeft())
        self.video_item.setSize(QSizeF(w, h))
        self._fit_overlay()
        hb = self.hint.boundingRect()
        self.hint.setPos((vp.width() - hb.width()) / 2, (vp.height() - hb.height()) / 2)

    def _fit_overlay(self) -> None:
        pm = self.overlay.pixmap()
        if pm.isNull() or self.rect_v.isEmpty():
            return
        self.overlay.setScale(self.rect_v.width() / pm.width())
        self.overlay.setPos(self.rect_v.topLeft())

    # ---------- kéo vị trí chữ ----------
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect_v.contains(e.position()):
            self._dragging = True
            self._drag_pt = e.position()
            self._emit_drag()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._dragging:
            self._drag_pt = e.position()
            if not self._drag_timer.isActive():
                self._drag_timer.start()
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor if self.rect_v.contains(e.position())
                           else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._dragging:
            self._dragging = False
            self._drag_pt = e.position()
            self._emit_drag()
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(e)

    def _emit_drag(self) -> None:
        if self._drag_pt is None or self.rect_v.isEmpty():
            return
        x = (self._drag_pt.x() - self.rect_v.left()) / self.rect_v.width() * 100
        y = (self._drag_pt.y() - self.rect_v.top()) / self.rect_v.height() * 100
        self.position_dragged.emit(round(min(98, max(2, x)), 1), round(min(98, max(2, y)), 1))

    # ---------- kéo thả file ----------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = e.mimeData().urls()
        if urls:
            self.files_dropped.emit(urls[0].toLocalFile())
