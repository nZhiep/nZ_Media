# Cô Bé Quàng Khăn Đỏ — Dự Án Hoạt Hình 2D Ngắn (2 Phút) trên `nZ_Media`

Dự án phim hoạt hình 2D (`1920×1080`, `30 fps`, `H.264 + AAC 48 kHz`) thiết kế theo lộ trình **4 Đợt × 30 giây** trên động cơ `nzm.exe`:

| Đợt | Tệp Timeline | Khoảng thời gian | Nội dung | Trạng thái |
|---|---|---|---|---|
| **Đợt 1** | `part1.json` | `0:00 – 0:30` (900 khung) | Cảnh 1: Lời dặn của Mẹ ở hiên nhà · Cảnh 2: Đường mòn bìa rừng hoa nắng | Đã hoàn thành (`out/khan_do/part1.mp4`) |
| **Đợt 2** | `part2.json` | `0:30 – 1:00` (900 khung) | Cảnh 3: Gặp Sói Xám ở ngã rẽ · Cảnh 4: Đồi hoa & Sói chạy tắt | Đã hoàn thành (`out/khan_do/part2.mp4`) |
| **Đợt 3** | `part3.json` | `1:00 – 1:30` (900 khung) | Cảnh 5: Ngoài nhà Bà · Cảnh 6: Ba câu hỏi kinh điển trong phòng Bà | Đã hoàn thành (`out/khan_do/part3.mp4`) |
| **Đợt 4** | `part4.json` | `1:30 – 2:00` (900 khung) | Cảnh 7: Bác Kiểm Lâm giải cứu · Cảnh 8: Tiệc trà bánh táo & bài học | Đã hoàn thành (`out/khan_do/part4.mp4`) |
| **Master** | `film.json` | `0:00 – 2:00` (3.600 khung) | Bản ghép 8 cảnh + `master_mix.wav` (`-16.04 LUFS`) không nén lại hình | Đã hoàn thành (`out/khan_do/Khan-Do-2p.mp4`) |

## Lệnh dựng lại hàng loạt hoặc ghép Master (`nzm batch` & `nzm film`)

Từ thư mục gốc `c:\nZ_System\shared_code\nZ_Media`:

```powershell
# Dựng lại cả 4 đợt dùng chung bộ đệm khẩu hình .nzm-cache
.\target\release\nzm.exe batch examples/khan_do/batch.json --cache examples/khan_do/.nzm-cache --json

# Ghép stream-copy H.264 trực tiếp 4 đợt + master_mix.wav thành phim 2 phút (~1 giây)
.\target\release\nzm.exe film examples/khan_do/film.json --json
```

Từ thư mục gốc `c:\nZ_System\shared_code\nZ_Media`:

```powershell
# 1. Kiểm tra toàn bộ cú pháp, mốc thời gian, ảnh rig và tệp âm thanh
.\target\release\nzm.exe check examples/khan_do/part1.json --json

# 2. Xem trước khung hình kèm khung xương & điểm neo (--debug-rig)
.\target\release\nzm.exe preview examples/khan_do/part1.json --at 2.0 --debug-rig --out out/khan_do/p1_debug_c1.png
.\target\release\nzm.exe preview examples/khan_do/part1.json --at 18.0 --debug-rig --out out/khan_do/p1_debug_c2.png

# 3. Xuất video hoàn chỉnh 30 giây của Đợt 1 (CPU hoặc GPU tự động)
.\target\release\nzm.exe run examples/khan_do/part1.json --cache examples/khan_do/.nzm-cache
```
