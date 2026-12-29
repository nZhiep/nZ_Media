"""nZ VideoDownloader — điểm khởi chạy ứng dụng Desktop PySide6.

  app.py [url]
  app.py --selftest-gui SHOT.png [url]   mở cửa sổ, chụp ảnh rồi thoát
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _log_to_file() -> None:
    """Khi chạy bằng pythonw (không console), ghi log lỗi ra file thay vì mất."""
    if sys.stdout is None or sys.stderr is None:
        d = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "nZ_VideoDownloader")
        os.makedirs(d, exist_ok=True)
        sys.stdout = sys.stderr = open(os.path.join(d, "app.log"), "a", encoding="utf-8", buffering=1)


def _find_shared_python() -> Path | None:
    """Tìm Python 3.12 nội bộ của nZ_Media (.venv hoặc shared/py312)."""
    here = Path(__file__).resolve()
    media_root = here.parents[2]
    candidates = [
        media_root / ".venv" / "Scripts" / "python.exe",
        media_root / "shared" / "py312" / "Scripts" / "python.exe",
    ]
    env_root = os.environ.get("NZ_MEDIA_ROOT", "").strip()
    if env_root:
        candidates.insert(0, Path(env_root) / ".venv" / "Scripts" / "python.exe")
        candidates.insert(1, Path(env_root) / "shared" / "py312" / "Scripts" / "python.exe")
    for p in candidates:
        if p.exists():
            return p
    return None


def _ensure_qt() -> None:
    try:
        import PySide6  # noqa: F401
        return
    except ImportError:
        pass

    py = _find_shared_python()
    if not py or os.environ.get("NZDL_REEXEC") == "1":
        raise SystemExit("Thiếu PySide6. Hãy cài nZ VideoDownloader qua nZ System (`bin\\nz.bat install video_downloader`).")

    exe = str(py).replace("python.exe", "pythonw.exe") if sys.stdout is None else str(py)
    sys.exit(
        subprocess.call(
            [exe, os.path.abspath(__file__), *sys.argv[1:]],
            env=dict(os.environ, NZDL_REEXEC="1"),
        )
    )


def main(argv: list[str]) -> int:
    _log_to_file()
    _ensure_qt()

    from PySide6.QtWidgets import QApplication

    from nzdl.gui import theme
    from nzdl.gui.main_window import MainWindow

    shot = None
    if argv and argv[0] == "--selftest-gui":
        shot = argv[1]
        argv = argv[2:]

    nzm_project = None
    pos_args: list[str] = []
    i = 0
    while i < len(argv):
        if argv[i] == "--project" and i + 1 < len(argv):
            nzm_project = argv[i + 1]
            i += 2
        else:
            pos_args.append(argv[i])
            i += 1

    app = QApplication(sys.argv[:1])
    theme.apply(app)
    win = MainWindow(pos_args[0] if pos_args else None, nzm_project=nzm_project)
    if shot:
        win.show()
        app.processEvents()
        win.grab().save(shot)
        return 0

    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
