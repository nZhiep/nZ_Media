//! Kernel 7: `erase_roi` — Xóa chữ cứng 2 tầng trên VRAM (mượn nền sạch `clean_plate` + tháp nội suy `Push-Pull`).
//!
//! Quy trình chạy trọn gói trong một phiên khóa lệnh GPU (`0` tải ngược về CPU):
//! 1. Cắt đúng vùng giao nhau `(span_w × span_h)` từ `dst` sang `bg_patch`.
//! 2. Đo `MAD` trên các điểm nền (`mask.r < 16/255`) giữa `bg_patch` và `clean_plate` -> ghi hệ số trộn mượt `w_clean` vào texture `1×1`.
//! 3. Dựng tháp `Push` thu nhỏ 2× liên tiếp tới `1×1` (lưu màu chuẩn hóa + trọng số hợp lệ), rồi `Pull` phóng ngược song tuyến về kích thước ROI.
//! 4. Trộn mượt `fill = lerp(push_pull, clean_plate, w_clean)` và ghép trả vào `dst` theo `mask.r`.

use crate::context::GpuContext;
use crate::error::{GpuError, GpuResult};
use crate::pool::GpuImage;
use crate::types::GpuFormat;

/// Tham số xóa chữ trên một vùng hình chữ nhật `(x, y)` kích thước bằng `mask`.
#[derive(Debug, Clone, Copy)]
pub struct EraseParams {
    /// Tọa độ góc trên-trái của vùng xóa trên khung đích `dst`.
    pub x: i32,
    pub y: i32,
    /// Ngưỡng MAD nền thấp (`0..=4.0`, mặc định `0.020` ≈ `5/255`): dưới mức này dùng 100% `clean_plate`.
    /// Đặt `thr_lo >= 1.0` để ép dùng 100% `clean_plate` (ví dụ ô che màu đặc).
    pub thr_lo: f32,
    /// Ngưỡng MAD nền cao (`0..=4.0`, mặc định `0.055` ≈ `14/255`): trên mức này dùng 100% `push_pull`.
    pub thr_hi: f32,
}

impl Default for EraseParams {
    fn default() -> Self {
        Self {
            x: 0,
            y: 0,
            thr_lo: 0.020,
            thr_hi: 0.055,
        }
    }
}

/// Xóa chữ tại vùng `(params.x, params.y)` trên `dst` (`Rgba8`) theo mặt nạ `mask` (`Rgba8`, kênh `.r` là mức xóa `0..255`)
/// và mảnh nền sạch tùy chọn `clean_plate` (`Rgba8`, cùng kích thước với `mask`).
pub fn erase_roi(
    ctx: &GpuContext,
    dst: &GpuImage,
    mask: &GpuImage,
    clean_plate: Option<&GpuImage>,
    params: &EraseParams,
) -> GpuResult<()> {
    if dst.format() != GpuFormat::Rgba8 || mask.format() != GpuFormat::Rgba8 {
        return Err(GpuError::InvalidInput(
            "erase_roi yêu cầu dst và mask ở định dạng GpuFormat::Rgba8".into(),
        ));
    }
    if dst.same_resource(mask) {
        return Err(GpuError::InvalidInput(
            "erase_roi không cho phép dst và mask trỏ tới cùng một GpuImage".into(),
        ));
    }
    if let Some(cp) = clean_plate {
        if cp.format() != GpuFormat::Rgba8 {
            return Err(GpuError::InvalidInput(
                "erase_roi yêu cầu clean_plate ở định dạng GpuFormat::Rgba8".into(),
            ));
        }
        if dst.same_resource(cp) {
            return Err(GpuError::InvalidInput(
                "erase_roi không cho phép dst và clean_plate trỏ tới cùng một GpuImage".into(),
            ));
        }
        if cp.width() != mask.width() || cp.height() != mask.height() {
            return Err(GpuError::InvalidInput(format!(
                "clean_plate ({}x{}) phải cùng kích thước với mask ({}x{})",
                cp.width(),
                cp.height(),
                mask.width(),
                mask.height()
            )));
        }
    }
    if !params.thr_lo.is_finite() || !params.thr_hi.is_finite() || params.thr_hi < params.thr_lo {
        return Err(GpuError::InvalidInput(format!(
            "ngưỡng MAD không hợp lệ: thr_lo={}, thr_hi={}",
            params.thr_lo, params.thr_hi
        )));
    }

    let dw = dst.width() as i32;
    let dh = dst.height() as i32;
    let mw = mask.width() as i32;
    let mh = mask.height() as i32;

    let x0 = params.x.max(0);
    let y0 = params.y.max(0);
    let x1 = (params.x + mw).min(dw);
    let y1 = (params.y + mh).min(dh);
    if x0 >= x1 || y0 >= y1 {
        return Ok(());
    }

    #[cfg(windows)]
    {
        dispatch_erase_windows(
            ctx,
            dst,
            mask,
            clean_plate,
            x0 as u32,
            y0 as u32,
            (x0 - params.x) as u32,
            (y0 - params.y) as u32,
            (x1 - x0) as u32,
            (y1 - y0) as u32,
            params.thr_lo,
            params.thr_hi,
        )
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, dst, mask, clean_plate, x0, y0, x1, y1);
        Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
    }
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy)]
struct ErasePushCB {
    src_w: u32,
    src_h: u32,
    dst_w: u32,
    dst_h: u32,
    mode: u32,
    mask_x0: u32,
    mask_y0: u32,
    pad0: u32,
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy)]
struct ErasePullCB {
    coarse_w: u32,
    coarse_h: u32,
    fine_w: u32,
    fine_h: u32,
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy)]
struct EraseMadCB {
    span_w: u32,
    span_h: u32,
    has_clean: u32,
    src_x0: u32,
    src_y0: u32,
    thr_lo: f32,
    thr_hi: f32,
    pad0: u32,
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy)]
struct EraseCompositeCB {
    dst_x0: u32,
    dst_y0: u32,
    src_x0: u32,
    src_y0: u32,
    span_w: u32,
    span_h: u32,
    has_clean: u32,
    pad0: u32,
}

#[cfg(windows)]
#[allow(clippy::too_many_arguments)]
fn dispatch_erase_windows(
    ctx: &GpuContext,
    dst: &GpuImage,
    mask: &GpuImage,
    clean_plate: Option<&GpuImage>,
    dst_x0: u32,
    dst_y0: u32,
    src_x0: u32,
    src_y0: u32,
    span_w: u32,
    span_h: u32,
    thr_lo: f32,
    thr_hi: f32,
) -> GpuResult<()> {
    use windows::Win32::Graphics::Direct3D11::D3D11_BOX;

    ctx.check_device_status()?;

    let dst_uav = dst
        .uav()
        .ok_or_else(|| GpuError::InvalidInput("dst thiếu UAV".into()))?;
    let mask_srv = mask
        .srv()
        .ok_or_else(|| GpuError::InvalidInput("mask thiếu SRV".into()))?;
    let clean_srv = match clean_plate {
        Some(cp) => Some(
            cp.srv()
                .ok_or_else(|| GpuError::InvalidInput("clean_plate thiếu SRV".into()))?,
        ),
        None => None,
    };

    let bg_patch = ctx.image(span_w, span_h, GpuFormat::Rgba8)?;
    let weight_tex = ctx.image(1, 1, GpuFormat::Rgba8)?;

    let force_clean = clean_srv.is_some() && thr_lo >= 1.0;

    // Cấp phát trước các tầng tháp Push & Pull từ pool VRAM (tối đa 12 tầng -> đủ khép mọi lỗ tới 4096x4096 về 1x1).
    let mut push_levels: Vec<GpuImage> = Vec::new();
    let mut pull_outputs: Vec<GpuImage> = Vec::new();
    if !force_clean {
        let mut lw = span_w;
        let mut lh = span_h;
        push_levels.push(ctx.image(lw, lh, GpuFormat::Rgba8)?);
        for _ in 0..12 {
            if lw <= 1 && lh <= 1 {
                break;
            }
            lw = lw.div_ceil(2).max(1);
            lh = lh.div_ceil(2).max(1);
            push_levels.push(ctx.image(lw, lh, GpuFormat::Rgba8)?);
        }
        // Pull đi ngược từ tầng thô (N-1) về tầng 0 -> cần N-1 ảnh đầu ra trung gian/cuối.
        for lvl in (0..push_levels.len().saturating_sub(1)).rev() {
            let fw = push_levels[lvl].width();
            let fh = push_levels[lvl].height();
            pull_outputs.push(ctx.image(fw, fh, GpuFormat::Rgba8)?);
        }
    }

    let bg_srv = bg_patch
        .srv()
        .ok_or_else(|| GpuError::Backend("bg_patch thiếu SRV".into()))?;
    let weight_uav = weight_tex
        .uav()
        .ok_or_else(|| GpuError::Backend("weight_tex thiếu UAV".into()))?;
    let weight_srv = weight_tex
        .srv()
        .ok_or_else(|| GpuError::Backend("weight_tex thiếu SRV".into()))?;

    let src_box = D3D11_BOX {
        left: dst_x0,
        top: dst_y0,
        front: 0,
        right: dst_x0 + span_w,
        bottom: dst_y0 + span_h,
        back: 1,
    };

    let _cmd = ctx.lock_cmd()?;
    let d3d = ctx.device_context();
    let shaders = ctx.shaders();

    unsafe {
        // 1. Chép vùng ROI hiện tại từ dst sang bg_patch
        d3d.CopySubresourceRegion(
            bg_patch.texture(),
            0,
            0,
            0,
            0,
            dst.texture(),
            0,
            Some(&src_box),
        );

        // 2. Đo MAD nền trên GPU -> ghi w_clean vào weight_tex (1x1)
        if let Some(c_srv) = clean_srv {
            let cb_mad = ctx.write_cbuffer(&EraseMadCB {
                span_w,
                span_h,
                has_clean: 1,
                src_x0,
                src_y0,
                thr_lo,
                thr_hi,
                pad0: 0,
            })?;
            d3d.CSSetShader(&shaders.erase_mad, None);
            d3d.CSSetConstantBuffers(0, Some(&[Some(cb_mad)]));
            d3d.CSSetShaderResources(
                0,
                Some(&[Some(bg_srv.clone()), Some(mask_srv.clone()), Some(c_srv.clone())]),
            );
            d3d.CSSetUnorderedAccessViews(0, 1, Some([Some(weight_uav.clone())].as_ptr()), None);
            d3d.Dispatch(1, 1, 1);
            d3d.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
            d3d.CSSetShaderResources(0, Some(&[None, None, None]));
        }

        // 3. Tháp Push-Pull (bỏ qua nếu force_clean == true vì w_clean = 1.0 tuyệt đối)
        if !force_clean {
            // Tầng 0: khởi tạo từ bg_patch + mask
            let p0_uav = push_levels[0]
                .uav()
                .ok_or_else(|| GpuError::Backend("push[0] thiếu UAV".into()))?;
            let cb0 = ctx.write_cbuffer(&ErasePushCB {
                src_w: span_w,
                src_h: span_h,
                dst_w: span_w,
                dst_h: span_h,
                mode: 0,
                mask_x0: src_x0,
                mask_y0: src_y0,
                pad0: 0,
            })?;
            d3d.CSSetShader(&shaders.erase_push, None);
            d3d.CSSetConstantBuffers(0, Some(&[Some(cb0)]));
            d3d.CSSetShaderResources(0, Some(&[Some(bg_srv.clone()), Some(mask_srv.clone())]));
            d3d.CSSetUnorderedAccessViews(0, 1, Some([Some(p0_uav.clone())].as_ptr()), None);
            d3d.Dispatch(span_w.div_ceil(16), span_h.div_ceil(16), 1);
            d3d.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
            d3d.CSSetShaderResources(0, Some(&[None, None]));

            // Các tầng thu nhỏ 1..N
            for i in 1..push_levels.len() {
                let prev = &push_levels[i - 1];
                let cur = &push_levels[i];
                let prev_srv = prev
                    .srv()
                    .ok_or_else(|| GpuError::Backend("push[prev] thiếu SRV".into()))?;
                let cur_uav = cur
                    .uav()
                    .ok_or_else(|| GpuError::Backend("push[cur] thiếu UAV".into()))?;
                let cb = ctx.write_cbuffer(&ErasePushCB {
                    src_w: prev.width(),
                    src_h: prev.height(),
                    dst_w: cur.width(),
                    dst_h: cur.height(),
                    mode: 1,
                    mask_x0: 0,
                    mask_y0: 0,
                    pad0: 0,
                })?;
                d3d.CSSetConstantBuffers(0, Some(&[Some(cb)]));
                d3d.CSSetShaderResources(0, Some(&[Some(prev_srv.clone()), None]));
                d3d.CSSetUnorderedAccessViews(0, 1, Some([Some(cur_uav.clone())].as_ptr()), None);
                d3d.Dispatch(cur.width().div_ceil(16), cur.height().div_ceil(16), 1);
                d3d.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
                d3d.CSSetShaderResources(0, Some(&[None, None]));
            }

            // Các tầng Pull ngược từ N-1 về 0
            d3d.CSSetShader(&shaders.erase_pull, None);
            let n = push_levels.len();
            for (step, fine_idx) in (0..n.saturating_sub(1)).rev().enumerate() {
                let coarse = if step == 0 {
                    &push_levels[n - 1]
                } else {
                    &pull_outputs[step - 1]
                };
                let fine = &push_levels[fine_idx];
                let out_img = &pull_outputs[step];
                let coarse_srv = coarse
                    .srv()
                    .ok_or_else(|| GpuError::Backend("pull coarse thiếu SRV".into()))?;
                let fine_srv = fine
                    .srv()
                    .ok_or_else(|| GpuError::Backend("pull fine thiếu SRV".into()))?;
                let out_uav = out_img
                    .uav()
                    .ok_or_else(|| GpuError::Backend("pull out thiếu UAV".into()))?;
                let cb = ctx.write_cbuffer(&ErasePullCB {
                    coarse_w: coarse.width(),
                    coarse_h: coarse.height(),
                    fine_w: fine.width(),
                    fine_h: fine.height(),
                })?;
                d3d.CSSetConstantBuffers(0, Some(&[Some(cb)]));
                d3d.CSSetShaderResources(
                    0,
                    Some(&[Some(coarse_srv.clone()), Some(fine_srv.clone())]),
                );
                d3d.CSSetUnorderedAccessViews(0, 1, Some([Some(out_uav.clone())].as_ptr()), None);
                d3d.Dispatch(fine.width().div_ceil(16), fine.height().div_ceil(16), 1);
                d3d.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
                d3d.CSSetShaderResources(0, Some(&[None, None]));
            }
        }

        // 4. Composite cuối lên dst
        let pull_final_srv = if force_clean {
            bg_srv
        } else if let Some(last_pull) = pull_outputs.last() {
            last_pull
                .srv()
                .ok_or_else(|| GpuError::Backend("pull_final thiếu SRV".into()))?
        } else {
            push_levels[0]
                .srv()
                .ok_or_else(|| GpuError::Backend("push[0] thiếu SRV".into()))?
        };
        let clean_or_dummy = clean_srv.unwrap_or(mask_srv);
        let cb_comp = ctx.write_cbuffer(&EraseCompositeCB {
            dst_x0,
            dst_y0,
            src_x0,
            src_y0,
            span_w,
            span_h,
            has_clean: u32::from(clean_srv.is_some()),
            pad0: 0,
        })?;
        d3d.CSSetShader(&shaders.erase_composite, None);
        d3d.CSSetConstantBuffers(0, Some(&[Some(cb_comp)]));
        d3d.CSSetShaderResources(
            0,
            Some(&[
                Some(bg_srv.clone()),
                Some(pull_final_srv.clone()),
                Some(mask_srv.clone()),
                Some(clean_or_dummy.clone()),
                Some(weight_srv.clone()),
            ]),
        );
        d3d.CSSetUnorderedAccessViews(0, 1, Some([Some(dst_uav.clone())].as_ptr()), None);
        d3d.Dispatch(span_w.div_ceil(16), span_h.div_ceil(16), 1);
        d3d.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
        d3d.CSSetShaderResources(0, Some(&[None, None, None, None, None]));
    }

    Ok(())
}
