"""Chạy BÊN TRONG Python dùng chung (có rapidocr): quét chữ trên danh sách ảnh, ghi hộp chữ ra JSON.

Dùng: python ocr_worker.py frames.json ocr.json
"""
import json
import sys
from pathlib import Path


def main() -> int:
    listing, out = Path(sys.argv[1]), Path(sys.argv[2])
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    import os

    # Thiết bị: NZTV_OCR_DEVICE=cpu thì chỉ CPU; gpu/auto và có thư mục DirectML thì thử GPU (không cần CUDA).
    dml_dir = os.environ.get("NZTV_ORT_DML_DIR", "")
    want_gpu = os.environ.get("NZTV_OCR_DEVICE", "auto") != "cpu" and bool(dml_dir) and Path(dml_dir).is_dir()
    if want_gpu:
        sys.path.insert(0, dml_dir)     # phải đứng trước khi import onnxruntime/rapidocr
    import numpy as np
    from PIL import Image
    from rapidocr import RapidOCR
    import onnxruntime as ort

    use_gpu = want_gpu and "DmlExecutionProvider" in ort.get_available_providers()
    print("OCR thiết bị: " + ("GPU (DirectML)" if use_gpu else "CPU" + (" (DirectML không khả dụng)" if want_gpu else "")),
          flush=True)

    # Tiếng Trung + Anh. Thu nhỏ cạnh dài về 1280 khi dò chữ thông thường; cho phép nâng qua NZTV_OCR_LIMIT_SIDE
    # và hạ ngưỡng dò cho chữ nhỏ/font mảnh khi quét vùng chọn (`NZTV_OCR_SENSITIVE=1`).
    limit_side = int(os.environ.get("NZTV_OCR_LIMIT_SIDE", "1280") or 1280)
    sensitive = os.environ.get("NZTV_OCR_SENSITIVE", "0") == "1"
    upscale_min_h = int(os.environ.get("NZTV_OCR_UPSCALE_MIN_H", "0") or 0)
    params = {"Det.limit_type": "max", "Det.limit_side_len": limit_side}
    if sensitive:
        params.update({"Det.box_thresh": 0.3, "Det.thresh": 0.2, "Det.unclip_ratio": 1.8})
    nt = int(os.environ.get("NZTV_OCR_THREADS", "0") or 0)
    if use_gpu:
        params["EngineConfig.onnxruntime.use_dml"] = True
    elif nt > 0:   # chạy nhiều tiến trình song song: mỗi tiến trình ít luồng thì tổng nhanh hơn (đo: dải cắt 0.97s → 0.46s với 4 luồng)
        params.update({"EngineConfig.onnxruntime.intra_op_num_threads": nt, "EngineConfig.onnxruntime.inter_op_num_threads": 1})
    try:
        eng = RapidOCR(params=params)
    except Exception:
        eng = RapidOCR()
    items = json.loads(listing.read_text(encoding="utf-8"))
    res = []
    for i, it in enumerate(items, 1):
        im = Image.open(it["path"]).convert("RGB")
        scale = 1.0
        if upscale_min_h > 0 and im.height < upscale_min_h:
            scale = min(3.0, upscale_min_h / max(1, im.height))
            im = im.resize((max(1, int(round(im.width * scale))), max(1, int(round(im.height * scale)))), Image.BICUBIC)
        r = eng(np.array(im))
        boxes = []
        if r is not None and getattr(r, "boxes", None) is not None:
            for quad, txt, sc in zip(r.boxes, r.txts, r.scores):
                xs, ys = [p[0] / scale for p in quad], [p[1] / scale for p in quad]
                boxes.append({"x": int(min(xs)), "y": int(min(ys)), "w": int(max(xs) - min(xs)),
                              "h": int(max(ys) - min(ys)), "text": txt, "score": float(sc)})
        res.append({"t": it["t"], "boxes": boxes})
        if i % 10 == 0 or i == len(items):
            print(f"OCR {i}/{len(items)} khung hình", flush=True)
    out.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
