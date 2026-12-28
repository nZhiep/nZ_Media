---
ten: nz_videoio_mf: backend Windows Media Foundation (H.264 + AAC)
trang_thai: xong
uu_tien: 3
nguoi_lam: @nguoi/antigravity
thuoc: @muc_tieu/chang-3-video
phu_thuoc: [@viec/a-core]
thu_muc: nZ_Media/crates/nz_videoio_mf
---
# Việc
Cài trait VideoIO bằng windows-rs + Media Foundation. Chỉ H.264 + AAC.

# Phần khó phải xử lý
- VFR (video điện thoại) không lệch tiếng.
- Đổi YUV/RGB đúng BT.601/BT.709, không bạc màu.
- Mux MP4 và seek.
- Định dạng ngoài H.264/AAC thì báo lỗi gọn.

# Xong khi
Đọc file điện thoại thật và ghi lại; kiểm A/V sync; ghi rõ giới hạn đã biết.
