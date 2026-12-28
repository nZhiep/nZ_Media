"""nZ VN Speker - App Desktop thuan Python (PySide6 / Qt6), 100% Local Offline.

Chay:   py app.py             (mo giao dien thuan Python PySide6, khong mo web server)
        py app.py --selftest  (kiem tra giao dien roi tu dong)
        py app.py --browser   (mo ban web local cu neu can)
"""
import os
import sys
from pathlib import Path

ROOT = (Path(os.environ.get("APPDATA", Path.home())) / "nZ VN Speker") if getattr(sys, "frozen", False) else Path(__file__).parent
SRC = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
sys.path.insert(0, str(SRC))

import deps
deps.reexec_venv(windowed=(sys.stdout is None or sys.stderr is None))

if sys.stdout is None or sys.stderr is None:
    (ROOT / "data").mkdir(parents=True, exist_ok=True)
    _log = open(ROOT / "data" / "app.log", "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log

deps.ensure()


def main():
    if "--browser" in sys.argv:
        import server, webbrowser
        srv = server.make_server()
        url = f"http://127.0.0.1:{server.PORT}/"
        print(f"Doc Viet (Web mode) chay tai {url}", file=sys.stderr)
        webbrowser.open(url)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0

    deps.ensure({"PySide6": "PySide6"}, quiet=True)
    import gui_qt
    return gui_qt.run_app(selftest=("--selftest" in sys.argv))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:
        import traceback
        traceback.print_exc()
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                0,
                "nZ VN Speker không mở được.\nXem chi tiết ở data\\app.log",
                "nZ VN Speker",
                0x10,
            )
        except Exception:
            pass
        sys.exit(1)
