"""Tìm nhanh VÙNG CÓ THỂ LÀ CHỮ CHỒNG (phụ đề/tiêu đề cứng) bằng điểm ảnh, không cần OCR.

Chữ chồng lên video có thân sáng/vàng rực kèm viền tối, và đứng yên qua nhiều khung liền nhau. Mỗi khung ta đánh dấu
điểm "thân chữ nằm sát viền tối", giữ lại điểm còn nguyên ở khung kề bên, nối chúng thành dòng rồi trả về các hộp dòng.
Bước này chỉ để GIỚI HẠN vùng cần OCR (đọc chữ trên ảnh cắt nhỏ thay vì cả khung), không quyết định cuối cùng.
"""
from __future__ import annotations

import numpy as np

WORK_W = 540               # phân tích trên ảnh rộng 540px
BODY_V = 190               # thân chữ trắng: sáng hơn mức này
DARK_V = 70                # viền tối: tối hơn mức này
OUTLINE_R = 2              # viền nằm trong bán kính này (px ở ảnh làm việc) quanh thân chữ
JOIN_W = 21                # nối chữ cái thành dòng (nở ngang)
MIN_H, MAX_H = 8, 260      # chiều cao hợp lệ (px ở ảnh làm việc; cao tới mức một khối nhiều dòng)
MIN_ASPECT = 1.0           # rộng ≥ 1.0 × cao (loại cột dọc; vẫn nhận câu hai ký tự như “？？”)
MIN_FILL = 0.06            # tỷ lệ điểm chữ trong hộp dòng


def text_mask(rgb_small: np.ndarray) -> np.ndarray:
    """Mặt nạ điểm "thân chữ sát viền tối" của một khung (ảnh RGB uint8, đã thu nhỏ)."""
    import cv2

    r, g, b = (rgb_small[..., i].astype(np.int16) for i in range(3))
    v = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    white = mn >= BODY_V                                    # trắng/xám sáng
    yellow = (r >= 200) & (g >= 170) & (b <= 120)           # vàng rực (phụ đề vàng)
    vivid = (v >= 200) & ((v - mn) >= 110)                  # màu rực khác (đỏ, cam, xanh lá...)
    body = (white | yellow | vivid).astype(np.uint8)
    dark = (v <= DARK_V).astype(np.uint8)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * OUTLINE_R + 1, 2 * OUTLINE_R + 1))
    near_dark = cv2.dilate(dark, k)
    return (body & near_dark).astype(np.uint8)


def line_boxes(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Nối các điểm chữ thành hộp dòng `(x,y,w,h)` (toạ độ ảnh làm việc), lọc theo cỡ/tỷ lệ/độ đặc."""
    import cv2

    joined = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_RECT, (JOIN_W, 5)))
    n, _, stats, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
    out = []
    for i in range(1, n):
        x, y, w, h, _a = stats[i]
        if not (MIN_H <= h <= MAX_H) or w < MIN_ASPECT * h:
            continue
        fill = float(mask[y:y + h, x:x + w].sum()) / (w * h)
        if fill >= MIN_FILL:
            out.append((int(x), int(y), int(w), int(h)))
    return out


def small_rgb(img, work_w: int = WORK_W) -> tuple[np.ndarray, float]:
    """Ảnh PIL → mảng RGB thu nhỏ rộng `work_w` và hệ số phóng K (toạ độ ảnh gốc = toạ độ nhỏ × K)."""
    from PIL import Image

    k = img.width / work_w
    return np.asarray(img.convert("RGB").resize((work_w, max(1, round(img.height / k))), Image.BILINEAR)), k


def candidates_from_masks(masks: list[np.ndarray]) -> list[list[tuple[int, int, int, int]]]:
    """Hộp dòng ứng viên cho mỗi khung từ danh sách mặt nạ `text_mask`. Điểm chữ phải còn ở khung trước HOẶC sau
    (đứng yên); kết quả của khung i hợp với khung i±1 để một khung bị nén rớt không làm hụt."""
    import cv2

    res = []
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    for i, m in enumerate(masks):
        keep = m if len(masks) == 1 else np.zeros_like(m)
        for j in (i - 1, i + 1):
            if len(masks) > 1 and 0 <= j < len(masks):
                keep |= (m & cv2.dilate(masks[j], k))
        res.append(line_boxes(keep))
    return [sum((res[j] for j in (i - 1, i, i + 1) if 0 <= j < len(res)), []) for i in range(len(res))]


def candidates(frames_rgb: list[np.ndarray]) -> list[list[tuple[int, int, int, int]]]:
    """Như `candidates_from_masks` nhưng nhận thẳng các khung RGB đã thu nhỏ."""
    return candidates_from_masks([text_mask(f) for f in frames_rgb])
