"""Danh sách phụ đề sửa được (dùng cho giao diện): sửa chữ, thời gian, tách, gộp, xóa.

Mỗi khung vẫn giữ thời gian từng từ để các cách hiện chữ theo lời đọc (word/karaoke/char/single)
vẫn đúng sau khi sửa chữ.
"""
from __future__ import annotations

import re

from .project import Transcript, Word
from .segmenter import Caption, SegmentOptions, _split_lines, build_captions


# ---------- lưu / đọc ----------
def caption_to_dict(c: Caption) -> dict:
    return {"start": c.start, "end": c.end, "kind": c.kind,
            "lines": [[[w.start, w.end, w.text, w.prob, w.kind] for w in line] for line in c.lines]}


def caption_from_dict(d: dict) -> Caption:
    lines = [[Word(w[0], w[1], w[2], w[3], w[4]) for w in line] for line in d["lines"]]
    return Caption(d["start"], d["end"], lines, d.get("kind", "speech"))


class CaptionDoc:
    def __init__(self, captions: list[Caption] | None = None, edited: bool = False):
        self.captions: list[Caption] = captions or []
        self.edited = edited

    # ---------- dựng ----------
    @classmethod
    def from_transcript(cls, t: Transcript, seg: SegmentOptions, lyrics: str = "skip",
                        music: str = "drop") -> "CaptionDoc":
        return cls(build_captions(t.words(lyrics=lyrics, music=music), seg), edited=False)

    @classmethod
    def from_saved(cls, data: list) -> "CaptionDoc":
        return cls([caption_from_dict(d) for d in data], edited=True)

    def to_saved(self) -> list:
        return [caption_to_dict(c) for c in self.captions]

    def __len__(self):
        return len(self.captions)

    def index_at(self, t: float) -> int:
        """Khung đang hiện ở thời điểm t (-1 nếu không có)."""
        lo, hi = 0, len(self.captions) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            c = self.captions[mid]
            if t < c.start:
                hi = mid - 1
            elif t >= c.end:
                lo = mid + 1
            else:
                return mid
        return -1

    # ---------- sửa ----------
    def set_text(self, i: int, text: str, seg: SegmentOptions) -> None:
        """Sửa chữ. Cùng số từ → giữ thời gian từng từ; khác → chia lại theo độ dài chữ."""
        c = self.captions[i]
        old = c.words
        raw_lines = [ln.split() for ln in text.strip().splitlines() if ln.split()]
        tokens = [t for ln in raw_lines for t in ln]
        if not tokens:
            self.delete(i)
            return
        kind = c.kind
        if len(tokens) == len(old):
            new = [Word(w.start, w.end, tok, w.prob, w.kind) for w, tok in zip(old, tokens)]
        else:
            s = old[0].start if old else c.start
            e = old[-1].end if old else c.end
            weights = [len(t) + 1 for t in tokens]
            total, acc, new = sum(weights), 0, []
            for tok, wt in zip(tokens, weights):
                ws = s + (e - s) * acc / total
                acc += wt
                we = s + (e - s) * acc / total
                new.append(Word(round(ws, 3), round(we, 3), tok, 1.0, kind))
        if len(raw_lines) > 1:            # người dùng tự xuống dòng
            lines, k = [], 0
            for ln in raw_lines:
                lines.append(new[k:k + len(ln)])
                k += len(ln)
        else:
            lines = _split_lines(new, seg)
        c.lines = lines
        self.edited = True

    def set_times(self, i: int, start: float, end: float) -> None:
        """Đổi thời gian khung; thời gian từng từ co giãn theo."""
        c = self.captions[i]
        start, end = max(0.0, start), max(start + 0.05, end)
        words = c.words
        if words:
            os_, oe = words[0].start, words[-1].end
            span = max(1e-3, oe - os_)
            ns, ne = start, max(start + 0.05, min(end, end))
            for w in words:
                w.start = round(ns + (w.start - os_) / span * (ne - ns), 3)
                w.end = round(ns + (w.end - os_) / span * (ne - ns), 3)
        c.start, c.end = round(start, 3), round(end, 3)
        self.captions.sort(key=lambda x: x.start)
        self.edited = True

    def set_kind(self, i: int, kind: str) -> None:
        c = self.captions[i]
        c.kind = kind
        for w in c.words:
            w.kind = kind
        self.edited = True

    def split(self, i: int, word_index: int, seg: SegmentOptions) -> bool:
        """Tách khung i trước từ thứ word_index."""
        c = self.captions[i]
        words = c.words
        if not (0 < word_index < len(words)):
            return False
        a, b = words[:word_index], words[word_index:]
        c1 = Caption(c.start, a[-1].end, _split_lines(a, seg), c.kind)
        c2 = Caption(b[0].start, c.end, _split_lines(b, seg), c.kind)
        self.captions[i:i + 1] = [c1, c2]
        self.edited = True
        return True

    def merge_next(self, i: int, seg: SegmentOptions) -> bool:
        if i + 1 >= len(self.captions):
            return False
        a, b = self.captions[i], self.captions[i + 1]
        words = a.words + b.words
        self.captions[i:i + 2] = [Caption(a.start, b.end, _split_lines(words, seg), a.kind)]
        self.edited = True
        return True

    def delete(self, i: int) -> None:
        del self.captions[i]
        self.edited = True

    def replace_all(self, find: str, repl: str, seg: SegmentOptions, case: bool = False) -> int:
        """Tìm & thay trong mọi khung. Trả số khung đã đổi."""
        toks = find.split()
        if not toks:
            return 0
        flags = 0 if case else re.IGNORECASE
        # Khoảng trắng trong ô tìm khớp cả chỗ app tự ngắt dòng (\n) → "nấm Dơm" vẫn thấy khi bị ngắt giữa chừng
        pat = re.compile(r"\s+".join(re.escape(t) for t in toks), flags)
        n = 0
        for i in range(len(self.captions) - 1, -1, -1):   # đi ngược: set_text có thể xóa khung
            text = self.captions[i].text
            new = pat.sub(repl, text)
            if new != text:
                self.set_text(i, new, seg)
                n += 1
        return n
