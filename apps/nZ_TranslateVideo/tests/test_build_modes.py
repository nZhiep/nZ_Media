"""Kiểm thử chế độ dựng chọn lọc: chọn 1 hoặc nhiều trong (xoá/che chữ, phụ đề dịch, đổi giọng)."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nztv import erase, media, nzm_render, pipeline, render  # noqa: E402
from nztv.project import Cover, Project, Segment  # noqa: E402

try:
    FF = media.find_ffmpeg()
except Exception:
    FF = None

try:
    from PySide6.QtWidgets import QApplication, QMessageBox

    HAVE_QT = True
except Exception:  # noqa: BLE001
    HAVE_QT = False


def sh(*args: str) -> None:
    r = subprocess.run([FF, "-y", "-v", "error", *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


class PipelineModesTests(unittest.TestCase):
    def _run_prepare_calls(self, settings: dict) -> list[str]:
        calls: list[str] = []
        names = ("step_ocr_source", "step_transcribe", "step_translate", "step_speak", "step_covers", "step_render")
        ps = [mock.patch.object(pipeline, n, side_effect=lambda *a, _n=n, **k: calls.append(_n)) for n in names]
        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "v.mp4"
            v.write_bytes(b"")
            Project(video=str(v), duration=1.0, width=64, height=64, fps=25.0).save()
            for p in ps:
                p.start()
            try:
                pipeline.run_prepare(str(v), settings)
            finally:
                mock.patch.stopall()
        return calls

    def test_only_covers_skips_text_and_voice(self):
        calls = self._run_prepare_calls(dict(source="ocr", with_covers=True, with_subs=False, with_voice=False))
        self.assertEqual(calls, ["step_covers"])

    def test_only_subs_skips_voice_and_covers(self):
        calls = self._run_prepare_calls(dict(source="ocr", with_covers=False, with_subs=True, with_voice=False))
        self.assertEqual(calls, ["step_ocr_source", "step_translate"])

    def test_only_voice_runs_text_and_speak_without_covers(self):
        calls = self._run_prepare_calls(dict(source="speech", with_covers=False, with_subs=False, with_voice=True))
        self.assertEqual(calls, ["step_transcribe", "step_translate", "step_speak"])

    def test_covers_and_subs_skips_voice(self):
        calls = self._run_prepare_calls(dict(source="ocr", with_covers=True, with_subs=True, with_voice=False))
        self.assertEqual(calls, ["step_ocr_source", "step_translate", "step_covers"])

    def test_none_selected_raises(self):
        with self.assertRaises(ValueError):
            self._run_prepare_calls(dict(with_covers=False, with_subs=False, with_voice=False))

    def test_step_render_accepts_compat_verify_flag_and_forwards_modes(self):
        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "v.mp4"
            v.write_bytes(b"")
            p = Project(video=str(v), duration=2.0, width=64, height=64, fps=25.0,
                        covers=[Cover(1, 0, 0, 20, 20, 0.0, 2.0, "solid", "#000000")])
            p.save()
            out_path = Path(t) / "out.mp4"
            with mock.patch.object(render, "render", return_value=out_path) as m_render:
                res = pipeline.step_render(str(v), verify=True, with_covers=False, with_subs=True, with_voice=False)
                self.assertEqual(res, out_path)
                m_render.assert_called_once()
                kw = m_render.call_args.kwargs
                self.assertFalse(kw["with_covers"])
                self.assertTrue(kw["with_subs"])
                self.assertFalse(kw["with_voice"])
                self.assertNotIn("verify", kw)

                m_render.reset_mock()
                res2 = pipeline.step_render(str(v), verify=True, with_covers=True, with_subs=False, with_voice=False)
                self.assertEqual(res2, out_path)
                m_render.assert_called_once()
                kw2 = m_render.call_args.kwargs
                self.assertTrue(kw2["with_covers"])
                self.assertFalse(kw2["with_subs"])
                self.assertFalse(kw2["with_voice"])
                self.assertNotIn("verify", kw2)


class NzmTimelineModesTests(unittest.TestCase):
    def test_build_timeline_respects_with_covers_false(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            p = Project(
                video=str(tmp / "in.mp4"), duration=5.0, width=640, height=360, fps=30.0,
                covers=[Cover(1, 10, 10, 80, 40, 0.0, 5.0, "logo")],
            )
            er = [erase.EraseRegion(0.0, 5.0, 10, 10, 80, 40, "mask.png")]
            tl, _ = nzm_render.build_timeline(
                p, None, tmp / "out.mp4",
                voice_wav=tmp / "v.wav", bgm_wav=tmp / "b.wav",
                erase_regions=er, with_covers=False,
            )
            self.assertNotIn("erase_regions", tl)
            self.assertNotIn("overlays", tl)
            self.assertNotIn("captions", tl)
            self.assertIn("audio", tl)


@unittest.skipUnless(FF, "không có ffmpeg")
class FfmpegModesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        self.video = d / "clip.mp4"
        sh("-f", "lavfi", "-i", "color=c=0x00aa00:s=320x240:d=3:r=25",
           "-f", "lavfi", "-i", "sine=frequency=300:duration=3",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(self.video))
        self.mp3 = d / "voice.mp3"
        sh("-f", "lavfi", "-i", "sine=frequency=880:duration=1.2", str(self.mp3))
        self.p = Project.load_or_create(self.video)
        self.p.segments = [Segment(1, 0.5, 2.5, zh="你好", vi="Xin chào các bạn", audio="voice.mp3", tts_dur=1.2)]
        (self.p.dir / "voice.mp3").write_bytes(self.mp3.read_bytes())
        # Vùng che màu đỏ ở nửa trên (không trùng vùng phụ đề đáy)
        self.p.covers = [Cover(1, 40, 20, 120, 40, 0.0, 3.0, "solid", "#ff0000")]

    def _frame(self, out: Path, t: float):
        from PIL import Image

        png = Path(self._tmp.name) / f"{out.stem}_{t}.png"
        sh("-ss", str(t), "-i", str(out), "-frames:v", "1", str(png))
        return Image.open(png).convert("RGB")

    def _has_white_sub_bottom(self, im) -> bool:
        crop = im.crop((0, 160, 320, 240))
        return sum(1 for px in crop.get_flattened_data() if px[0] > 200 and px[1] > 200 and px[2] > 200) > 20

    def _is_red_cover(self, im) -> bool:
        r, g, _b = im.getpixel((80, 40))
        return r > 200 and g < 60

    def test_only_covers_draws_cover_without_subs(self):
        out = Path(self._tmp.name) / "only_covers.mp4"
        render.render(self.p, out=out, encoder="libx264", with_covers=True, with_subs=False, with_voice=False)
        im = self._frame(out, 1.5)
        self.assertTrue(self._is_red_cover(im), "phải có vùng che đỏ")
        self.assertFalse(self._has_white_sub_bottom(im), "không được có phụ đề trắng")

    def test_only_subs_draws_subs_without_covers(self):
        out = Path(self._tmp.name) / "only_subs.mp4"
        render.render(self.p, out=out, encoder="libx264", with_covers=False, with_subs=True, with_voice=False)
        im = self._frame(out, 1.5)
        self.assertFalse(self._is_red_cover(im), "không được có vùng che đỏ")
        self.assertTrue(self._has_white_sub_bottom(im), "phải có phụ đề trắng ở đáy")

    def test_only_voice_has_neither_covers_nor_subs(self):
        out = Path(self._tmp.name) / "only_voice.mp4"
        render.render(self.p, out=out, encoder="libx264", with_covers=False, with_subs=False, with_voice=True)
        im = self._frame(out, 1.5)
        self.assertFalse(self._is_red_cover(im), "không được có vùng che đỏ")
        self.assertFalse(self._has_white_sub_bottom(im), "không được có phụ đề trắng")
        self.assertTrue(media.probe(out)["has_audio"])


@unittest.skipUnless(HAVE_QT, "cần PySide6 (chạy bằng Python dùng chung)")
class GuiModesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _window(self, tmp: Path):
        from nztv.gui.main_window import MainWindow

        v = tmp / "v.mp4"
        v.write_bytes(b"")
        Project(video=str(v), duration=5.0, width=320, height=180, fps=25.0).save()
        w = MainWindow()
        w.proj = Project.load(str(v))
        w._load_settings()
        w._set_enabled(True)
        return w

    def test_runall_dialog_mode_checkboxes_toggle_groups_and_ok(self):
        from nztv.gui.main_window import RunAllDialog

        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            d = RunAllDialog(w)
            # Chỉ xoá chữ
            d.do_covers.setChecked(True)
            d.do_subs.setChecked(False)
            d.do_voice.setChecked(False)
            self.assertFalse(d._grp_source.isEnabled())
            self.assertFalse(d._grp_trans.isEnabled())
            self.assertFalse(d._grp_voice.isEnabled())
            self.assertTrue(d._grp_covers.isEnabled())
            self.assertTrue(d._ok_btn.isEnabled())
            vals = d.values()
            self.assertEqual((vals["with_covers"], vals["with_subs"], vals["with_voice"], vals["detect_covers"]),
                             (True, False, False, True))

            # Bỏ chọn tất cả -> khóa nút OK
            d.do_covers.setChecked(False)
            self.assertFalse(d._ok_btn.isEnabled())

            # Chỉ đổi giọng -> bật nguồn + dịch + giọng, tắt che chữ
            d.do_voice.setChecked(True)
            self.assertTrue(d._grp_source.isEnabled())
            self.assertTrue(d._grp_trans.isEnabled())
            self.assertTrue(d._grp_voice.isEnabled())
            self.assertFalse(d._grp_covers.isEnabled())
            self.assertTrue(d._ok_btn.isEnabled())
            vals = d.values()
            self.assertEqual((vals["with_covers"], vals["with_subs"], vals["with_voice"], vals["detect_covers"]),
                             (False, False, True, False))

    def test_render_tab_blocks_empty_selection_and_persists_flags(self):
        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            w.with_covers.setChecked(False)
            w.with_subs.setChecked(False)
            w.with_voice.setChecked(False)
            self.assertFalse(w.grp_subs.isEnabled())
            with mock.patch.object(QMessageBox, "information") as m_info, \
                 mock.patch.object(w, "_run") as m_run:
                w.step_render()
                m_info.assert_called_once()
                m_run.assert_not_called()

            w.with_subs.setChecked(True)
            self.assertTrue(w.grp_subs.isEnabled())
            w._collect_settings()
            self.assertEqual(
                (w.proj.settings["with_covers"], w.proj.settings["with_subs"], w.proj.settings["with_voice"]),
                (False, True, False),
            )


if __name__ == "__main__":
    unittest.main()
