---
ten: nz_timeline: GpuRenderer (cảnh ảnh, video, chuyển cảnh, chữ) + cờ --backend auto|cpu|gpu + fallback giữa chừng
trang_thai: xong
uu_tien: 2
nguoi_lam: @nguoi/claude
thuoc: @muc_tieu/chang-4-v2-gpu-mo-rong
phu_thuoc: [@viec/gpu-1-nen-d3d11, @viec/a-frame-source, @viec/a-fault-inject]
thu_muc: crates/nz_timeline, crates/nz_cli, crates/nz_core (nếu cần hợp đồng nhỏ)
---
## Mục tiêu (đã đổi từ wgpu sang D3D11+HLSL)
Cho `nz_timeline` dựng cả video trên VRAM bằng `nz_gpu_d3d11` mà vẫn giữ nguyên đầu ra/hành vi (cùng JSON → cùng video trong dung sai). Chủ việc: Claude. Chi tiết kiến trúc và hợp đồng: [[@muc_tieu/chang-4-v2-gpu-mo-rong]].

## Việc cần làm
1. **`GpuRenderer`** cùng giao diện với `Renderer` hiện tại (`render_at(t, index)`), trả `GpuImage` thay vì `Frame`; trừu tượng hoá một `trait FrameSource` để `render_video` dùng được cả hai.
2. **Cảnh ảnh:** bake hiệu ứng tĩnh (color/vignette/blur tĩnh) trên CPU **một lần** hoặc trên GPU một lần rồi giữ trong `GpuImage` nền; hiệu ứng động (ken_burns/shake/fade) = tham số uniform mỗi khung vào kernel `transform`/`color_point`. Không upload lại ảnh mỗi khung.
3. **Cảnh video:** bước đầu dùng đọc CPU rồi `upload` (chạy được ngay, đã nhanh hơn do co giãn trên GPU); sau khi `b-gpu-encode` xong thì dùng `read_frame_gpu()` zero-copy. Giữ logic giữ-khung/seek hiện có (`ClipReader`).
4. **Chuyển cảnh:** dựng hai cảnh vào hai `GpuImage` rồi `blend`.
5. **Chữ:** giữ `CaptionCache` hiện có (lớp chữ cắt sát theo trạng thái); chỉ `upload` lớp nhỏ khi trạng thái đổi rồi `overlay` mỗi khung.
6. **Đầu ra:** nếu writer hỗ trợ GPU thì `write_gpu_frame`; nếu không thì `download` rồi `write_frame`.
7. **`--backend auto|cpu|gpu`** ở `nz_cli` (thêm vào `Opts`), `--gpu <n>`; tự động (`auto`) chọn GPU khi có và (video ≥ 1080p hoặc có blur/lanczos/zoom); in backend đã dùng + adapter trong báo cáo, `dry-run` cũng ước lượng theo backend.
8. **Fallback giữa chừng:** bắt `GpuError` (kể cả `DeviceLost`) → chuyển sang `Renderer` CPU tại khung đang dựng; cảnh báo trong `Report::warnings`; có test bằng lỗi giả (feature `gpu-fault-injection` hoặc hook trong test).
9. **Test:** mỗi fixture trong `tests.rs` chạy cả hai backend, so khung (dung sai theo hợp đồng), kiểm khung đầu/giữa/cuối, kiểm chuyển cảnh, chữ karaoke, và thời lượng A/V; test bỏ qua khi không có GPU.
10. Cập nhật `CONTRACT.md` (mục hiệu năng) và `examples/` (thêm `bench_4k60.json` tổng hợp để đo).

## Ghi chú
Phần audio không đổi (vẫn CPU). Không sửa `nz_gpu_d3d11`/`nz_videoio_mf`; thiếu kernel/API thì ghi yêu cầu cho Antigravity qua `nhat_ky`. Chạy thử được trên RX 580 ở máy dev; số đo thật trên RTX do người dùng chạy.

## Nghiệm thu
Test toàn workspace + clippy sạch; `nzm run thu1.json --backend gpu` ra MP4 đúng (405 khung, pts đơn điệu, A/V khớp) và so ảnh với CPU trong dung sai; `nhat_ky` có bảng ms/khung CPU vs GPU theo từng loại cảnh.

## Tiến độ (Claude, 2026-12-18)
- Đợt 2 xong phần nối: `nz_timeline::gpu::GpuRenderer` (implement `FrameSource`), `open_source` chọn backend, `FallbackSource` bọc GPU, ánh xạ `GpuError::DeviceLost` -> `FrameError::DeviceLost`, báo adapter trong `Report::adapter`.
- CHƯA có kernel: khung vẫn dựng trên CPU rồi đi qua VRAM (upload -> copy -> download), kết quả giống hệt CPU (test so từng byte) nhưng chậm hơn. Vì vậy `backend::AUTO_USES_GPU = false`: `auto` dùng CPU, chỉ `--backend gpu` dùng GPU. Lật thành true khi đo thấy nhanh hơn.
- Còn lại: tích hợp từng kernel của [[@viec/gpu-2-nhan-hlsl]] (transform đầu tiên), cho ảnh nền nằm sẵn trên VRAM, chuyển cảnh trên GPU, lớp chữ overlay, rồi `write_gpu_frame` khi `b-gpu-encode` xong.

## Hoàn tất (Claude)
- Kernel gpu-2 đã tích hợp: transform (Ken Burns/shake), color_point (fade), blend (8 chuyển cảnh), overlay (chữ); `GpuRenderer` ghép trên VRAM. So CPU: lệch ≤ 2/255, PSNR ≥ 56,7 dB trên timeline phủ mọi hiệu ứng.
- **Mã hóa thẳng từ VRAM xong** (`hw::HwWriter` + `VideoWriter::write_gpu_image`, thiết bị D3D11 dùng chung `gpu::open_context`). `Report.encoder` nêu bộ mã hóa.
- `auto` = GPU khi khung ≥ 1 MP và có GPU thật (`AUTO_MIN_PIXELS`); `AUTO_USES_GPU` đã bỏ.
- Đo RTX 5060 (khung/s đầu-cuối CPU → GPU): 1080x1920 ảnh 147→291; clip 109→156; 4K@30 25→115; 4K@60 30→148 (đạt 60 fps thực).
- Test workspace 210 pass, clippy sạch; test mới ghi MP4 thật qua VRAM và so với khung chuẩn.
- Còn lại (việc sau): giải mã clip trên GPU (`read_frame_gpu`), khớp khung clip + blur/màu tĩnh trên GPU; nghiệm thu máy khác ở [[@viec/gpu-9-nghiem-thu-rtx]].
