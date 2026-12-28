"""Che vật cần che (logo/chữ của nguồn khác) bằng logo của KÊNH mình: kiểu vùng che `logo`.

Mỗi vùng `logo` là một huy hiệu RGBA (nền bo góc + logo ở giữa) đúng cỡ vùng, dán đè lên hình trong `[start, end)`.
Vùng đứng yên thì dùng `x,y,w,h`; vật chuyển động thì `Cover.path = [[t, x, y, w, h], ...]` (nội suy giữa các mốc,
thường do bước theo dõi chuyển động sinh ra). nzm vẽ huy hiệu trên GPU (`overlays`); luồng FFmpeg dán qua `movie`+`overlay`.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Optional

from .project import Cover, Project

# Logo mặc định = logo hệ thống nZ (bản sao trong assets/ của app, để bản cài đặt không phụ thuộc thư mục packaging).
DEFAULT_LOGO = Path(__file__).resolve().parents[1] / "assets" / "logo.png"
DEFAULT_PLATE = "#14161c"
MARGIN = 4            # huy hiệu rộng hơn vật cần che mỗi phía chừng này (px) để che kín cả viền mờ
PAD_FRAC = 0.14       # chừa lề quanh logo trong huy hiệu


def resolve_logo(project: Optional[Project] = None) -> Optional[Path]:
    """Logo dùng để che: `settings["cover_logo"]` nếu có và còn file, không thì logo hệ thống."""
    custom = (project.settings.get("cover_logo") if project is not None else "") or ""
    if custom and Path(custom).is_file():
        return Path(custom)
    return DEFAULT_LOGO if DEFAULT_LOGO.is_file() else None


def _plate_color(project: Project, c: Cover) -> str:
    col = (c.color or project.settings.get("cover_logo_plate") or DEFAULT_PLATE).strip()
    return col if col.startswith("#") else "#" + col


def badge_size(c: Cover) -> tuple[int, int]:
    """Cỡ huy hiệu: lớn nhất trong các mốc đường đi (hoặc cỡ vùng) + lề, làm chẵn."""
    if c.path:
        w = max(float(k[3]) for k in c.path)
        h = max(float(k[4]) for k in c.path)
    else:
        w, h = c.w, c.h
    w, h = int(round(w)) + 2 * MARGIN, int(round(h)) + 2 * MARGIN
    return max(8, w + w % 2), max(8, h + h % 2)


def make_badge(project: Project, c: Cover, out_dir: Optional[Path] = None) -> Optional[Path]:
    """Dựng (có nhớ đệm) huy hiệu PNG cho vùng `c`; `None` nếu không có logo."""
    from PIL import Image, ImageDraw

    lp = resolve_logo(project)
    if lp is None:
        return None
    w, h = badge_size(c)
    plate = _plate_color(project, c)
    st = lp.stat()
    key = hashlib.sha1(f"{lp}|{st.st_mtime_ns}|{st.st_size}|{w}x{h}|{plate}".encode("utf-8")).hexdigest()[:12]
    d = Path(out_dir) if out_dir is not None else project.dir / "logo"
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"badge_{w}x{h}_{key}.png"
    if out.is_file():
        return out

    ss = 4  # vẽ phóng 4 lần rồi thu nhỏ để mép bo góc mịn
    big = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    ImageDraw.Draw(big).rounded_rectangle(
        (0, 0, w * ss - 1, h * ss - 1), radius=int(min(w, h) * 0.18 * ss), fill=plate
    )
    badge = big.resize((w, h), Image.LANCZOS)
    with Image.open(lp) as im:
        logo = im.convert("RGBA")
    pad = int(min(w, h) * PAD_FRAC)
    box_w, box_h = max(2, w - 2 * pad), max(2, h - 2 * pad)
    s = min(box_w / logo.width, box_h / logo.height)
    lw, lh = max(2, int(round(logo.width * s))), max(2, int(round(logo.height * s)))
    logo = logo.resize((lw, lh), Image.LANCZOS)
    badge.alpha_composite(logo, ((w - lw) // 2, (h - lh) // 2))
    badge.save(out)
    return out


def keys_for(c: Cover, end_cap: float) -> list[list[float]]:
    """Các mốc `[t, x, y, w, h]` của vùng (đã nới `MARGIN`); vùng đứng yên chỉ có một mốc."""
    if c.path:
        src = [[float(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4])] for k in c.path]
    else:
        src = [[max(0.0, float(c.start)), float(c.x), float(c.y), float(c.w), float(c.h)]]
    return [
        [round(t, 4), round(x - MARGIN, 2), round(y - MARGIN, 2), round(w + 2 * MARGIN, 2), round(h + 2 * MARGIN, 2)]
        for t, x, y, w, h in src
    ]


def overlays_for(project: Project, end_cap: Optional[float] = None) -> list[dict]:
    """Danh sách `overlays` cho timeline nzm, từ các vùng che kiểu `logo`."""
    cap = float(end_cap if end_cap is not None else project.duration + 1.0)
    out: list[dict] = []
    for c in project.covers:
        if c.mode != "logo":
            continue
        start = max(0.0, float(c.start))
        end = min(float(c.end), cap)
        if end <= start:
            continue
        badge = make_badge(project, c)
        if badge is None:
            continue
        item: dict = {"image": str(badge.resolve()), "start": round(start, 4), "end": round(end, 4), "opacity": 1.0}
        keys = keys_for(c, cap)
        if len(keys) == 1:
            _, x, y, w, h = keys[0]
            item.update(x=x, y=y, w=w, h=h)
        else:
            item["path"] = keys
        out.append(item)
    return out
