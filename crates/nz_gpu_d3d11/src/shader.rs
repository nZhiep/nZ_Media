//! Nạp Compute Shader HLSL: ưu tiên DXBC biên dịch sẵn bằng `fxc.exe` (nhúng `include_bytes!`),
//! tự động dự phòng `D3DCompile` lúc chạy nếu máy build không có `fxc.exe`.

#[cfg(windows)]
use std::ffi::c_void;

#[cfg(windows)]
use windows::Win32::Graphics::Direct3D11::{ID3D11ComputeShader, ID3D11Device};

#[cfg(windows)]
use crate::error::{map_d3d_err, GpuError, GpuResult};

/// Chế độ biên dịch shader đang dùng cho binary hiện tại.
pub fn shader_compile_mode() -> &'static str {
    #[cfg(nz_precompiled_dxbc)]
    {
        "precompiled_dxbc"
    }
    #[cfg(not(nz_precompiled_dxbc))]
    {
        "runtime_d3dcompile"
    }
}

/// Tập Compute Shader đã nạp sẵn trên `ID3D11Device`.
#[cfg(windows)]
pub(crate) struct Shaders {
    pub copy: ID3D11ComputeShader,
    pub transform_bilinear: ID3D11ComputeShader,
    pub transform_lanczos: ID3D11ComputeShader,
    pub blend: ID3D11ComputeShader,
    pub color_point: ID3D11ComputeShader,
    pub overlay: ID3D11ComputeShader,
    pub blur_h: ID3D11ComputeShader,
    pub blur_v: ID3D11ComputeShader,
    pub rgba_to_nv12: ID3D11ComputeShader,
    pub nv12_to_rgba: ID3D11ComputeShader,
    pub erase_push: ID3D11ComputeShader,
    pub erase_pull: ID3D11ComputeShader,
    pub erase_mad: ID3D11ComputeShader,
    pub erase_composite: ID3D11ComputeShader,
    pub text_mask: ID3D11ComputeShader,
    pub mask_iou: ID3D11ComputeShader,
    pub zone_edge: ID3D11ComputeShader,
}

#[cfg(windows)]
macro_rules! load_shader {
    ($device:expr, $name:literal, $dxbc:literal, $hlsl:literal) => {{
        #[cfg(nz_precompiled_dxbc)]
        {
            const DXBC: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/", $dxbc));
            create_cs_from_dxbc($device, $name, DXBC)
        }
        #[cfg(not(nz_precompiled_dxbc))]
        {
            const HLSL: &str = include_str!(concat!("../shaders/", $hlsl));
            compile_cs_runtime($device, $name, HLSL, "cs_main")
        }
    }};
}

#[cfg(windows)]
impl Shaders {
    pub fn load_all(device: &ID3D11Device) -> GpuResult<Self> {
        Ok(Self {
            copy: load_shader!(device, "copy", "copy.dxbc", "copy.hlsl")?,
            transform_bilinear: load_shader!(
                device,
                "transform_bilinear",
                "transform_bilinear.dxbc",
                "transform_bilinear.hlsl"
            )?,
            transform_lanczos: load_shader!(
                device,
                "transform_lanczos",
                "transform_lanczos.dxbc",
                "transform_lanczos.hlsl"
            )?,
            blend: load_shader!(device, "blend", "blend.dxbc", "blend.hlsl")?,
            color_point: load_shader!(
                device,
                "color_point",
                "color_point.dxbc",
                "color_point.hlsl"
            )?,
            overlay: load_shader!(device, "overlay", "overlay.dxbc", "overlay.hlsl")?,
            blur_h: load_shader!(device, "blur_h", "blur_h.dxbc", "blur_h.hlsl")?,
            blur_v: load_shader!(device, "blur_v", "blur_v.dxbc", "blur_v.hlsl")?,
            rgba_to_nv12: load_shader!(
                device,
                "rgba_to_nv12",
                "rgba_to_nv12.dxbc",
                "rgba_to_nv12.hlsl"
            )?,
            nv12_to_rgba: load_shader!(
                device,
                "nv12_to_rgba",
                "nv12_to_rgba.dxbc",
                "nv12_to_rgba.hlsl"
            )?,
            erase_push: load_shader!(
                device,
                "erase_push",
                "erase_push.dxbc",
                "erase_push.hlsl"
            )?,
            erase_pull: load_shader!(
                device,
                "erase_pull",
                "erase_pull.dxbc",
                "erase_pull.hlsl"
            )?,
            erase_mad: load_shader!(
                device,
                "erase_mad",
                "erase_mad.dxbc",
                "erase_mad.hlsl"
            )?,
            erase_composite: load_shader!(
                device,
                "erase_composite",
                "erase_composite.dxbc",
                "erase_composite.hlsl"
            )?,
            text_mask: load_shader!(
                device,
                "text_mask",
                "text_mask.dxbc",
                "text_mask.hlsl"
            )?,
            mask_iou: load_shader!(
                device,
                "mask_iou",
                "mask_iou.dxbc",
                "mask_iou.hlsl"
            )?,
            zone_edge: load_shader!(
                device,
                "zone_edge",
                "zone_edge.dxbc",
                "zone_edge.hlsl"
            )?,
        })
    }
}

#[cfg(windows)]
pub(crate) fn create_cs_from_dxbc(
    device: &ID3D11Device,
    name: &str,
    bytecode: &[u8],
) -> GpuResult<ID3D11ComputeShader> {
    let mut cs: Option<ID3D11ComputeShader> = None;
    unsafe {
        device
            .CreateComputeShader(bytecode, None, Some(&mut cs))
            .map_err(|e| map_d3d_err(Some(device), &format!("CreateComputeShader({name})"), e))?;
    }
    cs.ok_or_else(|| GpuError::Shader(format!("CreateComputeShader({name}) trả về null")))
}

#[cfg(windows)]
#[allow(dead_code)]
pub(crate) fn compile_cs_runtime(
    device: &ID3D11Device,
    name: &str,
    hlsl: &str,
    entry: &str,
) -> GpuResult<ID3D11ComputeShader> {
    use windows::core::PCSTR;
    use windows::Win32::Graphics::Direct3D::Fxc::D3DCompile;
    use windows::Win32::Graphics::Direct3D::ID3DBlob;

    let entry_c = std::ffi::CString::new(entry)
        .map_err(|e| GpuError::Shader(format!("entry không hợp lệ: {e}")))?;
    let target_c = std::ffi::CString::new("cs_5_0").unwrap();

    let mut code: Option<ID3DBlob> = None;
    let mut errs: Option<ID3DBlob> = None;
    unsafe {
        let res = D3DCompile(
            hlsl.as_ptr().cast::<c_void>(),
            hlsl.len(),
            PCSTR::null(),
            None,
            None,
            PCSTR(entry_c.as_ptr().cast()),
            PCSTR(target_c.as_ptr().cast()),
            0,
            0,
            &mut code,
            Some(&mut errs),
        );
        if let Err(e) = res {
            let detail = errs
                .map(|b| {
                    let s = std::slice::from_raw_parts(
                        b.GetBufferPointer().cast::<u8>(),
                        b.GetBufferSize(),
                    );
                    String::from_utf8_lossy(s).into_owned()
                })
                .unwrap_or_default();
            return Err(GpuError::Shader(format!(
                "D3DCompile({name}/{entry}) thất bại: {e}\n{detail}"
            )));
        }
        let blob = code.ok_or_else(|| GpuError::Shader(format!("D3DCompile({name}) blob null")))?;
        let bytecode = std::slice::from_raw_parts(
            blob.GetBufferPointer().cast::<u8>(),
            blob.GetBufferSize(),
        );
        create_cs_from_dxbc(device, name, bytecode)
    }
}
