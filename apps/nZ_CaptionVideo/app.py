"""nZ_CaptionVideo — mở cửa sổ ứng dụng.

  nZ_CaptionVideo.exe [video]
  nZ_CaptionVideo.exe --selftest VIDEO OUT.mp4 [--model tiny] [--log FILE]
        chạy không giao diện: nhận dạng → phụ đề → khắc chữ (kiểm tra bản đóng gói)
  nZ_CaptionVideo.exe --selftest-gui SHOT.png [VIDEO]
        mở cửa sổ, chụp ảnh rồi thoát
"""
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _setup_io(log_path: str | None = None) -> str:
    """Bản đóng gói không có console (stdout/stderr = None) → ghi ra file log."""
    from nzcap.paths import log_dir

    path = log_path or str(log_dir() / "app.log")
    if sys.stdout is None or sys.stderr is None or log_path:
        f = open(path, "a", encoding="utf-8", buffering=1)
        f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
        sys.stdout = sys.stderr = f
    return path


def _selftest(args: list[str]) -> int:
    import json

    from nzcap import APP_VERSION, config, media, render
    from nzcap.doc import CaptionDoc
    from nzcap.segmenter import SegmentOptions
    from nzcap.style import Style
    from nzcap.subtitles import auto_max_chars, write_ass
    from nzcap.transcribe import TranscribeOptions, transcribe

    video, out = args[0], args[1]
    model = args[args.index("--model") + 1] if "--model" in args else None
    t0 = time.time()
    res = {"version": APP_VERSION, "frozen": bool(getattr(sys, "frozen", False)), "ok": False}
    try:
        res["ffmpeg"] = media.ffmpeg_exe()
        res["device"] = config.choose_device(model=model).device
        t = transcribe(video, TranscribeOptions(model=model),
                       status=lambda s, p: print(f"{s} {p:.2f}") if p in (0.0, 1.0) else None)
        info = media.probe(video)
        w, h = info.display_size
        seg = SegmentOptions(max_chars=auto_max_chars(w, h))
        doc = CaptionDoc.from_transcript(t, seg)
        ass = os.path.splitext(out)[0] + ".ass"
        write_ass(doc.captions, ass, Style(), w, h, "word", seg)
        render.burn(video, ass, out)
        res.update(ok=bool(len(doc)) and os.path.isfile(out), captions=len(doc), classified=t.classified,
                   separated=t.separated, text=[c.text for c in doc.captions][:3],
                   seconds=round(time.time() - t0, 1))
    except Exception:
        res["error"] = traceback.format_exc()
    print("SELFTEST " + json.dumps(res, ensure_ascii=False))
    return 0 if res["ok"] else 1


def main() -> int:
    argv = sys.argv[1:]
    log = argv[argv.index("--log") + 1] if "--log" in argv else None
    _setup_io(log)
    if argv and argv[0] == "--selftest":
        return _selftest(argv[1:])

    if os.name == "nt":   # để thanh taskbar dùng icon của app, không phải của Python
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("nZ.CaptionVideo")
        except Exception:
            pass

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from nzcap import APP_NAME, handoff
    from nzcap.gui import theme
    from nzcap.gui.main_window import MainWindow
    from nzcap.paths import asset

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(QIcon(asset("icon.ico")))
    theme.apply(app)
    w = MainWindow()
    w.show()
    hdata = handoff.parse_handoff_from_argv(argv)
    if argv and argv[0] == "--selftest-gui":
        shot = argv[1]
        if len(argv) > 2 and os.path.isfile(argv[2]):
            w.open_video(argv[2])

        def done():
            w.grab().save(shot)
            print("SELFTEST-GUI ok", shot)
            app.quit()
        QTimer.singleShot(4000, done)
    elif hdata.get("project_path"):
        pp = hdata["project_path"]
        if pp.endswith(".nzmproject") or os.path.isdir(pp) or os.path.basename(pp) == "project.json":
            QTimer.singleShot(150, lambda p=pp: w.open_nzm_project(p))
        elif hdata.get("video_path") and os.path.isfile(hdata["video_path"]):
            QTimer.singleShot(150, lambda vp=hdata["video_path"]: w.open_video(vp))
    elif hdata.get("video_path") and os.path.isfile(hdata["video_path"]):
        src_app = hdata.get("source_app") or "nZ System"
        w.setWindowTitle(f"{APP_NAME} — Nhận video từ {src_app}")
        QTimer.singleShot(150, lambda vp=hdata["video_path"]: w.open_video(vp))
    elif argv and (argv[0].endswith(".nzmproject") or os.path.isdir(argv[0])):
        QTimer.singleShot(150, lambda p=argv[0]: w.open_nzm_project(p))
    elif argv and os.path.isfile(argv[0]):
        w.open_video(argv[0])
    return app.exec()


if __name__ == "__main__":
    try:
        code = main()
    except Exception:
        traceback.print_exc()
        code = 1
    sys.exit(code)
