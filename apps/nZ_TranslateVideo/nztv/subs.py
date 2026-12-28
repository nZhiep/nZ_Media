"""Tạo phụ đề tiếng Việt (SRT/ASS) từ các câu đã dịch."""
from __future__ import annotations

import textwrap

from .project import Cover, Project, Segment


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def ass_time(t: float) -> str:
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def wrap(text: str, max_chars: int, max_lines: int = 2) -> list[str]:
    """Ngắt dòng theo từ; nếu quá max_lines thì dồn phần dư vào dòng cuối (không cắt mất chữ)."""
    lines = textwrap.wrap(text.strip(), width=max(8, max_chars), break_long_words=False) or [""]
    if len(lines) > max_lines:
        lines = lines[: max_lines - 1] + [" ".join(lines[max_lines - 1:])]
    return lines


def _visible(segments: list[Segment]) -> list[Segment]:
    return [s for s in segments if not s.skip and s.vi.strip()]


def build_srt(segments: list[Segment], max_chars: int = 42) -> str:
    out = []
    for i, s in enumerate(_visible(segments), 1):
        out.append(f"{i}\n{srt_time(s.start)} --> {srt_time(s.end)}\n" + "\n".join(wrap(s.vi, max_chars)) + "\n")
    return "\n".join(out)


def _esc(t: str) -> str:
    return t.replace("\\", "\\\\").replace("{", "(").replace("}", ")")


def bottom_cover(covers: list[Cover], height: int) -> Cover | None:
    """Vùng che nằm ở nửa dưới khung hình (nơi phụ đề Trung thường nằm) và rộng nhất."""
    cand = [c for c in covers if c.y + c.h / 2 > height * 0.6]
    return max(cand, key=lambda c: c.w * c.h) if cand else None


def _ass_bgr(hex_color: str) -> str:
    h = (hex_color or "#000000").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) >= 6 and all(c in "0123456789abcdefABCDEF" for c in h[:6]):
        return f"&H{h[4:6]}{h[2:4]}{h[0:2]}&".upper()
    return "&H000000&"


def build_ass(project: Project, font: str = "Arial", size_pct: float = 4.6, box: bool = False,
              position: str = "bottom", margin_pct: float = 5.0,
              ass_covers: list[Cover] | None = None, placement=None, include_subs: bool = True) -> str:
    """ASS đúng cỡ khung hình. position: 'bottom' | 'cover' | 'manual' | 'auto' (xem `sublayout`); `placement` (đã tính sẵn
    bằng `sublayout.resolve`) ưu tiên hơn `position` để ASS, nzm và khung xem trước dùng đúng cùng một vị trí.

    Khi truyền `ass_covers` (danh sách vùng `solid`), các ô che màu phẳng được vẽ trực tiếp bằng vector `\\p1` ở `Layer: 0`
    ngay trong cùng một lượt `libass` (thay cho hàng chục mắt lọc `drawbox` nối tiếp trong FFmpeg), còn chữ Việt nằm ở `Layer: 1`.
    """
    W, H = max(project.width, 16), max(project.height, 16)
    size = int(H * size_pct / 100)
    margin_v = int(H * margin_pct / 100)
    border_style = 3 if box else 1
    back = "&H99000000" if box else "&H80000000"
    cover_style = (
        "Style: CoverBox,Arial,20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,"
        "0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1\n"
        if ass_covers else ""
    )
    head = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {W}\nPlayResY: {H}\nWrapStyle: 0\nScaledBorderAndShadow: yes\nYCbCr Matrix: TV.709\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font},{size},&H00FFFFFF,&H000000FF,&H00000000,{back},-1,0,0,0,100,100,0,0,"
        f"{border_style},{max(2, size // 14)},1,2,{int(W * 0.05)},{int(W * 0.05)},{margin_v},1\n"
        f"{cover_style}\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = []
    sub_layer = 1 if ass_covers else 0
    if ass_covers:
        end_cap = max(float(project.duration) + 5.0, 35999.0)
        for c in ass_covers:
            x0, y0 = max(0, min(c.x, W - 2)), max(0, min(c.y, H - 2))
            x1, y1 = min(W, x0 + max(2, c.w)), min(H, y0 + max(2, c.h))
            x0, y0 = x0 - (x0 % 2), y0 - (y0 % 2)
            x1, y1 = x0 + max(2, (x1 - x0) - ((x1 - x0) % 2)), y0 + max(2, (y1 - y0) - ((y1 - y0) % 2))
            t0 = max(0.0, float(c.start))
            t1 = min(float(c.end), end_cap)
            if t1 <= t0:
                continue
            bgr = _ass_bgr(c.color or "#000000")
            poly = f"m {x0} {y0} l {x1} {y0} {x1} {y1} {x0} {y1}"
            lines.append(
                f"Dialogue: 0,{ass_time(t0)},{ass_time(t1)},CoverBox,,0,0,0,,"
                f"{{\\an7\\pos(0,0)\\p1\\bord0\\shad0\\1c{bgr}}}{poly}{{\\p0}}"
            )
    if include_subs:
        from . import sublayout

        pl = placement or sublayout.resolve(project, position)
        max_chars = max(12, int(pl.w * W / (size * 0.52)))
        if pl.mode == "bottom":
            pos = ""  # đúng như style Default: giữa dưới, cách đáy `margin_pct`
        else:
            an = 5 if pl.anchor == "center" else 2
            pos = f"{{\\an{an}\\pos({int(round(pl.cx * W))},{int(round(pl.cy * H))})}}"
        for s in _visible(project.segments):
            text = "\\N".join(_esc(x) for x in wrap(s.vi, max_chars))
            lines.append(f"Dialogue: {sub_layer},{ass_time(s.start)},{ass_time(s.end)},Default,,0,0,0,,{pos}{text}")
    return head + "\n".join(lines) + "\n"
