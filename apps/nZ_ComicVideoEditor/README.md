# nZ ComicVideoEditor

Ứng dụng Desktop Python tiếng Việt trong hệ sinh thái **nZ System** giúp tự động xác định vị trí ghép ảnh truyện tranh với giọng đọc & kịch bản, tạo hiệu ứng chuyển cảnh mượt mà và kết xuất video bằng GPU NVIDIA NVENC.

## Tính năng nổi bật

- **100% Local & 0 Token API**: Kết hợp OCR tiếng Việt (`WinOCR` + `RapidOCR PP-OCRv6`), AI `faster-whisper` trên GPU CUDA, dò khoảng lặng giọng đọc (VAD) và thuật toán quy hoạch động đơn điệu Top-K.
- **Kéo & Thả thông minh**: Thả nguyên thư mục dự án (chứa thư mục `Image/`, tệp âm thanh `.mp3/.wav` và tệp văn bản `.txt`) hoặc thả lẻ từng mục. Tự động sắp xếp ảnh theo thứ tự tự nhiên (`1, 2, ..., 10, 25`).
- **Tùy chọn Kích thước & Dàn trang**: YouTube 16:9 (`1080p`, `2K`, `4K`, `720p`), TikTok/Shorts Dọc 9:16 (`1080×1920`), Truyện tranh 3:4, Vuông 1:1 hoặc tùy chỉnh `Rộng × Cao`, kèm chế độ **Nền mờ nghệ thuật (Blur Backdrop)** giữ trọn 100% chữ thoại không bị cắt.
- **Hiệu ứng Chuyển cảnh Mượt & Xem trước trực tiếp**: 14 kiểu chuyển cảnh `xfade` (Mờ dần, Hòa tan, Tự động theo nhịp chương truyện, Lật/Cuộn trang, Mở vòng tròn...) kèm trình phát nghe thử và xem trực tiếp điểm chuyển cảnh ngay trong app.
- **Đa định dạng Dữ liệu Đầu ra**:
  - Video hoàn chỉnh (`.mp4`, `.mkv`, `.mov` — `H.264/HEVC/AV1 NVENC` hoặc `x264`)
  - Danh sách ghép `FFmpeg Concat` (`_concat.txt`)
  - Bảng dữ liệu Timeline (`_timeline.json` & `_timeline.csv` chuẩn UTF-8 BOM cho Excel)
  - Phụ đề khớp từng cảnh (`.srt`)

## Chạy nhanh

```powershell
# Giao diện Desktop
nz-comic gui

# Dựng tự động qua CLI
nz-comic build "D:\Audio\Down\NuHoangMeo" --size 1920x1080 --transition fade

# Dựng bằng bộ dựng nzm mới (GPU, một lượt)
nz-comic build "D:\Audio\Down\NuHoangMeo" --engine nzm
```

## Bộ dựng video: hiện tại (FFmpeg) hoặc nzm (mới)

Mục **Bộ dựng video** trong phần xuất của app (hoặc `--engine classic|nzm` ở CLI; env `NZ_COMIC_ENGINE`) chọn một trong hai luồng, lựa chọn được nhớ cho lần mở sau. Mặc định vẫn là luồng hiện tại.

| | Hiện tại (`classic`) | nzm mới (`nzm`) |
|---|---|---|
| Cách dựng | Pillow dàn khung từng trang, FFmpeg từng cảnh + từng chuyển cảnh, nối, ghép tiếng | Cả dự án thành **một** timeline, `nzm run` dựng một lượt trên GPU (D3D11), H.264 phần cứng mã hóa thẳng từ VRAM |
| Định dạng / codec | MP4/MKV/MOV, H.264/HEVC/AV1, x264/NVENC | **Chỉ MP4 + H.264** |
| Dàn trang | blur_bg, contain_dark, contain_paper, cover, stretch | blur_bg, contain_dark, contain_paper, cover (không có *kéo giãn*) |
| Âm thanh | mọi định dạng FFmpeg đọc được | `.wav` / `.mp3` |
| Tốc độ (24 trang, 96 s, 1080p30, RTX 5060) | ~24 s | ~5–7 s |

nzm là **lựa chọn có phạm vi**: dự án nằm ngoài phạm vi (MKV/MOV, HEVC/AV1, kéo giãn, âm thanh khác .wav/.mp3, xuất bộ ảnh dàn khung, xuất thử N cảnh) hoặc nzm lỗi giữa chừng thì app **tự dựng lại bằng luồng hiện tại** và ghi lý do vào phần "Ghi chú" của báo cáo xuất. Một vài kiểu chuyển cảnh được ánh xạ gần đúng (`fadeblack`, `fadewhite`, `wipeleft/right`, `circleopen`) — được ghi chú khi dùng. Mốc cắt giữ nguyên từng khung với giọng đọc.

nzm là thư viện dùng chung `nz-media` của nZ System: cài app với thành phần **Dựng video bằng nzm** hoặc chạy `nz runtime install nz-media`. Chưa cài thì mục chọn nzm bị làm mờ và app dùng luồng hiện tại.
