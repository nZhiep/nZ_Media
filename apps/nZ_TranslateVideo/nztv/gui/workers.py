"""Chạy tác vụ nặng ở luồng nền để cửa sổ không bị treo."""
from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QThread, Signal


class Task(QThread):
    """Chạy fn(log) ở luồng nền. fn nhận một hàm log(str)."""
    log = Signal(str)
    done = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, fn: Callable[[Callable[[str], None]], Any], parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        from .. import proc

        try:
            result = self._fn(self.log.emit)
        except proc.Cancelled:
            self.cancelled.emit()
        except Exception as e:  # noqa: BLE001 - mọi lỗi đều phải hiện lên giao diện
            self.log.emit(traceback.format_exc())
            self.failed.emit(str(e) or e.__class__.__name__)
        else:
            self.done.emit(result)
