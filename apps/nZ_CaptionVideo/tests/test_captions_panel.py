"""Test danh sách phụ đề: "Áp dụng"/"Thay tất cả" chỉ cập nhật dòng đổi, không dựng lại cả bảng.

Chạy (từ thư mục nZ_CaptionVideo): .venv\\Scripts\\python.exe -m unittest tests.test_captions_panel -v
Lỗi gốc: mỗi lần Áp dụng dựng lại toàn bộ bảng rồi chọn lại → tua video; 300 câu mất ~9 giây, 1500 câu treo hẳn.
"""
import os
import sys
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from nzcap.doc import CaptionDoc  # noqa: E402
from nzcap.gui.captions_panel import CaptionsPanel  # noqa: E402
from nzcap.project import Word  # noqa: E402
from nzcap.segmenter import Caption, SegmentOptions, _split_lines  # noqa: E402

SEG = SegmentOptions()
TEXT = "hôm nay mình nấu nấm Dơm xào tỏi rất ngon nhé"


def make_doc(n: int) -> CaptionDoc:
    caps = []
    for k in range(n):
        s = k * 2.0
        ws = [Word(s + i * 0.3, s + i * 0.3 + 0.28, t) for i, t in enumerate(TEXT.split())]
        caps.append(Caption(s, s + 2.0, _split_lines(ws, SEG)))
    return CaptionDoc(caps, edited=False)


class DocReplace(unittest.TestCase):
    def test_find_matches_across_auto_line_break(self):
        d = make_doc(1)
        self.assertIn("\n", d.captions[0].text)               # câu bị app tự ngắt dòng giữa "nấm" và "Dơm"
        self.assertEqual(d.replace_all("nấm Dơm", "nấm Rơm", SEG), 1)
        self.assertEqual(d.captions[0].text.replace("\n", " "), TEXT.replace("Dơm", "Rơm"))

    def test_timing_kept_and_empty_find_is_noop(self):
        d = make_doc(1)
        before = [w.start for w in d.captions[0].words]
        d.replace_all("Dơm", "Rơm", SEG)
        self.assertEqual(before, [w.start for w in d.captions[0].words])
        self.assertEqual(d.replace_all("   ", "x", SEG), 0)


class PanelFastPath(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def panel(self, n: int) -> CaptionsPanel:
        p = CaptionsPanel(lambda: SEG)
        p.set_doc(make_doc(n))
        self.seeks, self.changed, self.fills = [], [], []
        p.seek_requested.connect(self.seeks.append)
        p.doc_changed.connect(lambda: self.changed.append(1))
        orig = p._fill_row
        p._fill_row = lambda i: (self.fills.append(i), orig(i))[1]
        return p

    def test_apply_updates_only_that_row_and_does_not_seek(self):
        p = self.panel(200)
        p.select(100)
        self.seeks.clear()
        p.text.setPlainText(p.text.toPlainText().replace("Dơm", "Rơm"))
        p.b_apply.click()
        self.assertEqual(self.fills, [100])
        self.assertEqual(self.seeks, [], "Áp dụng không được tua video")
        self.assertEqual(len(self.changed), 1)
        self.assertIn("Rơm", p.table.item(100, 4).text())
        self.assertIn("Dơm", p.table.item(99, 4).text())

    def test_apply_stays_fast_with_thousands_of_captions(self):
        p = self.panel(3000)
        p.select(1500)
        p.text.setPlainText(p.text.toPlainText().replace("Dơm", "Rơm"))
        t = time.perf_counter()
        p.b_apply.click()
        self.assertLess(time.perf_counter() - t, 0.5)

    def test_replace_all_refreshes_only_changed_rows(self):
        p = self.panel(120)
        p.doc.captions[5].lines = _split_lines([Word(0, 1, "khác")], SEG)     # câu không có "Dơm"
        p.refresh()
        self.fills.clear()
        p.find.setText("nấm Dơm")
        p.repl.setText("nấm Rơm")
        p._replace_all()
        self.assertEqual(len(self.fills), 119)
        self.assertNotIn(5, self.fills)
        self.assertEqual(p.count.text(), "Đã thay ở 119 câu")
        for i, c in enumerate(p.doc.captions):
            self.assertEqual(p.table.item(i, 4).text(), c.text.replace("\n", "  ⏎  "))

    def test_structure_changes_still_rebuild_whole_table(self):
        p = self.panel(30)
        p.select(10)
        p._delete()
        self.assertEqual((p.table.rowCount(), len(p.doc)), (29, 29))
        self.assertEqual(p.table.item(28, 0).text(), "29")


if __name__ == "__main__":
    unittest.main()
