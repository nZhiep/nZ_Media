"""Danh mục kích thước khung hình, chế độ căn ảnh, hiệu ứng chuyển cảnh mượt và chuyển động Ken Burns."""
from __future__ import annotations

# (id, nhãn tiếng Việt, width, height) — width=0, height=0 nghĩa là Tự nhập
RESOLUTION_PRESETS: list[tuple[str, str, int, int]] = [
    ("yt_1080p", "YouTube / Ngang Full HD 16:9 (1920 × 1080)", 1920, 1080),
    ("yt_1440p", "YouTube 2K QHD 16:9 (2560 × 1440)", 2560, 1440),
    ("yt_4k", "YouTube 4K UHD 16:9 (3840 × 2160)", 3840, 2160),
    ("hd_720p", "HD Gọn nhẹ 16:9 (1280 × 720)", 1280, 720),
    ("tiktok_1080", "TikTok / Reels / Shorts Dọc 9:16 (1080 × 1920)", 1080, 1920),
    ("comic_3_4", "Truyện tranh Dọc Chuẩn 3:4 (1440 × 1920)", 1440, 1920),
    ("square_1080", "Vuông Facebook / Instagram 1:1 (1080 × 1080)", 1080, 1080),
    ("custom", "Tùy chỉnh kích thước (Nhập Rộng × Cao)...", 0, 0),
]

FIT_MODES: list[tuple[str, str]] = [
    ("blur_bg", "Vừa khung + Nền mờ nghệ thuật (Giữ trọn chữ truyện, đẹp nhất)"),
    ("contain_dark", "Vừa khung + Nền đen điện ảnh"),
    ("contain_paper", "Vừa khung + Nền giấy truyện sáng"),
    ("cover", "Phủ kín khung hình (Cắt viền thừa)"),
    ("stretch", "Kéo giãn vừa khít khung"),
]

# Danh mục hiệu ứng chuyển cảnh mượt (tương thích hoàn toàn bộ lọc xfade của FFmpeg)
TRANSITION_PRESETS: list[tuple[str, str]] = [
    ("fade", "Mờ dần mượt mà (Crossfade — Khuyên dùng)"),
    ("dissolve", "Hòa tan êm (Dissolve)"),
    ("auto_comic", "Tự động theo nhịp truyện (Mờ dần + Lật trang khi sang Chương mới)"),
    ("fadeblack", "Chuyển êm qua màn tối (Fade Black)"),
    ("fadewhite", "Chuyển sáng hồi ức (Fade White)"),
    ("smoothleft", "Lướt mượt sang trái (Smooth Left)"),
    ("smoothright", "Lướt mượt sang phải (Smooth Right)"),
    ("slideleft", "Lật đẩy trang sang trái (Slide Left)"),
    ("slideright", "Lật đẩy trang sang phải (Slide Right)"),
    ("slideup", "Cuộn trang truyện lên trên (Slide Up)"),
    ("slidedown", "Cuộn trang truyện xuống dưới (Slide Down)"),
    ("wipeleft", "Quét trang sang trái (Wipe Left)"),
    ("wiperight", "Quét trang sang phải (Wipe Right)"),
    ("circleopen", "Mở vòng tròn điện ảnh (Circle Open)"),
    ("none", "Cắt thẳng tức thì (Không hiệu ứng — Xuất nhanh nhất)"),
]

KEN_BURNS_MODES: list[tuple[str, str]] = [
    ("none", "Giữ khung tĩnh sắc nét (Đọc chữ thoại dễ nhất & Render cực nhanh)"),
    ("gentle_zoom_in", "Phóng nhẹ vào tâm (Zoom In 1.00x → 1.06x)"),
    ("gentle_zoom_out", "Thu nhẹ mở rộng cảnh (Zoom Out 1.06x → 1.00x)"),
    ("alternate", "Luân phiên Phóng / Thu điện ảnh giữa các trang"),
    ("pan_vertical", "Lia dọc trang truyện từ trên xuống dưới"),
]

ENCODER_PRESETS: list[tuple[str, str]] = [
    ("auto", "Tự động ưu tiên GPU NVIDIA NVENC (Nhanh nhất)"),
    ("h264_nvenc", "H.264 NVIDIA NVENC (Chuẩn YouTube / TikTok, cực nhanh)"),
    ("hevc_nvenc", "H.265 / HEVC NVIDIA NVENC (File nhẹ, nét cao)"),
    ("av1_nvenc", "AV1 NVIDIA NVENC (Thế hệ mới RTX 40/50)"),
    ("libx264", "H.264 CPU x264 (Tương thích mọi máy)"),
]

SYNC_MODES: list[tuple[str, str]] = [
    ("ai_whisper", "AI Chuẩn xác cao (Whisper GPU + OCR + Văn bản + Hút khoảng lặng)"),
    ("fast_vad", "Siêu tốc 3 giây (OCR + Tỷ lệ âm tiết Văn bản + Sóng âm VAD)"),
]

OCR_MODES: list[tuple[str, str]] = [
    ("qwen3vl", "Qwen3-VL-4B AI Vision (Chuẩn nhất — Hiểu cả chữ Việt, dịch ngoại ngữ & mô tả hình)"),
    ("winocr", "WinOCR Siêu tốc (~0.2s/ảnh — Rất nhanh cho truyện nhiều chữ)"),
    ("hybrid", "Kết hợp Kép (WinOCR + RapidOCR Tiếng Việt có dấu)"),
    ("rapidocr", "RapidOCR Tiếng Việt ONNX (Độc lập hệ điều hành)"),
]


def resolve_xfade_name(transition_id: str, clip_index: int = 0, is_new_chapter: bool = False) -> str:
    """Trả về tên bộ lọc xfade thực tế của FFmpeg cho điểm chuyển giữa clip_index và clip_index+1."""
    if transition_id == "none":
        return "none"
    if transition_id == "auto_comic":
        if is_new_chapter:
            return "fadeblack"
        cycle = ("fade", "fade", "smoothleft", "fade")
        return cycle[clip_index % len(cycle)]
    valid = {k for k, _ in TRANSITION_PRESETS if k not in ("none", "auto_comic")}
    return transition_id if transition_id in valid else "fade"


def transition_label(transition_id: str) -> str:
    if transition_id == "default":
        return "Theo mặc định"
    for k, lbl in TRANSITION_PRESETS:
        if k == transition_id:
            return lbl.split(" (")[0]
    return transition_id
