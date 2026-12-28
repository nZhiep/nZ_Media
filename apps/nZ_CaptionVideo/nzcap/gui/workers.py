"""Việc chạy nền: nhận dạng, xuất video (không làm đơ giao diện, hủy được)."""
from __future__ import annotations

import traceback

from PySide6.QtCore import QThread, Signal


class TranscribeWorker(QThread):
    progress = Signal(str, float)
    done = Signal(object)          # Transcript
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, video: str, opts, parent=None):
        super().__init__(parent)
        self.video, self.opts = video, opts
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        from ..transcribe import Cancelled, transcribe

        try:
            t = transcribe(self.video, self.opts, status=lambda s, p: self.progress.emit(s, p),
                           should_stop=lambda: self._stop)
            if self._stop:
                self.cancelled.emit()
            else:
                self.done.emit(t)
        except Cancelled:
            self.cancelled.emit()
        except Exception as e:
            self.failed.emit(f"{e}\n\n{traceback.format_exc(limit=4)}")


class ClassifyWorker(QThread):
    progress = Signal(str, float)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, transcript, video: str, parent=None):
        super().__init__(parent)
        self.t, self.video = transcript, video

    def run(self):
        from ..transcribe import classify_transcript

        try:
            self.done.emit(classify_transcript(self.t, self.video,
                                               status=lambda s, p: self.progress.emit(s, p)))
        except Exception as e:
            self.failed.emit(str(e))


class ExportWorker(QThread):
    progress = Signal(str, float)
    done = Signal(str, str)        # (file ra, cảnh báo)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, soft: bool, video: str, sub_path: str, out: str, enc=None, parent=None, *,
                 captions=None, style=None, mode: str = "line", seg=None, mark_lyrics: bool = True):
        super().__init__(parent)
        self.soft, self.video, self.sub, self.out, self.enc = soft, video, sub_path, out, enc
        self.captions = captions
        self.style = style
        self.mode = mode
        self.seg = seg
        self.mark_lyrics = mark_lyrics
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        from .. import render
        from ..media import FFmpegCancelled

        try:
            if self.soft:
                res, warn = render.soft(self.video, self.sub, self.out,
                                        progress=lambda p: self.progress.emit("Gắn phụ đề rời", p),
                                        should_stop=lambda: self._stop)
            else:
                if (self.enc.engine or "classic") == "nzm":
                    label = "Khắc chữ (nzm)"
                else:
                    encoder = render.pick_encoder(self.enc.encoder)
                    self.enc.encoder = encoder
                    label = f"Khắc chữ ({encoder})"
                res, warn = render.burn(
                    self.video,
                    self.sub,
                    self.out,
                    self.enc,
                    progress=lambda p: self.progress.emit(label, p),
                    should_stop=lambda: self._stop,
                    captions=self.captions,
                    style=self.style,
                    mode=self.mode,
                    seg=self.seg,
                    mark_lyrics=self.mark_lyrics,
                )
            self.done.emit(res, warn)
        except FFmpegCancelled:
            self.cancelled.emit()
        except Exception as e:
            self.failed.emit(str(e))


class GpuPackWorker(QThread):
    progress = Signal(str, float)
    done = Signal()
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        from .. import gpu_pack

        try:
            gpu_pack.install(progress=lambda s, p: self.progress.emit(s, p), should_stop=lambda: self._stop)
            self.done.emit()
        except gpu_pack.Cancelled:
            self.cancelled.emit()
        except Exception as e:
            self.failed.emit(f"Không tải được gói GPU:\n{e}")
