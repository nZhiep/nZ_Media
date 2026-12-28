"""Test gom font cho phụ đề (hết cảnh báo libass về font .fon và quét cả thư mục font hệ thống)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nztv import render  # noqa: E402
from nztv.project import Project  # noqa: E402

ENTRIES = [
    ("Arial (TrueType)", "arial.ttf"), ("Arial Bold (TrueType)", "arialbd.ttf"), ("Arial Black (TrueType)", "ariblk.ttf"),
    ("Segoe UI (TrueType)", "segoeui.ttf"), ("Segoe UI Bold (TrueType)", "segoeuib.ttf"),
    ("Be Vietnam Pro (TrueType)", r"C:\Users\x\Fonts\BeVietnamPro-Regular.ttf"),
    ("VGA System Fonts (VGA)", "vgasys.fon"), ("Terminal (VGA)", "vgasyst.fon"), ("Arial Narrow (TrueType)", "arialn.ttf"),
    ("Cambria & Cambria Math (TrueType)", "cambria.ttc"),
]


class Pick(unittest.TestCase):
    def test_family_with_bold_variants_and_no_bitmap_fonts(self):
        got = render.pick_font_files(ENTRIES, ["Arial"])
        self.assertEqual(got, ["arial.ttf", "arialbd.ttf", "ariblk.ttf", "arialn.ttf"])
        self.assertFalse(any(f.endswith(".fon") for f in render.pick_font_files(ENTRIES, ["VGA System Fonts", "Terminal"])))

    def test_user_font_and_fallbacks(self):
        got = render.pick_font_files(ENTRIES, ["Be Vietnam Pro", *render.FALLBACK_FONTS])
        self.assertIn(r"C:\Users\x\Fonts\BeVietnamPro-Regular.ttf", got)
        self.assertIn("segoeui.ttf", got)
        self.assertNotIn("cambria.ttc", got)

    def test_does_not_match_prefix_of_other_family(self):
        self.assertEqual(render.pick_font_files([("Arialic (TrueType)", "x.ttf")], ["Arial"]), [])


class Prepare(unittest.TestCase):
    def test_copies_only_needed_files_into_project_fonts_dir(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            d = Path(d)
            src = d / "sys"
            src.mkdir()
            entries = []
            for name, f in ENTRIES:
                (src / Path(f).name).write_bytes(b"x" * 10)
                entries.append((name, str(src / Path(f).name)))
            proj = Project(video=str(d / "v.mp4"), duration=1.0, width=640, height=360, fps=25.0)
            self.assertEqual(render.prepare_fonts(proj, "Arial", installed=entries), "fonts")
            names = sorted(p.name for p in (proj.dir / "fonts").iterdir() if p.suffix)
            self.assertIn("arial.ttf", names)
            self.assertIn("segoeui.ttf", names)
            self.assertNotIn("vgasyst.fon", names)
            self.assertNotIn("cambria.ttc", names)
            self.assertEqual(render.prepare_fonts(proj, "Arial", installed=entries), "fonts")   # lần 2: dùng lại

    def test_returns_none_when_nothing_matches(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            proj = Project(video=str(Path(d) / "v.mp4"), duration=1.0, width=640, height=360, fps=25.0)
            self.assertIsNone(render.prepare_fonts(proj, "Zzz", installed=[("Foo (TrueType)", "nope.ttf")]))


if __name__ == "__main__":
    unittest.main()
