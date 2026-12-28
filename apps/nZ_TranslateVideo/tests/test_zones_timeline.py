"""Kiểm thử toàn diện: đa vùng chọn cố định, mở rộng biên, dò ẩn/hiện không phụ thuộc OCR,
fixed_box trong erase/nzm, xem thử xoá chữ cả video, và Timeline nhiều layer kiểu CapCut."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nztv import covers, erase, media, nzm_render, pipeline, render, tts  # noqa: E402
from nztv.project import Cover, Project, Segment, expand_rect  # noqa: E402

try:
    FF = media.find_ffmpeg()
except Exception:
    FF = None

try:
    import numpy as np  # noqa: F401
    from PIL import Image  # noqa: F401
    HAVE_NP_PIL = True
except Exception:
    HAVE_NP_PIL = False

try:
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QColor, QMouseEvent, QPixmap
    from PySide6.QtWidgets import QApplication, QMessageBox
    HAVE_QT = True
except Exception:
    HAVE_QT = False


def sh(*args: str) -> None:
    r = subprocess.run([FF, "-y", "-v", "error", *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


class ProjectZonesAndExpandTests(unittest.TestCase):
    def test_expand_rect_expands_and_clamps(self):
        self.assertEqual(expand_rect(20, 30, 100, 40, 10, 640, 360), (10, 20, 120, 60))
        self.assertEqual(expand_rect(4, 2, 100, 40, 10, 640, 360), (0, 0, 114, 52))
        self.assertEqual(expand_rect(600, 330, 38, 28, 12, 640, 360), (588, 318, 52, 42))
        self.assertEqual(expand_rect(20, 30, 100, 40, 0, 640, 360), (20, 30, 100, 40))

    def test_scan_zones_roundtrip_and_legacy_roi_compat(self):
        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "v.mp4"
            v.write_bytes(b"")
            p = Project(video=str(v), duration=20.0, width=640, height=360, fps=25.0)
            p.settings["scan_roi"] = [10, 20, 100, 40]
            p.settings["scan_always"] = True
            p.settings["scan_trange"] = [2.0, 10.0]
            zs = p.scan_zones()
            self.assertEqual(len(zs), 1)
            self.assertEqual((zs[0]["x"], zs[0]["y"], zs[0]["w"], zs[0]["h"], zs[0]["always"]), (10, 20, 100, 40, True))
            self.assertEqual((zs[0]["start"], zs[0]["end"]), (2.0, 10.0))

            p.set_scan_zones([
                {"x": 10, "y": 20, "w": 100, "h": 40, "always": True, "mode": "erase"},
                {"x": 50, "y": 280, "w": 500, "h": 50, "always": False, "mode": "blur", "ref_t": 3.5},
            ])
            p.save()
            p2 = Project.load(str(v))
            zs2 = p2.scan_zones()
            self.assertEqual(len(zs2), 2)
            self.assertEqual(zs2[1]["mode"], "blur")
            self.assertEqual(zs2[1]["ref_t"], 3.5)
            self.assertEqual(p2.settings["scan_roi"], [10, 20, 100, 40])


class QualityAndSpeedTests(unittest.TestCase):
    def test_parse_probe_extracts_video_bitrate(self):
        s1 = (
            "Duration: 00:00:10.00, start: 0.000000, bitrate: 9120 kb/s\n"
            "  Stream #0:0: Video: h264 (High), yuv420p, 1920x1080, 8450 kb/s, 30 fps\n"
            "  Stream #0:1: Audio: aac, 48000 Hz, stereo, 128 kb/s\n"
        )
        self.assertEqual(media.parse_probe(s1)["video_bitrate_kbps"], 8450)
        s2 = (
            "Duration: 00:00:10.00, start: 0.000000, bitrate: 5128 kb/s\n"
            "  Stream #0:0: Video: h264, yuv420p, 1280x720, 30 fps\n"
            "  Stream #0:1: Audio: aac, 48000 Hz\n"
        )
        self.assertEqual(media.parse_probe(s2)["video_bitrate_kbps"], 5000)

    def test_nzm_bitrate_preserves_high_source_bitrate_and_keeps_draft_fast(self):
        # Video 1080p30 nguồn nét cao 14 Mbps -> xuất chính thức (CQ 20) không bị ép tụt dưới nguồn
        br_main = nzm_render._bitrate_kbps(1920, 1080, 30.0, 20, source_kbps=14000)
        self.assertGreaterEqual(br_main, 16000)
        # Bản nháp (CQ 26) vẫn giữ bitrate thấp để dựng cực nhanh
        br_draft = nzm_render._bitrate_kbps(1920, 1080, 30.0, 26, source_kbps=14000)
        self.assertLess(br_draft, 5000)

    @unittest.skipUnless(FF, "cần ffmpeg")
    def test_only_voice_uses_stream_copy_and_voice_mix_caches(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            vid = d / "clip.mp4"
            sh("-f", "lavfi", "-i", "color=c=0x008800:s=320x240:d=3:r=25",
               "-f", "lavfi", "-i", "sine=frequency=300:duration=3",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(vid))
            p = Project.load_or_create(vid)
            mp3 = p.path("tts", "seg_0001.mp3")
            sh("-f", "lavfi", "-i", "sine=frequency=800:duration=1.0", str(mp3))
            p.segments = [Segment(1, 0.5, 2.0, zh="你好", vi="Xin chào", audio="tts/seg_0001.mp3", tts_dur=1.0)]
            p.save()

            # 1) Cache voice.wav: gọi lần 2 không gọi lại _decode
            w1 = tts.mix_voice_track(p)
            self.assertTrue(w1.is_file())
            with mock.patch.object(tts, "_decode", side_effect=AssertionError("phải dùng cache voice.wav")):
                w2 = tts.mix_voice_track(p)
            self.assertEqual(w1, w2)

            # 2) Chỉ đổi giọng dùng đường tắt -c:v copy (giữ nguyên 100% video gốc)
            seen_cmds = []
            real_run = media.run

            def spy_run(cmd, *a, **kw):
                seen_cmds.append(list(cmd))
                return real_run(cmd, *a, **kw)

            out = d / "voice_only_copy.mp4"
            with mock.patch.object(media, "run", side_effect=spy_run):
                render.render(p, out=out, with_covers=False, with_subs=False, with_voice=True, engine="nzm")
            self.assertTrue(out.is_file())
            self.assertTrue(any("-c:v" in c and "copy" in c for c in seen_cmds), f"phải dùng -c:v copy: {seen_cmds}")


class PresenceAndMultiZoneTests(unittest.TestCase):
    def test_presence_intervals_bridges_single_flicker_and_merges(self):
        times = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0]
        # Một nhịp rớt ở t=1.5 giữa [1.0, 2.0] phải được nối kín thành 1 đoạn
        present = [False, False, True, False, True, False, False, True, True]
        spans = covers.presence_intervals(times, present, interval=0.5, t_min=0.0, t_max=4.5)
        self.assertEqual(spans, [(0.75, 2.25), (3.25, 4.25)])

    @unittest.skipUnless(HAVE_NP_PIL, "cần numpy/PIL")
    def test_visual_zone_presence_detects_non_ocr_stylized_text(self):
        import numpy as np

        clean = np.full((40, 120, 3), 40, dtype=np.float32)
        with_text = clean.copy()
        # Vẽ nét chữ mảnh giả lập (trắng trên nền xám tối) mà OCR không bắt được
        with_text[12:28, 20:24] = 245
        with_text[12:16, 20:95] = 245
        with_text[24:28, 30:100] = 245

        crops = [clean, clean, with_text, with_text, with_text, clean, clean, with_text, with_text]
        # Giả lập OCR hoàn toàn mù (0 hits) nhưng người dùng vẽ hộp tại khung ref_idx=3
        got = covers.visual_zone_presence(crops, [False] * len(crops), ref_idx=3)
        self.assertEqual(got, [False, False, True, True, True, False, False, True, True])

    @unittest.skipUnless(HAVE_NP_PIL, "cần numpy/PIL")
    def test_visual_zone_presence_recovers_dropped_ocr_frame(self):
        import numpy as np

        clean = np.full((40, 120, 3), 30, dtype=np.float32)
        text_a = clean.copy()
        text_a[10:30, 15:20] = 240
        text_a[18:22, 15:90] = 240
        crops = [clean, text_a, text_a, text_a, clean]
        # OCR bắt được khung 1 và 3 nhưng rớt khung 2 -> visual recovery phải khôi phục khung 2
        got = covers.visual_zone_presence(crops, [False, True, False, True, False])
        self.assertEqual(got, [False, True, True, True, False])

    @unittest.skipUnless(HAVE_NP_PIL and FF, "cần numpy/PIL và ffmpeg")
    def test_detect_zones_keeps_fixed_expanded_box_and_always_zone(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            vid = d / "clip.mp4"
            # Video 4s nền xanh lá; vẽ thanh chữ trắng ở đáy từ t=1..3s
            sh("-f", "lavfi", "-i", "color=c=0x106020:s=320x240:d=4:r=10",
               "-vf", "drawbox=x=60:y=185:w=180:h=24:color=white:t=fill:enable='between(t,1,3)'",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vid))
            p = Project.load_or_create(vid)
            zones = [
                {"id": 1, "x": 20, "y": 15, "w": 60, "h": 24, "start": 0.0, "end": 1e9, "always": True, "mode": "solid"},
                {"id": 2, "x": 55, "y": 180, "w": 190, "h": 34, "start": 0.0, "end": 1e9, "always": False, "mode": "erase", "ref_t": 2.0},
            ]
            # Giả lập OCR trả về rỗng (mô phỏng font lạ / chữ nhỏ mà RapidOCR bỏ sót)
            def fake_ocr(frames, interval, log=None, t_first=0.0, **kw):
                return [{"t": round(t_first + i * interval, 3), "boxes": []} for i in range(len(frames))]

            with mock.patch.object(covers, "ocr_frames", side_effect=fake_ocr):
                found = covers.detect_zones(p, zones, interval=0.5, expand_px=6)

            self.assertGreaterEqual(len(found), 2)
            z1 = [c for c in found if "vùng chọn #1" in c.note]
            z2 = [c for c in found if "vùng chọn #2" in c.note]
            self.assertEqual(len(z1), 1)
            self.assertTrue(z1[0].always and z1[0].fixed_box)
            self.assertEqual((z1[0].x, z1[0].y, z1[0].w, z1[0].h), (14, 9, 72, 36))
            self.assertTrue(z2 and all(c.fixed_box for c in z2))
            self.assertEqual((z2[0].x, z2[0].y, z2[0].w, z2[0].h), (49, 174, 202, 46))
            # Phải bắt trúng khoảng ~1..3s, không che lúc 0s hay 3.8s
            self.assertGreaterEqual(z2[0].start, 0.4)
            self.assertLessEqual(z2[0].end, 3.6)

    @unittest.skipUnless(HAVE_NP_PIL, "cần numpy/PIL")
    def test_fixed_box_in_erase_never_shrinks_to_ocr_box(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            v = d / "v.mp4"
            v.write_bytes(b"")
            p = Project(video=str(v), duration=4.0, width=320, height=240, fps=25.0)
            p.covers = [Cover(1, 40, 160, 200, 40, 0.5, 3.0, mode="erase", fixed_box=True, note="vùng chọn #1")]
            p.save()
            # Tạo sẵn ocr_dets.json có 1 hộp OCR nhỏ xíu bên trong -> fixed_box phải giữ nguyên hộp 200×40 (+INNER_PAD)
            fdir = p.dir / "frames"
            fdir.mkdir(exist_ok=True)
            from PIL import Image
            Image.new("RGB", (320, 240), (30, 80, 30)).save(fdir / "f_00001.png")
            (p.dir / "ocr_dets.json").write_text(json.dumps({
                "interval": 0.5, "top": 0.0, "roi": None, "trange": None,
                "dets": [{"t": 1.0, "boxes": [{"x": 100, "y": 170, "w": 20, "h": 15, "text": "好", "score": 0.9}]}],
            }), encoding="utf-8")
            regs = erase.prepare_erase_regions(p, force=True, refine=False)
            self.assertEqual(len(regs), 1)
            self.assertGreaterEqual(regs[0].w, 200)
            self.assertGreaterEqual(regs[0].h, 40)

    @unittest.skipUnless(FF, "cần ffmpeg")
    def test_step_preview_erase_renders_full_video_with_covers_only(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            vid = d / "clip.mp4"
            sh("-f", "lavfi", "-i", "color=c=0x00aa00:s=320x240:d=3:r=25",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vid))
            p = Project.load_or_create(vid)
            p.segments = [Segment(1, 0.5, 2.5, zh="你好", vi="Xin chào")]
            p.covers = [Cover(1, 40, 20, 100, 40, 0.0, 3.0, mode="solid", color="#ff0000", fixed_box=True)]
            p.save()
            out = pipeline.step_preview_erase(str(vid), encoder="libx264", engine="classic")
            self.assertTrue(out.is_file())
            info = media.probe(out)
            self.assertAlmostEqual(info["duration"], 3.0, delta=0.4)
            if HAVE_NP_PIL:
                from PIL import Image
                png = d / "chk.png"
                sh("-ss", "1.5", "-i", str(out), "-frames:v", "1", str(png))
                im = Image.open(png).convert("RGB")
                r, g, _b = im.getpixel((80, 40))
                self.assertGreater(r, 200)
                self.assertLess(g, 60)
                # Không được có phụ đề trắng ở đáy
                bot = im.crop((0, 160, 320, 240))
                self.assertEqual(sum(1 for px in bot.get_flattened_data() if px[0] > 200 and px[1] > 200 and px[2] > 200), 0)


@unittest.skipUnless(HAVE_QT, "cần PySide6 (chạy bằng Python dùng chung)")
class CapCutTimelineAndGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _window(self, tmp: Path):
        from nztv.gui.main_window import MainWindow

        v = tmp / "v.mp4"
        v.write_bytes(b"")
        p = Project(video=str(v), duration=20.0, width=640, height=360, fps=25.0)
        p.segments = [Segment(1, 1.0, 4.0, zh="你好", vi="Xin chào")]
        p.covers = [
            Cover(1, 20, 20, 120, 36, 0.0, 20.0, mode="erase", always=True, note="vùng chọn #1 (luôn hiện)"),
            Cover(2, 60, 280, 400, 44, 2.0, 6.0, mode="erase", note="vùng chọn #2"),
            Cover(3, 60, 280, 400, 44, 8.0, 12.0, mode="erase", note="vùng chọn #2"),
        ]
        p.save()
        w = MainWindow()
        w.proj = Project.load(str(v))
        w.slider.setRange(0, 200)
        w._load_settings()
        w._fill_segments()
        w._fill_covers()
        w._fill_zones()
        w._set_enabled(True)
        w._refresh_timeline()
        return w

    def test_assign_cover_lanes_groups_by_zone(self):
        from nztv.gui.timeline import assign_cover_lanes

        covs = [
            Cover(1, 20, 20, 100, 30, 0.0, 10.0, note="vùng chọn #1 (luôn hiện)"),
            Cover(2, 50, 280, 400, 40, 1.0, 4.0, note="vùng chọn #2"),
            Cover(3, 50, 280, 400, 40, 5.0, 8.0, note="vùng chọn #2"),
        ]
        lanes = assign_cover_lanes(covs, 10.0)
        self.assertEqual([name for name, _ in lanes], ["Che · Vùng #1", "Che · Vùng #2"])
        self.assertEqual(len(lanes[1][1]), 2)

    def test_assign_cover_lanes_jumps_to_new_layer_on_overlap(self):
        from nztv.gui.timeline import assign_cover_lanes

        # Chữ #2 (2.5 -> 6.0) chèn vào giữa timeline của chữ #1 (1.0 -> 5.0) cùng vị trí -> phải nhảy sang layer mới!
        # Chữ #3 (6.5 -> 9.0) không chồng #1 -> nằm gọn lại trên layer 1.
        covs = [
            Cover(1, 50, 280, 400, 40, 1.0, 5.0, note="vùng chọn #1"),
            Cover(2, 50, 280, 400, 40, 2.5, 6.0, note="vùng chọn #1"),
            Cover(3, 50, 280, 400, 40, 6.5, 9.0, note="vùng chọn #1"),
        ]
        lanes = assign_cover_lanes(covs, 10.0)
        self.assertEqual(len(lanes), 2)
        self.assertEqual([c.id for c in lanes[0][1]], [1, 3])
        self.assertEqual([c.id for c in lanes[1][1]], [2])

    def test_timeline_filters_layers_by_active_tab_mode_and_stacks_overlap_upward(self):
        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            # Tab 0 (Câu thoại & Dịch) -> chỉ hiện Phụ đề
            w.tabs.setCurrentIndex(0)
            self.assertEqual(w.timeline.canvas.visible_modes, ("sub",))
            self.assertEqual(w.timeline.canvas._track_defs(), ["Phụ đề"])

            # Tab 1 (Giọng đọc) -> chỉ hiện Giọng đọc
            w.tabs.setCurrentIndex(1)
            self.assertEqual(w.timeline.canvas.visible_modes, ("voice",))
            self.assertEqual(w.timeline.canvas._track_defs(), ["Giọng đọc"])

            # Tab 2 (Che chữ) -> chỉ hiện các layer Che chữ, và layer mới nhảy LÊN phía trên layer cũ
            w.proj.covers = [
                Cover(1, 50, 280, 400, 40, 1.0, 5.0, note="vùng chọn #1"),
                Cover(2, 50, 280, 400, 40, 2.5, 6.0, note="vùng chọn #1"),
            ]
            w._refresh_timeline()
            w.tabs.setCurrentIndex(2)
            self.assertEqual(w.timeline.canvas.visible_modes, ("cover",))
            rows = w.timeline.canvas._visible_rows()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0][2], 1, "layer mới (lane 1) phải nằm TRÊN cùng (row 0)")
            self.assertEqual(rows[1][2], 0, "layer cũ (lane 0) nằm ở dưới (row 1)")

            # Tab 3 (Dựng video) -> hiện đúng các thành phần đang tích
            w.tabs.setCurrentIndex(3)
            w.with_covers.setChecked(True)
            w.with_subs.setChecked(False)
            w.with_voice.setChecked(True)
            self.assertEqual(w.timeline.canvas.visible_modes, ("voice", "cover"))

    def test_timeline_set_start_end_and_undo_work(self):
        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            w._on_timeline_cover_selected(2)
            w._set_time(2.5)
            w.timeline_set_start()
            self.assertAlmostEqual(w.proj.covers[1].start, 2.5, places=2)
            w._set_time(7.2)
            w.timeline_set_end()
            self.assertAlmostEqual(w.proj.covers[1].end, 7.2, places=2)
            w.undo()
            self.assertAlmostEqual(w.proj.covers[1].end, 6.0, places=2)

    def test_multi_zone_mark_expand_and_erased_preview_pixmap(self):
        from nztv.gui.frame_view import apply_erased_preview

        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            # Chọn 2 vùng che rồi đánh dấu thành vùng chọn cố định (đa vùng)
            w.cover_table.selectRow(0)
            sm = w.cover_table.selectionModel()
            sm.select(w.cover_table.model().index(1, 0), sm.SelectionFlag.Select | sm.SelectionFlag.Rows)
            w.set_focus_from_selected()
            self.assertEqual(len(w.proj.scan_zones()), 2)
            self.assertEqual(w.zone_table.rowCount(), 2)
            self.assertEqual(w.cover_scope.currentData(), "zones")

            # Nới rộng vùng còn lại thêm +10px
            w.cover_expand.setValue(10)
            w.cover_table.selectRow(0)
            orig_w = w.proj.covers[0].w
            w.expand_selected_covers()
            self.assertEqual(w.proj.covers[0].w, orig_w + 20)

            # Kiểm tra xem trước đã che tức thì trên ảnh QPixmap thuần Qt
            pm = QPixmap(200, 120)
            pm.fill(QColor("#00aa00"))
            out_pm = apply_erased_preview(pm, [Cover(1, 20, 20, 60, 30, 0.0, 5.0, mode="solid", color="#ff0000")], 1.0)
            self.assertEqual(out_pm.toImage().pixelColor(40, 35).red(), 255)
            self.assertEqual(out_pm.toImage().pixelColor(40, 35).green(), 0)

    def test_render_guard_applies_unscanned_zones_when_user_confirms(self):
        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            w.proj.covers = []
            w.proj.set_scan_zones([{"x": 20, "y": 20, "w": 80, "h": 30, "always": True, "mode": "erase"}])
            w._fill_covers()
            w._fill_zones()
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                 mock.patch.object(w, "_run") as m_run:
                w.step_render()
                self.assertEqual(len(w.proj.covers), 1)
                self.assertTrue(w.proj.covers[0].fixed_box)
                m_run.assert_called_once()

    def test_draw_cover_starts_at_current_time_with_1s_default(self):
        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            w.proj.covers = []
            w._set_time(4.35)
            w.on_rect_drawn(10, 20, 100, 40)
            self.assertEqual(len(w.proj.covers), 1)
            c = w.proj.covers[0]
            self.assertAlmostEqual(c.start, 4.35, places=2)
            self.assertAlmostEqual(c.end, 5.35, places=2)

            # Gần cuối video -> kẹp về duration (20.0s)
            w._set_time(19.6)
            w.on_rect_drawn(10, 20, 100, 40)
            c2 = w.proj.covers[1]
            self.assertAlmostEqual(c2.start, 19.6, places=2)
            self.assertAlmostEqual(c2.end, 20.0, places=2)

            # Đứng ở cuối video (20.0s) -> vẫn có độ dài tối thiểu 0.1s
            w._set_time(20.0)
            w.on_rect_drawn(10, 20, 100, 40)
            c3 = w.proj.covers[2]
            self.assertAlmostEqual(c3.start, 19.9, places=2)
            self.assertAlmostEqual(c3.end, 20.0, places=2)

            # Vẫn chỉnh sửa được thời gian sau khi vẽ
            w._on_timeline_cover_time(c.id, 4.0, 7.5)
            self.assertAlmostEqual(c.start, 4.0, places=2)
            self.assertAlmostEqual(c.end, 7.5, places=2)

    def test_timeline_cover_click_plays_but_drag_does_not(self):
        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            w.tabs.setCurrentIndex(2)
            w.timeline.resize(800, 220)
            w.timeline.fit_to_view()
            w.timeline.canvas.grab()
            clip = next(cl for cl in w.timeline.canvas._clips if cl.kind == "cover" and cl.item_id == 2)
            center = clip.rect.center()

            selected: list[int] = []
            played: list[int] = []
            moved: list[tuple[int, float, float]] = []
            w.timeline.cover_selected.connect(selected.append)
            w.timeline.cover_play_requested.connect(played.append)
            w.timeline.cover_time_changed.connect(lambda cid, s, e: moved.append((cid, s, e)))

            def send_mouse(kind: QEvent.Type, pos: QPointF) -> None:
                ev = QMouseEvent(kind, pos, pos, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
                QApplication.sendEvent(w.timeline.canvas, ev)

            # Click (không kéo) -> chọn vùng che VÀ phát đoạn che
            send_mouse(QEvent.Type.MouseButtonPress, center)
            send_mouse(QEvent.Type.MouseButtonRelease, center)
            self.assertEqual(selected, [2])
            self.assertEqual(played, [2])

            # Kéo di chuyển (> 3px) -> đổi thời gian nhưng KHÔNG tự phát
            played.clear()
            send_mouse(QEvent.Type.MouseButtonPress, center)
            send_mouse(QEvent.Type.MouseMove, QPointF(center.x() + 20, center.y()))
            send_mouse(QEvent.Type.MouseButtonRelease, QPointF(center.x() + 20, center.y()))
            self.assertTrue(moved)
            self.assertEqual(played, [])

    def test_play_cover_range_ignores_stale_pos_and_stops_at_end(self):
        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            cov = w.proj.covers[1]  # 2.0 -> 6.0
            w.play_cover_range(cov)
            self.assertTrue(w._live)
            self.assertAlmostEqual(w._cur_t, 2.0, places=2)

            # Mốc vị trí cũ (trước khi seek kịp hoàn tất) phải bị bỏ qua
            w._on_vpos(12000)
            self.assertTrue(w._live)
            self.assertAlmostEqual(w._cur_t, 2.0, places=2)

            # Seek đã tới gần start -> xóa _play_seek_target và cập nhật thời gian
            w._on_vpos(2150)
            self.assertIsNone(w._play_seek_target)
            self.assertAlmostEqual(w._cur_t, 2.15, places=2)

            # Chạm cuối đoạn che -> tự dừng đúng tại cover.end (6.0s)
            w._on_vpos(6050)
            self.assertFalse(w._live)
            self.assertIsNone(w._play_stop_at)
            self.assertAlmostEqual(w._cur_t, 6.0, places=2)

    def test_cover_table_is_hidden_and_right_panel_toggles(self):
        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            w.show()
            w.tabs.setCurrentIndex(2)
            QApplication.processEvents()
            self.assertFalse(w.cover_table.isVisible(), "bảng toạ độ vùng che rườm rà phải được ẩn")
            self.assertTrue(w.cover_bar.isVisible(), "thanh thao tác vùng che tích hợp phải hiện ở tab Xoá chữ")
            self.assertTrue(w.right_panel.isVisible())
            self.assertFalse(w.side_rail.isVisible())

            w.set_right_panel_visible(False)
            QApplication.processEvents()
            self.assertFalse(w.right_panel.isVisible())
            self.assertTrue(w.side_rail.isVisible())

            w._rail_btns[2].click()
            QApplication.processEvents()
            self.assertTrue(w.right_panel.isVisible())
            self.assertEqual(w.tabs.currentIndex(), 2)
            w.close()

    def test_timeline_nudge_buttons_adjust_cover_by_01_and_02(self):
        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            w._on_timeline_cover_selected(2)  # 2.0 -> 6.0
            w.timeline.nudge_step.setCurrentIndex(w.timeline.nudge_step.findData(0.1))
            w.timeline.btn_end_plus.click()
            self.assertAlmostEqual(w.proj.covers[1].end, 6.1, places=2)
            w.timeline.btn_start_minus.click()
            self.assertAlmostEqual(w.proj.covers[1].start, 1.9, places=2)

            w.timeline.nudge_step.setCurrentIndex(w.timeline.nudge_step.findData(0.2))
            w.timeline.btn_end_minus.click()
            self.assertAlmostEqual(w.proj.covers[1].end, 5.9, places=2)
            w.timeline.btn_start_plus.click()
            self.assertAlmostEqual(w.proj.covers[1].start, 2.1, places=2)

            w.undo()
            self.assertAlmostEqual(w.proj.covers[1].start, 1.9, places=2)

    def test_integrated_cover_bar_edits_mode_always_and_pad(self):
        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            w.tabs.setCurrentIndex(2)
            w._on_timeline_cover_selected(2)
            w.cmb_cover_mode.setCurrentIndex(w.cmb_cover_mode.findData("blur"))
            self.assertEqual(w.proj.covers[1].mode, "blur")

            w.btn_cover_always.click()
            self.assertTrue(w.proj.covers[1].always)
            w.btn_cover_pad.click()
            self.assertTrue(w.proj.covers[1].nopad)

    def test_wide_log_dialog_opens_and_syncs_live(self):
        with tempfile.TemporaryDirectory() as t:
            w = self._window(Path(t))
            w.log.appendPlainText("Dòng log 1")
            w.show_wide_log()
            self.assertIsNotNone(w._log_dlg)
            self.assertTrue(w._log_dlg.isVisible())
            self.assertIn("Dòng log 1", w._log_dlg_edit.toPlainText())
            w.log.appendPlainText("Dòng log 2")
            self.assertIn("Dòng log 2", w._log_dlg_edit.toPlainText())
            w._log_dlg.close()


if __name__ == "__main__":
    unittest.main()
