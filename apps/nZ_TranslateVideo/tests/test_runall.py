"""Chạy trọn gói: bước 1–4 tách khỏi dựng; giao diện hỏi tuỳ chọn trước và DỪNG sau bước 4 để người dùng kiểm tra."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nztv import pipeline  # noqa: E402
from nztv.project import Project  # noqa: E402


class PipelineSplitTests(unittest.TestCase):
    def _patched(self):
        calls = []
        names = ("step_ocr_source", "step_transcribe", "step_translate", "step_speak", "step_covers", "step_render")
        ps = [mock.patch.object(pipeline, n, side_effect=lambda *a, _n=n, **k: calls.append(_n)) for n in names]
        return calls, ps

    def test_prepare_runs_steps_1_to_4_and_never_renders(self):
        calls, ps = self._patched()
        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "v.mp4"
            v.write_bytes(b"")
            Project(video=str(v), duration=1.0, width=64, height=64, fps=25.0).save()
            for p in ps:
                p.start()
            try:
                pipeline.run_prepare(str(v), dict(source="ocr"))
            finally:
                mock.patch.stopall()
        self.assertEqual(calls, ["step_ocr_source", "step_translate", "step_speak", "step_covers"])

    def test_run_project_is_prepare_then_render(self):
        calls, ps = self._patched()
        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "v.mp4"
            v.write_bytes(b"")
            Project(video=str(v), duration=1.0, width=64, height=64, fps=25.0).save()
            for p in ps:
                p.start()
            try:
                pipeline.run_project(str(v), dict(source="speech", detect_covers=False))
            finally:
                mock.patch.stopall()
        self.assertEqual(calls, ["step_transcribe", "step_translate", "step_speak", "step_render"])


try:
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
    HAVE_QT = True
except Exception:  # noqa: BLE001
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "cần PySide6 (chạy bằng Python dùng chung)")
class GuiFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _spin(self, cond, timeout=10.0):
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def _window(self, tmp: Path):
        from nztv.gui.main_window import MainWindow

        v = tmp / "v.mp4"
        v.write_bytes(b"")
        p = Project(video=str(v), duration=5.0, width=320, height=180, fps=25.0)
        p.save()
        w = MainWindow()
        w.proj = Project.load(str(v))
        w._load_settings()
        return w

    def test_dialog_prefills_from_settings_and_returns_edits(self):
        from nztv.gui.main_window import RunAllDialog

        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            w.proj.settings.update(source="speech", ocr_interval=0.3, cover_scope="all", speed=1.2, full_scan=True)
            d = RunAllDialog(w)
            v = d.values()
            self.assertEqual((v["source"], v["ocr_interval"], v["cover_scope"], v["full_scan"]), ("speech", 0.3, "all", True))
            self.assertAlmostEqual(v["speed"], 1.2)
            d.scope.setCurrentIndex(d.scope.findData("every"))
            d.context.setPlainText("video mèo")
            d.detect.setChecked(False)
            v = d.values()
            self.assertEqual((v["cover_scope"], v["context"], v["detect_covers"]), ("every", "video mèo", False))

    def test_cancel_runs_nothing_and_confirm_stops_after_step_4_until_user_continues(self):
        from nztv.gui import main_window as mw

        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            seen = []
            with mock.patch.object(mw.pipeline, "run_prepare", side_effect=lambda *a, **k: seen.append("prepare")), \
                 mock.patch.object(mw.pipeline, "step_render", side_effect=lambda *a, **k: seen.append("render") or "out.mp4"), \
                 mock.patch.object(w, "_offer_open"):
                with mock.patch.object(mw.RunAllDialog, "exec", return_value=QDialog.DialogCode.Rejected):
                    w.run_all()
                self.assertEqual((seen, w.task), ([], None), "Hủy: không chạy gì")

                with mock.patch.object(mw.RunAllDialog, "exec", return_value=QDialog.DialogCode.Accepted):
                    w.run_all()
                self.assertTrue(self._spin(lambda: "prepare" in seen and getattr(w, "_pause_box", None) is not None
                                           and w._pause_box.isVisible()), "xong bước 1–4 phải hiện hộp kiểm tra")
                self.app.processEvents()
                self.assertEqual(seen, ["prepare"], "chưa được dựng khi người dùng chưa xác nhận")
                self.assertFalse(w._pause_box.isModal(), "hộp không chặn cửa sổ chính để còn kiểm tra")
                go = [b for b in w._pause_box.buttons() if "Tiếp tục" in b.text()][0]
                go.click()
                self.assertTrue(self._spin(lambda: seen == ["prepare", "render"]), seen)

    def test_choosing_to_check_manually_never_renders(self):
        from nztv.gui import main_window as mw

        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            seen = []
            with mock.patch.object(mw.pipeline, "run_prepare", side_effect=lambda *a, **k: seen.append("prepare")), \
                 mock.patch.object(mw.pipeline, "step_render", side_effect=lambda *a, **k: seen.append("render")):
                with mock.patch.object(mw.RunAllDialog, "exec", return_value=QDialog.DialogCode.Accepted):
                    w.run_all()
                self.assertTrue(self._spin(lambda: getattr(w, "_pause_box", None) is not None and w._pause_box.isVisible()))
                manual = [b for b in w._pause_box.buttons() if "kiểm tra" in b.text()][0]
                manual.click()
                self._spin(lambda: False, timeout=0.5)
                self.assertEqual(seen, ["prepare"])


if __name__ == "__main__":
    unittest.main()
