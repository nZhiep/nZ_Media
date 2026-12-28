//! Kernel 1: `transform` — Biến đổi affine 2×3 + lấy mẫu Bilinear / Lanczos3 + Cover / Contain / Ken Burns / CameraShake.

use std::f32::consts::TAU;

use nz_core::Rgba;

use crate::context::GpuContext;
use crate::error::{GpuError, GpuResult};
use crate::pool::GpuImage;
use crate::types::GpuFormat;

/// Chế độ lấy mẫu pixel cho `transform`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Sampler {
    #[default]
    Bilinear,
    Lanczos3,
}

/// Kiểu biên/nền khi vẽ `transform` (hỗ trợ cả `cover` kẹp biên lẫn `contain` đặt giữa khung có nền).
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub enum BorderMode {
    /// Kẹp tọa độ nguồn vào vùng cắt `src_clip` (chống viền đen — dùng cho Ken Burns, CameraShake, Cover).
    #[default]
    Clamp,
    /// Tô màu nền trơn khi ngoài `dst_rect`, trộn straight-alpha khi trong `dst_rect`.
    Solid(Rgba),
    /// Lấy từ texture nền `bg` khi ngoài `dst_rect`, trộn straight-alpha khi trong `dst_rect`.
    Background,
}

/// Ma trận affine 2×3 ánh xạ tọa độ pixel đích `(dx, dy)` sang tọa độ pixel nguồn `(sx, sy)`:
/// - `sx = m00 * dx + m01 * dy + tx`
/// - `sy = m10 * dx + m11 * dy + ty`
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Affine2D {
    pub m00: f32,
    pub m01: f32,
    pub tx: f32,
    pub m10: f32,
    pub m11: f32,
    pub ty: f32,
}

impl Default for Affine2D {
    fn default() -> Self {
        Self::identity()
    }
}

impl Affine2D {
    pub const fn identity() -> Self {
        Self {
            m00: 1.0,
            m01: 0.0,
            tx: 0.0,
            m10: 0.0,
            m11: 1.0,
            ty: 0.0,
        }
    }

    /// Ghép 2 phép biến đổi: áp `inner` trước rồi đến `outer` (tức `dst -> inner -> outer -> src`).
    /// Ví dụ `Affine2D::compose(cover_affine, ken_burns_affine)` chạy cả cover lẫn Ken Burns trong 1 lượt GPU.
    pub fn compose(outer: Self, inner: Self) -> Self {
        Self {
            m00: outer.m00 * inner.m00 + outer.m01 * inner.m10,
            m01: outer.m00 * inner.m01 + outer.m01 * inner.m11,
            tx: outer.m00 * inner.tx + outer.m01 * inner.ty + outer.tx,
            m10: outer.m10 * inner.m00 + outer.m11 * inner.m10,
            m11: outer.m10 * inner.m01 + outer.m11 * inner.m11,
            ty: outer.m10 * inner.tx + outer.m11 * inner.ty + outer.ty,
        }
    }

    /// Ánh xạ hình chữ nhật nguồn `(src_x, src_y, src_w, src_h)` sang vùng đích `(dst_x, dst_y, dst_w, dst_h)`
    /// theo chuẩn tâm điểm ảnh `(i + 0.5) * ratio - 0.5` khớp `nz_image::ResizeLanczos`.
    #[allow(clippy::too_many_arguments)]
    pub fn scale_rect(
        src_x: f32,
        src_y: f32,
        src_w: f32,
        src_h: f32,
        dst_x: f32,
        dst_y: f32,
        dst_w: f32,
        dst_h: f32,
    ) -> Self {
        let rx = src_w / dst_w.max(1.0);
        let ry = src_h / dst_h.max(1.0);
        Self {
            m00: rx,
            m01: 0.0,
            tx: src_x + (0.5 - dst_x) * rx - 0.5,
            m10: 0.0,
            m11: ry,
            ty: src_y + (0.5 - dst_y) * ry - 0.5,
        }
    }

    /// Ma trận Ken Burns khớp `nz_effects::KenBurns::apply` tại `(scale, cx_norm, cy_norm)`.
    pub fn ken_burns(w: u32, h: u32, scale: f32, cx_norm: f32, cy_norm: f32) -> Self {
        let wf = w as f32;
        let hf = h as f32;
        let inv_scale = 1.0 / scale.max(1e-4);
        let half_vw = (wf * 0.5) * inv_scale;
        let half_vh = (hf * 0.5) * inv_scale;
        let src_cx = if scale >= 1.0 {
            (cx_norm.clamp(0.0, 1.0) * wf).clamp(half_vw, (wf - half_vw).max(half_vw))
        } else {
            cx_norm * wf
        };
        let src_cy = if scale >= 1.0 {
            (cy_norm.clamp(0.0, 1.0) * hf).clamp(half_vh, (hf - half_vh).max(half_vh))
        } else {
            cy_norm * hf
        };
        let dst_hw = (wf - 1.0) * 0.5;
        let dst_hh = (hf - 1.0) * 0.5;
        Self {
            m00: inv_scale,
            m01: 0.0,
            tx: src_cx - dst_hw * inv_scale,
            m10: 0.0,
            m11: inv_scale,
            ty: src_cy - dst_hh * inv_scale,
        }
    }

    /// Ma trận CameraShake khớp `nz_effects::CameraShake::apply` tại thời điểm `secs` trong cửa sổ hiệu ứng.
    #[allow(clippy::too_many_arguments)]
    pub fn camera_shake(
        w: u32,
        h: u32,
        amplitude_px: f32,
        frequency_hz: f32,
        rotation_deg: f32,
        secs: f32,
        env: f32,
        seed: u64,
    ) -> Self {
        let phase_x = (seed % 997) as f32 * 0.13;
        let phase_y = ((seed / 7) % 991) as f32 * 0.17;
        let phase_r = ((seed / 13) % 983) as f32 * 0.21;

        let w_freq = TAU * frequency_hz;
        let dx = (0.65 * (w_freq * secs + phase_x).sin()
            + 0.35 * (w_freq * 1.73 * secs + phase_x * 2.1).cos())
            * amplitude_px
            * env;
        let dy = (0.65 * (w_freq * 1.17 * secs + phase_y).cos()
            + 0.35 * (w_freq * 2.11 * secs + phase_y * 1.7).sin())
            * amplitude_px
            * env;
        let angle = (w_freq * 0.85 * secs + phase_r).sin() * rotation_deg.to_radians() * env;

        let wf = w as f32;
        let hf = h as f32;
        let rot_margin = angle.abs().sin() * wf.max(hf) * 0.5;
        let margin = amplitude_px * env + rot_margin;
        let scale = 1.0 + (2.0 * margin / wf.min(hf).max(1.0));
        let inv_scale = 1.0 / scale;

        let cos_a = angle.cos() * inv_scale;
        let sin_a = angle.sin() * inv_scale;
        let cx = (wf - 1.0) * 0.5;
        let cy = (hf - 1.0) * 0.5;

        Self {
            m00: cos_a,
            m01: -sin_a,
            tx: cx - cx * cos_a + cy * sin_a + dx,
            m10: sin_a,
            m11: cos_a,
            ty: cy - cx * sin_a - cy * cos_a + dy,
        }
    }
}

/// Tham số đầy đủ cho `transform_ex`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TransformParams {
    pub affine: Affine2D,
    pub sampler: Sampler,
    pub border: BorderMode,
    /// Vùng cắt hợp lệ trên ảnh nguồn `[x, y, w, h]` dùng để kẹp biên (mặc định toàn ảnh `src`).
    pub src_clip: Option<[u32; 4]>,
    /// Vùng vẽ trên ảnh đích `[x, y, w, h]` (dùng cho `contain` đặt giữa khung; mặc định toàn ảnh `dst`).
    pub dst_rect: Option<[u32; 4]>,
}

impl TransformParams {
    pub fn simple(affine: Affine2D, sampler: Sampler) -> Self {
        Self {
            affine,
            sampler,
            border: BorderMode::Clamp,
            src_clip: None,
            dst_rect: None,
        }
    }

    /// Tạo tham số `cover` (cắt giữ tỉ lệ `dst_w:dst_h` theo điểm neo `focus_x, focus_y ∈ 0..=1` rồi co giãn phủ đầy).
    /// Khớp chính xác `nz_image::CropRatio` + `ResizeLanczos`.
    pub fn cover(
        src_w: u32,
        src_h: u32,
        dst_w: u32,
        dst_h: u32,
        focus_x: f32,
        focus_y: f32,
        sampler: Sampler,
    ) -> Self {
        let target = dst_w as f64 / dst_h.max(1) as f64;
        let current = src_w as f64 / src_h.max(1) as f64;
        let (cw, ch) = if current > target {
            let w = ((src_h as f64 * target).round() as u32).clamp(1, src_w);
            (w, src_h)
        } else {
            let h = ((src_w as f64 / target).round() as u32).clamp(1, src_h);
            (src_w, h)
        };
        let cx = ((src_w - cw) as f32 * focus_x.clamp(0.0, 1.0)).round() as u32;
        let cy = ((src_h - ch) as f32 * focus_y.clamp(0.0, 1.0)).round() as u32;
        let affine = Affine2D::scale_rect(
            cx as f32,
            cy as f32,
            cw as f32,
            ch as f32,
            0.0,
            0.0,
            dst_w as f32,
            dst_h as f32,
        );
        Self {
            affine,
            sampler,
            border: BorderMode::Clamp,
            src_clip: Some([cx, cy, cw, ch]),
            dst_rect: None,
        }
    }

    /// Tạo tham số `contain` (đặt vừa ảnh gốc vào giữa khung đích giữ nguyên tỉ lệ, phần thừa lấy `border`).
    /// Khớp chính xác `nz_image::FitCanvas`.
    pub fn contain(
        src_w: u32,
        src_h: u32,
        dst_w: u32,
        dst_h: u32,
        border: BorderMode,
        sampler: Sampler,
    ) -> Self {
        let scale = (dst_w as f64 / src_w.max(1) as f64).min(dst_h as f64 / src_h.max(1) as f64);
        let fg_w = ((src_w as f64 * scale).round() as u32).clamp(1, dst_w);
        let fg_h = ((src_h as f64 * scale).round() as u32).clamp(1, dst_h);
        let ox = (dst_w - fg_w) / 2;
        let oy = (dst_h - fg_h) / 2;
        let affine = Affine2D::scale_rect(
            0.0,
            0.0,
            src_w as f32,
            src_h as f32,
            ox as f32,
            oy as f32,
            fg_w as f32,
            fg_h as f32,
        );
        Self {
            affine,
            sampler,
            border,
            src_clip: None,
            dst_rect: Some([ox, oy, fg_w, fg_h]),
        }
    }
}

/// Chạy biến đổi affine + lấy mẫu (chữ ký chuẩn theo hợp đồng GPU).
pub fn transform(
    ctx: &GpuContext,
    src: &GpuImage,
    dst: &GpuImage,
    affine: &Affine2D,
    sampler: Sampler,
) -> GpuResult<()> {
    transform_ex(ctx, src, dst, None, &TransformParams::simple(*affine, sampler))
}

/// Chạy biến đổi affine đầy đủ (hỗ trợ `src_clip`, `dst_rect`, `BorderMode::Solid`/`Background`).
pub fn transform_ex(
    ctx: &GpuContext,
    src: &GpuImage,
    dst: &GpuImage,
    bg: Option<&GpuImage>,
    params: &TransformParams,
) -> GpuResult<()> {
    if src.format() != GpuFormat::Rgba8 || dst.format() != GpuFormat::Rgba8 {
        return Err(GpuError::InvalidInput(
            "transform chỉ hỗ trợ GpuFormat::Rgba8".into(),
        ));
    }
    if src.same_resource(dst) {
        return Err(GpuError::InvalidInput(
            "transform không cho phép src và dst trỏ tới cùng một GpuImage".into(),
        ));
    }
    if let Some(b) = bg {
        if b.same_resource(dst) {
            return Err(GpuError::InvalidInput(
                "transform không cho phép texture nền `bg` trùng với `dst`".into(),
            ));
        }
    }
    if matches!(params.border, BorderMode::Background) {
        let Some(b) = bg else {
            return Err(GpuError::InvalidInput(
                "BorderMode::Background yêu cầu truyền texture nền `bg`".into(),
            ));
        };
        if b.format() != GpuFormat::Rgba8 || b.width() != dst.width() || b.height() != dst.height() {
            return Err(GpuError::InvalidInput(format!(
                "texture nền `bg` phải là Rgba8 cùng kích thước đích {}x{}, nhận {}x{} ({:?})",
                dst.width(),
                dst.height(),
                b.width(),
                b.height(),
                b.format()
            )));
        }
    }

    #[cfg(windows)]
    {
        dispatch_transform_windows(ctx, src, dst, bg, params)
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, src, dst, bg, params);
        Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
    }
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy)]
struct TransformCB {
    m00: f32,
    m01: f32,
    tx: f32,
    m10: f32,

    m11: f32,
    ty: f32,
    src_w: u32,
    src_h: u32,

    dst_w: u32,
    dst_h: u32,
    sampler_mode: u32,
    border_mode: u32,

    clip_x0: u32,
    clip_y0: u32,
    clip_x1: u32,
    clip_y1: u32,

    dst_x0: u32,
    dst_y0: u32,
    dst_x1: u32,
    dst_y1: u32,

    solid_color: [f32; 4],
    filter_scale_x: f32,
    filter_scale_y: f32,
    pad0: u32,
    pad1: u32,
}

#[cfg(windows)]
fn dispatch_transform_windows(
    ctx: &GpuContext,
    src: &GpuImage,
    dst: &GpuImage,
    bg: Option<&GpuImage>,
    params: &TransformParams,
) -> GpuResult<()> {
    ctx.check_device_status()?;

    let src_srv = src
        .srv()
        .ok_or_else(|| GpuError::InvalidInput("src thiếu SRV".into()))?;
    let dst_uav = dst
        .uav()
        .ok_or_else(|| GpuError::InvalidInput("dst thiếu UAV".into()))?;
    let bg_srv = match bg {
        Some(b) => Some(
            b.srv()
                .ok_or_else(|| GpuError::InvalidInput("bg thiếu SRV".into()))?
                .clone(),
        ),
        None => None,
    };

    let [cx, cy, cw, ch] = params.src_clip.unwrap_or([0, 0, src.width(), src.height()]);
    if cw == 0 || ch == 0 || cx + cw > src.width() || cy + ch > src.height() {
        return Err(GpuError::InvalidInput(format!(
            "src_clip [{cx}, {cy}, {cw}, {ch}] vượt ngoài ảnh nguồn {}x{}",
            src.width(),
            src.height()
        )));
    }

    let [dx0, dy0, dw, dh] = params.dst_rect.unwrap_or([0, 0, dst.width(), dst.height()]);
    if dx0 + dw > dst.width() || dy0 + dh > dst.height() {
        return Err(GpuError::InvalidInput(format!(
            "dst_rect [{dx0}, {dy0}, {dw}, {dh}] vượt ngoài ảnh đích {}x{}",
            dst.width(),
            dst.height()
        )));
    }

    let (border_mode, solid_color) = match params.border {
        BorderMode::Clamp => (0u32, [0.0f32; 4]),
        BorderMode::Solid(c) => (
            1u32,
            [
                c.r as f32 / 255.0,
                c.g as f32 / 255.0,
                c.b as f32 / 255.0,
                c.a as f32 / 255.0,
            ],
        ),
        BorderMode::Background => (2u32, [0.0f32; 4]),
    };

    let a = params.affine;
    let filter_scale_x = (a.m00 * a.m00 + a.m10 * a.m10).sqrt().max(1.0);
    let filter_scale_y = (a.m01 * a.m01 + a.m11 * a.m11).sqrt().max(1.0);

    let cb_data = TransformCB {
        m00: a.m00,
        m01: a.m01,
        tx: a.tx,
        m10: a.m10,
        m11: a.m11,
        ty: a.ty,
        src_w: src.width(),
        src_h: src.height(),
        dst_w: dst.width(),
        dst_h: dst.height(),
        sampler_mode: match params.sampler {
            Sampler::Bilinear => 0,
            Sampler::Lanczos3 => 1,
        },
        border_mode,
        clip_x0: cx,
        clip_y0: cy,
        clip_x1: cx + cw - 1,
        clip_y1: cy + ch - 1,
        dst_x0: dx0,
        dst_y0: dy0,
        dst_x1: dx0 + dw,
        dst_y1: dy0 + dh,
        solid_color,
        filter_scale_x,
        filter_scale_y,
        pad0: 0,
        pad1: 0,
    };

    let shader = match params.sampler {
        Sampler::Bilinear => &ctx.shaders().transform_bilinear,
        Sampler::Lanczos3 => &ctx.shaders().transform_lanczos,
    };

    let _cmd = ctx.lock_cmd()?;
    let cb = ctx.write_cbuffer(&cb_data)?;
    let d3d_ctx = ctx.device_context();
    let gx = dst.width().div_ceil(16);
    let gy = dst.height().div_ceil(16);

    unsafe {
        d3d_ctx.CSSetShader(shader, None);
        d3d_ctx.CSSetConstantBuffers(0, Some(&[Some(cb)]));
        d3d_ctx.CSSetShaderResources(0, Some(&[Some(src_srv.clone()), bg_srv]));
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([Some(dst_uav.clone())].as_ptr()), None);
        d3d_ctx.Dispatch(gx, gy, 1);
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
        d3d_ctx.CSSetShaderResources(0, Some(&[None, None]));
    }

    Ok(())
}
