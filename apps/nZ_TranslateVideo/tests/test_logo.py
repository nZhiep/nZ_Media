"""Test kiểu vùng che `logo`: dán logo kênh lên vật cần che (đứng yên hoặc chạy theo đường đi).

Chạy (từ thư mục nZ_TranslateVideo):  python tests/test_logo.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image  # noqa: E402

from nztv import erase, logo, media, nzm_render, render  # noqa: E402
from nztv.project import Cover, Project, Segment  # noqa: E402

HAVE_NZM = nzm_render.available()
try:
    FF = media.find_ffmpeg()
except Exception:
    FF = None


def sh(*args: str) -> None:
    r = subprocess.run([FF, "-y", "-v", "error", *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def _project(tmp: Path, covers: list[Cover]) -> Project:
    p = Project(video=str(tmp / "clip.mp4"), duration=4.0, width=320, height=240, fps=25.0, has_audio=False)
    p.covers = covers
    return p


class BadgeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_default_logo_is_bundled(self):
        self.assertTrue(logo.DEFAULT_LOGO.is_file(), "thiếu assets/logo.png (logo hệ thống)")
        self.assertEqual(logo.resolve_logo(None), logo.DEFAULT_LOGO)

    def test_custom_logo_setting_wins_only_if_file_exists(self):
        p = _project(self.tmp, [])
        p.settings["cover_logo"] = str(self.tmp / "khong_co.png")
        self.assertEqual(logo.resolve_logo(p), logo.DEFAULT_LOGO)
        mine = self.tmp / "mine.png"
        Image.new("RGBA", (8, 8), (1, 2, 3, 255)).save(mine)
        p.settings["cover_logo"] = str(mine)
        self.assertEqual(logo.resolve_logo(p), mine)

    def test_badge_has_rounded_plate_logo_in_centre_and_is_cached(self):
        p = _project(self.tmp, [])
        c = Cover(1, 40, 60, 120, 40, mode="logo", color="#102030")
        b = logo.make_badge(p, c, out_dir=self.tmp / "b")
        with Image.open(b) as im0:
            self.assertEqual(im0.size, logo.badge_size(c))
        w, h = logo.badge_size(c)
        self.assertEqual((w, h), (128, 48))      # 120x40 + 2*MARGIN
        im = Image.open(b).convert("RGBA")
        self.assertEqual(im.getpixel((0, 0))[3], 0, "góc bo phải trong suốt")
        self.assertEqual(im.getpixel((w // 2, 2))[:4], (0x10, 0x20, 0x30, 255), "nền huy hiệu phải đúng màu chọn")
        centre = im.getpixel((w // 2, h // 2))
        self.assertNotEqual(centre[:3], (0x10, 0x20, 0x30), "giữa huy hiệu phải là logo")
        self.assertEqual(logo.make_badge(p, c, out_dir=self.tmp / "b"), b)

    def test_overlays_static_and_path(self):
        p = _project(self.tmp, [
            Cover(1, 40, 60, 100, 30, 1.0, 2.0, "logo"),
            Cover(2, 0, 0, 20, 20, 0.5, 3.5, "logo", path=[[0.5, 10, 10, 20, 20], [3.5, 200, 100, 40, 40]]),
            Cover(3, 5, 5, 50, 50, 0.0, 9.0, "solid"),
        ])
        import nztv.logo as L
        ovs = L.overlays_for(p)
        self.assertEqual(len(ovs), 2, "chỉ vùng kiểu logo mới thành overlays")
        a, b = ovs
        self.assertEqual((a["x"], a["y"], a["w"], a["h"]), (36, 56, 108, 38))
        self.assertEqual((a["start"], a["end"]), (1.0, 2.0))
        self.assertNotIn("path", a)
        self.assertEqual(b["path"][0], [0.5, 6, 6, 28, 28])
        self.assertEqual(b["path"][1], [3.5, 196, 96, 48, 48])
        self.assertTrue(Path(a["image"]).is_file() and Path(b["image"]).is_file())
        with Image.open(b["image"]) as im1:
            self.assertEqual(im1.size, (48, 48), "huy hiệu tạo ở cỡ lớn nhất trên đường đi")

    def test_timeline_contains_overlays_and_erase_ignores_logo_covers(self):
        p = _project(self.tmp, [Cover(1, 40, 60, 100, 30, 1.0, 2.0, "logo")])
        tl, _ = nzm_render.build_timeline(p, None, self.tmp / "o.mp4", project_dir=self.tmp)
        self.assertEqual(len(tl["overlays"]), 1)
        self.assertNotIn("erase_regions", tl)
        self.assertEqual(erase.prepare_erase_regions(p), [])


@unittest.skipUnless(FF, "cần ffmpeg")
class RenderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        sh("-f", "lavfi", "-i", "color=c=0x00aa00:s=320x240:d=4:r=25", "-c:v", "libx264", "-pix_fmt", "yuv420p",
           str(self.tmp / "clip.mp4"))
        self.p = Project.load_or_create(self.tmp / "clip.mp4")
        self.p.segments = [Segment(1, 0.0, 0.2, zh="", vi="")]

    def _px(self, out: Path, t: float, xy: tuple[int, int]) -> tuple[int, int, int]:
        png = self.tmp / f"f_{out.stem}_{t}.png"
        sh("-ss", str(t), "-i", str(out), "-frames:v", "1", str(png))
        return Image.open(png).convert("RGB").getpixel(xy)

    @staticmethod
    def _is_green(px) -> bool:
        return px[1] > 120 and px[0] < 60 and px[2] < 60

    def _check_static(self, engine: str):
        self.p.covers = [Cover(1, 100, 80, 120, 60, 1.0, 3.0, "logo", "#cc0000", note="thủ công")]
        out = self.tmp / f"static_{engine}.mp4"
        logs: list[str] = []
        render.render(self.p, out=out, with_voice=False, engine=engine, sub_position="bottom", log=logs.append)
        self.assertTrue(out.is_file())
        if engine == "nzm":   # phải chạy THẬT bằng nzm, không được lặng lẽ lùi sang FFmpeg
            self.assertTrue(any("nzm (GPU)" in m for m in logs) and not any("nzm lỗi" in m for m in logs), logs)
        px_in = self._px(out, 2.0, (106, 84))       # góc huy hiệu (trong vùng + lề) -> nền đỏ, KHÔNG xanh lá
        self.assertGreater(px_in[0], 150, f"{engine}: phải thấy nền huy hiệu đỏ ở 2.0s, nhận {px_in}")
        self.assertFalse(self._is_green(self._px(out, 2.0, (160, 110))), f"{engine}: giữa huy hiệu phải là logo")
        self.assertTrue(self._is_green(self._px(out, 0.5, (106, 84))), f"{engine}: trước giờ phải còn nền xanh")
        self.assertTrue(self._is_green(self._px(out, 3.6, (106, 84))), f"{engine}: sau giờ phải còn nền xanh")

    def test_static_logo_cover_classic(self):
        self._check_static("classic")

    @unittest.skipUnless(HAVE_NZM, "cần nzm")
    def test_static_logo_cover_nzm(self):
        self._check_static("nzm")

    @unittest.skipUnless(HAVE_NZM, "cần nzm")
    def test_moving_logo_follows_path_on_nzm(self):
        """Huy hiệu 40x40 trượt từ trái (t=0.5) sang phải (t=3.5): ở mỗi thời điểm phải nằm đúng chỗ, chỗ cũ trả lại nền."""
        self.p.covers = [Cover(1, 20, 100, 40, 40, 0.5, 3.5, "logo", "#cc0000", note="thủ công",
                               path=[[0.5, 20, 100, 40, 40], [3.5, 260, 100, 40, 40]])]
        out = self.tmp / "moving.mp4"
        logs: list[str] = []
        render.render(self.p, out=out, with_voice=False, engine="nzm", sub_position="bottom", log=logs.append)
        self.assertFalse(any("nzm lỗi" in m for m in logs), logs)
        # t=1.0: x = 20 + 240*(0.5/3.0) = 60 -> góc huy hiệu (62,102) đỏ; vị trí đầu (22,102) đã trả lại nền
        self.assertGreater(self._px(out, 1.0, (62, 102))[0], 150)
        self.assertTrue(self._is_green(self._px(out, 1.0, (24, 102))))
        # t=3.0: x = 20 + 240*(2.5/3.0) = 220 -> góc (222,102) đỏ; vị trí lúc 1.0s (62,102) lại xanh
        self.assertGreater(self._px(out, 3.0, (222, 102))[0], 150)
        self.assertTrue(self._is_green(self._px(out, 3.0, (62, 102))))


if __name__ == "__main__":
    unittest.main()
