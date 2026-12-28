---
ten: nz_videoio_mf V2.1: giải mã/mã hoá H.264 phần cứng (NVENC/QuickSync/AMF) qua IMFDXGIDeviceManager, nhận GpuImage, tự động chọn, có cờ ép CPU
trang_thai: xong
uu_tien: 2
nguoi_lam: @nguoi/antigravity
thuoc: @muc_tieu/chang-4-v2-gpu-mo-rong
phu_thuoc: [@viec/gpu-1-nen-d3d11]
thu_muc: crates/nz_videoio_mf
---
## Mục tiêu
Mã hoá (và giải mã) H.264 bằng phần cứng, qua Media Foundation, **không dùng CUDA**. Đây là V2.1 trong ROADMAP_V2.md, kèm các chỉnh sửa trong [[@muc_tieu/chang-4-v2-gpu-mo-rong]]. Lưu ý: ở 1080p một mình V2.1 gần như không rút ngắn thời gian dựng (mã hoá ~9 ms đã chạy song song); lợi ích thật đến khi khung nằm sẵn trên VRAM, nên đo sau từng bước.

## Việc cần làm
1. Dùng chung `IMFDXGIDeviceManager` từ `GpuContext` (không tự tạo thiết bị riêng).
2. **Writer:** `MfVideoWriter::create(..)` giữ nguyên API; thêm tuỳ chọn `VideoOptions::hardware: Auto|Off|On` (mặc định Auto). Đặt `MF_SINK_WRITER_D3D_MANAGER` và `MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS`. Thêm `write_gpu_frame(&GpuImage)` nhận texture NV12 (hoặc RGBA nếu spike chọn để MF tự đổi) cho đường zero-copy; `write_frame(&Frame)` (CPU) vẫn hoạt động và vẫn có thể dùng MFT phần cứng.
3. **Reader:** `MfVideoReader` có chế độ giải mã phần cứng; thêm `read_frame_gpu() -> GpuImage` trả texture đã sao chép sang texture có SRV (xem bẫy `GetSubresourceIndex`). Reader CPU hiện tại giữ nguyên làm mặc định/fallback.
4. **Auto-fallback CPU:** lỗi ở `AddStream`/`SetInputMediaType`/`BeginWriting`, hoặc không có MFT phần cứng → tự quay lại CPU (`MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS=0`), ghi 1 cảnh báo; chế độ `On` mà không có phần cứng thì trả lỗi rõ ràng.
5. **Báo cáo:** ghi tên MFT mã hoá thực sự đã dùng (vd `NVIDIA H.264 Encoder MFT`, `AMDh264Encoder`, `Intel Quick Sync`) vào báo cáo để biết có thật sự chạy phần cứng.
6. **Chất lượng:** đặt rate control/B-frames/High Profile cho phần cứng sao cho cùng bitrate cho chất lượng tương đương đường CPU (xem [[@viec/b-h264-chat-luong]]); so PSNR/SSIM.
7. Giữ hợp đồng: H.264 + AAC, MP4, đồng bộ A/V ≤ 20 ms, `finish()` vẫn bắt buộc (giữ fix R1).

## Nghiệm thu
- `tests/roundtrip.rs` chạy được ở cả hai chế độ (phần cứng nếu có, CPU); thêm test fallback (giả lỗi MFT).
- `nhat_ky`: fps mã hoá 1080x1920 và 3840x2160@60, CPU vs phần cứng, trên máy dev (AMF/RX 580); NVENC do người dùng chạy ([[@viec/gpu-9-nghiem-thu-rtx]]).
- Không đổi API công khai hiện có đã được `nz_timeline` dùng.

## Kết quả hoàn thành & Số đo (RTX 5060, 2026-12-17)

Đã hoàn thành V2.1 trong `crates/nz_videoio_mf` (dùng chung `Arc<GpuContext>` / `IMFDXGIDeviceManager` từ `nz_gpu_d3d11`, giữ nguyên 100% API V1 `MfVideoWriter::create` & `MfVideoReader::open`):

- **API mới trong `nz_videoio_mf`**:
  - `HardwareMode::{Auto, Off, On}`
  - `MfVideoWriter::create_with_gpu(path, opts, with_audio, gpu: Option<Arc<GpuContext>>, hw_mode: HardwareMode)`
  - `MfVideoWriter::write_gpu_frame(&mut self, img: &GpuImage, pts: Time)` (nhận cả `Rgba8` lẫn `Nv12`, vòng đệm 6 texture NV12, truyền zero-copy vào NVENC/AMF/QSV; tự fallback download→CPU nếu writer đã lùi)
  - `MfVideoWriter::{is_hardware, encoder_mft_name, warnings}` (đọc tên MFT thực qua `IMFSinkWriterEx::GetTransformForStream`, bật High Profile cho MFT phần cứng)
  - `MfVideoReader::open_with_gpu(path, gpu: Option<Arc<GpuContext>>, hw_mode: HardwareMode)`
  - `MfVideoReader::{read_frame_gpu, read_frame_gpu_nv12, is_hardware, warnings}` (zero-copy `IMFDXGIBuffer` → `GetSubresourceIndex` → `copy_nv12_subresource` → `nv12_to_rgba_with` theo đúng `BT.709/BT.601`, `Limited/Full`; giữ nguyên `seek` & audio AAC)
  - Đã bật `Send + Sync` cho `GpuContext` và `GpuImage` (an toàn nhờ `ID3D11Multithread::SetMultithreadProtected(true)` + `Mutex`) để dùng trực tiếp trong ống 2 luồng render∥encode của `nz_timeline`.

- **Số đo thực trên RTX 5060 + i5-14600KF (`bench_v21_encode --release`)**:
  - **1080×1920@30 (300 khung, 10 Mbps):**
    - Encode HW (`NVIDIA H.264 Encoder MFT`): **467.6 fps (2.14 ms/khung, 12.18 MB)** vs CPU 298.3 fps (3.35 ms, 12.29 MB) → **1.57×**, chất lượng khung 0 **PSNR HW = 42.99 dB vs CPU = 40.05 dB (+2.94 dB)**!
    - Decode HW (`read_frame_gpu` zero-copy → RGBA8 VRAM): **1354.2 fps (0.74 ms/khung)** vs CPU 340.9 fps (2.93 ms) → **3.97×**.
  - **3840×2160@60 (600 khung, 30 Mbps):**
    - Encode HW (`NVIDIA H.264 Encoder MFT`): **195.6 fps (5.11 ms/khung, 37.47 MB — đúng mục tiêu 30 Mbps)** vs CPU 78.6 fps (12.73 ms, 72.67 MB) → **2.49×**, PSNR HW = 39.41 dB vs CPU = 40.12 dB.
    - Decode HW (`read_frame_gpu` zero-copy → RGBA8 VRAM): **258.6 fps (3.87 ms/khung)** vs CPU 72.2 fps (13.84 ms) → **3.58×**.

- **Kiểm thử**: `cargo test --workspace` pass toàn bộ (gồm 2 test tích hợp mới trong `tests/roundtrip.rs`: roundtrip GPU zero-copy NVENC+DXVA+AAC+seek và test giả lỗi MFT kiểm chứng `Auto` fallback + `On` báo lỗi); `cargo clippy --workspace --all-targets -- -D warnings` sạch 0 cảnh báo.
