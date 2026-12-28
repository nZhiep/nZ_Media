"""Kiểu chữ phụ đề + các mẫu có sẵn. Kích thước tính theo khung 1080 (tự co theo video)."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

MODES = ("line", "word", "karaoke", "char", "single")
MODE_LABELS = {
    "line": "Hiện cả câu",
    "word": "Hiện dần từng từ",
    "karaoke": "Karaoke (tô màu theo lời)",
    "char": "Gõ từng chữ",
    "single": "Từng từ một (chữ to)",
}
ANIMS = ("none", "fade", "pop")


@dataclass
class Style:
    font: str = "Arial"
    size: float = 54                 # px ở khung 1080
    bold: bool = True
    italic: bool = False
    uppercase: bool = False
    color: str = "#FFFFFF"           # màu chữ
    highlight: str = "#FFD400"       # màu từ đang đọc (karaoke / word / single)
    highlight_current: bool = True   # mode word: tô màu từ đang đọc
    outline_color: str = "#000000"
    outline: float = 3.0
    shadow: float = 1.5
    shadow_color: str = "#000000"
    shadow_opacity: float = 0.6
    box: bool = False                # khung nền sau chữ
    box_color: str = "#000000"
    box_opacity: float = 0.55
    spacing: float = 0.0             # giãn chữ
    align: int = 2                   # vị trí kiểu bàn phím số: 1-3 dưới, 4-6 giữa, 7-9 trên
    margin_v: float = 70             # lề dọc (px ở khung 1080)
    margin_h: float = 60
    pos_x: float | None = None       # vị trí tự do theo % khung (kéo thả) — ghi đè align/margin
    pos_y: float | None = None
    portrait_safe: bool = True       # video dọc: đẩy chữ lên khỏi vùng nút TikTok/Reels/Shorts
    anim: str = "none"               # none | fade | pop
    fade_ms: int = 150

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Style":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), "utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "Style":
        return cls.from_dict(json.loads(Path(path).read_text("utf-8")))


PRESETS: dict[str, Style] = {
    "classic": Style(),
    "movie": Style(size=48, bold=False, outline=2.2, shadow=1.0, highlight="#FFFFFF",
                   margin_v=55),
    "tiktok": Style(size=78, uppercase=True, outline=5.0, shadow=0, highlight="#FFE11A",
                    align=5, margin_v=0, pos_x=50, pos_y=68, anim="pop"),
    "news": Style(size=50, bold=True, box=True, box_color="#0B1F3A", box_opacity=0.85,
                  outline=0, shadow=0, highlight="#4FC3F7", margin_v=50),
    "karaoke": Style(size=60, color="#FFFFFF", highlight="#00E5FF", outline=3.5,
                     outline_color="#1A1A40"),
}


def get_preset(name: str) -> Style:
    if name not in PRESETS:
        raise KeyError(f"Không có mẫu '{name}'. Có: {', '.join(PRESETS)}")
    return replace(PRESETS[name])
