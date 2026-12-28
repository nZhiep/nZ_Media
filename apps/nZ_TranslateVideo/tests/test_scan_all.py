"""Test quét chữ toàn màn hình: phân biệt chữ chồng lên video với chữ trong cảnh, và câu chỉ thấy một lần.

Chạy (từ thư mục nZ_TranslateVideo):  python tests/test_scan_all.py
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image, ImageDraw  # noqa: E402

from nztv import covers  # noqa: E402

W, H = 400, 700


def _scene() -> Image.Image:
    """Cảnh có biển hiệu xanh dương chữ trắng-nhạt? KHÔNG: biển nền sáng, nét chữ xanh (chữ trong cảnh)."""
    im = Image.new("RGB", (W, H), (120, 110, 100))
    d = ImageDraw.Draw(im)
    d.rectangle((200, 100, 380, 170), fill=(235, 235, 240))                       # tấm biển nền sáng
    for k in range(6):
        d.rectangle((210 + k * 28, 112, 222 + k * 28, 158), fill=(40, 70, 170))   # nét chữ xanh, không viền
    return im


def _caption(im: Image.Image, y: int, white=True) -> tuple[int, int, int, int]:
    """Chữ chồng kiểu phụ đề: thân trắng/vàng thuần + viền đen. Trả hộp (x, y, w, h)."""
    d = ImageDraw.Draw(im)
    col = (255, 255, 255) if white else (255, 215, 0)
    x0, x1 = 60, 340
    for k in range(7):
        bx = x0 + k * 40
        d.rectangle((bx - 3, y - 3, bx + 17, y + 43), fill=(0, 0, 0))
        d.rectangle((bx, y, bx + 14, y + 40), fill=col)
    return x0 - 3, y - 3, x1 - x0 + 20, 49


class OverlayLikenessTests(unittest.TestCase):
    def test_caption_is_overlay_and_scene_sign_is_not(self):
        im = _scene()
        box = _caption(im, 300)
        rgb = np.asarray(im)
        self.assertTrue(covers.is_overlay_text(rgb, box), covers.overlay_likeness(rgb, box))
        self.assertFalse(covers.is_overlay_text(rgb, (200, 100, 180, 70)), covers.overlay_likeness(rgb, (200, 100, 180, 70)))

    def test_yellow_caption_also_counts(self):
        im = _scene()
        box = _caption(im, 400, white=False)
        self.assertTrue(covers.is_overlay_text(np.asarray(im), box))


class ScanFilterTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        self.frames: list[Path] = []
        self.dets: list[dict] = []
        for i in range(6):
            im = _scene()
            boxes = [{"x": 200, "y": 100, "w": 180, "h": 70, "text": "公安局大厅", "score": 0.9}]   # biển hiệu (cảnh)
            if i in (1, 2, 3):    # câu 1 chồng lên video: ở trên dải dưới (y=300 < 0.55*700), thấy 3 mẫu
                bx = _caption(im, 300)
                boxes.append({"x": bx[0], "y": bx[1], "w": bx[2], "h": bx[3], "text": "你好吗朋友们", "score": 0.99})
            if i == 5:            # câu ngắn chỉ thấy MỘT mẫu nhưng chắc chắn là chữ chồng
                bx = _caption(im, 450, white=False)
                boxes.append({"x": bx[0], "y": bx[1], "w": bx[2], "h": bx[3], "text": "谢谢", "score": 0.99})
            p = tmp / f"f_{i:05d}.png"
            im.save(p)
            self.frames.append(p)
            self.dets.append({"t": i * 0.5, "boxes": boxes})

    def _run(self, scope: str, min_hits: int = 2):
        dets = [dict(d, boxes=[dict(b) for b in d["boxes"]]) for d in self.dets]
        n_ov = covers.mark_overlay_dets(dets, self.frames)
        if scope == "all":
            covers.drop_scene_text(dets, H)
        found = covers.filter_scope(covers.cluster_boxes(dets, 0.5, W, H, min_hits=min_hits), H, scope)
        return n_ov, found

    def test_all_keeps_captions_and_drops_the_sign(self):
        n_ov, found = self._run("all")
        self.assertEqual(n_ov, 4)       # 3 mẫu của câu 1 + 1 mẫu của câu 2
        ys = sorted(c.y for c in found)
        self.assertEqual(len(found), 2, [(c.x, c.y, c.w, c.h) for c in found])
        self.assertTrue(all(y > 250 for y in ys), "không được còn vùng ở chỗ tấm biển (y≈100)")

    def test_every_also_covers_scene_text(self):
        _, found = self._run("every")
        self.assertTrue(any(c.y < 150 for c in found), "chế độ 'cả chữ trong cảnh' phải che cả tấm biển")

    def test_single_sample_caption_survives_but_single_sample_noise_does_not(self):
        _, found = self._run("all")
        self.assertTrue(any(c.y > 400 for c in found), "câu ngắn chỉ có 1 mẫu OCR vẫn phải được che")
        dets = [dict(d, boxes=[dict(b) for b in d["boxes"]]) for d in self.dets]   # không gắn cờ ov -> nhiễu 1 lần bị bỏ
        found2 = covers.cluster_boxes(dets, 0.5, W, H, min_hits=2)
        self.assertFalse(any(c.y > 400 for c in found2))


class FocusRegionTests(unittest.TestCase):
    """Vùng tập trung: chỉ cắt/quét đúng hình chữ nhật + đoạn thời gian, toạ độ hộp quy về khung gốc, xóa chữ hiểu gốc cắt."""

    def test_roi_crop_rect_pads_clamps_and_is_even(self):
        self.assertEqual(covers.roi_crop_rect((100, 200, 300, 80), 1080, 1920, pad=16), (84, 184, 332, 112))
        x, y, w, h = covers.roi_crop_rect((0, 1900, 50, 40), 1080, 1920)      # sát mép: kẹp trong khung
        self.assertTrue(x >= 0 and y >= 0 and x + w <= 1080 and y + h <= 1920)
        self.assertTrue(all(v % 2 == 0 for v in (x, y, w, h)))

    def _fake_project(self, tmp: Path):
        import nztv.project as prj
        vid = tmp / "v.mp4"
        vid.write_bytes(b"")
        p = prj.Project(video=str(vid), duration=6.0, width=320, height=200, fps=25.0)
        p.dir.mkdir(parents=True, exist_ok=True)
        return p

    def test_scan_maps_boxes_to_original_frame_and_times_to_the_window_and_caches_by_region(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as t:
            p = self._fake_project(Path(t))
            calls = {"extract": 0}

            def fake_extract(project, interval, log=None, top=0.0, out_dir=None, crop=None, trange=None):
                calls["extract"] += 1
                out_dir.mkdir(parents=True, exist_ok=True)
                n = 4
                for i in range(n):
                    Image.new("RGB", (crop[2], crop[3]) if crop else (320, 200), (9, 9, 9)).save(out_dir / f"f_{i + 1:05d}.png")
                return sorted(out_dir.glob("f_*.png"))

            def fake_ocr(frames, interval, log=None, t_first=0.0):
                return [{"t": round(t_first + i * interval, 3), "boxes": [{"x": 5, "y": 7, "w": 30, "h": 10, "text": "你好", "score": 0.99}]}
                        for i in range(len(frames))]

            with mock.patch.object(covers, "extract_frames", fake_extract), mock.patch.object(covers, "ocr_frames", fake_ocr):
                dets, frames, origin = covers.scan(p, 0.5, roi=(100, 60, 120, 40), trange=(2.0, 4.0))
                x0, y0, cw, ch = covers.roi_crop_rect((100, 60, 120, 40), 320, 200)
                self.assertEqual(origin, (x0, y0))
                self.assertEqual((dets[0]["boxes"][0]["x"], dets[0]["boxes"][0]["y"]), (5 + x0, 7 + y0))
                self.assertEqual([d["t"] for d in dets], [2.0, 2.5, 3.0, 3.5], "thời điểm phải là giờ thật của đoạn đã chọn")
                covers.scan(p, 0.5, roi=(100, 60, 120, 40), trange=(2.0, 4.0))
                self.assertEqual(calls["extract"], 1, "cùng vùng + đoạn thời gian thì dùng lại cache")
                covers.scan(p, 0.5, roi=(100, 60, 130, 40), trange=(2.0, 4.0))
                self.assertEqual(calls["extract"], 2, "đổi vùng thì phải quét lại")
                covers.scan(p, 0.5)                                    # toàn khung không được dùng nhầm cache của vùng nhỏ
                self.assertEqual(calls["extract"], 3)

    def test_erase_understands_cropped_frames(self):
        """Khung trong frames/ chỉ là hình chữ nhật của vùng tập trung: mặt nạ vẫn phải dựng được ở toạ độ khung gốc."""
        import json

        import test_erase as T
        from nztv import erase

        helper = T.CleanPlateTests()
        helper.setUp()
        self.addCleanup(helper._tmp.cleanup)
        p, bg = helper._project([(76, 10, "x", True)] * 3, duration=2.0)
        cx, cy, cw, ch = 40, 90, 240, 90                              # vùng cắt chứa dòng chữ (y=110..160, x=60..220)
        for f in (p.dir / "frames").glob("f_*.png"):
            Image.open(f).convert("RGB").crop((cx, cy, cx + cw, cy + ch)).save(f)
        od = json.loads((p.dir / "ocr_dets.json").read_text(encoding="utf-8"))
        od["roi"] = [cx, cy, cw, ch]
        (p.dir / "ocr_dets.json").write_text(json.dumps(od), encoding="utf-8")
        regs = erase.prepare_erase_regions(p, force=True, refine=False)
        self.assertTrue(regs)
        for r in regs:
            self.assertTrue(cx <= r.x and r.x + r.w <= cx + cw and cy <= r.y and r.y + r.h <= cy + ch, (r.x, r.y, r.w, r.h))
        import numpy as np
        m = np.asarray(Image.open(p.dir / regs[0].mask))
        self.assertGreater(int((m > 127).sum()), 30, "mặt nạ nét chữ phải có điểm xóa thật (không rỗng)")


if __name__ == "__main__":
    unittest.main()
