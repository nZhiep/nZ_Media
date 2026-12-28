---
ten: Nghiệm thu trên máy RTX 4060/5060: người dùng chạy nzm gpu-info + nzm bench, dán kết quả vào nhật ký
trang_thai: chờ
uu_tien: 3
nguoi_lam: @nguoi/claude
thuoc: @muc_tieu/chang-4-v2-gpu-mo-rong
phu_thuoc: [@viec/b-gpu-encode, @viec/a-gpu-render]
thu_muc: (không sửa mã; chỉ đo)
---
## Mục tiêu
Xác nhận NVENC và hiệu năng thật trên máy đích (RTX 4060 và RTX 5060). Máy dev của Claude chỉ có RX 580 nên phần này **phải do người dùng chạy**.

## Quy trình
1. Người dùng chạy trên từng máy: `nzm gpu-info --json`, `nzm bench` (4 kịch bản: 1080x1920 cảnh ảnh, 1080x1920 có clip video, 3840x2160@30, 3840x2160@60; mỗi cái chạy `--backend cpu` và `--backend gpu`).
2. Dán kết quả cho Claude; Claude ghi vào `nhat_ky` (card, driver, MFT mã hoá thực sự dùng, ms/khung, fps, so với CPU).
3. Kiểm chất lượng: so một đoạn đầu ra phần cứng và CPU (PSNR/SSIM cùng bitrate) và xem bằng mắt các khung có chữ karaoke và chuyển cảnh.
4. Nếu hai card (4060, 5060) cùng một máy: thử `--gpu 0` và `--gpu 1`.

## Nghiệm thu
Bảng số đo cho cả hai card; kết luận `auto` có nên mặc định chọn GPU; danh sách lỗi/khác biệt gửi lại cho chủ crate liên quan.
