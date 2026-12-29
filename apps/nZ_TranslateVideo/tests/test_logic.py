"""Test phần logic thuần của nZ_TranslateVideo (không cần ffmpeg/AI)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nztv import asr, covers, media, progress, scene, subs, translate, tts  # noqa: E402
from nztv.project import Cover, Project, Segment  # noqa: E402
from nztv import pipeline, proc, render, script  # noqa: E402


class ProbeTests(unittest.TestCase):
    def test_parse_probe(self):
        err = ("  Duration: 00:01:23.50, start: 0.0, bitrate: 1000 kb/s\n"
               "  Stream #0:0: Video: h264 (High), yuv420p, 1920x1080 [SAR 1:1 DAR 16:9], 29.97 fps, 30 tbr\n"
               "  Stream #0:1: Audio: aac, 48000 Hz, stereo\n")
        i = media.parse_probe(err)
        self.assertAlmostEqual(i["duration"], 83.5)
        self.assertEqual((i["width"], i["height"]), (1920, 1080))
        self.assertAlmostEqual(i["fps"], 29.97)
        self.assertTrue(i["has_audio"] and i["has_video"])

    def test_probe_ignores_cover_art_and_hex_noise(self):
        err = "  Stream #0:0: Video: mjpeg, 600x600, 90k tbr (attached pic)\n  Stream #0:1: Audio: mp3\n"
        i = media.parse_probe(err)
        self.assertFalse(i["has_video"])
        self.assertTrue(i["has_audio"])


class AsrTests(unittest.TestCase):
    def test_segments_filtered(self):
        data = {"segments": [
            {"start": 0, "end": 2, "text": " 你好 ", "kind": "speech"},
            {"start": 2, "end": 3, "text": "音乐", "kind": "music"},
            {"start": 3, "end": 3.1, "text": "短", "kind": "speech"},
            {"start": 4, "end": 6, "text": "被过滤", "kind": "speech", "dropped": "bịa"},
            {"start": 6, "end": 8, "text": "再见", "kind": "lyrics"},
        ]}
        segs = asr.segments_from_nzcap(data)
        self.assertEqual([s.zh for s in segs], ["你好", "再见"])
        self.assertEqual([s.id for s in segs], [1, 2])


class SplitTests(unittest.TestCase):
    def test_split_on_silence_and_length(self):
        w = lambda a, b, t: {"start": a, "end": b, "text": t, "kind": "speech"}
        words = [w(0, 0.3, "你"), w(0.3, 0.6, "好"), w(5, 5.3, "再"), w(5.3, 5.6, "见")]
        self.assertEqual(asr.split_by_words(words), [(0.0, 0.6, "你好"), (5.0, 5.6, "再见")])
        long = [w(i * 0.2, i * 0.2 + 0.2, "字") for i in range(40)]
        parts = asr.split_by_words(long)
        self.assertGreater(len(parts), 1)
        self.assertEqual("".join(p[2] for p in parts), "字" * 40)

    def test_long_segment_is_split(self):
        words = [{"start": 1, "end": 1.5, "text": "甲乙", "kind": "speech"}, {"start": 20, "end": 20.5, "text": "丙丁", "kind": "speech"}]
        segs = asr.segments_from_nzcap({"segments": [{"start": 1, "end": 20.5, "text": "甲乙丙丁", "words": words}]})
        self.assertEqual([s.zh for s in segs], ["甲乙", "丙丁"])


class TranslateTests(unittest.TestCase):
    def test_parse_response_variants(self):
        self.assertEqual(translate.parse_response('[{"id":1,"vi":"Xin chào"}]'), {1: "Xin chào"})
        fenced = 'Đây là kết quả:\n```json\n[{"id": "2", "vi": " Tạm biệt "}]\n```'
        self.assertEqual(translate.parse_response(fenced), {2: "Tạm biệt"})
        self.assertEqual(translate.parse_response("không có json"), {})
        self.assertEqual(translate.parse_response("[{bad json}]"), {})

    def test_translate_batches_and_retries_missing(self):
        segs = [Segment(id=i, start=i, end=i + 2, zh=f"句{i}") for i in range(1, 4)]
        calls = []

        def chat(prompt):
            calls.append(prompt)
            ids = [int(x) for x in __import__("re").findall(r'"id": (\d+)', prompt)]
            if len(calls) == 1:  # lô đầu thiếu câu 3
                return json.dumps([{"id": i, "vi": f"vi{i}"} for i in ids if i != 3])
            return json.dumps([{"id": i, "vi": f"vi{i}"} for i in ids])

        n = translate.translate_segments(segs, chat=chat, batch=8)
        self.assertEqual(n, 3)
        self.assertEqual([s.vi for s in segs], ["vi1", "vi2", "vi3"])
        self.assertEqual(len(calls), 2)

    def test_skips_translated_and_skipped(self):
        segs = [Segment(1, 0, 2, zh="a", vi="đã có"), Segment(2, 2, 4, zh="b", skip=True), Segment(3, 4, 6, zh="c")]
        translate.translate_segments(segs, chat=lambda p: '[{"id":3,"vi":"x"}]')
        self.assertEqual([s.vi for s in segs], ["đã có", "", "x"])

    def test_prompt_has_glossary_and_budget(self):
        p = translate.build_prompt([{"id": 1, "zh": "你好", "max": 30}], {"师父": "sư phụ"})
        self.assertIn("sư phụ", p)
        self.assertIn('"max": 30', p)

    def test_styles_sliding_window_and_polish_pass(self):
        for key, _label in translate.STYLES:
            pr = translate.build_prompt([{"id": 1, "zh": "你好", "max": 30}], style=key)
            self.assertIn("CHỐNG DỊCH TỪNG CHỮ", pr)
            self.assertIn("TRÁNH:", pr)

        segs = [Segment(id=i, start=i * 2.0, end=i * 2.0 + 2.0, zh=f"句{i}") for i in range(1, 6)]
        seen_prompts: list[str] = []

        def chat(prompt):
            seen_prompts.append(prompt)
            if "Đọc lướt toàn bộ lời thoại" in prompt:
                return "Cô gái xưng em, công an gọi chị; giọng đời thường."
            if "CHUỐT lại phần 'vi'" in prompt:
                return json.dumps([
                    {"id": 1, "vi": "mượt 1"},
                    {"id": 2, "vi": "lỗi 汉字"},   # còn chữ Hán -> phải bị từ chối, giữ bản lượt 1
                    {"id": 3, "vi": "mượt 3"},
                    {"id": 4, "vi": "mượt 4"},
                    {"id": 5, "vi": "mượt 5"},
                ])
            ids = [int(x) for x in __import__("re").findall(r'"id": (\d+)', prompt)]
            return json.dumps([{"id": i, "vi": f"nháp {i}"} for i in ids])

        n = translate.translate_segments(segs, chat=chat, batch=3, style="casual")
        self.assertEqual(n, 5)
        # Lô 2 phải nhìn thấy 3 câu Việt vừa dịch ở lô 1 + quy ước xưng hô
        batch2 = [p for p in seen_prompts if '"id": 4' in p and "CHUỐT" not in p][0]
        self.assertIn("nháp 1", batch2)
        self.assertIn("Cô gái xưng em", batch2)
        # Lượt chuốt cập nhật câu 1,3,4,5 và từ chối câu 2 bị lẫn chữ Hán
        self.assertEqual([s.vi for s in segs], ["mượt 1", "nháp 2", "mượt 3", "mượt 4", "mượt 5"])
        self.assertEqual(progress.parse("Chuốt lời thoại 10/20 câu"), ("Chuốt lời thoại", 0.5))


class TtsFitTests(unittest.TestCase):
    def test_fit_rate(self):
        self.assertEqual(tts.fit_rate(2.0, 3.0), (1.0, 0.0))
        r, o = tts.fit_rate(3.9, 3.0)
        self.assertAlmostEqual(r, 1.3)
        self.assertEqual(o, 0.0)
        r, o = tts.fit_rate(6.0, 3.0, extra_gap=0.5)
        self.assertEqual(r, 1.3)
        self.assertGreater(o, 0)
        self.assertEqual(tts.fit_rate(2.4, 2.0, extra_gap=0.5), (1.0, 0.0))

    def test_place_pcm_no_overlap_and_overlap_clamp(self):
        buf = bytearray(20)
        tts.place_pcm(buf, bytes([1, 0, 2, 0]), 2)  # mẫu 2,3
        self.assertEqual(bytes(buf[4:8]), bytes([1, 0, 2, 0]))
        loud = (30000).to_bytes(2, "little", signed=True)
        b2 = bytearray(loud * 4)
        tts.place_pcm(b2, loud * 2, 1)  # chồng -> cộng và chặn tràn 32767
        vals = [int.from_bytes(b2[i:i + 2], "little", signed=True) for i in range(0, 8, 2)]
        self.assertEqual(vals, [30000, 32767, 32767, 30000])

    def test_place_pcm_out_of_range_is_safe(self):
        buf = bytearray(8)
        tts.place_pcm(buf, bytes(100), 1000)
        tts.place_pcm(buf, bytes([1, 0, 1, 0]), -5)
        self.assertEqual(len(buf), 8)


class CoverTests(unittest.TestCase):
    def _det(self, t, x, y, w, h, text="中文字幕", score=0.9):
        return {"t": t, "boxes": [{"x": x, "y": y, "w": w, "h": h, "text": text, "score": score}]}

    def test_cjk(self):
        self.assertTrue(covers.has_cjk("Hello 你好"))
        self.assertFalse(covers.has_cjk("Xin chào ABC 123"))

    def test_subtitle_band_clustered_despite_changing_width(self):
        dets = [self._det(i, 300 - i * 10, 600, 200 + i * 20, 40) for i in range(5)]
        cs = covers.cluster_boxes(dets, 1.0, 1280, 720)
        self.assertEqual(len(cs), 1)
        c = cs[0]
        self.assertTrue(c.y <= 600 - 1 and c.y + c.h >= 640)
        self.assertLessEqual(c.start, 0.5)
        self.assertGreaterEqual(c.end, 4.5)

    def test_ignores_non_cjk_low_score_and_one_off(self):
        dets = [self._det(0, 100, 600, 200, 40, text="Hello"),
                self._det(1, 100, 600, 200, 40, score=0.2),
                self._det(2, 100, 100, 50, 20)]
        self.assertEqual(covers.cluster_boxes(dets, 1.0, 1280, 720), [])

    def test_two_bands_and_time_gap_split(self):
        dets = [self._det(0, 100, 600, 300, 40), self._det(1, 100, 600, 300, 40),
                self._det(0, 900, 30, 120, 30), self._det(1, 900, 30, 120, 30),
                self._det(20, 100, 600, 300, 40), self._det(21, 100, 600, 300, 40)]
        cs = covers.cluster_boxes(dets, 1.0, 1280, 720)
        self.assertEqual(len(cs), 3)  # logo trên + phụ đề đoạn 1 + phụ đề đoạn 2 (cách xa)

    def test_clamped_to_frame(self):
        dets = [self._det(0, 0, 0, 50, 20), self._det(1, 0, 0, 50, 20)]
        c = covers.cluster_boxes(dets, 1.0, 100, 100)[0]
        self.assertGreaterEqual(c.x, 0)
        self.assertGreaterEqual(c.y, 0)
        self.assertLessEqual(c.x + c.w, 100)

    def test_sample_color(self):
        from PIL import Image, ImageDraw

        with tempfile.TemporaryDirectory() as d:
            im = Image.new("RGB", (100, 100), (10, 20, 30))
            ImageDraw.Draw(im).rectangle([40, 40, 60, 60], fill=(255, 255, 255))
            f = Path(d) / "a.png"
            im.save(f)
            self.assertEqual(covers.sample_color(f, 40, 40, 21, 21), "#0a141e")


class OcrSourceTests(unittest.TestCase):
    def _d(self, t, text, y=600):
        return {"t": t, "boxes": [{"x": 100, "y": y, "w": 300, "h": 40, "text": text, "score": 0.9}]}

    def test_merges_same_text_and_splits_changes(self):
        dets = [self._d(0, "哎呀不要那样切"), self._d(0.5, "哎呀不要那样切"), self._d(1.0, "哎呀不要那样切!"),
                self._d(1.5, "快跑啊"), self._d(2.0, "快跑啊"), self._d(5.0, "再见了")]
        segs = covers.subtitle_segments(dets, 0.5, 720)
        self.assertEqual([s["text"] for s in segs], ["哎呀不要那样切", "快跑啊", "再见了"])
        self.assertLessEqual(segs[0]["end"], segs[1]["start"])
        self.assertAlmostEqual(segs[2]["start"], 4.75)

    def test_ocr_vote_beats_single_misread(self):
        dets = [self._d(0, "干什么事"), self._d(0.5, "千什么事"), self._d(1.0, "干什么事")]
        self.assertEqual(covers.subtitle_segments(dets, 0.5, 720)[0]["text"], "干什么事")
        self.assertEqual(covers.vote_text(["ab", "abc"]), "abc")  # hòa phiếu → bản dài hơn

    def test_scope_bottom_drops_corner_logo(self):
        top = Cover(1, 500, 10, 150, 40)
        low = Cover(2, 100, 600, 400, 50)
        self.assertEqual([c.id for c in covers.filter_scope([top, low], 720, "bottom")], [2])
        self.assertEqual(len(covers.filter_scope([top, low], 720, "all")), 2)

    def test_crop_y_is_even_and_bounded(self):
        self.assertEqual(covers.crop_y(1280, 0.45), 576)
        self.assertEqual(covers.crop_y(577, 0.45) % 2, 0)
        self.assertEqual(covers.crop_y(720, 0.0), 0)

    def test_ignores_top_watermark_and_non_cjk(self):
        dets = [self._d(0, "水印水印", y=20), self._d(0.5, "Hello world"), self._d(1, "你好吗")]
        self.assertEqual([s["text"] for s in covers.subtitle_segments(dets, 0.5, 720)], ["你好吗"])

    def test_border_stddev(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as d:
            flat = Path(d) / "f.png"
            Image.new("RGB", (100, 100), (50, 50, 50)).save(flat)
            self.assertEqual(covers.border_stddev(flat, 30, 30, 40, 20), 0.0)
            noisy = Image.new("RGB", (100, 100))
            noisy.putdata([(255, 255, 255) if (i // 3) % 2 else (0, 0, 0) for i in range(10000)])
            n = Path(d) / "n.png"
            noisy.save(n)
            self.assertGreater(covers.border_stddev(n, 30, 30, 40, 20), 50)


class PromptContextTests(unittest.TestCase):
    def test_context_and_script_in_prompt(self):
        p = translate.build_prompt([{"id": 1, "zh": "切", "max": 20}], None, "mèo con nấu ăn", ["菜板", "切"])
        self.assertIn("mèo con nấu ăn", p)
        self.assertIn("菜板 | 切", p)


class SubsTests(unittest.TestCase):
    def test_times(self):
        self.assertEqual(subs.srt_time(3661.5), "01:01:01,500")
        self.assertEqual(subs.ass_time(3661.5), "1:01:01.50")

    def test_wrap_never_drops_text(self):
        text = "một hai ba bốn năm sáu bảy tám chín mười mười một mười hai mười ba"
        lines = subs.wrap(text, 12, max_lines=2)
        self.assertEqual(len(lines), 2)
        self.assertEqual(" ".join(lines).split(), text.split())

    def test_srt_and_ass(self):
        p = Project(video="x.mp4", width=1280, height=720)
        p.segments = [Segment(1, 0, 2, zh="a", vi="Xin chào"), Segment(2, 2, 3, zh="b", vi=""),
                      Segment(3, 3, 4, zh="c", vi="Ẩn", skip=True)]
        srt = subs.build_srt(p.segments)
        self.assertIn("Xin chào", srt)
        self.assertNotIn("Ẩn", srt)
        ass = subs.build_ass(p)
        self.assertIn("PlayResX: 1280", ass)
        self.assertEqual(ass.count("Dialogue:"), 1)

    def test_ass_position_follows_cover(self):
        p = Project(video="x.mp4", width=1280, height=720)
        p.segments = [Segment(1, 0, 2, zh="a", vi="Xin chào")]
        p.covers = [Cover(1, 200, 600, 800, 60)]
        ass = subs.build_ass(p, position="cover")
        self.assertIn("\\an5\\pos(600,630)", ass)

    def test_ass_escapes_braces(self):
        p = Project(video="x.mp4", width=640, height=360)
        p.segments = [Segment(1, 0, 1, zh="a", vi="a {b} c")]
        self.assertNotIn("{b}", subs.build_ass(p))


class FilterTests(unittest.TestCase):
    def _p(self):
        p = Project(video="x.mp4", width=1280, height=720)
        p.covers = [Cover(1, 101, 601, 301, 51, 1.0, 3.0, "solid", "#112233"), Cover(2, 0, 0, 100, 40, 0.0, 1e9, "blur")]
        return p

    def test_video_filter_structure(self):
        f = render.video_filter(self._p(), "subs.ass")
        self.assertIn("drawbox=x=100:y=600:w=300:h=50:color=0x112233@1:t=fill:enable='between(t,0.9,3.1)'", f)  # +0,1 s mỗi phía: nới thời gian mặc định
        self.assertIn("boxblur", f)
        self.assertIn("999999", f)
        self.assertTrue(f.endswith("ass=subs.ass[vout]"))
        # nối chuỗi đúng: v1 -> blur -> v2 -> ass
        self.assertIn("[v1]split", f)
        self.assertIn("[v2]ass=", f)

    def test_no_covers(self):
        p = Project(video="x.mp4", width=640, height=360)
        self.assertEqual(render.video_filter(p, None), "[0:v]null[vout]")

    def test_clamp(self):
        c = Cover(1, 1270, 710, 500, 500)
        x, y, w, h = render.clamp_cover(c, 1280, 720)
        self.assertLessEqual(x + w, 1280)
        self.assertLessEqual(y + h, 720)

    def test_audio_modes(self):
        self.assertEqual(render.audio_filter(False, "duck"), "[1:a]anull[aout]")
        self.assertEqual(render.audio_filter(True, "none"), "[1:a]anull[aout]")
        self.assertIn("sidechaincompress", render.audio_filter(True, "duck"))
        self.assertIn("volume=0.15", render.audio_filter(True, "low"))
        m = render.audio_filter(True, "music")
        self.assertIn("[2:a]", m)           # nhạc ở input 2, giọng Việt ở input 1
        self.assertIn("[1:a]asplit", m)
        self.assertEqual(render.audio_filter(True, "music", has_voice=False), "[1:a]anull[aout]")


class ScriptTests(unittest.TestCase):
    def test_locked_segments_not_retranslated(self):
        segs = [Segment(1, 0, 2, zh="a", vi="của tôi", locked=True), Segment(2, 2, 4, zh="b")]
        translate.translate_segments(segs, chat=lambda p: '[{"id":1,"vi":"máy"},{"id":2,"vi":"máy2"}]', overwrite=True)
        self.assertEqual([s.vi for s in segs], ["của tôi", "máy2"])

    def test_apply_script(self):
        segs = [Segment(1, 0, 2, zh="a", vi="cũ 1", audio="x.mp3", tts_dur=1.0), Segment(2, 2, 4, zh="b", vi="cũ 2")]
        changed, added = script.apply_script(segs, "mới 1\n\nthêm 3\n\n", duration=10)
        self.assertEqual((changed, added), (1, 1))
        self.assertEqual([s.vi for s in segs], ["mới 1", "cũ 2", "thêm 3"])
        self.assertTrue(segs[0].locked and segs[2].locked and not segs[1].locked)
        self.assertEqual(segs[0].audio, "")
        self.assertGreaterEqual(segs[2].start, 4.0)
        self.assertEqual(segs[2].id, 3)

    def test_same_text_not_locked(self):
        segs = [Segment(1, 0, 2, vi="giữ")]
        self.assertEqual(script.apply_script(segs, "giữ"), (0, 0))
        self.assertFalse(segs[0].locked)

    def test_old_project_file_without_locked_loads(self):
        with tempfile.TemporaryDirectory() as d:
            v = Path(d) / "c.mp4"
            v.write_bytes(b"")
            p = Project(video=str(v))
            p.segments = [Segment(1, 0, 1, vi="a", locked=True)]
            p.save()
            self.assertTrue(Project.load(v).segments[0].locked)


class ProgressTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(progress.parse("frame=1 time=00:00:30.00 bitrate=1", 60.0), ("Dựng video", 0.5))
        self.assertIsNone(progress.parse("time=00:00:30.00", 0))
        self.assertEqual(progress.parse("Đã dịch 8/16 câu"), ("Đã dịch", 0.5))
        self.assertEqual(progress.parse("OCR 10/20 khung hình"), ("OCR", 0.5))
        self.assertEqual(progress.parse("Tách nhạc 40%"), ("Tách nhạc", 0.4))
        self.assertIsNone(progress.parse("không liên quan"))
        self.assertEqual(progress.parse("time=00:10:00.00", 60.0)[1], 1.0)  # chặn trên

    def test_stage_and_overall(self):
        self.assertEqual(progress.stage_of("[3/5] Tạo giọng đọc"), 3)
        self.assertIsNone(progress.stage_of("không"))
        self.assertAlmostEqual(progress.overall(3, 0.5), 0.5)
        self.assertEqual(progress.overall(5, 1.0), 1.0)
        self.assertTrue(progress.is_noise("x time=00:00:01.00 y"))


class QualityTests(unittest.TestCase):
    def _w(self, n, prob):
        return [{"start": i, "end": i + 0.3, "text": "字", "prob": prob, "kind": "speech"} for i in range(n)]

    def test_asr_warning_sparse_and_low_prob(self):
        sparse = {"duration": 60, "segments": [{"start": 0, "end": 50, "words": self._w(38, 0.9)}]}
        self.assertIn("gần như không có lời", asr.speech_quality(sparse)["warning"])
        shaky = {"duration": 60, "segments": [{"start": 0, "end": 50, "words": self._w(200, 0.3)}]}
        self.assertIn("kém tin cậy", asr.speech_quality(shaky)["warning"])
        good = {"duration": 60, "segments": [{"start": 0, "end": 50, "words": self._w(200, 0.9)}]}
        self.assertEqual(asr.speech_quality(good)["warning"], "")

    def test_check_vi(self):
        s = Segment(1, 0, 2, zh="你好", vi="Xin chào")
        self.assertEqual(translate.check_vi(s), [])
        self.assertIn("còn chữ Hán", translate.check_vi(Segment(1, 0, 2, zh="a", vi="Xin 你好")))
        self.assertIn("trống", translate.check_vi(Segment(1, 0, 2, zh="a", vi=" ")))
        self.assertTrue(translate.check_vi(Segment(1, 0, 1, zh="好", vi="rất " * 40)))

    def test_retry_on_bad_translation_and_shorten(self):
        segs = [Segment(1, 0, 2, zh="你好")]
        calls = []

        def chat(prompt):
            calls.append(prompt)
            return '[{"id":1,"vi":"Xin 你好"}]' if len(calls) == 1 else '[{"id":1,"vi":"Xin chào"}]'

        translate.translate_segments(segs, chat=chat)
        self.assertEqual(segs[0].vi, "Xin chào")
        over = [Segment(1, 0, 1, vi="một câu rất dài dòng cần được rút gọn lại cho vừa", overflow=1.0),
                Segment(2, 1, 2, vi="khóa", overflow=1.0, locked=True)]
        changed = translate.shorten_segments(over, chat=lambda p: '[{"id":1,"vi":"câu gọn"},{"id":2,"vi":"x"}]')
        self.assertEqual([s.id for s in changed], [1])
        self.assertEqual(over[0].vi, "câu gọn")
        self.assertEqual(over[1].vi, "khóa")  # câu tự viết không bị AI đụng tới

    def test_shorten_rejects_longer_or_cjk(self):
        s = [Segment(1, 0, 1, vi="ngắn", overflow=1.0)]
        self.assertEqual(translate.shorten_segments(s, chat=lambda p: '[{"id":1,"vi":"dài hơn nhiều so với bản cũ"}]'), [])
        s = [Segment(1, 0, 1, vi="câu dài hơn một chút", overflow=1.0)]
        self.assertEqual(translate.shorten_segments(s, chat=lambda p: '[{"id":1,"vi":"你好"}]'), [])

    def test_scene_helpers(self):
        self.assertEqual(scene.sample_times(10, 5), [1.0, 3.0, 5.0, 7.0, 9.0])
        self.assertEqual(scene.join_descriptions(["Mèo  nấu ăn.", "mèo nấu ăn", "", "Quả táo"]), "Mèo nấu ăn; Quả táo")


class EnvTests(unittest.TestCase):
    def test_partner_found_with_loose_names_and_no_manager_dir(self):
        from nztv import env

        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "nZ_System" / "sources"
            (src / "nz_visionai" / "nzvision").mkdir(parents=True)          # tên khác hoa/thường
            (src / "nz_visionai" / "nzvision" / "__init__.py").write_text("", encoding="utf-8")
            (src / "nZ_CaptionVideo" / "nzcap").mkdir(parents=True)
            (src / "nZ_TranslateVideo").mkdir()
            self.assertEqual(env._find_in(src, "vision_ai").name.lower(), "nz_visionai")
            self.assertEqual(env._find_in(src, "caption_video").name, "nZ_CaptionVideo")
            self.assertIsNone(env._find_in(src, "vi_tts"))
            (src / "VisionAI").mkdir()                       # xác rỗng không được nhận
            self.assertEqual(env._find_in(src, "vision_ai").name.lower(), "nz_visionai")
            empty = Path(d) / "empty"
            (empty / "nZ_VisionAI" / "nzvision").mkdir(parents=True)   # chỉ có xác (vd __pycache__), không có mã
            self.assertIsNone(env._find_in(empty, "vision_ai"))

    def test_prepare_vision_points_to_dir_with_model(self):
        from nztv import env

        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "nZ System"
            (root / "shared_code" / "nZ_VisionAI" / "nzvision").mkdir(parents=True)
            (root / "shared_code" / "nZ_VisionAI" / "nzvision" / "__init__.py").write_text("", encoding="utf-8")
            q = root / "shared" / "ai_models" / "qwen3-vl-4b"
            q.mkdir(parents=True)
            (q / "m.gguf").write_bytes(b"x")
            saved = {k: os.environ.get(k) for k in ("NZ_SYSTEM_ROOT", "NZ_AI_MODELS_DIR")}
            os.environ["NZ_SYSTEM_ROOT"] = str(root)
            os.environ.pop("NZ_AI_MODELS_DIR", None)
            try:
                env.prepare_vision()
                self.assertEqual(Path(os.environ["NZ_AI_MODELS_DIR"]), root / "shared" / "ai_models")
            finally:
                for k, v in saved.items():
                    os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def test_system_roots_priority_dedup_and_existing_only(self):
        from nztv import env

        saved = {k: os.environ.get(k) for k in ("NZ_MEDIA_ROOT", "NZ_SYSTEM_ROOT", "NZ_FALLBACK_ROOTS")}
        with tempfile.TemporaryDirectory() as d:
            media_root = Path(d) / "media_root"
            sys_root = Path(d) / "sys_root"
            fb_root = Path(d) / "fb_root"
            missing_root = Path(d) / "does_not_exist"
            media_root.mkdir()
            sys_root.mkdir()
            fb_root.mkdir()
            try:
                os.environ["NZ_MEDIA_ROOT"] = str(media_root)
                os.environ["NZ_SYSTEM_ROOT"] = str(sys_root)
                os.environ["NZ_FALLBACK_ROOTS"] = os.pathsep.join(
                    [str(missing_root), str(sys_root), str(fb_root), str(media_root)]
                )
                roots = env.system_roots()
                self.assertTrue(all(c.is_dir() for c in roots))
                self.assertEqual(len({str(c).lower() for c in roots}), len(roots))
                self.assertNotIn(missing_root.resolve(), roots)
                self.assertLess(roots.index(media_root.resolve()), roots.index(sys_root.resolve()))
                self.assertLess(roots.index(sys_root.resolve()), roots.index(fb_root.resolve()))

                os.environ["NZ_MEDIA_ROOT"] = str(missing_root)
                roots2 = env.system_roots()
                self.assertTrue(all(c.is_dir() for c in roots2))
                self.assertNotIn(missing_root.resolve(), roots2)
            finally:
                for k, v in saved.items():
                    os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def test_roots_detected_without_manager(self):
        from nztv import env

        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "nZ_System"
            (root / "shared_code" / "nZ_VisionAI" / "nzvision").mkdir(parents=True)   # đã dời sang shared_code
            (root / "shared_code" / "nZ_VisionAI" / "nzvision" / "__init__.py").write_text("", encoding="utf-8")
            old = os.environ.get("NZ_SYSTEM_ROOT")
            os.environ["NZ_SYSTEM_ROOT"] = str(root)
            try:
                self.assertEqual(env.partner_dir("vision_ai").name, "nZ_VisionAI")
            finally:
                if old is None:
                    os.environ.pop("NZ_SYSTEM_ROOT")
                else:
                    os.environ["NZ_SYSTEM_ROOT"] = old


class CustomVoiceTests(unittest.TestCase):
    def test_tts_data_dirs_includes_dirs_with_custom_voices_default_first(self):
        from nztv import env

        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "nZ System"
            vi = root / "sources" / "nZ_vi_tts"
            vi.mkdir(parents=True)
            real = root / "data" / "vi_tts" / "data"
            real.mkdir(parents=True)
            (real / "custom_voices.json").write_text("{}", encoding="utf-8")
            (root / "apps" / "vi_tts" / "data").mkdir(parents=True)   # có thư mục nhưng không có giọng: bỏ qua
            saved = os.environ.get("NZ_SYSTEM_ROOT")
            os.environ["NZ_SYSTEM_ROOT"] = str(root)
            try:
                dirs = env.tts_data_dirs(vi)
            finally:
                os.environ.pop("NZ_SYSTEM_ROOT") if saved is None else os.environ.__setitem__("NZ_SYSTEM_ROOT", saved)
            self.assertEqual(dirs[0], vi / "data")
            self.assertIn(real, dirs)
            self.assertNotIn(root / "apps" / "vi_tts" / "data", dirs)

    def test_blocked_junction_is_skipped_and_real_target_used(self):
        """WinError 448 (untrusted mount point) khi đi qua apps/vi_tts/data: bỏ đường đó, dùng thư mục thật."""
        from unittest import mock

        from nztv import env

        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "nZ System"
            vi = root / "apps" / "vi_tts"
            blocked = vi / "data"
            blocked.mkdir(parents=True)
            real = root / "data" / "vi_tts" / "data"
            real.mkdir(parents=True)
            (real / "custom_voices.json").write_text("{}", encoding="utf-8")
            real_is_dir = Path.is_dir

            def is_dir(self):
                if str(self).lower().startswith(str(blocked).lower()):
                    raise OSError(448, "The path cannot be traversed because it contains an untrusted mount point")
                return real_is_dir(self)

            saved = os.environ.get("NZ_SYSTEM_ROOT")
            os.environ["NZ_SYSTEM_ROOT"] = str(root)
            try:
                with mock.patch.object(Path, "is_dir", is_dir), \
                        mock.patch.object(env, "_junction_target", return_value=real):
                    dirs = env.tts_data_dirs(vi)
            finally:
                os.environ.pop("NZ_SYSTEM_ROOT") if saved is None else os.environ.__setitem__("NZ_SYSTEM_ROOT", saved)
            self.assertNotIn(blocked, dirs)          # không đụng vào đường bị chặn
            self.assertEqual(dirs, [real])

    def _run_worker(self, vi: Path, voice: str, dirs: list[Path]):
        import subprocess

        jobs = vi.parent / "jobs.json"
        out = vi.parent / "o.mp3"
        jobs.write_text(json.dumps([{"text": "xin chào", "out": str(out)}]), encoding="utf-8")
        worker = Path(__file__).resolve().parents[1] / "nztv" / "tts_worker.py"
        e = dict(os.environ, NZTV_TTS_DATA_DIRS=os.pathsep.join(map(str, dirs)), PYTHONUTF8="1")
        r = subprocess.run([sys.executable, str(worker), str(jobs), str(vi), voice, "goc", "1.0"],
                           capture_output=True, text=True, encoding="utf-8", env=e, cwd=str(vi))
        return r, out

    def _fake_engine(self, vi: Path):
        vi.mkdir(parents=True)
        (vi / "tts_engine.py").write_text(
            "import json\nfrom pathlib import Path\n_D = Path('.')\n"
            "def set_data_dir(d):\n    global _D\n    _D = Path(d)\n"
            "def list_all_voices():\n    f = _D / 'custom_voices.json'\n"
            "    c = json.loads(f.read_text(encoding='utf-8')) if f.is_file() else {}\n"
            "    return {**{'ngoc_huyen': {'builtin': True}}, **{k: {'builtin': False} for k in c}}\n"
            "def resolve_voice_id(v):\n    return v if v in list_all_voices() else None\n"
            "def synthesize_batch_mp3(texts, vid, tone='goc', speed=1.0):\n    return [(str(_D) + '|' + vid).encode() for _ in texts]\n",
            encoding="utf-8")

    def test_worker_finds_custom_voice_in_second_data_dir(self):
        with tempfile.TemporaryDirectory() as d:
            vi = Path(d) / "vi"
            self._fake_engine(vi)
            a, b = Path(d) / "a", Path(d) / "b"
            a.mkdir()
            b.mkdir()
            (b / "custom_voices.json").write_text('{"custom_xyz": {}}', encoding="utf-8")
            r, out = self._run_worker(vi, "custom_xyz", [a, b])
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn(str(b), out.read_text(encoding="utf-8"))   # đọc bằng dữ liệu của thư mục b

    def test_worker_missing_voice_gives_actionable_message(self):
        with tempfile.TemporaryDirectory() as d:
            vi = Path(d) / "vi"
            self._fake_engine(vi)
            a = Path(d) / "a"
            a.mkdir()
            (a / "custom_voices.json").write_text('{"custom_co": {}}', encoding="utf-8")
            r, _ = self._run_worker(vi, "custom_khong_co", [a])
            self.assertEqual(r.returncode, 2)
            self.assertIn("custom_khong_co", r.stdout)
            self.assertIn("custom_co", r.stdout)           # gợi ý giọng đang có
            self.assertIn("Tải danh sách giọng", r.stdout)


class BatchTests(unittest.TestCase):
    def test_batch_continues_after_error_and_stops_on_cancel(self):
        with tempfile.TemporaryDirectory() as d:
            vids = []
            for n in ("a", "bad", "c", "stop", "e"):
                v = Path(d) / f"{n}.mp4"
                v.write_bytes(b"")
                vids.append(str(v))
            seen = []

            def fake(video, settings=None, log=None):
                seen.append(Path(video).stem)
                if Path(video).stem == "bad":
                    raise RuntimeError("hỏng")
                if Path(video).stem == "stop":
                    raise proc.Cancelled()
                return video + ".out"

            real_run, real_load, real_save = pipeline.run_project, Project.load_or_create, Project.save
            pipeline.run_project = fake
            Project.load_or_create = classmethod(lambda cls, v: Project(video=str(v)))
            Project.save = lambda self: None
            try:
                res = pipeline.run_batch(vids, {"voice": "x"}, log=lambda m: None)
            finally:
                pipeline.run_project, Project.load_or_create, Project.save = real_run, real_load, real_save
            self.assertEqual([r[1] for r in res], ["ok", "lỗi", "ok", "dừng"])
            self.assertEqual(seen, ["a", "bad", "c", "stop"])   # dừng thì không chạy tiếp "e"

    def test_proc_cancel_flag(self):
        proc.reset()
        proc.check()
        proc.cancel()
        with self.assertRaises(proc.Cancelled):
            proc.check()
        proc.reset()

    def test_bilingual_srt(self):
        with tempfile.TemporaryDirectory() as d:
            v = Path(d) / "x.mp4"
            v.write_bytes(b"")
            p = Project(video=str(v))
            p.segments = [Segment(1, 0, 2, zh="你好", vi="Xin chào"), Segment(2, 2, 3, zh="无", vi="", skip=False)]
            p.save()
            out = pipeline.export_bilingual_srt(str(v))
            txt = out.read_text(encoding="utf-8")
            self.assertIn("Xin chào\n你好", txt)
            self.assertNotIn("无", txt)


class ProjectTests(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            v = Path(d) / "clip.mp4"
            v.write_bytes(b"")
            p = Project(video=str(v), duration=5, width=640, height=360)
            p.segments = [Segment(1, 0, 2, zh="你好", vi="Xin chào")]
            p.covers = [Cover(1, 1, 2, 3, 4)]
            p.save()
            q = Project.load(v)
            self.assertEqual(q.segments[0].vi, "Xin chào")
            self.assertEqual(q.covers[0].w, 3)
            self.assertEqual(q.dir.name, "clip.nztv")

    def test_copied_project_follows_new_video_path(self):
        import shutil

        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.mp4", Path(d) / "b.mp4"
            a.write_bytes(b"")
            b.write_bytes(b"")
            p = Project(video=str(a))
            p.segments = [Segment(1, 0, 1, vi="x")]
            p.save()
            shutil.copytree(Path(d) / "a.nztv", Path(d) / "b.nztv")
            q = Project.load(b)
            self.assertEqual(Path(q.video).name, "b.mp4")
            self.assertEqual(q.dir.name, "b.nztv")

    def test_load_missing(self):
        with self.assertRaises(FileNotFoundError):
            Project.load("không_có.mp4")


class OutputPathTests(unittest.TestCase):
    def test_output_path_is_always_a_valid_file_next_to_the_video(self):
        from nztv.render import resolve_output
        v = str(Path(tempfile.gettempdir()) / "a" / "clip.mp4")
        d = Path(v).parent
        self.assertEqual(resolve_output(v, ""), d / "clip_vi.mp4")
        self.assertEqual(resolve_output(v, "test"), d / "test.mp4")          # lỗi người dùng gặp: tên không đuôi
        self.assertEqual(resolve_output(v, "x.mov"), d / "x.mov")
        self.assertEqual(resolve_output(v, str(d / "o.mp4")), d / "o.mp4")
        self.assertEqual(resolve_output(v, str(tempfile.gettempdir())), Path(tempfile.gettempdir()) / "clip_vi.mp4")


class PunctuationFilterTests(unittest.TestCase):
    def test_asr_drops_punctuation_only_segments_and_words(self):
        data = {
            "duration": 20.0,
            "segments": [
                {"start": 0.0, "end": 1.0, "text": ",", "words": []},
                {"start": 1.0, "end": 2.0, "text": "...", "words": []},
                {
                    "start": 2.0,
                    "end": 12.0,
                    "text": "你好,世界",
                    "words": [
                        {"start": 2.0, "end": 3.0, "text": "你好", "kind": "speech"},
                        {"start": 5.0, "end": 6.0, "text": ",", "kind": "speech"},
                        {"start": 9.0, "end": 10.0, "text": "世界", "kind": "speech"},
                    ],
                },
            ],
        }
        segs = asr.segments_from_nzcap(data)
        self.assertEqual([s.zh for s in segs], ["你好", "世界"])

    def test_tts_skips_punctuation_and_guards_zero_byte_output(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as d:
            v = Path(d) / "clip.mp4"
            v.write_bytes(b"")
            p = Project(video=str(v), duration=5.0)
            p.segments = [
                Segment(1, 0.0, 1.0, zh=",", vi=","),
                Segment(2, 1.0, 2.0, zh="你好", vi="Xin chào"),
            ]
            p.save()

            def _fake_run(cmd, cwd, env_map, log=None, timeout_s=1800.0):
                idx = cmd.index("--jobs")
                jobs = __import__("json").loads(Path(cmd[idx + 1]).read_text(encoding="utf-8"))
                self.assertEqual([j["id"] for j in jobs], [2])
                Path(jobs[0]["out"]).write_bytes(b"")  # mô phỏng file rỗng 0 byte
                return {"ok": True}

            with mock.patch.object(tts, "_find_nzm_tts_runtime", return_value=(Path("py"), Path("tts_dml.py"))), \
                 mock.patch.object(tts, "_run_tts_dml", side_effect=_fake_run):
                n = tts.synthesize(p, voice="ngoc_huyen")
            self.assertEqual(n, 1)
            self.assertEqual(p.segments[1].audio, "")
            self.assertFalse((p.dir / "tts" / "seg_0002.mp3").exists())


if __name__ == "__main__":
    unittest.main()
