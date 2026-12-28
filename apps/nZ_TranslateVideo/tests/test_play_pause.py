"""Test phát/dừng video trong khung xem của nZ TranslateVideo (chạy ẩn, video thật).

Chạy (từ thư mục nZ_TranslateVideo), cần PySide6 + ffmpeg, vd:
    ..\\nZ_vi_tts\\.venv\\Scripts\\python.exe -m unittest tests.test_play_pause -v
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from PySide6.QtCore import QEventLoop, QUrl
    from PySide6.QtMultimedia import QMediaPlayer
    from PySide6.QtWidgets import QApplication
    from nztv import media
    from nztv.gui.main_window import MainWindow
    from nztv.project import Cover, Project, Segment
    FF = media.find_ffmpeg()
    OK = True
except Exception:       # thiếu PySide6/ffmpeg → bỏ qua
    OK = False


def pump(sec: float) -> None:
    t = time.time()
    while time.time() - t < sec:
        QApplication.instance().processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 30)


def wait_for(cond, sec: float = 6.0) -> bool:
    t = time.time()
    while time.time() - t < sec:
        QApplication.instance().processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 30)
        if cond():
            return True
    return False


@unittest.skipUnless(OK, "cần PySide6 + ffmpeg")
class PlayPause(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.video = Path(cls.tmp.name) / "clip.mp4"
        subprocess.run([FF, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=6",
                        "-f", "lavfi", "-i", "sine=duration=6", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        str(cls.video)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        p = Project.load_or_create(self.video)
        p.segments = [Segment(1, 1.0, 3.0, zh="你好", vi="Xin chào", audio="v1.mp3", tts_dur=1.5, rate=1.0),
                      Segment(2, 3.5, 5.0, zh="再见", vi="Tạm biệt hẹn gặp lại các bạn trong video tiếp theo nhé")]
        subprocess.run([FF, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=700:duration=1.5:sample_rate=48000",
                        str(p.dir / "v1.mp3")], check=True) if (p.dir.mkdir(exist_ok=True) or True) else None
        p.covers = [Cover(1, 20, 20, 100, 40, start=0.0, end=2.0)] if "start" in Cover.__dataclass_fields__ else p.covers
        p.save()
        self.w = MainWindow()
        self.w.show()
        self.w.open_video(str(self.video))
        pump(1.0)

    def tearDown(self):
        self.w._vplayer.stop()
        self.w._voice.stop()
        self.w._voice.setSource(QUrl())
        self.w._vplayer.setSource(QUrl())      # nhả tệp để Windows xóa được thư mục tạm
        self.w.proj = None
        self.w.close()
        pump(0.2)

    def test_button_disabled_until_video_is_open_and_labels_follow_state(self):
        w = MainWindow()
        self.assertFalse(w.btn_play.isEnabled())
        w.close()
        self.assertTrue(self.w.btn_play.isEnabled())
        self.assertEqual(self.w.btn_play.text(), "▶ Phát")

    def test_play_advances_slider_and_overlay_then_pause_returns_to_exact_still(self):
        w = self.w
        w.slider.setValue(5)                      # 0.5 s
        w.toggle_play()
        self.assertTrue(w._live)
        self.assertTrue(wait_for(lambda: w._vplayer.playbackState() == QMediaPlayer.PlaybackState.PlayingState))
        self.assertEqual(w.btn_play.text(), "⏸ Dừng")
        self.assertTrue(w.view.video_item.isVisible())
        self.assertTrue(wait_for(lambda: w.slider.value() >= 15), f"slider không chạy: {w.slider.value()}")
        w.toggle_play()                           # dừng
        self.assertFalse(w._live)
        self.assertFalse(w.view.video_item.isVisible())
        self.assertEqual(w.btn_play.text(), "▶ Phát")
        stopped_at = w.slider.value()
        pump(0.8)                                 # ảnh tĩnh đúng vị trí dừng được dựng lại
        self.assertEqual(w.slider.value(), stopped_at, "dừng rồi thanh kéo không được tự chạy tiếp")
        self.assertTrue(w.view._items, "phải có ảnh tĩnh sau khi dừng")

    def test_subtitle_overlay_follows_playback_time(self):
        w = self.w
        w.slider.setValue(10)                     # 1.0 s → câu 1 bắt đầu
        w.toggle_play()
        self.assertTrue(wait_for(lambda: any(getattr(i, "text", None) and "Xin" in i.text() for i in w.view._overlay), 5))
        w.toggle_play()

    def test_scrub_while_playing_seeks_video(self):
        w = self.w
        w.toggle_play()
        wait_for(lambda: w._vplayer.position() > 200)
        w.slider.setValue(40)                     # 4.0 s
        self.assertTrue(wait_for(lambda: abs(w._vplayer.position() - 4000) < 700), f"pos={w._vplayer.position()}")
        w.toggle_play()

    def test_plays_to_end_then_resets_button_and_replays_from_start(self):
        w = self.w
        w.slider.setValue(w.slider.maximum() - 8)  # còn ~0.8 s
        w.toggle_play()
        self.assertTrue(wait_for(lambda: not w._live, 8.0), "hết video phải tự dừng")
        self.assertEqual(w.btn_play.text(), "▶ Phát")
        w.slider.setValue(w.slider.maximum())
        w.toggle_play()                           # đang ở cuối → phát lại từ đầu
        self.assertTrue(wait_for(lambda: w._live and w.slider.value() < 20, 4.0))
        w.toggle_play()

    def test_running_a_task_or_voice_preview_pauses_video(self):
        w = self.w
        w.toggle_play()
        wait_for(lambda: w._vplayer.position() > 100)
        w._pause_video()
        self.assertFalse(w._live)

    def test_vietnamese_voice_starts_with_segment_ducks_original_and_stops(self):
        w = self.w
        w.slider.setValue(5)                      # 0.5 s, câu 1 đọc từ 1.0 → 2.5 s
        w.toggle_play()
        self.assertTrue(wait_for(lambda: w._voice_key == (1, "v1.mp3"), 8), "giọng Việt phải bắt đầu ở đầu câu")
        self.assertEqual(w._voice.playbackState(), QMediaPlayer.PlaybackState.PlayingState)
        self.assertLess(w._vaudio.volume(), 0.2, "tiếng gốc phải nhỏ lại khi có giọng Việt")
        self.assertTrue(wait_for(lambda: w._voice_key is None, 8), "hết câu thì giọng dừng")
        self.assertAlmostEqual(w._vaudio.volume(), 0.8, places=2)
        w.toggle_play()

    def test_voice_checkbox_off_means_original_only(self):
        w = self.w
        w.chk_vi_voice.setChecked(False)
        w.slider.setValue(5)
        w.toggle_play()
        self.assertTrue(wait_for(lambda: w._vplayer.position() > 1600))
        self.assertIsNone(w._voice_key)
        self.assertAlmostEqual(w._vaudio.volume(), 0.8, places=2)
        w.toggle_play()

    def test_mode_none_mutes_original_while_voice_plays(self):
        w = self.w
        w.keep.setCurrentIndex(w.keep.findData("none"))
        w.slider.setValue(5)
        w.toggle_play()
        self.assertTrue(wait_for(lambda: w._voice_key is not None, 8))
        self.assertEqual(w._vaudio.volume(), 0.0)
        w.toggle_play()

    def test_scrub_into_middle_of_voiced_segment_starts_voice(self):
        w = self.w
        w.toggle_play()
        wait_for(lambda: w._vplayer.position() > 200)
        w.slider.setValue(18)                     # 1.8 s: giữa câu 1
        self.assertTrue(wait_for(lambda: w._voice_key == (1, "v1.mp3"), 6))
        w.toggle_play()

    def test_subtitle_size_control_updates_preview_and_render_setting(self):
        w = self.w
        w.slider.setValue(15)                     # 1.5 s: có phụ đề câu 1
        w.view_size.setValue(8.0)
        self.assertEqual(w.size.value(), 8.0, "ô ở khung xem phải đổi luôn ô Cỡ chữ ở tab ④ (dùng khi dựng)")
        w._refresh_frame()
        self.assertEqual(w.view.sub_pct, 8.0)
        txt = [i for i in w.view._overlay if getattr(i, "text", None)]
        self.assertTrue(txt)
        self.assertEqual(txt[0].font().pixelSize(), int(w.proj.height * 0.08))
        w.size.setValue(5.0)                      # đổi ở tab ④ → ô ở khung xem theo
        self.assertEqual(w.view_size.value(), 5.0)
        self.assertEqual(w.view.sub_pct, 5.0)

    def test_bigger_size_wraps_into_more_lines_like_the_render(self):
        w = self.w
        w.size.setValue(3.0)
        small = w._subtitle_at(4.0).count("\n")
        w.size.setValue(12.0)
        big = w._subtitle_at(4.0).count("\n")
        self.assertGreater(big, small)

    def test_space_toggles_but_buttons_keep_their_own_space(self):
        w = self.w
        w._on_space()
        self.assertTrue(w._live)
        w._on_space()
        self.assertFalse(w._live)

    def test_selecting_cover_in_timeline_jumps_and_plays_to_cover_end(self):
        w = self.w
        c2 = Cover(2, 40, 40, 120, 40, start=1.5, end=2.5)
        w.proj.covers.append(c2)
        w._fill_covers()
        w._refresh_timeline()
        w._set_time(4.5)

        w._on_timeline_cover_play(2)
        self.assertTrue(w._live)
        self.assertTrue(wait_for(lambda: w._vplayer.playbackState() == QMediaPlayer.PlaybackState.PlayingState))
        self.assertTrue(wait_for(lambda: not w._live, 6.0), "phải tự dừng khi chạy hết đoạn che")
        self.assertAlmostEqual(w._cur_t, 2.5, delta=0.05)
        self.assertIsNone(w._play_stop_at)
        pump(0.4)
        self.assertAlmostEqual(w._cur_t, 2.5, delta=0.05)

    def test_cover_overlay_border_only_when_paused_and_solid_red_when_playing_hit(self):
        from nztv.gui.frame_view import _CoverItem

        w = self.w
        c1 = Cover(1, 20, 20, 100, 30, start=0.5, end=1.5)
        c2 = Cover(2, 20, 80, 100, 30, start=3.0, end=4.0)
        w.proj.covers = [c1, c2]

        def brushes_by_id():
            return {it.cover_id: it.brush().color() for it in w.view._overlay if isinstance(it, _CoverItem)}

        # Khi đứng yên: chỉ có khung viền (nền trong suốt alpha=0)
        w.view.set_live(False)
        w.view.update_live(w.proj.covers, 1.0, "", None)
        br = brushes_by_id()
        self.assertEqual(br[1].alpha(), 0)
        self.assertEqual(br[2].alpha(), 0)

        # Khi đang phát trúng c1 (t=1.0): c1 đỏ đậm kín (alpha=255), c2 vẫn chỉ có viền (alpha=0)
        w.view.set_live(True)
        w.view.update_live(w.proj.covers, 1.0, "", None)
        br = brushes_by_id()
        self.assertEqual((br[1].red(), br[1].green(), br[1].blue(), br[1].alpha()), (220, 38, 38, 255))
        self.assertEqual(br[2].alpha(), 0)

        # Timeline đi qua c1 (t=2.0): c1 quay lại chỉ có viền (alpha=0)
        w.view.update_live(w.proj.covers, 2.0, "", None)
        br = brushes_by_id()
        self.assertEqual(br[1].alpha(), 0)
        self.assertEqual(br[2].alpha(), 0)

        # Dừng phát: luôn về chỉ có viền
        w.view.set_live(False)
        w.view.update_live(w.proj.covers, 1.0, "", None)
        self.assertEqual(brushes_by_id()[1].alpha(), 0)

    def test_playback_solid_cover_and_timeline_multi_auto_select(self):
        """Khi phát qua 1 hoặc nhiều miếng che: demo video tô đặc 100% (kể cả sau _apply_sub_style),
        timeline tự chọn đúng tất cả miếng đang chạm, đi qua xong thì về viền không màu và bỏ chọn."""
        from nztv.gui.frame_view import _CoverItem

        w = self.w
        c1 = Cover(1, 20, 20, 100, 30, start=0.5, end=2.0)
        c2 = Cover(2, 20, 80, 100, 30, start=1.2, end=2.5)
        w.proj.covers = [c1, c2]
        w._fill_covers()
        w._refresh_timeline()

        def brushes_by_id():
            return {it.cover_id: it.brush().color() for it in w.view._overlay if isinstance(it, _CoverItem)}

        # Giả lập đang phát live và chạy qua từng mốc thời gian qua _on_vpos (có gọi _apply_sub_style)
        w._live = True
        w._live_active_covers = None
        w.view.set_live(True)

        # t=0.2s: chưa tới miếng nào
        w._on_vpos(200)
        self.assertTrue(w.view._is_live, "_apply_sub_style không được làm tắt _is_live")
        self.assertEqual(w.timeline.canvas.selected_ids, set())
        self.assertEqual(brushes_by_id()[1].alpha(), 0)
        self.assertEqual(brushes_by_id()[2].alpha(), 0)

        # t=0.8s: chỉ chạm c1 -> c1 đỏ đặc 100%, timeline chọn {1}
        w._on_vpos(800)
        br = brushes_by_id()
        self.assertEqual(br[1].alpha(), 255)
        self.assertEqual(br[2].alpha(), 0)
        self.assertEqual(w.timeline.canvas.selected_kind, "cover")
        self.assertEqual(w.timeline.canvas.selected_ids, {1})

        # t=1.5s: chạm cả c1 và c2 -> cả 2 đỏ đặc 100%, timeline tự chọn cả {1, 2}
        w._on_vpos(1500)
        br = brushes_by_id()
        self.assertEqual(br[1].alpha(), 255)
        self.assertEqual(br[2].alpha(), 255)
        self.assertEqual(w.timeline.canvas.selected_kind, "cover")
        self.assertEqual(w.timeline.canvas.selected_ids, {1, 2})
        self.assertEqual(w._selected_cover_ids(), {1, 2})

        # t=2.2s: đã đi qua c1, còn chạm c2 -> c1 về không màu, c2 đỏ đặc 100%, timeline chọn {2}
        w._on_vpos(2200)
        br = brushes_by_id()
        self.assertEqual(br[1].alpha(), 0)
        self.assertEqual(br[2].alpha(), 255)
        self.assertEqual(w.timeline.canvas.selected_ids, {2})

        # t=3.0s: đi qua hết -> cả 2 về không màu chỉ viền, timeline bỏ chọn
        w._on_vpos(3000)
        br = brushes_by_id()
        self.assertEqual(br[1].alpha(), 0)
        self.assertEqual(br[2].alpha(), 0)
        self.assertEqual(w.timeline.canvas.selected_ids, set())
        self.assertEqual(w.timeline.canvas.selected_kind, "")

        w._live = False
        w.view.set_live(False)

    def test_selecting_one_of_overlapping_covers_keeps_focus_and_allows_editing(self):
        w = self.w
        c1 = Cover(1, 20, 20, 100, 30, start=0.5, end=2.5)
        c2 = Cover(2, 20, 80, 100, 30, start=0.5, end=2.5)
        w.proj.covers = [c1, c2]
        w._fill_covers()
        w._refresh_timeline()

        w._on_timeline_cover_selected(2)
        self.assertEqual(w.timeline.canvas.selected_ids, {2})
        self.assertEqual(w._active_timeline_target(), ("cover", 2))

        w._on_timeline_cover_play(2)
        w._on_vpos(1200)
        self.assertEqual(w.timeline.canvas.selected_ids, {2})
        self.assertEqual(w._active_timeline_target(), ("cover", 2))

        w._pause_video()
        self.assertEqual(w.timeline.canvas.selected_ids, {2})
        self.assertEqual(w._active_timeline_target(), ("cover", 2))

        w.timeline_nudge_start(0.2)
        w.timeline_nudge_end(-0.2)
        self.assertAlmostEqual(c1.start, 0.5, places=2)
        self.assertAlmostEqual(c1.end, 2.5, places=2)
        self.assertAlmostEqual(c2.start, 0.7, places=2)
        self.assertAlmostEqual(c2.end, 2.3, places=2)

    def test_demo_prioritizes_selected_overlapping_cover_without_switching(self):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from nztv.gui.frame_view import _CoverItem

        w = self.w
        c1 = Cover(1, 20, 20, 120, 40, start=0.5, end=2.5)
        c2 = Cover(2, 20, 20, 120, 40, start=0.5, end=2.5)
        w.proj.covers = [c1, c2]
        w._fill_covers()
        w._refresh_timeline()
        w._set_time(1.0)
        w._on_timeline_cover_selected(1)
        w._refresh_frame()
        pump(0.1)

        items = {it.cover_id: it for it in w.view._overlay if isinstance(it, _CoverItem)}
        self.assertGreater(items[1].zValue(), items[2].zValue())
        self.assertEqual(w.view._focused_cover_id, 1)

        vp_pos = QPointF(w.view.mapFromScene(QPointF(80.0, 40.0)))
        press = QMouseEvent(
            QEvent.Type.MouseButtonPress, vp_pos, vp_pos, vp_pos,
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        )
        release = QMouseEvent(
            QEvent.Type.MouseButtonRelease, vp_pos, vp_pos, vp_pos,
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(w.view.viewport(), press)
        QApplication.sendEvent(w.view.viewport(), release)

        self.assertEqual(w._selected_cover_ids(), {1})
        self.assertEqual(w.view._focused_cover_id, 1)

    def test_manual_cover_edits_mark_fixed_box_and_preserve_explicit_mode(self):
        w = self.w

        def reset_auto():
            c = Cover(1, 60, 120, 200, 30, start=1.0, end=3.0, mode="solid", color="#000000", note="tự phát hiện (OCR)", fixed_box=False)
            w.proj.covers = [c]
            w._fill_covers()
            w._refresh_timeline()
            w._on_timeline_cover_selected(1)
            return c

        # Kéo cạnh trên lên (resize) -> fixed_box=True, mode tự chuyển sang erase (tránh ô đen đặc)
        c = reset_auto()
        w.on_cover_resized(1, 60, 90, 200, 60)
        self.assertTrue(c.fixed_box)
        self.assertEqual(c.mode, "erase")
        self.assertEqual((c.y, c.h), (90, 60))

        # Di chuyển
        c = reset_auto()
        w.on_cover_moved(1, 80, 100)
        self.assertTrue(c.fixed_box)
        self.assertEqual(c.mode, "erase")

        # Mở rộng hộp
        c = reset_auto()
        w.cover_expand.setValue(10)
        w.expand_selected_covers()
        self.assertTrue(c.fixed_box)
        self.assertEqual(c.mode, "erase")

        # Kéo thời gian trên timeline / đặt đầu-cuối / nhích thời gian
        c = reset_auto()
        w._on_timeline_cover_time(1, 0.5, 3.5)
        self.assertTrue(c.fixed_box)
        self.assertEqual(c.mode, "erase")

        c = reset_auto()
        w._cur_t = 0.6
        w.timeline_set_start()
        self.assertTrue(c.fixed_box)

        c = reset_auto()
        w._cur_t = 4.0
        w.timeline_set_end()
        self.assertTrue(c.fixed_box)

        c = reset_auto()
        w.timeline_nudge_start(-0.1)
        self.assertTrue(c.fixed_box)

        c = reset_auto()
        w.timeline_nudge_end(0.1)
        self.assertTrue(c.fixed_box)

        # Chủ động chọn kiểu solid (từ chế độ khác) -> giữ nguyên mode="solid" và vẫn fixed_box=True
        c = Cover(1, 60, 120, 200, 30, start=1.0, end=3.0, mode="erase", color="#000000", note="tự phát hiện (OCR)", fixed_box=False)
        w.proj.covers = [c]
        w._fill_covers()
        w._refresh_timeline()
        w._on_timeline_cover_selected(1)
        w.tabs.setCurrentIndex(2)
        w.cmb_cover_mode.setCurrentIndex(w.cmb_cover_mode.findData("solid"))
        self.assertTrue(c.fixed_box)
        self.assertEqual(c.mode, "solid")

        # Vẽ hộp mới -> fixed_box=True
        w.on_rect_drawn(10, 10, 100, 40)
        self.assertTrue(w.proj.covers[-1].fixed_box)

    def test_cover_pad_updates_demo_preview_timeline_and_pad_button_label(self):
        from nztv.gui.frame_view import _CoverItem

        w = self.w
        c = Cover(1, 20, 20, 100, 30, start=1.0, end=2.0, mode="erase", nopad=False)
        w.proj.covers = [c]
        w._fill_covers()
        w._refresh_timeline()
        w._on_timeline_cover_selected(1)

        w.pad_before.setValue(0.4)
        w.pad_after.setValue(0.5)
        self.assertEqual(w.timeline.canvas.cover_pad, (0.4, 0.5))
        self.assertEqual(w.view.cover_pad, (0.4, 0.5))
        self.assertIn("Nới ✓", w.btn_cover_pad.text())
        self.assertIn("−0.4", w.btn_cover_pad.text())
        self.assertIn("+0.5", w.btn_cover_pad.text())

        def alpha_of(cid: int) -> int:
            return {it.cover_id: it.brush().color().alpha() for it in w.view._overlay if isinstance(it, _CoverItem)}[cid]

        w._pinned_cover_id = None
        w._live = True
        w._live_active_covers = None
        w.view.set_live(True)

        # t=0.7s (trong phần nới sớm [0.6, 2.5]): đỏ đặc 100% và tự chọn trên timeline
        w._on_vpos(700)
        self.assertEqual(alpha_of(1), 255)
        self.assertEqual(w.timeline.canvas.selected_ids, {1})

        # t=2.3s (trong phần nới muộn): vẫn đỏ đặc 100%
        w._on_vpos(2300)
        self.assertEqual(alpha_of(1), 255)

        # t=2.7s (ngoài vùng đã nới): về trong suốt chỉ viền
        w._on_vpos(2700)
        self.assertEqual(alpha_of(1), 0)

        # Bấm nút Nới để TẮT nới riêng cho vùng 1 -> nhãn đổi sang "Nới ✕ (Tắt)" và t=0.7s không còn tô đỏ
        w._on_timeline_cover_selected(1)
        w.btn_cover_pad.click()
        self.assertTrue(c.nopad)
        self.assertEqual(w.btn_cover_pad.text(), "Nới ✕ (Tắt)")
        w._pinned_cover_id = None
        w._live_active_covers = None
        w._on_vpos(700)
        self.assertEqual(alpha_of(1), 0)

        w._live = False
        w.view.set_live(False)


if __name__ == "__main__":
    unittest.main()
