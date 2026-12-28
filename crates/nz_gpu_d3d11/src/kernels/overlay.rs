//! Kernel 4: `overlay` — Dán lớp chữ/ảnh RGBA nhỏ tại `(x, y)` (straight alpha source-over, khớp `nz_image::alpha_composite_over`).

use crate::context::GpuContext;
use crate::error::{GpuError, GpuResult};
use crate::pool::GpuImage;
use crate::types::GpuFormat;

/// Dán `layer` (RGBA8) đè lên `dst` (RGBA8) tại tọa độ `(x, y)` theo quy ước straight alpha.
/// Tọa độ `(x, y)` có thể âm hoặc một phần nằm ngoài khung `dst` (tự cắt clip an toàn).
/// Chỉ xử lý đúng vùng giao nhau (tối ưu cho lớp phụ đề/karaoke nhỏ trên khung 4K).
pub fn overlay(
    ctx: &GpuContext,
    dst: &GpuImage,
    layer: &GpuImage,
    x: i32,
    y: i32,
) -> GpuResult<()> {
    overlay_opacity(ctx, dst, layer, x, y, 1.0)
}

/// Blend a whole straight-alpha layer with one opacity. Its texture stays immutable across fades.
pub fn overlay_opacity(
    ctx: &GpuContext,
    dst: &GpuImage,
    layer: &GpuImage,
    x: i32,
    y: i32,
    opacity: f32,
) -> GpuResult<()> {
    if !(0.0..=1.0).contains(&opacity) {
        return Err(GpuError::InvalidInput("opacity ngoài 0..1".into()));
    }
    if dst.format() != GpuFormat::Rgba8 || layer.format() != GpuFormat::Rgba8 {
        return Err(GpuError::InvalidInput(
            "overlay chỉ hỗ trợ GpuFormat::Rgba8".into(),
        ));
    }
    if dst.same_resource(layer) {
        return Err(GpuError::InvalidInput(
            "overlay không cho phép dst và layer trỏ tới cùng một GpuImage".into(),
        ));
    }

    let dw = dst.width() as i32;
    let dh = dst.height() as i32;
    let sw = layer.width() as i32;
    let sh = layer.height() as i32;

    let x0 = x.max(0);
    let y0 = y.max(0);
    let x1 = x.saturating_add(sw).min(dw);
    let y1 = y.saturating_add(sh).min(dh);
    if opacity == 0.0 || x0 >= x1 || y0 >= y1 {
        return Ok(());
    }

    #[cfg(windows)]
    {
        dispatch_overlay_windows(
            ctx,
            dst,
            layer,
            x0 as u32,
            y0 as u32,
            (x0 - x) as u32,
            (y0 - y) as u32,
            (x1 - x0) as u32,
            (y1 - y0) as u32,
            opacity,
        )
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, dst, layer, x0, y0, x1, y1);
        Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
    }
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy)]
struct OverlayCB {
    dst_x0: u32,
    dst_y0: u32,
    src_x0: u32,
    src_y0: u32,
    span_w: u32,
    span_h: u32,
    opacity: f32,
    pad1: u32,
}

#[cfg(windows)]
#[allow(clippy::too_many_arguments)]
fn dispatch_overlay_windows(
    ctx: &GpuContext,
    dst: &GpuImage,
    layer: &GpuImage,
    dst_x0: u32,
    dst_y0: u32,
    src_x0: u32,
    src_y0: u32,
    span_w: u32,
    span_h: u32,
    opacity: f32,
) -> GpuResult<()> {
    use windows::Win32::Graphics::Direct3D11::D3D11_BOX;

    ctx.check_device_status()?;

    let layer_srv = layer
        .srv()
        .ok_or_else(|| GpuError::InvalidInput("layer thiếu SRV".into()))?;
    let dst_uav = dst
        .uav()
        .ok_or_else(|| GpuError::InvalidInput("dst thiếu UAV".into()))?;

    // Chỉ sao chép đúng vùng cắt nhỏ (span_w x span_h) vào texture từ pool (tương thích 100% GPU DX11)
    let bg_patch = ctx.image(span_w, span_h, GpuFormat::Rgba8)?;
    let bg_srv = bg_patch
        .srv()
        .ok_or_else(|| GpuError::Backend("bg_patch thiếu SRV".into()))?;

    let src_box = D3D11_BOX {
        left: dst_x0,
        top: dst_y0,
        front: 0,
        right: dst_x0 + span_w,
        bottom: dst_y0 + span_h,
        back: 1,
    };

    let _cmd = ctx.lock_cmd()?;
    let cb = ctx.write_cbuffer(&OverlayCB {
        dst_x0,
        dst_y0,
        src_x0,
        src_y0,
        span_w,
        span_h,
        opacity,
        pad1: 0,
    })?;

    let d3d_ctx = ctx.device_context();
    let gx = span_w.div_ceil(16);
    let gy = span_h.div_ceil(16);

    unsafe {
        d3d_ctx.CopySubresourceRegion(
            bg_patch.texture(),
            0,
            0,
            0,
            0,
            dst.texture(),
            0,
            Some(&src_box),
        );
        d3d_ctx.CSSetShader(&ctx.shaders().overlay, None);
        d3d_ctx.CSSetConstantBuffers(0, Some(&[Some(cb)]));
        d3d_ctx.CSSetShaderResources(0, Some(&[Some(bg_srv.clone()), Some(layer_srv.clone())]));
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([Some(dst_uav.clone())].as_ptr()), None);
        d3d_ctx.Dispatch(gx, gy, 1);
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
        d3d_ctx.CSSetShaderResources(0, Some(&[None, None]));
    }
    Ok(())
}

/// Time batches with one fence per batch. Includes host submission and driver cost.
#[cfg(all(test, windows))]
#[test]
#[ignore = "D3D11 timing on the target machine"]
fn measure_actor_roi() -> GpuResult<()> {
    use windows::Win32::Graphics::Direct3D11::D3D11_BOX;
    let ctx = GpuContext::new(crate::GpuOptions { adapter: None, debug_layer: false })?;
    let (w, h) = (454, 682);
    let frame = nz_core::Frame::filled(w, h, nz_core::Rgba::new(16, 32, 128, 150)).unwrap();
    let layer = ctx.upload(&frame)?;
    let dst = ctx.image(1920, 1080, GpuFormat::Rgba8)?;
    let patch = ctx.image(w, h, GpuFormat::Rgba8)?;
    let roi = D3D11_BOX { left: 100, top: 100, front: 0, right: 100 + w, bottom: 100 + h, back: 1 };
    for op in ["copy", "overlay", "upload"] {
        for n in [16, 512, 512, 512] {
            ctx.wait_idle()?;
            let start = std::time::Instant::now();
            for _ in 0..n {
                match op {
                    "copy" => {
                        let _cmd = ctx.lock_cmd()?;
                        unsafe {
                            ctx.device_context().CopySubresourceRegion(
                                patch.texture(), 0, 0, 0, 0, dst.texture(), 0, Some(&roi),
                            );
                        }
                    }
                    "overlay" => overlay_opacity(&ctx, &dst, &layer, 100, 100, 0.75)?,
                    _ => drop(ctx.upload(&frame)?),
                }
            }
            ctx.wait_idle()?;
            eprintln!("{op} {w}x{h} n={n} {:.2} us/op", start.elapsed().as_secs_f64() * 1e6 / n as f64);
        }
    }
    Ok(())
}
