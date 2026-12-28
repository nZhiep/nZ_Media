## nZ_CaptionVideo 1.0.0

Tự động nghe âm thanh video (tiếng Việt) → tạo phụ đề → lồng vào video. Âm thanh luôn giữ nguyên bản gốc.

### Cài đặt
1. Tải **nZ_CaptionVideo-1.0.0-Setup.exe** ở mục *Assets* bên dưới và chạy.
   Cài cho người dùng hiện tại, không cần quyền quản trị. Windows 10/11 64-bit.
2. Mở **nZ_CaptionVideo** từ Desktop hoặc menu Start.
3. Máy có card NVIDIA (RTX 4060 / 5060…): app sẽ hỏi tải **gói GPU** (~1,2 GB, một lần) để nhận dạng nhanh
   và dùng mô hình chính xác nhất (large-v3). RTX 50 cần driver NVIDIA 570 trở lên.

> Windows SmartScreen có thể cảnh báo vì file chưa ký số: bấm **More info → Run anyway**.
> Lần nhận dạng đầu tiên app tải mô hình nhận dạng (CPU: ~0,5 GB · GPU: ~3 GB) — cần internet.

### Tính năng
- Nhận dạng lời nói tiếng Việt (faster-whisper), thời gian đến từng từ; lọc câu "bịa" lúc im lặng.
- Nhận diện **lời bài hát / nhạc nền**: bỏ qua, giữ, hoặc đánh dấu ♪; tự tách giọng khỏi nhạc khi nhạc nhiều.
- 5 cách hiện chữ: cả câu · hiện dần từng từ · karaoke · gõ từng chữ · từng từ một (kiểu TikTok).
- Chỉnh font, cỡ, màu, viền, bóng, khung nền, hiệu ứng; **kéo chữ trên khung hình** để đặt vị trí.
- Xem trước chính xác như kết quả xuất; sửa / tách / gộp / tìm & thay phụ đề.
- Xuất: khắc chữ vào hình (NVENC trên card NVIDIA) hoặc phụ đề rời; kèm .srt / .ass.
- Video dọc: tự đẩy chữ lên khỏi vùng nút TikTok/Reels.

### Hạn chế đã biết
- Nhận diện lời bài hát chưa được chỉnh trên nhiều bài hát thật.
- Trên CPU: nhận dạng và tách giọng chậm; với video dài nên dùng máy có card NVIDIA.
