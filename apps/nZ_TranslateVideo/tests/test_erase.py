"""Test bộ trích mặt nạ xóa chữ 2 tầng (`nztv.erase`) và tối ưu chuỗi lọc ASS/boxblur."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nztv import erase, render, subs  # noqa: E402
from nztv.project import Cover, Project, Segment  # noqa: E402


class EraseMaskAndCacheTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_build_stroke_mask_detects_dark_and_bright_text_and_ignores_flat_bright_wall(self):
        # Tạo 3 khung 240x80: bên trái tường trắng tĩnh (245,245,245), bên phải nền gạch di chuyển,
        # ở giữa có chữ đen viền trắng cố định trong hộp (60..180, 20..60).
        rois = []
        for k in range(3):
            im = Image.new("RGB", (240, 80), (245, 245, 245))
            dr = ImageDraw.Draw(im)
            # Nền gạch chuyển động ở nửa phải
            for x in range(110, 240, 14):
                xx = x + k * 4
                dr.line([(xx, 0), (xx, 80)], fill=(170, 170, 150), width=1)
            # "Chữ" đứng yên: thanh đen dày + viền trắng rõ ở (90..150, 30..50)
            dr.rectangle([86, 26, 154, 54], fill=(255, 255, 255))
            dr.rectangle([92, 32, 148, 48], fill=(10, 10, 10))
            rois.append(np.asarray(im, dtype=np.float32))

        mask = erase.build_stroke_mask(rois, (78, 18, 162, 62))
        # Tâm chữ phải được đánh dấu xóa mạnh
        self.assertGreater(int(mask[40, 120]), 200)
        # Tường trắng tĩnh ngoài hộp chữ không được bị ăn nhầm
        self.assertEqual(int(mask[40, 20]), 0)
        # Vùng nền gạch di chuyển ngoài chữ không được bị ăn nhầm
        self.assertEqual(int(mask[40, 210]), 0)

    def test_build_stroke_mask_static_scene_catches_fade_in_and_typewriter_text(self):
        # Nền tĩnh, chữ trắng 4 nét dày 10px: hiện dần theo thời gian (mờ->đậm) hoặc gõ từng khối.
        # Lấy giao theo thời gian (min_t) + cổng t_range sẽ bỏ sót; ở cảnh tĩnh phải lấy hợp nên mặt nạ phủ đủ cả 4 khối.
        blocks = [(20, 30, 30, 60), (60, 30, 70, 60), (100, 30, 110, 60), (140, 30, 150, 60)]

        def frames(alpha_fn, shown_fn):
            out = []
            for k in range(5):
                im = np.full((90, 190, 3), 100.0, dtype=np.float32)
                im[:, :60] = (80, 100, 130)
                for bi, (x0, y0, x1, y1) in enumerate(blocks):
                    if bi < shown_fn(k):
                        a = alpha_fn(k)
                        im[y0:y1, x0:x1] = im[y0:y1, x0:x1] * (1 - a) + 255.0 * a
                out.append(im)
            return out

        for name, alpha_fn, shown_fn in (
            ("fade", lambda k: 0.3 + 0.7 * k / 4, lambda k: 4),
            ("typewriter", lambda k: 1.0, lambda k: min(4, 1 + k)),
        ):
            mask = erase.build_stroke_mask(frames(alpha_fn, shown_fn), (10, 22, 180, 68))
            for bi, (x0, y0, x1, y1) in enumerate(blocks):
                cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
                self.assertGreater(int(mask[cy, cx]), 200, f"{name}: khối {bi} chưa nằm trong mặt nạ")

    def test_prepare_erase_regions_splits_merged_cover_by_sentence_and_caches(self):
        vid = self.tmp / "demo.mp4"
        vid.write_bytes(b"")
        p = Project(video=str(vid), duration=4.0, width=320, height=180, fps=30.0)
        p.covers = [Cover(1, 50, 110, 220, 50, 0.0, 3.0, "blur", "#888888", note="tự phát hiện (OCR)")]
        p.save()

        # Tạo 6 khung mỗi 0.5s: f1-f2 câu A, f3-f4 câu B, f5-f6 khung sạch
        fdir = p.dir / "frames"
        fdir.mkdir(parents=True, exist_ok=True)
        dets = []
        for i in range(6):
            im = Image.new("RGB", (320, 180), (60, 130, 70))
            dr = ImageDraw.Draw(im)
            boxes = []
            if i in (0, 1):
                dr.rectangle([70, 122, 170, 148], fill=(255, 255, 255))
                dr.rectangle([76, 128, 164, 142], fill=(10, 10, 10))
                boxes.append({"x": 70, "y": 122, "w": 100, "h": 26, "text": "你好世界", "score": 0.99})
            elif i in (2, 3):
                dr.rectangle([100, 122, 230, 148], fill=(255, 255, 255))
                dr.rectangle([106, 128, 224, 142], fill=(10, 10, 10))
                boxes.append({"x": 100, "y": 122, "w": 130, "h": 26, "text": "快跑吧", "score": 0.99})
            im.save(fdir / f"f_{i + 1:05d}.png")
            dets.append({"t": round(i * 0.5, 3), "boxes": boxes})
        (p.dir / "ocr_dets.json").write_text(json.dumps({"interval": 0.5, "top": 0.0, "dets": dets}), encoding="utf-8")

        regs = erase.prepare_erase_regions(p, refine=False)
        # 1 cover gộp 2 câu cùng hàng -> cùng MỘT hình chữ nhật chuẩn (hợp hộp 2 câu) và gồm 3 đoạn thời gian liền nhau:
        # câu A, đoạn chuyển (mặt nạ hợp A+B), câu B. Đều có mảnh nền sạch từ khung 5/6.
        self.assertEqual(len(regs), 3)
        self.assertTrue(all(r.clean for r in regs))
        self.assertEqual(len({(r.x, r.y, r.w, r.h) for r in regs}), 1)
        r0 = regs[0]
        self.assertLessEqual(r0.x, 70 - 8)
        self.assertGreaterEqual(r0.x + r0.w, 230 + 8)
        for a, b in zip(regs, regs[1:]):
            self.assertLessEqual(a.start, b.start)
            self.assertGreaterEqual(a.end, b.start - 1e-6)     # không hở giữa hai đoạn
        for r in regs:
            self.assertTrue((p.dir / r.mask).is_file())
            self.assertTrue((p.dir / r.clean).is_file())
        ma, mu, mb = (np.asarray(Image.open(p.dir / r.mask)) for r in regs)
        self.assertTrue(np.all(mu >= ma) and np.all(mu >= mb), "đoạn chuyển phải dùng mặt nạ HỢP của hai câu")

        # Lần gọi thứ hai phải dùng lại cache (trả kết quả y hệt)
        cached = erase.load_cached_regions(p)
        self.assertIsNotNone(cached)
        self.assertEqual(len(cached), 3)


def _bg_img(w=320, h=180):
    """Nền tĩnh có vùng sáng/tối + dải chuyển để mảnh nền sạch sai thì lộ ngay."""
    a = np.zeros((h, w, 3), dtype=np.float32)
    xs = np.linspace(0, 1, w, dtype=np.float32)[None, :, None]
    a[:] = np.array([60, 130, 70], dtype=np.float32) + xs * np.array([40, -30, 20], dtype=np.float32)
    a[100:112, :] += 25
    return np.clip(a, 0, 255).astype(np.uint8)


def _draw_bars(arr, x0, n, step=14):
    """Vẽ n vạch chữ trắng viền đen (nét rộng 3px, như nét chữ thật) bắt đầu từ x0 trong dải y=122..148."""
    im = Image.fromarray(arr.copy())
    dr = ImageDraw.Draw(im)
    for i in range(n):
        x = x0 + i * step
        dr.rectangle([x - 1, 120, x + 4, 150], fill=(0, 0, 0))
        dr.rectangle([x, 122, x + 3, 148], fill=(255, 255, 255))
    return np.asarray(im)


class CleanPlateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def _project(self, frame_specs, duration):
        """`frame_specs`: list (x0, n_bars, text) hoặc None cho khung không chữ; box OCR rộng bằng cả dòng (70..210)."""
        vid = self.tmp / "demo.mp4"
        vid.write_bytes(b"")
        p = Project(video=str(vid), duration=duration, width=320, height=180, fps=30.0)
        p.covers = [Cover(1, 60, 112, 160, 44, 0.0, duration, "blur", "#888888", note="tự phát hiện (OCR)")]
        p.save()
        fdir = p.dir / "frames"
        fdir.mkdir(parents=True, exist_ok=True)
        bg = _bg_img()
        dets = []
        for i, spec in enumerate(frame_specs):
            boxes = []
            if spec is None:
                arr = bg
            else:
                x0, n, text, listed = spec
                arr = _draw_bars(bg, x0, n)
                if listed:
                    boxes.append({"x": x0 - 2, "y": 120, "w": n * 14 + 2, "h": 30, "text": text, "score": 0.99})
            Image.fromarray(arr).save(fdir / f"f_{i + 1:05d}.png")
            dets.append({"t": round(i * 0.5, 3), "boxes": boxes})
        (p.dir / "ocr_dets.json").write_text(json.dumps({"interval": 0.5, "top": 0.0, "dets": dets}), encoding="utf-8")
        return p, bg

    def test_plate_has_text_flags_plate_still_containing_the_text(self):
        bg = _bg_img()[110:160, 60:220].astype(np.float32)
        withtext = _draw_bars(_bg_img(), 76, 8)[110:160, 60:220].astype(np.float32)
        withtext2 = _draw_bars(_bg_img(), 83, 8)[110:160, 60:220].astype(np.float32)  # chữ khác chỗ
        inner = (14, 8, 130, 40)
        rois = [withtext] * 3
        mask = erase.build_stroke_mask(rois, inner)
        self.assertFalse(erase.plate_has_text(bg, withtext, mask, inner))
        self.assertTrue(erase.plate_has_text(withtext, withtext, mask, inner))      # cùng chữ
        self.assertTrue(erase.plate_has_text(withtext2, withtext, mask, inner))     # chữ khác chen vào nền sạch

    def test_clean_plate_skips_frame_where_ocr_missed_the_text(self):
        # f0-f1: câu có chữ (OCR thấy). f2: CÓ chữ nhưng OCR bỏ sót (listed=False). f3: thật sự sạch.
        spec = [(76, 8, "你好世界", True), (76, 8, "你好世界", True), (76, 8, "你好世界", False), None, None]
        p, bg = self._project(spec, duration=2.5)
        regs = erase.prepare_erase_regions(p)
        self.assertEqual(len(regs), 1)
        self.assertTrue(regs[0].clean, "phải còn chọn được khung sạch thật (f3) sau khi bỏ khung f2 còn chữ")
        plate = np.asarray(Image.open(p.dir / regs[0].clean).convert("RGB"), dtype=np.float32)
        r = regs[0]
        truth = bg[r.y:r.y + r.h, r.x:r.x + r.w].astype(np.float32)
        self.assertLess(float(np.mean(np.abs(plate - truth))), 3.0)

    def test_span_edges_are_widened_by_one_ocr_interval(self):
        spec = [None, (76, 8, "你好世界", True), (76, 8, "你好世界", True), None, None]
        p, _ = self._project(spec, duration=2.5)
        regs = erase.prepare_erase_regions(p)
        self.assertEqual(len(regs), 1)
        # Chữ được OCR thấy ở t=0.5 và 1.0: có thể đã hiện từ ~0.0 và tắt tới ~1.5.
        self.assertLessEqual(regs[0].start, 0.0 + 1e-6)
        self.assertGreaterEqual(regs[0].end, 1.5 - 1e-6)


class RowAndTransitionTests(unittest.TestCase):
    def test_cluster_rows_groups_same_line_and_separates_other_places(self):
        boxes = [
            (100, 880, 300, 40),   # dòng dưới, câu dài
            (180, 884, 120, 36),   # dòng dưới, câu ngắn nằm lọt trong
            (500, 878, 100, 40),   # dòng dưới, ngay bên phải (cách 100px < 15% của 1000)
            (100, 100, 200, 40),   # trên cùng: hàng khác
            (800, 884, 100, 40),   # dòng dưới nhưng cách xa (200px > 150px) -> đứng riêng khi không có cầu nối
        ]
        rows = erase.cluster_rows(boxes, 1000)
        self.assertEqual(rows[0], rows[1])
        self.assertEqual(rows[0], rows[2])
        self.assertNotEqual(rows[0], rows[3])
        self.assertNotEqual(rows[0], rows[4])

    def test_refine_boundary_finds_the_exact_switch_frame(self):
        bg = _bg_img()[110:160, 60:220].astype(np.float32)
        a = _draw_bars(_bg_img(), 76, 10)[110:160, 60:220].astype(np.float32)
        b = _draw_bars(_bg_img(), 104, 3)[110:160, 60:220].astype(np.float32)
        inner = (10, 8, 150, 40)
        ma = erase.build_stroke_mask([a] * 3, inner)
        mb = erase.build_stroke_mask([b] * 3, (40, 8, 90, 40))
        fps, t0 = 30.0, 1.0
        frames = np.stack([a if (t0 + i / fps) < 1.2 else b for i in range(24)])   # đổi ở khung số 6 -> t = 1.2
        got = erase.refine_boundary(frames, fps, t0, a, ma, b, mb)
        self.assertIsNotNone(got)
        self.assertAlmostEqual(got, 1.2, delta=1.0 / fps + 1e-6)
        # Cửa sổ chỉ có một trạng thái -> không kết luận
        self.assertIsNone(erase.refine_boundary(np.stack([a] * 24), fps, t0, a, ma, b, mb))
        self.assertIsNone(bg.size and erase.refine_boundary(frames[:4], fps, t0, a, ma, b, mb))

    def test_cluster_rows_does_not_chain_a_drifting_column_into_one_giant_row(self):
        """Lỗi thật trên video Douyin: 88 câu ở các độ cao 864..1487 bị nối dây chuyền thành MỘT hàng cao 623px,
        hình chữ nhật vượt khung đã cắt -> 85 câu bị bỏ, chữ Trung còn nguyên trên video xuất."""
        boxes = [(100, 900 + 40 * i, 600, 100) for i in range(15)]          # mỗi hộp lệch 40px so với hộp trước
        boxes += [(120, 860, 60, 400)]                                      # khối cao (màn hình chat) lẫn vào
        rows = erase.cluster_rows(boxes, 1080)
        for r in set(rows):
            ys = [(b[1], b[1] + b[3]) for b, rr in zip(boxes, rows) if rr == r]
            self.assertLessEqual(max(e for _, e in ys) - min(s for s, _ in ys), 1.6 * max(b[3] for b, rr in zip(boxes, rows) if rr == r) + 1)
        self.assertNotEqual(rows[-1], rows[0], "khối cao không được gộp với dòng phụ đề")
        self.assertGreater(len(set(rows)), 2)

    def test_no_sentence_is_silently_dropped_when_frames_are_cropped_above_the_text(self):
        helper = CleanPlateTests()
        helper.setUp()
        self.addCleanup(helper._tmp.cleanup)
        spec = [(76, 10, "x", True)] * 3
        p, bg = helper._project(spec, duration=2.0)
        import shutil
        # Mô phỏng khung đã cắt phần trên: ảnh trong frames/ thấp hơn video, hộp chữ ở sát mép trên phần còn lại.
        for f in (p.dir / "frames").glob("f_*.png"):
            im = Image.open(f).convert("RGB")
            im.crop((0, 100, im.width, im.height)).save(f)
        shutil.rmtree(p.dir / "erase", ignore_errors=True)
        regs = erase.prepare_erase_regions(p, force=True, refine=False)
        self.assertTrue(regs, "phải còn vùng xóa dù không đọc được ROI theo hình chữ nhật chuẩn")
        self.assertTrue(all(r.y >= 0 for r in regs))

    def test_real_ffmpeg_roundtrip_measures_the_switch_frame(self):
        import subprocess

        from nztv import media

        try:
            ff = media.find_ffmpeg()
        except Exception:
            self.skipTest("không có ffmpeg")
        bg = _bg_img()
        A, B = _draw_bars(bg, 76, 10), _draw_bars(bg, 116, 3)
        fps, ts = 30, 1.07
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        vid = tmp / "v.mp4"
        raw = b"".join((A if i / fps < ts else B).tobytes() for i in range(3 * fps))
        r = subprocess.run([ff, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "320x180", "-r", str(fps),
                            "-i", "-", "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", str(vid)],
                           input=raw, capture_output=True)
        if r.returncode != 0:
            self.skipTest("ffmpeg không mã hóa được H.264 ở đây")
        rect = (62, 108, 166, 54)
        t0 = 0.5
        fr = erase._grab_roi_frames(str(vid), rect, t0, 1.7, float(fps))
        self.assertIsNotNone(fr)
        rx, ry, rw, rh = rect
        a = A[ry:ry + rh, rx:rx + rw].astype(np.float32)
        b = B[ry:ry + rh, rx:rx + rw].astype(np.float32)
        ma = erase.build_stroke_mask([a] * 3, (14, 12, 156, 44))
        mb = erase.build_stroke_mask([b] * 3, (54, 12, 104, 44))
        got = erase.refine_boundary(fr, float(fps), t0, a, ma, b, mb)
        self.assertIsNotNone(got)
        self.assertAlmostEqual(got, ts, delta=1.5 / fps)   # sai số tối đa ~1 khung dù có nén H.264

    def test_long_text_switching_to_short_text_leaves_no_remnants_at_the_ends(self):
        """Đúng lỗi trong ảnh: câu dài đổi sang câu ngắn GIỮA hai mẫu OCR; phần đầu/cuối chữ dài không được sót."""
        helper = CleanPlateTests()
        helper.setUp()
        self.addCleanup(helper._tmp.cleanup)
        spec = [(76, 10, "一二三四五六七八九十", True)] * 3 + [(116, 3, "短句", True)] * 3
        p, bg = helper._project(spec, duration=3.0)
        T_SWITCH = 1.07                                    # thật ra đổi giữa mẫu 1.0s và 1.5s

        def shown(t):
            return _draw_bars(bg, 76, 10) if t < T_SWITCH else _draw_bars(bg, 116, 3)

        def fake_grab(video, rect, t0, t1, fps):
            rx, ry, rw, rh = rect
            n = int((t1 - t0) * fps)
            return np.stack([shown(t0 + i / fps)[ry:ry + rh, rx:rx + rw].astype(np.float32) for i in range(n)])

        real = erase._grab_roi_frames
        erase._grab_roi_frames = fake_grab
        self.addCleanup(setattr, erase, "_grab_roi_frames", real)
        for refine in (True, False):
            regs = erase.prepare_erase_regions(p, force=True, refine=refine)
            self.assertEqual(len({(r.x, r.y, r.w, r.h) for r in regs}), 1)
            union = [r for r in regs if r.start <= T_SWITCH < r.end and r.start > 0.0 and r.end < 3.0]
            self.assertTrue(union, "phải có đoạn chuyển phủ thời điểm đổi")
            if refine:   # đo được -> đoạn chuyển hẹp và quanh đúng mốc; không đo được -> rộng ± nửa khoảng mẫu OCR
                self.assertLess(union[0].end - union[0].start, 0.3)
                self.assertAlmostEqual((union[0].start + union[0].end) / 2, T_SWITCH, delta=0.04)

            # Áp lần lượt các vùng đang hoạt động như renderer, rồi đếm điểm chữ còn sót trên mọi khung quanh chỗ đổi.
            worst = 0.0
            for i in range(0, 60):
                t = 0.8 + i / 60.0
                out = shown(t).astype(np.float32)
                for r in regs:
                    if r.start <= t < r.end:
                        m = np.asarray(Image.open(p.dir / r.mask).convert("L"))
                        cl = np.asarray(Image.open(p.dir / r.clean).convert("RGB"), dtype=np.float32) if r.clean else None
                        roi = out[r.y:r.y + r.h, r.x:r.x + r.w]
                        out[r.y:r.y + r.h, r.x:r.x + r.w] = erase.hybrid_erase_numpy(roi, m, cl, r.thr_lo, r.thr_hi)
                diff = np.abs(out - bg.astype(np.float32)).max(axis=2)
                r0 = regs[0]
                worst = max(worst, float((diff[r0.y:r0.y + r0.h, r0.x:r0.x + r0.w] > 60).mean()))
            self.assertLess(worst, 0.01, f"refine={refine}: còn sót chữ trên {worst:.1%} vùng ở khung tệ nhất")


class FilterOptimizationTests(unittest.TestCase):
    def test_ass_vector_solid_covers_and_coalesced_blur_shrink_filtergraph(self):
        p = Project(video="x.mp4", duration=20.0, width=1920, height=1080, fps=30.0)
        p.segments = [Segment(1, 0.5, 2.5, zh="你好", vi="Xin chào")]
        p.covers = [
            Cover(1, 500, 960, 800, 100, 0.0, 2.0, "solid", "#112233"),
            Cover(2, 500, 960, 800, 100, 3.0, 5.0, "solid", "#445566"),
            Cover(3, 520, 960, 820, 104, 6.0, 8.0, "blur"),
            Cover(4, 530, 962, 810, 102, 9.0, 11.0, "blur"),
            Cover(5, 510, 958, 830, 106, 12.0, 14.0, "blur"),
        ]
        solid = [c for c in p.covers if c.mode == "solid"]
        ass = subs.build_ass(p, ass_covers=solid)
        self.assertIn("Style: CoverBox,", ass)
        self.assertIn("\\p1\\bord0\\shad0\\1c&H332211&", ass)
        self.assertIn("Dialogue: 1,", ass)

        g = render.video_filter(p, "subs.ass", ass_solid=True, coalesce_blur=True)
        # Không còn drawbox nào; 3 blur không chồng thời gian cùng dải được gộp thành đúng 1 nhánh boxblur có enable
        self.assertNotIn("drawbox=", g)
        self.assertEqual(g.count("boxblur="), 1)
        self.assertIn("boxblur=luma_radius=min(w\\,h)/6:luma_power=3:enable='between(t,5.9,8.1)+between(t,8.9,11.1)+between(t,11.9,14.1)'", g)


class ConcurrencyAndProgressTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_scan_uses_isolated_work_dir_and_preserves_existing_frames_on_failure(self):
        from nztv import covers

        vid = self.tmp / "demo.mp4"
        vid.write_bytes(b"")
        p = Project(video=str(vid), duration=2.0, width=160, height=90, fps=30.0)
        p.save()
        fdir = p.dir / "frames"
        fdir.mkdir(parents=True, exist_ok=True)
        existing = fdir / "f_00001.png"
        existing.write_bytes(b"old-frame")

        seen_work_dirs: list[Path] = []
        orig_extract, orig_ocr = covers.extract_frames, covers.ocr_frames

        def fake_extract(proj, interval, log=None, top=0.0, out_dir=None):
            assert out_dir is not None and out_dir != fdir
            seen_work_dirs.append(out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            f = out_dir / "f_00001.png"
            f.write_bytes(b"new-frame")
            return [f]

        def failing_ocr(frames, interval, log=None):
            # Trong lúc OCR đang chạy trên thư mục tạm, thư mục `frames/` cũ vẫn nguyên vẹn.
            self.assertEqual(existing.read_bytes(), b"old-frame")
            raise RuntimeError("boom")

        covers.extract_frames, covers.ocr_frames = fake_extract, failing_ocr
        self.addCleanup(setattr, covers, "extract_frames", orig_extract)
        self.addCleanup(setattr, covers, "ocr_frames", orig_ocr)

        with self.assertRaises(RuntimeError):
            covers.scan(p, interval=0.5, force=True)

        self.assertEqual(existing.read_bytes(), b"old-frame")
        self.assertFalse(seen_work_dirs[0].exists(), "thư mục tạm phải được dọn sạch sau khi lỗi")

    def test_progress_parses_mask_and_boundary_lines(self):
        from nztv import progress

        self.assertEqual(progress.parse("Mặt nạ 20/80 câu"), ("Mặt nạ", 0.25))
        self.assertEqual(progress.parse("Ranh giới 10/40 chỗ đổi"), ("Ranh giới", 0.25))

    def test_run_bytes_respects_cancel_flag(self):
        from nztv import proc

        proc.cancel()
        self.addCleanup(proc.reset)
        with self.assertRaises(proc.Cancelled):
            proc.run_bytes([sys.executable, "-c", "print('hi')"])

    def test_four_stacked_simultaneous_covers_do_not_split_or_alternate(self):
        import numpy as np

        p = Project(video=str(self.tmp / "clip.mp4"), duration=5.0, width=320, height=240, fps=30.0)
        # 1) 4 vùng cùng hàng/chồng thời gian qua _split_row_at_boundaries
        sents = []
        for k in range(4):
            m = np.zeros((160, 200), dtype=np.uint8)
            y0 = 10 + k * 36
            m[y0:y0 + 18, 20:180] = 255
            sents.append({
                "start": 1.0, "end": 3.0, "rect": (60, 20, 200, 160),
                "mask": m, "med": np.zeros((160, 200, 3), dtype=np.uint8),
                "clean": None, "thr": (0.020, 0.055),
            })
        out = erase._split_row_at_boundaries(sents, p, interval=0.2, refine=False, log=None)
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["start"], out[0]["end"]), (1.0, 3.0))
        for k in range(4):
            self.assertEqual(int(out[0]["mask"][15 + k * 36, 100]), 255)

        # 2) Chồng thời gian từng phần [1.0, 2.5] & [1.8, 3.0] -> tách đúng 3 lát không hở
        m_a = np.zeros((60, 120), dtype=np.uint8); m_a[5:20, 10:110] = 255
        m_b = np.zeros((60, 120), dtype=np.uint8); m_b[35:50, 10:110] = 255
        items = [
            {"start": 1.0, "end": 2.5, "rect": (40, 40, 120, 60), "mask": m_a, "clean": None, "thr": (0.020, 0.055)},
            {"start": 1.8, "end": 3.0, "rect": (40, 70, 120, 60), "mask": m_b, "clean": None, "thr": (0.020, 0.055)},
        ]
        merged = erase._merge_overlapping_erase_items(items, 320, 240)
        self.assertEqual([(m["start"], m["end"]) for m in merged], [(1.0, 1.8), (1.8, 2.5), (2.5, 3.0)])
        # Lát giữa [1.8, 2.5] phải chứa cả 2 dải nét chữ
        mid_m = merged[1]["mask"]
        self.assertGreater(int(mid_m[10, 60]), 0)
        self.assertGreater(int(mid_m[65, 60]), 0)

    def test_manually_expanded_cover_top_half_is_not_cropped_to_ocr_box(self):
        """Vùng che được kéo rộng lên nửa trên (hoặc dự án cũ chưa có fixed_box=True) không được co về hộp OCR nửa dưới."""
        vid = self.tmp / "two_line.mp4"
        vid.write_bytes(b"")
        p = Project(video=str(vid), duration=3.0, width=320, height=180, fps=30.0)
        fdir = p.dir / "frames"
        fdir.mkdir(parents=True, exist_ok=True)
        # OCR chỉ bắt được nửa dưới (y=124..148, t=0.5..1.5); nửa trên (y=96..118) không có trong dets
        dets = []
        for i in range(6):
            t = round(i * 0.5, 3)
            im = Image.new("RGB", (320, 180), (40, 110, 50))
            Image.fromarray(np.asarray(im)).save(fdir / f"f_{i + 1:05d}.png")
            boxes = [{"x": 70, "y": 124, "w": 180, "h": 24, "text": "下排文字", "score": 0.99}] if 0.5 <= t <= 1.5 else []
            dets.append({"t": t, "boxes": boxes})
        (p.dir / "ocr_dets.json").write_text(json.dumps({"interval": 0.5, "top": 0.0, "dets": dets}), encoding="utf-8")

        # (a) fixed_box=True bao cả nửa trên lẫn nửa dưới, thời gian 0.0..2.5
        p.covers = [Cover(1, 60, 96, 200, 56, 0.0, 2.5, "erase", "#000000", note="tự phát hiện (OCR)", fixed_box=True)]
        p.save()
        regs = erase.prepare_erase_regions(p, force=True, refine=False)
        self.assertEqual(len(regs), 1)
        r = regs[0]
        self.assertLessEqual(r.y, 96)
        self.assertGreaterEqual(r.y + r.h, 152)
        self.assertLessEqual(r.start, 0.0 + 1e-6)
        self.assertGreaterEqual(r.end, 2.5 - 1e-6)
        m = np.asarray(Image.open(p.dir / r.mask).convert("L"))
        self.assertGreater(int(m[106 - r.y, 160 - r.x]), 200, "nửa trên phải được che kín")
        self.assertGreater(int(m[136 - r.y, 160 - r.x]), 200, "nửa dưới phải được che kín")

        # (b) Dự án cũ: fixed_box=False nhưng người dùng đã kéo cạnh trên lên y=90 (cao 62px trong khi OCR chỉ cao 24px)
        p.covers = [Cover(1, 60, 90, 200, 62, 0.0, 2.5, "erase", "#000000", note="tự phát hiện (OCR)", fixed_box=False)]
        p.save()
        regs_legacy = erase.prepare_erase_regions(p, force=True, refine=False)
        self.assertEqual(len(regs_legacy), 1)
        rl = regs_legacy[0]
        self.assertLessEqual(rl.y, 90)
        self.assertGreaterEqual(rl.y + rl.h, 152)
        ml = np.asarray(Image.open(p.dir / rl.mask).convert("L"))
        self.assertGreater(int(ml[102 - rl.y, 160 - rl.x]), 200, "dự án cũ: nửa trên vẫn phải được che kín")
        self.assertGreater(int(ml[136 - rl.y, 160 - rl.x]), 200, "dự án cũ: nửa dưới vẫn phải được che kín")


class PartialMaskAndShrinkRegressionTests(unittest.TestCase):
    def test_build_stroke_mask_dynamic_scene_recovers_partial_fade_or_moving_bg_half(self):
        # 5 khung hình nền chuyển động mạnh (static_scene=False) để mô phỏng video thật.
        # 4 khối chữ ngang: 2 khối trái hiện cả 5 khung, 2 khối phải chỉ hiện ở 3 khung cuối (k=2..4).
        blocks = [(20, 26, 32, 54), (58, 26, 70, 54), (104, 26, 116, 54), (142, 26, 154, 54)]
        rois = []
        for k in range(5):
            im = Image.new("RGB", (200, 80), (90, 95, 100))
            dr = ImageDraw.Draw(im)
            # Nền sọc chuyển động mạnh ở vành đai trên/dưới để ép static_scene == False
            for x in range(0, 200, 12):
                xx = (x + k * 5) % 200
                dr.line([(xx, 0), (xx, 80)], fill=(140, 140, 130), width=2)
            for bi, (x0, y0, x1, y1) in enumerate(blocks):
                if bi < 2 or k >= 2:
                    dr.rectangle([x0 - 2, y0 - 2, x1 + 2, y1 + 2], fill=(10, 10, 10))
                    dr.rectangle([x0, y0, x1, y1], fill=(250, 250, 250))
            rois.append(np.asarray(im, dtype=np.float32))

        mask = erase.build_stroke_mask(rois, (12, 20, 166, 62))
        for bi, (x0, y0, x1, y1) in enumerate(blocks):
            cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
            self.assertGreater(int(mask[cy, cx]), 180, f"khối {bi} (cx={cx}) bị khuyết trên nền động")
        # Nền ngoài inner_box phải giữ nguyên bằng 0
        self.assertEqual(int(mask[40, 4]), 0)
        self.assertEqual(int(mask[40, 190]), 0)

    def test_plate_has_text_rejects_half_dirty_clean_plate(self):
        bg = _bg_img()[110:160, 60:220].astype(np.float32)
        withtext = _draw_bars(_bg_img(), 76, 8)[110:160, 60:220].astype(np.float32)
        inner = (14, 8, 130, 40)
        mask = erase.build_stroke_mask([withtext] * 3, inner)
        # Nửa trái còn nguyên chữ cũ, nửa phải sạch bóng
        half_dirty = bg.copy()
        mid_x = (inner[0] + inner[2]) // 2
        half_dirty[:, :mid_x] = withtext[:, :mid_x]
        self.assertFalse(erase.plate_has_text(bg, withtext, mask, inner))
        self.assertTrue(erase.plate_has_text(half_dirty, withtext, mask, inner))

    def test_sentence_spans_expands_ocr_box_and_keeps_low_score_edge_chars(self):
        c = Cover(1, 50, 100, 260, 50, 0.0, 2.0, "erase", note="tự phát hiện (OCR)")
        dets = [
            {
                "t": 0.4,
                "boxes": [
                    {"x": 80, "y": 112, "w": 160, "h": 26, "text": "你好世界", "score": 0.95},
                    {"x": 62, "y": 112, "w": 18, "h": 26, "text": "！", "score": 0.30},
                ],
            },
            {
                "t": 0.6,
                "boxes": [
                    {"x": 80, "y": 112, "w": 160, "h": 26, "text": "你好世界", "score": 0.96},
                    {"x": 62, "y": 112, "w": 18, "h": 26, "text": "！", "score": 0.32},
                ],
            },
        ]
        spans = erase._sentence_spans_for_cover(c, dets, interval=0.2, W=360, H=200, box_pad=8)
        self.assertEqual(len(spans), 1)
        bx, by, bw, bh = spans[0]["box"]
        # Gồm cả ký tự score=0.30 ở x=62..80 và đã nới box_pad=8 mỗi bên
        self.assertLessEqual(bx, 62 - 8)
        self.assertGreaterEqual(bx + bw, 240 + 8)
        self.assertLessEqual(by, 112 - 5)
        self.assertGreaterEqual(by + bh, 138 + 5)


if __name__ == "__main__":
    unittest.main()
