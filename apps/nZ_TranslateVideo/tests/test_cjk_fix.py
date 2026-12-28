"""Câu Việt còn lẫn chữ Hán phải được dịch nốt, không để giọng đọc ra vô nghĩa."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nztv import translate  # noqa: E402
from nztv.project import Segment  # noqa: E402


def seg(i, zh, vi, **k):
    return Segment(i, i * 2.0, i * 2.0 + 1.5, zh=zh, vi=vi, audio="a.wav", **k)


class FixTests(unittest.TestCase):
    def test_rewrite_pass_fixes_sentences_and_leaves_clean_ones_untouched(self):
        segs = [seg(1, "被子要羽绒被", "Chăn羽绒!"), seg(2, "好", "Được")]
        prompts = []

        def chat(p):
            prompts.append(p)
            return json.dumps([{"id": 1, "vi": "Chăn phải là chăn lông vũ!"}], ensure_ascii=False)

        fixed, stripped = translate.fix_leftover_cjk(segs, chat)
        self.assertEqual((fixed, stripped), (1, 0))
        self.assertEqual(segs[0].vi, "Chăn phải là chăn lông vũ!")
        self.assertEqual(segs[0].audio, "", "phải tạo lại giọng")
        self.assertEqual((segs[1].vi, segs[1].audio), ("Được", "a.wav"))
        self.assertEqual(len(prompts), 1)
        self.assertIn("羽绒", prompts[0])

    def test_falls_back_to_word_translation_then_to_stripping(self):
        calls = []

        def chat(p):
            calls.append(p)
            if "Dịch từng từ" in p:
                return json.dumps({"恩人": "ân nhân"}, ensure_ascii=False)
            return "[]"                                  # AI không viết lại được câu

        segs = [seg(1, "不能因为是恩人", "Không vì là恩人"), seg(2, "我是探店博主", "Mình là người探店")]
        fixed, stripped = translate.fix_leftover_cjk(segs, chat)
        self.assertEqual(segs[0].vi, "Không vì là ân nhân")
        self.assertNotRegex(segs[1].vi, r"[\u4e00-\u9fff]")           # không dịch được → bỏ chữ Hán, không đọc bậy
        self.assertEqual((fixed, stripped), (1, 1))

    def test_locked_skipped_and_clean_segments_never_call_the_ai(self):
        def chat(p):
            raise AssertionError("không được gọi AI")

        segs = [seg(1, "a", "Tốt"), seg(2, "b", "x恩", locked=True), seg(3, "c", "y恩", skip=True)]
        self.assertEqual(translate.fix_leftover_cjk(segs, chat), (0, 0))
        self.assertEqual(segs[1].vi, "x恩")

    def test_translate_segments_repairs_leftover_after_all_passes(self):
        def chat(p):
            if "con_han" in p:
                return json.dumps([{"id": 1, "vi": "Lông vũ nhé"}], ensure_ascii=False)
            if "Chỉ trả về" in p and '"zh"' in p:
                return json.dumps([{"id": 1, "vi": "Lông 羽绒 nhé"}], ensure_ascii=False)
            return "[]"

        segs = [seg(1, "羽绒", "")]
        segs[0].audio = ""
        translate.translate_segments(segs, chat, polish=False)
        self.assertEqual(segs[0].vi, "Lông vũ nhé")


if __name__ == "__main__":
    unittest.main()
