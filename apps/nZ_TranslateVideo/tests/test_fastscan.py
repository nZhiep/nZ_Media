"""Quét nhanh: dải ngang quanh chữ chồng, dùng lại kết quả khi chữ không đổi, cache tương thích."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from nztv import covers, fastscan, textcand  # noqa: E402
from nztv.project import Project  # noqa: E402

W, H = 540, 960


def background(i: int, moving: bool = True) -> Image.Image:
    """Nền dốc màu mượt, dịch chuyển theo khung (như cảnh quay chuyển động); không có điểm sáng + viền tối."""
    xs = (np.arange(W)[None, :] + (i * 37 if moving else 0)) % W
    ys = np.arange(H)[:, None]
    arr = np.zeros((H, W, 3), np.uint8)
    arr[..., 0] = 90 + (xs * 60 // W)
    arr[..., 1] = 70 + (ys * 50 // H)
    arr[..., 2] = 60
    return Image.fromarray(arr)


def draw_caption(im: Image.Image, y: int, seed: int = 0) -> Image.Image:
    """Dòng chữ giả: các thanh trắng có viền đen (như phụ đề cứng), `seed` đổi bố cục nét để mô phỏng câu khác."""
    d = ImageDraw.Draw(im)
    x = 80
    for k in range(12):
        w = 8 + ((k * 5 + seed * 7) % 3) * 3
        h = 36 + ((k + seed) % 2) * 6
        d.rectangle((x - 3, y - 3, x + w + 3, y + h + 3), fill=(0, 0, 0))
        d.rectangle((x, y, x + w, y + h), fill=(255, 255, 255))
        x += w + 14 + (seed % 3)
    return im


class StripsTests(unittest.TestCase):
    def test_strips_pad_merge_snap_and_clamp(self):
        # hai hộp gần nhau → gộp một dải; dải làm tròn lên bội 32; nằm trong khung
        s = fastscan.strips([(10, 100, 200, 30), (10, 140, 200, 30)], k=2.0, height=1920)
        self.assertEqual(len(s), 1)
        (a, b), = s
        self.assertEqual((b - a) % fastscan.SNAP, 0)
        self.assertTrue(a <= 100 * 2 and b >= 170 * 2)
        s2 = fastscan.strips([(0, 5, 100, 10)], k=2.0, height=1920)       # sát mép trên: kẹp ≥ 0
        self.assertEqual(s2[0][0], 0)
        s3 = fastscan.strips([(0, 940, 100, 10)], k=2.0, height=1920)      # sát mép dưới: kẹp ≤ height
        self.assertLessEqual(s3[0][1], 1920)
        self.assertGreaterEqual(s3[0][1] - s3[0][0], fastscan.MIN_STRIP)
        s4 = fastscan.strips([(0, 100, 100, 30), (0, 600, 100, 30)], k=2.0, height=1920)
        self.assertEqual(len(s4), 2, "hai dòng xa nhau là hai dải riêng")


class CandidateTests(unittest.TestCase):
    def test_caption_is_found_and_plain_moving_scene_is_not(self):
        fr = [np.asarray(draw_caption(background(i), 700)) for i in range(6)]
        c = textcand.candidates(fr)
        for i in range(6):
            self.assertTrue(any(y <= 700 + 20 <= y + h for _x, y, _w, h in c[i]), f"khung {i} phải thấy dòng chữ ở y≈700")
        clean = textcand.candidates([np.asarray(background(i)) for i in range(6)])
        self.assertEqual(sum(map(len, clean)), 0, "cảnh trơn không được sinh ứng viên")

    def test_one_frame_dropout_is_bridged_by_neighbours(self):
        frames = [np.asarray(draw_caption(background(i), 700)) for i in range(5)]
        frames[2] = np.asarray(background(2))                     # khung 2 "rớt" chữ (nén video)
        c = textcand.candidates(frames)
        self.assertTrue(c[2], "khung kề bên phải phủ chỗ hụt")


class FastDetsTests(unittest.TestCase):
    def _frames(self, tmp: Path, specs):
        paths = []
        for i, sp in enumerate(specs):
            im = background(i)
            if sp is not None:
                draw_caption(im, sp[0], sp[1])
            p = tmp / f"f_{i + 1:05d}.png"
            im.save(p)
            paths.append(p)
        return paths

    def fake_ocr(self):
        calls = []

        def ocr(crops, interval, log=None):
            sizes = []
            for c in crops:
                with Image.open(c) as im:
                    sizes.append(im.size)
            calls.append(sizes)
            return [{"t": 0, "boxes": [{"x": 10, "y": 5, "w": 300, "h": 40, "text": f"c{len(calls)}-{j}", "score": 0.99}]}
                    for j, _ in enumerate(crops)]
        return ocr, calls

    def test_same_caption_over_moving_background_is_read_once_and_new_sentence_is_read_again(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            specs = [None, None, (700, 0), (700, 0), (700, 0), (700, 5), (700, 5), None, None]
            fr = self._frames(tmp, specs)
            ocr, calls = self.fake_ocr()
            dets, st = fastscan.fast_dets(fr, 0.5, tmp / "w", ocr=ocr)
            self.assertEqual(len(dets), 9)
            self.assertEqual([bool(d["boxes"]) for d in dets[2:7]], [True] * 5)
            self.assertEqual((dets[0]["boxes"], dets[8]["boxes"]), ([], []), "xa chữ: không đọc")
            # đọc: 2 khung biên (kề chữ, đọc dự phòng) + khung đầu mỗi câu; dùng lại 3 khung còn lại trong câu
            self.assertEqual((st["read"], st["reused"]), (4, 3), st)
            self.assertEqual(dets[2]["boxes"][0]["text"], dets[4]["boxes"][0]["text"], "cùng câu → cùng kết quả")
            self.assertNotEqual(dets[4]["boxes"][0]["text"], dets[5]["boxes"][0]["text"], "câu mới → đọc lại")
            self.assertEqual([d["t"] for d in dets], [i * 0.5 for i in range(9)])
            # hộp được đưa về toạ độ khung: y = y_dải + y_trong_dải, nằm gần dòng chữ
            by = dets[2]["boxes"][0]["y"]
            self.assertTrue(600 <= by <= 760, by)
            dets[2]["boxes"][0]["x"] = -1
            self.assertNotEqual(dets[3]["boxes"][0]["x"], -1, "các khung dùng lại không được dùng chung đối tượng")
            self.assertEqual(sum(len(c) for c in calls), st["strips"])
            self.assertFalse((tmp / "w" / "crops").exists(), "ảnh cắt tạm phải được dọn")

    def test_no_text_means_no_ocr_call(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            fr = self._frames(tmp, [None] * 5)
            ocr, calls = self.fake_ocr()
            dets, st = fastscan.fast_dets(fr, 1.0, tmp / "w", ocr=ocr)
            self.assertEqual((calls, st["read"]), ([], 0))
            self.assertTrue(all(d["boxes"] == [] for d in dets))


class ScanCacheTests(unittest.TestCase):
    def _proj(self, tmp: Path):
        v = tmp / "v.mp4"
        v.write_bytes(b"")
        p = Project(video=str(v), duration=3.0, width=320, height=200, fps=25.0)
        p.dir.mkdir(parents=True, exist_ok=True)
        return p

    def _fake_extract(self, project, interval, log=None, top=0.0, out_dir=None, **kw):
        out_dir.mkdir(parents=True, exist_ok=True)
        for i in range(3):
            Image.new("RGB", (320, 200), (9, 9, 9)).save(out_dir / f"f_{i + 1:05d}.png")
        return sorted(out_dir.glob("f_*.png"))

    def test_fast_cache_is_not_reused_for_full_scan_but_full_cache_serves_fast(self):
        with tempfile.TemporaryDirectory() as t:
            p = self._proj(Path(t))
            n = {"fast": 0, "full": 0}

            def fake_fast(frames, interval, work_dir, log=None, t_first=0.0, ocr=None):
                n["fast"] += 1
                return [{"t": i * interval, "boxes": []} for i in range(len(frames))], {}

            def fake_full(frames, interval, log=None, t_first=0.0, threads=0):
                n["full"] += 1
                return [{"t": i * interval, "boxes": []} for i in range(len(frames))]

            with mock.patch.object(covers, "extract_frames", self._fake_extract), \
                 mock.patch.object(fastscan, "fast_dets", fake_fast), mock.patch.object(covers, "ocr_frames", fake_full):
                covers.scan(p, 1.0, fast=True)
                covers.scan(p, 1.0, fast=True)
                self.assertEqual(n, {"fast": 1, "full": 0}, "quét nhanh lần hai dùng lại cache")
                covers.scan(p, 1.0, fast=False)
                self.assertEqual(n, {"fast": 1, "full": 1}, "quét đầy đủ không được dùng cache của quét nhanh")
                covers.scan(p, 1.0, fast=True)
                self.assertEqual(n, {"fast": 1, "full": 1}, "quét nhanh dùng được cache quét đầy đủ")
                d = json.loads((p.dir / "ocr_dets.json").read_text(encoding="utf-8"))
                self.assertFalse(d["fast"])


if __name__ == "__main__":
    unittest.main()
