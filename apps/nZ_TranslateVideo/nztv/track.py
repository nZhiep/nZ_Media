"""Theo dõi một vật (logo/chữ) chuyển động khắp màn hình để logo kênh che theo: sinh `Cover.path`.

Người dùng khoanh vật ở MỘT khung (thời điểm `t0`); từ đó dò sang hai phía thời gian bằng so khớp mẫu (OpenCV
`matchTemplate`) trên ảnh xám thu nhỏ: cửa sổ tìm quanh vị trí dự đoán (vị trí trước + vận tốc), mẫu được cập nhật chậm
để theo kịp thay đổi ánh sáng/góc nhìn. Khung nào khớp kém thì giữ theo quán tính; mất quá lâu thì dừng. Kết quả được làm
mượt rồi rút gọn (Ramer–Douglas–Peucker) thành vài mốc `[t, x, y, w, h]`.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import media, proc
from .project import Cover, Project

Log = Optional[Callable[[str], None]]

WORK_WIDTH = 400          # thu nhỏ khung về bề rộng này để dò (nhanh; vật che thường đủ lớn)
DEFAULT_FPS = 12.0
MATCH_OK = 0.55           # điểm khớp tối thiểu để tin vị trí mới
UPDATE_ABOVE = 0.80       # chỉ cập nhật mẫu khi khớp rất tốt
UPDATE_RATE = 0.15
MAX_SPAN_SEC = 60.0        # khoảng dò tối đa mỗi phía quanh khung xuất phát
MAX_LOST_SEC = 1.0        # mất vật liên tục quá lâu thì dừng theo dõi


def track_frames(frames: Sequence, idx0: int, box: tuple[float, float, float, float], fps: float,
                 max_lost_sec: float = MAX_LOST_SEC) -> list[dict]:
    """Dò vật qua chuỗi khung xám `frames` (mỗi khung `uint8 (h, w)`), bắt đầu ở khung `idx0` với hộp `box=(x,y,w,h)`.

    Trả danh sách `{"i", "x", "y", "w", "h", "score", "lost"}` theo THỨ TỰ khung, chỉ gồm các khung đã dò được
    (có thể ngắn hơn chuỗi nếu mất vật). Toạ độ cùng hệ với `frames`. Hàm thuần (chỉ cần cv2 + numpy)."""
    import cv2
    import numpy as np

    n = len(frames)
    x0, y0, bw, bh = (int(round(v)) for v in box)
    H, W = frames[idx0].shape[:2]
    bw, bh = max(4, min(bw, W)), max(4, min(bh, H))
    x0, y0 = max(0, min(x0, W - bw)), max(0, min(y0, H - bh))
    tmpl0 = frames[idx0][y0:y0 + bh, x0:x0 + bw].astype(np.float32)
    max_lost = max(1, int(round(max_lost_sec * fps)))

    def run(order: range) -> list[dict]:
        tmpl = tmpl0.copy()
        pos = (float(x0), float(y0))
        vel = (0.0, 0.0)
        lost = 0
        out: list[dict] = []
        for i in order:
            f = frames[i]
            pred = (pos[0] + vel[0], pos[1] + vel[1])
            r = max(0.8 * max(bw, bh), 24.0) + 1.5 * (abs(vel[0]) + abs(vel[1]))
            sx0, sy0 = int(max(0, pred[0] - r)), int(max(0, pred[1] - r))
            sx1, sy1 = int(min(W, pred[0] + bw + r)), int(min(H, pred[1] + bh + r))
            score, new = 0.0, None
            if sx1 - sx0 >= bw and sy1 - sy0 >= bh:
                res = cv2.matchTemplate(f[sy0:sy1, sx0:sx1].astype(np.float32), tmpl, cv2.TM_CCOEFF_NORMED)
                _, mx, _, loc = cv2.minMaxLoc(res)
                score, new = float(mx), (float(sx0 + loc[0]), float(sy0 + loc[1]))
            if new is not None and score >= MATCH_OK:
                vel = (0.6 * vel[0] + 0.4 * (new[0] - pos[0]), 0.6 * vel[1] + 0.4 * (new[1] - pos[1]))
                pos, lost = new, 0
                if score >= UPDATE_ABOVE:
                    nx, ny = int(round(pos[0])), int(round(pos[1]))
                    cur = f[ny:ny + bh, nx:nx + bw]
                    if cur.shape == tmpl.shape:
                        tmpl = (1 - UPDATE_RATE) * tmpl + UPDATE_RATE * cur.astype(np.float32)
            else:
                lost += 1
                if lost > max_lost:
                    break
                pos = (min(max(0.0, pred[0]), W - bw), min(max(0.0, pred[1]), H - bh))
                vel = (vel[0] * 0.8, vel[1] * 0.8)
            out.append({"i": i, "x": pos[0], "y": pos[1], "w": float(bw), "h": float(bh),
                        "score": round(score, 3), "lost": lost > 0})
        return out

    fwd = run(range(idx0, n))
    bwd = run(range(idx0 - 1, -1, -1)) if idx0 > 0 else []
    return list(reversed(bwd)) + fwd


def smooth(track: list[dict], win: int = 5) -> list[dict]:
    """Làm mượt vị trí bằng trung bình trượt (cửa sổ lẻ `win`), giữ nguyên các trường khác.

    Cửa sổ co dần ở hai đầu (đối xứng quanh từng điểm) nên chuyển động thẳng đều không bị kéo lệch ở mốc đầu/cuối."""
    if win < 3 or len(track) < 3:
        return track
    n, k = len(track), win // 2
    out = []
    for i, t in enumerate(track):
        ki = min(k, i, n - 1 - i)
        seg = track[i - ki:i + ki + 1]
        out.append({**t, "x": sum(s["x"] for s in seg) / len(seg), "y": sum(s["y"] for s in seg) / len(seg)})
    return out


def simplify(keys: list[list[float]], tol: float = 1.5) -> list[list[float]]:
    """Rút gọn đường đi `[[t,x,y,w,h], ...]` bằng Ramer–Douglas–Peucker theo sai số vị trí (pixel) khi nội suy theo THỜI GIAN."""
    if len(keys) <= 2:
        return keys

    def err(a, b, p) -> float:
        f = (p[0] - a[0]) / max(1e-9, b[0] - a[0])
        ex = abs(a[1] + (b[1] - a[1]) * f - p[1])
        ey = abs(a[2] + (b[2] - a[2]) * f - p[2])
        return max(ex, ey, abs(a[3] + (b[3] - a[3]) * f - p[3]), abs(a[4] + (b[4] - a[4]) * f - p[4]))

    keep = [False] * len(keys)
    keep[0] = keep[-1] = True
    stack = [(0, len(keys) - 1)]
    while stack:
        lo, hi = stack.pop()
        worst, wi = 0.0, -1
        for i in range(lo + 1, hi):
            e = err(keys[lo], keys[hi], keys[i])
            if e > worst:
                worst, wi = e, i
        if worst > tol and wi >= 0:
            keep[wi] = True
            stack += [(lo, wi), (wi, hi)]
    return [k for k, kp in zip(keys, keep) if kp]


def to_path(track: list[dict], t_first: float, fps: float, scale: float, tol: float = 1.5) -> list[list[float]]:
    """Đổi kết quả dò (toạ độ làm việc) về `[[t, x, y, w, h], ...]` ở toạ độ khung gốc, đã làm mượt và rút gọn."""
    sm = smooth(track)
    keys = [[round(t_first + t["i"] / fps, 3), round(t["x"] / scale, 1), round(t["y"] / scale, 1),
             round(t["w"] / scale, 1), round(t["h"] / scale, 1)] for t in sm]
    return simplify(keys, tol)


def read_gray_frames(video: str | Path, t_from: float, t_to: float, fps: float, width: int, height: int,
                     log: Log = None) -> list:
    """Giải mã `[t_from, t_to]` ở `fps`, thu nhỏ về `width x height`, ảnh xám -> danh sách mảng `uint8 (height, width)`."""
    import numpy as np

    cmd = [media.find_ffmpeg(), "-v", "error", "-ss", f"{t_from:.3f}", "-t", f"{max(0.1, t_to - t_from):.3f}", "-i", str(video),
           "-vf", f"fps={fps:g},scale={width}:{height}:flags=area", "-an", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    fs = width * height
    frames = []
    try:
        while True:
            proc.check()
            buf = p.stdout.read(fs)
            if len(buf) < fs:
                break
            frames.append(np.frombuffer(buf, dtype=np.uint8).reshape(height, width).copy())
    finally:
        p.stdout.close()
        p.kill() if p.poll() is None else None
        p.wait()
    return frames


def track_video(video: str | Path, vw: int, vh: int, box: tuple[int, int, int, int], t0: float, t_start: float,
                t_end: float, fps: float = DEFAULT_FPS, log: Log = None) -> tuple[list[list[float]], dict]:
    """Dò `box` (toạ độ khung gốc, hiện ở thời điểm `t0`) trong `[t_start, t_end]`. Trả `(path, thông tin)`.

    `path = [[t, x, y, w, h], ...]` (khung gốc); thông tin: `n_frames`, `lost_frames`, `t_first`, `t_last`."""
    scale = min(1.0, WORK_WIDTH / float(vw))
    ww, wh = max(8, int(round(vw * scale)) // 2 * 2), max(8, int(round(vh * scale)) // 2 * 2)
    sx, sy = ww / vw, wh / vh
    t_start, t_end = max(0.0, t_start), max(t_start + 0.2, t_end)
    t0 = min(max(t0, t_start), t_end)
    frames = read_gray_frames(video, t_start, t_end, fps, ww, wh, log)
    if len(frames) < 3:
        raise RuntimeError("Không giải mã được đủ khung hình để theo dõi.")
    idx0 = min(len(frames) - 1, max(0, int(round((t0 - t_start) * fps))))
    wbox = (box[0] * sx, box[1] * sy, max(4, box[2] * sx), max(4, box[3] * sy))
    if log:
        log(f"Theo dõi trên {len(frames)} khung ({fps:g} khung/giây, thu nhỏ {ww}x{wh})...")
    tr = track_frames(frames, idx0, wbox, fps)
    path = to_path(tr, t_start, fps, sx)
    # Bảo toàn đúng hộp người dùng khoanh ở khung gốc (không để làm tròn ở ảnh thu nhỏ làm lệch mốc xuất phát).
    info = {"n_frames": len(tr), "lost_frames": sum(1 for t in tr if t["lost"]),
            "t_first": path[0][0] if path else t0, "t_last": path[-1][0] if path else t0}
    return path, info


def track_cover(project: Project, cover_id: int, t0: float, fps: float = DEFAULT_FPS, log: Log = None) -> Cover:
    """Dò vật mà vùng che `cover_id` đang bao ở thời điểm `t0`, ghi `path` vào vùng (kiểu `logo`) và lưu dự án.

    Khoảng dò = `[start, end]` của vùng (kẹp trong video). Sau khi dò: `start/end` thu về đoạn dò được, `x,y,w,h` = mốc đầu."""
    c = next((c for c in project.covers if c.id == cover_id), None)
    if c is None:
        raise ValueError(f"Không có vùng che #{cover_id}")
    # Giới hạn ±MAX_SPAN_SEC quanh t0 để không nạp quá nhiều khung vào RAM với video dài (vùng mới vẽ mặc định cả video).
    t_start = max(0.0, c.start, t0 - MAX_SPAN_SEC)
    t_end = min(float(c.end), float(project.duration), t0 + MAX_SPAN_SEC)
    box = (c.x, c.y, c.w, c.h)
    if c.path:   # đã có đường đi: lấy hộp tại t0 theo đường cũ làm điểm xuất phát
        box = _box_at(c.path, t0) or box
    path, info = track_video(project.video, project.width, project.height, box, t0, t_start, t_end, fps, log)
    if not path:
        raise RuntimeError("Không dò được vật ở khung đã chọn (mẫu quá mờ hoặc đồng màu).")
    c.path = path
    c.mode = "logo"
    c.start, c.end = max(0.0, path[0][0]), min(path[-1][0] + 1.0 / fps, float(project.duration))
    c.x, c.y, c.w, c.h = (int(round(v)) for v in path[0][1:5])
    c.note = (c.note + " | " if c.note else "") + f"theo dõi {info['n_frames']} khung" + (
        f", {info['lost_frames']} khung mất dấu (kiểm tra)" if info["lost_frames"] else "")
    project.save()
    if log:
        log(f"✓ Vùng #{c.id}: {len(path)} mốc đường đi, {c.start:.2f}s→{c.end:.2f}s"
            + (f"; {info['lost_frames']} khung mất dấu" if info["lost_frames"] else ""))
    return c


def _box_at(path: list[list[float]], t: float) -> Optional[tuple[float, float, float, float]]:
    if not path:
        return None
    if t <= path[0][0]:
        return tuple(path[0][1:5])  # type: ignore[return-value]
    for a, b in zip(path, path[1:]):
        if a[0] <= t <= b[0]:
            f = (t - a[0]) / max(1e-9, b[0] - a[0])
            return tuple(a[k] + (b[k] - a[k]) * f for k in range(1, 5))  # type: ignore[return-value]
    return tuple(path[-1][1:5])  # type: ignore[return-value]
