---
ten: Ghép timeline: ảnh + chữ + âm thanh + video thành một luồng
trang_thai: xong
uu_tien: 4
nguoi_lam: @nguoi/claude
thuoc: @muc_tieu/chang-3-video
phu_thuoc: [@viec/b-image, @viec/b-text, @viec/a-cli, @viec/b-videoio]
thu_muc: nZ_Media/crates/nz_timeline
---
# Việc
Streaming từng frame: đọc, lọc, vẽ chữ, trộn tiếng, ghi. Kiểm đồng bộ A/V và bộ nhớ khi video dài.

# Xong khi
Recipe mẫu 9:16 + karaoke + ducking ra final.mp4; đo RAM, tốc độ so với realtime.

# Bàn giao từ a-recipe
- Thực thi op ảnh/chữ/hiệu ứng/video trong nz_recipe::exec (hiện chỉ âm thanh; op miền khác bị từ chối rõ ràng).
- `preview frame N`: xuất 1 khung PNG để AI tự kiểm bố cục (chưa làm; cần nz_image + nz_text).
- Antigravity đăng ký OpSpec thật cho crop/color/caption_karaoke... đè lên bản Planned (xem CONTRACT.md mục nz_recipe).
