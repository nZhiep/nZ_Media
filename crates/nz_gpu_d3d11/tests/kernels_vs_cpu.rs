//! Kiểm thử đối chiếu pixel từng kernel GPU của `nz_gpu_d3d11` với đường CPU chuẩn (`nz_effects`, `nz_image`, `nz_videoio_mf`)
//! bằng `nz_core::compare`. Tự bỏ qua (skip) nếu máy chạy không có GPU D3D11.

use nz_core::{compare, Ctx, Filter, Frame, FrameTransform, Rational, Rgba, Time};
use nz_effects::{
    CameraShake, CrossFade, Easing, FadeToColor, GlitchTransition, KenBurns, SlideDirection,
    SlideTransition, Transition, ZoomDirection, ZoomTransition,
};
use nz_gpu_d3d11::{
    blend, blur, color_point, download_nv12, nv12_to_rgba_with, overlay, rgba_to_nv12, transform,
    transform_ex, upload_nv12, Affine2D, BorderMode, GpuContext, GpuFormat, GpuOptions,
    PointParams, Sampler, TransformParams, TransitionKind, YuvColorSpace,
};
use nz_image::{
    alpha_composite_over, BackgroundMode, ColorAdjust, CropFocus, CropRatio, FitCanvas,
    GaussianBlur, ResizeLanczos, Vignette,
};
use nz_videoio_mf::{nv12_to_rgba as cpu_nv12_to_rgba, rgba_to_nv12_bt709, ColorMatrix, NominalRange};

fn try_ctx() -> Option<GpuContext> {
    match GpuContext::new(GpuOptions::default()) {
        Ok(c) => Some(c),
        Err(e) => {
            eprintln!("[skip test GPU] {e}");
            None
        }
    }
}

/// Tạo ảnh tổng hợp có dải màu mượt, cạnh sắc caro, đường chéo và alpha bán trong suốt.
fn make_rich_frame(w: u32, h: u32, with_alpha: bool) -> Frame {
    let mut f = Frame::new(w, h).unwrap();
    let stride = f.stride();
    let data = f.data_mut();
    for y in 0..h as usize {
        let row = &mut data[y * stride..(y + 1) * stride];
        for x in 0..w as usize {
            let off = x * 4;
            let checker = ((x / 17) + (y / 19)) % 2 == 0;
            let stripe = (x + y) % 23 < 3;
            if stripe {
                row[off] = 245;
                row[off + 1] = 220;
                row[off + 2] = 30;
            } else if checker {
                row[off] = ((x * 255) / w.max(1) as usize) as u8;
                row[off + 1] = ((y * 255) / h.max(1) as usize) as u8;
                row[off + 2] = 200;
            } else {
                row[off] = 30;
                row[off + 1] = 90;
                row[off + 2] = 220;
            }
            row[off + 3] = if with_alpha && (x / 11 + y / 13) % 3 == 0 {
                160
            } else {
                255
            };
        }
    }
    f
}

fn dummy_ctx(secs: f64) -> Ctx {
    Ctx {
        time: Time::from_secs_f64(secs),
        frame_index: (secs * 30.0) as u64,
        fps: Rational::new(30, 1).unwrap(),
    }
}

#[test]
fn kernel1_transform_ken_burns_matches_cpu_odd_size() {
    let Some(ctx) = try_ctx() else {
        return;
    };
    // Kích thước lẻ để bắt lỗi làm tròn & biên
    let (w, h) = (539u32, 957u32);
    let src = make_rich_frame(w, h, false);

    let kb = KenBurns {
        start_scale: 1.0,
        end_scale: 1.32,
        start_center: (0.4, 0.45),
        end_center: (0.65, 0.58),
        start: Time::ZERO,
        duration: Time::from_secs_f64(2.0),
        easing: Easing::EaseInOut,
    };
    let mut cpu = src.clone();
    kb.apply(&mut cpu, &dummy_ctx(1.1)).unwrap();

    let t = Easing::EaseInOut.eval(1.1 / 2.0);
    let scale = 1.0 + (1.32 - 1.0) * t;
    let cx = 0.4 + (0.65 - 0.4) * t;
    let cy = 0.45 + (0.58 - 0.45) * t;
    let affine = Affine2D::ken_burns(w, h, scale, cx, cy);

    let g_src = ctx.upload(&src).unwrap();
    let g_dst = ctx.image(w, h, GpuFormat::Rgba8).unwrap();
    transform(&ctx, &g_src, &g_dst, &affine, Sampler::Bilinear).unwrap();
    let gpu = ctx.download(&g_dst).unwrap();

    let diff = compare(&cpu, &gpu).unwrap();
    eprintln!(
        "[transform/ken_burns 539x957] max_diff={}, mean_abs={:.4}, psnr={:.2} dB",
        diff.max_diff, diff.mean_abs, diff.psnr_db
    );
    // Hợp đồng: lấy mẫu song tuyến ≤ 2/255
    assert!(
        diff.within(2),
        "KenBurns GPU lệch CPU quá 2: {diff:?}"
    );
    assert!(diff.psnr_db >= 50.0, "PSNR quá thấp: {diff:?}");
}

#[test]
fn kernel1_transform_camera_shake_matches_cpu_odd_size() {
    let Some(ctx) = try_ctx() else {
        return;
    };
    let (w, h) = (541u32, 959u32);
    let src = make_rich_frame(w, h, false);

    let shake = CameraShake {
        amplitude_px: 14.0,
        frequency_hz: 18.0,
        rotation_deg: 2.0,
        start: Time::from_secs_f64(0.5),
        duration: Time::from_secs_f64(1.0),
        decay: true,
        seed: 77,
    };
    let mut cpu = src.clone();
    shake.apply(&mut cpu, &dummy_ctx(0.75)).unwrap();

    let p = 0.25f32;
    let env = (1.0 - p).powi(2);
    let affine = Affine2D::camera_shake(w, h, 14.0, 18.0, 2.0, 0.25, env, 77);

    let g_src = ctx.upload(&src).unwrap();
    let g_dst = ctx.image(w, h, GpuFormat::Rgba8).unwrap();
    transform(&ctx, &g_src, &g_dst, &affine, Sampler::Bilinear).unwrap();
    let gpu = ctx.download(&g_dst).unwrap();

    let diff = compare(&cpu, &gpu).unwrap();
    eprintln!(
        "[transform/camera_shake 541x959] max_diff={}, mean_abs={:.4}, psnr={:.2} dB",
        diff.max_diff, diff.mean_abs, diff.psnr_db
    );
    // CPU CameraShake dùng cộng dồn nguyên Q16 theo hàng (trôi ~0.004 px ở mép cạnh sắc tương phản 220) + SWAR 8-bit,
    // GPU dùng f32 chuẩn nên PSNR > 60 dB, max_diff <= 3 ở cạnh sắc.
    assert!(
        diff.within(3) && diff.psnr_db >= 55.0,
        "CameraShake GPU vượt dung sai: {diff:?}"
    );
}

#[test]
fn kernel1_transform_cover_lanczos3_matches_cpu() {
    let Some(ctx) = try_ctx() else {
        return;
    };
    // Ảnh nguồn 1280x720 -> đích 539x957 (tỉ lệ lẻ + downscale/upscale)
    let src = make_rich_frame(1280, 720, false);
    let (dw, dh) = (539u32, 957u32);

    let cropped = CropRatio::new(dw, dh, CropFocus::Point(0.35, 0.5))
        .unwrap()
        .apply(&src, &dummy_ctx(0.0))
        .unwrap();
    let cpu = ResizeLanczos::new(dw, dh).unwrap().resize(&cropped).unwrap();

    let params = TransformParams::cover(1280, 720, dw, dh, 0.35, 0.5, Sampler::Lanczos3);
    let g_src = ctx.upload(&src).unwrap();
    let g_dst = ctx.image(dw, dh, GpuFormat::Rgba8).unwrap();
    transform_ex(&ctx, &g_src, &g_dst, None, &params).unwrap();
    let gpu = ctx.download(&g_dst).unwrap();

    let diff = compare(&cpu, &gpu).unwrap();
    eprintln!(
        "[transform/cover_lanczos3 1280x720->539x957] max_diff={}, mean_abs={:.4}, psnr={:.2} dB",
        diff.max_diff, diff.mean_abs, diff.psnr_db
    );
    // Hợp đồng: Lanczos PSNR >= 45 dB, lệch tối đa <= 6/255
    assert!(
        diff.within(6) && diff.psnr_db >= 45.0,
        "Cover Lanczos3 GPU vượt dung sai: {diff:?}"
    );
}

#[test]
fn kernel1_transform_contain_solid_matches_cpu() {
    let Some(ctx) = try_ctx() else {
        return;
    };
    let src = make_rich_frame(640, 360, true);
    let (dw, dh) = (360u32, 640u32);
    let bg_color = Rgba::new(20, 30, 50, 255);

    let cpu = FitCanvas::new(dw, dh, BackgroundMode::Solid(bg_color))
        .unwrap()
        .apply(&src, &dummy_ctx(0.0))
        .unwrap();

    let params = TransformParams::contain(640, 360, dw, dh, BorderMode::Solid(bg_color), Sampler::Lanczos3);
    let g_src = ctx.upload(&src).unwrap();
    let g_dst = ctx.image(dw, dh, GpuFormat::Rgba8).unwrap();
    transform_ex(&ctx, &g_src, &g_dst, None, &params).unwrap();
    let gpu = ctx.download(&g_dst).unwrap();

    let diff = compare(&cpu, &gpu).unwrap();
    eprintln!(
        "[transform/contain_solid 640x360->360x640] max_diff={}, mean_abs={:.4}, psnr={:.2} dB",
        diff.max_diff, diff.mean_abs, diff.psnr_db
    );
    assert!(
        diff.within(6) && diff.psnr_db >= 45.0,
        "Contain Solid GPU vượt dung sai: {diff:?}"
    );
}

#[test]
fn kernel2_blend_all_transitions_match_cpu_odd_size() {
    let Some(ctx) = try_ctx() else {
        return;
    };
    let (w, h) = (539u32, 957u32);
    let a = make_rich_frame(w, h, false);
    // Tạo khung B khác hẳn màu/họa tiết
    let mut b = Frame::new(w, h).unwrap();
    for y in 0..h {
        for x in 0..w {
            b.set_pixel(
                x,
                y,
                Rgba::new(
                    (255 - (x * 255 / w)) as u8,
                    ((x * 3 + y * 5) & 0xFF) as u8,
                    (y * 255 / h) as u8,
                    255,
                ),
            );
        }
    }

    let g_a = ctx.upload(&a).unwrap();
    let g_b = ctx.upload(&b).unwrap();
    let g_dst = ctx.image(w, h, GpuFormat::Rgba8).unwrap();

    // 1. CrossFade
    let t = 0.37f32;
    let k = Easing::EaseInOut.eval(t);
    let cpu_fade = CrossFade { easing: Easing::EaseInOut }.blend(&a, &b, t).unwrap();
    blend(&ctx, &g_a, &g_b, &g_dst, TransitionKind::Fade, k).unwrap();
    let d = compare(&cpu_fade, &ctx.download(&g_dst).unwrap()).unwrap();
    eprintln!("[blend/fade] max_diff={}, psnr={:.2} dB", d.max_diff, d.psnr_db);
    assert!(d.within(1), "Fade lệch > 1: {d:?}");

    // 2. Slide Left/Right/Up/Down
    for (dir, gkind, name) in [
        (SlideDirection::Left, TransitionKind::SlideLeft, "slide_left"),
        (SlideDirection::Right, TransitionKind::SlideRight, "slide_right"),
        (SlideDirection::Up, TransitionKind::SlideUp, "slide_up"),
        (SlideDirection::Down, TransitionKind::SlideDown, "slide_down"),
    ] {
        let cpu = SlideTransition { direction: dir, easing: Easing::EaseInOut }
            .blend(&a, &b, 0.43)
            .unwrap();
        let kk = Easing::EaseInOut.eval(0.43);
        blend(&ctx, &g_a, &g_b, &g_dst, gkind, kk).unwrap();
        let d = compare(&cpu, &ctx.download(&g_dst).unwrap()).unwrap();
        eprintln!("[blend/{name}] max_diff={}, psnr={:.2} dB", d.max_diff, d.psnr_db);
        assert!(d.is_identical(), "{name} phải khớp bit-exact: {d:?}");
    }

    // 3. ZoomIn & ZoomOut
    for (dir, gkind, name) in [
        (ZoomDirection::In, TransitionKind::ZoomIn { max_zoom: 1.8 }, "zoom_in"),
        (ZoomDirection::Out, TransitionKind::ZoomOut { max_zoom: 1.8 }, "zoom_out"),
    ] {
        let cpu = ZoomTransition::new(dir, 1.8).unwrap().blend(&a, &b, 0.45).unwrap();
        let kk = Easing::EaseInOut.eval(0.45);
        blend(&ctx, &g_a, &g_b, &g_dst, gkind, kk).unwrap();
        let d = compare(&cpu, &ctx.download(&g_dst).unwrap()).unwrap();
        eprintln!("[blend/{name}] max_diff={}, mean={:.4}, psnr={:.2} dB", d.max_diff, d.mean_abs, d.psnr_db);
        assert!(d.within(2) && d.psnr_db >= 55.0, "{name} vượt dung sai: {d:?}");
    }

    // 4. Glitch (tất định hoàn toàn với seed=99)
    let cpu_glitch = GlitchTransition::new(0.85, 24, 99).unwrap().blend(&a, &b, 0.48).unwrap();
    blend(
        &ctx,
        &g_a,
        &g_b,
        &g_dst,
        TransitionKind::Glitch { intensity: 0.85, slices: 24, seed: 99 },
        0.48,
    )
    .unwrap();
    let d = compare(&cpu_glitch, &ctx.download(&g_dst).unwrap()).unwrap();
    eprintln!("[blend/glitch] max_diff={}, psnr={:.2} dB", d.max_diff, d.psnr_db);
    assert!(d.is_identical(), "Glitch phải khớp bit-exact với CPU: {d:?}");
}

#[test]
fn kernel3_color_point_fused_matches_cpu_odd_size() {
    let Some(ctx) = try_ctx() else {
        return;
    };
    let (w, h) = (539u32, 957u32);
    let src = make_rich_frame(w, h, true);

    // Chạy tuần tự 3 bộ lọc CPU: ColorAdjust + Vignette + FadeToColor
    let adj = ColorAdjust {
        brightness: 0.04,
        contrast: 0.22,
        saturation: 1.25,
        gamma: 0.94,
        temperature: 0.18,
    };
    let vig = Vignette {
        strength: 0.65,
        softness: 0.55,
        color: Rgba::new(10, 5, 20, 255),
    };
    let fade = FadeToColor {
        color: Rgba::new(20, 10, 5, 255),
        start: Time::ZERO,
        duration: Time::from_secs_f64(1.0),
        fade_in: false,
        easing: Easing::Linear,
    };
    let mut cpu = src.clone();
    let c = dummy_ctx(0.35);
    adj.apply(&mut cpu, &c).unwrap();
    vig.apply(&mut cpu, &c).unwrap();
    fade.apply(&mut cpu, &c).unwrap();

    // Chạy gộp 1 lượt trên GPU
    let params = PointParams {
        brightness: adj.brightness,
        contrast: adj.contrast,
        saturation: adj.saturation,
        gamma: adj.gamma,
        temperature: adj.temperature,
        vignette_strength: vig.strength,
        vignette_softness: vig.softness,
        vignette_color: vig.color,
        fade_weight: 0.35,
        fade_color: fade.color,
    };
    let g_io = ctx.upload(&src).unwrap();
    color_point(&ctx, &g_io, &params).unwrap();
    let gpu = ctx.download(&g_io).unwrap();

    let d = compare(&cpu, &gpu).unwrap();
    eprintln!(
        "[color_point fused 539x957] max_diff={}, mean_abs={:.4}, psnr={:.2} dB",
        d.max_diff, d.mean_abs, d.psnr_db
    );
    // Hợp đồng: kernel điểm ảnh ≤ 2/255 (gộp 3 lượt f32 tránh làm tròn 8-bit 3 lần của CPU)
    assert!(d.within(2) && d.psnr_db >= 55.0, "color_point vượt dung sai: {d:?}");

    // Kiểm tra thêm preset `noir`
    let noir_p = PointParams::from_preset_name("noir").unwrap();
    let mut cpu_noir = src.clone();
    ColorAdjust {
        brightness: noir_p.brightness,
        contrast: noir_p.contrast,
        saturation: noir_p.saturation,
        gamma: noir_p.gamma,
        temperature: noir_p.temperature,
    }
    .apply(&mut cpu_noir, &c)
    .unwrap();
    let g_noir = ctx.upload(&src).unwrap();
    color_point(&ctx, &g_noir, &noir_p).unwrap();
    let d_noir = compare(&cpu_noir, &ctx.download(&g_noir).unwrap()).unwrap();
    eprintln!(
        "[color_point noir] max_diff={}, psnr={:.2} dB",
        d_noir.max_diff, d_noir.psnr_db
    );
    assert!(d_noir.within(1), "noir lệch > 1: {d_noir:?}");
}

#[test]
fn kernel4_overlay_straight_alpha_and_clipping_matches_cpu() {
    let Some(ctx) = try_ctx() else {
        return;
    };
    let (w, h) = (539u32, 957u32);
    let base = make_rich_frame(w, h, true);
    let layer = make_rich_frame(213, 127, true);

    // Kiểm 3 vị trí: giữa khung, lệch âm góc trên-trái, tràn góc dưới-phải
    for &(ox, oy, label) in &[
        (120i32, 400i32, "inside"),
        (-40, -30, "top_left_clip"),
        (450, 900, "bottom_right_clip"),
    ] {
        let mut cpu = base.clone();
        alpha_composite_over(&mut cpu, &layer, ox, oy);

        let g_dst = ctx.upload(&base).unwrap();
        let g_layer = ctx.upload(&layer).unwrap();
        overlay(&ctx, &g_dst, &g_layer, ox, oy).unwrap();
        let gpu = ctx.download(&g_dst).unwrap();

        let d = compare(&cpu, &gpu).unwrap();
        eprintln!(
            "[overlay/{label} ({ox},{oy})] max_diff={}, mean_abs={:.5}, psnr={:.2} dB",
            d.max_diff, d.mean_abs, d.psnr_db
        );
        assert!(d.within(1), "overlay {label} lệch > 1: {d:?}");
    }
}

/// Tham chiếu Gaussian tách 2 lượt chuẩn trên CPU (để kiểm chứng không có lỗi halo/tile trong `groupshared`).
fn cpu_exact_gaussian(src: &Frame, sigma: f32) -> Frame {
    let w = src.width() as usize;
    let h = src.height() as usize;
    let r = (sigma * 3.0).ceil() as isize;
    let inv_2s2 = 1.0 / (2.0 * sigma * sigma);
    let mut weights = vec![0.0f32; (r as usize) + 1];
    weights[0] = 1.0;
    let mut sum = 1.0f32;
    for (d, slot) in weights.iter_mut().enumerate().skip(1) {
        let df = d as f32;
        let wt = (-df * df * inv_2s2).exp();
        *slot = wt;
        sum += 2.0 * wt;
    }
    for wt in &mut weights {
        *wt /= sum;
    }

    let mut tmp = vec![0u8; w * h * 4];
    let sdata = src.data();
    let stride = src.stride();
    for y in 0..h {
        let srow = &sdata[y * stride..(y + 1) * stride];
        let drow = &mut tmp[y * stride..(y + 1) * stride];
        for x in 0..w {
            let mut acc = [0.0f32; 4];
            let xi = x as isize;
            for d in -r..=r {
                let sx = (xi + d).clamp(0, (w - 1) as isize) as usize * 4;
                let wt = weights[d.unsigned_abs()];
                for c in 0..4 {
                    acc[c] += srow[sx + c] as f32 * wt;
                }
            }
            for c in 0..4 {
                drow[x * 4 + c] = acc[c].round().clamp(0.0, 255.0) as u8;
            }
        }
    }

    let mut out = Frame::new(src.width(), src.height()).unwrap();
    let odata = out.data_mut();
    for y in 0..h {
        let yi = y as isize;
        for x in 0..w {
            let mut acc = [0.0f32; 4];
            for d in -r..=r {
                let sy = (yi + d).clamp(0, (h - 1) as isize) as usize;
                let idx = sy * stride + x * 4;
                let wt = weights[d.unsigned_abs()];
                for c in 0..4 {
                    acc[c] += tmp[idx + c] as f32 * wt;
                }
            }
            let oidx = y * stride + x * 4;
            for c in 0..4 {
                odata[oidx + c] = acc[c].round().clamp(0.0, 255.0) as u8;
            }
        }
    }
    out
}

#[test]
fn kernel5_blur_small_and_large_sigma_matches_cpu_odd_size() {
    let Some(ctx) = try_ctx() else {
        return;
    };
    let (w, h) = (539u32, 957u32);
    let src = make_rich_frame(w, h, false);
    let g_src = ctx.upload(&src).unwrap();
    let g_tmp = ctx.image(w, h, GpuFormat::Rgba8).unwrap();
    let g_dst = ctx.image(w, h, GpuFormat::Rgba8).unwrap();

    // 1. Kiểm chứng groupshared blur khớp TUYỆT ĐỐI (<= 1 LSB) với Gaussian tách 2 lượt chuẩn trên CPU
    blur(&ctx, &g_src, &g_dst, &g_tmp, 4.0).unwrap();
    let gpu_s4 = ctx.download(&g_dst).unwrap();
    let exact_s4 = cpu_exact_gaussian(&src, 4.0);
    let d_exact = compare(&exact_s4, &gpu_s4).unwrap();
    eprintln!(
        "[blur/exact_gaussian sigma=4 539x957] max_diff={}, mean_abs={:.5}, psnr={:.2} dB",
        d_exact.max_diff, d_exact.mean_abs, d_exact.psnr_db
    );
    assert!(
        d_exact.within(1),
        "groupshared blur lệch Gaussian chuẩn > 1: {d_exact:?}"
    );

    // 2. Đối chiếu với nz_image::GaussianBlur (xấp xỉ 3-box blur) ở cả sigma nhỏ (direct) và sigma lớn (mip)
    for &(sigma, label) in &[(4.0f32, "direct_sigma4"), (18.0f32, "mip_sigma18")] {
        let mut cpu = src.clone();
        GaussianBlur::new(sigma)
            .unwrap()
            .apply(&mut cpu, &dummy_ctx(0.0))
            .unwrap();

        blur(&ctx, &g_src, &g_dst, &g_tmp, sigma).unwrap();
        let gpu = ctx.download(&g_dst).unwrap();

        let d = compare(&cpu, &gpu).unwrap();
        // Tính lệch nội vùng (trừ viền 3*sigma nơi 3-lượt box blur làm loãng biên kẹp khác Gaussian 1-lượt)
        let pad = (sigma * 3.0).ceil() as u32;
        let mut interior_max = 0u8;
        for y in pad..(h - pad) {
            for x in pad..(w - pad) {
                let pc = cpu.pixel(x, y).unwrap();
                let pg = gpu.pixel(x, y).unwrap();
                let md = pc
                    .r
                    .abs_diff(pg.r)
                    .max(pc.g.abs_diff(pg.g))
                    .max(pc.b.abs_diff(pg.b));
                interior_max = interior_max.max(md);
            }
        }
        eprintln!(
            "[blur/vs_3box_{label} 539x957] full(psnr={:.2} dB, mean={:.4}, max={}), interior_max={}",
            d.psnr_db, d.mean_abs, d.max_diff, interior_max
        );
        assert!(
            d.psnr_db >= 45.0 && interior_max <= 6,
            "blur {label} vượt dung sai (PSNR >= 45 dB, nội vùng <= 6): {d:?}, interior_max={interior_max}"
        );
    }
}

#[test]
fn kernel6_nv12_roundtrip_and_color_spaces_match_cpu() {
    let Some(ctx) = try_ctx() else {
        return;
    };
    let (w, h) = (540u32, 958u32); // kích thước chẵn
    let src = make_rich_frame(w, h, false);

    // 1. RGBA -> NV12 BT.709 limited
    let cpu_nv12 = rgba_to_nv12_bt709(&src).unwrap();
    let g_rgba = ctx.upload(&src).unwrap();
    let g_nv12 = ctx.image(w, h, GpuFormat::Nv12).unwrap();
    rgba_to_nv12(&ctx, &g_rgba, &g_nv12).unwrap();
    let gpu_nv12 = download_nv12(&ctx, &g_nv12).unwrap();

    assert_eq!(cpu_nv12.len(), gpu_nv12.len());
    let mut max_d = 0u8;
    let mut sum_d = 0u64;
    for (&a, &b) in cpu_nv12.iter().zip(gpu_nv12.iter()) {
        let d = a.abs_diff(b);
        if d > max_d {
            max_d = d;
        }
        sum_d += d as u64;
    }
    let mean_d = sum_d as f64 / cpu_nv12.len() as f64;
    eprintln!("[nv12/rgba_to_nv12 540x958] max_diff={max_d}, mean_abs={mean_d:.5}");
    assert!(max_d <= 1, "rgba_to_nv12 lệch > 1: max={max_d}");

    // 2. NV12 -> RGBA cho cả 4 không gian màu (BT.709/BT.601 x Limited/Full)
    let g_in_nv12 = upload_nv12(&ctx, w, h, &cpu_nv12).unwrap();
    let g_out_rgba = ctx.image(w, h, GpuFormat::Rgba8).unwrap();
    let (yp, uvp) = cpu_nv12.split_at((w * h) as usize);

    for (cs, mat, rng, name) in [
        (YuvColorSpace::Bt709Limited, ColorMatrix::Bt709, NominalRange::Limited, "bt709_limited"),
        (YuvColorSpace::Bt601Limited, ColorMatrix::Bt601, NominalRange::Limited, "bt601_limited"),
        (YuvColorSpace::Bt709Full, ColorMatrix::Bt709, NominalRange::Full, "bt709_full"),
        (YuvColorSpace::Bt601Full, ColorMatrix::Bt601, NominalRange::Full, "bt601_full"),
    ] {
        let cpu_back = cpu_nv12_to_rgba(yp, uvp, w as usize, w as usize, w, h, mat, rng).unwrap();
        nv12_to_rgba_with(&ctx, &g_in_nv12, &g_out_rgba, cs).unwrap();
        let gpu_back = ctx.download(&g_out_rgba).unwrap();

        let d = compare(&cpu_back, &gpu_back).unwrap();
        eprintln!(
            "[nv12/nv12_to_rgba {name}] max_diff={}, mean_abs={:.5}, psnr={:.2} dB",
            d.max_diff, d.mean_abs, d.psnr_db
        );
        assert!(d.within(1), "nv12_to_rgba {name} lệch > 1: {d:?}");
    }
}
