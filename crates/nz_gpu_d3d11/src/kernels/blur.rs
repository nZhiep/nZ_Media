//! Kernel 5: `blur` — Gaussian Blur tách 2 lượt ngang/dọc dùng `groupshared` memory,
//! tự động hạ độ phân giải (mip) rồi phóng lại khi `sigma` lớn để chạy cực nhanh ở 4K.

use crate::context::GpuContext;
use crate::error::{GpuError, GpuResult};
use crate::kernels::transform::{transform, Affine2D, Sampler};
use crate::pool::GpuImage;
use crate::types::GpuFormat;

/// Bán kính tối đa chạy trực tiếp trên độ phân giải gốc (khớp `MAX_RADIUS` trong shader).
const MAX_DIRECT_RADIUS: usize = 32;

/// Làm mờ Gaussian 2 lượt (`src` -> `tmp` -> `dst`) với độ lệch chuẩn `sigma` (`0.0..=250.0`).
///
/// - Khi `sigma <= 0.1`: sao chép nguyên `src` sang `dst`.
/// - Khi `ceil(3 * sigma) <= 32` (`sigma <= 10.6`): chạy trực tiếp `blur_h` + `blur_v` dùng `groupshared`.
/// - Khi `sigma > 10.6`: hạ độ phân giải 2× (lặp đến khi bán kính ≤ 32) bằng `transform(Bilinear)`,
///   chạy blur ở độ phân giải nhỏ rồi phóng lại lên `dst` — nhanh hơn nhiều lần mà vẫn mượt tự nhiên.
pub fn blur(
    ctx: &GpuContext,
    src: &GpuImage,
    dst: &GpuImage,
    tmp: &GpuImage,
    sigma: f32,
) -> GpuResult<()> {
    if src.format() != GpuFormat::Rgba8
        || dst.format() != GpuFormat::Rgba8
        || tmp.format() != GpuFormat::Rgba8
    {
        return Err(GpuError::InvalidInput(
            "blur chỉ hỗ trợ GpuFormat::Rgba8".into(),
        ));
    }
    if src.same_resource(dst) || src.same_resource(tmp) || dst.same_resource(tmp) {
        return Err(GpuError::InvalidInput(
            "blur yêu cầu src, dst và tmp phải là 3 GpuImage khác nhau".into(),
        ));
    }
    let w = src.width();
    let h = src.height();
    if dst.width() != w || dst.height() != h || tmp.width() != w || tmp.height() != h {
        return Err(GpuError::InvalidInput(format!(
            "blur yêu cầu src/dst/tmp cùng kích thước: src={}x{}, dst={}x{}, tmp={}x{}",
            w,
            h,
            dst.width(),
            dst.height(),
            tmp.width(),
            tmp.height()
        )));
    }
    if !sigma.is_finite() || !(0.0..=250.0).contains(&sigma) {
        return Err(GpuError::InvalidInput(
            "blur.sigma phải nằm trong 0.0..=250.0".into(),
        ));
    }
    if sigma <= 0.1 {
        return ctx.copy(src, dst);
    }

    let radius = (sigma * 3.0).ceil() as usize;
    if radius <= MAX_DIRECT_RADIUS || w <= 2 || h <= 2 {
        let clamped_r = radius.clamp(1, MAX_DIRECT_RADIUS);
        return dispatch_direct_blur(ctx, src, dst, tmp, sigma, clamped_r);
    }

    // Sigma lớn: hạ độ phân giải 2× bằng Bilinear, chạy đệ quy với sigma/2, rồi phóng lại lên dst.
    let half_w = (w / 2).max(1);
    let half_h = (h / 2).max(1);
    let ds_src = ctx.image(half_w, half_h, GpuFormat::Rgba8)?;
    let ds_tmp = ctx.image(half_w, half_h, GpuFormat::Rgba8)?;
    let ds_dst = ctx.image(half_w, half_h, GpuFormat::Rgba8)?;

    let down_aff = Affine2D::scale_rect(
        0.0,
        0.0,
        w as f32,
        h as f32,
        0.0,
        0.0,
        half_w as f32,
        half_h as f32,
    );
    transform(ctx, src, &ds_src, &down_aff, Sampler::Bilinear)?;

    blur(ctx, &ds_src, &ds_dst, &ds_tmp, sigma * 0.5)?;

    let up_aff = Affine2D::scale_rect(
        0.0,
        0.0,
        half_w as f32,
        half_h as f32,
        0.0,
        0.0,
        w as f32,
        h as f32,
    );
    transform(ctx, &ds_dst, dst, &up_aff, Sampler::Bilinear)
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy)]
struct BlurCB {
    width: u32,
    height: u32,
    radius: i32,
    pad0: u32,
}

#[cfg(windows)]
fn build_gaussian_weights(sigma: f32, radius: usize) -> [[f32; 4]; 16] {
    let inv_2s2 = 1.0 / (2.0 * sigma * sigma);
    let mut raw = [0.0f32; 64];
    raw[0] = 1.0;
    let mut sum = 1.0f32;
    for (d, slot) in raw.iter_mut().enumerate().take(radius + 1).skip(1) {
        let df = d as f32;
        let w = (-df * df * inv_2s2).exp();
        *slot = w;
        sum += 2.0 * w;
    }
    let inv_sum = 1.0 / sum;
    for v in raw.iter_mut().take(radius + 1) {
        *v *= inv_sum;
    }
    let mut packed = [[0.0f32; 4]; 16];
    for i in 0..=radius {
        packed[i >> 2][i & 3] = raw[i];
    }
    packed
}

#[cfg(windows)]
fn dispatch_direct_blur(
    ctx: &GpuContext,
    src: &GpuImage,
    dst: &GpuImage,
    tmp: &GpuImage,
    sigma: f32,
    radius: usize,
) -> GpuResult<()> {
    ctx.check_device_status()?;

    let src_srv = src
        .srv()
        .ok_or_else(|| GpuError::InvalidInput("src thiếu SRV".into()))?;
    let tmp_uav = tmp
        .uav()
        .ok_or_else(|| GpuError::InvalidInput("tmp thiếu UAV".into()))?;
    let tmp_srv = tmp
        .srv()
        .ok_or_else(|| GpuError::InvalidInput("tmp thiếu SRV".into()))?;
    let dst_uav = dst
        .uav()
        .ok_or_else(|| GpuError::InvalidInput("dst thiếu UAV".into()))?;

    let w = src.width();
    let h = src.height();
    let weights = build_gaussian_weights(sigma, radius);
    let _cmd = ctx.lock_cmd()?;
    let cb = ctx.write_cbuffer(&BlurCB {
        width: w,
        height: h,
        radius: radius as i32,
        pad0: 0,
    })?;
    let weights_cb = ctx.write_large_cbuffer(&weights)?;
    let d3d_ctx = ctx.device_context();

    unsafe {
        // Lượt 1: ngang (src -> tmp), nhóm [256, 1, 1]
        d3d_ctx.CSSetShader(&ctx.shaders().blur_h, None);
        d3d_ctx.CSSetConstantBuffers(0, Some(&[Some(cb.clone()), Some(weights_cb.clone())]));
        d3d_ctx.CSSetShaderResources(0, Some(&[Some(src_srv.clone())]));
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([Some(tmp_uav.clone())].as_ptr()), None);
        d3d_ctx.Dispatch(w.div_ceil(256), h, 1);
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
        d3d_ctx.CSSetShaderResources(0, Some(&[None]));

        // Lượt 2: dọc (tmp -> dst), nhóm [16, 32, 1]
        d3d_ctx.CSSetShader(&ctx.shaders().blur_v, None);
        d3d_ctx.CSSetConstantBuffers(0, Some(&[Some(cb), Some(weights_cb)]));
        d3d_ctx.CSSetShaderResources(0, Some(&[Some(tmp_srv.clone())]));
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([Some(dst_uav.clone())].as_ptr()), None);
        d3d_ctx.Dispatch(w.div_ceil(16), h.div_ceil(32), 1);
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
        d3d_ctx.CSSetShaderResources(0, Some(&[None]));
    }
    Ok(())
}

#[cfg(not(windows))]
fn dispatch_direct_blur(
    _ctx: &GpuContext,
    _src: &GpuImage,
    _dst: &GpuImage,
    _tmp: &GpuImage,
    _sigma: f32,
    _radius: usize,
) -> GpuResult<()> {
    Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
}
