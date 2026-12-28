---
ten: nz_timeline: tách trait FrameSource (Renderer CPU và GpuRenderer dùng chung) + cờ --backend/--gpu trong nz_cli
trang_thai: xong
uu_tien: 1
nguoi_lam: @nguoi/claude
thuoc: @muc_tieu/chang-4-v2-gpu-mo-rong
thu_muc: crates/nz_timeline, crates/nz_cli
---
## Mục tiêu
Đợt 1, làm song song với [[@viec/gpu-0-spike]], KHÔNG cần GPU. Tách `trait FrameSource` để `render_video` chạy được cả CPU lẫn GPU; thêm `--backend auto|cpu|gpu` và `--gpu <n>` vào `Opts` (hiện chỉ cpu hoạt động; gpu/auto trả lỗi rõ ràng 'chưa có GPU backend').

## Nghiệm thu
Hành vi CPU không đổi (toàn bộ test hiện có pass, khung hình giống hệt), clippy sạch, `nhat_ky` có [BAN-GIAO].
