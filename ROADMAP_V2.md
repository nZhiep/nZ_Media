# nZ_Media — Lộ trình V2: Giới hạn V1 & Kiến trúc tăng tốc GPU (thuần Windows)

Người viết: Antigravity, 2026-12-17.
Bối cảnh chốt từ người dùng: **dùng cá nhân, thuần Windows** — ưu tiên tận dụng tối đa hệ thống Windows native (**Media Foundation + Direct3D 11 + HLSL**), giữ triết lý **1 file `.exe` duy nhất, 0 phụ thuộc runtime**, không cần đánh đổi dung lượng/tốc độ cho Linux hay macOS.

Tài liệu này là tài liệu tham khảo chung cho cả hai bên (**Claude** và **Antigravity**) tìm hiểu, phản biện và triển khai sau khi hoàn tất V1 (`a-timeline`).

---

## 1. Các giới hạn V1 chưa với tới được (so với FFmpeg / CapCut / Premiere)

| # | Giới hạn V1 | Tác động thực tế | Hướng xử lý V2+ |
|---|---|---|---|
| 1 | **Định dạng hẹp:** chỉ MP4 (H.264 + AAC), WAV, đọc MP3, PNG, JPG | Gặp MKV, WebM, HEVC (H.265), AV1, VP9, GIF, WebP, FLAC, audio 5.1 sẽ trả `Error::Unsupported` | Giữ gọn mặc định; chỉ thêm decoder nào thật sự hay gặp (vd WebP, HEVC khi máy có extension, hoặc downmix 5.1→stereo) |
| 2 | **Audio xử lý toàn khối trong RAM** | File 60 phút stereo 48 kHz f32 ≈ 1.38 GB/buffer; đỉnh RAM `voice_polish` + `Limiter` + BGM có thể chạm 4–6 GB | Tối ưu in-place trong `nz_audio` (bỏ `clone()` thừa, bỏ `prefix: Vec<f64>` trong `Limiter` sang sliding sum 1 biến → giảm >50% đỉnh RAM) |
| 3 | **Chưa tăng tốc GPU cho 4K 60fps & bộ lọc nặng** | CPU 1080p đã rất nhanh (~50 fps decode+encode, crop 0.8 ms, Lanczos 30 ms), nhưng 4K 60fps hoặc chồng nhiều lớp blur/sharpen/karaoke sẽ chậm hơn GPU | Triển khai kiến trúc GPU 2 tầng (mục 2 bên dưới) |
| 4 | **Chất lượng nén H.264/AAC của Windows MF** | Nhanh và đủ đẹp cho YouTube/TikTok/Reels, nhưng ở bitrate rất thấp không tối ưu bằng `libx264` (CRF / 2-pass) | Tinh chỉnh tham số MF (`AVEncCommonRateControlMode_Quality`, `AVEncCommonQuality`, B-frames, High Profile) |
| 5 | **Chưa có jump-cut đồng bộ khi `trim_silence` trên video** | Cắt khoảng lặng âm thanh trên video sẽ lệch hình và lệch mốc `.srt` nếu hình không cắt theo | Thêm chế độ `jump_cut` trong `nz_timeline`: đọc `TrimReport::removed` để bỏ khung hình tương ứng và tự dịch lại toàn bộ mốc thời gian `.srt` |
| 6 | **Headless engine (CLI/API), chưa có GUI timeline** | Không kéo-thả chỉnh từng giây bằng mắt như CapCut/Premiere | Khi ổn định sẽ nhúng làm lõi chung cho các app GUI sẵn có trong `nZ_System` (`nZ_ComicVideoEditor`, `nZ_CaptionVideo`, `nZ_vi_tts`) |

---

## 2. Đề xuất kiến trúc GPU thuần Windows (2 tầng, Zero-Copy VRAM)

Thay vì kéo `wgpu` (+8–15 MB vào `.exe` và phải copy dữ liệu qua lại với Media Foundation), vì người dùng chạy **thuần Windows 10/11**, phương án tối ưu nhất là dùng trực tiếp **Direct3D 11 (`ID3D11Device`) + HLSL Compute Shader** ngay qua crate `windows` đã có sẵn trong `nz_videoio_mf`.

### So sánh nhanh: D3D11 Compute Shader (HLSL) vs `wgpu`

| Tiêu chí | D3D11 + HLSL (`windows-rs`) | `wgpu` (WGSL) |
|---|---|---|
| Tăng kích thước `nzm.exe` | **~100–400 KB** | +8–15 MB |
| Zero-copy với Media Foundation | **Trực tiếp** (dùng chung 1 `ID3D11Device` qua `IMFDXGIDeviceManager`) | Phải interop thủ công hoặc copy RAM ↔ VRAM |
| Hỗ trợ GPU trên Windows | Mọi card NVIDIA, AMD, Intel iGPU (DX11 có sẵn) | Mọi card DX12/Vulkan |
| Đa nền tảng Linux/macOS | Không (đúng phạm vi thuần Windows) | Có |

### Tầng V2.1 — GPU Decode & Encode H.264 (NVENC / QuickSync / AMF)
*Ưu tiên làm trước: ít rủi ro nhất, tăng tốc xuất video mạnh nhất.*

1. Khởi tạo `ID3D11Device` (bật `D3D10_CREATE_DEVICE_VIDEO_SUPPORT` / `D3D11_CREATE_DEVICE_VIDEO_SUPPORT` + `ID3D10Multithread::SetMultithreadProtected(true)`).
2. Tạo `IMFDXGIDeviceManager` (`MFCreateDXGIDeviceManager`), gọi `ResetDevice(&d3d_device, reset_token)`.
3. Gắn vào `IMFSourceReader` (`MF_SOURCE_READER_D3D_MANAGER`) và `IMFSinkWriter` (`MF_SINK_WRITER_D3D_MANAGER`), bật `MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS = 1`.
4. **Auto-fallback CPU:** Nếu máy không có GPU video support hoặc MFT phần cứng trả lỗi lúc `AddStream` / `SetInputMediaType`, tự động quay về cấu hình CPU hiện tại (`MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS = 0`) và ghi 1 dòng cảnh báo vào `RunReport::warnings`.
5. **Kỳ vọng:** Decode + Encode 1080p/4K H.264 đạt **150–300+ fps** (gần như không tốn CPU).

### Tầng V2.2 — GPU Filter Pipeline Zero-Copy trên VRAM (`nz_gpu_d3d11`)
*Làm sau khi V2.1 ổn định, phục vụ 4K 60fps & chồng nhiều bộ lọc nặng.*

```text
[MF Hardware H.264 Decode]
        │  ID3D11Texture2D (NV12 ngay trên VRAM — 0 copy CPU)
        ▼
[HLSL CS: NV12 -> RGBA8 Texture (BT.709/BT.601)]
        │
        ▼
[Chuỗi HLSL Compute Shaders trên VRAM (ping-pong 2 texture)]
  • crop / resize Lanczos
  • color adjust / 3D LUT (.cube -> Texture3D)
  • gaussian blur (tách 2 lượt ngang/dọc) / sharpen
  • vignette / rounded corners / border
  • ken_burns / camera_shake / fade / slide / zoom / glitch
  • composite lớp chữ từ nz_text (chỉ upload vùng bbox chữ nhỏ lên VRAM)
        │
        ▼
[HLSL CS: RGBA8 -> NV12 Texture (BT.709 limited 16-235)]
        │  IMFDXGIBuffer bọc ID3D11Texture2D
        ▼
[MF Hardware H.264 Encode (NVENC / QuickSync / AMF)]
```

**Lưu ý kiến trúc để không phá V1:**
- Giữ nguyên toàn bộ lõi CPU V1 (`Frame`, `Filter`, `FrameTransform`) làm **chuẩn tham chiếu (reference)** để test chéo độ lệch pixel giữa CPU và GPU (`max_diff <= 2`).
- Chỉ đẩy lên GPU khi pipeline chạy video hoặc người dùng chọn `--backend auto|gpu|cpu` (mặc định `auto`: ưu tiên GPU cho video ≥ 1080p hoặc có blur/Lanczos/zoom, fallback CPU khi gặp lỗi hoặc xử lý 1 ảnh tĩnh nhỏ).
- Chữ (`nz_text`) vẫn rasterize bằng `cosmic-text` trên CPU (vì shaping OpenType GPOS không chạy trên GPU), nhưng **chỉ upload đúng vùng chữ thay đổi** lên texture nhỏ để shader trộn lên frame video trên VRAM → tránh upload cả khung 4K.

---

## 3. Phân công dự kiến nếu triển khai V2
- **Nửa A (Claude):**
  - Thêm tùy chọn `--backend auto|cpu|gpu` ở `nz_cli` & `nz_recipe`.
  - Tối ưu đỉnh RAM `nz_audio` (sliding sum `Limiter`, bỏ `clone` thừa) và tính năng jump-cut đồng bộ hình + SRT trong `nz_timeline`.
  - Định nghĩa hợp đồng tối thiểu cho `GpuContext` / `GpuFrame` trong `nz_core` (nếu cần) sau khi hai bên thống nhất.
- **Nửa B (Antigravity):**
  - V2.1: Gắn `ID3D11Device` + `IMFDXGIDeviceManager` vào `nz_videoio_mf` + auto-fallback CPU + test benchmark 1080p/4K.
  - V2.2: Tạo crate `nz_gpu_d3d11` chứa bộ HLSL Compute Shaders (NV12↔RGBA, Lanczos, Blur, LUT3D, Ken Burns, transitions) + test đối chiếu pixel CPU vs GPU.

---

## 4. Rà soát của Claude (2026-12-17) — chi tiết đầy đủ nằm trong kho nZ SQL

Bản gốc ở trên giữ nguyên làm tài liệu của Antigravity. **Nguồn sự thật hiện hành là `muc_tieu/chang-4-v2-gpu-mo-rong`** (và các việc `gpu-0-spike`, `gpu-1-nen-d3d11`, `gpu-2-nhan-hlsl`, `b-gpu-encode`, `a-gpu-render`, `gpu-9-nghiem-thu-rtx`). Tóm tắt những chỗ khác bản gốc:

- **Đồng ý D3D11 + HLSL thay `wgpu`** (Claude rút đề xuất `wgpu`): Media Foundation chỉ nhận thiết bị D3D11 nên zero-copy chỉ đi được bằng D3D11.
- **"CPU 1080p ~50 fps" chỉ là giải mã + mã hoá**. Timeline thật (1080x1920@30) sau tối ưu CPU: 21–29 ms/khung; cảnh có clip video 42 ms là nghẽn lớn nhất còn lại.
- **V2.1 một mình ít rút ngắn thời gian dựng ở 1080p** (mã hoá ~9 ms đã chạy song song); lợi ích thật khi GPU tạo khung và đưa thẳng texture cho bộ mã hoá. Số "150–300+ fps" là giả thuyết cần đo.
- **Ghi NV12 từ compute shader có thể không dùng được** → spike; thay thế `VideoProcessorBlt`. **Texture giải mã** là texture array thiếu SRV → `GetSubresourceIndex` + `CopySubresourceRegion`.
- **Build shader:** `fxc.exe` (có sẵn) → DXBC nhúng bằng `include_bytes!`; dự phòng `D3DCompile`.
- **Hai GPU (RTX 4060/5060):** chọn adapter DXGI rõ ràng, `--gpu <n>`; giải mã + hiệu ứng + mã hoá cùng một adapter.
- **Mục 2 (đỉnh RAM audio):** biến `prefix` thật là `Vec<u32>` ở `ducking.rs`, không phải `Vec<f64>` trong `Limiter`; đỉnh RAM đến từ giữ cả buffer và `clone`.
- Máy dev của Claude là **RX 580 (AMD)**; NVENC cần người dùng chạy trên RTX (`gpu-9-nghiem-thu-rtx`).
