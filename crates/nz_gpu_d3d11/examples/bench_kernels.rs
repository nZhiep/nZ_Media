//! Đo thời gian GPU (timestamp query) vs CPU cho các kernel của `nz_gpu_d3d11` ở 1080x1920 và 3840x2160.

use std::time::Instant;

use nz_core::{Ctx, Filter, Frame, Rational, Time};
use nz_effects::{CameraShake, CrossFade, Easing, GlitchTransition, KenBurns, Transition, ZoomDirection, ZoomTransition};
use nz_gpu_d3d11::{
    blend, blur, color_point, color_point_to, nv12_to_rgba, overlay, rgba_to_nv12, transform,
    transform_ex, Affine2D, GpuContext, GpuFormat, GpuOptions, PointParams, Sampler,
    TransformParams, TransitionKind,
};
use nz_image::{alpha_composite_over, ColorAdjust, GaussianBlur, ResizeLanczos, Vignette};
use nz_videoio_mf::{nv12_to_rgba as cpu_nv12_to_rgba, rgba_to_nv12_bt709, ColorMatrix, NominalRange};

fn make_frame(w: u32, h: u32) -> Frame {
    let mut f = Frame::new(w, h).unwrap();
    let stride = f.stride();
    let data = f.data_mut();
    for y in 0..h as usize {
        let row = &mut data[y * stride..(y + 1) * stride];
        for x in 0..w as usize {
            let off = x * 4;
            row[off] = ((x * 5 + y * 3) & 0xFF) as u8;
            row[off + 1] = ((x ^ y) & 0xFF) as u8;
            row[off + 2] = ((y * 7) & 0xFF) as u8;
            row[off + 3] = 255;
        }
    }
    f
}

fn main() {
    let ctx = GpuContext::new(GpuOptions::default()).expect("khởi tạo GPU thất bại");
    println!("Adapter: {} (FL {})", ctx.info().name, ctx.info().feature_level);

    let dummy_ctx = Ctx {
        time: Time::from_secs_f64(0.5),
        frame_index: 15,
        fps: Rational::new(30, 1).unwrap(),
    };

    for &(w, h) in &[(1080u32, 1920u32), (3840, 2160)] {
        println!("\n=== {w}x{h} ===");
        let frame = make_frame(w, h);
        let g_src = ctx.upload(&frame).unwrap();
        let g_dst = ctx.image(w, h, GpuFormat::Rgba8).unwrap();

        // 1. Ken Burns (Bilinear)
        let kb = KenBurns::zoom_in(Time::ZERO, Time::from_secs_f64(2.0), 1.3).unwrap();
        let mut cpu_kb = frame.clone();
        let t_cpu = Instant::now();
        let cpu_iters = 10;
        for _ in 0..cpu_iters {
            kb.apply(&mut cpu_kb, &dummy_ctx).unwrap();
        }
        let cpu_kb_ms = t_cpu.elapsed().as_secs_f64() * 1000.0 / cpu_iters as f64;

        let aff_kb = Affine2D::ken_burns(w, h, 1.15, 0.5, 0.5);
        for _ in 0..10 {
            transform(&ctx, &g_src, &g_dst, &aff_kb, Sampler::Bilinear).unwrap();
        }
        let gpu_iters = 60;
        let gpu_kb_ms = ctx
            .measure_gpu_ms(|c| {
                for _ in 0..gpu_iters {
                    transform(c, &g_src, &g_dst, &aff_kb, Sampler::Bilinear)?;
                }
                Ok(())
            })
            .unwrap()
            / gpu_iters as f64;
        println!(
            "  transform/Bilinear (KenBurns): GPU={gpu_kb_ms:.4} ms | CPU={cpu_kb_ms:.2} ms | {:.1}x",
            cpu_kb_ms / gpu_kb_ms.max(1e-6)
        );

        // 2. CameraShake (Bilinear + rotation)
        let shake = CameraShake::impact(Time::ZERO, Time::from_secs_f64(2.0), 14.0).unwrap();
        let mut cpu_sh = frame.clone();
        let t_cpu = Instant::now();
        for _ in 0..cpu_iters {
            shake.apply(&mut cpu_sh, &dummy_ctx).unwrap();
        }
        let cpu_sh_ms = t_cpu.elapsed().as_secs_f64() * 1000.0 / cpu_iters as f64;

        let aff_sh = Affine2D::camera_shake(w, h, 14.0, 18.0, 1.2, 0.5, 0.5625, 42);
        let gpu_sh_ms = ctx
            .measure_gpu_ms(|c| {
                for _ in 0..gpu_iters {
                    transform(c, &g_src, &g_dst, &aff_sh, Sampler::Bilinear)?;
                }
                Ok(())
            })
            .unwrap()
            / gpu_iters as f64;
        println!(
            "  transform/Bilinear (CameraShake): GPU={gpu_sh_ms:.4} ms | CPU={cpu_sh_ms:.2} ms | {:.1}x",
            cpu_sh_ms / gpu_sh_ms.max(1e-6)
        );

        // 3. Cover + Lanczos3 (1920x1080 -> w x h)
        let src_1080 = make_frame(1920, 1080);
        let g_src_1080 = ctx.upload(&src_1080).unwrap();
        let t_cpu = Instant::now();
        let lanczos_iters = 5;
        let rl = ResizeLanczos::new(w, h).unwrap();
        for _ in 0..lanczos_iters {
            let _ = rl.resize(&src_1080).unwrap();
        }
        let cpu_lz_ms = t_cpu.elapsed().as_secs_f64() * 1000.0 / lanczos_iters as f64;

        let params_lz = TransformParams::cover(1920, 1080, w, h, 0.5, 0.5, Sampler::Lanczos3);
        for _ in 0..10 {
            transform_ex(&ctx, &g_src_1080, &g_dst, None, &params_lz).unwrap();
        }
        let gpu_lz_ms = ctx
            .measure_gpu_ms(|c| {
                for _ in 0..gpu_iters {
                    transform_ex(c, &g_src_1080, &g_dst, None, &params_lz)?;
                }
                Ok(())
            })
            .unwrap()
            / gpu_iters as f64;
        println!(
            "  transform/Lanczos3 (1920x1080->{w}x{h}): GPU={gpu_lz_ms:.4} ms | CPU={cpu_lz_ms:.2} ms | {:.1}x",
            cpu_lz_ms / gpu_lz_ms.max(1e-6)
        );

        // 4. Blend (Fade, ZoomIn, Glitch)
        let frame_b = make_frame(w, h);
        let g_b = ctx.upload(&frame_b).unwrap();
        for (label, gkind, cpu_ms) in [
            (
                "blend/Fade",
                TransitionKind::Fade,
                {
                    let tr = CrossFade { easing: Easing::Linear };
                    let t0 = Instant::now();
                    for _ in 0..cpu_iters {
                        let _ = tr.blend(&frame, &frame_b, 0.5).unwrap();
                    }
                    t0.elapsed().as_secs_f64() * 1000.0 / cpu_iters as f64
                },
            ),
            (
                "blend/ZoomIn",
                TransitionKind::ZoomIn { max_zoom: 1.8 },
                {
                    let tr = ZoomTransition::new(ZoomDirection::In, 1.8).unwrap();
                    let t0 = Instant::now();
                    for _ in 0..cpu_iters {
                        let _ = tr.blend(&frame, &frame_b, 0.5).unwrap();
                    }
                    t0.elapsed().as_secs_f64() * 1000.0 / cpu_iters as f64
                },
            ),
            (
                "blend/Glitch",
                TransitionKind::Glitch { intensity: 0.85, slices: 24, seed: 42 },
                {
                    let tr = GlitchTransition::new(0.85, 24, 42).unwrap();
                    let t0 = Instant::now();
                    for _ in 0..cpu_iters {
                        let _ = tr.blend(&frame, &frame_b, 0.5).unwrap();
                    }
                    t0.elapsed().as_secs_f64() * 1000.0 / cpu_iters as f64
                },
            ),
        ] {
            for _ in 0..10 {
                blend(&ctx, &g_src, &g_b, &g_dst, gkind, 0.5).unwrap();
            }
            let gpu_ms = ctx
                .measure_gpu_ms(|c| {
                    for _ in 0..gpu_iters {
                        blend(c, &g_src, &g_b, &g_dst, gkind, 0.5)?;
                    }
                    Ok(())
                })
                .unwrap()
                / gpu_iters as f64;
            println!(
                "  {label}: GPU={gpu_ms:.4} ms | CPU={cpu_ms:.2} ms | {:.1}x",
                cpu_ms / gpu_ms.max(1e-6)
            );
        }

        // 5. ColorPoint (gộp ColorAdjust + Vignette + Fade)
        let adj = ColorAdjust {
            brightness: 0.03,
            contrast: 0.18,
            saturation: 1.25,
            gamma: 0.95,
            temperature: 0.15,
        };
        let vig = Vignette::new(0.6, 0.5).unwrap();
        let mut cpu_cp = frame.clone();
        let t_cpu = Instant::now();
        for _ in 0..cpu_iters {
            adj.apply(&mut cpu_cp, &dummy_ctx).unwrap();
            vig.apply(&mut cpu_cp, &dummy_ctx).unwrap();
        }
        let cpu_cp_ms = t_cpu.elapsed().as_secs_f64() * 1000.0 / cpu_iters as f64;

        let p = PointParams {
            brightness: adj.brightness,
            contrast: adj.contrast,
            saturation: adj.saturation,
            gamma: adj.gamma,
            temperature: adj.temperature,
            vignette_strength: vig.strength,
            vignette_softness: vig.softness,
            fade_weight: 0.1,
            ..Default::default()
        };
        for _ in 0..10 {
            color_point_to(&ctx, &g_src, &g_dst, &p).unwrap();
        }
        let gpu_cp_to_ms = ctx
            .measure_gpu_ms(|c| {
                for _ in 0..gpu_iters {
                    color_point_to(c, &g_src, &g_dst, &p)?;
                }
                Ok(())
            })
            .unwrap()
            / gpu_iters as f64;
        let gpu_cp_io_ms = ctx
            .measure_gpu_ms(|c| {
                for _ in 0..gpu_iters {
                    color_point(c, &g_dst, &p)?;
                }
                Ok(())
            })
            .unwrap()
            / gpu_iters as f64;
        println!(
            "  color_point (Color+Vignette+Fade): GPU(ping-pong)={gpu_cp_to_ms:.4} ms, GPU(in-place)={gpu_cp_io_ms:.4} ms | CPU={cpu_cp_ms:.2} ms | {:.1}x",
            cpu_cp_ms / gpu_cp_to_ms.max(1e-6)
        );

        // 6. Overlay (hộp phụ đề điển hình 800x160 lên khung 1080p/4K)
        let cap_w = (w * 3 / 4).min(1600);
        let cap_h = (h / 8).max(120);
        let cap_frame = make_frame(cap_w, cap_h);
        let g_cap = ctx.upload(&cap_frame).unwrap();
        let mut cpu_ov = frame.clone();
        let t_cpu = Instant::now();
        for _ in 0..cpu_iters {
            alpha_composite_over(&mut cpu_ov, &cap_frame, 100, (h - cap_h - 80) as i32);
        }
        let cpu_ov_ms = t_cpu.elapsed().as_secs_f64() * 1000.0 / cpu_iters as f64;
        for _ in 0..10 {
            overlay(&ctx, &g_dst, &g_cap, 100, (h - cap_h - 80) as i32).unwrap();
        }
        let gpu_ov_ms = ctx
            .measure_gpu_ms(|c| {
                for _ in 0..gpu_iters {
                    overlay(c, &g_dst, &g_cap, 100, (h - cap_h - 80) as i32)?;
                }
                Ok(())
            })
            .unwrap()
            / gpu_iters as f64;
        println!(
            "  overlay ({cap_w}x{cap_h} caption): GPU={gpu_ov_ms:.4} ms | CPU={cpu_ov_ms:.2} ms | {:.1}x",
            cpu_ov_ms / gpu_ov_ms.max(1e-6)
        );

        // 7. Blur (sigma=5 direct và sigma=18 mip)
        let g_tmp = ctx.image(w, h, GpuFormat::Rgba8).unwrap();
        for &(sigma, label) in &[(5.0f32, "blur/sigma5(direct)"), (18.0f32, "blur/sigma18(mip)")] {
            let mut cpu_bl = frame.clone();
            let bl = GaussianBlur::new(sigma).unwrap();
            let t_cpu = Instant::now();
            let bl_cpu_iters = 5;
            for _ in 0..bl_cpu_iters {
                bl.apply(&mut cpu_bl, &dummy_ctx).unwrap();
            }
            let cpu_bl_ms = t_cpu.elapsed().as_secs_f64() * 1000.0 / bl_cpu_iters as f64;

            for _ in 0..10 {
                blur(&ctx, &g_src, &g_dst, &g_tmp, sigma).unwrap();
            }
            let gpu_bl_ms = ctx
                .measure_gpu_ms(|c| {
                    for _ in 0..gpu_iters {
                        blur(c, &g_src, &g_dst, &g_tmp, sigma)?;
                    }
                    Ok(())
                })
                .unwrap()
                / gpu_iters as f64;
            println!(
                "  {label}: GPU={gpu_bl_ms:.4} ms | CPU={cpu_bl_ms:.2} ms | {:.1}x",
                cpu_bl_ms / gpu_bl_ms.max(1e-6)
            );
        }

        // 8. NV12 <-> RGBA
        let g_nv12 = ctx.image(w, h, GpuFormat::Nv12).unwrap();
        let t_cpu = Instant::now();
        let mut cpu_nv12 = Vec::new();
        for _ in 0..cpu_iters {
            cpu_nv12 = rgba_to_nv12_bt709(&frame).unwrap();
        }
        let cpu_r2n_ms = t_cpu.elapsed().as_secs_f64() * 1000.0 / cpu_iters as f64;

        for _ in 0..10 {
            rgba_to_nv12(&ctx, &g_src, &g_nv12).unwrap();
        }
        let gpu_r2n_ms = ctx
            .measure_gpu_ms(|c| {
                for _ in 0..gpu_iters {
                    rgba_to_nv12(c, &g_src, &g_nv12)?;
                }
                Ok(())
            })
            .unwrap()
            / gpu_iters as f64;
        println!(
            "  rgba_to_nv12: GPU={gpu_r2n_ms:.4} ms | CPU={cpu_r2n_ms:.2} ms | {:.1}x",
            cpu_r2n_ms / gpu_r2n_ms.max(1e-6)
        );

        let (yp, uvp) = cpu_nv12.split_at((w * h) as usize);
        let t_cpu = Instant::now();
        for _ in 0..cpu_iters {
            let _ = cpu_nv12_to_rgba(
                yp,
                uvp,
                w as usize,
                w as usize,
                w,
                h,
                ColorMatrix::Bt709,
                NominalRange::Limited,
            )
            .unwrap();
        }
        let cpu_n2r_ms = t_cpu.elapsed().as_secs_f64() * 1000.0 / cpu_iters as f64;

        for _ in 0..10 {
            nv12_to_rgba(&ctx, &g_nv12, &g_dst).unwrap();
        }
        let gpu_n2r_ms = ctx
            .measure_gpu_ms(|c| {
                for _ in 0..gpu_iters {
                    nv12_to_rgba(c, &g_nv12, &g_dst)?;
                }
                Ok(())
            })
            .unwrap()
            / gpu_iters as f64;
        println!(
            "  nv12_to_rgba: GPU={gpu_n2r_ms:.4} ms | CPU={cpu_n2r_ms:.2} ms | {:.1}x",
            cpu_n2r_ms / gpu_n2r_ms.max(1e-6)
        );
    }
}
