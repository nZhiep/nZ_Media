//! Kernel 2: `blend` — Chuyển cảnh giữa 2 `GpuImage` (Fade, Slide Left/Right/Up/Down, Zoom In/Out, Glitch).

use crate::context::GpuContext;
use crate::error::{GpuError, GpuResult};
use crate::pool::GpuImage;
use crate::types::GpuFormat;

/// Loại chuyển cảnh giữa 2 khung `a` và `b`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum TransitionKind {
    Fade,
    SlideLeft,
    SlideRight,
    SlideUp,
    SlideDown,
    /// Phóng lao tới + hòa tan (`max_zoom` thường là `1.8`).
    ZoomIn { max_zoom: f32 },
    /// Phóng lùi ra + hòa tan (`max_zoom` thường là `1.8`).
    ZoomOut { max_zoom: f32 },
    /// Xé dải ngang + lệch kênh RGB tất định khớp `nz_effects::GlitchTransition`.
    Glitch {
        intensity: f32,
        slices: u32,
        seed: u64,
    },
}

/// Splitmix64 khớp hoàn toàn `nz_effects::easing::hash_f32` để Glitch trên GPU và CPU tất định như nhau.
#[inline]
fn hash_f32(seed: u64) -> f32 {
    let mut z = seed.wrapping_add(0x9E37_79B9_7F4A_7C15);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^= z >> 31;
    ((z >> 40) as f32) / ((1u32 << 24) as f32)
}

/// Chạy chuyển cảnh giữa `a` và `b` vào `dst` tại tiến độ `progress` (`0.0..=1.0`).
///
/// - Với `Fade`, `Slide*`, `Zoom*`: `progress` là hệ số đã qua easing (`k = easing.eval(t)`).
/// - Với `Glitch`: `progress` là tiến độ tuyến tính `t` (`0.0..=1.0`), giống `GlitchTransition::blend`.
pub fn blend(
    ctx: &GpuContext,
    a: &GpuImage,
    b: &GpuImage,
    dst: &GpuImage,
    kind: TransitionKind,
    progress: f32,
) -> GpuResult<()> {
    if a.format() != GpuFormat::Rgba8
        || b.format() != GpuFormat::Rgba8
        || dst.format() != GpuFormat::Rgba8
    {
        return Err(GpuError::InvalidInput(
            "blend chỉ hỗ trợ GpuFormat::Rgba8".into(),
        ));
    }
    if a.same_resource(dst) || b.same_resource(dst) {
        return Err(GpuError::InvalidInput(
            "blend không cho phép a hoặc b trỏ tới cùng một GpuImage với dst".into(),
        ));
    }
    let w = a.width();
    let h = a.height();
    if b.width() != w || b.height() != h || dst.width() != w || dst.height() != h {
        return Err(GpuError::InvalidInput(format!(
            "blend yêu cầu 3 ảnh cùng kích thước: a={}x{}, b={}x{}, dst={}x{}",
            w,
            h,
            b.width(),
            b.height(),
            dst.width(),
            dst.height()
        )));
    }
    if !progress.is_finite() {
        return Err(GpuError::InvalidInput("progress phải hữu hạn".into()));
    }

    let k = progress.clamp(0.0, 1.0);
    if k <= 1e-5 {
        return ctx.copy(a, dst);
    }
    if k >= 1.0 - 1e-5 {
        return ctx.copy(b, dst);
    }

    #[cfg(windows)]
    {
        dispatch_blend_windows(ctx, a, b, dst, kind, k)
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, a, b, dst, kind, k);
        Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
    }
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy)]
struct BlendCB {
    width: u32,
    height: u32,
    mode: u32,
    shift_px: u32,
    k: f32,
    inv_a: f32,
    inv_b: f32,
    rgb_split: i32,
    slices: u32,
    pad0: u32,
    pad1: u32,
    pad2: u32,
}

#[cfg(windows)]
fn dispatch_blend_windows(
    ctx: &GpuContext,
    a: &GpuImage,
    b: &GpuImage,
    dst: &GpuImage,
    kind: TransitionKind,
    k: f32,
) -> GpuResult<()> {
    ctx.check_device_status()?;

    let w = a.width();
    let h = a.height();
    let srv_a = a
        .srv()
        .ok_or_else(|| GpuError::InvalidInput("a thiếu SRV".into()))?;
    let srv_b = b
        .srv()
        .ok_or_else(|| GpuError::InvalidInput("b thiếu SRV".into()))?;
    let uav_dst = dst
        .uav()
        .ok_or_else(|| GpuError::InvalidInput("dst thiếu UAV".into()))?;

    let mut cb_data = BlendCB {
        width: w,
        height: h,
        mode: 0,
        shift_px: 0,
        k,
        inv_a: 1.0,
        inv_b: 1.0,
        rgb_split: 0,
        slices: 1,
        pad0: 0,
        pad1: 0,
        pad2: 0,
    };

    let mut packed_bands: Option<[[i32; 4]; 128]> = None;

    match kind {
        TransitionKind::Fade => {
            cb_data.mode = 0;
        }
        TransitionKind::SlideLeft => {
            cb_data.mode = 1;
            cb_data.shift_px = ((w as f32 * k + 0.5) as u32).min(w);
        }
        TransitionKind::SlideRight => {
            cb_data.mode = 2;
            cb_data.shift_px = ((w as f32 * k + 0.5) as u32).min(w);
        }
        TransitionKind::SlideUp => {
            cb_data.mode = 3;
            cb_data.shift_px = ((h as f32 * k + 0.5) as u32).min(h);
        }
        TransitionKind::SlideDown => {
            cb_data.mode = 4;
            cb_data.shift_px = ((h as f32 * k + 0.5) as u32).min(h);
        }
        TransitionKind::ZoomIn { max_zoom } => {
            if !max_zoom.is_finite() || !(1.05..=5.0).contains(&max_zoom) {
                return Err(GpuError::InvalidInput(
                    "zoom.max_zoom phải nằm trong 1.05..=5.0".into(),
                ));
            }
            cb_data.mode = 5;
            let sa = 1.0 + (max_zoom - 1.0) * k;
            let sb = 1.0 / (1.0 + (max_zoom - 1.0) * (1.0 - k));
            cb_data.inv_a = 1.0 / sa;
            cb_data.inv_b = 1.0 / sb;
        }
        TransitionKind::ZoomOut { max_zoom } => {
            if !max_zoom.is_finite() || !(1.05..=5.0).contains(&max_zoom) {
                return Err(GpuError::InvalidInput(
                    "zoom.max_zoom phải nằm trong 1.05..=5.0".into(),
                ));
            }
            cb_data.mode = 5;
            let sa = 1.0 / (1.0 + (max_zoom - 1.0) * k);
            let sb = 1.0 + (max_zoom - 1.0) * (1.0 - k);
            cb_data.inv_a = 1.0 / sa;
            cb_data.inv_b = 1.0 / sb;
        }
        TransitionKind::Glitch {
            intensity,
            slices,
            seed,
        } => {
            if !intensity.is_finite() || !(0.0..=1.0).contains(&intensity) {
                return Err(GpuError::InvalidInput(
                    "glitch.intensity phải nằm trong 0.0..=1.0".into(),
                ));
            }
            if !(1..=256).contains(&slices) {
                return Err(GpuError::InvalidInput(
                    "glitch.slices phải trong 1..=256".into(),
                ));
            }
            cb_data.mode = 6;
            cb_data.slices = slices;
            let peak = (1.0 - (k - 0.5).abs() * 2.0).clamp(0.0, 1.0);
            let power = peak * intensity;
            let tick = (k * 60.0) as u64;
            let max_shift = (w as f32 * 0.08 * power + 0.5) as i32;
            cb_data.rgb_split = (w as f32 * 0.018 * power + 0.5).max(1.0) as i32;

            let mut packed = [[0i32; 4]; 128];
            for b_idx in 0..slices as usize {
                let s = seed ^ tick.wrapping_mul(131) ^ (b_idx as u64).wrapping_mul(9973);
                let r1 = hash_f32(s);
                let r2 = hash_f32(s.wrapping_add(17));
                let shift = if r1 > 0.35 {
                    ((r1 * 2.0 - 1.0) * max_shift as f32) as i32
                } else {
                    0
                };
                let use_to = if r2 < k { 1 } else { 0 };
                let slot = b_idx / 2;
                if b_idx % 2 == 0 {
                    packed[slot][0] = shift;
                    packed[slot][1] = use_to;
                } else {
                    packed[slot][2] = shift;
                    packed[slot][3] = use_to;
                }
            }
            packed_bands = Some(packed);
        }
    }

    let _cmd = ctx.lock_cmd()?;
    let bands_cb = match &packed_bands {
        Some(p) => Some(ctx.write_large_cbuffer(p)?),
        None => None,
    };
    let cb = ctx.write_cbuffer(&cb_data)?;
    let d3d_ctx = ctx.device_context();
    let gx = w.div_ceil(16);
    let gy = h.div_ceil(16);

    unsafe {
        d3d_ctx.CSSetShader(&ctx.shaders().blend, None);
        d3d_ctx.CSSetConstantBuffers(0, Some(&[Some(cb), bands_cb]));
        d3d_ctx.CSSetShaderResources(0, Some(&[Some(srv_a.clone()), Some(srv_b.clone())]));
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([Some(uav_dst.clone())].as_ptr()), None);
        d3d_ctx.Dispatch(gx, gy, 1);
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
        d3d_ctx.CSSetShaderResources(0, Some(&[None, None]));
    }

    Ok(())
}
