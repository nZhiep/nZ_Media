"""E2E tests chứng minh CẢ 5 app (VideoDownloader → CaptionVideo → TranslateVideo → vi_tts → ComicVideoEditor)
nối dây thật vào cùng 1 gói `*.nzmproject/` qua cả CLI (`--project`) lẫn GUI PySide6 (Mở/Lưu `.nzmproject`).
"""
from __future__ import annotations

import importlib.util
import math
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
import zlib
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
APPS_DIR = ROOT / "apps"
SHARED_CODE = ROOT / "shared_code"
MANAGER_DIR = Path(__file__).resolve().parents[1]
for _p in (str(SHARED_CODE), str(MANAGER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from media_manager import paths  # noqa: E402
from nz_media_sdk.project import NzmProject  # noqa: E402

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _load_cli_module(app_dir_name: str, alias: str):
    app_dir = APPS_DIR / app_dir_name
    cli_path = app_dir / "cli.py"
    sys.path.insert(0, str(app_dir))
    spec = importlib.util.spec_from_file_location(alias, cli_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


def _write_png(path: Path, width: int = 320, height: int = 180, rgb: tuple[int, int, int] = (40, 120, 200)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    r, g, b = rgb

    def _chunk(ct: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ct + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ct + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes((r, g, b)) * width
    idat = zlib.compress(row * height, level=6)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b""))
    return path


def _write_wav(path: Path, duration_s: float = 1.0, sample_rate: int = 24000) -> Path:
    n = max(1, int(round(duration_s * sample_rate)))
    samples = [int(5000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate)) for i in range(n)]
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return path


def _make_tiny_mp4(work_dir: Path, out_mp4: Path) -> Path:
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    png = _write_png(work_dir / "seed_frame.png")
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-loop", "1", "-t", "1.0", "-i", str(png),
            "-f", "lavfi", "-t", "1.0", "-i", "anullsrc=r=44100:cl=mono",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
            str(out_mp4),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=_NO_WINDOW,
    )
    try:
        _, err = proc.communicate(timeout=30)
        if proc.returncode != 0 or not out_mp4.is_file():
            raise RuntimeError(f"Không tạo được MP4 mẫu: {err.decode('utf-8', errors='replace')}")
    finally:
        for st in (proc.stdout, proc.stderr):
            if st is not None:
                try:
                    st.close()
                except Exception:
                    pass
    return out_mp4


class TestFiveAppsNzmProjectE2E(unittest.TestCase):
    def test_all_five_apps_have_real_nzm_project_bridge_callers(self) -> None:
        expected_callers = {
            "nZ_VideoDownloader": ["cli.py", "nzdl/gui/main_window.py"],
            "nZ_CaptionVideo": ["cli.py", "nzcap/gui/main_window.py"],
            "nZ_TranslateVideo": ["cli.py", "nztv/gui/main_window.py"],
            "nZ_vi_tts": ["cli.py", "gui_qt.py"],
            "nZ_ComicVideoEditor": ["cli.py", "nzcomic/gui/main_window.py"],
        }
        for app_name, rel_files in expected_callers.items():
            for rel in rel_files:
                fp = APPS_DIR / app_name / rel
                self.assertTrue(fp.is_file(), f"Thiếu file {fp}")
                txt = fp.read_text(encoding="utf-8-sig")
                self.assertIn("nzm_project_bridge", txt, f"{fp} chưa gọi nzm_project_bridge")

    def test_five_apps_cli_pipeline_on_single_nzmproject(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nzm_5apps_cli_") as td:
            root = Path(td)
            proj_dir = root / "Demo_5Apps.nzmproject"
            raw_mp4 = _make_tiny_mp4(root, root / "raw_input.mp4")
            img_dir = root / "comic_images"
            _write_png(img_dir / "01.png", rgb=(200, 60, 60))
            _write_png(img_dir / "02.png", rgb=(60, 180, 90))
            orig_sys_path = list(sys.path)
            try:
                # 1. nZ_VideoDownloader CLI: đăng ký video nguồn vào *.nzmproject
                nzdl_cli = _load_cli_module("nZ_VideoDownloader", "nzdl_cli_e2e")
                rc = nzdl_cli.main([
                    "--register-file", str(raw_mp4),
                    "--project", str(proj_dir),
                    "--copy-to-project",
                    "--name", "Tap_01",
                ])
                self.assertEqual(rc, 0)
                p1 = NzmProject.open(proj_dir)
                self.assertEqual(p1.artifacts["source_video"], "assets/videos/raw_input.mp4")
                self.assertTrue((proj_dir / "assets" / "videos" / "raw_input.mp4").is_file())

                # 2. nZ_CaptionVideo CLI: --project tự lấy source_video từ project.json & ghi lại segments
                nzcap_cli = _load_cli_module("nZ_CaptionVideo", "nzcap_cli_e2e")
                from nzcap.project import Segment as CapSeg, Transcript as CapTranscript

                def _fake_transcribe(video_path, _opts, status=None):
                    self.assertEqual(Path(video_path).resolve(), (proj_dir / "assets" / "videos" / "raw_input.mp4").resolve())
                    return CapTranscript(
                        video=str(video_path),
                        video_size=Path(video_path).stat().st_size,
                        video_mtime=Path(video_path).stat().st_mtime,
                        duration=4.0,
                        language="zh",
                        model="small",
                        device="cpu",
                        segments=[
                            CapSeg(start=0.0, end=1.8, text="你好世界"),
                            CapSeg(start=2.0, end=3.8, text="再见朋友"),
                        ],
                    )

                with mock.patch.object(nzcap_cli, "transcribe", side_effect=_fake_transcribe):
                    rc = nzcap_cli.main(["transcribe", "--project", str(proj_dir)])
                self.assertEqual(rc, 0)
                p2 = NzmProject.open(proj_dir)
                self.assertEqual(len(p2.segments), 2)
                self.assertEqual(p2.segments[0]["src_text"], "你好世界")
                self.assertTrue((proj_dir / "subtitles" / "src.srt").is_file())

                # 3. nZ_TranslateVideo CLI: --project tự xuất .nztv/, dịch và đồng bộ ngược vào project.json
                nztv_cli = _load_cli_module("nZ_TranslateVideo", "nztv_cli_e2e")
                from nztv.project import Project as NztvProject

                def _fake_step_translate(video_path, glossary=None, overwrite=False, context=None, scene=False, sql_vault=None):
                    nztv_p = NztvProject.load(video_path)
                    nztv_p.segments[0].vi = "Xin chào thế giới"
                    nztv_p.segments[1].vi = "Tạm biệt bạn bè"
                    nztv_p.settings["glossary"] = {"nZ Media": "En Zét Media"}
                    nztv_p.save()
                    return nztv_p

                with mock.patch.object(nztv_cli.pipeline, "step_translate", side_effect=_fake_step_translate):
                    rc = nztv_cli.main(["translate", "--project", str(proj_dir)])
                self.assertEqual(rc, 0)
                p3 = NzmProject.open(proj_dir)
                self.assertEqual(p3.segments[0]["dst_text"], "Xin chào thế giới")
                self.assertEqual(p3.segments[1]["dst_text"], "Tạm biệt bạn bè")
                self.assertEqual(p3.glossary.get("nZ Media"), "En Zét Media")

                # 4. nZ_vi_tts CLI: `project --project` tổng hợp toàn bộ segment bẩn & làm sạch voice
                vitts_cli = _load_cli_module("nZ_vi_tts", "vitts_cli_e2e")

                def _fake_synth_text(text, voice, speed, tone="goc"):
                    wav_tmp = root / "tmp_tts.wav"
                    _write_wav(wav_tmp, duration_s=0.6)
                    return wav_tmp.read_bytes()

                with mock.patch.object(vitts_cli, "synth_text", side_effect=_fake_synth_text):
                    rc = vitts_cli.main(["project", "--project", str(proj_dir)])
                self.assertEqual(rc, 0)
                p4 = NzmProject.open(proj_dir)
                self.assertEqual(p4.segments[0]["voice_file"], "voices/seg_seg_0.wav")
                self.assertTrue((proj_dir / "voices" / "seg_seg_0.wav").is_file())
                self.assertTrue((proj_dir / "voices" / "seg_seg_1.wav").is_file())
                dirty4 = p4.dirty_report()
                self.assertNotIn("voice", dirty4["dirty_segments"].get("seg_0", []))

                # 5. nZ_ComicVideoEditor CLI: `build --project` gắn scene comic vào cùng project.json
                nzcomic_cli = _load_cli_module("nZ_ComicVideoEditor", "nzcomic_cli_e2e")
                from nzcomic.project import ClipSegment
                from nzcomic.render import ExportReport

                def _fake_align(image_paths, audio_path, script_path=None, settings=None, progress=None):
                    return [
                        ClipSegment(index=0, image_path=str(image_paths[0]), start_sec=0.0, end_sec=1.8, matched_text="Xin chào thế giới"),
                        ClipSegment(index=1, image_path=str(image_paths[1]), start_sec=1.8, end_sec=3.8, matched_text="Tạm biệt bạn bè"),
                    ], 3.8

                def _fake_export(project, status=None, max_clips=None):
                    return ExportReport(video_path="", encoder_used="none", notes=["no-video"])

                with mock.patch.object(nzcomic_cli.align, "build_aligned_timeline", side_effect=_fake_align), \
                     mock.patch.object(nzcomic_cli.render, "export_all_outputs", side_effect=_fake_export):
                    rc = nzcomic_cli.main([
                        "build",
                        "--project", str(proj_dir),
                        "--images", str(img_dir),
                        "--audio", str(proj_dir / "voices" / "seg_seg_0.wav"),
                        "--no-video",
                    ])
                self.assertEqual(rc, 0)
                p5 = NzmProject.open(proj_dir)
                self.assertEqual(p5.artifacts["source_video"], "assets/videos/raw_input.mp4")
                self.assertIn("nzcomic", p5.metadata)
                self.assertGreaterEqual(len(p5.scenes), 2)
            finally:
                sys.path[:] = orig_sys_path

    def test_five_apps_gui_open_and_save_single_nzmproject(self) -> None:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="nzm_5apps_gui_") as td:
            root = Path(td)
            proj_dir = root / "GUI_5Apps.nzmproject"
            raw_mp4 = _make_tiny_mp4(root, root / "gui_src.mp4")
            orig_sys_path = list(sys.path)
            try:
                with mock.patch.object(QMessageBox, "information"), \
                     mock.patch.object(QMessageBox, "warning"), \
                     mock.patch.object(QMessageBox, "critical"):

                    # 1. VideoDownloader GUI
                    sys.path.insert(0, str(APPS_DIR / "nZ_VideoDownloader"))
                    from nzdl.gui.main_window import MainWindow as DlWin
                    w_dl = DlWin()
                    self.assertTrue(hasattr(w_dl, "btn_open_nzm"))
                    self.assertTrue(hasattr(w_dl, "btn_save_nzm"))
                    self.assertTrue(w_dl.open_nzm_project(proj_dir))
                    saved1 = w_dl.save_nzm_project(raw_mp4, title="GUI Flow", copy_into_assets=True)
                    self.assertIsNotNone(saved1)
                    w_dl.close()
                    w_dl.deleteLater()
                    app.processEvents()

                    # 2. CaptionVideo GUI
                    sys.path.insert(0, str(APPS_DIR / "nZ_CaptionVideo"))
                    from PySide6.QtCore import QUrl
                    from nzcap.doc import Caption
                    from nzcap.gui.main_window import MainWindow as CapWin
                    from nzcap.project import Word
                    w_cap = CapWin()
                    try:
                        self.assertTrue(hasattr(w_cap, "a_open_nzm"))
                        self.assertTrue(hasattr(w_cap, "a_save_nzm"))
                        self.assertTrue(w_cap.open_nzm_project(proj_dir))
                        w_cap.captions.doc.captions = [
                            Caption(0.0, 1.2, [[Word(0.0, 1.2, "Câu một GUI", 1.0, "speech")]]),
                            Caption(1.3, 2.5, [[Word(1.3, 2.5, "Câu hai GUI", 1.0, "speech")]]),
                        ]
                        w_cap.captions.doc.edited = True
                        saved2 = w_cap.save_nzm_project()
                        self.assertIsNotNone(saved2)
                    finally:
                        w_cap.player.stop()
                        w_cap.player.setSource(QUrl())
                        w_cap.engine.stop_stream()
                        w_cap.close()
                        w_cap.deleteLater()
                        app.processEvents()

                    p2 = NzmProject.open(proj_dir)
                    self.assertEqual(len(p2.segments), 2)

                    # 3. TranslateVideo GUI
                    sys.path.insert(0, str(APPS_DIR / "nZ_TranslateVideo"))
                    from nztv.gui.main_window import MainWindow as TvWin
                    w_tv = TvWin()
                    try:
                        self.assertTrue(hasattr(w_tv, "act_open_nzm"))
                        self.assertTrue(hasattr(w_tv, "act_save_nzm"))
                        self.assertTrue(w_tv.open_nzm_project(proj_dir))
                        self.assertIsNotNone(w_tv.proj)
                        w_tv.proj.segments[0].vi = "Dịch câu một GUI"
                        saved3 = w_tv.save_nzm_project()
                        self.assertIsNotNone(saved3)
                    finally:
                        w_tv._vplayer.stop()
                        w_tv._vplayer.setSource(QUrl())
                        w_tv._voice.stop()
                        w_tv._voice.setSource(QUrl())
                        w_tv._player.stop()
                        w_tv._player.setSource(QUrl())
                        w_tv.close()
                        w_tv.deleteLater()
                        app.processEvents()

                    p3 = NzmProject.open(proj_dir)
                    self.assertEqual(p3.segments[0]["dst_text"], "Dịch câu một GUI")

                    # 4. vi_tts GUI
                    sys.path.insert(0, str(APPS_DIR / "nZ_vi_tts"))
                    import gui_qt as vitts_gui
                    w_tts = vitts_gui.MainWindow()
                    self.assertTrue(hasattr(w_tts, "btn_open_nzm"))
                    self.assertTrue(hasattr(w_tts, "btn_save_nzm"))
                    self.assertTrue(w_tts.open_nzm_project(proj_dir))
                    self.assertIn("Dịch câu một GUI", w_tts.ed_src.toPlainText())
                    w_tts.ed_src.setPlainText("Dịch câu một đã sửa ở VN Speker\nCâu hai GUI")
                    saved4 = w_tts.save_nzm_project()
                    self.assertIsNotNone(saved4)
                    w_tts.close()
                    w_tts.deleteLater()
                    app.processEvents()

                    p4 = NzmProject.open(proj_dir)
                    self.assertEqual(p4.segments[0]["dst_text"], "Dịch câu một đã sửa ở VN Speker")

                    # 5. ComicVideoEditor GUI
                    sys.path.insert(0, str(APPS_DIR / "nZ_ComicVideoEditor"))
                    from nzcomic.gui.main_window import MainWindow as ComicWin
                    w_cm = ComicWin()
                    self.assertTrue(hasattr(w_cm, "act_open_nzm"))
                    self.assertTrue(hasattr(w_cm, "act_save_nzm"))
                    self.assertTrue(w_cm.open_nzm_project(proj_dir))
                    saved5 = w_cm.save_nzm_project()
                    self.assertIsNotNone(saved5)
                    w_cm._player.stop()
                    w_cm.close()
                    w_cm.deleteLater()
                    app.processEvents()

                    p5 = NzmProject.open(proj_dir)
                    self.assertIn("nzcomic", p5.metadata)
                    self.assertEqual(p5.segments[0]["dst_text"], "Dịch câu một đã sửa ở VN Speker")
            finally:
                sys.path[:] = orig_sys_path


if __name__ == "__main__":
    unittest.main()
