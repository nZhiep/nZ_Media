---
ten: GPU spike: nzm gpu-info + kiểm chứng 4 điều chưa chắc (NV12 ghi, texture giải mã, adapter, 4K60 mã hoá)
trang_thai: xong
uu_tien: 1
nguoi_lam: @nguoi/antigravity
thuoc: @muc_tieu/chang-4-v2-gpu-mo-rong
thu_muc: crates/nz_videoio_mf, crates/nz_cli (chỉ thêm lệnh gpu-info/bench, báo Claude)
---
> **CHỜ LỆNH NGƯỜI DÙNG (2026-12-17).** Chưa bắt đầu. Dòng nhật ký trước đó ghi "Antigravity bắt đầu từ gpu-0-spike" đã bị thay bằng ghi chú tạm dừng này.

## Mục tiêu
Trả lời bằng số đo thật 4 câu hỏi mà toàn bộ thiết kế phụ thuộc vào, **trước** khi viết crate chính thức. Làm xong thì ghi quyết định vào `nhat_ky`.

## Việc cần làm
1. **`nzm gpu-info`** (thêm vào nz_cli, `--json` được): liệt kê từng adapter DXGI (tên, hãng, VRAM chuyên dụng, feature level, LUID), cờ `D3D11_FEATURE_*` cần thiết, và các MFT **phần cứng** H.264 mã hoá/giải mã (`MFTEnumEx` với `MFT_ENUM_FLAG_HARDWARE`) thuộc adapter nào; kèm hỗ trợ định dạng: `CheckFormatSupport` cho `DXGI_FORMAT_NV12` (SRV/UAV typed store/render target). Đây là lệnh người dùng sẽ chạy trên máy RTX.
2. **Spike NV12 ghi:** compute shader ghi được NV12 qua UAV không? Nếu không, thử `VideoProcessorBlt` RGBA→NV12 (BT.709 limited) và phương án R8+R8G8. Chốt 1 phương án, đo ms ở 1080x1920 và 3840x2160.
3. **Spike texture giải mã:** `IMFSourceReader` + `MF_SOURCE_READER_D3D_MANAGER`, lấy `IMFDXGIBuffer`, đọc `GetSubresourceIndex`, kiểm cờ bind; chốt cách đưa vào shader (copy sang texture có SRV).
4. **Spike mã hoá:** đưa 600 khung 3840x2160 NV12 tổng hợp (texture) vào `IMFSinkWriter` có `MF_SINK_WRITER_D3D_MANAGER` + `MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS=1`; đo fps, và so với đường CPU hiện tại; xác nhận MFT phần cứng thật sự được dùng (kiểm `MFT_FRIENDLY_NAME_Attribute` / log), không phải phần mềm.
5. **Chọn adapter:** thử `--gpu` chỉ số khác nhau, kiểm giải mã+mã hoá+compute cùng adapter.

## Không làm
Chưa viết kernel đầy đủ, chưa tích hợp vào nz_timeline.

## Nghiệm thu
`nhat_ky` có: bảng `gpu-info` của máy dev (RX 580), quyết định NV12 (phương án + ms), quyết định texture giải mã, fps mã hoá 4K CPU vs phần cứng, và danh sách điều chưa kiểm chứng được vì thiếu NVIDIA. Máy dev của Claude là RX 580 (AMD): NVENC chưa thử được ở đây, người dùng sẽ chạy `gpu-info` trên 4060/5060 ([[@viec/gpu-9-nghiem-thu-rtx]]).

## Gợi ý
Dùng crate `windows` 0.62 sẵn có trong `nz_videoio_mf`; thêm feature `Win32_Graphics_Direct3D11`, `Win32_Graphics_Dxgi`, `Win32_Graphics_Dxgi_Common`, `Win32_Graphics_Direct3D`, `Win32_Graphics_Direct3D_Fxc` (nếu dùng D3DCompile). Giữ spike trong `examples/` hoặc nhánh code riêng để không làm bẩn crate chính.

## Kết quả đo & Quyết định (RTX 5060, 2026-12-17)

Đo trên máy **NVIDIA GeForce RTX 5060 (7895 MB VRAM, FL 11_1, LUID 0x0000000000010F3B) + Intel Core i5-14600KF** (`cargo run --release -p nz_videoio_mf --example gpu_spike`):

1. **`gpu-info` (`nz_videoio_mf::gpu_info`)**:
   - Adapter #0: NVIDIA GeForce RTX 5060 (`vid=0x10DE`, `did=0x2D05`, `7895 MB` VRAM, `FL 11_1`, `VideoSupport=true`, `VideoDevice=true`, `NV12 raw=0xFA82C320`: tex2d/srv/rtv/typed_uav/vp_in/vp_out/rgba8_vp_in = all `true`).
   - Adapter #1: Microsoft Basic Render Driver (`vid=0x1414`, software, `VideoSupport=false`).
   - HW H.264 Encoder (`MFTEnumEx`): `NVIDIA H.264 Encoder MFT` (`CLSID 60F44560-5A20-4857-BFEF-D29773CB8040`, `VEN_10DE`, `flags=0x4`, `adapters=[0]`).
   - HW H.264 Decoder (`MFTEnumEx HARDWARE`): 0 (Windows giải mã H.264 phần cứng bằng `Microsoft H264 Video Decoder MFT` ở chế độ DXVA D3D11 khi gắn `MF_SOURCE_READER_D3D_MANAGER`).
2. **NV12 ghi (đã chốt chính + dự phòng)**:
   - 1A UAV trực tiếp `DXGI_FORMAT_NV12`: **không hỗ trợ** (`0x80070057`).
   - **1B (CHỌN CHÍNH)** Compute Shader ghi 2 UAV `R8_UNORM` + `R8G8_UNORM` trực tiếp lên texture `DXGI_FORMAT_NV12`: **1080x1920 = 0.013 ms GPU (0.015 ms wall)**; **3840x2160 = 0.104 ms GPU (0.105 ms wall)** (CPU rayon: 1.63 ms / 3.03 ms); sai lệch vs CPU BT.709 `Y max=1 mean=0.0000`, `UV max=1 mean=0.0000`; đã xác nhận truyền thẳng vào `NVIDIA H.264 Encoder MFT`.
   - **1C (CHỌN DỰ PHÒNG)** `ID3D11VideoContext::VideoProcessorBlt` (`vc1=true`, cần input `BindFlags=SRV|UAV` không dùng `SRV` lẻ): 1080x1920 = 0.036 ms wall; 3840x2160 = 0.117 ms wall; sai lệch `Y max=1 mean=0.058`, `UV max=1 mean=0.14`. Dùng tự động nếu GPU không cho UAV trên NV12.
3. **Texture giải mã phần cứng (`IMFSourceReader` + `MF_SOURCE_READER_D3D_MANAGER`)**:
   - 60/60 khung trả `IMFDXGIBuffer` zero-copy.
   - Texture gốc: `1088x1920` (đệm macroblock 16px từ 1080), `ArraySize=10`, `Format=NV12(103)`, `BindFlags=0x600` (`SRV=false, DECODER=true`).
   - **Chốt**: dùng `GetSubresourceIndex()` + `CopySubresourceRegion` với `D3D11_BOX { right: w, bottom: h }` sang texture NV12 riêng có `D3D11_BIND_SHADER_RESOURCE`, gắn 2 SRV (`R8_UNORM` + `R8G8_UNORM`) cho compute shader NV12→RGBA8. Đối chiếu CPU `MfVideoReader`: `max_diff=1, mean_diff=0.0000`. Tốc độ giải mã + copy + NV12→RGBA 1080x1920: **1006–1437 fps (0.70–0.99 ms/khung)**.
4. **Mã hóa 4K60 (600 khung 3840x2160@60fps, 30 Mbps, 8 khung động xoay vòng)**:
   - **HW (`NVIDIA H.264 Encoder MFT`, `async=1`, nhận texture NV12 từ CS UAV)**: 600 khung trong **3068.7 ms = 195.5 fps (5.11 ms/khung)**, file 71.55 MB đọc lại hợp lệ (10.00s).
   - **CPU (`MfVideoWriter`, i5-14600KF, gồm RGBA→NV12)**: 600 khung trong **4574.6 ms = 131.2 fps (7.62 ms/khung)**, file 73.17 MB → HW nhanh hơn 1.5x riêng khâu encode và giải phóng 100% CPU + 0 copy RAM↔VRAM.
5. **Chọn adapter**: `--gpu 0` khớp LUID xuyên suốt DXGI/D3D11/`IMFDXGIDeviceManager`; `--gpu 1` (software) báo lỗi có kiểm soát `0x887A0004`.
6. **Chưa kiểm chứng được trên máy này**: máy đa GPU vật lý (vd 4060+5060 hoặc iGPU+dGPU) và GPU AMD (RX 580 AMF / kiểm fallback 1C `VideoProcessorBlt`).
