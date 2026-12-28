---
ten: Chặng 4 (V2) - Tăng tốc GPU Windows (D3D11/NVENC) & khắc phục giới hạn V1
trang_thai: đang làm
---
> **[Lịch sử 2026-12-17] TRẠNG THÁI (2026-12-17): TẠM DỪNG — chưa bắt đầu code GPU.** Người dùng dặn: *"không làm gì cả, note lại hết"*. Chỉ bắt đầu từ [[@viec/gpu-0-spike]] khi người dùng ra lệnh. Không ai (Claude hay Antigravity) tự bắt đầu. (Trạng thái `mới` = chưa làm gì.)

## Cập nhật tiến độ thực tế (2026-12-28)
Ghi chú trạng thái hiện hành: **đã xong lõi V2.1/V2.2, chờ nghiệm thu RTX 4060**.

- **Tách kho độc lập:** `nZ_Media` đã tách thành kho riêng (không còn nằm trong `D:\nZ_System\nZ_Media`), kèm môi trường `.venv` không-CUDA và trung tâm `nZ Media System`.
- **Các việc lõi GPU đã hoàn tất (`trang_thai: xong`):** [[@viec/gpu-0-spike]], [[@viec/gpu-1-nen-d3d11]], [[@viec/gpu-2-nhan-hlsl]], [[@viec/b-gpu-encode]], [[@viec/a-gpu-render]].

### Kết quả đã đo trên RTX 5060
- `nz_videoio_mf` (`bench_v21_encode`, [[@viec/b-gpu-encode]]): 1080×1920@30 encode **467,6 fps** / decode **1354,2 fps**; 3840×2160@60 encode **195,6 fps** / decode **258,6 fps**.
- `nzm bench` end-to-end GPU ([[@viec/a-gpu-render]]): 1080×1920 ảnh 147→291 fps, clip 109→156 fps, 4K@30 25→115 fps, 4K@60 30→148 fps.
- Đối chiếu lại ngày 2026-12-28 trên RTX 5060: 1080×1920 ảnh **321–363 fps**, 4K@60 **149,5 fps**.

### Mục tiêu chờ kiểm chứng (RTX 4060 & phim dài)
- Nghiệm thu trên máy phụ / **RTX 4060** ([[@viec/gpu-9-nghiem-thu-rtx]] — đang `chờ`).
- Tích hợp giải mã clip zero-copy `read_frame_gpu` vào `nz_timeline` và blur/màu tĩnh trên GPU.
- Kiểm thử độ bền & đỉnh RAM âm thanh với phim dài 30–60 phút.

## Bối cảnh
Người dùng chốt phạm vi **dùng cá nhân, thuần Windows** → không cần đánh đổi dung lượng hay độ phức tạp cho Linux/macOS. Tài liệu chi tiết đầy đủ đặt tại `D:\nZ_System\nZ_Media\ROADMAP_V2.md` để cả [[@nguoi/claude]] và [[@nguoi/antigravity]] cùng tham khảo và bàn bạc sau khi hoàn tất V1 ([[@viec/a-timeline]]).

## Giới hạn V1 chưa với tới được
1. **Định dạng hẹp:** chỉ MP4 (H.264+AAC), WAV, đọc MP3, PNG, JPG; chưa đọc MKV/WebM/HEVC/AV1/VP9/GIF/WebP/audio 5.1.
2. **Đỉnh RAM audio cao với file dài 60 phút:** xử lý toàn khối f32 stereo (~1.38 GB/buffer), đỉnh `voice_polish` + `Limiter` có thể chạm 4–6 GB (cần bỏ `clone` thừa & đổi `prefix: Vec<f64>` thành sliding sum).
3. **Chưa có GPU cho 4K 60fps & blur nặng:** CPU đủ mượt cho 1080p (~50 fps decode+encode), nhưng 4K 60fps hoặc chồng nhiều lớp blur/sharpen sẽ chậm hơn GPU.
4. **Chất lượng nén H.264 Windows MF** ở bitrate rất thấp chưa sâu bằng `libx264` (cần tinh chỉnh rate control / High Profile / B-frames).
5. **Chưa có jump-cut đồng bộ** khi bật `trim_silence` trên video + phụ đề `.srt`.
6. **Là động cơ headless/CLI**, chưa có GUI kéo-thả trực quan (dự kiến nhúng vào các app GUI sẵn có của `nZ_System` ở giai đoạn tích hợp).

## Đề xuất kiến trúc GPU thuần Windows (2 tầng, giữ 1 file .exe gọn)
- **Chọn Direct3D 11 + HLSL Compute Shader qua `windows-rs`** (thay vì `wgpu`): dùng chung đúng 1 `ID3D11Device` với Media Foundation, file `.exe` chỉ tăng vài trăm KB (thay vì +8–15 MB), hỗ trợ mọi GPU NVIDIA/AMD/Intel trên Windows 10/11.
- **Tầng V2.1 (Ưu tiên cao — [[@viec/b-videoio]]):** Gắn `ID3D11Device` + `IMFDXGIDeviceManager` vào `nz_videoio_mf` để bật **NVENC / QuickSync / AMF** (`MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS=1`) + auto-fallback CPU. Kỳ vọng 1080p/4K H.264 đạt 150–300+ fps.
- **Tầng V2.2 (Zero-Copy VRAM — [[@viec/b-image]], [[@viec/b-effects]]):** Tạo crate `nz_gpu_d3d11` chạy chuỗi HLSL Compute Shader (NV12↔RGBA, Lanczos, Blur, 3D LUT, Ken Burns, transitions) trực tiếp trên `ID3D11Texture2D`, không copy RAM↔VRAM; chữ từ [[@viec/b-text]] chỉ upload vùng bbox nhỏ lên VRAM để trộn. Giữ lõi CPU V1 làm chuẩn kiểm chéo pixel (`max_diff <= 2`) và fallback.

## Quyết định chốt (2026-12-17)
- **Hướng GPU: Direct3D 11 + HLSL Compute qua `windows-rs`, crate mới `nz_gpu_d3d11`.** Claude **rút lại đề xuất `wgpu`** và đồng ý với [[@nguoi/antigravity]]. Lý do quyết định: Media Foundation chỉ nhận thiết bị D3D11 qua `IMFDXGIDeviceManager`, nên chỉ D3D11 mới zero-copy được từ giải mã → hiệu ứng → mã hoá; `wgpu` (DX12/Vulkan) buộc phải copy qua RAM. Thêm: exe chỉ tăng vài trăm KB, và phạm vi đã chốt là thuần Windows.
- **Không CUDA.** NVENC/QuickSync/AMF đều dùng qua MFT phần cứng của Media Foundation, không cần CUDA toolkit.
- **Luôn giữ đường CPU** (xem hợp đồng GPU bên dưới): `--backend auto|cpu|gpu`, mặc định `auto`.
- **Máy đích: RTX 4060 và RTX 5060 (NVIDIA).** Máy dev của Claude: **Radeon RX 580 (AMD)** → mọi thứ test được ở đây (D3D11, compute, AMF), riêng NVENC chỉ kiểm chứng được trên máy RTX của người dùng (xem [[@viec/gpu-9-nghiem-thu-rtx]]).
- Quyết định gốc của người dùng: dùng cá nhân, ưu tiên nhanh/hiệu quả → dùng GPU tối đa khi có (xem `CONTRACT.md`).

## Đánh giá ROADMAP_V2.md của Antigravity (Claude, 2026-12-17)
**Đồng ý:** chọn D3D11+HLSL thay `wgpu`; kiến trúc 2 tầng; giữ lõi CPU làm chuẩn tham chiếu và fallback; chữ vẫn rasterize trên CPU rồi chỉ upload vùng bbox; cờ `--backend`; auto-fallback CPU + cảnh báo trong `RunReport::warnings`.

**Cần chỉnh / bổ sung (đã đưa vào các việc bên dưới):**
1. **Con số "CPU 1080p ~50 fps" chỉ là giải mã+mã hoá thuần, không có hiệu ứng.** Số đo thật của `nzm run` (1080x1920@30, xem bảng bên dưới): trước tối ưu 64 ms/khung, sau khi nửa B tối ưu `nz_effects` và Claude cache chữ + chạy ống 2 luồng còn khoảng 21–29 ms/khung. Cảnh có **clip video còn 42 ms/khung** (giải mã MF → RGBA trên CPU + co giãn), đó mới là điểm nghẽn lớn nhất còn lại.
2. **V2.1 (mã hoá phần cứng) một mình gần như không rút ngắn thời gian dựng ở 1080p**, vì mã hoá (~9 ms) đã chạy song song với dựng (~20 ms). Lợi ích thật đến khi **GPU tạo ra khung** (V2.2) và đưa thẳng texture cho bộ mã hoá, không còn đổi RGBA→NV12 và copy trên CPU. Vì vậy phải làm V2.1 và V2.2 như một mạch, đo sau từng bước, không coi V2.1 là "xong việc tăng tốc". Con số "150–300+ fps" là giả thuyết cần đo, chưa phải cam kết.
3. **Ghi NV12 từ compute shader không chắc dùng được.** Nhiều GPU không hỗ trợ UAV (typed store) trên định dạng NV12. Phải thử sớm ([[@viec/gpu-0-spike]]); phương án thay thế: `ID3D11VideoContext::VideoProcessorBlt` (RGBA→NV12 trên GPU, đúng ma trận BT.709 limited), hoặc ghi 2 texture R8/R8G8 rồi gộp.
4. **Texture từ bộ giải mã phần cứng không dùng thẳng được:** thường là texture array và thiếu cờ `D3D11_BIND_SHADER_RESOURCE`; phải lấy `GetSubresourceIndex()` từ `IMFDXGIBuffer` rồi `CopySubresourceRegion` sang texture riêng (có SRV) trước khi chạy shader.
5. **Biên dịch HLSL:** `fxc.exe` có sẵn trên máy dev (`C:\Program Files (x86)\Windows Kits\10\bin\10.0.26100.0\x64\fxc.exe`) → biên dịch sẵn thành DXBC bằng `build.rs` và nhúng `include_bytes!`; dự phòng `D3DCompile` lúc chạy (`d3dcompiler_47.dll` có sẵn trong System32). Vẫn 1 file `.exe`, không phụ thuộc cài thêm.
6. **Hai GPU (4060 và 5060) / laptop iGPU+dGPU:** phải chọn adapter rõ ràng bằng DXGI (ưu tiên NVIDIA, VRAM lớn nhất; cờ `--gpu <chỉ số>`). Giải mã, hiệu ứng và mã hoá phải cùng một adapter thì mới zero-copy.
7. **Ngưỡng sai lệch cụ thể** (ROADMAP chỉ ghi `max_diff <= 2`): xem hợp đồng GPU.
8. **Mục 2 của ROADMAP (đỉnh RAM audio) chỉ đúng một phần:** biến `prefix` tìm thấy ở `nz_audio/src/ducking.rs` là `Vec<u32>` theo cửa sổ nhỏ, không phải `Vec<f64>` trong `Limiter`; đỉnh RAM thật đến từ việc giữ nguyên cả buffer và `clone`. Vẫn nên tối ưu nhưng ưu tiên thấp (xem [[@viec/a-audio-ram]]).
9. **Thiếu trong ROADMAP:** lệnh chẩn đoán `nzm gpu-info` (liệt kê adapter, MFT phần cứng có sẵn), lệnh đo `nzm bench`, xử lý `DEVICE_REMOVED` (TDR) giữa chừng, vòng đệm texture chống ghi đè khi bộ mã hoá còn dùng, và việc nghiệm thu trên máy RTX.

## Số đo nền (Claude, 2026-12-17, `nzm run thu1.json`, 1080x1920@30, 405 khung, 13,5 s)
| Mốc | Tổng | ms/khung |
|---|---|---|
| Ban đầu (CPU tuần tự) | 26 s | 64 |
| + cache chữ + ống dựng∥mã hoá | 16 s | 40 |
| + `b-perf-effects` của nửa B | 9–12 s | 21–29 |

Tách theo cảnh (chỉ dựng, chưa mã hoá): ảnh Ken Burns+chữ 16,2 ms · ảnh shake/slide 13,6 · ảnh contain+zoom 12,6 · **video+fade 42,2** · mã hoá `write_frame` ≈ 9,4 ms (chạy song song). Từng thao tác 1080x1920 sau tối ưu CPU: fade 1,8 · zoom 5,9 · ken_burns 5,2 · shake 6,2 ms.

## Kiến trúc đích
```text
Cảnh ảnh:  PNG/JPG --CPU: nạp + bake hiệu ứng tĩnh (1 lần/cảnh)--> upload 1 lần --> [GpuImage nền]
Cảnh video: MFT giải mã phần cứng --NV12 texture (VRAM)--> copy sang texture có SRV --> NV12→RGBA
Mỗi khung (toàn bộ trên VRAM):
  transform (cover/contain + ken_burns/shake/zoom = 1 kernel affine + lấy mẫu)
  → color/vignette/fade (kernel điểm ảnh gộp)  → blur nếu có
  → chuyển cảnh (blend 2 cảnh: fade/slide/zoom/glitch)
  → overlay lớp chữ (texture nhỏ, chỉ upload khi lớp chữ đổi — đã có CaptionCache ở nz_timeline)
  → RGBA→NV12 → MFT mã hoá phần cứng (NVENC/AMF/QuickSync) --> MP4
Audio: giữ nguyên đường CPU hiện tại (không đổi).
```

## Hợp đồng chung cho mọi việc GPU (bắt buộc)
**Phân quyền crate:** Antigravity sở hữu `nz_gpu_d3d11` và `nz_videoio_mf`; Claude sở hữu `nz_timeline`, `nz_cli`, `nz_core`, `nz_audio`, `nz_recipe`. Đổi chữ ký công khai đã được bên kia dùng thì ghi `nhat_ky` trước.

**API tối thiểu của `nz_gpu_d3d11`** (Antigravity được điều chỉnh, báo Claude trước khi đổi khi `a-gpu-render` đã tích hợp):
```rust
pub struct GpuOptions { pub adapter: Option<usize>, pub debug_layer: bool }
pub struct GpuContext { /* adapter, ID3D11Device(multithread-protected), IMFDXGIDeviceManager, bộ kernel, pool texture */ }
impl GpuContext {
  pub fn new(o: GpuOptions) -> Result<GpuContext>;      // Err => bên gọi quay về CPU
  pub fn info(&self) -> &AdapterInfo;                    // tên, hãng, VRAM, feature level, LUID
  pub fn device_manager(&self) -> &IMFDXGIDeviceManager; // chung với nz_videoio_mf
  pub fn image(&self, w: u32, h: u32, fmt: GpuFormat) -> Result<GpuImage>; // lấy từ pool
  pub fn upload(&self, f: &Frame) -> Result<GpuImage>;
  pub fn download(&self, g: &GpuImage) -> Result<Frame>; // chủ yếu cho test và fallback
}
pub enum GpuFormat { Rgba8, Nv12 }
// Kernel: đầu vào/đầu ra là &GpuImage, tham số là struct thuần (có thể test độc lập, không phụ thuộc nz_timeline)
pub fn transform(c:&GpuContext, src:&GpuImage, dst:&GpuImage, m:&Affine2D, s:Sampler)->Result<()>; // Bilinear|Lanczos3
pub fn blend(c:&GpuContext, a:&GpuImage, b:&GpuImage, dst:&GpuImage, k:TransitionKind, progress:f32)->Result<()>;
pub fn color_point(c:&GpuContext, io:&GpuImage, p:&PointParams)->Result<()>; // color + vignette + fade gộp một lượt
pub fn blur(c:&GpuContext, src:&GpuImage, dst:&GpuImage, tmp:&GpuImage, sigma:f32)->Result<()>; // tách 2 lượt ngang/dọc
pub fn overlay(c:&GpuContext, dst:&GpuImage, layer:&GpuImage, x:i32, y:i32)->Result<()>; // straight alpha over
pub fn rgba_to_nv12(..); pub fn nv12_to_rgba(..); // BT.709 limited, khớp đường CPU
```
`GpuImage`: bọc `ID3D11Texture2D` + SRV + UAV (nếu định dạng cho phép) + kích thước + định dạng.

**Dung sai so với đường CPU (đề xuất khởi đầu, điều chỉnh bằng `nhat_ky` có số đo):** kernel điểm ảnh (color/vignette/fade, blend) lệch tối đa ≤ 2/255; lấy mẫu song tuyến ≤ 2/255; Lanczos và blur: PSNR ≥ 45 dB và lệch tối đa ≤ 6/255; chuyển cảnh ≤ 3/255. Test dùng ảnh tổng hợp có cạnh sắc + ảnh thật, kích thước lẻ (vd 1079x1917) để bắt lỗi làm tròn/biên.

**Fallback & lỗi:** mọi hàm trả `Result`. `GpuContext::new` lỗi, thiếu feature, shader lỗi, `DXGI_ERROR_DEVICE_REMOVED/RESET` giữa chừng → `nz_timeline` chuyển sang CPU **từ đúng khung đang dựng** (không dựng lại từ đầu), ghi một cảnh báo vào `Report::warnings`, và kết quả cuối cùng vẫn hợp lệ. `--backend gpu` mà không có GPU → lỗi rõ ràng (không tự lùi); `auto` thì lùi; `cpu` không đụng tới GPU.

**Bộ đệm & đồng bộ:** immediate context không an toàn đa luồng → bật `ID3D10Multithread::SetMultithreadProtected(true)`; texture gửi cho bộ mã hoá lấy từ vòng đệm `N ≥ PIPELINE_DEPTH + 2` khung (hiện `PIPELINE_DEPTH = 4`) và chỉ tái sử dụng khi bộ mã hoá đã trả; dùng `ID3D11Query`/fence để biết GPU đã xong trước khi giao khung. Ước lượng VRAM 4K: mỗi RGBA 33 MB, tổng < 400 MB.

**Chọn adapter:** DXGI `EnumAdapters1`; bỏ qua WARP/Microsoft Basic Render; ưu tiên NVIDIA rồi theo VRAM; `--gpu <n>` để ép; in rõ adapter đã chọn trong báo cáo.

**Biên dịch shader:** `crates/nz_gpu_d3d11/shaders/*.hlsl` (cs_5_0), `build.rs` gọi `fxc.exe` nhúng DXBC; nếu không tìm thấy `fxc.exe` thì `build.rs` in cảnh báo và crate dùng `D3DCompile` lúc chạy. Có `numthreads(16,16,1)` làm mặc định, đo lại nếu cần.

**Đo & báo cáo:** dùng `nzm bench` (xem [[@viec/gpu-0-spike]]) và đo bằng `ID3D11Query` (timestamp) cho thời gian GPU, đồng hồ tường cho tổng. Mỗi việc xong ghi `nhat_ky`: card, ms/khung CPU vs GPU, kích thước, dung sai đo được. Mục tiêu để đo (chưa phải cam kết): cảnh ảnh 1080x1920 ≤ 6 ms/khung tổng cả chuỗi; cảnh video ≤ 12 ms; end-to-end 4K 60 fps timeline ảnh ≥ 60 fps (thời gian thực).

## Thứ tự & phụ thuộc
`gpu-0-spike` → `gpu-1-nen-d3d11` → { `gpu-2-nhan-hlsl` ∥ `b-gpu-encode` } → `a-gpu-render` (tích hợp từng phần ngay khi có kernel, không chờ hết) → `gpu-9-nghiem-thu-rtx`. Việc không thuộc GPU: [[@viec/a-jump-cut]], [[@viec/b-h264-chat-luong]], [[@viec/a-audio-ram]] (ưu tiên thấp, làm xen kẽ).

## Rủi ro chính (và cách chặn)
- NV12 UAV không có → spike quyết định dùng VideoProcessorBlt hay R8/R8G8.
- Khác biệt driver NVIDIA/AMD/Intel với texture giải mã → test trên RX 580 ở đây + máy RTX của người dùng; không giả định một hãng.
- Kết quả GPU lệch màu/biên so với CPU → test chéo pixel là cổng bắt buộc trước khi bật `auto` mặc định.
- TDR/driver reset → fallback giữa chừng có test mô phỏng (cho lỗi giả sau khung N).
- Mã hoá phần cứng chất lượng khác CPU → so sánh SSIM/PSNR cùng bitrate, ghi lại.
- Không có máy NVIDIA ở máy dev → nghiệm thu NVENC phụ thuộc người dùng chạy `nzm gpu-info` + `nzm bench` trên 4060/5060.

## Câu hỏi mở
- Có cần 8K hoặc HEVC/AV1 (RTX 40/50 mã hoá được)? Hợp đồng hiện chỉ H.264; chỉ mở rộng khi người dùng cần.
- Người dùng có hai máy (4060, 5060) hay một máy gắn cả hai card?

## Kế hoạch 5 đợt & cầu nối A/B (Claude, 2026-12-17)
Kho nằm trong dự án (`D:\nZ_System\nZ_Media\kho_nZ_SQL`), hai bên đọc/ghi trực tiếp bằng nZ SQL 2. Quy ước tiền tố nhật ký: [BAN-GIAO] · [YEU-CAU A→B] / [YEU-CAU B→A] · [DOI-API] · [QUYET-DINH] · [CHAN].

| Đợt | B (Antigravity) | A (Claude) |
|---|---|---|
| 0 | Đổi đường dẫn kho | Dời kho vào dự án, quy ước nhật ký (xong) |
| 1 | [[@viec/gpu-0-spike]] (CHỜ LỆNH người dùng) | [[@viec/a-frame-source]] → [[@viec/a-bench-harness]] ∥ [[@viec/a-fault-inject]] |
| 2 | [[@viec/gpu-1-nen-d3d11]] | `GpuRenderer` dựng khung theo API hợp đồng, kiểm bằng bản giả CPU |
| 3 | [[@viec/gpu-2-nhan-hlsl]] (giao từng kernel) → [[@viec/b-gpu-encode]] | [[@viec/a-gpu-render]] tích hợp dần; xen [[@viec/a-jump-cut]], [[@viec/a-audio-ram]] |
| 4 | [[@viec/b-h264-chat-luong]] | [[@viec/gpu-9-nghiem-thu-rtx]] (người dùng chạy trên RTX) |

Cổng chuyển đợt = điều kiện nghiệm thu trong từng việc + một dòng [BAN-GIAO]. Quyền sở hữu crate giữ như hợp đồng ở trên.
