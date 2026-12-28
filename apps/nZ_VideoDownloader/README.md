# nZ VideoDownloader

Ứng dụng tải video **Douyin không logo** (MP4, MP3 có metadata, bộ ảnh Slide) và đa nền tảng (TikTok, YouTube, Bilibili...) tích hợp vào hệ sinh thái **nZ System**.

## Tính năng chính
- **Tự lọc link thông minh:** Dán trực tiếp đoạn văn bản chia sẻ từ app Douyin (chứa `v.douyin.com/...`), hoặc dán nhiều link cùng lúc.
- **Đầy đủ MP4 / MP3 / Bộ ảnh:** Tải video gốc không watermark, tách nhạc MP3 (192/320 kbps) tự gắn tag tiêu đề/tác giả/ảnh bìa bằng `imageio-ffmpeg` + `mutagen`, hoặc tải trọn bộ ảnh slide.
- **Tự động Cookie 3 tầng:**
  1. Thử phân tích không cần cookie trước.
  2. Tự động trích xuất cookie `douyin.com` từ trình duyệt (Edge / Chrome / Brave / Firefox) khi Douyin yêu cầu phiên.
  3. Hỗ trợ mở trang Douyin để người dùng tự đăng nhập/xác minh hoặc dán cookie thủ công khi cần.
- **Giao diện Desktop PySide6** đồng bộ nZ System + **CLI `nzdl`**.

## Cài đặt qua nZ System
```powershell
bin\nz.bat install video_downloader
```

## Sử dụng CLI
```powershell
nzdl "https://v.douyin.com/xxxx/" --format mp4
nzdl "https://v.douyin.com/xxxx/" --format mp3 --mp3-bitrate 320
nzdl "https://v.douyin.com/xxxx/" --format both
```
