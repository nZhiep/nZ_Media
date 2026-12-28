"""Vị trí phụ đề Việt dùng chung (`nztv.sublayout`) cho ASS, nzm và khung xem trước."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nztv import nzm_render, sublayout, subs  # noqa: E402
from nztv.project import Cover, Project, Segment  # noqa: E402


def _proj(covers=None, settings=None) -> Project:
    p = Project(video="x.mp4", duration=10.0, width=1000, height=1000, fps=30.0)
    p.segments = [Segment(1, 0, 2, zh="你好", vi="Xin chào các bạn")]
    p.covers = covers or []
    p.settings = settings or {}
    return p


class ResolveTests(unittest.TestCase):
    def test_bottom_row_unions_covers_on_same_row_and_ignores_upper_ones(self):
        p = _proj([
            Cover(1, 100, 880, 300, 60),     # hàng dưới, trái
            Cover(2, 450, 885, 300, 55),     # cùng hàng, sát bên phải (cách 50px)
            Cover(3, 100, 100, 800, 60),     # nửa trên: bỏ
            Cover(4, 100, 700, 200, 40),     # nửa dưới nhưng KHÁC hàng (y lệch xa)
        ])
        self.assertEqual(sublayout.bottom_row(p.covers, 1000, 1000), (100, 880, 650, 60))

    def test_cover_mode_centres_text_on_the_covered_row(self):
        p = _proj([Cover(1, 100, 880, 600, 60)])
        pl = sublayout.resolve(p, "cover")
        self.assertEqual(pl.mode, "cover")
        self.assertEqual(pl.anchor, "center")
        self.assertAlmostEqual(pl.cx, 0.40, places=3)   # tâm hàng che = (100 + 300)/1000, KHÔNG phải giữa khung
        self.assertAlmostEqual(pl.cy, 0.91, places=3)
        self.assertAlmostEqual(pl.w, 0.60, places=3)

    def test_auto_follows_cover_else_bottom(self):
        self.assertEqual(sublayout.resolve(_proj([Cover(1, 100, 880, 600, 60)]), "auto").mode, "cover")
        bot = sublayout.resolve(_proj(), "auto")
        self.assertEqual((bot.mode, bot.anchor, bot.cx), ("bottom", "bottom", 0.5))
        self.assertAlmostEqual(bot.cy, 0.95)

    def test_manual_uses_settings_and_clamps_inside_frame(self):
        p = _proj(settings={"sub_manual": {"x": 0.98, "y": 0.5, "w": 0.6}})
        pl = sublayout.resolve(p, "manual")
        self.assertEqual((pl.mode, pl.anchor), ("manual", "center"))
        self.assertAlmostEqual(pl.w, 0.6)
        self.assertAlmostEqual(pl.cx, 0.7)              # kẹp để khối chữ không tràn ra ngoài khung
        self.assertAlmostEqual(pl.cy, 0.5)
        # Chưa kéo lần nào -> dùng vị trí tự động
        self.assertEqual(sublayout.resolve(_proj(), "manual").mode, "bottom")


class OutputTests(unittest.TestCase):
    def test_ass_uses_resolved_placement_and_bottom_keeps_style_margin(self):
        ass = subs.build_ass(_proj([Cover(1, 100, 880, 600, 60)]), position="cover")
        self.assertIn("\\an5\\pos(400,910)", ass)
        ass = subs.build_ass(_proj(settings={"sub_manual": {"x": 0.25, "y": 0.5, "w": 0.5}}), position="manual")
        self.assertIn("\\an5\\pos(250,500)", ass)
        self.assertNotIn("\\pos(", subs.build_ass(_proj(), position="bottom").split("[Events]")[1])

    def test_nzm_timeline_gets_x_y_anchor_from_the_same_placement(self):
        p = _proj([Cover(1, 100, 880, 600, 60)])
        tl, _ = nzm_render.build_timeline(p, "s.srt", "o.mp4", sub_position="cover")
        c = tl["captions"]
        self.assertAlmostEqual(c["x"], 0.40, places=3)
        self.assertAlmostEqual(c["y"], 0.91, places=3)
        self.assertEqual(c["anchor"], "center")
        self.assertAlmostEqual(c["max_width"], 0.60, places=3)

        tl, _ = nzm_render.build_timeline(_proj(), "s.srt", "o.mp4", sub_position="bottom", sub_box=True)
        c = tl["captions"]
        self.assertEqual((c["x"], c["anchor"]), (0.5, "bottom"))
        self.assertLess(c["y"], 0.95)                   # nền đen: nâng lên theo đệm đáy

        tl, _ = nzm_render.build_timeline(p, "s.srt", "o.mp4", sub_position="cover", legacy_captions=True)
        self.assertNotIn("x", tl["captions"])
        self.assertNotIn("anchor", tl["captions"])


if __name__ == "__main__":
    unittest.main()
