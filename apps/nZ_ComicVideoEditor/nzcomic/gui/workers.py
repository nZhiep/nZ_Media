"""Luồng chạy nền (QThread) cho Đồng bộ AI và Kết xuất Video để giao diện luôn mượt không đơ."""
from __future__ import annotations

import traceback
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, Signal

from .. import align, media, render
from ..project import ComicProject, SyncSettings


class SyncWorker(QThread):
    progress = Signal(str, float)
    finished_ok = Signal(object, float)   # (list[ClipSegment], audio_duration)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(
        self,
        image_paths: list[Path],
        audio_path: Path,
        script_path: Optional[Path],
        settings: SyncSettings,
        parent=None,
    ):
        super().__init__(parent)
        self.image_paths = image_paths
        self.audio_path = audio_path
        self.script_path = script_path
        self.settings = settings
        self._stop = False

    def request_stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        try:
            clips, dur = align.build_aligned_timeline(
                image_paths=self.image_paths,
                audio_path=self.audio_path,
                script_path=self.script_path,
                settings=self.settings,
                progress=lambda msg, p: self.progress.emit(msg, p),
                should_stop=lambda: self._stop,
            )
            if self._stop:
                self.cancelled.emit()
            else:
                self.finished_ok.emit(clips, dur)
        except (InterruptedError, media.FFmpegCancelled):
            self.cancelled.emit()
        except Exception as exc:
            tb = traceback.format_exc(limit=4)
            self.failed.emit(f"{exc}\n\n{tb}")


class ExportWorker(QThread):
    progress = Signal(str, float)
    finished_ok = Signal(object)   # ExportReport
    failed = Signal(str)
    cancelled = Signal()

    def __init__(
        self,
        project: ComicProject,
        max_clips: Optional[int] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.project = project
        self.max_clips = max_clips
        self._stop = False

    def request_stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        try:
            rep = render.export_all_outputs(
                project=self.project,
                status=lambda msg, p: self.progress.emit(msg, p),
                should_stop=lambda: self._stop,
                max_clips=self.max_clips,
            )
            if self._stop:
                self.cancelled.emit()
            else:
                self.finished_ok.emit(rep)
        except (InterruptedError, media.FFmpegCancelled):
            self.cancelled.emit()
        except Exception as exc:
            tb = traceback.format_exc(limit=4)
            self.failed.emit(f"{exc}\n\n{tb}")
