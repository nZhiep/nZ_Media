"""Thuật toán đồng bộ đơn điệu 3 chiều: Ảnh truyện (có/không chữ) ↔ Văn bản truyện ↔ Giọng đọc."""
from __future__ import annotations

import json
import math
import re
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from . import media, ocr, transcribe
from .project import ClipSegment, SyncSettings, format_timestamp

AlignProgressCb = Optional[Callable[[str, float], None]]

_HEADING_RE = re.compile(r"^(phần|chương|hồi|cảnh|chapter|part)\b", re.IGNORECASE)


def fold_vi(text: str) -> str:
    """Chuẩn hóa bỏ dấu tiếng Việt & ký tự Âu (WinOCR) về mặt chữ Latin cơ sở để khớp siêu bền."""
    s = (
        text.replace("đ", "d")
        .replace("Đ", "d")
        .replace("ð", "d")
        .replace("Ð", "d")
        .replace("þ", "t")
        .replace("ß", "s")
    )
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def build_ngrams(text: str) -> set[str]:
    """Tạo tập đặc trưng: từ đơn, cụm 2 từ liên tiếp và 5-gram ký tự liền mạch."""
    f = fold_vi(text)
    if not f:
        return set()
    toks = [w for w in f.split() if len(w) >= 2]
    feats = set(toks)
    for k in range(len(toks) - 1):
        feats.add(f"{toks[k]}_{toks[k + 1]}")
    compact = "".join(toks)
    for k in range(0, max(0, len(compact) - 4), 2):
        feats.add("#" + compact[k : k + 5])
    return feats


def estimate_spoken_weight(text: str) -> float:
    """Ước lượng thời lượng đọc tương đối của 1 đoạn tiếng Việt dựa trên số âm tiết + dấu ngắt câu."""
    words = re.findall(r"[a-zA-ZÀ-ỹ0-9]+", text)
    if not words:
        return 0.5
    major_pauses = len(re.findall(r"[\.\!\?\:\;…—]", text))
    minor_pauses = len(re.findall(r"[\,\-\(\)\"]", text))
    heading_pause = 2.2 if _HEADING_RE.match(text.strip()) else 0.6
    return float(len(words)) + major_pauses * 1.45 + minor_pauses * 0.55 + heading_pause


@dataclass
class TextUnit:
    index: int
    text: str
    is_heading: bool
    weight: float
    start_sec: float = 0.0
    end_sec: float = 0.0


def parse_script_units(script_path: Path) -> list[TextUnit]:
    raw = script_path.read_text(encoding="utf-8-sig", errors="replace")
    units: list[TextUnit] = []
    for ln in raw.splitlines():
        s = ln.strip()
        if not s:
            continue
        is_h = bool(_HEADING_RE.match(s)) and len(s) < 120
        units.append(
            TextUnit(
                index=len(units),
                text=s,
                is_heading=is_h,
                weight=estimate_spoken_weight(s),
            )
        )
    return units


def align_units_to_whisper(
    units: list[TextUnit],
    asr: transcribe.AsrTranscript,
    total_duration: float,
) -> None:
    """Ánh xạ từng đoạn văn chuẩn trong file .txt vào mốc thời gian thực của Whisper (không bao giờ trôi nhịp)."""
    M = len(units)
    segs = asr.segments
    if M == 0:
        return
    if not segs:
        _assign_proportional_times(units, total_duration)
        return

    # Bước 1: Tính tỷ lệ âm tiết tích lũy của kịch bản và của Whisper để giới hạn cửa sổ tìm kiếm
    u_weights = [u.weight for u in units]
    u_total_w = sum(u_weights) or 1.0
    u_cum_ratio = []
    acc = 0.0
    for w in u_weights:
        u_cum_ratio.append(acc / u_total_w)
        acc += w

    L = len(segs)
    s_feats = [build_ngrams(s.text) for s in segs]
    u_feats = [build_ngrams(u.text) for u in units]

    df: dict[str, int] = {}
    for uf in u_feats:
        for t in uf:
            df[t] = df.get(t, 0) + 1
    idf = {t: math.log(1.0 + M / (1.0 + c)) for t, c in df.items() if c < max(4, int(M * 0.5))}

    # Bước 2: Thu thập ứng viên điểm neo (j, anchor_t, score) và quy hoạch động chuỗi neo tăng dần toàn cục
    #         (Tránh tuyệt đối lỗi nhảy cóc cục bộ làm dồn thời gian sai ở một đoạn ngắn)
    candidates: list[tuple[int, float, float]] = [(0, 0.0, 0.0)]
    win_sec = min(140.0, max(45.0, total_duration * 0.045))

    for j in range(1, M):
        uf = u_feats[j]
        if len(uf) < 8:
            continue
        expected_t = u_cum_ratio[j] * total_duration
        norm_u = math.sqrt(sum(idf.get(t, 0.5) ** 2 for t in uf)) + 1e-6

        best_k = -1
        best_sc = 0.0
        for k in range(L):
            st_k = segs[k].start
            if st_k < expected_t - win_sec:
                continue
            if st_k > expected_t + win_sec:
                break
            cand_f = s_feats[k] | (s_feats[k + 1] if k + 1 < L else set())
            inter = uf & cand_f
            if len(inter) < 3:
                continue
            norm_s = math.sqrt(sum(idf.get(t, 0.5) ** 2 for t in cand_f)) + 1e-6
            raw_sim = sum(idf.get(t, 0.5) ** 2 for t in inter) / math.sqrt(norm_u * norm_s)
            dist_pen = 0.12 * abs(st_k - expected_t) / win_sec
            sc = raw_sim - dist_pen
            if sc > best_sc:
                best_sc = sc
                best_k = k

        if best_k >= 0 and best_sc >= 0.42:
            anchor_t = segs[best_k].start
            first_words = fold_vi(units[j].text).split()[:3]
            if first_words and segs[best_k].words:
                fw0 = first_words[0]
                for w_obj in segs[best_k].words:
                    if fold_vi(w_obj.word) == fw0:
                        anchor_t = w_obj.start
                        break
            candidates.append((j, anchor_t, best_sc))

    candidates.append((M, total_duration, 0.0))

    # Quy hoạch động tìm chuỗi điểm neo đồng biến tối ưu toàn cục kèm ràng buộc tốc độ đọc tự nhiên (0.35x .. 2.6x)
    C = len(candidates)
    u_prefix_w = [0.0] * (M + 1)
    for idx_u in range(M):
        u_prefix_w[idx_u + 1] = u_prefix_w[idx_u] + u_weights[idx_u]

    dp_a = [-1e18] * C
    prv_a = [-1] * C
    dp_a[0] = 0.0
    for cur_i in range(1, C):
        j_cur, t_cur, sc_cur = candidates[cur_i]
        for prev_i in range(cur_i):
            j_prev, t_prev, _ = candidates[prev_i]
            if j_prev >= j_cur or t_cur < t_prev:
                continue
            if dp_a[prev_i] <= -1e17:
                continue
            exp_dt = total_duration * ((u_prefix_w[j_cur] - u_prefix_w[j_prev]) / u_total_w)
            actual_dt = t_cur - t_prev
            if exp_dt >= 4.0:
                rate_ratio = actual_dt / exp_dt
                if rate_ratio < 0.35 or rate_ratio > 2.65:
                    continue
                rate_pen = 0.08 * abs(math.log(max(0.1, rate_ratio)))
            else:
                if actual_dt > 18.0:
                    continue
                rate_pen = 0.0
            cand_val = dp_a[prev_i] + sc_cur - rate_pen
            if cand_val > dp_a[cur_i]:
                dp_a[cur_i] = cand_val
                prv_a[cur_i] = prev_i

    anchors: list[tuple[int, float]] = []
    if dp_a[C - 1] > -1e17:
        ptr = C - 1
        while ptr >= 0:
            anchors.append((candidates[ptr][0], candidates[ptr][1]))
            ptr = prv_a[ptr]
        anchors.reverse()
    else:
        anchors = [(0, 0.0), (M, total_duration)]

    # Bước 3: Nội suy tuyến tính theo trọng số âm tiết giữa các điểm neo chuẩn
    for idx in range(len(anchors) - 1):
        j_a, t_a = anchors[idx]
        j_b, t_b = anchors[idx + 1]
        span_w = sum(units[x].weight for x in range(j_a, j_b)) or 1.0
        cur_t = t_a
        for x in range(j_a, j_b):
            dt = (t_b - t_a) * (units[x].weight / span_w)
            units[x].start_sec = round(cur_t, 3)
            cur_t += dt
            units[x].end_sec = round(cur_t, 3)
    units[0].start_sec = 0.0
    units[-1].end_sec = round(total_duration, 3)


def _assign_proportional_times(units: list[TextUnit], total_duration: float) -> None:
    total_w = sum(u.weight for u in units) or 1.0
    cur = 0.0
    for u in units:
        u.start_sec = round(cur, 3)
        cur += total_duration * (u.weight / total_w)
        u.end_sec = round(cur, 3)
    if units:
        units[0].start_sec = 0.0
        units[-1].end_sec = round(total_duration, 3)


def infer_audio_scene_priors(
    ocr_results: list[ocr.ImageOcrResult],
    units: list[TextUnit],
    status_cb: Optional[Callable[[str], None]] = None,
) -> tuple[dict[int, int], dict[int, str]]:
    """Dùng Qwen3-VL-4B suy luận ngữ cảnh từ text của file âm thanh (Intro / Diễn biến / Cao trào / Outro)
    để gợi ý chính xác đoạn âm thanh nào hợp với trang ảnh nào, ngay cả khi lời kể khác lời thoại."""
    N = len(ocr_results)
    M = len(units)
    if N < 2 or M < 2 or not ocr.qwen3vl_available():
        return {}, {}

    # Gom các đoạn lời đọc thành tối đa 48 khối tóm tắt có mốc thời gian để vừa gọn ngữ cảnh 8K token
    max_blocks = min(M, 48)
    step = M / float(max_blocks)
    blocks: list[tuple[int, int, str]] = []
    for b_idx in range(max_blocks):
        u0 = int(round(b_idx * step))
        u1 = max(u0 + 1, min(M, int(round((b_idx + 1) * step))))
        ts = format_timestamp(units[u0].start_sec, with_ms=False)
        snippet = " ".join(u.text for u in units[u0:min(u1, u0 + 3)])
        snippet = re.sub(r"\s+", " ", snippet).strip()[:175]
        blocks.append((u0, u1, f"[{b_idx}] ({ts}) {snippet}"))

    # Chuẩn bị danh sách mô tả ngắn cho từng ảnh (nếu quá 50 ảnh thì chỉ suy luận theo từng nhóm)
    if N > 50:
        return {}, {}

    img_lines: list[str] = []
    for i, r in enumerate(ocr_results):
        txt = re.sub(r"\s+", " ", (r.display_text or r.match_text or "(Ảnh minh họa không có chữ)")).strip()[:165]
        img_lines.append(f"Ảnh #{i + 1}: {txt}")

    prompt = (
        "Bạn là đạo diễn dựng video đọc truyện tranh tiếng Việt.\n"
        "Dưới đây là các khối lời đọc trích từ FILE ÂM THANH theo đúng thứ tự thời gian (có thể có đoạn Intro mở đầu giới thiệu hoặc Outro kết thúc):\n"
        + "\n".join(b[2] for b in blocks)
        + "\n\nVà đây là danh sách các TRANG ẢNH TRUYỆN theo đúng thứ tự 1.." + str(N) + ":\n"
        + "\n".join(img_lines)
        + "\n\nNhiệm vụ: Suy luận ngữ cảnh lời đọc (nhận diện đâu là intro giới thiệu → ghép vào ảnh 1; đâu là chuyển cảnh/chương mới; đâu là outro kết thúc → giữ ở ảnh cuối) "
        "để chọn chỉ số `start_block` (từ 0 đến " + str(len(blocks) - 1) + ", tăng dần theo thứ tự ảnh, ảnh 1 luôn bắt đầu từ 0) cho từng ảnh.\n"
        "Trả về DUY NHẤT một mảng JSON hợp lệ (không giải thích ngoài JSON), dạng:\n"
        '[{"image": 1, "start_block": 0, "role": "intro", "reason": "Đoạn intro giới thiệu mở đầu hợp với trang bìa/cảnh 1"}, ...]'
    )

    try:
        client, srv = ocr._import_nzvision()
        if status_cb:
            status_cb("Qwen3-VL-4B đang suy luận ngữ cảnh lời đọc (Intro / Cảnh / Outro)...")
        raw = client.chat_text(prompt, max_tokens=min(2200, max(700, N * 55)), temperature=0.1, status_cb=status_cb)
        m = re.search(r"\[.*\]", raw, re.S)
        if not m:
            return {}, {}
        arr = json.loads(m.group(0))
        if not isinstance(arr, list):
            return {}, {}

        priors: dict[int, int] = {}
        reasons: dict[int, str] = {}
        last_u = 0
        for item in arr:
            if not isinstance(item, dict):
                continue
            im_no = int(item.get("image", 0) or 0) - 1
            blk_no = int(item.get("start_block", -1) if item.get("start_block") is not None else -1)
            if 0 <= im_no < N and 0 <= blk_no < len(blocks):
                u_pos = blocks[blk_no][0]
                if im_no == 0:
                    u_pos = 0
                elif u_pos < last_u:
                    u_pos = last_u
                priors[im_no] = u_pos
                last_u = u_pos
                role = str(item.get("role") or "story").strip().upper()
                rsn = str(item.get("reason") or "").strip()
                if rsn:
                    reasons[im_no] = f"[AI suy luận • {role}] {rsn}"
        return priors, reasons
    except Exception:
        return {}, {}
    finally:
        try:
            _, srv = ocr._import_nzvision()
            srv.stop_server()
        except Exception:
            pass


def segment_images_to_units(
    ocr_results: list[ocr.ImageOcrResult],
    units: list[TextUnit],
    ai_start_priors: Optional[dict[int, int]] = None,
) -> tuple[list[tuple[int, int]], list[float]]:
    """Quy hoạch động đơn điệu Top-K chuẩn hóa: tìm phân đoạn [a, b) tối ưu toàn cục cho từng ảnh."""
    N = len(ocr_results)
    M = len(units)
    if N == 0:
        return [], []
    if N == 1:
        return [(0, M)], [1.0]

    # Nếu số đoạn văn ít hơn số ảnh, chia đều tuyến tính
    if M < N:
        bounds = []
        for i in range(N):
            a = min(max(0, int(i * M / N)), max(0, M - 1))
            b = max(a + 1, min(M, int((i + 1) * M / N)))
            bounds.append((a, b))
        return bounds, [0.5] * N

    u_feats = [build_ngrams(u.text) for u in units]
    df: dict[str, int] = {}
    for uf in u_feats:
        for t in uf:
            df[t] = df.get(t, 0) + 1
    idf = {t: math.log(1.0 + M / (1.0 + c)) for t, c in df.items() if c < max(4, int(M * 0.48))}

    i_feats = [build_ngrams(r.match_text) for r in ocr_results]
    sim = [[0.0] * M for _ in range(N)]
    raw_peak = [0.0] * N

    for i in range(N):
        if not ocr_results[i].has_text or not i_feats[i]:
            continue
        ni = math.sqrt(sum(idf.get(t, 0.4) ** 2 for t in i_feats[i])) + 1e-6
        row = [0.0] * M
        for j in range(M):
            inter = i_feats[i] & u_feats[j]
            if inter:
                nj = math.sqrt(sum(idf.get(t, 0.4) ** 2 for t in u_feats[j])) + 1e-6
                row[j] = sum(idf.get(t, 0.4) ** 2 for t in inter) / math.sqrt(ni * nj)
        mx = max(row) if row else 0.0
        raw_peak[i] = mx
        if mx >= 1.1:
            # Chuẩn hóa theo đỉnh của từng trang & cắt nhiễu nền để đoạn dài không ăn gian điểm
            sim[i] = [max(0.0, (v / mx) - 0.18) for v in row]

    avg_len = M / float(N)
    max_span = max(55, int(avg_len * 4.8))
    NEG = -1e18
    dp = [[NEG] * (M + 1) for _ in range(N + 1)]
    prv = [[0] * (M + 1) for _ in range(N + 1)]
    dp[0][0] = 0.0

    for i in range(N):
        has_txt = ocr_results[i].has_text and raw_peak[i] >= 1.1
        reg_coeff = 0.015 if has_txt else 0.12  # Ảnh không chữ sẽ giữ nhịp độ dài đều đặn giữa 2 mốc neo
        for a in range(i, M - (N - 1 - i)):
            if dp[i][a] <= NEG * 0.5:
                continue
            hi_b = M if i == N - 1 else min(M - (N - 1 - i), a + max_span)
            lo_b = M if i == N - 1 else (a + 1)

            top_vals: list[float] = []
            head_max = 0.0
            # Tính nhanh cho trường hợp i == N - 1 khi lo_b == M > a + 1
            for b in range(a + 1, hi_b + 1):
                v = sim[i][b - 1]
                if v > 0.0:
                    top_vals.append(v)
                    top_vals.sort(reverse=True)
                    if len(top_vals) > 5:
                        top_vals.pop()
                if b - a <= 3 and v > head_max:
                    head_max = v
                if b < lo_b:
                    continue

                heading_bonus = 0.25 if units[a].is_heading else 0.0
                ai_bonus = 0.0
                if ai_start_priors and i in ai_start_priors:
                    target_a = ai_start_priors[i]
                    sigma = max(2.5, avg_len * 0.45)
                    dist = abs(a - target_a)
                    # Tăng trọng số mạnh hơn cho ảnh không có chữ hoặc lời thoại ít khớp
                    w_ai = 2.4 if not has_txt else 1.15
                    ai_bonus = w_ai * math.exp(-0.5 * (dist / sigma) ** 2)
                reg = 0.0 if i == N - 1 else -reg_coeff * (((b - a) - avg_len) / max(1.0, avg_len)) ** 2
                sc = dp[i][a] + sum(top_vals) + 0.85 * head_max + heading_bonus + ai_bonus + reg
                if sc > dp[i + 1][b]:
                    dp[i + 1][b] = sc
                    prv[i + 1][b] = a

    cut_pts = [M]
    cur = M
    for i in range(N, 0, -1):
        cur = prv[i][cur]
        cut_pts.append(cur)
    cut_pts.reverse()

    spans: list[tuple[int, int]] = []
    confidences: list[float] = []
    for i in range(N):
        a, b = cut_pts[i], cut_pts[i + 1]
        spans.append((a, b))
        if not ocr_results[i].has_text:
            confidences.append(0.45)  # Nội suy cho ảnh không chữ
        else:
            local_best = max(sim[i][a:b]) if b > a else 0.0
            # Quy đổi về thang độ tin cậy 0.0 -> 0.99 dễ hiểu cho người dùng
            conf = min(0.99, max(0.25, (local_best / 0.82) * min(1.0, raw_peak[i] / 5.0)))
            confidences.append(round(conf, 2))

    return spans, confidences


def build_aligned_timeline(
    image_paths: list[Path],
    audio_path: Path,
    script_path: Optional[Path],
    settings: SyncSettings,
    progress: AlignProgressCb = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> tuple[list[ClipSegment], float]:
    """Chạy trọn bộ quy trình đồng bộ: Dò Audio + VAD -> OCR Ảnh -> Khớp Kịch bản/Whisper -> Hút khoảng lặng."""
    if not image_paths:
        raise ValueError("Chưa có ảnh truyện tranh nào để đồng bộ.")
    if not audio_path or not audio_path.is_file():
        raise ValueError(f"Không tìm thấy tệp âm thanh giọng đọc: {audio_path}")

    def report(msg: str, pct: float):
        if progress:
            progress(msg, min(1.0, max(0.0, pct)))

    report("Đang kiểm tra thời lượng tệp âm thanh...", 0.02)
    ainfo = media.probe_audio(audio_path)
    total_dur = ainfo.duration
    if total_dur <= 0.5:
        raise ValueError("Tệp âm thanh quá ngắn hoặc không đọc được thời lượng.")

    with tempfile.TemporaryDirectory(prefix="nzcomic_sync_") as tmp_dir:
        wav_path = Path(tmp_dir) / "voice_16k.wav"
        report("Đang giải mã sóng âm 16kHz để dò khoảng nghỉ giọng đọc...", 0.05)
        media.extract_wav_16k(
            audio_path,
            wav_path,
            duration=total_dur,
            progress=lambda p: report("Giải mã sóng âm 16kHz...", 0.05 + 0.10 * p),
            should_stop=should_stop,
        )
        samples = media.read_wav_mono_16k(wav_path)

    report("Đang phân tích khoảng nghỉ lấy hơi (VAD)...", 0.17)
    silences, rms_env, hop_sec = media.detect_silences(samples, sr=16000)

    # Bước 2: OCR toàn bộ ảnh truyện theo thứ tự tự nhiên
    def _ocr_prog(done: int, total: int, msg: str):
        report(msg, 0.20 + 0.25 * (done / max(1, total)))

    ocr_list = ocr.extract_ocr_batch(
        image_paths,
        mode=settings.ocr_mode,
        use_cache=True,
        progress=_ocr_prog,
        should_stop=should_stop,
    )

    # Bước 3: Xây dựng danh sách TextUnit có mốc thời gian chuẩn
    has_script = script_path is not None and script_path.is_file()
    units: list[TextUnit] = []

    need_whisper = (settings.sync_mode == "ai_whisper") or (not has_script)
    asr_res: Optional[transcribe.AsrTranscript] = None
    if need_whisper:
        asr_res = transcribe.transcribe_voiceover(
            audio_path=audio_path,
            audio_samples_16k=samples,
            duration=total_dur,
            language="vi",
            model_name=settings.whisper_model,
            device="auto",
            use_cache=True,
            status=lambda stg, p: report(stg, 0.46 + 0.38 * p),
            should_stop=should_stop,
        )

    report("Đang đối sánh đơn điệu Ảnh truyện ↔ Văn bản ↔ Giọng đọc...", 0.87)
    if has_script and script_path is not None:
        units = parse_script_units(script_path)
        if asr_res is not None and asr_res.segments:
            align_units_to_whisper(units, asr_res, total_dur)
        else:
            _assign_proportional_times(units, total_dur)
    else:
        assert asr_res is not None
        for idx, seg in enumerate(asr_res.segments):
            units.append(
                TextUnit(
                    index=idx,
                    text=seg.text,
                    is_heading=bool(_HEADING_RE.match(seg.text)),
                    weight=max(1.0, seg.end - seg.start),
                    start_sec=seg.start,
                    end_sec=seg.end,
                )
            )
        if units:
            units[0].start_sec = 0.0
            units[-1].end_sec = round(total_dur, 3)

    if not units:
        # Dự phòng cuối: chia đều thời lượng cho toàn bộ ảnh
        step = total_dur / len(image_paths)
        clips = [
            ClipSegment(
                index=i,
                image_path=str(p),
                start_sec=round(i * step, 3),
                end_sec=round(total_dur if i == len(image_paths) - 1 else (i + 1) * step, 3),
                ocr_text=ocr_list[i].display_text,
                matched_text="(Chia đều tự động)",
                confidence=0.4,
            )
            for i, p in enumerate(image_paths)
        ]
        report("Hoàn tất đồng bộ!", 1.0)
        return clips, total_dur

    ai_priors: dict[int, int] = {}
    ai_reasons: dict[int, str] = {}
    if settings.ai_reasoning and ocr.qwen3vl_available():
        report("Qwen3-VL-4B đang suy luận ngữ cảnh text giọng đọc (Intro / Diễn biến / Outro)...", 0.89)
        ai_priors, ai_reasons = infer_audio_scene_priors(
            ocr_list,
            units,
            status_cb=lambda m: report(m, 0.91),
        )

    report("Đang đối sánh đơn điệu Ảnh truyện ↔ Văn bản ↔ Giọng đọc...", 0.94)
    spans, confidences = segment_images_to_units(ocr_list, units, ai_start_priors=ai_priors)

    # Bước 4: Tính mốc thời gian chuyển ảnh và hút vào khoảng lặng giọng đọc (Silence Snapping)
    N = len(image_paths)
    raw_cuts = [0.0]
    for i in range(1, N):
        u_idx = min(len(units) - 1, max(0, spans[i][0]))
        raw_cuts.append(units[u_idx].start_sec)
    raw_cuts.append(total_dur)

    min_clip = max(0.8, min(settings.min_clip_sec, total_dur / max(2, N * 2)))
    for i in range(1, N):
        lo = raw_cuts[i - 1] + min_clip
        hi = total_dur - (N - i) * min_clip
        t_cand = min(hi, max(lo, raw_cuts[i]))
        if settings.snap_silence:
            snap_hi = min(hi, raw_cuts[i + 1] - min_clip * 0.5) if i + 1 <= N else hi
            t_cand = media.snap_to_silence(
                t_cand,
                silences=silences,
                rms=rms_env,
                hop_sec=hop_sec,
                min_bound=lo,
                max_bound=max(lo, snap_hi),
                window_sec=0.90,
            )
        raw_cuts[i] = round(t_cand, 3)

    raw_cuts[0] = 0.0
    raw_cuts[N] = round(total_dur, 3)

    clips: list[ClipSegment] = []
    for i in range(N):
        a, b = spans[i]
        preview_paras = [units[j].text for j in range(a, min(b, a + 3)) if j < len(units)]
        matched_preview = " / ".join(preview_paras)
        if b - a > 3:
            matched_preview += f" … (+{b - a - 3} đoạn)"
        is_chap = (
            (a < len(units) and units[a].is_heading)
            or bool(re.search(r"\b(chương|phần|chung)\s*\d+", fold_vi(ocr_list[i].display_text)))
        )
        clips.append(
            ClipSegment(
                index=i,
                image_path=str(image_paths[i]),
                start_sec=raw_cuts[i],
                end_sec=raw_cuts[i + 1],
                ocr_text=ocr_list[i].display_text,
                matched_text=matched_preview,
                para_start=a,
                para_end=b,
                confidence=confidences[i],
                is_new_chapter=(i > 0 and is_chap),
                ai_reason=ai_reasons.get(i, ""),
            )
        )

    report("Đã đồng bộ chính xác toàn bộ ảnh truyện với giọng đọc!", 1.0)
    return clips, total_dur
