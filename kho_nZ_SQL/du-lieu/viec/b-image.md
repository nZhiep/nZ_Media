---
ten: nz_image: PNG/JPG IO, crop/resize Lanczos, màu/LUT, vignette, bo góc
trang_thai: xong
uu_tien: 2
nguoi_lam: @nguoi/antigravity
thuoc: @muc_tieu/chang-1-anh-chu
phu_thuoc: [@viec/a-core]
thu_muc: nZ_Media/crates/nz_image
---
# Việc
Bộ lọc ảnh trên CPU đa luồng (rayon + SIMD), cài trait Filter của nz_core.

# Gồm
- Đọc/ghi PNG, JPG (crate image hoặc zune-*).
- crop theo tỉ lệ (9:16, 16:9), resize Lanczos.
- Chỉnh sáng/tương phản/nét, LUT, preset màu (comic_vibrant...).
- vignette, viền khung, bo góc, làm mờ hậu cảnh.

# Xong khi
Benchmark 1080p ghi rõ ms/frame cho từng filter.
