//! Kernel 3: `color_point` — Gộp chỉnh màu (5 preset + tham số rời) + vignette + fade-to-color trong 1 lượt GPU.

use nz_core::Rgba;

use crate::context::GpuContext;
use crate::error::{GpuError, GpuResult};
use crate::pool::GpuImage;
use crate::types::GpuFormat;

/// Tham số gộp điểm ảnh cho `color_point` và `color_point_to`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PointParams {
    /// Độ sáng (`-1.0..=1.0`, mặc định `0.0`).
    pub brightness: f32,
    /// Tương phản (`-1.0..=2.0`, mặc định `0.0`).
    pub contrast: f32,
    /// Độ bão hòa (`0.0..=3.0`, mặc định `1.0`).
    pub saturation: f32,
    /// Gamma (`0.1..=5.0`, mặc định `1.0`).
    pub gamma: f32,
    /// Nhiệt màu (`-1.0..=1.0`, mặc định `0.0`).
    pub temperature: f32,
    /// Độ mạnh tối góc vignette (`0.0..=1.0`, `0.0` = tắt).
    pub vignette_strength: f32,
    /// Độ mềm tối góc vignette (`0.05..=1.0`, mặc định `0.5`).
    pub vignette_softness: f32,
    /// Màu tối góc vignette (mặc định đen).
    pub vignette_color: Rgba,
    /// Trọng số hòa vào màu fade (`0.0..=1.0`, `0.0` = tắt; fade_in = `1 - e`, fade_out = `e`).
    pub fade_weight: f32,
    /// Màu đích khi fade (mặc định đen).
    pub fade_color: Rgba,
}

impl Default for PointParams {
    fn default() -> Self {
        Self {
            brightness: 0.0,
            contrast: 0.0,
            saturation: 1.0,
            gamma: 1.0,
            temperature: 0.0,
            vignette_strength: 0.0,
            vignette_softness: 0.5,
            vignette_color: Rgba::BLACK,
            fade_weight: 0.0,
            fade_color: Rgba::BLACK,
        }
    }
}

impl PointParams {
    /// Khởi tạo phần chỉnh màu từ 1 trong 5 preset chuẩn của `nz_image::ColorPreset`
    /// (`comic_vibrant`, `cinematic_warm`, `cinematic_cool`, `noir`, `vivid_pop`).
    pub fn from_preset_name(name: &str) -> GpuResult<Self> {
        let mut p = Self::default();
        match name.to_ascii_lowercase().as_str() {
            "comic_vibrant" => {
                p.brightness = 0.02;
                p.contrast = 0.16;
                p.saturation = 1.28;
                p.gamma = 0.96;
                p.temperature = 0.06;
            }
            "cinematic_warm" => {
                p.brightness = -0.01;
                p.contrast = 0.12;
                p.saturation = 1.08;
                p.gamma = 1.03;
                p.temperature = 0.25;
            }
            "cinematic_cool" => {
                p.brightness = -0.02;
                p.contrast = 0.14;
                p.saturation = 0.92;
                p.gamma = 1.02;
                p.temperature = -0.28;
            }
            "noir" => {
                p.brightness = -0.02;
                p.contrast = 0.35;
                p.saturation = 0.0;
                p.gamma = 1.08;
                p.temperature = 0.0;
            }
            "vivid_pop" => {
                p.brightness = 0.03;
                p.contrast = 0.20;
                p.saturation = 1.35;
                p.gamma = 0.95;
                p.temperature = 0.08;
            }
            other => {
                return Err(GpuError::InvalidInput(format!(
                    "không có preset màu `{other}`"
                )));
            }
        }
        Ok(p)
    }

    pub fn is_noop(&self) -> bool {
        self.brightness.abs() <= 1e-5
            && self.contrast.abs() <= 1e-5
            && (self.saturation - 1.0).abs() <= 1e-5
            && (self.gamma - 1.0).abs() <= 1e-4
            && self.temperature.abs() <= 1e-5
            && self.vignette_strength <= 1e-4
            && self.fade_weight <= 1e-5
    }

    pub fn validate(&self) -> GpuResult<()> {
        if !self.brightness.is_finite() || !(-1.0..=1.0).contains(&self.brightness) {
            return Err(GpuError::InvalidInput("brightness phải trong -1.0..=1.0".into()));
        }
        if !self.contrast.is_finite() || !(-1.0..=2.0).contains(&self.contrast) {
            return Err(GpuError::InvalidInput("contrast phải trong -1.0..=2.0".into()));
        }
        if !self.saturation.is_finite() || !(0.0..=3.0).contains(&self.saturation) {
            return Err(GpuError::InvalidInput("saturation phải trong 0.0..=3.0".into()));
        }
        if !self.gamma.is_finite() || !(0.1..=5.0).contains(&self.gamma) {
            return Err(GpuError::InvalidInput("gamma phải trong 0.1..=5.0".into()));
        }
        if !self.temperature.is_finite() || !(-1.0..=1.0).contains(&self.temperature) {
            return Err(GpuError::InvalidInput("temperature phải trong -1.0..=1.0".into()));
        }
        if !self.vignette_strength.is_finite() || !(0.0..=1.0).contains(&self.vignette_strength) {
            return Err(GpuError::InvalidInput("vignette_strength phải trong 0.0..=1.0".into()));
        }
        if self.vignette_strength > 1e-4
            && (!self.vignette_softness.is_finite() || !(0.05..=1.0).contains(&self.vignette_softness))
        {
            return Err(GpuError::InvalidInput("vignette_softness phải trong 0.05..=1.0".into()));
        }
        if !self.fade_weight.is_finite() || !(0.0..=1.0).contains(&self.fade_weight) {
            return Err(GpuError::InvalidInput("fade_weight phải trong 0.0..=1.0".into()));
        }
        Ok(())
    }
}

/// Chạy `color_point` tại chỗ trên `io` (chữ ký chuẩn theo hợp đồng GPU).
/// Dùng texture tạm từ pool (không tốn cấp phát mới) để tương thích 100% GPU DX11.
pub fn color_point(ctx: &GpuContext, io: &GpuImage, p: &PointParams) -> GpuResult<()> {
    p.validate()?;
    if p.is_noop() {
        return Ok(());
    }
    if io.format() != GpuFormat::Rgba8 {
        return Err(GpuError::InvalidInput(
            "color_point chỉ hỗ trợ GpuFormat::Rgba8".into(),
        ));
    }

    #[cfg(windows)]
    {
        let tmp = ctx.image(io.width(), io.height(), GpuFormat::Rgba8)?;
        {
            let _cmd = ctx.lock_cmd()?;
            unsafe {
                ctx.device_context().CopyResource(tmp.texture(), io.texture());
            }
        }
        color_point_to(ctx, &tmp, io, p)
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, io, p);
        Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
    }
}

/// Chạy `color_point` từ `src` sang `dst` (0 copy khi ping-pong giữa 2 texture).
pub fn color_point_to(
    ctx: &GpuContext,
    src: &GpuImage,
    dst: &GpuImage,
    p: &PointParams,
) -> GpuResult<()> {
    p.validate()?;
    if src.format() != GpuFormat::Rgba8 || dst.format() != GpuFormat::Rgba8 {
        return Err(GpuError::InvalidInput(
            "color_point_to chỉ hỗ trợ GpuFormat::Rgba8".into(),
        ));
    }
    if src.same_resource(dst) {
        return Err(GpuError::InvalidInput(
            "color_point_to không cho phép src và dst trỏ tới cùng một GpuImage (hãy dùng color_point cho xử lý tại chỗ)".into(),
        ));
    }
    if src.width() != dst.width() || src.height() != dst.height() {
        return Err(GpuError::InvalidInput(format!(
            "color_point_to yêu cầu cùng kích thước: src {}x{}, dst {}x{}",
            src.width(),
            src.height(),
            dst.width(),
            dst.height()
        )));
    }
    if p.is_noop() {
        return ctx.copy(src, dst);
    }

    #[cfg(windows)]
    {
        dispatch_color_point_windows(ctx, src, dst, p)
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, src, dst, p);
        Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
    }
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy)]
struct PointCB {
    width: u32,
    height: u32,
    brightness: f32,
    contrast_factor: f32,

    saturation: f32,
    inv_gamma: f32,
    temp_r: f32,
    temp_b: f32,

    vig_strength: f32,
    vig_inner: f32,
    vig_inv_span: f32,
    fade_weight: f32,

    vig_color: [f32; 4],
    fade_color: [f32; 4],
}

#[cfg(windows)]
fn dispatch_color_point_windows(
    ctx: &GpuContext,
    src: &GpuImage,
    dst: &GpuImage,
    p: &PointParams,
) -> GpuResult<()> {
    ctx.check_device_status()?;

    let srv = src
        .srv()
        .ok_or_else(|| GpuError::InvalidInput("src thiếu SRV".into()))?;
    let uav = dst
        .uav()
        .ok_or_else(|| GpuError::InvalidInput("dst thiếu UAV".into()))?;

    let vig_inner = (1.0 - p.vignette_softness).clamp(0.0, 0.95);
    let vig_inv_span = 1.0 / (std::f32::consts::SQRT_2 - vig_inner).max(1e-4);

    let cb_data = PointCB {
        width: src.width(),
        height: src.height(),
        brightness: p.brightness,
        contrast_factor: 1.0 + p.contrast,
        saturation: p.saturation,
        inv_gamma: 1.0 / p.gamma,
        temp_r: 1.0 + p.temperature * 0.15,
        temp_b: 1.0 - p.temperature * 0.15,
        vig_strength: p.vignette_strength,
        vig_inner,
        vig_inv_span,
        fade_weight: p.fade_weight,
        vig_color: [
            p.vignette_color.r as f32 / 255.0,
            p.vignette_color.g as f32 / 255.0,
            p.vignette_color.b as f32 / 255.0,
            1.0,
        ],
        fade_color: [
            p.fade_color.r as f32 / 255.0,
            p.fade_color.g as f32 / 255.0,
            p.fade_color.b as f32 / 255.0,
            1.0,
        ],
    };

    let _cmd = ctx.lock_cmd()?;
    let cb = ctx.write_cbuffer(&cb_data)?;
    let d3d_ctx = ctx.device_context();
    let gx = dst.width().div_ceil(16);
    let gy = dst.height().div_ceil(16);

    unsafe {
        d3d_ctx.CSSetShader(&ctx.shaders().color_point, None);
        d3d_ctx.CSSetConstantBuffers(0, Some(&[Some(cb)]));
        d3d_ctx.CSSetShaderResources(0, Some(&[Some(srv.clone())]));
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([Some(uav.clone())].as_ptr()), None);
        d3d_ctx.Dispatch(gx, gy, 1);
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
        d3d_ctx.CSSetShaderResources(0, Some(&[None]));
    }
    Ok(())
}
