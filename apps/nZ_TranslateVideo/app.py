"""nZ TranslateVideo — mở cửa sổ ứng dụng.

  app.py [video]
  app.py --selftest-gui SHOT.png [VIDEO]   mở cửa sổ, chụp ảnh rồi thoát
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _log_to_file() -> None:
    """Bản chạy không console (pythonw): ghi lỗi ra file thay vì mất."""
    if sys.stdout is None or sys.stderr is None:
        d = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "nZ_TranslateVideo")
        os.makedirs(d, exist_ok=True)
        sys.stdout = sys.stderr = open(os.path.join(d, "app.log"), "a", encoding="utf-8", buffering=1)


def _ensure_qt() -> None:
    """Nếu Python hiện tại chưa có PySide6 → chạy lại bằng Python dùng chung của nZ System."""
    try:
        import PySide6  # noqa: F401
        return
    except ImportError:
        pass
    from nztv import env

    py = env.python_with("PySide6", "PySide6.QtMultimedia")
    if not py or os.environ.get("NZTV_REEXEC") == "1":
        raise SystemExit("Thiếu PySide6. Hãy cài ứng dụng qua nZ System (gói ui-pyside6).")
    import subprocess

    exe = str(py).replace("python.exe", "pythonw.exe") if sys.stdout is None else str(py)
    sys.exit(subprocess.call([exe, os.path.abspath(__file__), *sys.argv[1:]], env=dict(os.environ, NZTV_REEXEC="1")))


def main(argv: list[str]) -> int:
    _log_to_file()
    _ensure_qt()
    from PySide6.QtWidgets import QApplication

    from nztv.gui import theme
    from nztv.gui.main_window import MainWindow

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
    if not nzm_project and pos_args and pos_args[0].endswith(".nzmproject"):
        nzm_project = pos_args.pop(0)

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
