"""Không để giọng đọc lặp cùng một câu 2–3 lần."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nztv import covers, pipeline  # noqa: E402
from nztv.project import Project, Segment  # noqa: E402


class SourceTests(unittest.TestCase):
    def test_same_subtitle_split_by_a_missed_frame_becomes_one_sentence(self):
        items = [{"start": 38.7, "end": 38.9, "text": "从静静工资里扣"}, {"start": 39.1, "end": 39.5, "text": "从静静工资里扣"}]
        out = covers.merge_repeats(items)
        self.assertEqual(out, [{"start": 38.7, "end": 39.5, "text": "从静静工资里扣"}])

    def test_noisy_variants_merge_but_different_sentences_and_far_gaps_do_not(self):
        a = {"start": 87.7, "end": 87.9, "text": "我尽量给您安排消春类让泻类"}
        b = {"start": 87.9, "end": 88.1, "text": "我尽量给您安排如库网络"}
        c = {"start": 88.1, "end": 88.7, "text": "我尽量给您安排消毒类胃止泻类"}
        self.assertEqual(len(covers.merge_repeats([a, b, c])), 1)
        self.assertEqual(len(covers.merge_repeats([{"start": 0, "end": 1, "text": "你好吗朋友"}, {"start": 1.1, "end": 2, "text": "今天天气很好"}])), 2)
        self.assertEqual(len(covers.merge_repeats([{"start": 0, "end": 1, "text": "谢谢您先生"}, {"start": 5, "end": 6, "text": "谢谢您先生"}])), 2)
        self.assertEqual(len(covers.merge_repeats([{"start": 0, "end": 1, "text": "不要尾房"}, {"start": 1.1, "end": 2, "text": "不要临街"}])), 2,
                         "hai câu ngắn khác nhau không được gộp")


class SpeakTests(unittest.TestCase):
    def _p(self, segs):
        p = Project(video="x.mp4", duration=30.0)
        p.segments = [Segment(i, a, b, zh=z, vi=v, audio="a.wav", tts_dur=1.0) for i, (a, b, z, v) in enumerate(segs, 1)]
        return p

    def test_adjacent_identical_vietnamese_lines_merge_and_need_new_audio(self):
        p = self._p([(87.7, 87.9, "我尽量安排", "Tôi sắp xếp"), (87.9, 88.1, "我尽量给您安排", "Tôi sắp xếp."),
                     (88.1, 88.7, "我尽量给您安排消毒", "Tôi sắp xếp"), (90.0, 91.0, "好", "Được")])
        self.assertEqual(pipeline.merge_repeated_lines(p), 2)
        self.assertEqual([(s.id, s.start, s.end, s.vi) for s in p.segments], [(1, 87.7, 88.7, "Tôi sắp xếp"), (2, 90.0, 91.0, "Được")])
        self.assertEqual(p.segments[0].audio, "")
        self.assertEqual(p.segments[0].zh, "我尽量给您安排消毒")

    def test_distant_locked_or_skipped_lines_are_left_alone(self):
        p = self._p([(0, 1, "好", "Được"), (3, 4, "好", "Được")])
        self.assertEqual(pipeline.merge_repeated_lines(p), 0)
        p = self._p([(0, 1, "好", "Được"), (1.1, 2, "好", "Được")])
        p.segments[1].locked = True
        self.assertEqual(pipeline.merge_repeated_lines(p), 0)
        self.assertEqual(len(p.segments), 2)


class StrayTextTests(unittest.TestCase):
    def test_off_center_ticker_boxes_are_dropped_from_the_subtitle_line(self):
        W = 1080
        sub = {"x": 239, "y": 1318, "w": 598, "h": 90, "text": "这样的客人多来点", "score": 1.0}
        ticker = {"x": 941, "y": 1338, "w": 138, "h": 79, "text": "小伤消", "score": 0.99}
        edge = {"x": 0, "y": 1364, "w": 182, "h": 83, "text": "公用品", "score": 0.99}
        self.assertEqual(covers.subtitle_text([ticker, sub, edge], W), "这样的客人多来点")
        self.assertEqual(covers.subtitle_text([ticker, sub], 0), "这样的客人多来点小伤消", "không biết bề rộng thì giữ nguyên")

    def test_centered_two_box_line_and_two_lines_are_kept(self):
        W = 1080
        a = {"x": 100, "y": 1300, "w": 400, "h": 80, "text": "你好", "score": 1}
        b = {"x": 560, "y": 1300, "w": 420, "h": 80, "text": "朋友们", "score": 1}
        c = {"x": 300, "y": 1400, "w": 480, "h": 80, "text": "今天好", "score": 1}
        self.assertEqual(covers.subtitle_text([b, a, c], W), "你好朋友们今天好")

    def test_sentence_that_grows_or_is_cut_merges_into_the_longer_one(self):
        items = [{"start": 79.5, "end": 79.9, "text": "不要靠近电梯"}, {"start": 79.9, "end": 80.5, "text": "不要靠近电梯办公日用品"}]
        out = covers.merge_repeats(items)
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["start"], out[0]["end"]), (79.5, 80.5))

    def test_vietnamese_line_contained_in_the_next_one_merges(self):
        p = Project(video="x.mp4", duration=30.0)
        p.segments = [Segment(1, 79.5, 79.9, zh="a", vi="Không gần thang máy"), Segment(2, 79.9, 80.5, zh="b", vi="Không gần thang máy nha"),
                      Segment(3, 80.5, 81.0, zh="c", vi="Phải thế!"), Segment(4, 81.0, 81.5, zh="d", vi="Bắt buộc.")]
        self.assertEqual(pipeline.merge_repeated_lines(p), 1)
        self.assertEqual([s.vi for s in p.segments], ["Không gần thang máy nha", "Phải thế!", "Bắt buộc."])


if __name__ == "__main__":
    unittest.main()
