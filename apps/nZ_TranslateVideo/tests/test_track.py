"""Test theo dõi vật chuyển động (logo chạy khắp màn hình) để logo kênh che theo.

Chạy (từ thư mục nZ_TranslateVideo):  python tests/test_track.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402

from nztv import media, nzm_render, track  # noqa: E402
from nztv.project import Cover, Project, Segment  # noqa: E402

try:
    FF = media.find_ffmpeg()
except Exception:
    FF = None

RNG = np.random.default_rng(7)
BG = RNG.integers(60, 180, (240, 320), dtype=np.uint8)                       # nền có hoa văn tĩnh
LOGO = RNG.integers(0, 255, (24, 40), dtype=np.uint8)                        # "logo" có hoa văn riêng (h=24, w=40)


def frame_with_logo(x: int, y: int, bg=BG) -> np.ndarray:
    f = bg.copy()
    f[y:y + 24, x:x + 40] = LOGO
    return f


def path_xy(i: int, n: int) -> tuple[int, int]:
    """Vật đi chéo từ (10,20) tới (250,190) qua n khung."""
    f = i / (n - 1)
    return int(round(10 + 240 * f)), int(round(20 + 170 * f))


class TrackFramesTests(unittest.TestCase):
    def test_follows_diagonal_motion_both_directions_from_a_middle_frame(self):
        n = 40
        frames = [frame_with_logo(*path_xy(i, n)) for i in range(n)]
        i0 = 17
        x0, y0 = path_xy(i0, n)
        tr = track.track_frames(frames, i0, (x0, y0, 40, 24), fps=12.0)
        self.assertEqual(len(tr), n, "phải dò đủ cả hai phía của khung xuất phát")
        self.assertEqual([t["i"] for t in tr], list(range(n)))
        for t in tr:
            ex, ey = path_xy(t["i"], n)
            self.assertLessEqual(abs(t["x"] - ex), 2.0, f"khung {t['i']}: x={t['x']} đúng={ex}")
            self.assertLessEqual(abs(t["y"] - ey), 2.0, f"khung {t['i']}: y={t['y']} đúng={ey}")
        self.assertFalse(any(t["lost"] for t in tr))

    def test_holds_through_short_occlusion_and_stops_when_lost_too_long(self):
        n = 40
        frames = [frame_with_logo(*path_xy(i, n)) for i in range(n)]
        for i in range(15, 18):                      # che khuất 3 khung (0,25s): phải giữ theo quán tính
            frames[i] = BG.copy()
        tr = track.track_frames(frames, 5, (*path_xy(5, n), 40, 24), fps=12.0)
        self.assertEqual(len(tr), n)
        ex, ey = path_xy(25, n)
        self.assertLessEqual(abs(tr[25]["x"] - ex), 3.0, "sau khi hết bị che phải bắt lại đúng vật")
        self.assertTrue(any(t["lost"] for t in tr[15:18]))
        for i in range(15, n):                       # mất vĩnh viễn: dừng sau ~1s thay vì kéo dài vô nghĩa
            frames[i] = BG.copy()
        tr2 = track.track_frames(frames, 5, (*path_xy(5, n), 40, 24), fps=12.0)
        self.assertLess(len(tr2), n)
        self.assertLessEqual(tr2[-1]["i"], 15 + int(track.MAX_LOST_SEC * 12) + 1)

    def test_simplify_reduces_a_straight_path_to_its_endpoints(self):
        keys = [[i / 12, 10 + 6 * i, 20 + 4 * i, 40, 24] for i in range(40)]
        out = track.simplify(keys, 1.0)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0], keys[0])
        self.assertEqual(out[-1], keys[-1])
        bent = [[i / 12, 10 + 6 * i if i < 20 else 10 + 6 * 20, 20, 40, 24] for i in range(40)]   # đổi hướng ở giữa
        self.assertGreaterEqual(len(track.simplify(bent, 1.0)), 3)

    def test_to_path_maps_back_to_original_resolution(self):
        n = 10
        tr = [{"i": i, "x": 5.0 + 2 * i, "y": 8.0, "w": 10.0, "h": 6.0, "score": 1.0, "lost": False} for i in range(n)]
        p = track.to_path(tr, 2.0, 10.0, scale=0.5)
        self.assertEqual(p[0][0], 2.0)
        self.assertEqual(p[0][3:5], [20.0, 12.0])          # w,h ×2
        self.assertAlmostEqual(p[-1][1], (5 + 2 * 9) * 2, delta=1.0)


@unittest.skipUnless(FF, "cần ffmpeg và OpenCV")
class TrackVideoTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        fps, secs = 12, 4
        raw = b"".join(frame_with_logo(*path_xy(i, fps * secs)).tobytes() for i in range(fps * secs))
        self.video = self.tmp / "clip.mp4"
        r = subprocess.run([FF, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "320x240", "-r", str(fps),
                            "-i", "-", "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", str(self.video)],
                           input=raw, capture_output=True)
        if r.returncode != 0:
            self.skipTest("ffmpeg không mã hóa được H.264 ở đây")

    def test_track_video_follows_logo_through_h264(self):
        n = 48
        x, y = path_xy(24, n)                                    # khoanh ở giữa video (t = 2.0s)
        path, info = track.track_video(self.video, 320, 240, (x, y, 40, 24), 2.0, 0.0, 4.0, fps=12.0)
        self.assertGreaterEqual(len(path), 2)
        self.assertLessEqual(len(path), 6, "đường thẳng phải được rút gọn")
        self.assertEqual(info["lost_frames"], 0)
        for t, px, py, pw, ph in path:
            ex, ey = path_xy(min(n - 1, int(round(t * 12))), n)
            self.assertLessEqual(abs(px - ex), 4.0, f"t={t}: x={px} đúng≈{ex}")
            self.assertLessEqual(abs(py - ey), 4.0, f"t={t}: y={py} đúng≈{ey}")
            self.assertAlmostEqual(pw, 40, delta=3)

    def test_track_cover_writes_path_switches_to_logo_mode_and_saves(self):
        p = Project(video=str(self.video), duration=4.0, width=320, height=240, fps=12.0, has_audio=False)
        x, y = path_xy(24, 48)
        p.covers = [Cover(1, x, y, 40, 24, 0.0, 4.0, "solid", note="thủ công")]
        p.dir.mkdir(parents=True, exist_ok=True)
        c = track.track_cover(p, 1, 2.0)
        self.assertEqual(c.mode, "logo")
        self.assertGreaterEqual(len(c.path), 2)
        self.assertEqual((c.x, c.y), (int(round(c.path[0][1])), int(round(c.path[0][2]))))
        self.assertIn("theo dõi", c.note)
        q = Project.load(self.video)
        self.assertEqual(q.covers[0].path, c.path, "đường đi phải được lưu vào dự án")

    @unittest.skipUnless(nzm_render.available(), "cần nzm")
    def test_end_to_end_logo_badge_follows_the_tracked_object_in_the_exported_video(self):
        from PIL import Image

        from nztv import render

        p = Project.load_or_create(self.video)
        p.segments = [Segment(1, 0.0, 0.2, zh="", vi="")]
        x, y = path_xy(24, 48)
        p.covers = [Cover(1, x, y, 40, 24, 0.0, 4.0, "solid", note="thủ công")]
        track.track_cover(p, 1, 2.0)
        out = self.tmp / "out.mp4"
        logs: list[str] = []
        render.render(p, out=out, with_voice=False, engine="nzm", sub_position="bottom", log=logs.append)
        self.assertFalse(any("nzm lỗi" in m for m in logs), logs)

        def patch_std(t: float, bx: int, by: int) -> float:
            png = self.tmp / f"e2e_{t}.png"
            subprocess.run([FF, "-y", "-v", "error", "-ss", str(t), "-i", str(out), "-frames:v", "1", str(png)], check=True)
            a = np.asarray(Image.open(png).convert("L")).astype(float)
            return float(a[by + 1:by + 5, bx + 1:bx + 5].std())

        for t in (0.8, 2.0, 3.4):
            bx, by = path_xy(min(47, int(round(t * 12))), 48)
            self.assertLess(patch_std(t, bx, by), 12.0, f"t={t}: góc huy hiệu phải phẳng (nền huy hiệu), không phải hoa văn ngẫu nhiên")
        bx, by = path_xy(int(round(0.8 * 12)), 48)
        self.assertGreater(patch_std(3.4, bx, by), 25.0, "chỗ cũ của vật phải trả lại hình gốc (hoa văn nền)")


if __name__ == "__main__":
    unittest.main()
