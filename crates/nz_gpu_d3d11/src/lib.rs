//! `nz_gpu_d3d11` — Nền tảng tăng tốc GPU Direct3D 11 + HLSL Compute Shader (thuần Windows) cho nZ_Media.
//!
//! Cung cấp:
//! - `GpuContext`: chọn adapter DXGI, khởi tạo `ID3D11Device` (bật `VIDEO_SUPPORT` + `SetMultithreadProtected`),
//!   chia sẻ `IMFDXGIDeviceManager` với `nz_videoio_mf`.
//! - `GpuImage`: texture trên VRAM tự động trả về pool theo `(width, height, format)` khi drop.
//! - Nạp shader HLSL (`cs_5_0`): ưu tiên DXBC biên dịch sẵn bằng `fxc.exe` qua `build.rs`, dự phòng `D3DCompile`.
//! - `upload(&Frame)` / `download(&GpuImage)`, `measure_gpu_ms`, và `GpuError::DeviceLost` để fallback CPU.

mod context;
mod error;
pub mod kernels;
mod pool;
mod shader;
mod timer;
mod types;

pub use context::{upload_roundtrip, GpuContext, GpuFence};
pub use error::{GpuError, GpuResult};
#[cfg(windows)]
pub use kernels::copy_nv12_subresource;
pub use kernels::{
    blend, blur, color_point, color_point_to, download_nv12, download_roi, erase_roi, mask_iou,
    nv12_to_rgba, nv12_to_rgba_with, overlay, overlay_opacity, rgba_to_nv12, text_mask, transform, transform_ex,
    upload_nv12, zone_edge, Affine2D, BorderMode, EraseParams, PointParams, Sampler,
    TransformParams, TransitionKind, YuvColorSpace, ZoneEdgeMetrics,
};
pub use pool::GpuImage;
pub use shader::shader_compile_mode;
pub use types::{AdapterInfo, GpuFormat, GpuOptions, PoolStats};

#[cfg(test)]
mod tests {
    use super::*;
    use nz_core::Frame;

    fn make_pattern_frame(w: u32, h: u32) -> Frame {
        let mut f = Frame::new(w, h).unwrap();
        let stride = f.stride();
        let data = f.data_mut();
        for y in 0..h as usize {
            let row = &mut data[y * stride..(y + 1) * stride];
            for x in 0..w as usize {
                let off = x * 4;
                row[off] = ((x * 7 + y * 3) & 0xFF) as u8;
                row[off + 1] = (((x * 5) ^ (y * 11)) & 0xFF) as u8;
                row[off + 2] = ((y * 13 + 37) & 0xFF) as u8;
                row[off + 3] = if (x + y) % 5 == 0 { 128 } else { 255 };
            }
        }
        f
    }

    fn try_ctx() -> Option<GpuContext> {
        match GpuContext::new(GpuOptions::default()) {
            Ok(c) => Some(c),
            Err(e) => {
                eprintln!("[skip test GPU] không có GPU D3D11 phù hợp: {e}");
                None
            }
        }
    }

    #[test]
    fn device_lost_error_is_distinguishable() {
        let err = GpuError::DeviceLost {
            reason_hr: 0x887A_0005_u32 as i32,
            detail: "mock TDR".into(),
        };
        assert!(err.is_device_lost());
        assert!(err.to_string().contains("DeviceLost"));
        assert!(!GpuError::InvalidInput("x".into()).is_device_lost());
    }

    #[test]
    fn upload_download_matches_exact_across_sizes() {
        let Some(ctx) = try_ctx() else {
            return;
        };
        for &(w, h) in &[
            (1u32, 1u32),
            (2, 2),
            (1079, 1917),
            (1920, 1080),
            (3840, 2160),
        ] {
            let src = make_pattern_frame(w, h);
            let back = upload_roundtrip(&ctx, &src)
                .unwrap_or_else(|e| panic!("upload/download {w}x{h} lỗi: {e}"));
            assert_eq!(back.width(), w);
            assert_eq!(back.height(), h);
            assert_eq!(
                back.data(),
                src.data(),
                "pixel upload->download không khớp tuyệt đối ở {w}x{h}"
            );
        }
    }

    #[test]
    fn copy_shader_matches_exact_pixels_and_reports_gpu_time() {
        let Some(ctx) = try_ctx() else {
            return;
        };
        for &(w, h) in &[(1079u32, 1917u32), (1080, 1920)] {
            let src_frame = make_pattern_frame(w, h);
            let src_gpu = ctx.upload(&src_frame).expect("upload");
            let dst_gpu = ctx.image(w, h, GpuFormat::Rgba8).expect("alloc dst");

            let gpu_ms = ctx
                .measure_gpu_ms(|c| c.copy(&src_gpu, &dst_gpu))
                .expect("measure copy");
            assert!(gpu_ms.is_finite() && gpu_ms >= 0.0, "gpu_ms={gpu_ms}");

            let back = ctx.download(&dst_gpu).expect("download");
            assert_eq!(
                back.data(),
                src_frame.data(),
                "copy.hlsl lệch pixel ở {w}x{h}"
            );
        }
    }

    #[test]
    fn texture_pool_reuses_dropped_images() {
        let Some(ctx) = try_ctx() else {
            return;
        };
        ctx.clear_pool();
        let before = ctx.pool_stats();
        {
            let _a = ctx.image(640, 360, GpuFormat::Rgba8).expect("alloc 1");
        }
        let after_drop = ctx.pool_stats();
        assert_eq!(after_drop.cached_count, 1);

        {
            let _b = ctx.image(640, 360, GpuFormat::Rgba8).expect("reuse 1");
        }
        let after_reuse = ctx.pool_stats();
        assert_eq!(after_reuse.created, before.created + 1);
        assert!(after_reuse.reused > before.reused);
    }

    #[test]
    fn invalid_adapter_and_odd_nv12_are_rejected() {
        let Some(ctx) = try_ctx() else {
            return;
        };
        let bad = GpuContext::new(GpuOptions {
            adapter: Some(99),
            debug_layer: false,
        });
        assert!(matches!(bad, Err(GpuError::NoAdapter(_))));

        let odd = ctx.image(15, 16, GpuFormat::Nv12);
        assert!(matches!(odd, Err(GpuError::InvalidInput(_))));

        let ok_nv12 = ctx.image(64, 64, GpuFormat::Nv12).expect("NV12 64x64");
        #[cfg(windows)]
        assert!(ok_nv12.nv12_srvs().is_some());
    }

    #[test]
    fn kernels_reject_src_dst_aliasing() {
        let Some(ctx) = try_ctx() else {
            return;
        };
        let a = ctx.image(64, 64, GpuFormat::Rgba8).expect("alloc a");
        let b = ctx.image(64, 64, GpuFormat::Rgba8).expect("alloc b");

        assert!(matches!(ctx.copy(&a, &a), Err(GpuError::InvalidInput(_))));
        assert!(matches!(
            transform(&ctx, &a, &a, &Affine2D::identity(), Sampler::Bilinear),
            Err(GpuError::InvalidInput(_))
        ));
        let bg_params = TransformParams {
            border: BorderMode::Background,
            ..TransformParams::simple(Affine2D::identity(), Sampler::Bilinear)
        };
        assert!(matches!(
            transform_ex(&ctx, &a, &b, Some(&b), &bg_params),
            Err(GpuError::InvalidInput(_))
        ));
        assert!(matches!(
            blend(&ctx, &a, &b, &a, TransitionKind::Fade, 0.5),
            Err(GpuError::InvalidInput(_))
        ));
        assert!(matches!(
            blend(&ctx, &a, &b, &b, TransitionKind::Fade, 0.5),
            Err(GpuError::InvalidInput(_))
        ));
        assert!(matches!(
            color_point_to(&ctx, &a, &a, &PointParams::default()),
            Err(GpuError::InvalidInput(_))
        ));
        assert!(matches!(
            overlay(&ctx, &a, &a, 0, 0),
            Err(GpuError::InvalidInput(_))
        ));
        assert!(matches!(
            blur(&ctx, &a, &a, &b, 3.0),
            Err(GpuError::InvalidInput(_))
        ));
        assert!(matches!(
            blur(&ctx, &a, &b, &a, 3.0),
            Err(GpuError::InvalidInput(_))
        ));
        assert!(matches!(
            blur(&ctx, &a, &b, &b, 3.0),
            Err(GpuError::InvalidInput(_))
        ));
        assert!(matches!(
            erase_roi(&ctx, &a, &a, None, &EraseParams::default()),
            Err(GpuError::InvalidInput(_))
        ));
        assert!(matches!(
            erase_roi(&ctx, &a, &b, Some(&a), &EraseParams::default()),
            Err(GpuError::InvalidInput(_))
        ));
    }

    #[test]
    fn erase_roi_borrows_matching_clean_plate_and_falls_back_to_push_pull_when_stale() {
        let Some(ctx) = try_ctx() else {
            return;
        };
        // Khung 160x120 nền xanh lá (40, 160, 80), có vết "chữ trắng" 24x24 ở giữa vùng ROI (32, 24, 96, 72).
        let mut frame = Frame::filled(160, 120, nz_core::Rgba::new(40, 160, 80, 255)).unwrap();
        let fstride = frame.stride();
        for y in 44..68usize {
            let row = &mut frame.data_mut()[y * fstride..(y + 1) * fstride];
            for x in 68..92usize {
                row[x * 4..x * 4 + 4].copy_from_slice(&[250, 250, 250, 255]);
            }
        }

        // Mặt nạ ROI 96x72: vùng chữ (36..60, 20..44) = 255, nền xung quanh = 0.
        let mut mask = Frame::filled(96, 72, nz_core::Rgba::new(0, 0, 0, 255)).unwrap();
        let mstride = mask.stride();
        for y in 20..44usize {
            let row = &mut mask.data_mut()[y * mstride..(y + 1) * mstride];
            for x in 36..60usize {
                row[x * 4..x * 4 + 4].copy_from_slice(&[255, 255, 255, 255]);
            }
        }

        // 1) Clean plate khớp cảnh (nền xung quanh xanh lá, ở giữa có chi tiết xanh dương đặc trưng 20, 90, 220):
        //    MAD nền = 0 -> w_clean = 1.0 -> phải mượn đúng chi tiết xanh dương từ clean_plate!
        let mut clean_match = Frame::filled(96, 72, nz_core::Rgba::new(40, 160, 80, 255)).unwrap();
        for y in 20..44usize {
            let row = &mut clean_match.data_mut()[y * mstride..(y + 1) * mstride];
            for x in 36..60usize {
                row[x * 4..x * 4 + 4].copy_from_slice(&[20, 90, 220, 255]);
            }
        }

        let g_mask = ctx.upload(&mask).unwrap();
        let g_clean_ok = ctx.upload(&clean_match).unwrap();
        let g_dst1 = ctx.upload(&frame).unwrap();
        let params = EraseParams {
            x: 32,
            y: 24,
            ..EraseParams::default()
        };
        erase_roi(&ctx, &g_dst1, &g_mask, Some(&g_clean_ok), &params).expect("erase_roi clean match");
        let out1 = ctx.download(&g_dst1).unwrap();
        let p1 = out1.pixel(80, 56).unwrap();
        assert!(
            (p1.r as i32 - 20).abs() <= 2 && (p1.g as i32 - 90).abs() <= 2 && (p1.b as i32 - 220).abs() <= 2,
            "phải mượn 100% clean_plate khi nền khớp, nhận {p1:?}"
        );

        // 2) Clean plate lệch cảnh (toàn màu đỏ 220, 30, 30 -> MAD nền rất lớn -> w_clean = 0.0):
        //    Phải bác bỏ clean_plate đỏ và dùng tháp Push-Pull lấp đúng màu nền xanh lá (40, 160, 80)!
        let clean_stale = Frame::filled(96, 72, nz_core::Rgba::new(220, 30, 30, 255)).unwrap();
        let g_clean_bad = ctx.upload(&clean_stale).unwrap();
        let g_dst2 = ctx.upload(&frame).unwrap();
        erase_roi(&ctx, &g_dst2, &g_mask, Some(&g_clean_bad), &params).expect("erase_roi push_pull fallback");
        let out2 = ctx.download(&g_dst2).unwrap();
        let p2 = out2.pixel(80, 56).unwrap();
        assert!(
            (p2.r as i32 - 40).abs() <= 3 && (p2.g as i32 - 160).abs() <= 3 && (p2.b as i32 - 80).abs() <= 3,
            "phải bác bỏ clean_plate cũ và lấp bằng Push-Pull xanh lá, nhận {p2:?}"
        );
    }

    #[test]
    fn erase_roi_preserves_sharp_vertical_and_horizontal_background_edges() {
        let Some(ctx) = try_ctx() else {
            return;
        };
        let (w, h) = (240u32, 96u32);
        let beige = nz_core::Rgba::new(210, 195, 155, 255);
        let green = nz_core::Rgba::new(65, 130, 85, 255);

        // 1) Ranh giới dọc sắc nét tại x = 120, lỗ chữ nằm ngang (x=88..152, y=24..72)
        let mut gt_v = Frame::new(w, h).unwrap();
        let mut src_v = Frame::new(w, h).unwrap();
        let mut mask = Frame::filled(w, h, nz_core::Rgba::new(0, 0, 0, 255)).unwrap();
        for y in 0..h {
            for x in 0..w {
                let c = if x < 120 { beige } else { green };
                gt_v.set_pixel(x, y, c);
                let in_hole = (88..152).contains(&x) && (24..72).contains(&y);
                src_v.set_pixel(x, y, if in_hole { nz_core::Rgba::new(250, 250, 250, 255) } else { c });
                if in_hole {
                    mask.set_pixel(x, y, nz_core::Rgba::new(255, 255, 255, 255));
                }
            }
        }
        let g_mask = ctx.upload(&mask).unwrap();
        let g_v = ctx.upload(&src_v).unwrap();
        erase_roi(&ctx, &g_v, &g_mask, None, &EraseParams::default()).unwrap();
        let out_v = ctx.download(&g_v).unwrap();
        // Hai bên ranh giới cách đúng 2px phải giữ nguyên sắc màu gốc (không bị nhoè sang nhau)
        let p_left = out_v.pixel(118, 48).unwrap();
        let p_right = out_v.pixel(122, 48).unwrap();
        assert!((p_left.r as i32 - 210).abs() <= 5 && (p_left.b as i32 - 155).abs() <= 5, "bên trái cạnh dọc bị nhoè: {p_left:?}");
        assert!((p_right.r as i32 - 65).abs() <= 5 && (p_right.g as i32 - 130).abs() <= 5, "bên phải cạnh dọc bị nhoè: {p_right:?}");

        // 2) Ranh giới ngang sắc nét tại y = 48, nhiều nét chữ cắt ngang biên
        let mut src_h = Frame::new(w, h).unwrap();
        let mut mask_h = Frame::filled(w, h, nz_core::Rgba::new(0, 0, 0, 255)).unwrap();
        for y in 0..h {
            for x in 0..w {
                let c = if y < 48 { beige } else { green };
                let in_hole = (24..72).contains(&y) && ((50..78).contains(&x) || (106..134).contains(&x) || (162..190).contains(&x));
                src_h.set_pixel(x, y, if in_hole { nz_core::Rgba::new(250, 250, 250, 255) } else { c });
                if in_hole {
                    mask_h.set_pixel(x, y, nz_core::Rgba::new(255, 255, 255, 255));
                }
            }
        }
        let g_mask_h = ctx.upload(&mask_h).unwrap();
        let g_h = ctx.upload(&src_h).unwrap();
        erase_roi(&ctx, &g_h, &g_mask_h, None, &EraseParams::default()).unwrap();
        let out_h = ctx.download(&g_h).unwrap();
        let p_top = out_h.pixel(120, 45).unwrap();
        let p_bot = out_h.pixel(120, 51).unwrap();
        assert!((p_top.r as i32 - 210).abs() <= 6 && (p_top.b as i32 - 155).abs() <= 6, "phía trên cạnh ngang bị nhoè: {p_top:?}");
        assert!((p_bot.r as i32 - 65).abs() <= 6 && (p_bot.g as i32 - 130).abs() <= 6, "phía dưới cạnh ngang bị nhoè: {p_bot:?}");
    }

    #[test]
    fn measure_gpu_ms_allows_wait_idle_inside_closure_without_deadlock() {
        let Some(ctx) = try_ctx() else {
            return;
        };
        let src_frame = make_pattern_frame(128, 128);
        let src = ctx.upload(&src_frame).expect("upload");
        let dst = ctx.image(128, 128, GpuFormat::Rgba8).expect("dst");

        let ms = ctx
            .measure_gpu_ms(|c| {
                c.copy(&src, &dst)?;
                c.wait_idle()?;
                Ok(())
            })
            .expect("measure_gpu_ms không được deadlock khi closure gọi wait_idle()");
        assert!(ms.is_finite() && ms >= 0.0, "ms={ms}");
    }

    #[test]
    fn concurrent_download_and_kernels_never_corrupt_frames() {
        use std::sync::Arc;

        let Some(ctx) = try_ctx() else {
            return;
        };
        let ctx = Arc::new(ctx);

        // Pha A: 2 luồng đồng thời download 512x512 (250 vòng/luồng = 500 lượt) — tái hiện probe cũ từng hỏng ~5%.
        let f1 = Frame::filled(512, 512, nz_core::Rgba::new(230, 40, 20, 255)).unwrap();
        let f2 = Frame::filled(512, 512, nz_core::Rgba::new(20, 60, 240, 255)).unwrap();
        let g1 = Arc::new(ctx.upload(&f1).expect("upload g1"));
        let g2 = Arc::new(ctx.upload(&f2).expect("upload g2"));

        let c1 = Arc::clone(&ctx);
        let g1_t = Arc::clone(&g1);
        let exp1 = f1.data().to_vec();
        let t1 = std::thread::spawn(move || {
            for i in 0..250 {
                let back = c1.download(&g1_t).expect("download t1");
                assert_eq!(back.data(), exp1.as_slice(), "t1 hỏng ở vòng {i}");
            }
        });

        let c2 = Arc::clone(&ctx);
        let g2_t = Arc::clone(&g2);
        let exp2 = f2.data().to_vec();
        let t2 = std::thread::spawn(move || {
            for i in 0..250 {
                let back = c2.download(&g2_t).expect("download t2");
                assert_eq!(back.data(), exp2.as_slice(), "t2 hỏng ở vòng {i}");
            }
        });
        t1.join().unwrap();
        t2.join().unwrap();

        // Pha B: 2 luồng đồng thời chạy kernel (copy + color_point) + download ở 2 kích thước khác nhau.
        let pat_a = make_pattern_frame(512, 512);
        let pat_b = make_pattern_frame(384, 256);
        let ga_src = Arc::new(ctx.upload(&pat_a).expect("upload pat_a"));
        let gb_src = Arc::new(ctx.upload(&pat_b).expect("upload pat_b"));

        let ca = Arc::clone(&ctx);
        let exp_a = pat_a.data().to_vec();
        let ta = std::thread::spawn(move || {
            let dst = ca.image(512, 512, GpuFormat::Rgba8).unwrap();
            for i in 0..150 {
                ca.copy(&ga_src, &dst).expect("copy ta");
                let back = ca.download(&dst).expect("download ta");
                assert_eq!(back.data(), exp_a.as_slice(), "ta copy+download hỏng ở vòng {i}");
            }
        });

        let cb = Arc::clone(&ctx);
        let exp_b = pat_b.data().to_vec();
        let tb = std::thread::spawn(move || {
            let dst = cb.image(384, 256, GpuFormat::Rgba8).unwrap();
            for i in 0..150 {
                transform(&cb, &gb_src, &dst, &Affine2D::identity(), Sampler::Bilinear)
                    .expect("transform tb");
                let back = cb.download(&dst).expect("download tb");
                assert_eq!(
                    back.data(),
                    exp_b.as_slice(),
                    "tb transform+download hỏng ở vòng {i}"
                );
            }
        });
        ta.join().unwrap();
        tb.join().unwrap();
    }
}
