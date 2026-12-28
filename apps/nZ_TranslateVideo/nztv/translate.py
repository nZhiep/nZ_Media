"""Dịch Trung → Việt bằng Qwen3-VL local (nZ_VisionAI), theo lô có nối mạch, khóa xưng hô và chuốt văn nói."""
from __future__ import annotations

import json
import re
import sys
from typing import Callable, Optional

from . import env, proc
from .project import Segment

Log = Optional[Callable[[str], None]]
CHARS_PER_SEC = 14  # tốc độ đọc tiếng Việt ước lượng (ký tự/giây) ở tốc độ giọng bình thường

DEFAULT_STYLE = "casual"
STYLES: list[tuple[str, str]] = [
    ("casual", "Đời thường / Douyin (tự nhiên, dễ nghe)"),
    ("funny", "Hài hước / Bắt trend (dí dỏm, trẻ trung)"),
    ("story", "Kể chuyện / Review (mạch lạc, cuốn hút)"),
    ("formal", "Nghiêm túc / Tin tức (gọn gàng, chuẩn mực)"),
]

_STYLE_GUIDES: dict[str, str] = {
    "casual": (
        "Phong cách: VĂN NÓI ĐỜI THƯỜNG của người Việt (như clip Douyin/TikTok lồng tiếng). "
        "Được phép đảo trật tự câu, bỏ bớt từ thừa, thêm trợ từ tự nhiên (nhé, nha, đấy, chứ, hả, ủa, trời ơi...) khi hợp ngữ cảnh. "
        "Tự quy đổi đơn vị cho dễ nghe (1 斤 = nửa ký → 80斤 = 40 ký; 块钱 = tệ).\n"
        "Ví dụ chuyển từ dịch máy (TRÁNH) sang văn nói tự nhiên (NÊN):\n"
        "- 你现在所有信息都泄漏了 → TRÁNH: 'Tất cả thông tin của bạn hiện tại đều bị rò rỉ' | NÊN: 'Thông tin của bạn lộ hết rồi!'\n"
        "- 我还是有点脑子的 → TRÁNH: 'Tôi vẫn có một chút đầu óc' | NÊN: 'Tôi cũng đâu có ngốc đến thế.'\n"
        "- 我说80斤是什么东西？ → TRÁNH: 'Tôi nói 80 cân là cái gì?' | NÊN: 'Ủa, 40 ký là cái quái gì vậy?'\n"
        "- 我以为我朋友逗我玩呢 → TRÁNH: 'Tôi tưởng bạn tôi chọc tôi chơi chứ' | NÊN: 'Tôi cứ tưởng bạn mình đùa thôi.'"
    ),
    "funny": (
        "Phong cách: HÀI HƯỚC, DÍ DỎM, TRẺ TRUNG kiểu video giải trí mạng xã hội (tự nhiên, có nhấn nhá, không thô tục). "
        "Tự quy đổi đơn vị (1 斤 = nửa ký, 块钱 = tệ).\n"
        "Ví dụ chuyển từ dịch máy (TRÁNH) sang văn nói dí dỏm (NÊN):\n"
        "- 这谁顶得住啊 → TRÁNH: 'Cái này ai chịu nổi chứ' | NÊN: 'Kiểu này ai mà chịu thấu!'\n"
        "- 我直接懵了 → TRÁNH: 'Tôi trực tiếp ngơ ngác rồi' | NÊN: 'Nghe xong đứng hình luôn.'\n"
        "- 你可真行啊 → TRÁNH: 'Bạn thật sự giỏi đấy' | NÊN: 'Bái phục bạn luôn rồi đấy!'"
    ),
    "story": (
        "Phong cách: KỂ CHUYỆN / REVIEW mạch lạc, cuốn hút, câu trên nối câu dưới mượt tai như người Việt đang kể chuyện. "
        "Tự quy đổi đơn vị (1 斤 = nửa ký, 块钱 = tệ).\n"
        "Ví dụ chuyển từ dịch máy (TRÁNH) sang giọng kể chuyện (NÊN):\n"
        "- 万万没想到接下来发生的事 → TRÁNH: 'Vạn vạn không ngờ sự việc tiếp theo phát sinh' | NÊN: 'Ai ngờ chuyện xảy ra sau đó còn sốc hơn.'\n"
        "- 从那以后他就彻底变了 → TRÁNH: 'Từ sau đó anh ta liền triệt để thay đổi' | NÊN: 'Từ hôm đó, anh ta thay đổi hẳn.'"
    ),
    "formal": (
        "Phong cách: NGHIÊM TÚC, RÕ RÀNG, LỊCH SỰ kiểu biên tập viên tin tức/cảnh báo (không tiếng lóng, vẫn nói trôi chảy không dịch từng chữ).\n"
        "Ví dụ chuyển từ dịch máy (TRÁNH) sang văn phong chuẩn mực (NÊN):\n"
        "- 请大家提高警惕 → TRÁNH: 'Xin mọi người nâng cao cảnh giác' | NÊN: 'Mọi người hãy hết sức cảnh giác.'\n"
        "- 不要轻信网络上的陌生人 → TRÁNH: 'Đừng nhẹ tin người lạ trên mạng lưới' | NÊN: 'Đừng dễ tin người lạ trên mạng.'"
    ),
}

_ANTI_WBW_RULES = (
    "QUY TẮC CHỐNG DỊCH TỪNG CHỮ (WBW):\n"
    "- Dịch theo Ý và CẢM XÚC, KHÔNG giữ nguyên trật tự từ tiếng Trung.\n"
    "- Tránh các từ dịch máy cứng nhắc: 'hiện tại', 'tiến hành', 'một cái', 'đều đã', 'cảm thấy rất', 'có một chút', 'trực tiếp', 'triệt để'.\n"
    "- Giữ NHẤT QUÁN đại từ xưng hô xuyên suốt các câu.\n"
    "- Mỗi câu phải NGẮN GỌN, không vượt số ký tự tối đa 'max' (để đọc kịp khung thời gian). Không giải thích, không thêm câu."
)


def style_guide(style: str) -> str:
    return _STYLE_GUIDES.get(style, _STYLE_GUIDES[DEFAULT_STYLE])


def char_budget(slot: float, extra: float = 0.0) -> int:
    return max(8, int((slot + extra) * CHARS_PER_SEC))


def build_guide_prompt(script: list[str], context: str = "", style: str = DEFAULT_STYLE) -> str:
    """Tạo prompt đọc lướt kịch bản để chốt nhanh xưng hô và tông giọng toàn video."""
    ctx = f"Bối cảnh: {context.strip()}\n" if context.strip() else ""
    st_label = dict(STYLES).get(style, style)
    return (
        "Đọc lướt toàn bộ lời thoại tiếng Trung của một video dưới đây rồi tóm tắt ngắn trong 2-3 dòng tiếng Việt:\n"
        "1. Ai đang nói chuyện với ai, nên dùng cặp xưng hô cố định nào (ví dụ: tôi/bạn, em/anh, cô ấy/anh công an...).\n"
        "2. Giọng điệu chung phù hợp với phong cách: " + st_label + ".\n"
        "Chỉ trả lời ngắn gọn tối đa 60 từ, KHÔNG dịch từng câu.\n"
        f"{ctx}Lời thoại:\n" + " | ".join(script)
    )


def plan_guide(script: list[str], chat: Callable[[str], str], context: str = "", style: str = DEFAULT_STYLE) -> str:
    """Gọi 1 lượt phân tích xưng hô/tông giọng cho cả video; lỗi thì bỏ qua nhẹ nhàng."""
    if not script:
        return ""
    proc.check()
    try:
        raw = chat(build_guide_prompt(script, context, style)).strip()
    except proc.Cancelled:
        raise
    except Exception:
        return ""
    # Nếu chat mock (trong test) trả về JSON mảng thay vì ghi chú -> bỏ qua
    if not raw or raw.startswith("[") or raw.startswith("{"):
        return ""
    return raw[:400]


def build_prompt(items: list[dict], glossary: dict[str, str] | None = None, context: str = "",
                 script: list[str] | None = None, ocr_noise: bool = False, style: str = DEFAULT_STYLE,
                 prev_vi: list[tuple[int, str]] | None = None, guide: str = "", next_zh: list[str] | None = None,
                 summary: str = "", hints: dict[str, str] | None = None) -> str:
    """context: mô tả thể loại/bối cảnh; script: toàn bộ câu gốc; prev_vi: vài câu Việt vừa dịch trước đó để nối mạch;
    next_zh: vài câu gốc NGAY SAU lô này (chỉ để hiểu nghĩa câu cuối lô, không dịch); summary: tóm tắt mạch video dài."""
    ctx = ""
    if context.strip():
        ctx += f"Bối cảnh video: {context.strip()}\n"
    if guide.strip():
        ctx += f"Quy ước xưng hô & giọng điệu toàn video:\n{guide.strip()}\n"
    if script:
        ctx += "Toàn bộ lời thoại của video theo thứ tự (chỉ để hiểu mạch chuyện, KHÔNG dịch phần này):\n" + " | ".join(script) + "\n"
    if hints:
        ctx += ("Thuật ngữ GỢI Ý để dịch thống nhất (do máy đoán nên CÓ THỂ SAI: chỉ dùng khi hợp ngữ cảnh câu, "
                "sai nghĩa thì bỏ qua và dịch đúng nghĩa):\n" + "\n".join(f"- {k} → {v}" for k, v in hints.items()) + "\n")
    if summary.strip():
        ctx += "Tóm tắt mạch chuyện của cả video (chỉ để hiểu ngữ cảnh):\n" + summary.strip() + "\n"
    if next_zh:
        ctx += "Các câu gốc NGAY SAU lô này (chỉ để hiểu nghĩa câu cuối lô, KHÔNG dịch): " + " | ".join(next_zh) + "\n"
    if prev_vi:
        ctx += ("Các câu tiếng Việt VỪA DỊCH ngay trước lô này (giữ đúng mạch và xưng hô, KHÔNG lặp lại trong kết quả):\n"
                + "\n".join(f"- #{sid}: {txt}" for sid, txt in prev_vi) + "\n")
    if ocr_noise:
        ctx += ("Lưu ý: chữ Trung được đọc bằng OCR nên có thể sai vài chữ giống nhau (ví dụ 千/干); "
                "hãy suy ra từ đúng theo ngữ cảnh.\n")
    gl = ""
    if glossary:
        gl = "Bảng thuật ngữ BẮT BUỘC dùng:\n" + "\n".join(f"- {k} = {v}" for k, v in glossary.items()) + "\n"
    return (
        "Bạn là biên dịch viên lồng tiếng phim tiếng Việt chuyên nghiệp. "
        "Các câu dưới đây là những câu liền nhau của MỘT video.\n"
        f"{style_guide(style)}\n"
        f"{_ANTI_WBW_RULES}\n"
        f"{ctx}{gl}"
        "Chỉ trả về DUY NHẤT một mảng JSON hợp lệ dạng [{\"id\": 1, \"vi\": \"...\"}, ...] đủ mọi id.\n"
        "Đầu vào:\n" + json.dumps(items, ensure_ascii=False)
    )


def build_polish_prompt(items: list[dict], style: str = DEFAULT_STYLE, context: str = "", guide: str = "") -> str:
    """Prompt lượt 2: biên tập/chuốt lại bản dịch tiếng Việt cho mượt tai, hết cảm giác dịch máy."""
    ctx = ""
    if context.strip():
        ctx += f"Bối cảnh video: {context.strip()}\n"
    if guide.strip():
        ctx += f"Quy ước xưng hô & giọng điệu:\n{guide.strip()}\n"
    return (
        "Bạn là biên tập viên lời thoại lồng tiếng Việt. "
        "Hãy đọc các câu đã dịch dưới đây và CHUỐT lại phần 'vi' cho thật tự nhiên như người Việt nói chuyện ngoài đời:\n"
        "- Xóa bỏ cảm giác dịch máy / dịch từng chữ từ tiếng Trung ('zh'), đổi sang cách nói mượt tai.\n"
        "- Giữ đúng ý câu gốc 'zh', giữ nhất quán xưng hô giữa các câu liền nhau.\n"
        "- Không vượt quá số ký tự 'max'. Câu nào đã tự nhiên rồi thì giữ nguyên.\n"
        f"{style_guide(style)}\n"
        f"{ctx}"
        "Chỉ trả về DUY NHẤT một mảng JSON hợp lệ dạng [{\"id\": 1, \"vi\": \"...\"}, ...] đủ mọi id. Không giải thích.\n"
        "Đầu vào:\n" + json.dumps(items, ensure_ascii=False)
    )


def parse_response(text: str) -> dict[int, str]:
    """Rút mảng JSON [{id, vi}] từ câu trả lời của model (chịu được ```json và chữ thừa). Hàm thuần."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S).strip()
    m = re.search(r"\[.*\]", t, flags=re.S)
    if not m:
        return {}
    try:
        arr = json.loads(m.group(0))
    except ValueError:
        return {}
    out: dict[int, str] = {}
    for it in arr if isinstance(arr, list) else []:
        if isinstance(it, dict) and "id" in it and isinstance(it.get("vi"), str):
            try:
                out[int(it["id"])] = it["vi"].strip()
            except (TypeError, ValueError):
                continue
    return out


_CJK = re.compile(r"[\u4e00-\u9fff]")


def check_vi(s: Segment) -> list[str]:
    """Kiểm tra nhanh bản dịch một câu: trả danh sách vấn đề (rỗng = ổn). Hàm thuần."""
    issues = []
    vi = s.vi.strip()
    if not vi:
        issues.append("trống")
        return issues
    if _CJK.search(vi):
        issues.append("còn chữ Hán")
    if len(vi) > char_budget(s.slot) * 1.6:
        issues.append("quá dài so với khung thời gian")
    if s.zh and len(vi) > max(12, len(s.zh) * 6):
        issues.append("dài bất thường so với câu gốc")
    return issues


_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")


def fix_prompt(items: list[dict], context: str = "") -> str:
    """Yêu cầu dịch lại những câu Việt còn sót chữ Hán (tên riêng/từ khó bị bỏ nguyên)."""
    ctx = f"Bối cảnh video: {context.strip()}\n" if context.strip() else ""
    return (
        "Bạn là biên dịch viên lồng tiếng tiếng Việt. Mỗi câu dưới đây có bản dịch tiếng Việt vẫn còn CHỮ HÁN chưa dịch "
        "(ở trường \"con_han\"), nên khi đọc thành tiếng sẽ vô nghĩa.\n"
        "Hãy viết lại TOÀN BỘ câu bằng tiếng Việt THUẦN, tuyệt đối KHÔNG còn chữ Hán/Trung nào:\n"
        "- Từ thường: dịch nghĩa tự nhiên (vd 羽绒被 → chăn lông vũ, 恩人 → ân nhân, 探店 → đi review quán).\n"
        "- Tên người/địa danh/thương hiệu: phiên âm Hán-Việt (vd 张伟 → Trương Vỹ) hoặc phiên âm quen dùng.\n"
        "- Giữ nguyên nghĩa, giọng điệu và độ dài ngắn gọn của bản hiện tại.\n"
        f"{ctx}"
        "Chỉ trả về DUY NHẤT một mảng JSON dạng [{\"id\": 1, \"vi\": \"...\"}, ...] đủ mọi id.\n"
        "Đầu vào:\n" + json.dumps(items, ensure_ascii=False)
    )


def words_prompt(words: list[str], context: str = "") -> str:
    ctx = f"Bối cảnh video: {context.strip()}\n" if context.strip() else ""
    return (
        "Dịch từng từ/cụm tiếng Trung sau sang tiếng Việt ngắn gọn (từ thường: dịch nghĩa; tên riêng: phiên âm Hán-Việt). "
        "Kết quả KHÔNG chứa chữ Hán.\n" + ctx +
        "Chỉ trả về DUY NHẤT một đối tượng JSON {\"từ gốc\": \"bản Việt\", ...}.\nĐầu vào:\n" + json.dumps(words, ensure_ascii=False)
    )


def fix_leftover_cjk(segments: list[Segment], chat: Callable[[str], str] | None = None, context: str = "",
                     log: Log = None) -> tuple[int, int]:
    """Sửa các câu Việt còn lẫn chữ Hán (không dịch được / tên riêng) để giọng đọc không đọc ra vô nghĩa. Ba bước:
    (1) nhờ AI viết lại cả câu tiếng Việt thuần (tối đa 2 lần, nói rõ chữ nào còn sót); (2) nhờ AI dịch riêng các cụm còn sót rồi thay vào;
    (3) cùng lắm xóa chữ Hán còn lại (và báo), vì đọc chữ Hán bằng giọng Việt chỉ ra tiếng lạ. Trả (số câu đã sửa, số câu phải xóa chữ).
    Không đụng câu khóa/bỏ qua. Không có câu lỗi thì không gọi AI."""
    bad = [s for s in segments if not s.skip and not s.locked and _CJK.search(s.vi or "")]
    if not bad:
        return 0, 0
    chat = chat or default_chat()
    for attempt in range(2):
        todo = [s for s in bad if _CJK.search(s.vi)]
        if not todo:
            break
        items = [{"id": s.id, "zh": s.zh, "vi_hien_tai": s.vi, "con_han": _CJK_RUN.findall(s.vi), "max": char_budget(s.slot, 1.0)} for s in todo]
        try:
            got = parse_response(chat(fix_prompt(items, context)))
        except proc.Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            if log:
                log(f"! Không nhờ AI sửa được chữ Hán còn sót: {e}")
            break
        for s in todo:
            v = got.get(s.id, "")
            if v and not _CJK.search(v):
                s.vi, s.audio = v, ""
    left = [s for s in bad if _CJK.search(s.vi)]
    if left:
        words = sorted({w for s in left for w in _CJK_RUN.findall(s.vi)})
        mapping: dict[str, str] = {}
        try:
            r = chat(words_prompt(words, context))
            m = re.search(r"\{.*\}", r, flags=re.S)
            mapping = json.loads(m.group(0)) if m else {}
        except proc.Cancelled:
            raise
        except Exception:  # noqa: BLE001
            mapping = {}
        def sub(mo):
            v = mapping.get(mo.group(0))
            return f" {v.strip()} " if isinstance(v, str) and v.strip() and not _CJK.search(v) else mo.group(0)

        for s in left:
            s.vi = re.sub(r"\s+([,.!?;:])", r"\1", re.sub(r"\s{2,}", " ", _CJK_RUN.sub(sub, s.vi))).strip()
            s.audio = ""
    stripped = 0
    for s in bad:
        if _CJK.search(s.vi):
            s.vi = re.sub(r"\s{2,}", " ", _CJK.sub("", s.vi)).strip(" ,.;")
            s.audio = ""
            stripped += 1
            if log:
                log(f"⚠ Câu #{s.id}: không dịch được hết chữ Hán, đã bỏ phần đó — nên sửa tay: {s.vi}")
    return len(bad) - stripped, stripped


TERMS_MAX = 40


def terms_prompt(script: list[str], context: str = "") -> str:
    ctx = f"Bối cảnh video: {context.strip()}\n" if context.strip() else ""
    return (
        "Nhiệm vụ: lập BẢNG THUẬT NGỮ cho video có lời thoại tiếng Trung bên dưới. KHÔNG dịch câu. Chỉ liệt kê TỪ/CỤM NGẮN "
        "(2–6 chữ Hán) thuộc một trong hai loại:\n"
        "(a) tên riêng: tên người, địa danh, thương hiệu, nền tảng, biệt danh;\n"
        "(b) từ khó dễ dịch sai: tiếng lóng, từ chuyên ngành, từ ghép đặc biệt, từ nhiều nghĩa tùy ngữ cảnh.\n"
        "Mỗi mục: từ Trung → bản Việt ngắn gọn, tự nhiên, ĐÚNG ngữ cảnh video này; tên riêng thì phiên âm Hán-Việt. "
        "Bản Việt không chứa chữ Hán. Bỏ qua từ thông dụng (你, 我, 好, 谢谢…) và chữ nhiễu do OCR (chuỗi vô nghĩa lặp đi lặp lại).\n"
        "Ví dụ đúng định dạng: {\"恩人\": \"ân nhân\", \"探店\": \"đi review quán\", \"阿sir\": \"anh cảnh sát\"}\n"
        f"{ctx}Chỉ trả về DUY NHẤT một đối tượng JSON như ví dụ, tối đa {TERMS_MAX} mục, mỗi KHÓA tối đa 6 chữ.\n"
        "Lời thoại:\n" + " | ".join(script)
    )


def extract_terms(script: list[str], chat: Callable[[str], str], context: str = "", min_count: int = 2) -> dict[str, str]:
    """Một lượt đọc cả video để chốt trước bản dịch cho tên riêng/từ khó, dùng làm thuật ngữ BẮT BUỘC cho mọi lô dịch
    (cùng một từ luôn dịch giống nhau và đúng ngữ cảnh). Lỗi/trả lời lạ thì trả {}. Chỉ giữ mục có từ gốc là chữ Hán, bản Việt sạch và từ gốc xuất hiện ở ≥ `min_count` câu (từ chỉ xuất hiện một lần thì không cần ép thống nhất, còn dễ ép sai)."""
    if not script:
        return {}
    proc.check()
    try:
        raw = chat(terms_prompt(script, context))
    except proc.Cancelled:
        raise
    except Exception:  # noqa: BLE001
        return {}
    m = re.search(r"\{.*\}", raw or "", flags=re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}
    out: dict[str, str] = {}
    for k, v in (data.items() if isinstance(data, dict) else []):
        k, v = str(k).strip(), str(v).strip()
        if k and v and _CJK.search(k) and not _CJK.search(v) and len(k) <= 8 and len(v) <= 40 and sum(k in z for z in script) >= min_count:
            out[k] = v
        if len(out) >= TERMS_MAX:
            break
    return out


def summarize_script(script: list[str], chat: Callable[[str], str], context: str = "") -> str:
    """Video dài quá giới hạn thì đưa bản TÓM TẮT mạch chuyện làm ngữ cảnh (thay vì bỏ hẳn ngữ cảnh toàn video)."""
    proc.check()
    ctx = f"Bối cảnh: {context.strip()}\n" if context.strip() else ""
    try:
        raw = chat("Tóm tắt mạch chuyện của video dưới đây bằng tiếng Việt trong tối đa 120 từ: ai nói với ai, đang xảy ra chuyện gì, "
                   "các nhân vật/đối tượng chính. KHÔNG dịch từng câu, chỉ trả về đoạn tóm tắt (không JSON).\n" + ctx
                   + "Lời thoại:\n" + " | ".join(script)[:6000]).strip()
    except proc.Cancelled:
        raise
    except Exception:  # noqa: BLE001
        return ""
    return "" if not raw or raw[0] in "[{" else raw[:900]


def default_chat() -> Callable[[str], str]:
    """Hàm gọi Qwen3-VL local qua nzvision (tự bật server llama.cpp khi cần)."""
    d = env.prepare_vision()
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))
    from nzvision import client  # type: ignore[import-not-found]

    return lambda prompt: client.chat_text(prompt, max_tokens=2000, temperature=0.45)


def polish_segments(segments: list[Segment], chat: Callable[[str], str], style: str = DEFAULT_STYLE,
                    context: str = "", guide: str = "", batch: int = 14, log: Log = None) -> int:
    """Lượt 2: chuốt lời thoại tiếng Việt đã dịch cho tự nhiên, mượt tai. Trả số câu được cải thiện."""
    cand = [s for s in segments if not s.skip and not s.locked and s.vi.strip()]
    if not cand:
        return 0
    changed = 0
    total = len(cand)
    for i in range(0, total, batch):
        proc.check()
        chunk = cand[i:i + batch]
        items = [{"id": s.id, "zh": s.zh, "vi": s.vi, "max": char_budget(s.slot)} for s in chunk]
        got = parse_response(chat(build_polish_prompt(items, style=style, context=context, guide=guide)))
        for s in chunk:
            new = got.get(s.id, "").strip()
            if new and new != s.vi and not check_vi(Segment(s.id, s.start, s.end, s.zh, new)):
                s.vi, s.audio = new, ""
                changed += 1
        if log:
            log(f"Chuốt lời thoại {min(i + batch, total)}/{total} câu")
    return changed


def _next_zh(segments: list[Segment], last: Segment, n: int = 2) -> list[str]:
    """Tối đa `n` câu gốc ngay sau `last` (bỏ câu bị bỏ qua) — để model hiểu nghĩa câu cuối lô."""
    segs = [x for x in segments if x.zh and not x.skip]
    try:
        i = segs.index(last)
    except ValueError:
        return []
    return [x.zh for x in segs[i + 1:i + 1 + n]]


def translate_segments(segments: list[Segment], chat: Callable[[str], str] | None = None, batch: int = 8,
                       glossary: dict[str, str] | None = None, overwrite: bool = False, context: str = "",
                       ocr_noise: bool = False, style: str = DEFAULT_STYLE, polish: bool = True,
                       log: Log = None, terms: dict[str, str] | None = None, terms_out: dict[str, str] | None = None) -> int:
    """Dịch các câu chưa có bản Việt (lượt 1: dịch có mạch & xưng hô; lượt 2: chuốt văn nói). Trả về số câu đã dịch."""
    chat = chat or default_chat()
    todo = [s for s in segments if not s.skip and s.zh and not s.locked and (overwrite or not s.vi)]
    if not todo:
        return 0
    script = [s.zh for s in segments if s.zh and not s.skip]
    summary = ""
    if sum(len(x) for x in script) > 1500:  # quá dài để đưa nguyên văn: dùng bản tóm tắt thay cho nguyên văn (không bỏ ngữ cảnh)
        summary = summarize_script(script, chat, context)
        if summary and log:
            log("Tóm tắt mạch video: " + summary.replace("\n", " ")[:200])
        full_script = script
        script = None
    else:
        full_script = script

    # Thuật ngữ cả video: chốt trước bản dịch cho tên riêng/từ khó (người dùng đưa vào glossary thì ưu tiên hơn).
    if terms is None and full_script and len(todo) >= 4:
        terms = extract_terms(full_script, chat, context)
        if terms_out is not None:
            terms_out.update(terms)
        if terms and log:
            log("Thuật ngữ chốt trước: " + "; ".join(f"{k}={v}" for k, v in list(terms.items())[:12]) + (" …" if len(terms) > 12 else ""))
    hints = {k: v for k, v in (terms or {}).items() if k not in (glossary or {})}   # glossary của người dùng là bắt buộc; thuật ngữ máy đoán chỉ là gợi ý

    # Phân tích xưng hô & tông giọng 1 lượt trước khi dịch (chỉ chạy khi video có từ 4 câu trở lên).
    guide = ""
    if script and len(todo) >= 4:
        guide = plan_guide(script, chat, context=context, style=style)
        if guide and log:
            log("Quy ước dịch: " + " ".join(guide.splitlines()))

    done = 0
    translated: list[Segment] = []
    prev_vi: list[tuple[int, str]] = []
    for i in range(0, len(todo), batch):
        proc.check()
        chunk = todo[i:i + batch]
        items = [{"id": s.id, "zh": s.zh, "max": char_budget(s.slot)} for s in chunk]
        tail_prev = prev_vi[-3:] if prev_vi else None
        nxt = _next_zh(segments, chunk[-1])
        got = parse_response(chat(build_prompt(items, glossary, context, script, ocr_noise, style, tail_prev, guide, nxt, summary, hints)))
        for s in chunk:
            if s.id not in got or not got[s.id]:  # thử lại riêng câu bị thiếu
                one = parse_response(chat(build_prompt(
                    [{"id": s.id, "zh": s.zh, "max": char_budget(s.slot)}],
                    glossary, context, script, ocr_noise, style, tail_prev, guide, nxt, summary, hints,
                )))
                got[s.id] = one.get(s.id, "")
            if got[s.id]:
                s.vi, s.audio = got[s.id], ""
                prev_vi.append((s.id, s.vi))
                translated.append(s)
                done += 1
            elif log:
                log(f"! Không dịch được câu #{s.id}: {s.zh}")
        if log:
            log(f"Đã dịch {min(i + batch, len(todo))}/{len(todo)} câu")

    bad = [s for s in todo if s.vi and check_vi(s)]
    for s in bad:  # dịch lại 1 lần các câu lỗi (còn chữ Hán, quá dài…)
        proc.check()
        one = parse_response(chat(build_prompt(
            [{"id": s.id, "zh": s.zh, "max": char_budget(s.slot)}],
            glossary, context, script, ocr_noise, style, None, guide, None, summary, hints,
        ) + "\nCâu trả lời trước bị lỗi: " + ", ".join(check_vi(s)) + ". Hãy dịch lại cho đúng."))
        if one.get(s.id) and not check_vi(Segment(s.id, s.start, s.end, s.zh, one[s.id])):
            s.vi = one[s.id]

    # Lượt 2: chuốt văn nói cho các video có từ 4 câu trở lên để hết cảm giác dịch máy.
    if polish and len(translated) >= 4:
        polished = polish_segments(translated, chat, style=style, context=context, guide=guide, log=log)
        if log and polished:
            log(f"→ Đã chuốt tự nhiên hơn {polished}/{len(translated)} câu.")

    fixed, stripped = fix_leftover_cjk(segments, chat, context=context, log=log)
    if log and fixed:
        log(f"→ Đã dịch nốt chữ Hán còn sót ở {fixed} câu.")

    for s in todo:
        if s.vi and (iss := check_vi(s)) and log:
            log(f"⚠ Câu #{s.id}: {', '.join(iss)} — nên sửa tay")
    return done


def shorten_prompt(items: list[dict], context: str = "") -> str:
    ctx = f"Bối cảnh video: {context.strip()}\n" if context.strip() else ""
    return ("Rút gọn các câu thoại tiếng Việt sau cho NGẮN HƠN nhưng giữ ý chính và giọng điệu tự nhiên, "
            "mỗi câu không vượt số ký tự 'max' (vì phải đọc kịp thời gian). Không giải thích.\n"
            f"{ctx}Chỉ trả về DUY NHẤT một mảng JSON [{{\"id\": 1, \"vi\": \"...\"}}, ...] đủ mọi id.\nĐầu vào:\n"
            + json.dumps(items, ensure_ascii=False))


def shorten_segments(segments: list[Segment], chat: Callable[[str], str] | None = None, context: str = "",
                     log: Log = None) -> list[Segment]:
    """Rút gọn bằng AI các câu đọc vượt khung (overflow>0). Bỏ qua câu người dùng tự viết (locked). Trả các câu đã đổi."""
    cand = [s for s in segments if s.overflow > 0.05 and s.vi and not s.locked and not s.skip]
    if not cand:
        return []
    chat = chat or default_chat()
    changed: list[Segment] = []
    for i in range(0, len(cand), 8):
        proc.check()
        chunk = cand[i:i + 8]
        # mục tiêu ngắn hơn khoảng 25% hoặc vừa khung, lấy giá trị nhỏ hơn
        items = [{"id": s.id, "vi": s.vi, "max": max(8, min(int(len(s.vi) * 0.75), char_budget(s.slot, 0.8)))} for s in chunk]
        got = parse_response(chat(shorten_prompt(items, context)))
        for s in chunk:
            new = got.get(s.id, "").strip()
            if new and len(new) < len(s.vi) and not _CJK.search(new):
                if log:
                    log(f"Rút gọn #{s.id}: {s.vi}  →  {new}")
                s.vi, s.audio = new, ""
                changed.append(s)
    return changed
