"""Xuất phụ đề SRT và ASS (5 cách hiện chữ)."""
from __future__ import annotations

from pathlib import Path

from .segmenter import Caption, SegmentOptions
from .style import MODES, Style
from .project import Word

REF = 1080.0   # khung tham chiếu cho kích thước chữ
PORTRAIT_BOOST = 1.0     # video dọc: hệ số phóng chữ (1.0 = cỡ như video ngang, theo cạnh ngắn)
PORTRAIT_SAFE_BOTTOM = 0.14   # video dọc: phần đáy khung thường bị nút/mô tả của app che


def is_portrait(width: int, height: int) -> bool:
    return height > width * 1.1


def auto_max_chars(width: int, height: int) -> int:
    """Số ký tự mỗi dòng mặc định theo hướng video."""
    return 24 if is_portrait(width, height) else 42


# ---------- tiện ích ----------
def _ts_srt(t: float) -> str:
    ms = max(0, round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _cs(t: float) -> int:
    return max(0, round(t * 100))


def _ts_ass(cs: int) -> str:
    h, cs = divmod(cs, 360_000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


def _alpha(opacity: float) -> str:
    return "%02X" % round((1 - max(0.0, min(1.0, opacity))) * 255)


def _bgr(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"{b}{g}{r}".upper()


def _col(hex_color: str, opacity: float = 1.0) -> str:
    return f"&H{_alpha(opacity)}{_bgr(hex_color)}"


def _esc(text: str) -> str:
    return text.replace("\\", "＼").replace("{", "｛").replace("}", "｝")


def _txt(word: Word, style: Style) -> str:
    t = word.text.upper() if style.uppercase else word.text
    return _esc(t)


# ---------- SRT ----------
def write_srt(captions: list[Caption], path: str | Path, style: Style | None = None,
              mark_lyrics: bool = True) -> None:
    out = []
    for i, c in enumerate(captions, 1):
        text = c.text.upper() if (style and style.uppercase) else c.text
        if mark_lyrics and c.kind == "lyrics":
            text = "♪ " + text + " ♪"
        out.append(f"{i}\n{_ts_srt(c.start)} --> {_ts_srt(c.end)}\n{text}\n")
    Path(path).write_text("\n".join(out), encoding="utf-8")


# ---------- ASS ----------
class AssBuilder:
    def __init__(self, style: Style, width: int, height: int, mode: str = "line",
                 linger: float = 0.4, mark_lyrics: bool = True):
        if mode not in MODES:
            raise ValueError(f"mode phải là một trong {MODES}")
        self.s, self.w, self.h, self.mode, self.linger = style, width, height, mode, linger
        self.portrait = is_portrait(width, height)
        self.k = min(width, height) / REF * (PORTRAIT_BOOST if self.portrait else 1.0)
        self.mark_lyrics = mark_lyrics      # lời bài hát: nghiêng + ♪

    # -- header --
    def header(self) -> str:
        s, k = self.s, self.k
        if self.mode == "karaoke":
            primary, secondary = _col(s.highlight), _col(s.color)
        else:
            primary, secondary = _col(s.color), _col(s.highlight)
        if s.box:
            if self.mode in ("word", "char"):
                # Chế độ hiện từng từ/ký tự cần hộp riêng từng phần tử (BorderStyle=3), tắt bóng để không chồng 2 lớp đen đặc.
                border_style, outline_col = 3, _col(s.box_color, s.box_opacity)
                outline = max(s.outline, 10) * k
                back = "&HFF000000"
                shadow = 0.0
            else:
                # BorderStyle=4 (libass): vẽ 1 hộp nền thống nhất cho cả khối chữ (tránh sọc đen chồng giữa các từ {\kf} và giữ nguyên độ trong suốt + viền chữ).
                border_style = 4
                outline_col = _col(s.outline_color)
                outline = s.outline * k
                back = _col(s.box_color, s.box_opacity)
                shadow = max(s.outline, 10) * k
        else:
            border_style, outline_col = 1, _col(s.outline_color)
            outline = s.outline * k
            back = _col(s.shadow_color, s.shadow_opacity)
            shadow = s.shadow * k
        style_line = ",".join(str(x) for x in [
            "Default", s.font, round(s.size * k, 1), primary, secondary, outline_col, back,
            -1 if s.bold else 0, -1 if s.italic else 0, 0, 0, 100, 100,
            round(s.spacing * k, 2), 0, border_style, round(outline, 2), round(shadow, 2),
            s.align, round(s.margin_h * k), round(s.margin_h * k), self._margin_v(), 1])
        return (
            "[Script Info]\n"
            "; Tạo bởi nZ_CaptionVideo\n"
            "ScriptType: v4.00+\n"
            f"PlayResX: {self.w}\nPlayResY: {self.h}\n"
            "WrapStyle: 0\nScaledBorderAndShadow: yes\nYCbCr Matrix: TV.709\n\n"
            "[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
            "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
            "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: {style_line}\n\n"
            "[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")

    def _margin_v(self) -> int:
        mv = self.s.margin_v * self.k
        if self.portrait and self.s.portrait_safe and self.s.align in (1, 2, 3):
            mv = max(mv, self.h * PORTRAIT_SAFE_BOTTOM)
        return round(mv)

    # -- thẻ chung đầu mỗi dòng --
    def _prefix(self) -> str:
        s = self.s
        tags = ""
        if s.pos_x is not None and s.pos_y is not None:
            x = round(self.w * s.pos_x / 100)
            y = round(self.h * s.pos_y / 100)
            tags += f"\\an{s.align}\\pos({x},{y})"
        if s.anim == "fade":
            tags += f"\\fad({s.fade_ms},{s.fade_ms})"
        elif s.anim == "pop":
            tags += "\\fscx70\\fscy70\\t(0,120,\\fscx100\\fscy100)"
        return "{" + tags + "}" if tags else ""

    def _dialogue(self, start_cs: int, end_cs: int, text: str) -> str:
        return f"Dialogue: 0,{_ts_ass(start_cs)},{_ts_ass(max(end_cs, start_cs + 1))},Default,,0,0,0,,{text}"

    # alpha "hiện" cho chữ/viền/bóng (giữ độ mờ của bóng & khung nền)
    def _shown_alpha(self) -> str:
        s = self.s
        a3 = _alpha(s.box_opacity) if s.box else "00"
        a4 = "FF" if s.box else _alpha(s.shadow_opacity)
        return f"\\1a&H00&\\3a&H{a3}&\\4a&H{a4}&"

    _HIDDEN = "\\1a&HFF&\\3a&HFF&\\4a&HFF&"

    # -- các mode --
    def _line_text(self, c: Caption) -> str:
        return "\\N".join(" ".join(_txt(w, self.s) for w in line) for line in c.lines)

    def _karaoke_text(self, c: Caption, start_cs: int) -> str:
        words = c.words
        parts = []
        lead = _cs(words[0].start) - start_cs
        if lead > 0:
            parts.append(f"{{\\k{lead}}}")
        idx = 0
        for li, line in enumerate(c.lines):
            for wi, w in enumerate(line):
                nxt = words[idx + 1] if idx + 1 < len(words) else None
                end = nxt.start if nxt else w.end
                dur = max(1, _cs(end) - _cs(w.start))
                sep = " " if wi < len(line) - 1 else ""
                parts.append(f"{{\\kf{dur}}}{_txt(w, self.s)}{sep}")
                idx += 1
            if li < len(c.lines) - 1:
                parts.append("\\N")
        return "".join(parts)

    def _reveal_text(self, c: Caption, start_cs: int, per_char: bool) -> str:
        s = self.s
        shown = self._shown_alpha()
        base, hl = f"&H{_bgr(s.color)}&", f"&H{_bgr(s.highlight)}&"
        words = c.words
        t0 = start_cs * 10   # ms
        parts, idx = [], 0
        for li, line in enumerate(c.lines):
            for wi, w in enumerate(line):
                ws = max(0, round(w.start * 1000) - t0)
                nxt = words[idx + 1] if idx + 1 < len(words) else None
                we = max(ws + 1, round((nxt.start if nxt else w.end) * 1000) - t0)
                text = _txt(w, s)
                if per_char:
                    n = max(1, len(text))
                    span = max(1, round(w.end * 1000) - t0 - ws)
                    for ci, ch in enumerate(text):
                        t = ws + span * ci // n
                        parts.append(f"{{{self._HIDDEN}\\t({t},{t + 1},{shown})}}{ch}")
                else:
                    tag = f"{self._HIDDEN}\\t({ws},{ws + 80},{shown})"
                    if s.highlight_current and s.highlight.lower() != s.color.lower():
                        tag += f"\\1c{hl}\\t({we},{we + 1},\\1c{base})"
                    parts.append(f"{{{tag}}}{text}")
                if wi < len(line) - 1:
                    parts.append(" ")
                idx += 1
            if li < len(c.lines) - 1:
                parts.append("\\N")
        return "".join(parts)

    def events(self, captions: list[Caption]) -> list[str]:
        out = []
        pre = self._prefix()
        if self.mode == "single":
            words = [w for c in captions for w in c.words]
            for i, w in enumerate(words):
                nxt = words[i + 1].start if i + 1 < len(words) else w.end + 10
                end = max(w.end + self.linger, w.start + 0.25)
                if nxt > w.start:
                    end = min(end, nxt)   # không đè từ kế tiếp
                lyr = "{\\i1}" if (self.mark_lyrics and w.kind == "lyrics") else ""
                out.append(self._dialogue(_cs(w.start), _cs(end), pre + lyr + _txt(w, self.s)))
            return out
        for c in captions:
            if not c.words:
                continue
            sc, ec = _cs(c.start), _cs(c.end)
            if self.mode == "line":
                body = self._line_text(c)
            elif self.mode == "karaoke":
                body = self._karaoke_text(c, sc)
            else:
                body = self._reveal_text(c, sc, per_char=(self.mode == "char"))
            if self.mark_lyrics and c.kind == "lyrics":
                body = "{\\i1}♪ " + body + " ♪"
            out.append(self._dialogue(sc, ec, pre + body))
        return out

    def build(self, captions: list[Caption]) -> str:
        return self.header() + "\n".join(self.events(captions)) + "\n"


def write_ass(captions: list[Caption], path: str | Path, style: Style, width: int, height: int,
              mode: str = "line", seg: SegmentOptions | None = None,
              mark_lyrics: bool = True) -> None:
    linger = (seg or SegmentOptions()).linger
    text = AssBuilder(style, width, height, mode, linger, mark_lyrics).build(captions)
    Path(path).write_text(text, encoding="utf-8-sig")
