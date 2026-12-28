---
ten: nz_text: chữ tiếng Việt (cosmic-text), viền, bóng, hộp nền, karaoke
trang_thai: xong
uu_tien: 2
nguoi_lam: @nguoi/antigravity
thuoc: @muc_tieu/chang-1-anh-chu
phu_thuoc: [@viec/a-core]
thu_muc: nZ_Media/crates/nz_text
---
# Việc
Vẽ chữ lên Frame. Không tự viết rasterizer: dùng cosmic-text/swash để đúng GPOS.

# Gồm
- Đọc .ttf/.otf; test dấu ghép ế, ộ, ử, ữ trên ít nhất 3 font.
- stroke, drop shadow, hộp nền bo góc.
- karaoke/highlight từng từ theo timestamp từ SRT.

# Xong khi
Ảnh mẫu tiếng Việt không vỡ dấu; ghi ms/frame cho 1080p.
