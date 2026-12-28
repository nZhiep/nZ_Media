"""Thời gian che: nới trước/sau (mặc định chung, bỏ nới theo vùng) và chế độ luôn-hiện."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PIL import Image  # noqa: E402

from nztv import covers, erase  # noqa: E402
from nztv.project import Cover, Project, pad_cover  # noqa: E402

TEXT = "你好世界"


def dets_at(times, box=(100, 100, 200, 40), text=TEXT):
    return [{"t": t, "boxes": [{"x": box[0], "y": box[1], "w": box[2], "h": box[3], "text": text, "score": 0.95}]} for t in times]


class PadHelperTests(unittest.TestCase):
    def test_pad_cover_rules(self):
        c = Cover(1, 0, 0, 10, 10, 2.0, 5.0, "blur")
        p = pad_cover(c, 0.1, 0.2)
        self.assertEqual((p.start, p.end), (1.9, 5.2))
        self.assertEqual((c.start, c.end), (2.0, 5.0), "không đổi bản gốc")
        self.assertEqual(pad_cover(Cover(1, 0, 0, 10, 10, 0.05, 5.0), 0.1, 0.1).start, 0.0, "không âm")
        for kw in (dict(nopad=True), dict(always=True), dict(mode="logo")):
            k = Cover(1, 0, 0, 10, 10, 2.0, 5.0, **{"mode": "blur", **kw})
            self.assertEqual((pad_cover(k, 0.3, 0.3).start, pad_cover(k, 0.3, 0.3).end), (2.0, 5.0), kw)
        self.assertEqual(pad_cover(Cover(1, 0, 0, 10, 10, 2.0, 1e9), 0.1, 0.1).end, 1e9, "“hết video” giữ nguyên")

    def test_project_pad_settings_default_clamp_and_padded_covers(self):
        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "v.mp4"
            v.write_bytes(b"")
            p = Project(video=str(v), duration=9.0, width=64, height=64, fps=25.0)
            self.assertEqual(p.cover_pad(), (0.1, 0.1))
            p.settings.update(cover_pad_before=0.25, cover_pad_after="x")
            self.assertEqual(p.cover_pad(), (0.25, 0.1), "giá trị hỏng → mặc định")
            p.settings.update(cover_pad_before=99)
            self.assertEqual(p.cover_pad()[0], 2.0, "kẹp tối đa 2 giây")
            p.settings.update(cover_pad_before=0.2, cover_pad_after=0.3)
            p.covers = [Cover(1, 0, 0, 9, 9, 1.0, 2.0, "blur"), Cover(2, 0, 0, 9, 9, 1.0, 2.0, "blur", nopad=True)]
            a, b = p.padded_covers()
            self.assertEqual(((a.start, a.end), (b.start, b.end)), ((0.8, 2.3), (1.0, 2.0)))


class SpanTests(unittest.TestCase):
    def _spans(self, c, dets, pad=(0.0, 0.0)):
        return erase._sentence_spans_for_cover(c, dets, 0.5, 400, 400, pad=pad, end_cap=99.0)

    def test_pad_extends_only_the_outer_edges_of_the_first_and_last_sentence(self):
        # hai câu liền nhau (nội dung khác nhau): chỉ mép ngoài được nới, ranh giới giữa hai câu giữ nguyên
        d = dets_at([1.0, 1.5, 2.0], text="你好世界") + dets_at([2.5, 3.0, 3.5], text="再见朋友们")
        d.sort(key=lambda x: x["t"])
        c = Cover(1, 90, 90, 220, 60, 0.0, 10.0, "blur", note="tự phát hiện (OCR)")
        base = self._spans(c, d)
        pad = self._spans(c, d, pad=(0.1, 0.2))
        self.assertEqual(len(base), 2)
        self.assertAlmostEqual(pad[0]["start"], max(0.0, base[0]["start"] - 0.1), places=3)
        self.assertAlmostEqual(pad[-1]["end"], base[-1]["end"] + 0.2, places=3)
        self.assertEqual((pad[0]["end"], pad[1]["start"]), (base[0]["end"], base[1]["start"]), "ranh giới giữa hai câu không đổi")

    def test_pad_extends_inner_gap_edges_but_keeps_adjacent_boundary_and_clamps_crossing(self):
        # Hai câu cách nhau khoảng trống 1.0s (câu 1: 1.0,1.5 -> [0.5,2.0]; câu 2: 3.5,4.0 -> [3.0,4.5])
        d = dets_at([1.0, 1.5], text="你好世界") + dets_at([3.5, 4.0], text="再见朋友们")
        d.sort(key=lambda x: x["t"])
        c = Cover(1, 90, 90, 220, 60, 0.0, 10.0, "blur", note="tự phát hiện (OCR)")
        base = self._spans(c, d, pad=(0.0, 0.0))
        self.assertEqual([(s["start"], s["end"]) for s in base], [(0.5, 2.0), (3.0, 4.5)])

        # pad=(0.3, 0.4): mép ngoài và cả 2 mép giáp khoảng trống đều được nới
        padded = self._spans(c, d, pad=(0.3, 0.4))
        self.assertEqual([(s["start"], s["end"]) for s in padded], [(0.2, 2.4), (2.7, 4.9)])

        # pad lớn hơn nửa khoảng trống: kẹp gặp nhau tại điểm giữa, không chồng nhau
        clamped = self._spans(c, d, pad=(0.8, 0.8))
        self.assertAlmostEqual(clamped[0]["end"], clamped[1]["start"], places=3)
        self.assertGreater(clamped[0]["end"], 2.0)
        self.assertLess(clamped[1]["start"], 3.0)

    def test_nopad_cover_is_not_padded(self):
        d = dets_at([2.0, 2.5, 3.0])
        c = Cover(1, 90, 90, 220, 60, 0.0, 10.0, "blur", nopad=True)
        self.assertEqual(self._spans(c, d, pad=(0.3, 0.3)), self._spans(c, d))

    def test_always_gives_one_continuous_span_even_when_ocr_missed_the_middle(self):
        d = dets_at([1.0, 1.5, 6.0])          # OCR bỏ sót 2.0–5.5
        c = Cover(1, 90, 90, 220, 60, 0.0, 10.0, "blur", always=True)
        sp = self._spans(c, d, pad=(0.5, 0.5))
        self.assertEqual(len(sp), 1)
        self.assertEqual((sp[0]["start"], sp[0]["end"]), (0.0, 10.0), "đúng từ Từ đến Đến, không nới, không dò")
        self.assertEqual(len(sp[0]["indices"]), 3)
        c2 = Cover(1, 90, 90, 220, 60, 0.0, 1e9, "blur", always=True)
        self.assertEqual(self._spans(c2, d)[0]["end"], 99.0, "“hết video” bị kẹp theo end_cap")

    def test_always_without_any_ocr_hit_returns_nothing_so_caller_falls_back_to_whole_box(self):
        c = Cover(1, 0, 0, 20, 20, 0.0, 10.0, "blur", always=True)
        self.assertEqual(self._spans(c, dets_at([1.0], box=(300, 300, 50, 20))), [])


class ErasePipelineTests(unittest.TestCase):
    def _project(self, **cover_kw):
        import test_erase as T

        h = T.CleanPlateTests()
        h.setUp()
        self.addCleanup(h._tmp.cleanup)
        p, _ = h._project([(76, 10, "x", True)] * 4, duration=2.0)   # 4 mẫu 0,0–1,5 giây, chữ luôn có
        p.covers = [Cover(1, 60, 112, 160, 44, 0.0, 2.0, "blur", "#888888", note="tự phát hiện (OCR)", **cover_kw)]
        p.save()
        return p

    def test_regions_are_padded_by_default_and_unpadded_when_cover_opts_out(self):
        p = self._project()
        p.covers[0].start, p.covers[0].end = 0.5, 1.5
        p.settings.update(cover_pad_before=0.0, cover_pad_after=0.0)
        base = erase.prepare_erase_regions(p, force=True, refine=False)
        p.settings.update(cover_pad_before=0.2, cover_pad_after=0.3)
        padded = erase.prepare_erase_regions(p, force=True, refine=False)
        self.assertLess(min(r.start for r in padded), min(r.start for r in base) + 1e-6)
        self.assertGreaterEqual(max(r.end for r in padded), max(r.end for r in base) + 0.3 - 1e-6)
        p.covers[0].nopad = True
        off = erase.prepare_erase_regions(p, force=True, refine=False)
        self.assertEqual((min(r.start for r in off), max(r.end for r in off)), (min(r.start for r in base), max(r.end for r in base)))

    def test_signature_changes_when_pad_or_flags_change_so_cache_is_not_stale(self):
        p = self._project()
        s0 = erase._project_signature(p)
        p.settings["cover_pad_before"] = 0.4
        s1 = erase._project_signature(p)
        p.covers[0].always = True
        s2 = erase._project_signature(p)
        p.covers[0].nopad = True
        s3 = erase._project_signature(p)
        self.assertEqual(len({s0, s1, s2, s3}), 4)

    def test_always_region_runs_the_whole_cover_time(self):
        p = self._project(always=True)
        p.covers[0].start, p.covers[0].end = 0.0, 2.0
        regs = erase.prepare_erase_regions(p, force=True, refine=False)
        self.assertTrue(regs)
        self.assertEqual((min(r.start for r in regs), max(r.end for r in regs)), (0.0, 2.0))


class DetectAlwaysTests(unittest.TestCase):
    def test_roi_always_merges_into_one_continuous_cover_with_the_flag(self):
        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "v.mp4"
            v.write_bytes(b"")
            p = Project(video=str(v), duration=12.0, width=400, height=300, fps=25.0)
            p.dir.mkdir(parents=True, exist_ok=True)
            fr = []
            for i in range(8):
                f = p.dir / f"f_{i}.png"
                Image.new("RGB", (400, 300), (90, 90, 90)).save(f)
                fr.append(f)
            dets = dets_at([0, 1, 2, 3, 4, 5], box=(60, 40, 120, 30)) + dets_at([6, 7], box=(220, 80, 100, 30), text="水印文字")
            dets = [{"t": d["t"], "boxes": d["boxes"]} for d in sorted(dets, key=lambda x: x["t"])]
            seen = {}

            def fake_scan(project, interval, **kw):
                seen["interval"] = interval
                return dets, fr, (0, 0)

            with mock.patch.object(covers, "scan", fake_scan), mock.patch("nztv.erase.prepare_erase_regions"):
                found = covers.detect(p, interval=0.5, roi=(50, 30, 300, 100), trange=None, always=True)
            self.assertGreaterEqual(seen["interval"], covers.ALWAYS_INTERVAL, "chữ luôn hiện: quét thưa")
            self.assertEqual(len(found), 1)
            c = found[0]
            self.assertTrue(c.always)
            self.assertEqual((c.start, c.end), (0.0, 12.0))
            self.assertTrue(c.x <= 60 and c.x + c.w >= 320 and c.y <= 40 and c.y + c.h >= 110, (c.x, c.y, c.w, c.h))
            self.assertEqual(len(p.covers), 1)


class CliTests(unittest.TestCase):
    def test_set_and_pad_commands_update_project(self):
        import cli

        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "v.mp4"
            v.write_bytes(b"")
            p = Project(video=str(v), duration=5.0, width=64, height=64, fps=25.0)
            p.covers = [Cover(1, 0, 0, 9, 9, 0, 5, "blur"), Cover(2, 0, 0, 9, 9, 0, 5, "blur")]
            p.save()
            self.assertEqual(cli.main(["covers", "set", str(v), "--id", "1", "--always", "--no-pad"]), 0)
            q = Project.load(str(v))
            self.assertEqual([(c.always, c.nopad) for c in q.covers], [(True, True), (False, False)])
            self.assertEqual(cli.main(["covers", "set", str(v), "--id", "all", "--pad", "--no-always"]), 0)
            q = Project.load(str(v))
            self.assertEqual([(c.always, c.nopad) for c in q.covers], [(False, False)] * 2)
            self.assertEqual(cli.main(["covers", "pad", str(v), "--pad-before", "0.25", "--pad-after", "0.05"]), 0)
            self.assertEqual(Project.load(str(v)).cover_pad(), (0.25, 0.05))


try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except Exception:  # noqa: BLE001
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "cần PySide6 (chạy bằng Python dùng chung)")
class TableTests(unittest.TestCase):
    def test_bulk_buttons_and_check_cells_edit_covers_and_pad_spins_persist(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        from nztv.gui.main_window import COL_ALWAYS, COL_PAD, MainWindow

        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "v.mp4"
            v.write_bytes(b"")
            p = Project(video=str(v), duration=9.0, width=320, height=180, fps=25.0)
            p.covers = [Cover(i, 0, 0, 9, 9, 0, 5, "blur") for i in (1, 2, 3)]
            p.save()
            w = MainWindow()
            w.proj = Project.load(str(v))
            w._load_settings()
            w._fill_covers()
            tb = w.cover_table
            sm = tb.selectionModel()
            tb.selectRow(0)
            sm.select(tb.model().index(1, 0), sm.SelectionFlag.Select | sm.SelectionFlag.Rows)
            w.bulk_cover("always", True)
            w.bulk_cover("pad", False)
            self.assertEqual([(c.always, c.nopad) for c in w.proj.covers], [(True, True), (True, True), (False, False)])
            tb.item(2, COL_ALWAYS).setCheckState(Qt.CheckState.Checked)
            tb.item(0, COL_PAD).setCheckState(Qt.CheckState.Checked)
            self.assertEqual([(c.always, c.nopad) for c in w.proj.covers], [(True, False), (True, True), (True, False)])
            w.pad_before.setValue(0.3)
            w._collect_settings()
            self.assertEqual(w.proj.cover_pad(), (0.3, 0.1))
            w.focus_always.setChecked(True)
            w._collect_settings()
            self.assertTrue(w.proj.settings["scan_always"])

    def test_click_on_a_cover_row_jumps_to_its_start_but_not_when_selection_is_programmatic_or_multiple(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        from nztv.gui.main_window import COL_PAD, MainWindow

        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "v.mp4"
            v.write_bytes(b"")
            p = Project(video=str(v), duration=20.0, width=320, height=180, fps=25.0)
            p.covers = [Cover(1, 0, 0, 9, 9, 3.3, 5.0, "blur"), Cover(2, 0, 0, 9, 9, 12.5, 15.0, "blur"),
                        Cover(3, 0, 0, 9, 9, 0.0, 99.0, "blur", always=True)]
            p.save()
            w = MainWindow()
            w.proj = Project.load(str(v))
            w.slider.setRange(0, 200)
            w._load_settings()
            w._fill_covers()
            tb = w.cover_table
            with mock.patch.object(tb, "hasFocus", return_value=False):      # app tự chọn (vd vừa vẽ hộp): không nhảy
                tb.selectRow(1)
            self.assertEqual(w.slider.value(), 0)
            with mock.patch.object(tb, "hasFocus", return_value=True):
                tb.setCurrentCell(0, 1)
                self.assertEqual(w.slider.value(), 33, "đúng mốc bắt đầu do công cụ xác định (3,3 s)")
                tb.setCurrentCell(1, 1)
                self.assertEqual(w.slider.value(), 125)
                tb.setCurrentCell(2, COL_PAD)
                self.assertEqual(w.slider.value(), 125, "bấm cột tích không nhảy")
                tb.setCurrentCell(2, 1)
                self.assertEqual(w.slider.value(), 0, "vùng luôn hiện bắt đầu từ 0")
            with mock.patch.object(tb, "hasFocus", return_value=False):
                tb.selectRow(0)
                sm = tb.selectionModel()
                sm.select(tb.model().index(1, 0), sm.SelectionFlag.Select | sm.SelectionFlag.Rows)
            w.slider.setValue(7)
            with mock.patch.object(tb, "hasFocus", return_value=True):
                sm.setCurrentIndex(tb.model().index(1, 1), sm.SelectionFlag.NoUpdate)    # đang chọn 2 vùng
                self.assertEqual(len({i.row() for i in tb.selectedIndexes()}), 2)
                self.assertEqual(w.slider.value(), 7, "chọn nhiều vùng: không nhảy")


if __name__ == "__main__":
    unittest.main()
