# nZ_CaptionVideo — Thiết kế

App desktop (cửa sổ riêng) tự động tạo phụ đề từ âm thanh video và lồng vào video.
Máy chạy thật: RTX 4060 / RTX 5060 (8GB VRAM). Máy dev: chỉ CPU.

## Luồng xử lý
```
Video → ① tách âm (ffmpeg, 16kHz mono, file gốc không đụng)
      → ② phân loại âm thanh: lời nói / nhạc / lời hát / im lặng / ồn   (M2)
      → ③ nhận dạng: faster-whisper large-v3 (GPU int8_float16) — VAD bật
      → ④ thời gian từng từ (word timestamps)
      → ⑤ lọc câu "bịa" (hallucination), câu lặp
      → ⑥ chia dòng phụ đề → ⑦ ASS/SRT → khắc vào video hoặc phụ đề rời
```

## Quyết định đã duyệt (2026-12-11)
1. Giao diện: PySide6 (Qt). *Đổi lúc làm M3:* không dùng mpv (phải tải DLL ngoài) — video phát bằng Qt Multimedia,
   lớp chữ vẽ bằng bộ lọc `ass` của chính ffmpeg trên nền trong suốt → vẫn xem trước = kết quả xuất.
2. Mô hình: Whisper large-v3 mặc định; tùy chọn PhoWhisper.
3. Demucs tách giọng chỉ bật khi phát hiện nhiều nhạc.
4. Định dạng kiểu chữ nội bộ: ASS.
5. RTX 5060 (Blackwell, CUDA 12.8+) — kiểm tra sớm bằng `nzcap info`.
6. Mốc: M1 lõi CLI → M2 nhạc/lời hát + lọc → M3 giao diện → M4 hiệu ứng/mẫu/timeline → M5 đóng gói.

## Âm thanh
Luôn `-c:a copy` — âm thanh giống bit-for-bit bản gốc. Nếu codec âm thanh không hợp
container MP4 thì tự chuyển sang MKV.

## Chế độ hiện chữ (ASS)
| mode | mô tả |
|---|---|
| `line` | hiện cả câu một lần |
| `word` | hiện dần từng từ theo lời đọc (bố cục giữ cố định, không nhảy) |
| `karaoke` | cả câu hiện sẵn, từ đang đọc đổi màu (`\kf`) |
| `char` | gõ từng chữ cái |
| `single` | mỗi lần chỉ một từ, chữ to (kiểu TikTok) |

## Cấu trúc code
```
nzcap/
  config.py     thiết bị (CUDA/CPU), chọn model, nạp DLL CUDA
  media.py      ffmpeg, đọc thông tin video, tách âm
  transcribe.py faster-whisper + VAD + word timestamps
  filters.py    lọc hallucination
  segmenter.py  chia dòng phụ đề
  style.py      kiểu chữ + mẫu có sẵn
  subtitles.py  xuất SRT / ASS (các mode)
  render.py     khắc chữ (NVENC → fallback x264) / phụ đề rời
  project.py    lưu/đọc kết quả nhận dạng (.nzcap.json)
  audio_classify.py  AST (AudioSet) → lời nói / lời hát / nhạc theo cửa sổ 10s   (M2)
  separate.py   Demucs htdemucs tách giọng, xử lý khối 60s                    (M2)
  doc.py        danh sách phụ đề sửa được (sửa chữ giữ thời gian từ, tách, gộp, tìm & thay)   (M3)
  gui/          main_window, preview (video + lớp chữ libass), panels, captions_panel, workers, theme (M3)
cli.py · app.py
```

## M2 — nhạc và lời bài hát
```
âm 16k ─┬─ quét thưa (10s mỗi 30s) bằng AST → tỉ lệ nhạc ── >= 30% → Demucs tách giọng
        │                                                        │
        │                                       Whisper nghe trên GIỌNG đã tách (hoặc âm gốc)
        └─ AST chấm các vùng có chữ (cửa sổ <= 10s, trên âm GỐC) → nhãn từng từ
```
- Nhãn: `hát >= 0.25 và hát >= 0.7 × nói` → lyrics; `nói >= 0.15` → speech; `nhạc >= 0.4` → music; còn lại speech.
- Nhãn lưu trong .nzcap.json theo từng từ; lúc xuất mới áp chính sách (skip/keep/mark, drop/keep).
- Khung phụ đề ngắt khi đổi loại; lời hát được đánh dấu bằng `{\i1}♪ … ♪`.
- GPU 8GB: AST fp16 (~0.4GB) + Demucs (~1–2GB) + Whisper large-v3 int8 (~3GB) — Demucs giải phóng trước khi nạp Whisper.

## M3 — giao diện
- Xem trước: `QGraphicsView` = `QGraphicsVideoItem` + lớp ảnh chữ RGBA.
  Lớp chữ: `ffmpeg -f lavfi color=black@0,format=rgba,setpts=PTS+t/TB,ass=sub.ass:alpha=1` → rawvideo RGBA.
  Đang dừng: vẽ 1 khung; đang phát: luồng 25 hình/s, đệm tối đa 2s, tự khởi động lại khi tua.
- Kéo chuột trên khung hình → `pos_x/pos_y` (% khung) → vẽ lại sau 30ms.
- Sửa phụ đề lưu trong `.nzcap.json` (`captions`, `ui`). Đổi chia dòng khi đã sửa → chỉ chia lại dòng trong
  từng khung (giữ phần sửa); đổi chính sách lời hát khi đã sửa → hỏi trước khi dựng lại.
