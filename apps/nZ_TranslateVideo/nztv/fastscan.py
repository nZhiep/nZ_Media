"""Quét chữ NHANH: chỉ OCR những DẢI NGANG có khả năng là chữ chồng, và đọc lại chỉ khi chữ đổi.

So với OCR cả khung ở mỗi mốc thời gian:
  1. `textcand` tìm "hạt giống" chữ chồng (thân sáng + viền tối, đứng yên) → chỉ cắt các dải ngang quanh đó (≈7–15% khung);
  2. khung nào có dải trùng vị trí và cùng nét chữ với khung trước (mặt nạ chữ khớp ≥ SAME_IOU) thì dùng lại kết quả,
     không đọc lại (một câu dài vài giây chỉ đọc một lần dù nền phía sau chuyển động).
Chữ trong cảnh (biển hiệu...) không có viền tối nên không thành hạt giống — chế độ `every` vẫn dùng quét đầy đủ.
"""
from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Callable

import numpy as np

from . import textcand

Log = Callable[[str], None] | None

SAME_IOU = 0.8       # hai khung có cùng chữ nếu mặt nạ nét chữ trong dải khớp ≥ ngưỡng này
MERGE_GAP = 12       # gộp hai dải cách nhau ≤ 12px (ảnh gốc)
MIN_STRIP = 48       # dải cắt tối thiểu 48px cao (OCR cần đủ cao)
SNAP = 32            # chiều cao dải làm tròn lên bội số này
PAD_FRAC = 0.5       # nới mỗi dải 0.5 × chiều cao hộp ứng viên mỗi phía


def strips(cands: list[tuple[int, int, int, int]], k: float, height: int) -> list[tuple[int, int]]:
    """Hộp ứng viên (toạ độ ảnh nhỏ) → danh sách dải ngang `(y0, y1)` (px ảnh gốc), đã nới, gộp và kẹp trong khung."""
    rs = []
    for _x, y, _w, h in cands:
        pad = PAD_FRAC * h
        y0, y1 = (y - pad) * k, (y + h + pad) * k
        if y1 - y0 < MIN_STRIP:
            mid = (y0 + y1) / 2
            y0, y1 = mid - MIN_STRIP / 2, mid + MIN_STRIP / 2
        rs.append([max(0, int(y0)), min(height, int(y1) + 1)])
    rs.sort()
    out: list[list[int]] = []
    for a, b in rs:
        if out and a - out[-1][1] <= MERGE_GAP:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    res = []
    for a, b in out:
        if b - a < 8:
            continue
        h = -(-(b - a) // SNAP) * SNAP            # làm tròn lên bội SNAP: ít kích thước khác nhau → engine ONNX chạy nhanh hơn ~3x
        a2 = max(0, min(a, height - h))
        res.append((a2, min(height, a2 + h)))
    return res


def _same_text(m_prev: np.ndarray, m_cur: np.ndarray, sp: list, sc: list, k: float) -> bool:
    """Cùng bố cục dải (lệch ≤ 8px) và nét chữ trong các dải khớp nhau (IoU ≥ SAME_IOU)."""
    if len(sp) != len(sc):
        return False
    inter = union = 0
    for (a0, a1), (b0, b1) in zip(sp, sc):
        if abs(a0 - b0) > 8 or abs(a1 - b1) > 8:
            return False
        y0, y1 = int(min(a0, b0) / k), int(max(a1, b1) / k) + 1
        p, c = m_prev[y0:y1] > 0, m_cur[y0:y1] > 0
        inter += int((p & c).sum())
        union += int((p | c).sum())
    return union > 0 and inter / union >= SAME_IOU


def fast_dets(frames: list[Path], interval: float, work_dir: Path, log: Log = None, t_first: float = 0.0,
              ocr: Callable | None = None) -> tuple[list[dict], dict]:
    """Phát hiện chữ cho từng khung theo định dạng của `covers.ocr_frames` (hộp theo toạ độ ảnh khung).

    Trả `(dets, thống kê)`; thống kê gồm số khung, số khung phải đọc, số dải đã OCR, số khung dùng lại."""
    import time

    from PIL import Image

    t0 = time.time()
    if ocr is None:
        from . import covers
        ocr = covers.ocr_frames
    n = len(frames)
    masks: list[np.ndarray] = []
    ks: list[float] = []
    heights: list[int] = []
    for f in frames:
        with Image.open(f) as im:
            rgb, k = textcand.small_rgb(im)
            heights.append(im.height)
        masks.append(textcand.text_mask(rgb))
        ks.append(k)
    cands = textcand.candidates_from_masks(masks)
    strs = [strips(cands[i], ks[i], heights[i]) for i in range(n)]

    t1 = time.time()
    crops_dir = work_dir / "crops"
    crops_dir.mkdir(parents=True, exist_ok=True)
    plan: list[tuple[int, int, int]] = []   # (khung, y0, vị trí ảnh cắt)
    crop_paths: list[Path] = []
    reuse_of: dict[int, int] = {}           # khung -> khung nguồn dùng lại
    src_of: dict[int, int] = {}             # khung có dải -> khung thật sự được đọc (chính nó hoặc nguồn dùng lại)
    for i in range(n):
        if not strs[i]:
            continue
        if i - 1 in src_of:
            src = src_of[i - 1]
            if _same_text(masks[src], masks[i], strs[src], strs[i], ks[i]):
                reuse_of[i] = src
                src_of[i] = src
                continue
        src_of[i] = i
        with Image.open(frames[i]) as im:
            im = im.convert("RGB")
            for y0, y1 in strs[i]:
                pth = crops_dir / f"c_{i:05d}_{y0}.png"
                im.crop((0, y0, im.width, y1)).save(pth)
                plan.append((i, y0, len(crop_paths)))
                crop_paths.append(pth)
    if log:
        log(f"Quét nhanh: {n} khung → đọc {len({p[0] for p in plan})} khung ({len(crop_paths)} dải), "
            f"dùng lại {len(reuse_of)} khung, bỏ qua {sum(1 for s in strs if not s)} khung không có chữ.")
    t2 = time.time()
    res = ocr(crop_paths, 1.0, log) if crop_paths else []
    t3 = time.time()
    boxes: dict[int, list[dict]] = {}
    for (i, y0, ci) in plan:
        for b in res[ci].get("boxes", []):
            b = dict(b)
            b["y"] += y0
            boxes.setdefault(i, []).append(b)
    dets = []
    for i in range(n):
        src = reuse_of.get(i, i)
        dets.append({"t": round(t_first + i * interval, 3), "boxes": copy.deepcopy(boxes.get(src, []))})
    stats = dict(frames=n, read=len({p[0] for p in plan}), strips=len(crop_paths), reused=len(reuse_of),
                 sec_analyse=round(t1 - t0, 1), sec_crops=round(t2 - t1, 1), sec_ocr=round(t3 - t2, 1))
    shutil.rmtree(crops_dir, ignore_errors=True)
    return dets, stats
