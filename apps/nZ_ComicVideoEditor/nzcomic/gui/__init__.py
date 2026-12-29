"""Khởi động giao diện Desktop nZ ComicVideoEditor."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Optional

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from .. import APP_NAME, APP_VERSION
from ..config import app_root_dir, load_cuda_dlls
from .main_window import MainWindow
from .theme import apply_theme


def launch_gui(
    initial_path: str | None = None,
    handoff_data: Optional[dict[str, Any]] = None,
    nzm_project: str | Path | None = None,
) -> int:
    load_cuda_dlls()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    apply_theme(app)

    for rel in ("assets/icon.ico", "assets/logo_256.png"):
        ic = app_root_dir() / rel
        if ic.is_file():
            app.setWindowIcon(QIcon(str(ic)))
            break

    win = MainWindow(
        initial_path=Path(initial_path) if initial_path else None,
        handoff_data=handoff_data,
        nzm_project=Path(nzm_project) if nzm_project else None,
    )
    win.show()
    return app.exec()
