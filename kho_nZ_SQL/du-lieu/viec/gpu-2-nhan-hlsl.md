---
ten: Bộ kernel HLSL + test đối chiếu CPU: transform, blend, color gộp, blur, overlay, NV12↔RGBA
trang_thai: xong
uu_tien: 1
nguoi_lam: @nguoi/antigravity
thuoc: @muc_tieu/chang-4-v2-gpu-mo-rong
phu_thuoc: [@viec/gpu-1-nen-d3d11]
thu_muc: crates/nz_gpu_d3d11
---
## Mục tiêu
Các kernel mà `nz_timeline` đang dùng, chạy trên VRAM, khớp CPU trong dung sai. Giao từng kernel ngay khi xong (đừng chờ làm hết) để Claude tích hợp dần.

## Thứ tự làm (theo giá trị thực đo được)
1. **`transform`:** một kernel affine + lấy mẫu (Bilinear, rồi Lanczos3) bao trùm cover/contain, Ken Burns, camera shake, zoom. Chiếm phần lớn thời gian dựng cảnh ảnh. Tham số: ma trận 2x3, vùng cắt, kiểu biên (kẹp), nền (cho contain: nhận texture nền blur hoặc màu trơn). Khớp `nz_effects::KenBurns/CameraShake` và `nz_image` (CropRatio, ResizeLanczos, FitCanvas).
2. **`blend` (chuyển cảnh):** fade, slide_left/right/up/down, zoom_in/out, glitch. Khớp `nz_effects::transitions` (seed glitch giống nhau để kết quả tất định).
3. **`color_point`:** gộp color (5 preset + tham số rời) + vignette + fade-to-color/fade-in/out thành một lượt đọc/ghi.
4. **`overlay`:** dán lớp chữ RGBA nhỏ tại (x,y), straight alpha, khớp `nz_image::alpha_composite_over`.
5. **`blur`:** Gaussian tách 2 lượt, dùng shared memory theo hàng (`groupshared`) để giảm đọc trùng; sigma lớn → giảm độ phân giải (mip) rồi phóng lại.
6. **`rgba_to_nv12` / `nv12_to_rgba`** (BT.709 limited, khớp CPU và nz_videoio_mf): cài theo phương án chốt ở [[@viec/gpu-0-spike]].

## Quy tắc
- Mỗi kernel kèm test: so với đường CPU trên ảnh tổng hợp (cạnh sắc, dải màu, alpha) và ảnh thật, kích thước lẻ; ghi lệch tối đa + PSNR vào `nhat_ky`. Dung sai khởi đầu trong mục Hợp đồng GPU của chặng.
- Dùng độ chính xác float32 trong shader, chuyển về UNORM khi ghi; chú ý làm tròn (cộng 0,5) giống CPU để lệch ≤ 2.
- Không đổi hành vi của đường CPU. Nếu thấy lỗi ở CPU khi so sánh, báo Claude/ghi `nhat_ky` thay vì sửa lặng lẽ.

## Nghiệm thu
Mỗi kernel: test pass (skip khi không có GPU), `nhat_ky` có ms GPU (timestamp query) ở 1080x1920 và 3840x2160, so với ms CPU hiện tại; clippy sạch.

## Kết quả đo & Hoàn thành 6/6 kernel (RTX 5060, 2026-12-17)

Đã hoàn thành đủ 6/6 kernel HLSL (`cs_5_0`, biên dịch sẵn DXBC bằng `fxc.exe` qua `build.rs`) trong `crates/nz_gpu_d3d11`, đối chiếu CPU bằng `nz_core::compare` (ảnh tổng hợp cạnh sắc + dải màu + alpha, kích thước lẻ `539x957`/`541x959`) và đo GPU timestamp trên **RTX 5060 (`--release`)**:

| Kernel | Shader DXBC | Sai lệch vs CPU (`nz_core::compare`) | 1080×1920 (GPU vs CPU) | 3840×2160 (GPU vs CPU) |
|---|---|---|---|---|
| 1. `transform` | `transform_bilinear`, `transform_lanczos` | KenBurns: `max=2, PSNR=63.1 dB`; Shake: `max=3, PSNR=61.0 dB` (CPU trôi Q16); Cover Lanczos3: `max=1, PSNR=66.4 dB`; Contain Solid: `max=1, PSNR=63.1 dB` | Bilinear **0.026–0.027 ms** vs 1.64–1.74 ms (**62–65×**); Lanczos3 **0.475 ms** vs 6.77 ms (**14×**) | Bilinear **0.155–0.160 ms** vs 4.88–6.65 ms (**32–42×**); Lanczos3 **1.893 ms** vs 21.88 ms (**12×**) |
| 2. `blend` | `blend` | Fade: `max=1, 61.8 dB`; Slide (4 hướng): **`max=0` (bit-exact)**; Zoom In/Out: `max=2, 57.4–57.7 dB`; Glitch: **`max=0` (bit-exact)** | **0.022–0.041 ms** vs 0.99–2.23 ms (**37–55×**) | **0.148–0.218 ms** vs 3.34–8.63 ms (**20–40×**) |
| 3. `color_point` | `color_point` | Gộp Color+Vignette+Fade: `max=1, 55.6 dB`; Noir: `max=1, 68.3 dB` | **0.027 ms** (ping-pong) / 0.046 ms (in-place) vs 3.08 ms (**115×**) | **0.145 ms** / 0.183 ms vs 10.17 ms (**70×**) |
| 4. `overlay` | `overlay` | Inside + clip âm/tràn biên: `max=1, PSNR=86.3–92.8 dB` | **0.0082 ms** (810×240) vs 0.05 ms (**6×**) | **0.0124 ms** (1600×270) vs 0.07 ms (**6×**) |
| 5. `blur` | `blur_h`, `blur_v` (`groupshared`) | vs Gaussian chuẩn: `max=1, 61.0 dB`; vs CPU 3-box: `sigma=4` **50.5 dB** (nội vùng `max=5`), `sigma=18` mip **53.5 dB** (nội vùng `max=2`) | `sigma=5` **0.242 ms** vs 14.85 ms (**62×**); `sigma=18` mip **0.144 ms** vs 13.71 ms (**95×**) | `sigma=5` **0.960 ms** vs 56.64 ms (**59×**); `sigma=18` mip **0.572 ms** vs 53.06 ms (**93×**) |
| 6. `nv12` | `rgba_to_nv12`, `nv12_to_rgba` (+ dự phòng VP) | `rgba_to_nv12`: `max=1, mean=0.00000`; `nv12_to_rgba` (4 không gian màu): `max=1, PSNR=98.3–111.3 dB` | `rgba→nv12` **0.014 ms** vs 3.14 ms (**224×**); `nv12→rgba` **0.026 ms** vs 1.82 ms (**71×**) | `rgba→nv12` **0.057 ms** vs 3.85 ms (**67×**); `nv12→rgba` **0.151 ms** vs 6.75 ms (**45×**) |

Kiểm thử: `cargo test --workspace` pass toàn bộ (gồm 14 test của `nz_gpu_d3d11`); `cargo clippy --workspace --all-targets -- -D warnings` sạch 0 cảnh báo.
