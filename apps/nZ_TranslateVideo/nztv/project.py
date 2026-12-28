"""Dữ liệu dự án (project.json) nằm trong thư mục <video>.nztv/ cạnh video — sửa tay được."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

FORMAT_VERSION = 1


@dataclass
class Segment:
    id: int
    start: float
    end: float
    zh: str = ""
    vi: str = ""
    skip: bool = False          # bỏ qua (không dịch/không đọc)
    locked: bool = False        # lời thoại do người dùng tự viết: dịch lại/nhận dạng lại không được ghi đè
    audio: str = ""             # file giọng đọc (tương đối so với thư mục dự án)
    tts_dur: float = 0.0        # độ dài giọng đọc gốc (giây)
    rate: float = 1.0           # hệ số tăng tốc để vừa khung thời gian
    overflow: float = 0.0       # giây giọng đọc vượt quá khung (0 = vừa)

    @property
    def slot(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class Cover:
    """Vùng che chữ thừa (toạ độ pixel của video gốc)."""
    id: int
    x: int
    y: int
    w: int
    h: int
    start: float = 0.0
    end: float = 1e9            # mặc định: toàn bộ video
    mode: str = "solid"         # solid (tô màu) | blur (làm mờ) | delogo | erase | logo (dán logo kênh)
    color: str = ""             # #rrggbb; rỗng = tự lấy mẫu màu nền quanh vùng (logo: màu nền huy hiệu)
    note: str = ""
    path: list = field(default_factory=list)   # vật chuyển động: [[t, x, y, w, h], ...] (hiện chỉ kiểu logo dùng)
    always: bool = False        # luôn hiện: xóa từ `start` đến `end` liên tục, không dò thời gian hiện/ẩn theo OCR
    nopad: bool = False         # bỏ qua phần nới thời gian chung (cover_pad_before/after) cho riêng vùng này
    fixed_box: bool = False     # giữ nguyên kích thước hộp (không co theo hộp OCR khi dựng bằng nzm)


COVER_PAD_DEFAULT = 0.1
COVER_EXPAND_DEFAULT = 8        # mặc định mở rộng thêm 8px mỗi cạnh khi quét/xóa vùng chọn


def expand_rect(x: int, y: int, w: int, h: int, expand: int, frame_w: int, frame_h: int) -> tuple[int, int, int, int]:
    """Mở rộng hình chữ nhật `(x, y, w, h)` thêm `expand` px mỗi cạnh, kẹp gọn trong khung `(frame_w, frame_h)`."""
    e = max(0, int(expand))
    W, H = max(2, int(frame_w)), max(2, int(frame_h))
    x0 = max(0, min(W - 2, int(x) - e))
    y0 = max(0, min(H - 2, int(y) - e))
    x1 = max(x0 + 2, min(W, int(x) + max(2, int(w)) + e))
    y1 = max(y0 + 2, min(H, int(y) + max(2, int(h)) + e))
    return x0, y0, x1 - x0, y1 - y0


def pad_cover(c: "Cover", before: float, after: float) -> "Cover":
    """Nới thời gian một vùng: bắt đầu sớm `before`, kết thúc muộn `after` (không âm). Không nới vùng luôn-hiện/bỏ-nới/logo."""
    if c.always or c.nopad or c.mode == "logo" or (before <= 0 and after <= 0):
        return c
    import dataclasses

    end = c.end if c.end >= 1e8 else c.end + after
    return dataclasses.replace(c, start=max(0.0, c.start - before), end=end)


@dataclass
class Project:
    video: str
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    has_audio: bool = True
    segments: list[Segment] = field(default_factory=list)
    covers: list[Cover] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)
    version: int = FORMAT_VERSION

    # ---- đường dẫn ----
    @property
    def dir(self) -> Path:
        v = Path(self.video)
        return v.with_name(v.stem + ".nztv")

    @property
    def file(self) -> Path:
        return self.dir / "project.json"

    def path(self, *parts: str) -> Path:
        p = self.dir.joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    # ---- lưu / đọc ----
    def save(self) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.file)
        return self.file

    @classmethod
    def load(cls, video: str | Path) -> "Project":
        v = Path(video)
        f = v.with_name(v.stem + ".nztv") / "project.json"
        if not f.is_file():
            raise FileNotFoundError(f"Chưa có dự án cho {v.name} (chạy `nztv transcribe` trước).")
        d = json.loads(f.read_text(encoding="utf-8"))
        return cls(
            video=str(v.resolve()), duration=d.get("duration", 0.0), width=d.get("width", 0), height=d.get("height", 0),
            fps=d.get("fps", 0.0), has_audio=d.get("has_audio", True),
            segments=[Segment(**s) for s in d.get("segments", [])],
            covers=[Cover(**c) for c in d.get("covers", [])],
            settings=d.get("settings", {}), version=d.get("version", FORMAT_VERSION),
        )

    @classmethod
    def load_or_create(cls, video: str | Path) -> "Project":
        from . import media

        try:
            return cls.load(video)
        except FileNotFoundError:
            info = media.probe(video)
            p = cls(video=str(Path(video).resolve()), duration=info["duration"], width=info["width"],
                    height=info["height"], fps=info["fps"], has_audio=info["has_audio"])
            p.save()
            return p

    def cover_pad(self) -> tuple[float, float]:
        """Phần NỚI thời gian chung cho mọi vùng che: (trước, sau) giây. Mặc định 0.1 giây mỗi phía."""
        def get(key: str) -> float:
            try:
                return max(0.0, min(2.0, float(self.settings.get(key, COVER_PAD_DEFAULT))))
            except (TypeError, ValueError):
                return COVER_PAD_DEFAULT
        return get("cover_pad_before"), get("cover_pad_after")

    def padded_covers(self) -> list[Cover]:
        """Bản sao các vùng che với thời gian đã nới (không đổi bản gốc). Vùng `nopad`, `always` và logo giữ nguyên."""
        before, after = self.cover_pad()
        return [pad_cover(c, before, after) for c in self.covers]

    def cover_expand(self) -> int:
        """Số pixel mở rộng mỗi cạnh của vùng chọn khi quét (0..60px)."""
        try:
            return max(0, min(60, int(self.settings.get("cover_expand", COVER_EXPAND_DEFAULT))))
        except (TypeError, ValueError):
            return COVER_EXPAND_DEFAULT

    def scan_zones(self) -> list[dict]:
        """Danh sách các vùng chọn cố định để quét thời gian ẩn/hiện (tương thích ngược với `scan_roi` cũ)."""
        raw = self.settings.get("scan_zones")
        out: list[dict] = []
        if isinstance(raw, list) and raw:
            for idx, z in enumerate(raw, 1):
                if not isinstance(z, dict):
                    continue
                try:
                    out.append({
                        "id": int(z.get("id", idx)),
                        "x": int(z["x"]), "y": int(z["y"]),
                        "w": max(2, int(z["w"])), "h": max(2, int(z["h"])),
                        "start": max(0.0, float(z.get("start", 0.0))),
                        "end": float(z.get("end", 1e9)),
                        "always": bool(z.get("always", False)),
                        "mode": str(z.get("mode", "erase")) if z.get("mode") in ("erase", "blur", "solid", "delogo", "logo") else "erase",
                        "color": str(z.get("color", "")),
                        "ref_t": float(z["ref_t"]) if z.get("ref_t") is not None else None,
                    })
                except (KeyError, TypeError, ValueError):
                    continue
            return out
        # Tương thích ngược: chuyển `scan_roi` cũ (1 vùng) sang dạng danh sách 1 phần tử
        r = self.settings.get("scan_roi")
        if r and len(r) == 4:
            tr = self.settings.get("scan_trange")
            t0 = float(tr[0]) if tr and len(tr) == 2 else 0.0
            t1 = float(tr[1]) if tr and len(tr) == 2 else 1e9
            out.append({
                "id": 1, "x": int(r[0]), "y": int(r[1]), "w": max(2, int(r[2])), "h": max(2, int(r[3])),
                "start": max(0.0, t0), "end": t1, "always": bool(self.settings.get("scan_always", False)),
                "mode": "erase", "color": "", "ref_t": None,
            })
        return out

    def set_scan_zones(self, zones: list[dict]) -> None:
        """Lưu danh sách vùng chọn cố định và đồng bộ trường `scan_roi` cũ (dùng vùng đầu tiên nếu có)."""
        clean: list[dict] = []
        for idx, z in enumerate(zones, 1):
            item = {
                "id": idx,
                "x": int(z["x"]), "y": int(z["y"]),
                "w": max(2, int(z["w"])), "h": max(2, int(z["h"])),
                "start": round(max(0.0, float(z.get("start", 0.0))), 3),
                "end": 1e9 if float(z.get("end", 1e9)) >= 1e8 else round(float(z["end"]), 3),
                "always": bool(z.get("always", False)),
                "mode": z.get("mode", "erase") if z.get("mode") in ("erase", "blur", "solid", "delogo", "logo") else "erase",
                "color": str(z.get("color", "")),
            }
            if z.get("ref_t") is not None:
                item["ref_t"] = round(float(z["ref_t"]), 3)
            clean.append(item)
        self.settings["scan_zones"] = clean
        if clean:
            z0 = clean[0]
            self.settings["scan_roi"] = [z0["x"], z0["y"], z0["w"], z0["h"]]
            self.settings["scan_always"] = z0["always"]
            whole = z0["start"] <= 0.0 and z0["end"] >= max(self.duration, 1e-3)
            self.settings["scan_trange"] = None if whole else [z0["start"], min(z0["end"], self.duration or z0["end"])]
        else:
            self.settings["scan_roi"] = None
            self.settings["scan_trange"] = None
            self.settings["scan_always"] = False

    def next_cover_id(self) -> int:
        return max((c.id for c in self.covers), default=0) + 1
