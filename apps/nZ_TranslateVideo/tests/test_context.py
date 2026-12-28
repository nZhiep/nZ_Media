"""Ngữ cảnh dịch: thuật ngữ chốt trước, câu gốc ngay sau lô, tóm tắt video dài."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nztv import translate  # noqa: E402
from nztv.project import Segment  # noqa: E402


def segs(zhs):
    return [Segment(i, i * 2.0, i * 2.0 + 1.5, zh=z) for i, z in enumerate(zhs, 1)]


class ContextTests(unittest.TestCase):
    def test_extract_terms_keeps_only_clean_entries_present_in_script(self):
        script = ["不能因为是恩人", "什么恩人", "我是探店博主", "探店博主来了"]
        chat = lambda p: json.dumps({"恩人": "ân nhân", "探店": "đi review quán", "不在": "vắng", "探店博主": "x探", "好": "tốt", "博主": "blogger"}, ensure_ascii=False)  # noqa: E731
        t = translate.extract_terms(script, chat)
        self.assertEqual(t, {"恩人": "ân nhân", "探店": "đi review quán", "博主": "blogger"})   # "好" không có trong lời thoại; từ chỉ gặp 1 lần bị loại
        self.assertEqual(translate.extract_terms(["恩人", "探店"], lambda p: '{"恩人": "ân nhân"}'), {}, "chỉ 1 lần: không ép")
        self.assertNotIn("不在", t)            # không có trong lời thoại
        self.assertNotIn("探店博主", t)        # bản Việt còn chữ Hán
        self.assertEqual(translate.extract_terms(script, lambda p: "xin lỗi"), {})
        self.assertEqual(translate.extract_terms(script, lambda p: (_ for _ in ()).throw(RuntimeError("x"))), {})

    def test_terms_reach_every_batch_as_soft_hints_and_user_glossary_stays_mandatory(self):
        prompts = []

        def chat(p):
            prompts.append(p)
            if "BẢNG THUẬT NGỮ" in p:
                return json.dumps({"恩人": "ân nhân", "平台": "nền tảng"}, ensure_ascii=False)
            ids = [int(x) for x in __import__("re").findall(r'"id": (\d+)', p.split("Đầu vào:")[-1])]
            return json.dumps([{"id": i, "vi": f"câu {i}"} for i in ids], ensure_ascii=False)

        ss = segs(["恩人", "恩人好", "平台", "平台呀", "你好", "再见", "谢谢"])
        out = {}
        translate.translate_segments(ss, chat, batch=2, polish=False, glossary={"平台": "sàn"}, terms_out=out)
        self.assertEqual(out, {"恩人": "ân nhân", "平台": "nền tảng"})
        tr = [p for p in prompts if "Đầu vào:" in p and '"zh"' in p]
        self.assertTrue(tr and all("恩人 → ân nhân" in p and "GỢI Ý" in p for p in tr), "mọi lô đều có gợi ý thuật ngữ")
        self.assertTrue(all("平台 = sàn" in p and "平台 → nền tảng" not in p for p in tr), "glossary người dùng bắt buộc và đè lên gợi ý")

    def test_each_batch_sees_next_source_lines_but_last_batch_has_none(self):
        prompts = []

        def chat(p):
            prompts.append(p)
            ids = [int(x) for x in __import__("re").findall(r'"id": (\d+)', p.split("Đầu vào:")[-1])]
            return json.dumps([{"id": i, "vi": f"v{i}"} for i in ids], ensure_ascii=False) if ids else "x"

        ss = segs(["一一", "二二", "三三", "四四", "五五"])
        translate.translate_segments(ss, chat, batch=2, polish=False, terms={})
        tr = [p for p in prompts if "Đầu vào:" in p and '"zh"' in p]
        self.assertIn("三三 | 四四", tr[0].split("NGAY SAU lô này")[1].split("\n")[0])
        self.assertNotIn("NGAY SAU lô này", tr[-1])

    def test_long_video_gets_a_summary_instead_of_dropping_context(self):
        prompts = []

        def chat(p):
            prompts.append(p)
            if p.startswith("Tóm tắt"):
                return "Khách đặt phòng khách sạn và đòi nhiều thứ."
            ids = [int(x) for x in __import__("re").findall(r'"id": (\d+)', p.split("Đầu vào:")[-1])]
            return json.dumps([{"id": i, "vi": f"v{i}"} for i in ids], ensure_ascii=False) if ids else "[]"

        ss = segs(["很长的一句话" * 60 for _ in range(6)])
        translate.translate_segments(ss, chat, batch=3, polish=False, terms={})
        tr = [p for p in prompts if "Đầu vào:" in p and '"zh"' in p]
        self.assertTrue(tr and all("Khách đặt phòng khách sạn" in p for p in tr))
        self.assertTrue(all("Toàn bộ lời thoại của video" not in p for p in tr), "không nhét nguyên văn quá dài")


if __name__ == "__main__":
    unittest.main()
