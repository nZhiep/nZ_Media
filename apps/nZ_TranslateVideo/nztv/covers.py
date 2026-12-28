"""Tìm chữ Trung cứng trong hình (OCR) và gom thành các vùng che có khoảng thời gian."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Callable, Optional

from . import proc, env, media
from .project import Cover, Project, expand_rect

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
Log = Optional[Callable[[str], None]]
_CJK = re.compile(r"[一-鿿㐀-䶿]")


def crop_y(height: int, top: float) -> int:
    """Số pixel cắt ở trên (làm chẵn để ffmpeg/yuv420 không lỗi). Hàm thuần."""
    return max(0, int(height * top) // 2 * 2)


def has_cjk(text: str) -> bool:
    return bool(_CJK.search(text))


def _overlap_1d(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def same_band(a: tuple, b: tuple, y_thr: float = 0.5) -> bool:
    """Hai hộp (x,y,w,h) có cùng 'dải' chữ không: trùng dọc đủ nhiều VÀ có giao hoặc kề nhau theo chiều ngang.

    Phụ đề đổi câu thì độ rộng đổi, nên không dùng IoU thuần.
    """
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    y = _overlap_1d(ay, ay + ah, by, by + bh) / max(1.0, min(ah, bh))
    gap_x = max(bx - (ax + aw), ax - (bx + bw), 0)
    return y >= y_thr and gap_x <= max(aw, bw) * 0.5


def _union(a: tuple, b: tuple) -> tuple:
    x0, y0 = min(a[0], b[0]), min(a[1], b[1])
    x1, y1 = max(a[0] + a[2], b[0] + b[2]), max(a[1] + a[3], b[1] + b[3])
    return (x0, y0, x1 - x0, y1 - y0)


STRONG_SCORE = 0.95


def cluster_boxes(dets: list[dict], interval: float, frame_w: int, frame_h: int, min_hits: int = 2,
                  max_gap_factor: float = 1.6, pad: int = 6, min_score: float = 0.5,
                  only_cjk: bool = True) -> list[Cover]:
    """Gom các phát hiện chữ theo thời gian thành vùng che.

    dets: [{"t": giây, "boxes": [{"x","y","w","h","text","score"}]}]. Hàm thuần.
    """
    tracks: list[dict] = []
    for d in sorted(dets, key=lambda d: d["t"]):
        t = float(d["t"])
        for b in d.get("boxes", []):
            if b.get("score", 1.0) < min_score or not str(b.get("text", "")).strip():
                continue
            if only_cjk and not has_cjk(str(b["text"])):
                continue
            box = (int(b["x"]), int(b["y"]), int(b["w"]), int(b["h"]))
            # Chữ chồng lên video (thân trắng/vàng + viền tối) và OCR rất chắc: chỉ thấy một lần cũng đáng che
            # (câu rất ngắn hoặc bị mẫu OCR bỏ lỡ một nhịp), không phải nhiễu.
            strong = bool(b.get("ov")) and b.get("score", 0.0) >= STRONG_SCORE
            for tr in tracks:
                if t - tr["times"][-1] <= interval * max_gap_factor and same_band(tr["box"], box):
                    tr["box"] = _union(tr["box"], box)
                    if t != tr["times"][-1]:
                        tr["times"].append(t)
                    tr["hits"] += 1
                    tr["strong"] = tr["strong"] or strong
                    break
            else:
                tracks.append({"box": box, "times": [t], "hits": 1, "strong": strong})
    covers: list[Cover] = []
    for tr in tracks:
        if tr["hits"] < min_hits and not tr["strong"]:
            continue
        x, y, w, h = tr["box"]
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(frame_w, x + w + pad), min(frame_h, y + h + pad)
        covers.append(Cover(id=len(covers) + 1, x=x0, y=y0, w=x1 - x0, h=y1 - y0,
                            start=round(max(0.0, tr["times"][0] - interval / 2), 3),
                            end=round(tr["times"][-1] + interval / 2, 3), note="tự phát hiện (OCR)"))
    return covers


def in_subtitle_band(c: Cover, frame_h: int, band_from: float = 0.55) -> bool:
    return c.y + c.h / 2 >= frame_h * band_from


def filter_scope(found: list[Cover], frame_h: int, scope: str = "bottom") -> list[Cover]:
    """scope='bottom': chỉ giữ vùng nằm ở dải phụ đề phía dưới (bỏ watermark/tiêu đề ở góc & trên); 'all': giữ tất cả."""
    if scope in ("all", "every"):
        return found
    return [c for c in found if in_subtitle_band(c, frame_h)]


def _image_height(path) -> int:
    from PIL import Image

    with Image.open(path) as im:
        return im.size[1]


def sample_color(img_path: str | Path, x: int, y: int, w: int, h: int, ring: int = 4) -> str:
    """Màu nền quanh vùng (trung vị từng kênh trên vành đai ngoài hộp), dạng #rrggbb."""
    from PIL import Image

    im = Image.open(img_path).convert("RGB")
    W, H = im.size
    pts: list[tuple[int, int, int]] = []
    x0, y0, x1, y1 = max(0, x - ring), max(0, y - ring), min(W, x + w + ring), min(H, y + h + ring)
    for yy in range(y0, y1):
        for xx in list(range(x0, x1)) if (yy < y or yy >= y + h) else list(range(x0, x)) + list(range(x + w, x1)):
            if 0 <= xx < W:
                pts.append(im.getpixel((xx, yy)))
    if not pts:
        return "#000000"
    med = [sorted(p[c] for p in pts)[len(pts) // 2] for c in range(3)]
    return "#%02x%02x%02x" % tuple(med)


def border_stddev(img_path: str | Path, x: int, y: int, w: int, h: int, ring: int = 4) -> float:
    """Độ lệch chuẩn độ sáng của vành đai quanh vùng: lớn = nền nhiều chi tiết (ô màu phẳng sẽ lộ, nên làm mờ)."""
    from PIL import Image

    im = Image.open(img_path).convert("L")
    W, H = im.size
    vals = []
    x0, y0, x1, y1 = max(0, x - ring), max(0, y - ring), min(W, x + w + ring), min(H, y + h + ring)
    for yy in range(y0, y1):
        for xx in range(x0, x1):
            if yy < y or yy >= y + h or xx < x or xx >= x + w:
                vals.append(im.getpixel((xx, yy)))
    if len(vals) < 2:
        return 0.0
    m = sum(vals) / len(vals)
    return (sum((v - m) ** 2 for v in vals) / len(vals)) ** 0.5


def _norm(t: str) -> str:
    return re.sub(r"[\s\W_]+", "", t)


def similar(a: str, b: str, thr: float = 0.75) -> bool:
    import difflib

    a, b = _norm(a), _norm(b)
    return bool(a and b) and difflib.SequenceMatcher(None, a, b).ratio() >= thr


def vote_text(texts: list[str]) -> str:
    """Chọn bản OCR đúng nhất của một câu: bản xuất hiện nhiều khung nhất (đa số thắng lỗi nhận nhầm 1 khung); hòa → bản dài nhất."""
    from collections import Counter

    cnt = Counter(t.strip() for t in texts)
    return max(cnt, key=lambda t: (cnt[t], len(t)))


def subtitle_text(boxes: list[dict], frame_w: int = 0, tol: float = 0.06) -> str:
    """Chữ phụ đề của một khung: gom hộp theo dòng (trên→dưới), mỗi dòng đọc trái→phải. Phụ đề căn GIỮA khung và các mảnh của
    một dòng nằm SÁT nhau; chữ lạc (chữ chạy ngang ở mép, logo, bảng hiệu trong cảnh) thì lệch tâm hoặc cách xa — nếu để dính vào
    câu, câu đổi từng khung và sinh ra các câu lặp một phần. Nên: nối từ hộp chính ra hai bên chỉ qua khoảng hở nhỏ, rồi bỏ dòng
    lệch tâm (luôn giữ ít nhất dòng rộng nhất). Không biết bề rộng khung (`frame_w`=0) thì giữ nguyên mọi hộp. Hàm thuần."""
    if not boxes:
        return ""
    cy = lambda b: b["y"] + b["h"] / 2  # noqa: E731
    lines: list[list[dict]] = []
    for b in sorted(boxes, key=cy):
        if lines and abs(cy(b) - sum(cy(x) for x in lines[-1]) / len(lines[-1])) <= (0.35 if frame_w > 0 else 0.7) * max(b["h"], 1):
            lines[-1].append(b)
        else:
            lines.append([b])
    for ln in lines:
        ln.sort(key=lambda b: b["x"])
    if frame_w > 0:
        kept = []
        for ln in lines:
            i = max(range(len(ln)), key=lambda k: ln[k]["w"] * ln[k].get("score", 1.0))
            lo = hi = i
            while lo > 0 and ln[lo]["x"] - (ln[lo - 1]["x"] + ln[lo - 1]["w"]) <= 0.8 * max(ln[lo]["h"], ln[lo - 1]["h"]):
                lo -= 1
            while hi < len(ln) - 1 and ln[hi + 1]["x"] - (ln[hi]["x"] + ln[hi]["w"]) <= 0.8 * max(ln[hi]["h"], ln[hi + 1]["h"]):
                hi += 1
            kept.append(ln[lo:hi + 1])
        def off(ln):
            return abs((ln[0]["x"] + ln[-1]["x"] + ln[-1]["w"]) / 2 - frame_w / 2) / frame_w
        centered = [ln for ln in kept if off(ln) <= tol]
        lines = centered or [max(kept, key=lambda ln: sum(b["w"] for b in ln))]
    return "".join("".join(str(b["text"]).strip() for b in ln) for ln in lines)


def subtitle_segments(dets: list[dict], interval: float, frame_h: int, band: tuple[float, float] = (0.55, 1.0),
                      min_score: float = 0.5, min_chars: int = 2, frame_w: int = 0) -> list[dict]:
    """Dựng danh sách câu phụ đề cứng từ kết quả OCR: ở mỗi khung lấy chữ Trung nằm trong dải dưới (trên→dưới, trái→phải),
    các khung liên tiếp có chữ giống nhau gộp thành 1 câu. Trả [{start,end,text}]. Hàm thuần."""
    lo, hi = frame_h * band[0], frame_h * band[1]
    frames: list[tuple[float, str]] = []
    for d in sorted(dets, key=lambda d: d["t"]):
        bs = [b for b in d.get("boxes", []) if b.get("score", 1.0) >= min_score and has_cjk(str(b.get("text", "")))
              and lo <= b["y"] + b["h"] / 2 <= hi]
        frames.append((float(d["t"]), subtitle_text(bs, frame_w)))
    out: list[dict] = []
    for t, text in frames:
        if len(_norm(text)) < min_chars:
            continue
        if out and t - out[-1]["_last"] <= interval * 1.6 and similar(vote_text(out[-1]["votes"]), text):
            out[-1]["_last"] = t
            out[-1]["votes"].append(text)
        else:
            out.append({"start": t, "_last": t, "votes": [text]})
    res = []
    for o in out:
        res.append({"start": round(max(0.0, o["start"] - interval / 2), 3), "end": round(o["_last"] + interval / 2, 3),
                    "text": vote_text(o["votes"])})
    res = merge_repeats(res, max_gap=max(0.6, interval * 2.5))
    for a, b in zip(res, res[1:]):  # không để chồng thời gian
        if a["end"] > b["start"]:
            a["end"] = b["start"]
    return res


def _contains(a: str, b: str, min_len: int = 3) -> bool:
    """Chữ này nằm trọn trong chữ kia (một câu đang hiện dần / bị cụt đầu cuối) — cùng một câu, chỉ khác độ dài."""
    a, b = _norm(a), _norm(b)
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= min_len and short in long_


def merge_repeats(items: list[dict], max_gap: float = 0.6, thr: float = 0.5) -> list[dict]:
    """Gộp các câu LIỀN NHAU (cách ≤ `max_gap` giây) mà chữ gần giống nhau: cùng một phụ đề bị đọc thành nhiều câu vì một khung
    OCR đọc lệch hoặc bị mất khung giữa chừng → trước đây giọng đọc lặp lại cùng một câu 2–3 lần. Giữ bản chữ dài hơn. Hàm thuần."""
    out: list[dict] = []
    for it in items:
        short = min(len(_norm(out[-1]["text"])), len(_norm(it["text"]))) < 6 if out else False   # câu ngắn: đòi giống hơn (tránh gộp nhầm "不要尾房"/"不要临街")
        if out and it["start"] - out[-1]["end"] <= max_gap and (_contains(out[-1]["text"], it["text"])
                                                                or similar(out[-1]["text"], it["text"], 0.75 if short else thr)):
            prev = out[-1]
            prev["end"] = max(prev["end"], it["end"])
            if len(_norm(it["text"])) > len(_norm(prev["text"])):
                prev["text"] = it["text"]
        else:
            out.append(dict(it))
    return out


BAND_TOP = 0.45   # khi chỉ cần dải phụ đề: quét từ 45% chiều cao trở xuống (đo thực tế chỉ nhanh hơn ~20%: chi phí chính là mỗi khung hình)


def roi_crop_rect(roi: tuple[int, int, int, int], vw: int, vh: int, pad: int = 16) -> tuple[int, int, int, int]:
    """Hình chữ nhật cắt thật khi quét vùng tập trung `roi=(x,y,w,h)`: nới `pad` px mỗi phía (khỏi cụt đầu/cuối chữ),
    kẹp vào khung, làm chẵn (yuv420). Hàm thuần."""
    x0, y0 = max(0, int(roi[0]) - pad), max(0, int(roi[1]) - pad)
    x1, y1 = min(vw, int(roi[0] + roi[2]) + pad), min(vh, int(roi[1] + roi[3]) + pad)
    x0, y0 = x0 // 2 * 2, y0 // 2 * 2
    w, h = max(16, (x1 - x0) // 2 * 2), max(16, (y1 - y0) // 2 * 2)
    return x0, y0, min(w, vw - x0), min(h, vh - y0)


def extract_frames(project: Project, interval: float, log: Log = None, top: float = 0.0,
                   out_dir: Path | None = None, crop: tuple[int, int, int, int] | None = None,
                   trange: tuple[float, float] | None = None) -> list[Path]:
    """Tách khung hình mỗi `interval` giây; top>0 chỉ giữ phần từ top·chiều cao trở xuống (cắt bỏ phần trên).

    `crop=(x,y,w,h)` chỉ giữ đúng hình chữ nhật đó (vùng tập trung); `trange=(a,b)` chỉ lấy đoạn thời gian [a,b] giây
    (khung thứ i ứng với thời điểm a + i·interval)."""
    if out_dir is None:
        fdir = project.path("frames", ".keep").parent
        for old in fdir.glob("f_*.png"):
            old.unlink(missing_ok=True)
    else:
        fdir = out_dir
        fdir.mkdir(parents=True, exist_ok=True)
    vf = f"fps=1/{interval}"
    if crop is not None:
        vf += f",crop={crop[2]}:{crop[3]}:{crop[0]}:{crop[1]}"
    elif top > 0:
        vf += f",crop=iw:ih-{crop_y(project.height, top)}:0:{crop_y(project.height, top)}"
    cmd = [media.find_ffmpeg(), "-y", "-v", "error"]
    if trange is not None:
        a, b = max(0.0, float(trange[0])), float(trange[1])
        cmd += ["-ss", f"{a:.3f}", "-t", f"{max(interval, b - a):.3f}"]
    cmd += ["-i", project.video, "-vf", vf, str(fdir / "f_%05d.png")]
    rc = media.run(cmd, log=log)
    if rc != 0:
        raise RuntimeError("Không tách được khung hình để quét chữ.")
    return sorted(fdir.glob("f_*.png"))


def _replace_frames_dir(work_dir: Path, final_dir: Path) -> None:
    """Đưa thư mục khung hình tạm vào `frames/` an toàn trên Windows (không làm mất ảnh của tiến trình OCR khác đang chạy)."""
    old_dir: Path | None = None
    try:
        if final_dir.exists():
            old_dir = final_dir.with_name(f"frames_old_{uuid.uuid4().hex[:8]}")
            final_dir.rename(old_dir)
        work_dir.rename(final_dir)
    except OSError:
        # Dự phòng nếu thư mục `frames/` đang bị tiến trình ngoài giữ handle: chép đè từng file rồi dọn ảnh thừa.
        final_dir.mkdir(parents=True, exist_ok=True)
        new_names: set[str] = set()
        for src in work_dir.iterdir():
            if src.is_file():
                new_names.add(src.name)
                shutil.move(str(src), str(final_dir / src.name))
        for old in final_dir.glob("f_*.png"):
            if old.name not in new_names:
                old.unlink(missing_ok=True)
    finally:
        if old_dir and old_dir.exists():
            shutil.rmtree(old_dir, ignore_errors=True)


def ocr_device() -> str:
    """Lựa chọn thiết bị OCR: `auto` (mặc định: GPU DirectML nếu đã cài, không thì CPU), `gpu`, `cpu` (biến môi trường NZTV_OCR_DEVICE)."""
    v = os.environ.get("NZTV_OCR_DEVICE", "auto").strip().lower()
    return v if v in ("auto", "gpu", "cpu") else "auto"


def ocr_gpu_available() -> bool:
    """Sẽ chạy OCR trên GPU không: chưa chọn `cpu` và đã cài gói onnxruntime-directml (`shared/ort_dml`)."""
    return ocr_device() != "cpu" and env.ort_dml_dir() is not None


def ocr_frames(frames: list[Path], interval: float, log: Log = None, t_first: float = 0.0, threads: int = 0,
               sensitive: bool = False, limit_side: int = 1280, upscale_min_h: int = 0) -> list[dict]:
    """Chạy OCR (RapidOCR, tiếng Trung) trong Python dùng chung; trả về phát hiện theo thời gian.

    Mặc định dùng GPU qua DirectML nếu có (nhanh hơn CPU ~6–20 lần, kết quả đọc giống hệt); GPU lỗi thì tự chạy lại bằng CPU."""
    if not frames:
        raise RuntimeError("Không tách được khung hình nào để quét chữ.")
    py = env.require_python("rapidocr", "PIL", "numpy")
    worker = Path(__file__).with_name("ocr_worker.py")
    listing = frames[0].parent / "frames.json"
    listing.write_text(json.dumps([{"t": round(t_first + i * interval, 3), "path": str(f)} for i, f in enumerate(frames)]),
                       encoding="utf-8")
    out = frames[0].parent / "ocr.json"
    use_gpu = ocr_gpu_available()
    for attempt in ((True, False) if use_gpu else (False,)):
        extra = {"NZTV_OCR_DEVICE": "gpu" if attempt else "cpu"}
        if attempt:
            extra["NZTV_ORT_DML_DIR"] = str(env.ort_dml_dir())
        elif threads:
            extra["NZTV_OCR_THREADS"] = str(threads)
        if sensitive:
            extra["NZTV_OCR_SENSITIVE"] = "1"
        if limit_side != 1280:
            extra["NZTV_OCR_LIMIT_SIDE"] = str(int(limit_side))
        if upscale_min_h > 0:
            extra["NZTV_OCR_UPSCALE_MIN_H"] = str(int(upscale_min_h))
        out.unlink(missing_ok=True)
        rc, tail = proc.stream([str(py), str(worker), str(listing), str(out)], env=proc.clean_env(**extra), log=log)
        if rc == 0 and out.is_file():
            return json.loads(out.read_text(encoding="utf-8"))
        proc.check()
        if attempt and log:
            log("! OCR trên GPU lỗi — chạy lại bằng CPU. " + (tail[-1] if tail else ""))
    raise RuntimeError("OCR thất bại (cần gói rapidocr trong Python dùng chung):\n" + "\n".join(tail))


ALWAYS_INTERVAL = 1.0   # chữ luôn hiện: quét thưa (≥1 s) là đủ để dựng mặt nạ
OCR_WORKERS = 4   # bộ dò chữ không tận dụng thêm luồng CPU, nên chia khung cho vài tiến trình OCR chạy song song


def ocr_frames_parallel(frames: list[Path], interval: float, log: Log = None, t_first: float = 0.0,
                        workers: int = OCR_WORKERS) -> list[dict]:
    """Như `ocr_frames` nhưng chia đều cho `workers` tiến trình (mỗi tiến trình một thư mục riêng; ảnh được di chuyển, không sao chép).

    Chỉ nên dùng cho ảnh tạm (cắt dải, khung mẫu) vì ảnh bị chuyển thư mục."""
    from concurrent.futures import ThreadPoolExecutor

    n = 1 if ocr_gpu_available() else max(1, min(workers, len(frames) // 4))   # GPU: một tiến trình là đủ nhanh; CPU: ít hơn 4 ảnh/tiến trình thì khởi động model tốn hơn lợi
    if n == 1:
        return ocr_frames(frames, interval, log, t_first=t_first)
    threads = max(2, (os.cpu_count() or 8) // n // 2 * 2 if (os.cpu_count() or 8) >= 16 else 2)
    size = -(-len(frames) // n)
    base = frames[0].parent
    chunks = []
    for k in range(n):
        part = frames[k * size:(k + 1) * size]
        if part:
            d = base / f"_ocr{k}"
            d.mkdir(exist_ok=True)
            chunks.append(([Path(shutil.move(str(f), str(d / f.name))) for f in part], t_first + k * size * interval))
    with ThreadPoolExecutor(len(chunks)) as ex:
        res = list(ex.map(lambda c: ocr_frames(c[0], interval, None, t_first=c[1], threads=min(threads, 4)), chunks))
    return [d for part in res for d in part]


def scan(project: Project, interval: float = 0.2, force: bool = False, log: Log = None,
         top: float = 0.0, roi: tuple[int, int, int, int] | None = None,
         trange: tuple[float, float] | None = None, fast: bool = False,
         sensitive: bool = False, limit_side: int = 1280, upscale_min_h: int = 0) -> tuple[list[dict], list[Path], tuple[int, int]]:
    """Tách khung + OCR, có cache. Trả (phát hiện theo toạ độ KHUNG GỐC, danh sách ảnh, gốc cắt `(x0, y0)` của ảnh).

    Mặc định quét cả khung (hoặc từ `top` trở xuống). `roi=(x,y,w,h)` = VÙNG TẬP TRUNG: chỉ cắt đúng vùng đó (nới 16px)
    rồi OCR, nhanh hơn nhiều và không bao giờ đụng chữ trong cảnh ở ngoài vùng; `trange=(a,b)` chỉ quét đoạn [a,b] giây.
    Mỗi hộp `dets[i]["t"]` là thời điểm THẬT (kể cả khi chỉ quét một đoạn).

    `fast=True` = quét nhanh (`fastscan`): chỉ OCR các dải có hạt giống chữ chồng (thân sáng + viền tối) và dùng lại kết quả
    khi chữ không đổi; bỏ sót chữ không có viền tối (biển hiệu...), nên KHÔNG dùng cho chế độ `every`. Cache của quét đầy đủ
    dùng được cho quét nhanh, ngược lại thì không.

    Cache dùng lại được nếu cùng interval và: cùng vùng tập trung + đoạn thời gian, hoặc (không vùng tập trung) vùng đã quét
    ⊇ vùng đang cần (quét toàn khung dùng được cho mọi yêu cầu cả khung). Tách khung và OCR chạy trên thư mục làm việc
    riêng rồi mới hoán đổi vào `frames/` để hai lần quét chồng nhau không bao giờ xóa nhầm ảnh `f_*.png` đang đọc.
    """
    crop = roi_crop_rect(roi, project.width, project.height) if roi is not None else None
    tr = [round(float(trange[0]), 3), round(float(trange[1]), 3)] if trange is not None else None
    cache = project.path("ocr_dets.json")
    fdir = project.dir / "frames"
    if not force and cache.is_file() and fdir.is_dir():
        try:
            d = json.loads(cache.read_text(encoding="utf-8"))
            frames = sorted(fdir.glob("f_*.png"))
            ok = (d.get("roi") == (list(crop) if crop else None) and d.get("trange") == tr
                  and (crop is not None or d.get("top", 0.0) <= top))
            ok = ok and (fast or not d.get("fast"))
            ok = ok and (not sensitive or bool(d.get("sensitive")))
            if d.get("interval") == interval and ok and frames and len(frames) == len(d["dets"]):
                if log:
                    log("Dùng lại kết quả OCR đã có.")
                o = d.get("roi") or [0, crop_y(project.height, d.get("top", 0.0)), 0, 0]
                return d["dets"], frames, (int(o[0]), int(o[1]))
        except (ValueError, KeyError):
            pass

    tag = f"{os.getpid()}_{threading.get_ident()}_{uuid.uuid4().hex[:6]}"
    work_dir = project.dir / f"frames_work_{tag}"
    try:
        # Tầng 1 + 3 (`nzm scan --mode strips`): quét trên GPU không cần tách hàng trăm PNG ra ổ cứng
        if fast and crop is None:
            from . import nzm_scan

            pref = nzm_scan.ocr_engine_pref(project.settings)
            use_winrt = pref == "winrt" or (pref == "auto" and nzm_scan.winrt_zh_available())
            ocr_mode = "winrt" if use_winrt else "none"
            crops_dir = None if use_winrt else (work_dir / "crops")
            nzm_res = nzm_scan.scan_strips(
                project, interval=interval, top=top,
                trange=tuple(tr) if tr is not None else None,
                ocr_mode=ocr_mode, crops_dir=crops_dir, log=log,
            )
            if nzm_res is not None:
                oy_nzm = crop_y(project.height, top)
                if use_winrt:
                    dets = list(nzm_res.get("dets") or [])
                else:
                    crops = list(nzm_res.get("crops") or [])
                    times_nzm = list(nzm_res.get("times") or [])
                    reuse_of = {int(k): int(v) for k, v in (nzm_res.get("reuse_of") or {}).items()}
                    boxes_by_idx: dict[int, list[dict]] = {}
                    if crops:
                        crop_paths = [Path(c["path"]) for c in crops]
                        crop_dets = ocr_frames_parallel(crop_paths, interval, log)
                        for c_entry, c_det in zip(crops, crop_dets):
                            fidx = int(c_entry["frame_idx"])
                            cy0 = int(c_entry["y0"])
                            lst = boxes_by_idx.setdefault(fidx, [])
                            for b in c_det.get("boxes", []):
                                nb = dict(b)
                                nb["y"] = int(nb.get("y", 0)) + cy0
                                lst.append(nb)
                    dets = []
                    for idx, t_val in enumerate(times_nzm):
                        src_idx = reuse_of.get(idx, idx)
                        dets.append({
                            "t": float(t_val),
                            "boxes": [dict(b) for b in boxes_by_idx.get(src_idx, [])],
                        })
                tmp_cache = cache.with_name(f"{cache.name}.{tag}.tmp")
                tmp_cache.write_text(json.dumps({
                    "interval": interval, "top": top, "roi": None,
                    "trange": tr, "fast": True, "sensitive": bool(sensitive), "dets": dets,
                }, ensure_ascii=False), encoding="utf-8")
                tmp_cache.replace(cache)
                return dets, [], (0, oy_nzm)

        extra: dict = {}
        if crop is not None:
            extra["crop"] = crop
        if tr is not None:
            extra["trange"] = tuple(tr)
        frames = extract_frames(project, interval, log, top, out_dir=work_dir, **extra)
        ox, oy = (crop[0], crop[1]) if crop else (0, crop_y(project.height, top))
        if log:
            where = f"vùng tập trung {crop[2]}x{crop[3]}" if crop else ("chỉ nửa dưới" if oy else "toàn khung")
            log(f"Quét chữ trên {len(frames)} khung hình ({where})...")
        if fast:
            from . import fastscan

            dets, stats = fastscan.fast_dets(frames, interval, work_dir, log=log, t_first=tr[0] if tr else 0.0,
                                             ocr=lambda fr, iv, lg: ocr_frames_parallel(fr, iv, lg))
        else:
            ocr_kw: dict = {}
            if tr:
                ocr_kw["t_first"] = tr[0]
            if sensitive:
                ocr_kw["sensitive"] = True
            if limit_side != 1280:
                ocr_kw["limit_side"] = limit_side
            if upscale_min_h > 0:
                ocr_kw["upscale_min_h"] = upscale_min_h
            dets = ocr_frames(frames, interval, log, **ocr_kw)
        for d in dets:   # đưa về toạ độ khung gốc
            for b in d.get("boxes", []):
                b["x"] += ox
                b["y"] += oy
        _replace_frames_dir(work_dir, fdir)
        tmp_cache = cache.with_name(f"{cache.name}.{tag}.tmp")
        tmp_cache.write_text(json.dumps({"interval": interval, "top": top, "roi": list(crop) if crop else None,
                                         "trange": tr, "fast": bool(fast), "sensitive": bool(sensitive), "dets": dets},
                                        ensure_ascii=False), encoding="utf-8")
        tmp_cache.replace(cache)
        return dets, sorted(fdir.glob("f_*.png")), (ox, oy)
    finally:
        if work_dir.exists():
            shutil.rmtree(work_dir, ignore_errors=True)


OVERLAY_MIN_BRIGHT = 0.05   # tỉ lệ điểm "thân chữ" sáng/rực (trắng, vàng, màu rực) tối thiểu trong hộp
OVERLAY_MIN_DARK = 0.10     # tỉ lệ điểm tối (viền/đổ bóng chữ, hoặc nền tối) tối thiểu trong hộp


def overlay_likeness(rgb, box: tuple[int, int, int, int]) -> tuple[float, float]:
    """(tỉ lệ điểm thân chữ rực, tỉ lệ điểm tối) trong hộp `(x, y, w, h)` của ảnh RGB `uint8 (H, W, 3)`.

    Chữ phụ đề/tiêu đề dựng chồng lên video có thân trắng hoặc vàng thuần kèm viền tối; chữ nằm TRONG cảnh (biển hiệu,
    in trên áo, màn hình điện thoại...) hầu như không có cả hai. Đo thực tế trên video thật: chữ chồng ≥ 0,08 và ≥ 0,22,
    chữ trong cảnh ≈ 0 và ≈ 0. Hàm thuần."""
    import numpy as np

    x, y, w, h = box
    a = np.asarray(rgb)[max(0, y):max(0, y) + max(1, h), max(0, x):max(0, x) + max(1, w)].astype(np.int16)
    if a.size == 0:
        return 0.0, 0.0
    mx, mn = a.max(axis=2), a.min(axis=2)
    white = mn >= 225
    yellow = (a[..., 0] >= 200) & (a[..., 1] >= 170) & (a[..., 2] <= 90)
    vivid = ((mx - mn) >= 150) & (mx >= 190)
    return float((white | yellow | vivid).mean()), float((mx <= 40).mean())


def is_overlay_text(rgb, box: tuple[int, int, int, int]) -> bool:
    bright, dark = overlay_likeness(rgb, box)
    return bright >= OVERLAY_MIN_BRIGHT and dark >= OVERLAY_MIN_DARK


def mark_overlay_dets(dets: list[dict], frames: list[Path], origin: tuple[int, int] | int = (0, 0)) -> int:
    """Gắn cờ `ov` (chữ chồng lên video) cho từng hộp OCR theo ảnh khung tương ứng; trả số hộp được đánh dấu.

    `frames[i]` ứng với `dets[i]`; `origin` = góc trên trái `(x0, y0)` của ảnh khung trong khung gốc (hộp lưu theo toạ độ khung gốc);
    nhận cả số nguyên cho kiểu cũ (chỉ cắt phần trên)."""
    from PIL import Image
    import numpy as np

    ox, oy = (0, origin) if isinstance(origin, int) else origin

    n = 0
    for d, fp in zip(dets, frames):
        bs = d.get("boxes") or []
        if not bs:
            continue
        with Image.open(fp) as im:
            rgb = np.asarray(im.convert("RGB"))
        for b in bs:
            b["ov"] = is_overlay_text(rgb, (int(b["x"]) - ox, int(b["y"]) - oy, int(b["w"]), int(b["h"])))
            n += bool(b["ov"])
    return n


def drop_scene_text(dets: list[dict], frame_h: int, band_from: float = 0.55) -> int:
    """Bỏ khỏi `dets` các hộp KHÔNG phải chữ chồng và nằm ngoài dải phụ đề (đã gắn cờ `ov`); trả số hộp bị bỏ.

    Chữ ở dải phụ đề phía dưới luôn được giữ (hành vi cũ) để không bỏ sót phụ đề thật có màu lạ."""
    dropped = 0
    for d in dets:
        keep = []
        for b in d.get("boxes") or []:
            if b.get("ov") or (b["y"] + b["h"] / 2) >= frame_h * band_from:
                keep.append(b)
            else:
                dropped += 1
        d["boxes"] = keep
    return dropped


def detect(project: Project, interval: float = 0.2, min_hits: int = 2, scope: str = "bottom", log: Log = None,
           roi: tuple[int, int, int, int] | None = None, trange: tuple[float, float] | None = None,
           full_scan: bool = False, always: bool = False, expand_px: int | None = None) -> list[Cover]:
    """Quét video, thêm vùng che mới vào dự án (giữ vùng người dùng đã tự thêm). Trả về các vùng mới.

    scope: 'bottom' (mặc định) chỉ che dải phụ đề phía dưới; 'all' che mọi chữ Trung CHỒNG lên video (phụ đề, tiêu đề, logo
    chữ; bỏ chữ nằm trong cảnh như biển hiệu, in trên áo); 'every' che cả chữ trong cảnh.
    `roi=(x,y,w,h)` (+ `trange=(a,b)` giây): chỉ quét đúng vùng tập trung đó — mọi chữ trong vùng đều được che.
    `always=True` (dành cho vùng tập trung): chữ ở đó luôn hiện — chỉ cần quét thưa để dựng mặt nạ, rồi gộp thành MỘT vùng
    xóa liên tục từ đầu đến cuối (hoặc đúng đoạn `trange`), không dò thời gian hiện/ẩn.
    Mặc định (bottom/all, không vùng tập trung) dùng QUÉT NHANH (`fastscan`); `full_scan=True` hoặc scope `every` thì OCR đầy đủ."""
    if always and roi is not None:
        interval = max(interval, ALWAYS_INTERVAL)   # chữ không đổi: mẫu thưa là đủ để dựng mặt nạ
    if roi is not None:
        scope = "every"   # người dùng đã khoanh đúng chỗ có chữ: không lọc theo dải hay theo loại chữ nữa
    fast = scope in ("bottom", "all") and roi is None and not full_scan
    use_sens = bool(full_scan or roi is not None)
    dets, frames, origin = scan(project, interval, log=log, top=BAND_TOP if scope == "bottom" else 0.0, roi=roi, trange=trange,
                                fast=fast, sensitive=use_sens, limit_side=1920 if use_sens else 1280,
                                upscale_min_h=120 if roi is not None else 0)
    dets = json.loads(json.dumps(dets))   # làm việc trên bản sao: không đổi dữ liệu đã cache
    try:
        n_ov = mark_overlay_dets(dets, frames, origin)
    except Exception as exc:  # noqa: BLE001 - thiếu numpy/PIL hoặc ảnh lỗi: bỏ qua phân loại, giữ hành vi cũ
        n_ov = -1
        if log:
            log(f"! Không phân loại được chữ chồng/chữ trong cảnh ({exc}).")
    if scope == "all" and n_ov >= 0:
        n_drop = drop_scene_text(dets, project.height)
        if log:
            log(f"Bỏ {n_drop} hộp chữ nằm trong cảnh (biển hiệu, in trên áo...); giữ {n_ov} hộp chữ chồng lên video.")
    pad_use = max(6, project.cover_expand() if expand_px is None else max(0, int(expand_px)))
    found = filter_scope(
        cluster_boxes(dets, interval, project.width, project.height, min_hits=min_hits, pad=pad_use,
                      min_score=0.35 if use_sens else 0.5, only_cjk=not (roi is not None)),
        project.height, scope,
    )
    times = [float(d["t"]) for d in dets]
    manual = [c for c in project.covers if not c.note.startswith(("tự phát hiện", "vùng chọn"))]
    if always and found:
        # Gộp mọi vùng tìm được thành một: hộp hợp, thời gian = cả video (hoặc đoạn người dùng chọn), cờ luôn-hiện.
        x0, y0 = min(c.x for c in found), min(c.y for c in found)
        x1, y1 = max(c.x + c.w for c in found), max(c.y + c.h for c in found)
        t0, t1 = (float(trange[0]), float(trange[1])) if trange else (0.0, float(project.duration))
        found = [Cover(id=1, x=x0, y=y0, w=x1 - x0, h=y1 - y0, start=t0, end=t1, mode=found[0].mode,
                       note="tự phát hiện (OCR, luôn hiện)", always=True)]
    for i, c in enumerate(found):
        if frames and times:
            tmid = (c.start + c.end) / 2
            mid = frames[min(range(len(times)), key=lambda k: abs(times[k] - tmid))]
            sx, sy = max(0, c.x - origin[0]), max(0, c.y - origin[1])    # khung ảnh có thể đã bị cắt (phần trên / vùng tập trung)
            try:
                c.color = sample_color(mid, sx, sy, c.w, min(c.h, max(2, _image_height(mid) - sy)))
                if border_stddev(mid, sx, sy, c.w, min(c.h, max(2, _image_height(mid) - sy))) > 22:
                    c.mode = "blur"  # nền nhiều chi tiết: ô màu phẳng sẽ lộ, làm mờ kín hơn
            except ImportError:
                c.color = c.color or "#000000"
        else:
            c.color = c.color or "#000000"
            if c.mode == "solid":
                c.mode = "erase"
        c.end = min(c.end, project.duration + 1)
    project.covers = manual + found
    for i, c in enumerate(project.covers, 1):
        c.id = i
    project.save()
    try:
        from . import erase

        erase.prepare_erase_regions(project, force=True, log=log, refine=interval > 0.25)
    except proc.Cancelled:
        raise
    except Exception as exc:  # noqa: BLE001
        if log:
            log(f"! Chưa tạo trước được mặt nạ xóa chữ ({exc}) — sẽ tạo lại khi xuất.")
    return found


# ---------------------------------------------------------------- quét đa vùng cố định (chỉ dò thời gian ẩn/hiện)
def presence_intervals(
    times: list[float],
    present: list[bool],
    interval: float,
    t_min: float = 0.0,
    t_max: float = 1e9,
) -> list[tuple[float, float]]:
    """Chuyển dãy cờ có/không chữ theo từng khung hình thành danh sách khoảng `(start, end)` mượt.

    - Nối lấp nháy 1 khung (`[True, False, True]` → `[True, True, True]`) để vết xóa không chớp tắt.
    - Nới nửa bước `interval` ở 2 đầu và gộp 2 khoảng cách nhau không quá `0.6 * interval`. Hàm thuần.
    """
    n = min(len(times), len(present))
    if n == 0:
        return []
    flags = list(present[:n])
    for i in range(1, n - 1):
        if not flags[i] and flags[i - 1] and flags[i + 1] and (times[i + 1] - times[i - 1]) <= interval * 2.5:
            flags[i] = True
    raw: list[tuple[float, float]] = []
    half = interval * 0.5
    i = 0
    while i < n:
        if not flags[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and flags[j + 1]:
            j += 1
        s = max(t_min, times[i] - half)
        e = min(t_max, times[j] + half)
        if e > s:
            if raw and s - raw[-1][1] <= interval * 0.6:
                raw[-1] = (raw[-1][0], max(raw[-1][1], e))
            else:
                raw.append((s, e))
        i = j + 1
    return [(round(s, 3), round(e, 3)) for s, e in raw]


def visual_zone_presence(crops: list, ocr_hits: list[bool], ref_idx: int | None = None) -> list[bool]:
    """Dò thời gian hiện/ẩn của chữ/logo trong 1 vùng cố định, kết hợp OCR và phân tích nét biên hình ảnh.

    - Nếu OCR bắt được ở một số khung: khôi phục thêm các khung kề có cùng nét chữ nhưng bị OCR bỏ sót.
    - Nếu OCR không đọc được khung nào (chữ quá nhỏ, font lạ, watermark/logo): dùng khung mẫu `ref_idx` (lúc người dùng
      vẽ vùng) để so khớp nét biên hoặc độ mật độ nét tương phản theo thời gian. Hàm thuần (NumPy).
    """
    import numpy as np

    n = len(crops)
    if n == 0:
        return []
    arrs = [np.asarray(c, dtype=np.float32) for c in crops]

    def _grad(a):
        if a.shape[0] < 3 or a.shape[1] < 3:
            return np.zeros(a.shape[:2], dtype=np.float32)
        gx = np.max(np.abs(a[:, 2:, :] - a[:, :-2, :]), axis=2)
        gy = np.max(np.abs(a[2:, :, :] - a[:-2, :, :]), axis=2)
        g = np.zeros(a.shape[:2], dtype=np.float32)
        g[:, 1:-1] = np.maximum(g[:, 1:-1], gx)
        g[1:-1, :] = np.maximum(g[1:-1, :], gy)
        return g

    grads = [_grad(a) for a in arrs]
    edge_ratios = np.array([float((g >= 26.0).mean()) for g in grads], dtype=np.float32)
    out = [bool(x) for x in ocr_hits[:n]]
    if len(out) < n:
        out.extend([False] * (n - len(out)))

    if any(out):
        # Khôi phục các khung OCR bị rớt (nháy) nhưng vẫn còn nguyên nét biên giống khung kề.
        def _same_strokes(i: int, j: int) -> bool:
            m = grads[j] >= 28.0
            if int(m.sum()) < 8:
                return False
            diff = float(np.mean(np.abs(arrs[i][m] - arrs[j][m])))
            return diff <= 22.0 and float((grads[i][m] >= 20.0).mean()) >= 0.55

        for _ in range(2):
            for i in range(1, n):
                if not out[i] and out[i - 1] and _same_strokes(i, i - 1):
                    out[i] = True
            for i in range(n - 2, -1, -1):
                if not out[i] and out[i + 1] and _same_strokes(i, i + 1):
                    out[i] = True
        return out

    # OCR không đọc được chữ nào trong vùng (chữ nhỏ / font nghệ thuật / logo): dùng hình ảnh trực tiếp.
    lo_edge = float(np.percentile(edge_ratios, 15))
    hi_edge = float(np.percentile(edge_ratios, 95))
    if ref_idx is not None and 0 <= ref_idx < n:
        ref_a = arrs[ref_idx]
        ref_g = grads[ref_idx]
        ref_edge = float(edge_ratios[ref_idx])
        m = ref_g >= 26.0
        has_strokes = int(m.sum()) >= 6
        edge_thr = lo_edge + 0.45 * (ref_edge - lo_edge) if (ref_edge - lo_edge) >= 0.025 else None
        for i in range(n):
            matched_ref = False
            if has_strokes:
                diff = float(np.mean(np.abs(arrs[i][m] - ref_a[m])))
                keep_grad = float((grads[i][m] >= 18.0).mean())
                matched_ref = diff <= 24.0 and keep_grad >= 0.50
            matched_edge = (edge_thr is not None) and (float(edge_ratios[i]) >= edge_thr)
            out[i] = matched_ref or matched_edge
        return out

    if (hi_edge - lo_edge) >= 0.035:
        thr = lo_edge + 0.45 * (hi_edge - lo_edge)
        return [bool(float(e) >= thr) for e in edge_ratios]
    return [False] * n


def _zone_boxes_overlap(z: dict, b: dict, pad: int = 4) -> bool:
    zx, zy, zw, zh = int(z["x"]), int(z["y"]), int(z["w"]), int(z["h"])
    bx, by, bw, bh = int(b["x"]), int(b["y"]), int(b["w"]), int(b["h"])
    return not (zx + zw + pad <= bx or bx + bw + pad <= zx or zy + zh + pad <= by or by + bh + pad <= zy)


def _analyze_zones_in_process(
    frame_paths: list[str],
    origin: tuple[int, int],
    zones: list[dict],
    times: list[float],
    dets: list[dict],
) -> dict[str, dict]:
    """Chạy phân tích hình ảnh + lấy màu mẫu cho từng vùng (cần PIL + numpy)."""
    import numpy as np
    from PIL import Image

    ox, oy = origin
    crops_by_z: dict[int, list] = {int(z["id"]): [] for z in zones}
    ocr_by_z: dict[int, list[bool]] = {int(z["id"]): [] for z in zones}
    colors_by_z: dict[int, str] = {}

    for idx, fp in enumerate(frame_paths):
        d = dets[idx] if idx < len(dets) else {"boxes": []}
        bs = [b for b in d.get("boxes", []) if b.get("score", 1.0) >= 0.25 and str(b.get("text", "")).strip()]
        with Image.open(fp) as im:
            rgb = im.convert("RGB")
            iw, ih = rgb.size
            for z in zones:
                zid = int(z["id"])
                x0 = max(0, min(iw - 2, int(z["x"]) - ox))
                y0 = max(0, min(ih - 2, int(z["y"]) - oy))
                x1 = max(x0 + 2, min(iw, int(z["x"]) + int(z["w"]) - ox))
                y1 = max(y0 + 2, min(ih, int(z["y"]) + int(z["h"]) - oy))
                crops_by_z[zid].append(np.asarray(rgb.crop((x0, y0, x1, y1)), dtype=np.float32))
                ocr_by_z[zid].append(any(_zone_boxes_overlap(z, b) for b in bs))

    result: dict[str, dict] = {}
    for z in zones:
        zid = int(z["id"])
        ref_idx = None
        if z.get("ref_t") is not None and times:
            rt = float(z["ref_t"])
            ref_idx = min(range(len(times)), key=lambda k: abs(times[k] - rt))
        flags = visual_zone_presence(crops_by_z[zid], ocr_by_z[zid], ref_idx=ref_idx)
        active_idxs = [k for k, f in enumerate(flags) if f]
        mid_k = active_idxs[len(active_idxs) // 2] if active_idxs else (ref_idx or (len(frame_paths) // 2 if frame_paths else 0))
        color = z.get("color") or ""
        if not color and frame_paths:
            fp = frame_paths[mid_k]
            sx, sy = max(0, int(z["x"]) - ox), max(0, int(z["y"]) - oy)
            color = sample_color(fp, sx, sy, int(z["w"]), min(int(z["h"]), max(2, _image_height(fp) - sy)))
        result[str(zid)] = {
            "flags": flags,
            "ocr_count": sum(1 for x in ocr_by_z[zid] if x),
            "color": color or "#000000",
        }
    return result


def _analyze_zones_visual(
    frames: list[Path],
    origin: tuple[int, int],
    zones: list[dict],
    times: list[float],
    dets: list[dict],
    project_dir: Path,
    log: Log = None,
) -> dict[str, dict]:
    frame_paths = [str(f) for f in frames]
    try:
        import numpy  # noqa: F401
        import PIL  # noqa: F401

        return _analyze_zones_in_process(frame_paths, origin, zones, times, dets)
    except ImportError:
        py = env.require_python("PIL", "numpy")
        root = str(Path(__file__).resolve().parents[1])
        inp = project_dir / "_zone_analyze_in.json"
        outp = project_dir / "_zone_analyze_out.json"
        inp.write_text(json.dumps({
            "frames": frame_paths, "origin": list(origin), "zones": zones, "times": times, "dets": dets,
        }, ensure_ascii=False), encoding="utf-8")
        code = (
            "import json, sys; sys.path.insert(0, sys.argv[1]); "
            "from nztv import covers; "
            "d = json.loads(open(sys.argv[2], encoding='utf-8').read()); "
            "r = covers._analyze_zones_in_process(d['frames'], tuple(d['origin']), d['zones'], d['times'], d['dets']); "
            "open(sys.argv[3], 'w', encoding='utf-8').write(json.dumps(r, ensure_ascii=False))"
        )
        rc, tail = proc.stream([str(py), "-c", code, root, str(inp), str(outp)], env=proc.clean_env(), log=log)
        try:
            if rc != 0 or not outp.is_file():
                raise RuntimeError("Không phân tích được hình ảnh vùng chọn:\n" + "\n".join(tail[-5:]))
            return json.loads(outp.read_text(encoding="utf-8"))
        finally:
            inp.unlink(missing_ok=True)
            outp.unlink(missing_ok=True)


def detect_zones(
    project: Project,
    zones: list[dict],
    interval: float = 0.2,
    expand_px: int | None = None,
    log: Log = None,
) -> list[Cover]:
    """Quét NHIỀU vùng chọn cố định: KHÔNG co theo kích thước hộp OCR, chỉ dò thời gian ẩn/hiện trong từng vùng rồi
    dùng ĐÚNG hộp vùng chọn (đã mở rộng thêm `expand_px` px) để xoá. Vùng `always=True` xoá xuyên suốt không cần quét.
    """
    if not zones:
        raise RuntimeError("Chưa có vùng chọn nào. Vẽ hộp trên video rồi bấm “📌 Thêm vào vùng quét” trước.")
    W, H = int(project.width), int(project.height)
    dur = float(project.duration)
    exp = project.cover_expand() if expand_px is None else max(0, int(expand_px))
    found: list[Cover] = []

    expanded_zones: list[dict] = []
    for idx, z in enumerate(zones, 1):
        ex, ey, ew, eh = expand_rect(int(z["x"]), int(z["y"]), int(z["w"]), int(z["h"]), exp, W, H)
        t0 = max(0.0, float(z.get("start", 0.0)))
        raw_end = float(z.get("end", 1e9))
        t1 = dur if raw_end >= 1e8 else min(dur, raw_end)
        if t1 <= t0:
            t1 = min(dur, t0 + max(0.2, interval))
        expanded_zones.append({
            **z, "id": int(z.get("id", idx)),
            "x": ex, "y": ey, "w": ew, "h": eh,
            "start": t0, "end": t1, "raw_end": raw_end,
            "always": bool(z.get("always", False)),
            "mode": z.get("mode", "erase") if z.get("mode") in ("erase", "blur", "solid", "delogo", "logo") else "erase",
        })

    always_zones = [z for z in expanded_zones if z["always"]]
    timed_zones = [z for z in expanded_zones if not z["always"]]

    for z in always_zones:
        found.append(Cover(
            id=len(found) + 1, x=z["x"], y=z["y"], w=z["w"], h=z["h"],
            start=round(z["start"], 3), end=1e9 if z["raw_end"] >= 1e8 else round(z["end"], 3),
            mode=z["mode"], color=z.get("color") or "#000000",
            note=f"vùng chọn #{z['id']} (luôn hiện)", always=True, fixed_box=True,
        ))
        if log:
            log(f"Vùng #{z['id']} (luôn hiện): giữ nguyên khung {z['w']}×{z['h']} (+{exp}px).")

    if timed_zones:
        from . import nzm_scan

        nzm_zones = nzm_scan.scan_zones(project, timed_zones, interval=interval, expand_px=0, log=log)
        if nzm_zones is not None:
            for z in timed_zones:
                info = nzm_zones.get(int(z["id"]), {"spans": [], "color": "#000000"})
                spans = info.get("spans") or []
                if not spans:
                    spans = [(round(z["start"], 3), round(z["end"], 3))]
                    if log:
                        log(f"! Vùng #{z['id']}: không tách rõ khoảng trống — giữ xóa toàn đoạn {z['start']:.1f}s→{z['end']:.1f}s.")
                elif log:
                    log(f"Vùng #{z['id']}: {len(spans)} đoạn hiện (nzm GPU), khung {z['w']}×{z['h']}.")
                for s_t, e_t in spans:
                    found.append(Cover(
                        id=len(found) + 1, x=z["x"], y=z["y"], w=z["w"], h=z["h"],
                        start=float(s_t), end=float(e_t), mode=z["mode"],
                        color=z.get("color") or info.get("color") or "#000000",
                        note=f"vùng chọn #{z['id']}", always=False, fixed_box=True,
                    ))
        else:
            # Gộp hình chữ nhật bao và khoảng thời gian của các vùng cần dò để chỉ tách khung hình 1 lượt.
            ux0 = min(z["x"] for z in timed_zones)
            uy0 = min(z["y"] for z in timed_zones)
            ux1 = max(z["x"] + z["w"] for z in timed_zones)
            uy1 = max(z["y"] + z["h"] for z in timed_zones)
            union_roi = (ux0, uy0, max(2, ux1 - ux0), max(2, uy1 - uy0))
            min_t = min(z["start"] for z in timed_zones)
            max_t = max(z["end"] for z in timed_zones)
            trange = None if (min_t <= 0.0 and max_t >= dur - 0.05) else (min_t, max_t)
            if log:
                log(f"Quét thời gian ẩn/hiện cho {len(timed_zones)} vùng cố định (mỗi {interval:g}s, mở rộng +{exp}px)...")
            dets, frames, origin = scan(
                project, interval=interval, log=log, roi=union_roi, trange=trange, fast=False,
                sensitive=True, limit_side=1920, upscale_min_h=120 if union_roi[3] < 140 else 0,
            )
            times = [float(d["t"]) for d in dets]
            analysis = _analyze_zones_visual(frames, origin, timed_zones, times, dets, project.dir, log=log)
            for z in timed_zones:
                info = analysis.get(str(z["id"]), {"flags": [], "ocr_count": 0, "color": "#000000"})
                flags = info["flags"]
                # Chỉ giữ các khung nằm trong khoảng thời gian [start, end] của riêng vùng z
                z_times = [t for t in times if z["start"] - interval * 0.5 <= t <= z["end"] + interval * 0.5]
                z_flags = [f for t, f in zip(times, flags) if z["start"] - interval * 0.5 <= t <= z["end"] + interval * 0.5]
                spans = presence_intervals(z_times, z_flags, interval, t_min=z["start"], t_max=z["end"])
                if not spans:
                    # Chốt chặn an toàn: vùng người dùng đã chủ đích đánh dấu thì KHÔNG BAO GIỜ bỏ trống im lặng.
                    spans = [(round(z["start"], 3), round(z["end"], 3))]
                    if log:
                        log(f"! Vùng #{z['id']}: không tách rõ khoảng trống — giữ xóa toàn đoạn {z['start']:.1f}s→{z['end']:.1f}s.")
                else:
                    src_note = f"OCR {info['ocr_count']} khung" if info["ocr_count"] else "dò nét hình ảnh (không cần OCR)"
                    if log:
                        log(f"Vùng #{z['id']}: {len(spans)} đoạn hiện ({src_note}), khung {z['w']}×{z['h']}.")
                for s_t, e_t in spans:
                    found.append(Cover(
                        id=len(found) + 1, x=z["x"], y=z["y"], w=z["w"], h=z["h"],
                        start=s_t, end=e_t, mode=z["mode"], color=z.get("color") or info["color"],
                        note=f"vùng chọn #{z['id']}", always=False, fixed_box=True,
                    ))

    manual = [c for c in project.covers if not c.note.startswith(("tự phát hiện", "vùng chọn"))]
    project.covers = manual + found
    for i, c in enumerate(project.covers, 1):
        c.id = i
    project.save()
    try:
        from . import erase

        erase.prepare_erase_regions(project, force=True, log=log)
    except proc.Cancelled:
        raise
    except Exception as exc:  # noqa: BLE001
        if log:
            log(f"! Chưa tạo trước được mặt nạ xóa chữ ({exc}) — sẽ tạo lại khi xuất.")
    return found
