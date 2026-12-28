# Tiến độ

## M1 — lõi CLI (2026-12-11) ✅ trên CPU
- Tách âm (ffmpeg) → faster-whisper + VAD + thời gian từng từ → lọc câu bịa → chia dòng → SRT/ASS → khắc chữ / phụ đề rời.
- 5 cách hiện chữ: line, word, karaoke, char, single. 5 mẫu kiểu chữ.
- Đã thử trên video mẫu (`samples/test_vi.mp4`, CPU, model small): nhận dạng 8s, khắc chữ ~3s;
  3 giây im lặng không sinh câu bịa; âm thanh xuất ra giống bản gốc từng bit (md5).
- ffmpeg dùng bản đi kèm imageio-ffmpeg 9.0.2 (có libass + NVENC). Có thể đặt `bin/ffmpeg.exe` để thay.
- ctranslate2 4.9.2: CUDA 12, có mã sm_86 / sm_100 / sm_120 → chạy được RTX 4060 và 5060; cuDNN 9 đi kèm, cuBLAS cài qua `requirements-gpu.txt`.

### Chưa kiểm tra (cần máy có GPU)
- [ ] `nzcap info` trên RTX 4060 và RTX 5060
- [ ] video 1 giờ: thời gian nhận dạng (large-v3, batched) và khắc chữ NVENC
- [ ] video dọc quay điện thoại (có góc xoay)

### Ghi chú kỹ thuật
- PyAV 19 không tương thích `decode_audio` của faster-whisper 1.2.1 → tự đọc WAV bằng numpy.
- Python 3.14.

## M2 — nhạc và lời bài hát (2026-12-11) ✅ trên CPU
- `audio_classify.py`: AST (MIT/ast-finetuned-audioset) → nhãn lời nói / lời hát / nhạc cho từng từ.
- `separate.py`: Demucs htdemucs tách giọng theo khối 60s (RAM/VRAM ổn với video 1 giờ); tự bật khi nhạc nền >= 30%.
- CLI: `--lyrics skip|keep|mark`, `--music-text drop|keep`, `--separate`, `--classify`. File .nzcap.json cũ (M1) được
  gắn nhãn bổ sung, không nhận dạng lại.
- Sửa khung lẻ cuối câu: khung ngắn hơn 35% khung trước → gộp hoặc chia lại cho cân.
- Thử `samples/test_music.mp4` (nhạc tổng hợp + lời nói, `tools/make_music_sample.py`):
  - điểm AST: chỉ nhạc → nhạc 0.59–0.67 / nói 0.01; nói đè nhạc → nói 0.50 / nhạc 0.31; nói trơn → nói 0.8.
  - tách giọng bật tự động; nhờ tách giọng model small nghe đúng "cách" (không tách thì nghe "tác").
  - đoạn chỉ có nhạc không sinh chữ.
  - đường lời bài hát (skip / mark) thử bằng nhãn giả lập: chạy đúng.
- Tốc độ CPU (máy dev): AST ~1.4s / 10s âm thanh; video 30s mất 45s khi bật tách giọng.

### Chưa kiểm tra
- [ ] **Giọng hát thật**: chưa có mẫu bài hát → ngưỡng `sing_threshold` chưa được chỉnh trên dữ liệu thật.
- [ ] torch cu128 + ctranslate2 cùng một tiến trình trên GPU (hai bộ DLL CUDA) — kiểm tra trên 4060/5060.
- [ ] Video 1 giờ trên GPU: thời gian quét + tách giọng + nhận dạng + phân loại.

## M3 — giao diện (2026-12-11) ✅ trên CPU
- `app.py` / `nZ_CaptionVideo.bat` / lối tắt Desktop. PySide6 6.12, giao diện tối.
- Xem trước bằng Qt Multimedia + lớp chữ libass (không cần mpv). Kéo chữ trên khung hình để đặt vị trí.
- Tab Kiểu chữ (mẫu, 5 cách hiện, hiệu ứng, font, màu, viền, bóng, khung nền, neo/lề/vị trí tự do, chia dòng),
  tab Nhận dạng (model, thiết bị, từ khóa, lọc câu bịa, tách giọng, lời hát, chữ trên nhạc), tab Xuất.
- Danh sách phụ đề: sửa chữ/thời gian/loại, tách tại con trỏ, gộp, xóa, nghe câu, tìm & thay; tô màu lời hát/nhạc.
- Chạy nền + Hủy cho nhận dạng và xuất; tự lưu dự án; nhớ kiểu chữ lần trước (QSettings).
- Đã thử bằng script tự động (mở, nhận dạng, sửa, tách, gộp, xuất): chạy đúng, âm thanh xuất giống gốc từng bit.

### Sửa sau góp ý đầu tiên (video TikTok dọc 576×1024)
- Lỗi "xuất không thấy chữ": chữ CÓ trong video nhưng quá nhỏ (~29px, <3% chiều cao) và sát đáy (bị nút TikTok che).
- Video dọc giờ: tự nâng chữ khỏi 14% đáy (`portrait_safe`, có ô tắt), mặc định 24 ký tự/dòng
  (ngang vẫn 42). Cỡ chữ giữ như ban đầu (đã thử phóng ×1.45, user muốn bỏ — `PORTRAIT_BOOST = 1.0`). Dự án cũ của video dọc còn để 42 được tự đổi thành 24 khi mở lại.

### Còn thiếu / để M4
- Dòng thời gian có sóng âm + dải màu lời nói / nhạc / lời hát, kéo mép để chỉnh thời gian.
- Hoàn tác (Ctrl+Z) khi sửa phụ đề.
- Thư viện mẫu kiểu chữ tự lưu (hiện mới có Lưu/Mở file .json).
- Font riêng (.ttf) trong giao diện.
- Chưa thử giao diện với video 1 giờ (luồng lớp chữ khi tua nhiều).

## 1.0.0 — đóng gói & phát hành (2026-12-11)
- Logo (assets/), icon cho app / .exe / trình cài đặt.
- PyInstaller onedir (~1 GB, torch CPU) → Inno Setup (~255 MB, cài cho user, không cần admin).
  Đã thử: cài im lặng → `--selftest` từ bản đã cài → gỡ: đều OK.
- Gói GPU tải trong app (cuBLAS 12.9.2.10 + cuDNN 9.10.2.21 khớp ctranslate2 4.9.2) → %LOCALAPPDATA%\nZ_CaptionVideo\cuda.
  Đã thử luồng tải/kiểm SHA/giải nén bằng gói nhỏ; **chưa thử trên card NVIDIA thật**.
- Gotcha: transformers 5 bật "kernels" mặc định → bản đóng gói lỗi; đã tắt (USE_HUB_KERNELS=0, use_kernels=False).
- Gotcha: Git Bash đổi `/DAppVersion=…` thành đường dẫn → gọi ISCC bằng PowerShell hoặc MSYS_NO_PATHCONV=1.
- Phát hành: tag vX.Y.Z → .github/workflows/release.yml.
