---
ten: Fallback giữa chừng: hook giả lỗi GPU (DeviceLost sau khung N) + test chuyển về CPU đúng khung đang dựng
trang_thai: xong
uu_tien: 2
nguoi_lam: @nguoi/claude
thuoc: @muc_tieu/chang-4-v2-gpu-mo-rong
phu_thuoc: [@viec/a-frame-source]
thu_muc: crates/nz_timeline
---
## Mục tiêu
Xây cơ chế fallback trong `nz_timeline` trước khi có GPU thật: định nghĩa lỗi GPU phân biệt được (`DeviceLost` vs khác), backend giả có thể ném lỗi sau khung N, chuyển sang CPU từ đúng khung đang dựng, ghi cảnh báo vào `Report::warnings`, kết quả cuối vẫn hợp lệ (số khung, pts đơn điệu, A/V khớp). Chi tiết hành vi: mục 'Fallback & lỗi' trong [[@muc_tieu/chang-4-v2-gpu-mo-rong]].
