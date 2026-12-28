"""Chia từ (có thời gian) thành các khung phụ đề 1–2 dòng."""
from __future__ import annotations

from dataclasses import dataclass, field

from .project import Word

SENTENCE_END = (".", "?", "!", "…", "。")
CLAUSE_END = (",", ";", ":", "—", "-")


@dataclass
class SegmentOptions:
    max_chars: int = 42          # ký tự tối đa mỗi dòng
    max_lines: int = 2
    max_duration: float = 6.0    # giây tối đa một khung
    min_duration: float = 0.8
    max_gap: float = 0.8         # khoảng lặng lớn hơn → sang khung mới
    linger: float = 0.4          # giữ chữ thêm sau từ cuối (nếu không đè khung sau)


@dataclass
class Caption:
    start: float
    end: float
    lines: list[list[Word]] = field(default_factory=list)
    kind: str = "speech"     # speech | lyrics | music

    @property
    def words(self) -> list[Word]:
        return [w for line in self.lines for w in line]

    @property
    def text(self) -> str:
        return "\n".join(" ".join(w.text for w in line) for line in self.lines)


def _len(words: list[Word]) -> int:
    return sum(len(w.text) for w in words) + max(0, len(words) - 1)


def _split_lines(words: list[Word], o: SegmentOptions) -> list[list[Word]]:
    """Chia 1 khung thành tối đa max_lines dòng, cân độ dài, ưu tiên ngắt sau dấu phẩy."""
    if o.max_lines <= 1 or _len(words) <= o.max_chars or len(words) < 2:
        return [words]
    best, best_score = 1, None
    for i in range(1, len(words)):
        a, b = _len(words[:i]), _len(words[i:])
        score = abs(a - b) + (0 if words[i - 1].text.endswith(CLAUSE_END + SENTENCE_END) else 6)
        if max(a, b) > o.max_chars:
            score += 100
        if best_score is None or score < best_score:
            best, best_score = i, score
    return [words[:best], words[best:]]


def _best_split(words: list[Word], capacity: int) -> int | None:
    """Điểm chia 2 khung cân nhất (ưu tiên sau dấu câu), mỗi bên <= capacity."""
    best, best_score = None, None
    for i in range(1, len(words)):
        a, b = _len(words[:i]), _len(words[i:])
        if a > capacity or b > capacity:
            continue
        end = words[i - 1].text
        bonus = 12 if end.endswith(SENTENCE_END) else (6 if end.endswith(CLAUSE_END) else 0)
        score = abs(a - b) - bonus
        if best_score is None or score < best_score:
            best, best_score = i, score
    return best


def _fix_orphans(groups: list[list[Word]], o: SegmentOptions, min_chars: int = 15) -> list[list[Word]]:
    """Khung quá ngắn (vd "giống như Karaoke.") → gộp vào khung trước, hoặc chia lại cho cân."""
    capacity = o.max_chars * max(1, o.max_lines)
    out: list[list[Word]] = []
    for g in groups:
        if out and _len(g) < max(min_chars, 0.35 * _len(out[-1])):
            prev = out[-1]
            gap = g[0].start - prev[-1].end
            if gap <= o.max_gap and g[0].kind == prev[-1].kind \
                    and not prev[-1].text.endswith(SENTENCE_END):
                both = prev + g
                if _len(both) <= capacity and both[-1].end - both[0].start <= o.max_duration + 1.5:
                    out[-1] = both
                    continue
                i = _best_split(both, capacity)
                if i is not None:
                    out[-1], g = both[:i], both[i:]
        out.append(g)
    return out


def build_captions(words: list[Word], o: SegmentOptions | None = None) -> list[Caption]:
    o = o or SegmentOptions()
    capacity = o.max_chars * max(1, o.max_lines)
    groups: list[list[Word]] = []
    cur: list[Word] = []
    for w in words:
        if cur:
            prev = cur[-1]
            gap = w.start - prev.end
            n = _len(cur + [w])
            dur = w.end - cur[0].start
            cur_len = _len(cur)
            brk = (
                gap > o.max_gap
                or w.kind != prev.kind
                or n > capacity
                or dur > o.max_duration
                or (prev.text.endswith(SENTENCE_END) and cur_len >= 12)
                or (prev.text.endswith(CLAUSE_END) and cur_len >= capacity * 0.6)
            )
            if brk:
                groups.append(cur)
                cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    groups = _fix_orphans(groups, o)

    caps = [Caption(g[0].start, g[-1].end, _split_lines(g, o), g[0].kind) for g in groups]
    # giữ chữ thêm một chút + đảm bảo thời lượng tối thiểu, không đè khung sau
    for i, c in enumerate(caps):
        limit = caps[i + 1].start - 0.04 if i + 1 < len(caps) else c.end + 10
        c.end = min(max(c.end + o.linger, c.start + o.min_duration), max(limit, c.end))
    return caps
