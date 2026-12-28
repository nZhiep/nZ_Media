//! Kernel GPU phục vụ quét chữ (`text_mask`, `mask_iou`, `zone_edge`, `download_roi`).

use nz_core::Frame;

use crate::context::GpuContext;
use crate::error::{GpuError, GpuResult};
use crate::pool::GpuImage;
use crate::types::GpuFormat;

#[derive(Debug, Clone, Copy)]
pub struct ZoneEdgeMetrics {
    pub edge_ratio: f32,
    pub ref_diff_255: f32,
    pub ref_keep_grad: f32,
    pub has_ref_strokes: bool,
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy)]
struct TextMaskCB {
    width: u32,
    height: u32,
    _pad0: u32,
    _pad1: u32,
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy)]
struct MaskIouCB {
    x0: u32,
    y0: u32,
    w: u32,
    h: u32,
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy)]
struct ZoneEdgeCB {
    x0: u32,
    y0: u32,
    w: u32,
    h: u32,
    has_ref: u32,
    ref_x0: u32,
    ref_y0: u32,
    _pad0: u32,
}

/// Tạo mặt nạ hạt giống chữ chồng (`text_mask.hlsl`) từ ảnh `src` (`Rgba8`) sang `dst` (`Rgba8`).
pub fn text_mask(ctx: &GpuContext, src: &GpuImage, dst: &GpuImage) -> GpuResult<()> {
    if src.format() != GpuFormat::Rgba8 || dst.format() != GpuFormat::Rgba8 {
        return Err(GpuError::InvalidInput("text_mask yêu cầu Rgba8".into()));
    }
    if src.width() != dst.width() || src.height() != dst.height() {
        return Err(GpuError::InvalidInput("text_mask: src và dst phải cùng kích thước".into()));
    }
    if src.same_resource(dst) {
        return Err(GpuError::InvalidInput("text_mask không cho phép src == dst".into()));
    }
    #[cfg(windows)]
    {
        ctx.check_device_status()?;
        let srv = src.srv().ok_or_else(|| GpuError::InvalidInput("src thiếu SRV".into()))?;
        let uav = dst.uav().ok_or_else(|| GpuError::InvalidInput("dst thiếu UAV".into()))?;
        let _cmd = ctx.lock_cmd()?;
        let d3d = ctx.device_context();
        let cb = ctx.write_cbuffer(&TextMaskCB {
            width: src.width(),
            height: src.height(),
            _pad0: 0,
            _pad1: 0,
        })?;
        unsafe {
            d3d.CSSetShader(&ctx.shaders().text_mask, None);
            d3d.CSSetConstantBuffers(0, Some(&[Some(cb)]));
            d3d.CSSetShaderResources(0, Some(&[Some(srv.clone())]));
            d3d.CSSetUnorderedAccessViews(0, 1, Some([Some(uav.clone())].as_ptr()), None);
            d3d.Dispatch(src.width().div_ceil(16), src.height().div_ceil(16), 1);
            d3d.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
            d3d.CSSetShaderResources(0, Some(&[None]));
        }
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, src, dst);
        Err(GpuError::Unsupported("chỉ hỗ trợ Windows".into()))
    }
}

/// Tính `(iou, has_union)` giữa 2 `text_mask` trong hình chữ nhật `(x0, y0, w, h)` trên GPU.
pub fn mask_iou(
    ctx: &GpuContext,
    a: &GpuImage,
    b: &GpuImage,
    x0: u32,
    y0: u32,
    w: u32,
    h: u32,
) -> GpuResult<(f32, bool)> {
    if a.format() != GpuFormat::Rgba8 || b.format() != GpuFormat::Rgba8 {
        return Err(GpuError::InvalidInput("mask_iou yêu cầu Rgba8".into()));
    }
    if x0 + w > a.width() || y0 + h > a.height() || x0 + w > b.width() || y0 + h > b.height() {
        return Err(GpuError::InvalidInput("mask_iou: vùng cắt vượt kích thước ảnh".into()));
    }
    if w == 0 || h == 0 {
        return Ok((0.0, false));
    }
    #[cfg(windows)]
    {
        ctx.check_device_status()?;
        let a_srv = a.srv().ok_or_else(|| GpuError::InvalidInput("a thiếu SRV".into()))?;
        let b_srv = b.srv().ok_or_else(|| GpuError::InvalidInput("b thiếu SRV".into()))?;
        let out = ctx.image(1, 1, GpuFormat::Rgba8)?;
        let out_uav = out.uav().ok_or_else(|| GpuError::Backend("out thiếu UAV".into()))?;
        {
            let _cmd = ctx.lock_cmd()?;
            let d3d = ctx.device_context();
            let cb = ctx.write_cbuffer(&MaskIouCB { x0, y0, w, h })?;
            unsafe {
                d3d.CSSetShader(&ctx.shaders().mask_iou, None);
                d3d.CSSetConstantBuffers(0, Some(&[Some(cb)]));
                d3d.CSSetShaderResources(0, Some(&[Some(a_srv.clone()), Some(b_srv.clone())]));
                d3d.CSSetUnorderedAccessViews(0, 1, Some([Some(out_uav.clone())].as_ptr()), None);
                d3d.Dispatch(1, 1, 1);
                d3d.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
                d3d.CSSetShaderResources(0, Some(&[None, None]));
            }
        }
        let px = ctx.download(&out)?;
        let d = px.data();
        let iou = d[0] as f32 / 255.0;
        let has_union = d[1] > 127;
        Ok((iou, has_union))
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, a, b, x0, y0, w, h);
        Err(GpuError::Unsupported("chỉ hỗ trợ Windows".into()))
    }
}

/// Đo mật độ nét biên và độ khớp với khung mẫu `ref_img` (nếu có) trong vùng `(x0, y0, w, h)` trên GPU.
/// Khi truyền `ref_img`, `ref_img` có thể là ảnh ROI có kích thước `(w, h)` (tức góc `(0, 0)`).
pub fn zone_edge(
    ctx: &GpuContext,
    cur: &GpuImage,
    ref_img: Option<&GpuImage>,
    x0: u32,
    y0: u32,
    w: u32,
    h: u32,
) -> GpuResult<ZoneEdgeMetrics> {
    if cur.format() != GpuFormat::Rgba8 {
        return Err(GpuError::InvalidInput("zone_edge yêu cầu cur Rgba8".into()));
    }
    if x0 + w > cur.width() || y0 + h > cur.height() {
        return Err(GpuError::InvalidInput("zone_edge: vùng vượt kích thước cur".into()));
    }
    if w == 0 || h == 0 {
        return Ok(ZoneEdgeMetrics {
            edge_ratio: 0.0,
            ref_diff_255: 0.0,
            ref_keep_grad: 0.0,
            has_ref_strokes: false,
        });
    }
    #[cfg(windows)]
    {
        ctx.check_device_status()?;
        let cur_srv = cur.srv().ok_or_else(|| GpuError::InvalidInput("cur thiếu SRV".into()))?;
        let (has_ref, ref_srv, rx0, ry0) = match ref_img {
            Some(r) => {
                if r.format() != GpuFormat::Rgba8 {
                    return Err(GpuError::InvalidInput("zone_edge yêu cầu ref_img Rgba8".into()));
                }
                let (rx, ry) = if r.width() == cur.width() && r.height() == cur.height() {
                    (x0, y0)
                } else if r.width() >= w && r.height() >= h {
                    (0, 0)
                } else {
                    return Err(GpuError::InvalidInput("ref_img nhỏ hơn vùng zone".into()));
                };
                (
                    1u32,
                    r.srv().ok_or_else(|| GpuError::InvalidInput("ref_img thiếu SRV".into()))?,
                    rx,
                    ry,
                )
            }
            None => (0u32, cur_srv, 0u32, 0u32),
        };
        let out = ctx.image(1, 1, GpuFormat::Rgba8)?;
        let out_uav = out.uav().ok_or_else(|| GpuError::Backend("out thiếu UAV".into()))?;
        {
            let _cmd = ctx.lock_cmd()?;
            let d3d = ctx.device_context();
            let cb = ctx.write_cbuffer(&ZoneEdgeCB {
                x0,
                y0,
                w,
                h,
                has_ref,
                ref_x0: rx0,
                ref_y0: ry0,
                _pad0: 0,
            })?;
            unsafe {
                d3d.CSSetShader(&ctx.shaders().zone_edge, None);
                d3d.CSSetConstantBuffers(0, Some(&[Some(cb)]));
                d3d.CSSetShaderResources(0, Some(&[Some(cur_srv.clone()), Some(ref_srv.clone())]));
                d3d.CSSetUnorderedAccessViews(0, 1, Some([Some(out_uav.clone())].as_ptr()), None);
                d3d.Dispatch(1, 1, 1);
                d3d.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
                d3d.CSSetShaderResources(0, Some(&[None, None]));
            }
        }
        let px = ctx.download(&out)?;
        let d = px.data();
        Ok(ZoneEdgeMetrics {
            edge_ratio: d[0] as f32 / 255.0,
            ref_diff_255: d[1] as f32,
            ref_keep_grad: d[2] as f32 / 255.0,
            has_ref_strokes: d[3] > 127,
        })
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, cur, ref_img, x0, y0, w, h);
        Err(GpuError::Unsupported("chỉ hỗ trợ Windows".into()))
    }
}

/// Cắt một vùng nhỏ `(x, y, w, h)` trên VRAM rồi chỉ tải vùng nhỏ đó về CPU (giảm băng thông PCIe 10–100×).
pub fn download_roi(
    ctx: &GpuContext,
    src: &GpuImage,
    x: u32,
    y: u32,
    w: u32,
    h: u32,
) -> GpuResult<Frame> {
    if src.format() != GpuFormat::Rgba8 {
        return Err(GpuError::InvalidInput("download_roi yêu cầu Rgba8".into()));
    }
    if w == 0 || h == 0 || x + w > src.width() || y + h > src.height() {
        return Err(GpuError::InvalidInput("download_roi: vùng cắt không hợp lệ".into()));
    }
    #[cfg(windows)]
    {
        use windows::Win32::Graphics::Direct3D11::D3D11_BOX;

        ctx.check_device_status()?;
        let patch = ctx.image(w, h, GpuFormat::Rgba8)?;
        {
            let _cmd = ctx.lock_cmd()?;
            let d3d = ctx.device_context();
            let src_box = D3D11_BOX {
                left: x,
                top: y,
                front: 0,
                right: x + w,
                bottom: y + h,
                back: 1,
            };
            unsafe {
                d3d.CopySubresourceRegion(
                    patch.texture(),
                    0,
                    0,
                    0,
                    0,
                    src.texture(),
                    0,
                    Some(&src_box),
                );
            }
        }
        ctx.download(&patch)
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, src, x, y, w, h);
        Err(GpuError::Unsupported("chỉ hỗ trợ Windows".into()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::GpuOptions;

    fn make_test_frame() -> Frame {
        let mut f = Frame::new(64, 48).unwrap();
        for px in f.data_mut().as_chunks_mut::<4>().0 {
            px.copy_from_slice(&[30, 30, 30, 255]);
        }
        for y in 16..28u32 {
            for x in 14..50u32 {
                let is_border = y == 16 || y == 27 || x == 14 || x == 49;
                let v = if is_border { 10 } else { 240 };
                let off = ((y * 64 + x) * 4) as usize;
                f.data_mut()[off..off + 4].copy_from_slice(&[v, v, v, 255]);
            }
        }
        f
    }

    #[test]
    fn text_mask_iou_zone_edge_and_download_roi_work() {
        let Ok(ctx) = GpuContext::new(GpuOptions::default()) else { return; };
        let g_src = ctx.upload(&make_test_frame()).unwrap();
        let g_mask = ctx.image(64, 48, GpuFormat::Rgba8).unwrap();
        text_mask(&ctx, &g_src, &g_mask).unwrap();
        let (iou, has_u) = mask_iou(&ctx, &g_mask, &g_mask, 0, 0, 64, 48).unwrap();
        assert!(has_u);
        assert!(iou > 0.98, "iou={iou}");

        let zm = zone_edge(&ctx, &g_src, Some(&g_src), 10, 12, 44, 20).unwrap();
        assert!(zm.edge_ratio > 0.05);
        assert!(zm.has_ref_strokes);
        assert!(zm.ref_diff_255 < 2.0);
        assert!(zm.ref_keep_grad > 0.95);

        let roi = download_roi(&ctx, &g_src, 14, 16, 10, 8).unwrap();
        assert_eq!((roi.width(), roi.height()), (10, 8));
        assert_eq!(roi.data()[0], 10);
        let _ = ctx.wait_idle();
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
}
