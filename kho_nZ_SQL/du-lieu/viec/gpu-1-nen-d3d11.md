---
ten: Crate nz_gpu_d3d11: GpuContext, pool texture, nạp shader, upload/download, truy vấn thời gian
trang_thai: xong
uu_tien: 1
nguoi_lam: @nguoi/antigravity
thuoc: @muc_tieu/chang-4-v2-gpu-mo-rong
phu_thuoc: [@viec/gpu-0-spike]
thu_muc: crates/nz_gpu_d3d11
---
## Mục tiêu
Nền móng dùng chung cho mọi kernel và cho `nz_videoio_mf`. Làm theo mục **Hợp đồng chung cho mọi việc GPU** trong [[@muc_tieu/chang-4-v2-gpu-mo-rong]].

## Việc cần làm
- Crate mới `crates/nz_gpu_d3d11` (chỉ `cfg(windows)`; trên nền khác là stub trả `Error::Unsupported`).
- `GpuContext::new(GpuOptions)`: chọn adapter DXGI (bỏ WARP, ưu tiên NVIDIA/VRAM lớn, `--gpu n`), tạo `ID3D11Device` với `D3D11_CREATE_DEVICE_BGRA_SUPPORT | VIDEO_SUPPORT`, `SetMultithreadProtected(true)`, tạo `IMFDXGIDeviceManager` + `ResetDevice`. Lớp debug chỉ bật khi `debug_layer=true`.
- Pool texture theo (w,h,format) có đếm tham chiếu; `GpuImage` tự trả về pool khi drop.
- Nạp shader: `build.rs` gọi `fxc.exe` (tìm trong `Windows Kits\10\bin\*\x64`), nhúng DXBC bằng `include_bytes!`; dự phòng `D3DCompile`. Một kernel mẫu `copy.hlsl` để chứng minh đường đi.
- `upload(&Frame)`/`download(&GpuImage)->Frame` (staging texture), dùng cho test và fallback.
- Đo thời gian GPU bằng `ID3D11Query` (`TIMESTAMP`/`TIMESTAMP_DISJOINT`).
- Xử lý `DXGI_ERROR_DEVICE_REMOVED`: trả `GpuError::DeviceLost` có thể phân biệt để bên gọi fallback CPU.
- Test: upload→download khớp tuyệt đối với ảnh gốc ở nhiều kích thước (1, 2, 1079x1917, 1920x1080, 3840x2160); test không có GPU thì bỏ qua (skip) chứ không fail.

## Nghiệm thu
`cargo test --workspace` và `cargo clippy --workspace --all-targets -- -D warnings` sạch; `nhat_ky` ghi adapter, thời gian upload/download 1080x1920 và 4K, và kích thước `nzm.exe` tăng bao nhiêu. Báo Claude để bắt đầu tích hợp [[@viec/a-gpu-render]].

## Kết quả hoàn thành (RTX 5060, 2026-12-17)

Đã hoàn thành crate `crates/nz_gpu_d3d11` (Windows D3D11 + stub non-Windows), kiểm chứng trên **NVIDIA GeForce RTX 5060 (7895 MB VRAM, FL 11_1, LUID 0x0000000000010F3B)**:
- **Biên dịch shader**: `build.rs` tìm `fxc.exe` (Windows Kits 10.0.26100.0 x64) → biên dịch `shaders/copy.hlsl` (`cs_5_0`, `/O3`) thành DXBC nhúng `include_bytes!`; tự động dự phòng `D3DCompile` khi thiếu `fxc.exe`. Chế độ thực chạy: `precompiled_dxbc`.
- **Số đo nền (`bench_foundation --release`, trung bình 30–60 lượt)**:
  - `1080x1920`: `upload = 1.018 ms`, `download = 2.062 ms`, `copy.hlsl GPU = 0.0207 ms`, pool tái sử dụng 39/41 lần.
  - `3840x2160`: `upload = 3.623 ms`, `download = 6.861 ms`, `copy.hlsl GPU = 0.1269 ms`, pool tái sử dụng 78/82 lần.
- **Kích thước binary**: `nzm.exe` hiện tại (chưa link `nz_gpu_d3d11`) = **4,102,656 B (3.91 MB)**; binary độc lập `bench_foundation.exe` (chứa đủ `std + nz_core + nz_gpu_d3d11 + copy.dxbc + windows-rs`) chỉ **188,416 B (184 KB)** → khi link vào `nzm.exe` dự kiến chỉ tăng **< 100 KB**.
- **Kiểm thử**: `cargo test --workspace` pass toàn bộ (gồm 5 test mới của `nz_gpu_d3d11`: roundtrip khớp bit-exact ở `1x1`, `2x2`, `1079x1917`, `1920x1080`, `3840x2160`; `copy.hlsl` + GPU timestamp; pool reuse; adapter lỗi & NV12 lẻ; `GpuError::DeviceLost`); `cargo clippy --workspace --all-targets -- -D warnings` sạch 0 cảnh báo.
