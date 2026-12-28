//! Đo hiệu năng nền tảng `nz_gpu_d3d11`: upload, download, copy.hlsl (GPU timestamp + wall) ở 1080x1920 và 3840x2160.

use std::time::Instant;

use nz_core::Frame;
use nz_gpu_d3d11::{shader_compile_mode, GpuContext, GpuFormat, GpuOptions};

fn make_frame(w: u32, h: u32) -> Frame {
    let mut f = Frame::new(w, h).unwrap();
    let stride = f.stride();
    let data = f.data_mut();
    for y in 0..h as usize {
        let row = &mut data[y * stride..(y + 1) * stride];
        for x in 0..w as usize {
            let off = x * 4;
            row[off] = ((x * 3 + y) & 0xFF) as u8;
            row[off + 1] = ((x ^ y) & 0xFF) as u8;
            row[off + 2] = ((y * 5) & 0xFF) as u8;
            row[off + 3] = 255;
        }
    }
    f
}

fn main() {
    let ctx = GpuContext::new(GpuOptions::default()).expect("khởi tạo GpuContext thất bại");
    let info = ctx.info();
    println!(
        "Adapter #{}: {} ({}, {} MB VRAM, FL {}, LUID {}, nv12_uav={}, nv12_vp={})",
        info.index,
        info.name,
        info.vendor_name,
        info.dedicated_vram_mb,
        info.feature_level,
        info.luid_hex,
        info.nv12_uav_supported,
        info.nv12_vp_supported
    );
    println!("Shader mode: {}", shader_compile_mode());

    for &(w, h) in &[(1080u32, 1920u32), (3840, 2160)] {
        let frame = make_frame(w, h);

        // Warmup
        for _ in 0..10 {
            let g = ctx.upload(&frame).unwrap();
            let _ = ctx.download(&g).unwrap();
        }

        let iters = 30;
        let t_up = Instant::now();
        let mut last_gpu = None;
        for _ in 0..iters {
            let g = ctx.upload(&frame).unwrap();
            ctx.wait_idle().unwrap();
            last_gpu = Some(g);
        }
        let up_ms = (t_up.elapsed().as_secs_f64() * 1000.0) / iters as f64;

        let src_gpu = last_gpu.unwrap();
        let dst_gpu = ctx.image(w, h, GpuFormat::Rgba8).unwrap();

        let t_dn = Instant::now();
        for _ in 0..iters {
            let _ = ctx.download(&src_gpu).unwrap();
        }
        let dn_ms = (t_dn.elapsed().as_secs_f64() * 1000.0) / iters as f64;

        // Warmup copy shader
        for _ in 0..20 {
            ctx.copy(&src_gpu, &dst_gpu).unwrap();
        }
        let copy_iters = 60;
        let copy_gpu_ms = ctx
            .measure_gpu_ms(|c| {
                for _ in 0..copy_iters {
                    c.copy(&src_gpu, &dst_gpu)?;
                }
                Ok(())
            })
            .unwrap()
            / copy_iters as f64;

        let stats = ctx.pool_stats();
        println!(
            "{w}x{h}: upload={up_ms:.3} ms | download={dn_ms:.3} ms | copy.hlsl GPU={copy_gpu_ms:.4} ms | pool(created={}, reused={}, cached={})",
            stats.created, stats.reused, stats.cached_count
        );
    }
}
