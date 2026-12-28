"""Cửa sổ ứng dụng Desktop cho nZ Media System (pywebview + fallback Edge/Chrome --app)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from . import APP_TITLE, DEFAULT_PORT, paths, server


def _setup_windowed_logs() -> None:
    if sys.stdout is None or sys.stderr is None:
        paths.ensure_base_dirs()
        log_file = paths.LOGS_DIR / "gui.log"
        f = open(log_file, "a", encoding="utf-8", buffering=1)
        f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
        if sys.stdout is None:
            sys.stdout = f
        if sys.stderr is None:
            sys.stderr = f


def _find_app_browser() -> str | None:
    candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def launch_gui(port: int = DEFAULT_PORT, use_browser: bool = False, selftest: bool = False) -> int:
    paths.ensure_base_dirs()
    _setup_windowed_logs()

    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("nZ.Media.System")
        except Exception:
            pass

    srv = server.make_server(port)
    actual_port = srv.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    t = threading.Thread(target=srv.serve_forever, name="nz-media-http", daemon=True)
    t.start()

    if selftest:
        try:
            with urllib.request.urlopen(url + "api/health", timeout=5) as r:
                print(f"SELFTEST HTTP OK ({actual_port}): {r.read().decode('utf-8')}")
            with urllib.request.urlopen(url, timeout=5) as r:
                html = r.read().decode("utf-8")
                ok = ("nZ Media" in html) and (f'window.__NZ_TOKEN__ = "{srv.token}"' in html)
                print(f"SELFTEST UI HTML OK: {ok} ({len(html)} bytes)")
                if not ok:
                    return 1
            for ep in ("api/overview", "api/models", "api/runtime", "api/doctor", "api/storage"):
                req = urllib.request.Request(url + ep, headers={"X-NZ-Token": srv.token})
                with urllib.request.urlopen(req, timeout=20) as r:
                    body = r.read().decode("utf-8")
                    print(f"SELFTEST {ep} OK ({len(body)} bytes)")
            with urllib.request.urlopen(url + "icon/caption_video", timeout=5) as r:
                print(f"SELFTEST ICON OK ({len(r.read())} bytes)")
            return 0
        finally:
            srv.shutdown()

    webview = None
    if not use_browser:
        try:
            import webview as _wv
            webview = _wv
        except Exception:
            webview = None

    if webview is not None:
        wv_storage = paths.SYSTEM_DATA_DIR / "webview"
        wv_storage.mkdir(parents=True, exist_ok=True)
        webview.create_window(
            APP_TITLE,
            url,
            width=1280,
            height=820,
            min_size=(960, 640),
            background_color="#0b101b",
        )
        try:
            webview.start(debug=False, storage_path=str(wv_storage), private_mode=False)
        finally:
            srv.shutdown()
        return 0

    browser = _find_app_browser()
    if browser and not use_browser:
        proc = subprocess.Popen([
            browser,
            f"--app={url}",
            "--window-size=1280,820",
            f"--user-data-dir={paths.SYSTEM_DATA_DIR / 'browser_profile'}",
        ])
        print(f"{APP_TITLE} đang chạy tại {url}", file=sys.stderr)
        try:
            proc.wait()
        except KeyboardInterrupt:
            pass
        srv.shutdown()
        return 0

    print(f"{APP_TITLE} đang chạy tại {url} (Ctrl+C để thoát)", file=sys.stderr)
    webbrowser.open(url)
    try:
        while not srv.shutdown_requested:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    srv.shutdown()
    return 0
