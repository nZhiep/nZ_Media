---
ten: Bộ test hai backend + lệnh nzm bench + examples/bench_4k60.json
trang_thai: xong
uu_tien: 2
nguoi_lam: @nguoi/claude
thuoc: @muc_tieu/chang-4-v2-gpu-mo-rong
phu_thuoc: [@viec/a-frame-source]
thu_muc: crates/nz_cli, crates/nz_timeline, crates/nz_core (tiện ích so khung), examples/
---
## Mục tiêu
Hạ tầng đo và đối chiếu: (1) hàm so khung dùng chung (max_diff, PSNR) cho test mọi kernel; (2) `nzm bench` với 4 kịch bản của [[@viec/gpu-9-nghiem-thu-rtx]] chạy từng backend, in ms/khung + fps (vỏ trước, phần GPU bật dần); (3) `examples/bench_4k60.json` tổng hợp; (4) khung test chạy mỗi fixture ở cả hai backend, skip khi không có GPU.

Lệnh `nzm gpu-info` do B viết phần lõi trong [[@viec/gpu-0-spike]]; việc này chỉ lo vỏ lệnh nếu B yêu cầu qua [YEU-CAU B→A].
