//! Kernel 6: `rgba_to_nv12` & `nv12_to_rgba` (BT.709/BT.601, Limited/Full) theo quyết định chốt ở `gpu-0-spike`.
//!
//! - `rgba_to_nv12`: ưu tiên phương án 1B (CS UAV tách `R8_UNORM` + `R8G8_UNORM` trực tiếp trên NV12);
//!   tự động dự phòng phương án 1C (`ID3D11VideoContext::VideoProcessorBlt`) khi GPU không hỗ trợ UAV trên NV12.
//! - `nv12_to_rgba`: đọc 2 SRV (`R8_UNORM` + `R8G8_UNORM`) -> Compute Shader xuất `Rgba8`.

use crate::context::GpuContext;
use crate::error::{GpuError, GpuResult};
use crate::pool::GpuImage;
use crate::types::GpuFormat;

/// Không gian màu YUV cho `nv12_to_rgba_with`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum YuvColorSpace {
    #[default]
    Bt709Limited,
    Bt601Limited,
    Bt709Full,
    Bt601Full,
}

/// Chuyển `src_rgba` (`GpuFormat::Rgba8`) sang `dst_nv12` (`GpuFormat::Nv12`, BT.709 limited 16-235).
///
/// Tự động chọn CS UAV tách `R8_UNORM` + `R8G8_UNORM` (phương án chính 1B) hoặc
/// `VideoProcessorBlt` (phương án dự phòng 1C) tùy theo khả năng của GPU.
pub fn rgba_to_nv12(
    ctx: &GpuContext,
    src_rgba: &GpuImage,
    dst_nv12: &GpuImage,
) -> GpuResult<()> {
    if src_rgba.format() != GpuFormat::Rgba8 || dst_nv12.format() != GpuFormat::Nv12 {
        return Err(GpuError::InvalidInput(
            "rgba_to_nv12 yêu cầu src=Rgba8 và dst=Nv12".into(),
        ));
    }
    if src_rgba.width() != dst_nv12.width() || src_rgba.height() != dst_nv12.height() {
        return Err(GpuError::InvalidInput(format!(
            "rgba_to_nv12 yêu cầu cùng kích thước: src {}x{}, dst {}x{}",
            src_rgba.width(),
            src_rgba.height(),
            dst_nv12.width(),
            dst_nv12.height()
        )));
    }

    #[cfg(windows)]
    {
        if dst_nv12.nv12_uavs().is_some() {
            dispatch_rgba_to_nv12_cs(ctx, src_rgba, dst_nv12)
        } else {
            dispatch_rgba_to_nv12_vp(ctx, src_rgba, dst_nv12)
        }
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, src_rgba, dst_nv12);
        Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
    }
}

/// Chuyển `src_nv12` (`GpuFormat::Nv12`, mặc định BT.709 limited) sang `dst_rgba` (`GpuFormat::Rgba8`).
pub fn nv12_to_rgba(
    ctx: &GpuContext,
    src_nv12: &GpuImage,
    dst_rgba: &GpuImage,
) -> GpuResult<()> {
    nv12_to_rgba_with(ctx, src_nv12, dst_rgba, YuvColorSpace::Bt709Limited)
}

/// Chuyển `src_nv12` (`GpuFormat::Nv12`) sang `dst_rgba` (`GpuFormat::Rgba8`) với không gian màu tùy chọn.
pub fn nv12_to_rgba_with(
    ctx: &GpuContext,
    src_nv12: &GpuImage,
    dst_rgba: &GpuImage,
    color_space: YuvColorSpace,
) -> GpuResult<()> {
    if src_nv12.format() != GpuFormat::Nv12 || dst_rgba.format() != GpuFormat::Rgba8 {
        return Err(GpuError::InvalidInput(
            "nv12_to_rgba yêu cầu src=Nv12 và dst=Rgba8".into(),
        ));
    }
    if src_nv12.width() != dst_rgba.width() || src_nv12.height() != dst_rgba.height() {
        return Err(GpuError::InvalidInput(format!(
            "nv12_to_rgba yêu cầu cùng kích thước: src {}x{}, dst {}x{}",
            src_nv12.width(),
            src_nv12.height(),
            dst_rgba.width(),
            dst_rgba.height()
        )));
    }

    #[cfg(windows)]
    {
        dispatch_nv12_to_rgba_cs(ctx, src_nv12, dst_rgba, color_space)
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, src_nv12, dst_rgba, color_space);
        Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
    }
}

/// Sao chép một lát cắt (`subresource_idx`) từ texture giải mã phần cứng (thường là texture array,
/// có đệm macroblock 16px, thiếu cờ SRV) sang `dst_nv12` (`GpuFormat::Nv12`, có SRV để chạy `nv12_to_rgba`).
#[cfg(windows)]
pub fn copy_nv12_subresource(
    ctx: &GpuContext,
    src_tex: &windows::Win32::Graphics::Direct3D11::ID3D11Texture2D,
    subresource_idx: u32,
    dst_nv12: &GpuImage,
) -> GpuResult<()> {
    use windows::Win32::Graphics::Direct3D11::D3D11_BOX;

    if dst_nv12.format() != GpuFormat::Nv12 {
        return Err(GpuError::InvalidInput(
            "copy_nv12_subresource yêu cầu dst=Nv12".into(),
        ));
    }
    ctx.check_device_status()?;

    let src_box = D3D11_BOX {
        left: 0,
        top: 0,
        front: 0,
        right: dst_nv12.width(),
        bottom: dst_nv12.height(),
        back: 1,
    };
    let _cmd = ctx.lock_cmd()?;
    unsafe {
        ctx.device_context().CopySubresourceRegion(
            dst_nv12.texture(),
            0,
            0,
            0,
            0,
            src_tex,
            subresource_idx,
            Some(&src_box),
        );
    }
    Ok(())
}

/// Tải dữ liệu NV12 (`Y` kế tiếp `UV`, kích thước `w*h*3/2`) từ `GpuImage(Nv12)` về RAM (chủ yếu cho test).
pub fn download_nv12(ctx: &GpuContext, image: &GpuImage) -> GpuResult<Vec<u8>> {
    if image.format() != GpuFormat::Nv12 {
        return Err(GpuError::InvalidInput(
            "download_nv12 chỉ hỗ trợ GpuFormat::Nv12".into(),
        ));
    }
    #[cfg(windows)]
    {
        use windows::Win32::Graphics::Direct3D11::{
            ID3D11Texture2D, D3D11_CPU_ACCESS_READ, D3D11_MAPPED_SUBRESOURCE, D3D11_MAP_READ,
            D3D11_TEXTURE2D_DESC, D3D11_USAGE_STAGING,
        };
        use windows::Win32::Graphics::Dxgi::Common::{DXGI_FORMAT_NV12, DXGI_SAMPLE_DESC};

        use crate::error::map_d3d_err;

        ctx.check_device_status()?;
        let w = image.width();
        let h = image.height();
        let desc = D3D11_TEXTURE2D_DESC {
            Width: w,
            Height: h,
            MipLevels: 1,
            ArraySize: 1,
            Format: DXGI_FORMAT_NV12,
            SampleDesc: DXGI_SAMPLE_DESC {
                Count: 1,
                Quality: 0,
            },
            Usage: D3D11_USAGE_STAGING,
            BindFlags: 0,
            CPUAccessFlags: D3D11_CPU_ACCESS_READ.0 as u32,
            MiscFlags: 0,
        };
        let mut staging: Option<ID3D11Texture2D> = None;
        unsafe {
            ctx.device()
                .CreateTexture2D(&desc, None, Some(&mut staging))
                .map_err(|e| map_d3d_err(Some(ctx.device()), "CreateTexture2D(staging NV12)", e))?;
        }
        let staging = staging.ok_or_else(|| GpuError::Backend("staging NV12 null".into()))?;
        let _cmd = ctx.lock_cmd()?;
        unsafe {
            ctx.device_context().CopyResource(&staging, image.texture());
        }
        let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
        unsafe {
            ctx.device_context()
                .Map(&staging, 0, D3D11_MAP_READ, 0, Some(&mut mapped))
                .map_err(|e| map_d3d_err(Some(ctx.device()), "Map(staging NV12)", e))?;
        }
        let wu = w as usize;
        let hu = h as usize;
        let pitch = mapped.RowPitch as usize;
        let total_rows = hu + hu / 2;
        let mut out = vec![0u8; wu * total_rows];
        unsafe {
            let src_bytes =
                std::slice::from_raw_parts(mapped.pData.cast::<u8>(), pitch * total_rows);
            for row in 0..total_rows {
                out[row * wu..(row + 1) * wu]
                    .copy_from_slice(&src_bytes[row * pitch..row * pitch + wu]);
            }
            ctx.device_context().Unmap(&staging, 0);
        }
        Ok(out)
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, image);
        Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
    }
}

/// Nạp bộ đệm NV12 liên tiếp (`w*h*3/2`) từ RAM lên `GpuImage(Nv12)` (chủ yếu cho test).
pub fn upload_nv12(ctx: &GpuContext, width: u32, height: u32, data: &[u8]) -> GpuResult<GpuImage> {
    if !width.is_multiple_of(2) || !height.is_multiple_of(2) {
        return Err(GpuError::InvalidInput(format!(
            "upload_nv12 yêu cầu kích thước chẵn, nhận {width}x{height}"
        )));
    }
    let expected = (width as usize) * (height as usize) * 3 / 2;
    if data.len() < expected {
        return Err(GpuError::InvalidInput(format!(
            "dữ liệu NV12 quá ngắn: nhận {}, cần {expected}",
            data.len()
        )));
    }
    #[cfg(windows)]
    {
        use std::ffi::c_void;

        let img = ctx.image(width, height, GpuFormat::Nv12)?;
        {
            let _cmd = ctx.lock_cmd()?;
            unsafe {
                ctx.device_context().UpdateSubresource(
                    img.texture(),
                    0,
                    None,
                    data.as_ptr().cast::<c_void>(),
                    width,
                    0,
                );
            }
        }
        ctx.check_device_status()?;
        Ok(img)
    }
    #[cfg(not(windows))]
    {
        let _ = (ctx, width, height, data);
        Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
    }
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy)]
struct Nv12CB {
    width: u32,
    height: u32,
    color_space: u32,
    pad0: u32,
}

#[cfg(windows)]
fn dispatch_rgba_to_nv12_cs(
    ctx: &GpuContext,
    src_rgba: &GpuImage,
    dst_nv12: &GpuImage,
) -> GpuResult<()> {
    ctx.check_device_status()?;

    let src_srv = src_rgba
        .srv()
        .ok_or_else(|| GpuError::InvalidInput("src_rgba thiếu SRV".into()))?;
    let (uav_y, uav_uv) = dst_nv12
        .nv12_uavs()
        .ok_or_else(|| GpuError::Unsupported("dst_nv12 không có UAV".into()))?;

    let w = src_rgba.width();
    let h = src_rgba.height();
    let _cmd = ctx.lock_cmd()?;
    let cb = ctx.write_cbuffer(&Nv12CB {
        width: w,
        height: h,
        color_space: 0,
        pad0: 0,
    })?;
    let d3d_ctx = ctx.device_context();
    let gx = (w / 2).div_ceil(8);
    let gy = (h / 2).div_ceil(8);

    unsafe {
        d3d_ctx.CSSetShader(&ctx.shaders().rgba_to_nv12, None);
        d3d_ctx.CSSetConstantBuffers(0, Some(&[Some(cb)]));
        d3d_ctx.CSSetShaderResources(0, Some(&[Some(src_srv.clone())]));
        d3d_ctx.CSSetUnorderedAccessViews(
            0,
            2,
            Some([Some(uav_y.clone()), Some(uav_uv.clone())].as_ptr()),
            None,
        );
        d3d_ctx.Dispatch(gx, gy, 1);
        d3d_ctx.CSSetUnorderedAccessViews(0, 2, Some([None, None].as_ptr()), None);
        d3d_ctx.CSSetShaderResources(0, Some(&[None]));
    }
    Ok(())
}

/// Phương án dự phòng 1C: `ID3D11VideoContext::VideoProcessorBlt` (RGBA8 -> NV12 BT.709 limited)
/// cho GPU cũ/AMD không hỗ trợ UAV trên `DXGI_FORMAT_NV12`.
#[cfg(windows)]
fn dispatch_rgba_to_nv12_vp(
    ctx: &GpuContext,
    src_rgba: &GpuImage,
    dst_nv12: &GpuImage,
) -> GpuResult<()> {
    use windows::core::Interface;
    use windows::Win32::Foundation::RECT;
    use windows::Win32::Graphics::Direct3D11::{
        ID3D11VideoContext, ID3D11VideoContext1, ID3D11VideoDevice,
        D3D11_TEX2D_VPIV, D3D11_TEX2D_VPOV, D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE,
        D3D11_VIDEO_PROCESSOR_COLOR_SPACE, D3D11_VIDEO_PROCESSOR_CONTENT_DESC,
        D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC, D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC_0,
        D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC, D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC_0,
        D3D11_VIDEO_PROCESSOR_STREAM, D3D11_VIDEO_USAGE_PLAYBACK_NORMAL,
        D3D11_VPIV_DIMENSION_TEXTURE2D, D3D11_VPOV_DIMENSION_TEXTURE2D,
    };
    use windows::Win32::Graphics::Dxgi::Common::{
        DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709, DXGI_COLOR_SPACE_YCBCR_STUDIO_G22_LEFT_P709,
        DXGI_RATIONAL,
    };

    use crate::error::map_d3d_err;

    ctx.check_device_status()?;
    let w = src_rgba.width();
    let h = src_rgba.height();

    let vdev: ID3D11VideoDevice = ctx
        .device()
        .cast()
        .map_err(|e| map_d3d_err(Some(ctx.device()), "cast ID3D11VideoDevice", e))?;
    let vctx: ID3D11VideoContext = ctx
        .device_context()
        .cast()
        .map_err(|e| map_d3d_err(Some(ctx.device()), "cast ID3D11VideoContext", e))?;

    let content = D3D11_VIDEO_PROCESSOR_CONTENT_DESC {
        InputFrameFormat: D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE,
        InputFrameRate: DXGI_RATIONAL {
            Numerator: 60,
            Denominator: 1,
        },
        InputWidth: w,
        InputHeight: h,
        OutputFrameRate: DXGI_RATIONAL {
            Numerator: 60,
            Denominator: 1,
        },
        OutputWidth: w,
        OutputHeight: h,
        Usage: D3D11_VIDEO_USAGE_PLAYBACK_NORMAL,
    };

    unsafe {
        let vp_enum = vdev
            .CreateVideoProcessorEnumerator(&content)
            .map_err(|e| map_d3d_err(Some(ctx.device()), "CreateVideoProcessorEnumerator", e))?;
        let vp = vdev
            .CreateVideoProcessor(&vp_enum, 0)
            .map_err(|e| map_d3d_err(Some(ctx.device()), "CreateVideoProcessor", e))?;

        let _cmd = ctx.lock_cmd()?;
        if let Ok(vctx1) = ctx.device_context().cast::<ID3D11VideoContext1>() {
            vctx1.VideoProcessorSetStreamColorSpace1(
                &vp,
                0,
                DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709,
            );
            vctx1.VideoProcessorSetOutputColorSpace1(
                &vp,
                DXGI_COLOR_SPACE_YCBCR_STUDIO_G22_LEFT_P709,
            );
        } else {
            let in_cs = D3D11_VIDEO_PROCESSOR_COLOR_SPACE {
                _bitfield: (1 << 2) | (1 << 3),
            };
            let out_cs = D3D11_VIDEO_PROCESSOR_COLOR_SPACE {
                _bitfield: (1 << 2) | (1 << 4),
            };
            vctx.VideoProcessorSetStreamColorSpace(&vp, 0, &in_cs);
            vctx.VideoProcessorSetOutputColorSpace(&vp, &out_cs);
        }

        let rect = RECT {
            left: 0,
            top: 0,
            right: w as i32,
            bottom: h as i32,
        };
        vctx.VideoProcessorSetStreamSourceRect(&vp, 0, true, Some(&rect));
        vctx.VideoProcessorSetStreamDestRect(&vp, 0, true, Some(&rect));
        vctx.VideoProcessorSetOutputTargetRect(&vp, true, Some(&rect));

        let in_desc = D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC {
            FourCC: 0,
            ViewDimension: D3D11_VPIV_DIMENSION_TEXTURE2D,
            Anonymous: D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC_0 {
                Texture2D: D3D11_TEX2D_VPIV {
                    MipSlice: 0,
                    ArraySlice: 0,
                },
            },
        };
        let mut iv = None;
        vdev.CreateVideoProcessorInputView(src_rgba.texture(), &vp_enum, &in_desc, Some(&mut iv))
            .map_err(|e| map_d3d_err(Some(ctx.device()), "CreateVideoProcessorInputView", e))?;

        let out_desc = D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC {
            ViewDimension: D3D11_VPOV_DIMENSION_TEXTURE2D,
            Anonymous: D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC_0 {
                Texture2D: D3D11_TEX2D_VPOV { MipSlice: 0 },
            },
        };
        let mut ov = None;
        vdev.CreateVideoProcessorOutputView(dst_nv12.texture(), &vp_enum, &out_desc, Some(&mut ov))
            .map_err(|e| map_d3d_err(Some(ctx.device()), "CreateVideoProcessorOutputView", e))?;

        let mut stream = D3D11_VIDEO_PROCESSOR_STREAM {
            Enable: true.into(),
            pInputSurface: std::mem::ManuallyDrop::new(iv),
            ..Default::default()
        };
        let res = vctx
            .VideoProcessorBlt(&vp, ov.as_ref().unwrap(), 0, &[stream.clone()])
            .map_err(|e| map_d3d_err(Some(ctx.device()), "VideoProcessorBlt", e));
        std::mem::ManuallyDrop::drop(&mut stream.pInputSurface);
        res
    }
}

#[cfg(windows)]
fn dispatch_nv12_to_rgba_cs(
    ctx: &GpuContext,
    src_nv12: &GpuImage,
    dst_rgba: &GpuImage,
    color_space: YuvColorSpace,
) -> GpuResult<()> {
    ctx.check_device_status()?;

    let (srv_y, srv_uv) = src_nv12
        .nv12_srvs()
        .ok_or_else(|| GpuError::InvalidInput("src_nv12 thiếu SRV".into()))?;
    let dst_uav = dst_rgba
        .uav()
        .ok_or_else(|| GpuError::InvalidInput("dst_rgba thiếu UAV".into()))?;

    let w = src_nv12.width();
    let h = src_nv12.height();
    let cs_id = match color_space {
        YuvColorSpace::Bt709Limited => 0,
        YuvColorSpace::Bt601Limited => 1,
        YuvColorSpace::Bt709Full => 2,
        YuvColorSpace::Bt601Full => 3,
    };

    let _cmd = ctx.lock_cmd()?;
    let cb = ctx.write_cbuffer(&Nv12CB {
        width: w,
        height: h,
        color_space: cs_id,
        pad0: 0,
    })?;
    let d3d_ctx = ctx.device_context();
    let gx = w.div_ceil(16);
    let gy = h.div_ceil(16);

    unsafe {
        d3d_ctx.CSSetShader(&ctx.shaders().nv12_to_rgba, None);
        d3d_ctx.CSSetConstantBuffers(0, Some(&[Some(cb)]));
        d3d_ctx.CSSetShaderResources(0, Some(&[Some(srv_y.clone()), Some(srv_uv.clone())]));
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([Some(dst_uav.clone())].as_ptr()), None);
        d3d_ctx.Dispatch(gx, gy, 1);
        d3d_ctx.CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
        d3d_ctx.CSSetShaderResources(0, Some(&[None, None]));
    }
    Ok(())
}
