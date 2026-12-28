"""Trích mặt nạ nét chữ (Stroke Mask) + mảnh nền sạch (Clean Plate) cho từng câu chữ Trung cứng.

Tận dụng trực tiếp `ocr_dets.json` và thư mục `frames/f_*.png` đã tách sẵn ở bước quét OCR (0 tốn giải mã video thêm):
- Chia nhỏ các vùng che dài (gom nhiều câu liên tiếp) về từng câu chữ Trung đồng nhất để mặt nạ theo thời gian sắc nét.
- Tách nét chữ không phụ thuộc màu chữ (trắng viền đen, đen viền trắng, vàng, đỏ...): dùng giao biên độ dốc theo thời gian
  (`min_t ||∇F_t||`) kết hợp độ ổn định màu theo thời gian và độ lệch so với nền cột trên/dưới — không ăn nhầm tường trắng tĩnh
  cũng như gạch/nước chuyển động.
- Tự tìm khung sạch gần nhất trước/sau câu thoại để lưu `clean_plate` khi nền khớp.
- Lưu cache tại `<video>.nztv/erase/manifest.json` + các ảnh PNG nhỏ `m_XXXX.png` (R8), `c_XXXX.png` (RGB).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Optional

from . import covers, env, media, proc
from .project import Cover, Project

Log = Optional[Callable[[str], None]]

INNER_PAD = 12
# Tăng khi đổi thuật toán mặt nạ để cache `erase/manifest.json` cũ bị bỏ và tính lại.
MANIFEST_VERSION = 6
# Vành đai ngoài hộp chữ có biên độ đổi theo thời gian (phân vị 90, thang 0..255) không quá mức này => coi là cảnh tĩnh.
STATIC_RING_RANGE = 14.0


@dataclass
class EraseRegion:
    start: float
    end: float
    x: int
    y: int
    w: int
    h: int
    mask: str               # đường dẫn tương đối trong project.dir, vd "erase/m_0001.png"
    clean: str = ""         # đường dẫn tương đối trong project.dir, vd "erase/c_0001.png" (rỗng nếu không có)
    thr_lo: float = 0.020   # ~5/255: MAD nền dưới ngưỡng này dùng 100% clean_plate
    thr_hi: float = 0.055   # ~14/255: MAD nền trên ngưỡng này dùng 100% push_pull


def _even_down(v: int) -> int:
    return max(0, v - (v % 2))


def _even_up(v: int, limit: int) -> int:
    v = min(limit, v + (v % 2))
    return v - (v % 2)


def padded_rect(x: int, y: int, w: int, h: int, W: int, H: int, pad: int = INNER_PAD) -> tuple[int, int, int, int]:
    """Mở rộng hộp thêm `pad` px mỗi cạnh (làm chẵn, nằm gọn trong khung W×H) để đủ điểm nền `mask == 0` quanh chữ."""
    x0 = _even_down(max(0, x - pad))
    y0 = _even_down(max(0, y - pad))
    x1 = _even_up(min(W, x + w + pad), W)
    y1 = _even_up(min(H, y + h + pad), H)
    rw = max(4, x1 - x0)
    rh = max(4, y1 - y0)
    if x0 + rw > W:
        x0 = max(0, _even_down(W - rw))
        rw = max(2, _even_down(W - x0))
    if y0 + rh > H:
        y0 = max(0, _even_down(H - rh))
        rh = max(2, _even_down(H - y0))
    return x0, y0, rw, rh


def _boxes_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int], pad: int = 4) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return not (ax + aw + pad <= bx or bx + bw + pad <= ax or ay + ah + pad <= by or by + bh + pad <= ay)


def _parse_hex_rgb(hex_color: str) -> tuple[int, int, int]:
    h = (hex_color or "#000000").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    if len(h) >= 6:
        try:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        except ValueError:
            pass
    return (0, 0, 0)


def _project_signature(project: Project) -> str:
    ocr_p = project.dir / "ocr_dets.json"
    ocr_stat = f"{ocr_p.stat().st_size}:{int(ocr_p.stat().st_mtime)}" if ocr_p.is_file() else "none"
    fdir = project.dir / "frames"
    n_frames = len(list(fdir.glob("f_*.png"))) if fdir.is_dir() else 0
    payload = {
        "v": MANIFEST_VERSION,
        "w": project.width,
        "h": project.height,
        "dur": round(float(project.duration), 3),
        "ocr": ocr_stat,
        "n_frames": n_frames,
        "pad": project.cover_pad(),
        "expand": project.cover_expand(),
        "covers": [
            (c.x, c.y, c.w, c.h, round(c.start, 3), round(min(c.end, 1e8), 3), c.mode, c.color, c.note, c.always, c.nopad, c.fixed_box)
            for c in project.covers
            if c.mode != "logo"
        ],
    }
    return hashlib.sha1(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def load_cached_regions(project: Project) -> list[EraseRegion] | None:
    """Đọc danh sách `EraseRegion` từ cache nếu chữ ký dự án còn khớp và đủ file ảnh."""
    mf = project.dir / "erase" / "manifest.json"
    if not mf.is_file():
        return None
    try:
        data = json.loads(mf.read_text(encoding="utf-8"))
        if data.get("sig") != _project_signature(project):
            return None
        regs = [EraseRegion(**r) for r in data.get("regions", [])]
        for r in regs:
            if not (project.dir / r.mask).is_file():
                return None
            if r.clean and not (project.dir / r.clean).is_file():
                return None
        return regs
    except Exception:
        return None


def _morph_max(arr2d, r: int):
    import numpy as np
    from PIL import Image, ImageFilter

    im = Image.fromarray(np.clip(arr2d, 0, 255).astype(np.uint8), mode="L")
    return np.asarray(im.filter(ImageFilter.MaxFilter(2 * r + 1)), dtype=np.float32)


def _morph_min(arr2d, r: int):
    import numpy as np
    from PIL import Image, ImageFilter

    im = Image.fromarray(np.clip(arr2d, 0, 255).astype(np.uint8), mode="L")
    return np.asarray(im.filter(ImageFilter.MinFilter(2 * r + 1)), dtype=np.float32)


def _stable_edges(stack, grads, strong: float = 24.0, min_dot: float = 0.75):
    """Điểm có biên mạnh ở ít nhất 60% số khung và hướng biên (dấu độ dốc độ sáng) nhất quán giữa các khung đó.

    Trả `bool (H, W)` hoặc `None` nếu quá ít khung (<3). Chữ mờ dần/hiện dần/gõ dần giữ nguyên vị trí và hướng biên, còn
    biên nền chuyển động đổi hướng hoặc không nằm yên một chỗ qua các khung.
    """
    import numpy as np

    K = stack.shape[0]
    if K < 3:
        return None
    lum = stack.mean(axis=3)
    gx = np.zeros_like(lum)
    gy = np.zeros_like(lum)
    gx[:, :, 1:-1] = lum[:, :, 2:] - lum[:, :, :-2]
    gy[:, 1:-1, :] = lum[:, 2:, :] - lum[:, :-2, :]
    mag = np.sqrt(gx * gx + gy * gy) + 1e-6
    ux, uy = gx / mag, gy / mag
    is_strong = np.stack([g >= strong for g in grads], axis=0) & (mag >= 6.0)
    n_strong = is_strong.sum(axis=0)
    sx = (ux * is_strong).sum(axis=0)
    sy = (uy * is_strong).sum(axis=0)
    norm = np.sqrt(sx * sx + sy * sy) + 1e-6
    mx, my = sx / norm, sy / norm
    dots = ux * mx[None] + uy * my[None]
    consistent = np.all(np.where(is_strong, dots >= min_dot, True), axis=0)
    need = max(2, int(np.ceil(0.6 * K)))
    return (n_strong >= need) & consistent


def build_stroke_mask(
    rois: list,
    inner_box: tuple[int, int, int, int],
    clean_roi=None,
):
    """Tách mặt nạ nét chữ `uint8 (H, W)` từ danh sách ảnh ROI `float32 (H, W, 3)` của cùng một câu thoại.

    `inner_box = (ix0, iy0, ix1, iy1)` là toạ độ hộp chữ sát bên trong ROI (phần ngoài `inner_box` là vành đai nền).
    """
    import numpy as np
    from PIL import Image, ImageFilter

    H, W, _ = rois[0].shape
    ix0, iy0, ix1, iy1 = inner_box
    ix0, iy0 = max(1, min(W - 2, ix0)), max(1, min(H - 2, iy0))
    ix1, iy1 = max(ix0 + 1, min(W - 1, ix1)), max(iy0 + 1, min(H - 1, iy1))

    stack = np.stack(rois, axis=0)  # (K, H, W, 3)
    K = stack.shape[0]

    # 1. Giao biên độ dốc không gian theo thời gian: nền chuyển động & tường phẳng tĩnh đều về ~0.
    grads = []
    for k in range(K):
        g_c = [_morph_max(stack[k, :, :, c], 1) - _morph_min(stack[k, :, :, c], 1) for c in range(3)]
        grads.append(np.maximum.reduce(g_c))
    g_min = np.minimum.reduce(grads)

    if K >= 2:
        t_range = np.max(np.max(stack, axis=0) - np.min(stack, axis=0), axis=2)
    else:
        t_range = np.zeros((H, W), dtype=np.float32)

    gate_box = np.zeros((H, W), dtype=np.float32)
    gx0, gy0 = max(1, ix0 - 2), max(1, iy0 - 2)
    gx1, gy1 = min(W - 1, ix1 + 2), min(H - 1, iy1 + 2)
    gate_box[gy0:gy1, gx0:gx1] = 1.0

    # Cảnh tĩnh quanh chữ (vành đai ngoài hộp chữ gần như không đổi theo thời gian): chữ mờ dần/hiện dần/gõ từng chữ làm
    # `min_t` bỏ sót nét và `t_range` loại nhầm nét đổi độ đậm. Khi nền tĩnh thì lấy HỢP nét theo thời gian, bỏ cổng t_range.
    ring = np.ones((H, W), dtype=bool)
    ring[iy0:iy1, ix0:ix1] = False
    static_scene = bool(K >= 2 and np.any(ring) and float(np.percentile(t_range[ring], 90)) <= STATIC_RING_RANGE)
    extra_seed = None
    if static_scene:
        g_use = np.maximum.reduce(grads)
        t_seed = t_close = np.ones((H, W), dtype=bool)
        t_core = np.ones((H, W), dtype=bool)
    else:
        # Nền động: chịu được khung nhiễu/nháy bằng biên độ thời gian loại ngoại lệ (`t_spread`).
        if K >= 5:
            s_stack = np.sort(stack, axis=0)
            t_spread = np.max(s_stack[-2] - s_stack[1], axis=2)
        elif K == 4:
            s_stack = np.sort(stack, axis=0)
            t_spread = np.minimum(
                np.max(s_stack[-1] - s_stack[1], axis=2),
                np.max(s_stack[-2] - s_stack[0], axis=2),
            )
        else:
            t_spread = t_range
        # Chịu được 1 khung thiếu nét (chữ vừa hiện) bằng cách lấy giá trị nhỏ thứ hai khi đủ khung mẫu.
        g_use = np.sort(np.stack(grads, axis=0), axis=0)[1] if K >= 4 else g_min
        t_seed, t_close, t_core = t_spread <= 48.0, t_spread <= 52.0, t_spread <= 42.0
        # Chữ mờ dần/hiện dần trên nền động có `t_range` lớn ở nét nhưng biên của nó đứng yên CÙNG HƯỚNG ở các khung;
        # biên của nền chuyển động thì đổi hướng/vị trí nên không qua phép thử này.
        stable = _stable_edges(stack, grads)
        if stable is not None:
            st255 = stable.astype(np.float32) * 255.0
            t_close = t_close | (_morph_max(st255, 2) > 127.0)
            t_core = t_core | (_morph_max(st255, 8) > 127.0)
            extra_seed = stable

    seed_ok = (g_use >= 24.0) & t_seed
    if extra_seed is not None:
        seed_ok = seed_ok | extra_seed
    seed = seed_ok.astype(np.float32) * 255.0 * gate_box
    closed = _morph_min(_morph_max(seed, 3), 3)
    if K >= 2:
        closed = np.where(t_close, closed, seed)

    # 2. Lấp lõi nét dày / chữ khép kín dựa trên nền theo từng cột (thích nghi nền nửa gạch / nửa nước).
    med = np.median(stack, axis=0)
    top_h = max(2, iy0)
    bot_y = min(H - 2, iy1)
    tb = np.concatenate([med[:top_h, :, :], med[bot_y:, :, :]], axis=0)
    col_bg = np.median(tb, axis=0)[None, :, :]
    col_mad = np.median(np.max(np.abs(tb - col_bg), axis=2), axis=0)[None, :] + 1.0
    if static_scene:
        color_dev = np.max(np.max(np.abs(stack - col_bg[None]), axis=3), axis=0)
    else:
        color_dev = np.max(np.abs(med - col_bg), axis=2)

    near_stroke = _morph_max(closed, 8) > 127.0
    core_fill = near_stroke & (color_dev > np.maximum(34.0, 2.8 * col_mad)) & t_core & (gate_box > 0.5)
    mask = np.where(core_fill, 255.0, closed)
    mask = _morph_min(_morph_max(mask, 2), 2)

    # 3. Nếu có khung sạch khớp cảnh tĩnh, kết hợp hiệu trực tiếp |med - clean| (bắt chính xác mọi màu chữ).
    if clean_roi is not None:
        if np.any(ring):
            ring_diff = float(np.mean(np.abs(med[ring] - clean_roi[ring])) / 255.0)
            if ring_diff < 0.045:
                # Hợp theo thời gian (không dùng `med`): chữ chỉ có mặt ở một vài khung mẫu (hiện/mờ/gõ dần) vẫn bị bắt.
                cdiff = np.max(np.max(np.abs(stack - clean_roi[None]), axis=3), axis=0) * gate_box
                clean_mask = _morph_min(_morph_max((cdiff >= 18.0).astype(np.float32) * 255.0, 2), 2)
                mask = np.where(np.maximum(mask * 0.5, clean_mask) >= 120.0, 255.0, 0.0)

    # 3b. Khôi phục đoạn ngang bị khuyết (nửa mask) khi nền động/chữ hiện dần/gõ từng chữ làm mất một phía dòng chữ.
    if (ix1 - ix0) >= 24 and (iy1 - iy0) >= 8:
        g_max = np.maximum.reduce(grads)
        max_dev = np.max(np.max(np.abs(stack - col_bg[None]), axis=3), axis=0)
        chunk_w = max(24, min(64, int((iy1 - iy0) * 1.5)))
        step = max(12, chunk_w // 2)
        starts = list(range(ix0, ix1, step))
        tail_s = max(ix0, ix1 - chunk_w)
        if not starts or starts[-1] != tail_s:
            starts.append(tail_s)
        recover_cols = np.zeros(W, dtype=bool)
        for cx0 in starts:
            cx1 = min(ix1, cx0 + chunk_w)
            if cx1 - cx0 < 12:
                continue
            strip_mask_cov = float(np.mean(mask[iy0:iy1, cx0:cx1] > 64.0))
            strip_edge_cov = float(np.mean(g_max[iy0:iy1, cx0:cx1] >= 32.0))
            ring_col_parts = []
            if iy0 > 0:
                ring_col_parts.append(g_max[:iy0, cx0:cx1])
            if iy1 < H:
                ring_col_parts.append(g_max[iy1:, cx0:cx1])
            ring_edge_cov = (
                float(np.mean(np.concatenate(ring_col_parts, axis=0) >= 32.0))
                if ring_col_parts
                else 0.0
            )
            if strip_mask_cov < 0.06 and (
                (strip_edge_cov >= 0.08 and strip_edge_cov > ring_edge_cov * 1.25 + 0.03)
                or strip_edge_cov >= 0.14
            ):
                sx0 = max(gx0, cx0 - 2)
                sx1 = min(gx1, cx1 + 2)
                recover_cols[sx0:sx1] = True
        if np.any(recover_cols):
            gate_strip = np.zeros((H, W), dtype=np.float32)
            gate_strip[gy0:gy1, recover_cols] = 1.0
            dev_ok = max_dev > np.maximum(34.0, 2.5 * col_mad)
            rec_raw = (g_max >= 26.0) | ((g_max >= 18.0) & dev_ok)
            rec_seed = rec_raw.astype(np.float32) * 255.0 * gate_strip
            rec_closed = _morph_min(_morph_max(rec_seed, 3), 3)
            rec_core = (_morph_max(rec_closed, 6) > 127.0) & dev_ok & (gate_strip > 0.5)
            rec_fill = np.where(rec_core, 255.0, rec_closed)
            rec_fill = _morph_min(_morph_max(rec_fill, 2), 2)
            mask = np.maximum(mask, rec_fill)

    # 4. Chốt chặn an toàn: nếu chữ quá mờ không lên đủ biên (<1.5% hộp chữ), phủ mềm cả hộp chữ để không sót chữ Trung.
    inner_area = max(1, (iy1 - iy0) * (ix1 - ix0))
    active_ratio = float(np.sum(mask[iy0:iy1, ix0:ix1] > 64.0)) / inner_area
    if active_ratio < 0.015:
        fallback = np.zeros((H, W), dtype=np.float32)
        fallback[iy0:iy1, ix0:ix1] = 255.0
        feathered = Image.fromarray(fallback.astype(np.uint8), mode="L").filter(ImageFilter.GaussianBlur(radius=3.5))
        return np.asarray(feathered, dtype=np.uint8)

    # 5. Giãn 2px + làm mềm biên 1.3px để nuốt trọn rìa khử răng cưa.
    dilated = _morph_max(mask, 2)
    feathered = Image.fromarray(np.clip(dilated, 0, 255).astype(np.uint8), mode="L").filter(
        ImageFilter.GaussianBlur(radius=1.3)
    )
    m = np.clip(np.asarray(feathered, dtype=np.float32) * 1.25, 0.0, 255.0)
    return m.astype(np.uint8)


def push_pull_inpaint(roi_rgb, mask_u8, levels: int = 6):
    """Bản tham chiếu NumPy khớp công thức với kernel HLSL 6 tầng `erase_roi` trên GPU."""
    import numpy as np
    from PIL import Image

    m = (mask_u8.astype(np.float32) / 255.0)[..., None]
    valid = (mask_u8 < 32).astype(np.float32)[..., None]
    c0, a0 = roi_rgb * valid, valid

    pyr_c, pyr_a = [c0], [a0]
    for _ in range(levels):
        cp, ap = pyr_c[-1], pyr_a[-1]
        H, W, _ = cp.shape
        if H <= 2 and W <= 2:
            break
        if H % 2 == 1:
            cp = np.concatenate([cp, cp[-1:]], axis=0)
            ap = np.concatenate([ap, ap[-1:]], axis=0)
        if W % 2 == 1:
            cp = np.concatenate([cp, cp[:, -1:]], axis=1)
            ap = np.concatenate([ap, ap[:, -1:]], axis=1)
        pyr_c.append(0.25 * (cp[0::2, 0::2] + cp[1::2, 0::2] + cp[0::2, 1::2] + cp[1::2, 1::2]))
        pyr_a.append(0.25 * (ap[0::2, 0::2] + ap[1::2, 0::2] + ap[0::2, 1::2] + ap[1::2, 1::2]))

    mean_rgb = np.sum(c0, axis=(0, 1), keepdims=True) / np.maximum(np.sum(a0, axis=(0, 1), keepdims=True), 1.0)
    cur_rgb = np.where(pyr_a[-1] > 1e-4, pyr_c[-1] / np.maximum(pyr_a[-1], 1e-4), mean_rgb)
    for lvl in range(len(pyr_c) - 2, -1, -1):
        H, W, _ = pyr_c[lvl].shape
        up_rgb = np.stack([
            np.asarray(
                Image.fromarray(np.clip(cur_rgb[:, :, ch], 0, 255).astype(np.uint8), mode="L").resize((W, H), Image.BILINEAR),
                dtype=np.float32,
            )
            for ch in range(3)
        ], axis=2)
        ak, ck = pyr_a[lvl], pyr_c[lvl]
        w_known = np.clip(ak * 2.0, 0.0, 1.0)
        cur_rgb = w_known * (ck / np.maximum(ak, 1e-4)) + (1.0 - w_known) * up_rgb
    return np.clip(roi_rgb * (1.0 - m) + cur_rgb * m, 0, 255)


def hybrid_erase_numpy(roi_rgb, mask_u8, clean_roi=None, thr_lo: float = 0.020, thr_hi: float = 0.055):
    """Xóa chữ 2 tầng (bản NumPy dùng cho kiểm thử offline & xem trước)."""
    import numpy as np

    pp = push_pull_inpaint(roi_rgb, mask_u8, levels=6)
    if clean_roi is None:
        return pp
    if thr_lo >= 1.0:
        w_clean = 1.0
    else:
        bg = mask_u8 < 16
        if int(np.sum(bg)) < 24:
            w_clean = 0.0
        else:
            mad = float(np.mean(np.abs(roi_rgb[bg] - clean_roi[bg])) / 255.0)
            denom = max(1e-5, thr_hi - thr_lo)
            w_clean = float(np.clip((thr_hi - mad) / denom, 0.0, 1.0))
    m = (mask_u8.astype(np.float32) / 255.0)[..., None]
    fill = pp * (1.0 - w_clean) + clean_roi * w_clean
    return np.clip(roi_rgb * (1.0 - m) + fill * m, 0, 255)


def _sentence_spans_for_cover(
    c: Cover,
    dets: list[dict],
    interval: float,
    W: int,
    H: int,
    pad: tuple[float, float] = (0.0, 0.0),
    end_cap: float = 1e9,
    box_pad: int = 6,
) -> list[dict]:
    """Tách một `Cover` (có thể gộp 5-10 câu liên tiếp) thành danh sách từng câu đồng nhất chữ.

    `pad=(trước, sau)`: nới thời gian của câu đầu/câu cuối (chỗ chữ hiện ra từ khoảng trống / biến mất). `c.always`: không tách
    theo câu — một đoạn duy nhất từ `c.start` đến `c.end`, mặt nạ gộp từ mọi lần OCR thấy chữ trong vùng.
    `box_pad`: số pixel nới ngang mỗi bên cho hộp chữ OCR (dọc nới tối đa `min(box_pad, max(4, bh // 5))`) để giữ trọn viền/bóng chữ.

    Mỗi phần tử trả về: `{"indices": [i0, ...], "start": float, "end": float, "box": (x, y, w, h)}`.
    """
    def _expand_span_box(box: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        bx, by, bw, bh = box
        px = max(0, int(box_pad))
        py = min(px, max(4, bh // 5)) if px > 0 else 0
        x0 = max(0, bx - px)
        y0 = max(0, by - py)
        x1 = min(W, bx + bw + px)
        y1 = min(H, by + bh + py)
        return (x0, y0, max(2, x1 - x0), max(2, y1 - y0))

    c_rect = (c.x, c.y, c.w, c.h)
    hits: list[tuple[int, float, str, tuple[int, int, int, int]]] = []
    for idx, d in enumerate(dets):
        t = float(d.get("t", idx * interval))
        if t < c.start - interval * 0.6 or t > c.end + interval * 0.6:
            continue
        matched = []
        for b in d.get("boxes", []):
            if b.get("score", 1.0) < 0.25:
                continue
            txt = str(b.get("text", "")).strip()
            if not txt:
                continue
            bx = (int(b["x"]), int(b["y"]), int(b["w"]), int(b["h"]))
            if _boxes_overlap(c_rect, bx, pad=6):
                matched.append((bx, txt))
        if not matched:
            continue
        matched.sort(key=lambda it: (round(it[0][1] / max(1, it[0][3])), it[0][0]))
        joined = "".join(it[1] for it in matched)
        x0 = min(it[0][0] for it in matched)
        y0 = min(it[0][1] for it in matched)
        x1 = max(it[0][0] + it[0][2] for it in matched)
        y1 = max(it[0][1] + it[0][3] for it in matched)
        hits.append((idx, t, joined, (max(0, x0), max(0, y0), min(W, x1) - max(0, x0), min(H, y1) - max(0, y0))))

    if not hits:
        return []

    if c.always:
        x0 = max(0, min(h[3][0] for h in hits)); y0 = max(0, min(h[3][1] for h in hits))
        x1 = min(W, max(h[3][0] + h[3][2] for h in hits)); y1 = min(H, max(h[3][1] + h[3][3] for h in hits))
        return [{"indices": [h[0] for h in hits], "start": round(max(0.0, c.start), 3),
                 "end": round(min(float(c.end), end_cap), 3), "box": _expand_span_box((x0, y0, x1 - x0, y1 - y0))}]

    groups: list[dict] = []
    for idx, t, txt, bx in hits:
        if groups and (t - groups[-1]["last_t"] <= interval * 1.6) and covers.similar(covers.vote_text(groups[-1]["votes"]), txt, thr=0.72):
            g = groups[-1]
            g["indices"].append(idx)
            g["last_t"] = t
            g["votes"].append(txt)
            gx0, gy0, gw, gh = g["box"]
            nx0, ny0 = min(gx0, bx[0]), min(gy0, bx[1])
            nx1, ny1 = max(gx0 + gw, bx[0] + bx[2]), max(gy0 + gh, bx[1] + bx[3])
            g["box"] = (nx0, ny0, nx1 - nx0, ny1 - ny0)
        else:
            groups.append({
                "indices": [idx],
                "first_t": t,
                "last_t": t,
                "votes": [txt],
                "box": bx,
            })

    spans: list[dict] = []
    for g in groups:
        # Mẫu OCR cách nhau `interval`: chữ có thể đã hiện sớm hơn khung đầu tiên bắt được (hoặc tắt muộn hơn khung cuối)
        # tới gần `interval` giây. Nới đủ 1 `interval` mỗi đầu (đã khép chồng/khe với câu kề ở bên dưới) để không lộ chữ Trung.
        s_t = max(0.0, c.start - interval * 0.5, round(g["first_t"] - interval, 3))
        e_t = min(c.end + interval * 0.5, round(g["last_t"] + interval, 3))
        if e_t <= s_t:
            e_t = s_t + max(0.1, interval * 0.5)
        spans.append({"indices": g["indices"], "start": s_t, "end": e_t, "box": _expand_span_box(g["box"])})

    # Khép khe hở nhỏ giữa 2 câu sát nhau trong cùng 1 vùng che để không lọt 1-2 khung chữ Trung lúc chuyển câu.
    for a, b in zip(spans, spans[1:]):
        if a["end"] > b["start"]:
            mid = round((a["end"] + b["start"]) * 0.5, 3)
            a["end"] = b["start"] = mid
        elif b["start"] - a["end"] <= interval * 0.55:
            mid = round((a["end"] + b["start"]) * 0.5, 3)
            a["end"] = b["start"] = mid
    if spans and not c.nopad:
        spans[0]["start"] = round(max(0.0, spans[0]["start"] - pad[0]), 3)
        for a, b in zip(spans, spans[1:]):
            if b["start"] - a["end"] > 1e-6:
                orig_a, orig_b = a["end"], b["start"]
                na = round(orig_a + pad[1], 3)
                nb = round(orig_b - pad[0], 3)
                if na > nb:
                    mid = round(max(orig_a, min(orig_b, (na + nb) * 0.5)), 3)
                    a["end"] = b["start"] = mid
                else:
                    a["end"] = na
                    b["start"] = nb
        spans[-1]["end"] = round(min(end_cap, spans[-1]["end"] + pad[1]), 3)
    return spans


def _cover_exceeds_ocr(c: Cover, spans: list[dict], box_pad: int = 6) -> bool:
    """Trả True nếu hộp `c` lớn hơn rõ rệt so với hợp mọi hộp OCR bắt được bên trong nó
    (phòng dự án cũ đã kéo tay mở rộng hộp trước khi có cờ `fixed_box=True`)."""
    if not spans:
        return True
    ux0 = min(sp["box"][0] for sp in spans)
    uy0 = min(sp["box"][1] for sp in spans)
    ux1 = max(sp["box"][0] + sp["box"][2] for sp in spans)
    uy1 = max(sp["box"][1] + sp["box"][3] for sp in spans)
    v_lim = max(14, box_pad + 8, int(0.22 * c.h))
    h_lim = max(40, box_pad + 24, int(0.15 * c.w))
    return (
        (uy0 - c.y) > v_lim
        or ((c.y + c.h) - uy1) > v_lim
        or (ux0 - c.x) > h_lim
        or ((c.x + c.w) - ux1) > h_lim
    )


def _clean_candidates(
    cand_indices: list[int],
    dets: list[dict],
    load_roi_fn,
    num_frames: int,
    rect: tuple[int, int, int, int],
    inner_box: tuple[int, int, int, int],
    med_roi,
):
    """Các khung không có chữ (theo OCR) đè lên `rect` trong lân cận câu thoại, xếp theo độ khớp viền với `med_roi`."""
    import numpy as np

    _, _, w, h = rect
    ix0, iy0, ix1, iy1 = inner_box
    ring = np.ones((h, w), dtype=bool)
    ring[iy0:iy1, ix0:ix1] = False
    if not np.any(ring):
        return []

    found: list[tuple[float, int, object]] = []
    for order, idx in enumerate(cand_indices):
        if idx < 0 or idx >= num_frames or idx >= len(dets):
            continue
        # Bỏ qua nếu khung này có bất kỳ hộp chữ nào giao với rect
        dirty = False
        for b in dets[idx].get("boxes", []):
            if b.get("score", 1.0) < 0.2:
                continue
            bx = (int(b["x"]), int(b["y"]), int(b["w"]), int(b["h"]))
            if _boxes_overlap(rect, bx, pad=2):
                dirty = True
                break
        if dirty:
            continue
        croi = load_roi_fn(idx, rect)
        if croi is None:
            continue
        mad = float(np.mean(np.abs(med_roi[ring] - croi[ring])) / 255.0)
        found.append((mad, order, croi))

    # Chỉ giữ khung nền lân cận thực sự cùng cảnh (MAD < ~18/255); khớp nhất trước, hòa thì khung gần câu hơn.
    found.sort(key=lambda it: (round(it[0], 4), it[1]))
    return [croi for mad, _, croi in found if mad < 0.070][:3]


def _find_best_clean_roi(cand_indices, dets, load_roi_fn, num_frames, rect, inner_box, med_roi):
    """Khung nền sạch khớp nhất (hoặc `None`)."""
    cands = _clean_candidates(cand_indices, dets, load_roi_fn, num_frames, rect, inner_box, med_roi)
    return cands[0] if cands else None


def _edge_map(arr):
    """Biên độ dốc 3x3 (max-min mỗi kênh, lấy kênh lớn nhất) của ảnh `float32 (H, W, 3)`."""
    import numpy as np

    return np.maximum.reduce([_morph_max(arr[:, :, c], 1) - _morph_min(arr[:, :, c], 1) for c in range(3)])


def plate_has_text(plate, med_roi, mask_u8, inner_box) -> bool:
    """Phát hiện mảnh nền sạch thực ra vẫn còn chữ (OCR bỏ sót chữ ở khung được chọn làm nền sạch).

    - Ở các điểm nét chữ, nền sạch phải KHÁC rõ khung có chữ; nếu gần như giống nhau thì nó chứa đúng chữ đó.
    - Mật độ biên trong hộp chữ không được dày bất thường so với vành đai nền quanh (chữ khác/hiện dở).
    """
    import numpy as np

    sel = mask_u8 > 127
    if int(sel.sum()) < 24:
        return False
    if float(np.mean(np.abs(plate[sel] - med_roi[sel]))) < 10.0:
        return True
    H, W = mask_u8.shape
    ix0, iy0, ix1, iy1 = inner_box
    ring = np.ones((H, W), dtype=bool)
    ring[max(0, iy0):max(0, iy1), max(0, ix0):max(0, ix1)] = False
    g = _edge_map(plate)
    box = ~ring
    inner_e = float(np.mean(g[box] >= 24.0))
    ring_e = float(np.mean(g[ring] >= 24.0)) if np.any(ring) else 0.0
    if inner_e > 3.0 * ring_e + 0.08:
        return True
    # Kiểm tra theo từng đoạn ngang để phát hiện nền sạch bị dính nửa dòng chữ cũ.
    if ix1 - ix0 >= 48:
        n_chunks = min(4, max(2, (ix1 - ix0) // 32))
        span_w = ix1 - ix0
        for ci in range(n_chunks):
            cx0 = ix0 + (span_w * ci) // n_chunks
            cx1 = ix0 + (span_w * (ci + 1)) // n_chunks
            if cx1 <= cx0:
                continue
            sel_c = sel[iy0:iy1, cx0:cx1]
            if int(sel_c.sum()) >= 16:
                p_c = plate[iy0:iy1, cx0:cx1][sel_c]
                m_c = med_roi[iy0:iy1, cx0:cx1][sel_c]
                if float(np.mean(np.abs(p_c - m_c))) < 12.0:
                    return True
            c_inner_e = float(np.mean(g[iy0:iy1, cx0:cx1] >= 24.0))
            ring_parts = []
            if iy0 > 0:
                ring_parts.append(g[:iy0, cx0:cx1])
            if iy1 < H:
                ring_parts.append(g[iy1:, cx0:cx1])
            c_ring_e = float(np.mean(np.concatenate(ring_parts, axis=0) >= 24.0)) if ring_parts else 0.0
            if c_inner_e > 3.0 * max(ring_e, c_ring_e) + 0.10:
                return True
    return False


def _sample_indices(idxs: list[int]) -> list[int]:
    """Tối đa 7 khung mẫu trải đều trong câu (tính nhanh mà vẫn loại sạch nền động)."""
    if len(idxs) > 7:
        step_k = max(1, len(idxs) // 7)
        return idxs[::step_k][:6] + [idxs[-1]]
    return list(idxs)


TRANSITION_MARGIN = 0.10        # nửa độ rộng đoạn dùng mặt nạ HỢP quanh ranh giới đã đo chính xác (giây, ~3 khung)
ROW_GAP_FRAC = 0.15             # hai hộp chữ cùng hàng nếu cách nhau ngang không quá tỉ lệ này của bề rộng khung


ROW_MAX_GROW = 1.6              # chiều cao hàng tối đa = hệ số này × hộp cao nhất trong hàng (chặn nối dây chuyền)
ROW_H_RATIO = 1.8               # chỉ gộp hộp có chiều cao cùng cỡ: hộp cao nhất ≤ hệ số này × hộp thấp nhất trong hàng


def cluster_rows(boxes: list[tuple[int, int, int, int]], width: int,
                 times: list[tuple[float, float]] | None = None) -> list[int]:
    """Gom các hộp chữ `(x, y, w, h)` thành HÀNG, trả chỉ số hàng (0..n-1) của từng hộp.

    Hộp vào một hàng khi chồng nhau theo chiều dọc ≥50% với dải của hàng, và dải hàng sau khi nới không cao quá
    `ROW_MAX_GROW` × hộp cao nhất (KHÔNG nối dây chuyền: dải 0,9 -> 1,0 -> 1,1 ... sẽ không bị gộp thành một cột dọc cả
    khung hình). Hai hộp cùng hiện một lúc (theo `times`; không có `times` coi như cùng lúc) còn phải cách nhau ngang
    ≤ `ROW_GAP_FRAC` bề rộng khung, nếu không là hai khối chữ khác nhau.
    """
    n = len(boxes)
    order = sorted(range(n), key=lambda i: boxes[i][1] + boxes[i][3] / 2.0)
    rows: list[dict] = []
    out = [0] * n
    for i in order:
        x, y, w, h = boxes[i]
        best, best_ov = None, 0.0
        for r in rows:
            ov = min(y + h, r["y1"]) - max(y, r["y0"])
            if ov < 0.5 * min(h, r["y1"] - r["y0"]):
                continue
            maxh = max(r["maxh"], h)
            if maxh > ROW_H_RATIO * min(r["minh"], h):
                continue   # dòng phụ đề (cao ~100px) không gộp với khối chữ cao hơn nhiều (màn hình chat, bảng...)
            if max(y + h, r["y1"]) - min(y, r["y0"]) > ROW_MAX_GROW * maxh:
                continue
            # Khoảng cách ngang tới KHỐI chữ đang hiện cùng lúc của hàng (hợp trục ngang của các hộp đó).
            sim = [j for j in r["members"]
                   if times is None or not (times[i][1] <= times[j][0] or times[j][1] <= times[i][0])]
            if sim:
                ux0 = min(boxes[j][0] for j in sim)
                ux1 = max(boxes[j][0] + boxes[j][2] for j in sim)
                if max(ux0 - (x + w), x - ux1) > ROW_GAP_FRAC * width:
                    continue
            if ov > best_ov:
                best, best_ov = r, ov
        if best is None:
            best = {"y0": y, "y1": y + h, "maxh": h, "minh": h, "members": []}
            rows.append(best)
        best["y0"], best["y1"] = min(best["y0"], y), max(best["y1"], y + h)
        best["maxh"] = max(best["maxh"], h)
        best["minh"] = min(best["minh"], h)
        best["members"].append(i)
        out[i] = rows.index(best)
    return out


def refine_boundary(frames, fps: float, t0: float, med_a, mask_a, med_b, mask_b):
    """Thời điểm CHÍNH XÁC (giây) chữ đổi từ câu A sang câu B, đo từ chuỗi khung ROI `frames (n, h, w, 3)` lấy ở `fps`.

    Mỗi khung được so với ảnh trung vị của A và của B ở những điểm nét chữ mà hai câu khác nhau rõ; khung nào giống B hơn
    thì thuộc B. Tìm điểm chuyển duy nhất (A…A B…B) ít sai nhất. Trả `None` nếu cửa sổ không có đủ cả hai trạng thái hoặc
    kết quả lộn xộn (cảnh đổi, chữ tắt rồi mới hiện...).
    """
    import numpy as np

    n = len(frames)
    if n < 6:
        return None
    a = med_a.astype(np.float32)
    b = med_b.astype(np.float32)
    P = ((mask_a > 127) | (mask_b > 127)) & (np.max(np.abs(a - b), axis=2) > 40.0)
    if int(P.sum()) < 30:
        return None
    d = np.empty(n, dtype=np.float32)
    for i in range(n):
        f = frames[i]
        d[i] = float(np.mean(np.abs(f[P] - a[P])) - np.mean(np.abs(f[P] - b[P])))   # >0: giống B hơn
    label = d > 0
    best_k, best_err = None, n + 1
    for k in range(2, n - 1):
        err = int(np.sum(label[:k])) + int(np.sum(~label[k:]))
        if err < best_err:
            best_k, best_err = k, err
    if best_k is None or best_err > 0.2 * n:
        return None
    if not (float(np.median(d[:best_k])) < 0.0 < float(np.median(d[best_k:]))):
        return None
    return t0 + best_k / fps


def _grab_roi_frames(video: str, rect: tuple[int, int, int, int], t0: float, t1: float, fps: float):
    """Giải mã riêng vùng `rect` của video trong `[t0, t1]` ở `fps` (ffmpeg crop) -> `float32 (n, h, w, 3)` hoặc `None`."""
    import numpy as np

    rx, ry, rw, rh = rect
    if t1 - t0 < 0.3 or rw < 4 or rh < 4:
        return None
    cmd = [
        media.find_ffmpeg(), "-v", "error", "-threads", "1", "-ss", f"{t0:.3f}", "-t", f"{t1 - t0:.3f}", "-i", str(video),
        "-vf", f"crop={rw}:{rh}:{rx}:{ry},fps={fps:g}", "-an", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    try:
        rc, raw = proc.run_bytes(cmd, timeout=30.0)
    except proc.Cancelled:
        raise
    except Exception:
        return None
    if rc != 0:
        return None
    fs = rw * rh * 3
    n = len(raw) // fs
    if n < 6:
        return None
    return np.frombuffer(raw[:n * fs], dtype=np.uint8).reshape(n, rh, rw, 3).astype(np.float32)


def _merge_simultaneous_in_row(sents: list[dict], interval: float) -> list[dict]:
    """Gộp các đoạn chồng thời gian trong CÙNG hàng (4 dòng hiện cùng lúc) thành mặt nạ hợp trên từng khoảng thời gian.

    Tránh để `_split_row_at_boundaries` hiểu nhầm các dòng đồng thời là "câu A đổi sang câu B" rồi cắt đôi mỗi dòng.
    """
    import numpy as np

    if len(sents) <= 1:
        return sents
    ordered = sorted(sents, key=lambda s: (s["start"], s["end"]))
    clusters: list[list[dict]] = []
    cur: list[dict] = [ordered[0]]
    cur_end = ordered[0]["end"]
    for s in ordered[1:]:
        if s["start"] < cur_end - interval * 0.6:
            cur.append(s)
            cur_end = max(cur_end, s["end"])
        else:
            clusters.append(cur)
            cur = [s]
            cur_end = s["end"]
    clusters.append(cur)

    out: list[dict] = []
    for cl in clusters:
        if len(cl) == 1:
            out.append(cl[0])
            continue
        pts_raw = sorted({float(s["start"]) for s in cl} | {float(s["end"]) for s in cl})
        pts: list[float] = []
        for p in pts_raw:
            if not pts or p - pts[-1] > 1e-3:
                pts.append(p)
        for t0, t1 in zip(pts, pts[1:]):
            if t1 - t0 <= 1.0 / 60.0:
                continue
            act = [s for s in cl if s["start"] <= t0 + 1e-3 and s["end"] >= t1 - 1e-3]
            if not act:
                continue
            if len(act) == 1:
                out.append({**act[0], "start": round(t0, 3), "end": round(t1, 3), "_from_overlap": True})
            else:
                u_mask = np.maximum.reduce([a["mask"] for a in act])
                clean = act[0]["clean"] if all(a["clean"] is act[0]["clean"] for a in act) else None
                out.append({
                    **act[0],
                    "start": round(t0, 3),
                    "end": round(t1, 3),
                    "mask": u_mask,
                    "clean": clean,
                    "_from_overlap": True,
                })
    return out


def _merge_overlapping_erase_items(items: list[dict], W: int, H: int) -> list[dict]:
    """Hợp nhất các vùng xóa (`thr[0] < 1.0`) chồng nhau cả không gian lẫn thời gian thành 1 mặt nạ chung.

    Khi 4 vùng xóa đặt sát/chồng nhau cùng bật một lúc, chạy riêng lẻ từng vùng có thể khiến vành đai lấy mẫu nền
    của vùng này ăn vào chữ của vùng kia; hợp mặt nạ trên khung bao chung giúp cả 4 dòng xóa cùng lúc và né nhau.
    """
    import numpy as np

    solid = [it for it in items if it["thr"][0] >= 1.0]
    erase_it = [it for it in items if it["thr"][0] < 1.0]
    n = len(erase_it)
    if n <= 1:
        return items

    def overlap_st(a: dict, b: dict) -> bool:
        if a["start"] >= b["end"] - 1.0 / 60.0 or b["start"] >= a["end"] - 1.0 / 60.0:
            return False
        ax, ay, aw, ah = a["rect"]
        bx, by, bw, bh = b["rect"]
        return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah

    seen = [False] * n
    merged: list[dict] = []
    for i in range(n):
        if seen[i]:
            continue
        comp_idx: list[int] = []
        stack = [i]
        seen[i] = True
        while stack:
            u = stack.pop()
            comp_idx.append(u)
            for v in range(n):
                if not seen[v] and overlap_st(erase_it[u], erase_it[v]):
                    seen[v] = True
                    stack.append(v)
        if len(comp_idx) == 1:
            merged.append(erase_it[comp_idx[0]])
            continue
        comp = [erase_it[k] for k in comp_idx]
        pts_raw = sorted({float(it["start"]) for it in comp} | {float(it["end"]) for it in comp})
        pts: list[float] = []
        for p in pts_raw:
            if not pts or p - pts[-1] > 1e-3:
                pts.append(p)
        for t0, t1 in zip(pts, pts[1:]):
            if t1 - t0 <= 1.0 / 60.0:
                continue
            act = [it for it in comp if it["start"] <= t0 + 1e-3 and it["end"] >= t1 - 1e-3]
            if not act:
                continue
            if len(act) == 1:
                merged.append({**act[0], "start": round(t0, 3), "end": round(t1, 3)})
                continue
            ux0 = _even_down(max(0, min(it["rect"][0] for it in act)))
            uy0 = _even_down(max(0, min(it["rect"][1] for it in act)))
            ux1 = _even_up(max(it["rect"][0] + it["rect"][2] for it in act), W)
            uy1 = _even_up(max(it["rect"][1] + it["rect"][3] for it in act), H)
            uw, uh = max(2, ux1 - ux0), max(2, uy1 - uy0)
            u_mask = np.zeros((uh, uw), dtype=np.uint8)
            for it in act:
                rx, ry, rw, rh = it["rect"]
                dx, dy = rx - ux0, ry - uy0
                u_mask[dy:dy + rh, dx:dx + rw] = np.maximum(u_mask[dy:dy + rh, dx:dx + rw], it["mask"])
            same_rect = all(it["rect"] == (ux0, uy0, uw, uh) for it in act)
            clean = act[0]["clean"] if (same_rect and all(it["clean"] is act[0]["clean"] for it in act)) else None
            merged.append({
                "start": round(t0, 3),
                "end": round(t1, 3),
                "rect": (ux0, uy0, uw, uh),
                "mask": u_mask,
                "clean": clean,
                "thr": act[0]["thr"],
            })
    return solid + merged


def _split_row_at_boundaries(sents: list[dict], project: Project, interval: float, refine: bool, log: Log) -> list[dict]:
    """Các câu CÙNG HÀNG (cùng hình chữ nhật) xếp theo thời gian -> vùng xóa: câu riêng + vùng chuyển dùng mặt nạ HỢP.

    Ở mỗi ranh giới câu A -> B: đo thời điểm đổi chính xác song song trên nhiều luồng (nếu giải mã được video),
    rồi quanh đó một đoạn ngắn dùng mask = hợp mask(A) và mask(B) để không sót nét chữ cũ dù thời điểm đo lệch vài khung.
    Không đo được thì dùng đoạn rộng hơn (± nửa khoảng mẫu OCR)."""
    import os
    from concurrent.futures import ThreadPoolExecutor, as_completed
    import numpy as np

    sents = _merge_simultaneous_in_row(sents, interval)
    n = len(sents)
    cuts: list = [None] * (n - 1)   # (tb, w) cho cặp (i, i+1)
    fps = min(60.0, max(10.0, float(project.fps or 30.0)))
    to_refine: list[tuple[int, float]] = []
    for i in range(n - 1):
        a, b = sents[i], sents[i + 1]
        if a.get("_from_overlap") or b.get("_from_overlap"):
            continue  # các lát cắt từ vùng chồng thời gian giữ nguyên mốc chính xác, không cắt đôi
        if b["start"] - a["end"] > interval * 0.6 or b["start"] < a["end"] - interval * 0.6:
            continue  # có khoảng trống không chữ hoặc hai đoạn chồng nhau: không phải đổi câu nối tiếp tại chỗ
        tb0 = (a["end"] + b["start"]) / 2.0
        cuts[i] = (tb0, interval * 0.65)
        if refine:
            to_refine.append((i, tb0))

    if refine and to_refine:
        dur = float(project.duration)

        def _refine_one(idx: int, tb0: float):
            proc.check()
            a, b = sents[idx], sents[idx + 1]
            t0 = max(0.0, tb0 - 0.6)
            t1 = min(dur, tb0 + 0.6)
            frames = _grab_roi_frames(project.video, a["rect"], t0, t1, fps)
            if frames is not None:
                got = refine_boundary(frames, fps, t0, a["med"], a["mask"], b["med"], b["mask"])
                if got is not None and a["start"] < got < b["end"]:
                    return idx, (got, TRANSITION_MARGIN)
            return idx, None

        total = len(to_refine)
        workers = min(8, os.cpu_count() or 4, total)
        done = 0
        if workers <= 1:
            for idx, tb0 in to_refine:
                _, res = _refine_one(idx, tb0)
                if res is not None:
                    cuts[idx] = res
                done += 1
                if log and (done % 10 == 0 or done == total):
                    log(f"Ranh giới {done}/{total} chỗ đổi")
        else:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(_refine_one, idx, tb0) for idx, tb0 in to_refine]
                try:
                    for fut in as_completed(futs):
                        idx, res = fut.result()
                        if res is not None:
                            cuts[idx] = res
                        done += 1
                        if log and (done % 10 == 0 or done == total):
                            log(f"Ranh giới {done}/{total} chỗ đổi")
                except proc.Cancelled:
                    for f in futs:
                        f.cancel()
                    raise

    out: list[dict] = []
    for i, s in enumerate(sents):
        lo = s["start"]
        hi = s["end"]
        # Ranh giới đã đo thì NÓ quyết định (không còn bị chặn bởi mốc chia đôi cũ giữa hai mẫu OCR, vốn có thể lệch tới 0,25 s).
        if i > 0 and cuts[i - 1] is not None:
            lo = cuts[i - 1][0] + cuts[i - 1][1]
        if i < n - 1 and cuts[i] is not None:
            hi = cuts[i][0] - cuts[i][1]
        if hi - lo > 1.0 / 60.0:
            out.append({**s, "start": round(lo, 3), "end": round(hi, 3)})
        if i < n - 1 and cuts[i] is not None:
            tb, w = cuts[i]
            b = sents[i + 1]
            u0, u1 = tb - w, tb + w
            if u1 - u0 > 1.0 / 60.0:
                out.append({
                    "start": round(u0, 3), "end": round(u1, 3), "rect": s["rect"],
                    "mask": np.maximum(s["mask"], b["mask"]),
                    "clean": s["clean"] if s["clean"] is not None else b["clean"],
                    "thr": s["thr"],
                })
    return out


def _build_in_process(project: Project, log: Log = None, refine: bool = True) -> list[EraseRegion]:
    from collections import OrderedDict
    import numpy as np
    from PIL import Image, ImageFilter

    proc.check()
    W, H = int(project.width), int(project.height)
    edir = project.dir / "erase"
    edir.mkdir(parents=True, exist_ok=True)
    for old in edir.glob("*.png"):
        old.unlink(missing_ok=True)

    dets: list[dict] = []
    frames: list[Path] = []
    interval = 0.5
    roi_origin: tuple[int, int] | None = None
    ocr_p = project.dir / "ocr_dets.json"
    fdir = project.dir / "frames"
    if ocr_p.is_file() and fdir.is_dir():
        try:
            od = json.loads(ocr_p.read_text(encoding="utf-8"))
            cand_dets = od.get("dets", [])
            cand_frames = sorted(fdir.glob("f_*.png"))
            if cand_dets and len(cand_dets) == len(cand_frames):
                dets = cand_dets
                frames = cand_frames
                interval = float(od.get("interval") or 0.5)
                if od.get("roi"):   # quét vùng tập trung: ảnh trong frames/ chỉ là hình chữ nhật này của khung gốc
                    roi_origin = (int(od["roi"][0]), int(od["roi"][1]))
        except Exception:
            dets, frames = [], []

    # Cache tối đa 16 khung hình gần nhất trong RAM để không giải mã lặp lại cùng 1 PNG khi tìm clean_plate.
    frame_lru: OrderedDict[int, tuple[object, int]] = OrderedDict()

    def load_roi(idx: int, rect: tuple[int, int, int, int]):
        rx, ry, rw, rh = rect
        cached = frame_lru.get(idx)
        if cached is None:
            with Image.open(frames[idx]) as im:
                im_rgb = im.convert("RGB")
                y_off = roi_origin[1] if roi_origin else H - im_rgb.height
            frame_lru[idx] = (im_rgb, y_off)
            if len(frame_lru) > 16:
                frame_lru.popitem(last=False)
        else:
            frame_lru.move_to_end(idx)
            im_rgb, y_off = cached
        cy0 = ry - y_off
        cx0 = rx - (roi_origin[0] if roi_origin else 0)
        if cy0 < 0 or cy0 + rh > im_rgb.height or cx0 < 0 or cx0 + rw > im_rgb.width:
            return None
        return np.asarray(im_rgb.crop((cx0, cy0, cx0 + rw, cy0 + rh)), dtype=np.float32)

    end_cap = round(max(float(project.duration) + 1.0, 1.0), 3)
    pad = project.cover_pad()
    box_pad = max(6, project.cover_expand())
    # Mỗi phần tử: start/end, rect (x,y,w,h), mask uint8 (h,w), clean uint8 (h,w,3) | None, thr (lo,hi).
    items: list[dict] = []
    jobs: list[dict] = []   # câu thoại chờ dựng mặt nạ (sau khi đã biết hình chữ nhật chuẩn của hàng)

    for c in project.covers:
        proc.check()
        cx, cy, cw, ch = max(0, min(c.x, W - 2)), max(0, min(c.y, H - 2)), max(2, c.w), max(2, c.h)
        cw, ch = min(cw, W - cx), min(ch, H - cy)
        c_start = round(max(0.0, float(c.start)), 3)
        c_end = round(min(float(c.end), end_cap), 3)
        if c_end <= c_start:
            continue
        if not (c.nopad or c.always):      # nới thời gian chung (bỏ qua vùng đã chọn bỏ nới / luôn hiện)
            c_start = round(max(0.0, c_start - pad[0]), 3)
            c_end = round(min(c_end + pad[1], end_cap) if c.end < 1e8 else c_end, 3)

        if c.mode == "logo":
            continue   # dán logo kênh lên trên (overlays), không cần mặt nạ xóa
        is_auto = c.note.startswith("tự phát hiện")
        # Vùng người dùng tự vẽ (hoặc vùng chọn cố định `fixed_box`) chọn kiểu `solid` -> giữ đúng ô tô màu phẳng trên GPU.
        if c.mode == "solid" and (not is_auto or c.fixed_box):
            rx, ry, rw, rh = padded_rect(cx, cy, cw, ch, W, H, pad=0)
            rgb = _parse_hex_rgb(c.color)
            items.append({
                "start": c_start, "end": c_end, "rect": (rx, ry, rw, rh),
                "mask": np.full((rh, rw), 255, dtype=np.uint8),
                "clean": np.broadcast_to(np.array(rgb, dtype=np.uint8), (rh, rw, 3)).copy(),
                "thr": (2.0, 3.0),
            })
            continue

        # Vùng chọn cố định (`fixed_box`): giữ nguyên toàn bộ hộp đã khoanh & khoảng thời gian, không co lại theo hộp OCR.
        # Dùng mặt nạ biên mềm cả hộp + vành đai nền 12px để Push-Pull 6 tầng vá mượt mà (không sót chữ nhỏ / font lạ).
        if not c.fixed_box and c.note != "thủ công":
            # Với vùng tự phát hiện OCR hoặc kiểu erase/blur/delogo không cố định: ưu tiên tách mặt nạ nét chữ theo từng câu.
            spans = _sentence_spans_for_cover(c, dets, interval, W, H, pad=pad, end_cap=end_cap, box_pad=box_pad) if (dets and frames) else []
            if spans and not _cover_exceeds_ocr(c, spans, box_pad=box_pad):
                jobs.extend({"sp": sp} for sp in spans)
                continue

        # Dự phòng (vùng blur/delogo/erase thủ công hoặc không còn thư mục frames):
        # tạo mặt nạ chữ nhật biên mềm bên trong hộp + vành đai nền 12px để Push-Pull 6 tầng nội suy mượt từ viền quanh.
        rx, ry, rw, rh = padded_rect(cx, cy, cw, ch, W, H, pad=INNER_PAD)
        m_arr = np.zeros((rh, rw), dtype=np.uint8)
        ix0, iy0 = max(0, cx - rx), max(0, cy - ry)
        ix1, iy1 = min(rw, cx - rx + cw), min(rh, cy - ry + ch)
        m_arr[iy0:iy1, ix0:ix1] = 255
        m_im = Image.fromarray(m_arr, mode="L").filter(ImageFilter.GaussianBlur(radius=2.5))
        m_boost = np.clip(np.asarray(m_im, dtype=np.float32) * 1.2, 0.0, 255.0).astype(np.uint8)
        items.append({
            "start": c_start, "end": c_end, "rect": (rx, ry, rw, rh),
            "mask": m_boost, "clean": None, "thr": (0.020, 0.055),
        })

    # Gom các câu cùng HÀNG chữ (trên toàn video) về MỘT hình chữ nhật chuẩn = hợp hộp mọi câu trong hàng (câu dài nhất):
    # vùng xóa không còn co theo câu ngắn nên không để lại hai đầu chữ dài cũ khi đổi câu. Chữ ở chỗ khác = hàng khác.
    if jobs:
        row_of = cluster_rows([j["sp"]["box"] for j in jobs], W, [(j["sp"]["start"], j["sp"]["end"]) for j in jobs])
        row_rect: dict[int, tuple[int, int, int, int]] = {}
        for j, r in zip(jobs, row_of):
            bx, by, bw, bh = j["sp"]["box"]
            ux0, uy0, ux1, uy1 = row_rect.get(r, (bx, by, bx + bw, by + bh))
            row_rect[r] = (min(ux0, bx), min(uy0, by), max(ux1, bx + bw), max(uy1, by + bh))
        # Khung quét có thể đã bị cắt phần trên (chỉ quét dải dưới): hình chữ nhật phải nằm trong phần khung có thật.
        with Image.open(frames[0]) as im0:
            x_min = roi_origin[0] if roi_origin else 0
            y_min = roi_origin[1] if roi_origin else max(0, H - im0.height)
            x_max, y_max = x_min + im0.width, y_min + im0.height

        def clamp_rect(rc: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
            x0, y0, w0, h0 = rc
            if y0 < y_min:
                h0 -= y_min - y0
                y0 = y_min
            if x0 < x_min:
                w0 -= x_min - x0
                x0 = x_min
            w0, h0 = min(w0, x_max - x0), min(h0, y_max - y0)
            return x0, y0, max(2, w0 - w0 % 2), max(2, h0 - h0 % 2)

        for r, (ux0, uy0, ux1, uy1) in list(row_rect.items()):
            row_rect[r] = clamp_rect(padded_rect(ux0, uy0, ux1 - ux0, uy1 - uy0, W, H, pad=INNER_PAD))
        dropped = 0
        by_row: dict[int, list[dict]] = {}
        n_jobs = len(jobs)
        for ji, (j, r) in enumerate(zip(jobs, row_of), 1):
            proc.check()
            sp = j["sp"]
            bx, by, bw, bh = sp["box"]
            rect = row_rect[r]
            rx, ry, rw, rh = rect
            idxs = sp["indices"]
            sample = _sample_indices(idxs)
            rois = [x for i in sample if (x := load_roi(i, rect)) is not None]
            if not rois:
                # Không đọc được ảnh theo hình chữ nhật chuẩn của hàng: thử riêng hộp của câu này, rồi cùng lắm tô mềm
                # cả hộp. Tuyệt đối không bỏ im lặng một câu (chữ Trung sẽ còn nguyên trên video xuất).
                rect = clamp_rect(padded_rect(bx, by, bw, bh, W, H, pad=INNER_PAD))
                rx, ry, rw, rh = rect
                rois = [x for i in sample if (x := load_roi(i, rect)) is not None]
            if not rois:
                dropped += 1
                m_arr = np.full((rh, rw), 255, dtype=np.uint8)
                by_row.setdefault(r, []).append({
                    "start": sp["start"], "end": sp["end"], "rect": rect, "mask": m_arr,
                    "med": np.zeros((rh, rw, 3), dtype=np.uint8), "clean": None, "thr": (0.020, 0.055),
                })
                continue
            inner_box = (bx - rx, by - ry, bx - rx + bw, by - ry + bh)
            med_roi = np.median(np.stack(rois, axis=0), axis=0)
            i_first, i_last = idxs[0], idxs[-1]
            cand_clean = (
                list(range(i_first - 1, max(-1, i_first - 7), -1))
                + list(range(i_last + 1, min(len(frames), i_last + 7)))
            )
            clean_roi = None
            mask_u8 = None
            for cand in _clean_candidates(cand_clean, dets, load_roi, len(frames), rect, inner_box, med_roi):
                m_try = build_stroke_mask(rois, inner_box, clean_roi=cand)
                # Khung "sạch" vẫn còn chữ (OCR bỏ sót) -> bỏ, thử ứng viên kế tiếp.
                if not plate_has_text(cand, med_roi, m_try, inner_box):
                    clean_roi, mask_u8 = cand, m_try
                    break
            if mask_u8 is None:
                mask_u8 = build_stroke_mask(rois, inner_box)
            by_row.setdefault(r, []).append({
                "start": sp["start"], "end": sp["end"], "rect": rect, "mask": mask_u8,
                "med": np.clip(med_roi, 0, 255).astype(np.uint8),
                "clean": None if clean_roi is None else np.clip(clean_roi, 0, 255).astype(np.uint8),
                "thr": (0.020, 0.055),
            })
            if log and (ji % 20 == 0 or ji == n_jobs):
                log(f"Mặt nạ {ji}/{n_jobs} câu")
        if dropped and log:
            log(f"! {dropped} câu không đọc được ảnh để tách nét chữ — đã che cả hộp chữ thay thế.")
        for r, sents in by_row.items():
            items.extend(_split_row_at_boundaries(sents, project, interval, refine, log))

    items = _merge_overlapping_erase_items(items, W, H)

    regions: list[EraseRegion] = []
    written: dict[int, str] = {}   # id(mảng) -> đường dẫn: vùng chuyển dùng chung ảnh với câu kề thì chỉ ghi một lần
    seq = 0

    def _save(arr, mode: str, prefix: str) -> str:
        nonlocal seq
        key = id(arr)
        if key not in written:
            seq += 1
            rel = f"erase/{prefix}_{seq:04d}.png"
            Image.fromarray(arr, mode=mode).save(project.dir / rel)
            written[key] = rel
        return written[key]

    for it in sorted(items, key=lambda i: (i["start"], i["end"])):
        rx, ry, rw, rh = it["rect"]
        m_rel = _save(it["mask"], "L", "m")
        c_rel = "" if it["clean"] is None else _save(it["clean"], "RGB", "c")
        regions.append(EraseRegion(
            start=it["start"], end=it["end"], x=rx, y=ry, w=rw, h=rh,
            mask=m_rel, clean=c_rel, thr_lo=it["thr"][0], thr_hi=it["thr"][1],
        ))

    sig = _project_signature(project)
    mf = edir / "manifest.json"
    mf.write_text(
        json.dumps({"version": MANIFEST_VERSION, "sig": sig, "regions": [asdict(r) for r in regions]}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    if log and regions:
        n_clean = sum(1 for r in regions if r.clean)
        log(f"Đã chuẩn bị {len(regions)} mặt nạ xóa chữ ({n_clean} vùng có mảnh nền sạch).")
    return regions


def prepare_erase_regions(project: Project, force: bool = False, log: Log = None, refine: bool = True) -> list[EraseRegion]:
    """Chuẩn bị (hoặc đọc cache) danh sách `EraseRegion` cho toàn dự án."""
    if not any(c.mode != "logo" for c in project.covers):
        return []
    if not force:
        cached = load_cached_regions(project)
        if cached is not None:
            return cached
    try:
        from . import nzm_scan

        dets, iv = [], 0.2
        cache = project.dir / "ocr_dets.json"
        if cache.is_file():
            try:
                cd = json.loads(cache.read_text(encoding="utf-8"))
                dets = list(cd.get("dets") or [])
                iv = float(cd.get("interval") or 0.2)
            except Exception:
                pass
        if nzm_scan.build_erase_masks(project, _project_signature(project), dets=dets, interval=iv, refine=refine, log=log):
            cached = load_cached_regions(project)
            if cached is not None:
                return cached
    except Exception:
        pass
    try:
        import numpy  # noqa: F401
        import PIL  # noqa: F401

        return _build_in_process(project, log=log, refine=refine)
    except ImportError:
        # Dự phòng nếu app chạy từ môi trường Python tối giản chưa có numpy/PIL: gọi Python dùng chung của hệ thống.
        py = env.require_python("PIL", "numpy")
        root = str(Path(__file__).resolve().parents[1])
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from nztv.project import Project; from nztv import erase; "
            "p = Project.load(sys.argv[2]); "
            "erase._build_in_process(p, log=lambda m: print(m, flush=True))"
        )
        rc, tail = proc.stream([str(py), "-c", code, root, project.video], env=proc.clean_env(), log=log)
        if rc != 0:
            raise RuntimeError("Không tạo được mặt nạ xóa chữ:\n" + "\n".join(tail[-6:]))
        cached = load_cached_regions(project)
        return cached or []
