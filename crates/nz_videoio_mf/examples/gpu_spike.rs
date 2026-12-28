//! Spike GPU cho `viec/gpu-0-spike`:
//! 1. In báo cáo `gpu-info` (DXGI adapter, D3D11 features, NV12 format support, MFT phần cứng).
//! 2. Spike NV12 ghi (1080x1920 & 3840x2160): thử UAV trực tiếp NV12, UAV tách R8+R8G8 trên NV12,
//!    và `ID3D11VideoContext::VideoProcessorBlt`, đo GPU ms + wall ms + độ lệch màu so với CPU BT.709.
//! 3. Spike texture giải mã phần cứng (`IMFSourceReader` + `MF_SOURCE_READER_D3D_MANAGER`):
//!    kiểm tra `IMFDXGIBuffer`, `GetSubresourceIndex`, cờ bind, copy sang texture có SRV,
//!    chạy compute shader NV12->RGBA8 và đối chiếu pixel với CPU `MfVideoReader`.
//! 4. Spike mã hóa 4K60 (600 khung 3840x2160 NV12) phần cứng (`IMFSinkWriter` + `MF_SINK_WRITER_D3D_MANAGER`)
//!    vs CPU (`MfVideoWriter`), xác nhận tên MFT thật qua `IMFSinkWriterEx::GetTransformForStream`.
//! 5. Kiểm tra chọn adapter (`--gpu <index>`) cùng LUID xuyên suốt giải mã + xử lý + mã hóa.

#[cfg(not(windows))]
fn main() {
    eprintln!("gpu_spike chỉ chạy trên Windows.");
}

#[cfg(windows)]
fn main() {
    if let Err(e) = win_spike::run() {
        eprintln!("[LỖI] {e}");
        std::process::exit(1);
    }
}

#[cfg(windows)]
mod win_spike {
    use std::ffi::c_void;
    use std::path::Path;
    use std::time::Instant;

    use nz_core::{Frame, Rational, VideoOptions, VideoReader, VideoWriter};
    use nz_videoio_mf::{collect_gpu_info, rgba_to_nv12_bt709, MfVideoReader, MfVideoWriter};
    use windows::core::{Interface, GUID, HSTRING, PCSTR};
    use windows::Win32::Foundation::{HMODULE, RECT};
    use windows::Win32::Graphics::Direct3D::Fxc::D3DCompile;
    use windows::Win32::Graphics::Direct3D::{
        ID3DBlob, D3D_DRIVER_TYPE_UNKNOWN, D3D_FEATURE_LEVEL, D3D_FEATURE_LEVEL_11_0,
        D3D_FEATURE_LEVEL_11_1, D3D_SRV_DIMENSION_TEXTURE2D,
    };
    use windows::Win32::Graphics::Direct3D11::{
        D3D11CreateDevice, ID3D11Buffer, ID3D11ComputeShader, ID3D11Device,
        ID3D11DeviceContext, ID3D11Multithread, ID3D11Query, ID3D11ShaderResourceView,
        ID3D11Texture2D, ID3D11UnorderedAccessView, ID3D11VideoContext, ID3D11VideoContext1,
        ID3D11VideoDevice, ID3D11VideoProcessor, ID3D11VideoProcessorEnumerator,
        ID3D11VideoProcessorInputView, ID3D11VideoProcessorOutputView,
        D3D11_BIND_CONSTANT_BUFFER, D3D11_BIND_RENDER_TARGET, D3D11_BIND_SHADER_RESOURCE,
        D3D11_BIND_UNORDERED_ACCESS, D3D11_BOX, D3D11_BUFFER_DESC, D3D11_CPU_ACCESS_READ,
        D3D11_CREATE_DEVICE_BGRA_SUPPORT, D3D11_CREATE_DEVICE_VIDEO_SUPPORT,
        D3D11_MAPPED_SUBRESOURCE, D3D11_MAP_READ, D3D11_QUERY_DATA_TIMESTAMP_DISJOINT,
        D3D11_QUERY_DESC, D3D11_QUERY_EVENT, D3D11_QUERY_TIMESTAMP, D3D11_QUERY_TIMESTAMP_DISJOINT,
        D3D11_SDK_VERSION, D3D11_SHADER_RESOURCE_VIEW_DESC, D3D11_SUBRESOURCE_DATA,
        D3D11_TEX2D_SRV, D3D11_TEX2D_UAV, D3D11_TEXTURE2D_DESC, D3D11_UAV_DIMENSION_TEXTURE2D,
        D3D11_UNORDERED_ACCESS_VIEW_DESC, D3D11_USAGE_DEFAULT, D3D11_USAGE_IMMUTABLE,
        D3D11_USAGE_STAGING, D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE,
        D3D11_VIDEO_PROCESSOR_COLOR_SPACE, D3D11_VIDEO_PROCESSOR_CONTENT_DESC,
        D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC, D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC,
        D3D11_VIDEO_PROCESSOR_STREAM, D3D11_VIDEO_USAGE_PLAYBACK_NORMAL,
        D3D11_VPIV_DIMENSION_TEXTURE2D, D3D11_VPOV_DIMENSION_TEXTURE2D,
    };
    use windows::Win32::Graphics::Dxgi::Common::{
        DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709, DXGI_COLOR_SPACE_YCBCR_STUDIO_G22_LEFT_P709,
        DXGI_FORMAT, DXGI_FORMAT_NV12, DXGI_FORMAT_R8G8B8A8_UNORM, DXGI_FORMAT_R8G8_UNORM,
        DXGI_FORMAT_R8_UNORM, DXGI_RATIONAL, DXGI_SAMPLE_DESC,
    };
    use windows::Win32::Graphics::Dxgi::{
        CreateDXGIFactory1, IDXGIAdapter, IDXGIDevice, IDXGIFactory1,
    };
    use windows::Win32::Media::MediaFoundation::{
        IMF2DBuffer, IMFAttributes, IMFDXGIBuffer, IMFDXGIDeviceManager, IMFSinkWriter,
        IMFSinkWriterEx, IMFSourceReader, IMFSourceReaderEx, IMFTransform, MFCreateAttributes,
        MFCreateDXGIDeviceManager, MFCreateDXGISurfaceBuffer, MFCreateMediaType, MFCreateSample,
        MFCreateSinkWriterFromURL, MFCreateSourceReaderFromURL, MFMediaType_Video,
        MFNominalRange_16_235, MFStartup, MFVideoFormat_H264, MFVideoFormat_NV12,
        MFVideoInterlace_Progressive, MFVideoTransferMatrix_BT709, MFT_ENUM_HARDWARE_URL_Attribute,
        MFT_FRIENDLY_NAME_Attribute, MFSTARTUP_NOSOCKET, MF_MT_AVG_BITRATE, MF_MT_FRAME_RATE,
        MF_MT_FRAME_SIZE, MF_MT_INTERLACE_MODE, MF_MT_MAJOR_TYPE, MF_MT_SUBTYPE,
        MF_MT_VIDEO_NOMINAL_RANGE, MF_MT_YUV_MATRIX, MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS,
        MF_SINK_WRITER_D3D_MANAGER, MF_SINK_WRITER_DISABLE_THROTTLING,
        MF_SOURCE_READERF_ENDOFSTREAM, MF_SOURCE_READER_D3D_MANAGER,
        MF_SOURCE_READER_FIRST_VIDEO_STREAM, MF_TRANSFORM_ASYNC, MF_VERSION,
    };
    use windows::Win32::System::Com::{CoInitializeEx, COINIT_MULTITHREADED};

    const HLSL_RGBA_TO_NV12: &str = r#"
cbuffer Params : register(b0) {
    uint width;
    uint height;
    uint _pad0;
    uint _pad1;
};

Texture2D<float4> srcRgba : register(t0);
RWTexture2D<unorm float> dstY : register(u0);
RWTexture2D<unorm float2> dstUV : register(u1);

// BT.709 limited range (16-235), khớp nz_core::color::rgb_to_yuv709
float3 rgb_to_yuv709(float3 rgb255) {
    float y = 16.0 + 0.18259 * rgb255.r + 0.61423 * rgb255.g + 0.06201 * rgb255.b;
    float u = 128.0 - 0.10064 * rgb255.r - 0.33857 * rgb255.g + 0.43922 * rgb255.b;
    float v = 128.0 + 0.43922 * rgb255.r - 0.39894 * rgb255.g - 0.04027 * rgb255.b;
    return saturate(round(float3(y, u, v)) / 255.0);
}

[numthreads(8, 8, 1)]
void cs_main(uint3 tid : SV_DispatchThreadID) {
    uint cx = tid.x;
    uint cy = tid.y;
    uint x0 = cx * 2;
    uint y0 = cy * 2;
    if (x0 + 1 >= width || y0 + 1 >= height) return;

    float3 c00 = srcRgba.Load(int3(x0,     y0,     0)).rgb * 255.0;
    float3 c10 = srcRgba.Load(int3(x0 + 1, y0,     0)).rgb * 255.0;
    float3 c01 = srcRgba.Load(int3(x0,     y0 + 1, 0)).rgb * 255.0;
    float3 c11 = srcRgba.Load(int3(x0 + 1, y0 + 1, 0)).rgb * 255.0;

    dstY[uint2(x0,     y0    )] = rgb_to_yuv709(c00).x;
    dstY[uint2(x0 + 1, y0    )] = rgb_to_yuv709(c10).x;
    dstY[uint2(x0,     y0 + 1)] = rgb_to_yuv709(c01).x;
    dstY[uint2(x0 + 1, y0 + 1)] = rgb_to_yuv709(c11).x;

    float3 avgRgb = floor((c00 + c10 + c01 + c11 + 2.0) * 0.25);
    float3 yuv = rgb_to_yuv709(avgRgb);
    dstUV[uint2(cx, cy)] = yuv.yz;
}
"#;

    const HLSL_NV12_TO_RGBA: &str = r#"
cbuffer Params : register(b0) {
    uint width;
    uint height;
    uint _pad0;
    uint _pad1;
};

Texture2D<unorm float> srcY : register(t0);
Texture2D<unorm float2> srcUV : register(t1);
RWTexture2D<unorm float4> dstRgba : register(u0);

[numthreads(16, 16, 1)]
void cs_main(uint3 tid : SV_DispatchThreadID) {
    uint x = tid.x;
    uint y = tid.y;
    if (x >= width || y >= height) return;

    float yv = srcY.Load(int3(x, y, 0)) * 255.0;
    float2 uv = srcUV.Load(int3(x / 2, y / 2, 0)) * 255.0;

    float yf = 1.16438 * (yv - 16.0);
    float uf = uv.x - 128.0;
    float vf = uv.y - 128.0;

    float r = yf + 1.79274 * vf;
    float g = yf - 0.21325 * uf - 0.53291 * vf;
    float b = yf + 2.11240 * uf;

    dstRgba[uint2(x, y)] = float4(saturate(round(float3(r, g, b)) / 255.0), 1.0);
}
"#;

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct SizeParams {
        width: u32,
        height: u32,
        pad0: u32,
        pad1: u32,
    }

    struct SpikeCtx {
        adapter_index: usize,
        adapter_name: String,
        adapter_luid: u64,
        device: ID3D11Device,
        context: ID3D11DeviceContext,
        manager: IMFDXGIDeviceManager,
        _reset_token: u32,
    }

    struct Args {
        gpu_index: Option<usize>,
        json_only: bool,
        only: String,
        hw_frames: u32,
        cpu_frames: u32,
    }

    fn parse_args() -> Args {
        let mut args = Args {
            gpu_index: None,
            json_only: false,
            only: "all".to_string(),
            hw_frames: 600,
            cpu_frames: 60,
        };
        let mut it = std::env::args().skip(1);
        while let Some(a) = it.next() {
            match a.as_str() {
                "--gpu" => {
                    if let Some(v) = it.next() {
                        args.gpu_index = v.parse().ok();
                    }
                }
                "--json" => args.json_only = true,
                "--only" => {
                    if let Some(v) = it.next() {
                        args.only = v;
                    }
                }
                "--hw-frames" => {
                    if let Some(v) = it.next() {
                        if let Ok(n) = v.parse() {
                            args.hw_frames = n;
                        }
                    }
                }
                "--cpu-frames" => {
                    if let Some(v) = it.next() {
                        if let Ok(n) = v.parse() {
                            args.cpu_frames = n;
                        }
                    }
                }
                _ => {}
            }
        }
        args
    }

    fn pack_u64(hi: u32, lo: u32) -> u64 {
        ((hi as u64) << 32) | (lo as u64)
    }

    fn utf16z(buf: &[u16]) -> String {
        let len = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
        String::from_utf16_lossy(&buf[..len])
    }

    fn get_attr_string(attrs: &IMFAttributes, key: &GUID) -> Option<String> {
        unsafe {
            let len = attrs.GetStringLength(key).ok()? as usize;
            let mut buf = vec![0u16; len + 1];
            let mut out_len = 0u32;
            attrs.GetString(key, &mut buf, Some(&mut out_len)).ok()?;
            Some(utf16z(&buf))
        }
    }

    fn init_spike_ctx(adapter_index: usize) -> Result<SpikeCtx, String> {
        unsafe {
            let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
            MFStartup(MF_VERSION, MFSTARTUP_NOSOCKET).map_err(|e| format!("MFStartup: {e}"))?;

            let factory: IDXGIFactory1 =
                CreateDXGIFactory1().map_err(|e| format!("CreateDXGIFactory1: {e}"))?;
            let adapter1 = factory
                .EnumAdapters1(adapter_index as u32)
                .map_err(|e| format!("EnumAdapters1({adapter_index}): {e}"))?;
            let desc = adapter1
                .GetDesc1()
                .map_err(|e| format!("GetDesc1: {e}"))?;
            let adapter_name = utf16z(&desc.Description);
            let adapter_luid =
                ((desc.AdapterLuid.HighPart as u64) << 32) | (desc.AdapterLuid.LowPart as u64);

            let adapter: IDXGIAdapter = adapter1.cast().unwrap();
            let levels = [D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0];
            let mut device: Option<ID3D11Device> = None;
            let mut context: Option<ID3D11DeviceContext> = None;
            let mut fl = D3D_FEATURE_LEVEL::default();

            D3D11CreateDevice(
                &adapter,
                D3D_DRIVER_TYPE_UNKNOWN,
                HMODULE::default(),
                D3D11_CREATE_DEVICE_VIDEO_SUPPORT | D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                Some(&levels),
                D3D11_SDK_VERSION,
                Some(&mut device),
                Some(&mut fl),
                Some(&mut context),
            )
            .map_err(|e| format!("D3D11CreateDevice(adapter #{adapter_index}): {e}"))?;

            let device = device.ok_or("ID3D11Device null")?;
            let context = context.ok_or("ID3D11DeviceContext null")?;

            // Bắt buộc bật multithread protection cho Media Foundation!
            let mt: ID3D11Multithread = device
                .cast()
                .map_err(|e| format!("cast ID3D11Multithread: {e}"))?;
            let _ = mt.SetMultithreadProtected(true);

            // Kiểm chứng ngược LUID từ ID3D11Device
            let dxgi_dev: IDXGIDevice = device.cast().map_err(|e| format!("IDXGIDevice: {e}"))?;
            let actual_adapter = dxgi_dev
                .GetAdapter()
                .map_err(|e| format!("GetAdapter: {e}"))?;
            let actual_desc = actual_adapter
                .GetDesc()
                .map_err(|e| format!("actual GetDesc: {e}"))?;
            let actual_luid = ((actual_desc.AdapterLuid.HighPart as u64) << 32)
                | (actual_desc.AdapterLuid.LowPart as u64);
            if actual_luid != adapter_luid {
                return Err(format!(
                    "LUID không khớp! chọn 0x{adapter_luid:016X}, nhận 0x{actual_luid:016X}"
                ));
            }

            let mut reset_token = 0u32;
            let mut manager: Option<IMFDXGIDeviceManager> = None;
            MFCreateDXGIDeviceManager(&mut reset_token, &mut manager)
                .map_err(|e| format!("MFCreateDXGIDeviceManager: {e}"))?;
            let manager = manager.ok_or("IMFDXGIDeviceManager null")?;
            manager
                .ResetDevice(&device, reset_token)
                .map_err(|e| format!("ResetDevice: {e}"))?;

            Ok(SpikeCtx {
                adapter_index,
                adapter_name,
                adapter_luid,
                device,
                context,
                manager,
                _reset_token: reset_token,
            })
        }
    }

    fn compile_cs(device: &ID3D11Device, src: &str, entry: &str) -> Result<ID3D11ComputeShader, String> {
        unsafe {
            let mut code: Option<ID3DBlob> = None;
            let mut errs: Option<ID3DBlob> = None;
            let entry_c = std::ffi::CString::new(entry).unwrap();
            let target_c = std::ffi::CString::new("cs_5_0").unwrap();
            let res = D3DCompile(
                src.as_ptr().cast::<c_void>(),
                src.len(),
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
                let err_msg = errs
                    .map(|b| {
                        let slice = std::slice::from_raw_parts(
                            b.GetBufferPointer().cast::<u8>(),
                            b.GetBufferSize(),
                        );
                        String::from_utf8_lossy(slice).into_owned()
                    })
                    .unwrap_or_default();
                return Err(format!("D3DCompile({entry}) lỗi: {e}\n{err_msg}"));
            }
            let blob = code.ok_or("D3DCompile blob null")?;
            let bytecode = std::slice::from_raw_parts(
                blob.GetBufferPointer().cast::<u8>(),
                blob.GetBufferSize(),
            );
            let mut cs: Option<ID3D11ComputeShader> = None;
            device
                .CreateComputeShader(bytecode, None, Some(&mut cs))
                .map_err(|e| format!("CreateComputeShader: {e}"))?;
            cs.ok_or_else(|| "ComputeShader null".to_string())
        }
    }

    fn create_cbuffer<T: Copy>(device: &ID3D11Device, data: &T) -> Result<ID3D11Buffer, String> {
        unsafe {
            let desc = D3D11_BUFFER_DESC {
                ByteWidth: std::mem::size_of::<T>() as u32,
                Usage: D3D11_USAGE_IMMUTABLE,
                BindFlags: D3D11_BIND_CONSTANT_BUFFER.0 as u32,
                ..Default::default()
            };
            let init = D3D11_SUBRESOURCE_DATA {
                pSysMem: (data as *const T).cast::<c_void>(),
                ..Default::default()
            };
            let mut buf: Option<ID3D11Buffer> = None;
            device
                .CreateBuffer(&desc, Some(&init), Some(&mut buf))
                .map_err(|e| format!("CreateBuffer: {e}"))?;
            buf.ok_or_else(|| "Buffer null".to_string())
        }
    }

    fn create_rgba_tex(
        device: &ID3D11Device,
        w: u32,
        h: u32,
        data: &[u8],
        bind: u32,
    ) -> Result<ID3D11Texture2D, String> {
        unsafe {
            let desc = D3D11_TEXTURE2D_DESC {
                Width: w,
                Height: h,
                MipLevels: 1,
                ArraySize: 1,
                Format: DXGI_FORMAT_R8G8B8A8_UNORM,
                SampleDesc: DXGI_SAMPLE_DESC {
                    Count: 1,
                    Quality: 0,
                },
                Usage: D3D11_USAGE_DEFAULT,
                BindFlags: bind,
                CPUAccessFlags: 0,
                MiscFlags: 0,
            };
            let init = D3D11_SUBRESOURCE_DATA {
                pSysMem: data.as_ptr().cast::<c_void>(),
                SysMemPitch: w * 4,
                SysMemSlicePitch: 0,
            };
            let mut tex: Option<ID3D11Texture2D> = None;
            device
                .CreateTexture2D(&desc, Some(&init), Some(&mut tex))
                .map_err(|e| format!("CreateTexture2D(RGBA): {e}"))?;
            tex.ok_or_else(|| "RGBA tex null".to_string())
        }
    }

    fn create_empty_tex(
        device: &ID3D11Device,
        w: u32,
        h: u32,
        fmt: DXGI_FORMAT,
        bind: u32,
    ) -> Result<ID3D11Texture2D, String> {
        unsafe {
            let desc = D3D11_TEXTURE2D_DESC {
                Width: w,
                Height: h,
                MipLevels: 1,
                ArraySize: 1,
                Format: fmt,
                SampleDesc: DXGI_SAMPLE_DESC {
                    Count: 1,
                    Quality: 0,
                },
                Usage: D3D11_USAGE_DEFAULT,
                BindFlags: bind,
                CPUAccessFlags: 0,
                MiscFlags: 0,
            };
            let mut tex: Option<ID3D11Texture2D> = None;
            device
                .CreateTexture2D(&desc, None, Some(&mut tex))
                .map_err(|e| format!("CreateTexture2D(fmt={fmt:?}, bind=0x{bind:X}): {e}"))?;
            tex.ok_or_else(|| "Tex null".to_string())
        }
    }

    fn download_nv12(
        device: &ID3D11Device,
        ctx: &ID3D11DeviceContext,
        src: &ID3D11Texture2D,
        w: u32,
        h: u32,
    ) -> Result<Vec<u8>, String> {
        unsafe {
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
            device
                .CreateTexture2D(&desc, None, Some(&mut staging))
                .map_err(|e| format!("CreateTexture2D(staging NV12): {e}"))?;
            let staging = staging.unwrap();
            ctx.CopyResource(&staging, src);

            let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
            ctx.Map(&staging, 0, D3D11_MAP_READ, 0, Some(&mut mapped))
                .map_err(|e| format!("Map(staging NV12): {e}"))?;

            let pitch = mapped.RowPitch as usize;
            let wu = w as usize;
            let hu = h as usize;
            let total_rows = hu + hu / 2;
            let src_bytes =
                std::slice::from_raw_parts(mapped.pData.cast::<u8>(), pitch * total_rows);

            let mut out = vec![0u8; wu * hu + wu * (hu / 2)];
            for row in 0..total_rows {
                out[row * wu..(row + 1) * wu]
                    .copy_from_slice(&src_bytes[row * pitch..row * pitch + wu]);
            }

            ctx.Unmap(&staging, 0);
            Ok(out)
        }
    }

    fn download_rgba(
        device: &ID3D11Device,
        ctx: &ID3D11DeviceContext,
        src: &ID3D11Texture2D,
        w: u32,
        h: u32,
    ) -> Result<Vec<u8>, String> {
        unsafe {
            let desc = D3D11_TEXTURE2D_DESC {
                Width: w,
                Height: h,
                MipLevels: 1,
                ArraySize: 1,
                Format: DXGI_FORMAT_R8G8B8A8_UNORM,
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
            device
                .CreateTexture2D(&desc, None, Some(&mut staging))
                .map_err(|e| format!("CreateTexture2D(staging RGBA): {e}"))?;
            let staging = staging.unwrap();
            ctx.CopyResource(&staging, src);

            let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
            ctx.Map(&staging, 0, D3D11_MAP_READ, 0, Some(&mut mapped))
                .map_err(|e| format!("Map(staging RGBA): {e}"))?;

            let pitch = mapped.RowPitch as usize;
            let row_bytes = (w * 4) as usize;
            let hu = h as usize;
            let src_bytes = std::slice::from_raw_parts(mapped.pData.cast::<u8>(), pitch * hu);

            let mut out = vec![0u8; row_bytes * hu];
            for row in 0..hu {
                out[row * row_bytes..(row + 1) * row_bytes]
                    .copy_from_slice(&src_bytes[row * pitch..row * pitch + row_bytes]);
            }

            ctx.Unmap(&staging, 0);
            Ok(out)
        }
    }

    struct GpuTimer {
        disjoint: ID3D11Query,
        ts_start: ID3D11Query,
        ts_end: ID3D11Query,
        event: ID3D11Query,
    }

    impl GpuTimer {
        fn new(device: &ID3D11Device) -> Result<Self, String> {
            unsafe {
                let mk = |qtype| -> Result<ID3D11Query, String> {
                    let desc = D3D11_QUERY_DESC {
                        Query: qtype,
                        MiscFlags: 0,
                    };
                    let mut q: Option<ID3D11Query> = None;
                    device
                        .CreateQuery(&desc, Some(&mut q))
                        .map_err(|e| format!("CreateQuery({qtype:?}): {e}"))?;
                    q.ok_or_else(|| "Query null".to_string())
                };
                Ok(Self {
                    disjoint: mk(D3D11_QUERY_TIMESTAMP_DISJOINT)?,
                    ts_start: mk(D3D11_QUERY_TIMESTAMP)?,
                    ts_end: mk(D3D11_QUERY_TIMESTAMP)?,
                    event: mk(D3D11_QUERY_EVENT)?,
                })
            }
        }

        fn wait_gpu(&self, ctx: &ID3D11DeviceContext) {
            unsafe {
                ctx.End(&self.event);
                ctx.Flush();
                let mut done = 0u32;
                while done == 0 {
                    let _ = ctx.GetData(
                        &self.event,
                        Some((&mut done as *mut u32).cast::<c_void>()),
                        4,
                        0,
                    );
                    if done == 0 {
                        std::thread::yield_now();
                    }
                }
            }
        }

        /// Đo chính xác (gpu_ms, wall_ms) sau khi đồng bộ hoàn tất GPU bằng `D3D11_QUERY_EVENT`.
        fn measure_ms<F: FnMut()>(&self, ctx: &ID3D11DeviceContext, mut f: F) -> Result<(f64, f64), String> {
            for _attempt in 0..8 {
                self.wait_gpu(ctx);
                let t_wall = Instant::now();
                unsafe {
                    ctx.Begin(&self.disjoint);
                    ctx.End(&self.ts_start);
                    f();
                    ctx.End(&self.ts_end);
                    ctx.End(&self.disjoint);
                }
                self.wait_gpu(ctx);
                let wall_ms = t_wall.elapsed().as_secs_f64() * 1000.0;

                unsafe {
                    let mut dj = D3D11_QUERY_DATA_TIMESTAMP_DISJOINT::default();
                    while dj.Frequency == 0 {
                        let _ = ctx.GetData(
                            &self.disjoint,
                            Some(
                                (&mut dj as *mut D3D11_QUERY_DATA_TIMESTAMP_DISJOINT)
                                    .cast::<c_void>(),
                            ),
                            std::mem::size_of::<D3D11_QUERY_DATA_TIMESTAMP_DISJOINT>() as u32,
                            0,
                        );
                        if dj.Frequency == 0 {
                            std::thread::yield_now();
                        }
                    }

                    let mut t0 = 0u64;
                    while t0 == 0 {
                        let _ = ctx.GetData(
                            &self.ts_start,
                            Some((&mut t0 as *mut u64).cast::<c_void>()),
                            8,
                            0,
                        );
                        if t0 == 0 {
                            std::thread::yield_now();
                        }
                    }

                    let mut t1 = 0u64;
                    while t1 == 0 {
                        let _ = ctx.GetData(
                            &self.ts_end,
                            Some((&mut t1 as *mut u64).cast::<c_void>()),
                            8,
                            0,
                        );
                        if t1 == 0 {
                            std::thread::yield_now();
                        }
                    }

                    if !dj.Disjoint.as_bool() && dj.Frequency > 0 {
                        let gpu_ms =
                            ((t1.saturating_sub(t0)) as f64 / dj.Frequency as f64) * 1000.0;
                        return Ok((gpu_ms, wall_ms));
                    }
                }
            }
            Err("GPU timestamp vẫn disjoint sau 8 lần thử".to_string())
        }
    }

    fn make_test_frame(w: u32, h: u32, seed: u32) -> Frame {
        let mut f = Frame::new(w, h).unwrap();
        let stride = f.stride();
        let data = f.data_mut();
        for y in 0..h as usize {
            let row = &mut data[y * stride..(y + 1) * stride];
            let g_base = ((y * 255) / (h.max(1) as usize)) as u8;
            for x in 0..w as usize {
                let r = (((x + seed as usize * 7) * 255) / (w.max(1) as usize)) as u8;
                let g = g_base;
                let b = (((x ^ y) + seed as usize * 13) & 0xFF) as u8;
                let off = x * 4;
                row[off] = r;
                row[off + 1] = g;
                row[off + 2] = b;
                row[off + 3] = 255;
            }
        }
        f
    }

    fn compare_nv12(a: &[u8], b: &[u8], w: u32, h: u32) -> (u8, f64, u8, f64) {
        let y_len = (w * h) as usize;
        let mut y_max = 0u8;
        let mut y_sum = 0u64;
        for i in 0..y_len {
            let d = a[i].abs_diff(b[i]);
            if d > y_max {
                y_max = d;
            }
            y_sum += d as u64;
        }
        let mut uv_max = 0u8;
        let mut uv_sum = 0u64;
        let uv_len = a.len() - y_len;
        for i in y_len..a.len() {
            let d = a[i].abs_diff(b[i]);
            if d > uv_max {
                uv_max = d;
            }
            uv_sum += d as u64;
        }
        (
            y_max,
            y_sum as f64 / y_len as f64,
            uv_max,
            uv_sum as f64 / uv_len as f64,
        )
    }

    fn compare_rgba(a: &[u8], b: &[u8]) -> (u8, f64) {
        let mut max_d = 0u8;
        let mut sum = 0u64;
        let mut count = 0u64;
        for (pa, pb) in a.as_chunks::<4>().0.iter().zip(b.as_chunks::<4>().0.iter()) {
            for c in 0..3 {
                let d = pa[c].abs_diff(pb[c]);
                if d > max_d {
                    max_d = d;
                }
                sum += d as u64;
                count += 1;
            }
        }
        (max_d, sum as f64 / count.max(1) as f64)
    }

    // =========================================================================
    // SPIKE 1: NV12 WRITE (UAV trực tiếp vs UAV R8+R8G8 trên NV12 vs VideoProcessorBlt)
    // =========================================================================
    fn spike_nv12_write(sctx: &SpikeCtx) -> Result<(), String> {
        println!("\n================================================================");
        println!("[SPIKE 1] GHI NV12 TRÊN GPU (1080x1920 và 3840x2160)");
        println!("================================================================");

        let timer = GpuTimer::new(&sctx.device)?;
        let cs_rgba_to_nv12 = compile_cs(&sctx.device, HLSL_RGBA_TO_NV12, "cs_main")?;

        for &(w, h) in &[(1080u32, 1920u32), (3840u32, 2160u32)] {
            println!("\n--- Độ phân giải {w}x{h} ---");
            let frame = make_test_frame(w, h, 3);

            // Baseline CPU rgba_to_nv12_bt709
            let t_cpu = Instant::now();
            let cpu_nv12 = rgba_to_nv12_bt709(&frame).map_err(|e| format!("cpu nv12: {e}"))?;
            let cpu_ms = t_cpu.elapsed().as_secs_f64() * 1000.0;
            println!("  [CPU] rgba_to_nv12_bt709 (rayon): {cpu_ms:.2} ms");

            let src_tex = create_rgba_tex(
                &sctx.device,
                w,
                h,
                frame.data(),
                D3D11_BIND_SHADER_RESOURCE.0 as u32,
            )?;

            // Phương án 1A: UAV trực tiếp DXGI_FORMAT_NV12
            let test_1a = (|| -> Result<(), String> {
                let tex = create_empty_tex(
                    &sctx.device,
                    w,
                    h,
                    DXGI_FORMAT_NV12,
                    D3D11_BIND_UNORDERED_ACCESS.0 as u32,
                )?;
                let uav_desc = D3D11_UNORDERED_ACCESS_VIEW_DESC {
                    Format: DXGI_FORMAT_NV12,
                    ViewDimension: D3D11_UAV_DIMENSION_TEXTURE2D,
                    Anonymous: windows::Win32::Graphics::Direct3D11::D3D11_UNORDERED_ACCESS_VIEW_DESC_0 {
                        Texture2D: D3D11_TEX2D_UAV { MipSlice: 0 },
                    },
                };
                let mut uav: Option<ID3D11UnorderedAccessView> = None;
                unsafe {
                    sctx.device
                        .CreateUnorderedAccessView(&tex, Some(&uav_desc), Some(&mut uav))
                        .map_err(|e| format!("CreateUAV(NV12): {e}"))?;
                }
                Ok(())
            })();
            match test_1a {
                Ok(()) => println!("  [1A] UAV trực tiếp DXGI_FORMAT_NV12: HỖ TRỢ"),
                Err(e) => println!("  [1A] UAV trực tiếp DXGI_FORMAT_NV12: KHÔNG HỖ TRỢ ({e})"),
            }

            // Phương án 1B: UAV sub-plane R8_UNORM + R8G8_UNORM trên texture DXGI_FORMAT_NV12
            let test_1b = (|| -> Result<(f64, f64, u8, f64, u8, f64), String> {
                let nv12_tex = create_empty_tex(
                    &sctx.device,
                    w,
                    h,
                    DXGI_FORMAT_NV12,
                    (D3D11_BIND_UNORDERED_ACCESS.0 | D3D11_BIND_SHADER_RESOURCE.0) as u32,
                )?;
                let mut srv: Option<ID3D11ShaderResourceView> = None;
                unsafe {
                    sctx.device
                        .CreateShaderResourceView(&src_tex, None, Some(&mut srv))
                        .map_err(|e| format!("CreateSRV(RGBA): {e}"))?;
                }
                let srv = srv.unwrap();

                let mk_uav = |fmt: DXGI_FORMAT| -> Result<ID3D11UnorderedAccessView, String> {
                    let uav_desc = D3D11_UNORDERED_ACCESS_VIEW_DESC {
                        Format: fmt,
                        ViewDimension: D3D11_UAV_DIMENSION_TEXTURE2D,
                        Anonymous: windows::Win32::Graphics::Direct3D11::D3D11_UNORDERED_ACCESS_VIEW_DESC_0 {
                            Texture2D: D3D11_TEX2D_UAV { MipSlice: 0 },
                        },
                    };
                    let mut uav: Option<ID3D11UnorderedAccessView> = None;
                    unsafe {
                        sctx.device
                            .CreateUnorderedAccessView(&nv12_tex, Some(&uav_desc), Some(&mut uav))
                            .map_err(|e| format!("CreateUAV({fmt:?} on NV12): {e}"))?;
                    }
                    Ok(uav.unwrap())
                };

                let uav_y = mk_uav(DXGI_FORMAT_R8_UNORM)?;
                let uav_uv = mk_uav(DXGI_FORMAT_R8G8_UNORM)?;
                let cb = create_cbuffer(
                    &sctx.device,
                    &SizeParams {
                        width: w,
                        height: h,
                        pad0: 0,
                        pad1: 0,
                    },
                )?;

                let gx = (w / 2).div_ceil(8);
                let gy = (h / 2).div_ceil(8);

                let dispatch_once = || unsafe {
                    sctx.context.CSSetShader(&cs_rgba_to_nv12, None);
                    sctx.context.CSSetConstantBuffers(0, Some(&[Some(cb.clone())]));
                    sctx.context.CSSetShaderResources(0, Some(&[Some(srv.clone())]));
                    sctx.context.CSSetUnorderedAccessViews(
                        0,
                        2,
                        Some([Some(uav_y.clone()), Some(uav_uv.clone())].as_ptr()),
                        None,
                    );
                    sctx.context.Dispatch(gx, gy, 1);
                    sctx.context.CSSetUnorderedAccessViews(
                        0,
                        2,
                        Some([None, None].as_ptr()),
                        None,
                    );
                    sctx.context.CSSetShaderResources(0, Some(&[None]));
                };

                // Warmup 20 lần để GPU lên xung ổn định trước khi đo
                for _ in 0..20 {
                    dispatch_once();
                }
                unsafe {
                    sctx.context.Flush();
                }

                // Đo 60 lần bằng GPU timestamp & wall-clock (đồng bộ GPU bằng event)
                let iters = 60;
                let (gpu_total_ms, wall_total_ms) = timer.measure_ms(&sctx.context, || {
                    for _ in 0..iters {
                        dispatch_once();
                    }
                })?;
                let wall_ms = wall_total_ms / iters as f64;
                let gpu_ms = gpu_total_ms / iters as f64;

                let got_nv12 = download_nv12(&sctx.device, &sctx.context, &nv12_tex, w, h)?;
                let (ym, ymean, uvm, uvmean) = compare_nv12(&got_nv12, &cpu_nv12, w, h);
                Ok((gpu_ms, wall_ms, ym, ymean, uvm, uvmean))
            })();

            match test_1b {
                Ok((gpu_ms, wall_ms, ym, ymean, uvm, uvmean)) => {
                    println!(
                        "  [1B] CS UAV tách R8+R8G8 trên NV12: THÀNH CÔNG | GPU={gpu_ms:.3} ms, wall={wall_ms:.3} ms | sai lệch vs CPU: Y(max={ym}, mean={ymean:.4}), UV(max={uvm}, mean={uvmean:.4})"
                    );
                }
                Err(e) => {
                    println!("  [1B] CS UAV tách R8+R8G8 trên NV12: THẤT BẠI ({e})");
                }
            }

            struct VpMetrics {
                gpu_ms: f64,
                wall_ms: f64,
                ym: u8,
                ymean: f64,
                uvm: u8,
                uvmean: f64,
                used_vc1: bool,
            }
            // Phương án 1C: ID3D11VideoContext::VideoProcessorBlt (RGBA8 -> NV12 BT.709 limited)
            let test_1c = (|| -> Result<VpMetrics, String> {
                let vdev: ID3D11VideoDevice = sctx
                    .device
                    .cast()
                    .map_err(|e| format!("cast ID3D11VideoDevice: {e}"))?;
                let vctx: ID3D11VideoContext = sctx
                    .context
                    .cast()
                    .map_err(|e| format!("cast ID3D11VideoContext: {e}"))?;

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
                let vp_enum: ID3D11VideoProcessorEnumerator = unsafe {
                    vdev.CreateVideoProcessorEnumerator(&content)
                        .map_err(|e| format!("CreateVideoProcessorEnumerator: {e}"))?
                };
                let vp: ID3D11VideoProcessor = unsafe {
                    vdev.CreateVideoProcessor(&vp_enum, 0)
                        .map_err(|e| format!("CreateVideoProcessor: {e}"))?
                };

                // Đặt chuẩn màu: đầu vào RGB full 0-255 BT.709, đầu ra YCbCr limited 16-235 BT.709
                let used_vc1 = if let Ok(vctx1) = sctx.context.cast::<ID3D11VideoContext1>() {
                    unsafe {
                        vctx1.VideoProcessorSetStreamColorSpace1(
                            &vp,
                            0,
                            DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709,
                        );
                        vctx1.VideoProcessorSetOutputColorSpace1(
                            &vp,
                            DXGI_COLOR_SPACE_YCBCR_STUDIO_G22_LEFT_P709,
                        );
                    }
                    true
                } else {
                    unsafe {
                        let in_cs = D3D11_VIDEO_PROCESSOR_COLOR_SPACE {
                            _bitfield: (1 << 2) | (1 << 3),
                        };
                        vctx.VideoProcessorSetStreamColorSpace(&vp, 0, &in_cs);
                        let out_cs = D3D11_VIDEO_PROCESSOR_COLOR_SPACE {
                            _bitfield: (1 << 2) | (1 << 4),
                        };
                        vctx.VideoProcessorSetOutputColorSpace(&vp, &out_cs);
                    }
                    false
                };

                let rect = RECT {
                    left: 0,
                    top: 0,
                    right: w as i32,
                    bottom: h as i32,
                };
                unsafe {
                    vctx.VideoProcessorSetStreamSourceRect(&vp, 0, true, Some(&rect));
                    vctx.VideoProcessorSetStreamDestRect(&vp, 0, true, Some(&rect));
                    vctx.VideoProcessorSetOutputTargetRect(&vp, true, Some(&rect));
                }

                let nv12_tex = create_empty_tex(
                    &sctx.device,
                    w,
                    h,
                    DXGI_FORMAT_NV12,
                    D3D11_BIND_RENDER_TARGET.0 as u32,
                )?;

                // Thử các cờ BindFlags cho texture đầu vào VideoProcessor (D3D11 yêu cầu 0/RTV/UAV...)
                let vp_in_candidates: [(&str, u32); 4] = [
                    (
                        "SRV|UAV",
                        (D3D11_BIND_SHADER_RESOURCE.0 | D3D11_BIND_UNORDERED_ACCESS.0) as u32,
                    ),
                    (
                        "SRV|RTV",
                        (D3D11_BIND_SHADER_RESOURCE.0 | D3D11_BIND_RENDER_TARGET.0) as u32,
                    ),
                    ("RTV", D3D11_BIND_RENDER_TARGET.0 as u32),
                    ("NONE(0)", 0),
                ];

                let in_view_desc = D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC {
                    FourCC: 0,
                    ViewDimension: D3D11_VPIV_DIMENSION_TEXTURE2D,
                    Anonymous: windows::Win32::Graphics::Direct3D11::D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC_0 {
                        Texture2D: windows::Win32::Graphics::Direct3D11::D3D11_TEX2D_VPIV {
                            MipSlice: 0,
                            ArraySlice: 0,
                        },
                    },
                };

                let mut chosen_in: Option<(String, ID3D11Texture2D, ID3D11VideoProcessorInputView)> = None;
                let mut last_err = String::new();
                for (label, bind) in vp_in_candidates {
                    if let Ok(tex) = create_rgba_tex(&sctx.device, w, h, frame.data(), bind) {
                        let mut iv: Option<ID3D11VideoProcessorInputView> = None;
                        match unsafe {
                            vdev.CreateVideoProcessorInputView(&tex, &vp_enum, &in_view_desc, Some(&mut iv))
                        } {
                            Ok(()) => {
                                chosen_in = Some((label.to_string(), tex, iv.unwrap()));
                                break;
                            }
                            Err(e) => {
                                last_err = format!("{label}: {e}");
                            }
                        }
                    }
                }
                let (bind_label, _vp_src_tex, in_view) = chosen_in
                    .ok_or_else(|| format!("CreateVideoProcessorInputView thất bại mọi BindFlags ({last_err})"))?;
                println!("    [1C info] VP input view hoạt động với BindFlags={bind_label}");

                let out_view_desc = D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC {
                    ViewDimension: D3D11_VPOV_DIMENSION_TEXTURE2D,
                    Anonymous: windows::Win32::Graphics::Direct3D11::D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC_0 {
                        Texture2D: windows::Win32::Graphics::Direct3D11::D3D11_TEX2D_VPOV {
                            MipSlice: 0,
                        },
                    },
                };
                let mut out_view: Option<ID3D11VideoProcessorOutputView> = None;
                unsafe {
                    vdev.CreateVideoProcessorOutputView(&nv12_tex, &vp_enum, &out_view_desc, Some(&mut out_view))
                        .map_err(|e| format!("CreateVideoProcessorOutputView: {e}"))?;
                }
                let out_view = out_view.unwrap();

                let mut stream = D3D11_VIDEO_PROCESSOR_STREAM {
                    Enable: true.into(),
                    pInputSurface: std::mem::ManuallyDrop::new(Some(in_view.clone())),
                    ..Default::default()
                };

                let blt_once = || -> Result<(), String> {
                    unsafe {
                        vctx.VideoProcessorBlt(&vp, &out_view, 0, &[stream.clone()])
                            .map_err(|e| format!("VideoProcessorBlt: {e}"))
                    }
                };

                // Warmup 10 lần
                for _ in 0..10 {
                    blt_once()?;
                }
                unsafe {
                    sctx.context.Flush();
                }

                let iters = 60;
                let mut blt_err: Option<String> = None;
                let (gpu_total_ms, wall_total_ms) = timer.measure_ms(&sctx.context, || {
                    for _ in 0..iters {
                        if let Err(e) = blt_once() {
                            blt_err = Some(e);
                            break;
                        }
                    }
                })?;
                if let Some(e) = blt_err {
                    unsafe {
                        std::mem::ManuallyDrop::drop(&mut stream.pInputSurface);
                    }
                    return Err(e);
                }
                let wall_ms = wall_total_ms / iters as f64;
                let gpu_ms = gpu_total_ms / iters as f64;

                let got_nv12 = download_nv12(&sctx.device, &sctx.context, &nv12_tex, w, h)?;
                let (ym, ymean, uvm, uvmean) = compare_nv12(&got_nv12, &cpu_nv12, w, h);

                unsafe {
                    std::mem::ManuallyDrop::drop(&mut stream.pInputSurface);
                }
                Ok(VpMetrics {
                    gpu_ms,
                    wall_ms,
                    ym,
                    ymean,
                    uvm,
                    uvmean,
                    used_vc1,
                })
            })();

            match test_1c {
                Ok(m) => {
                    println!(
                        "  [1C] VideoProcessorBlt (vc1={}): THÀNH CÔNG | GPU={:.3} ms, wall={:.3} ms | sai lệch vs CPU: Y(max={}, mean={:.4}), UV(max={}, mean={:.4})",
                        m.used_vc1, m.gpu_ms, m.wall_ms, m.ym, m.ymean, m.uvm, m.uvmean
                    );
                }
                Err(e) => {
                    println!("  [1C] VideoProcessorBlt: THẤT BẠI ({e})");
                }
            }
        }

        Ok(())
    }

    // =========================================================================
    // SPIKE 2: TEXTURE GIẢI MÃ PHẦN CỨNG (IMFSourceReader + MF_SOURCE_READER_D3D_MANAGER)
    // =========================================================================
    fn spike_hw_decode(sctx: &SpikeCtx) -> Result<(), String> {
        println!("\n================================================================");
        println!("[SPIKE 2] TEXTURE GIẢI MÃ PHẦN CỨNG (IMFSourceReader + D3D11)");
        println!("================================================================");

        let tmp_dir = std::env::temp_dir().join("nz_media_gpu_spike");
        let _ = std::fs::create_dir_all(&tmp_dir);
        let clip_path = tmp_dir.join("spike_decode_1080x1920.mp4");

        // Tạo clip mẫu 60 khung 1080x1920 H.264
        let w = 1080u32;
        let h = 1920u32;
        let n_frames = 60u32;
        {
            let opts = VideoOptions {
                width: w,
                height: h,
                fps: Rational::new(30, 1).unwrap(),
                video_bitrate_kbps: 8000,
                audio_bitrate_kbps: 128,
            };
            let mut writer =
                MfVideoWriter::create(&clip_path, opts, false).map_err(|e| format!("create clip: {e}"))?;
            for i in 0..n_frames {
                let f = make_test_frame(w, h, i);
                writer
                    .write_frame(&f)
                    .map_err(|e| format!("write clip frame {i}: {e}"))?;
            }
            Box::new(writer).finish().map_err(|e| format!("finish clip: {e}"))?;
        }
        println!("  Đã tạo clip mẫu 1080x1920 ({n_frames} khung): {}", clip_path.display());

        // Đọc khung 0 bằng CPU MfVideoReader làm tham chiếu
        let cpu_frame0 = {
            let mut r = MfVideoReader::open(&clip_path).map_err(|e| format!("cpu open: {e}"))?;
            r.read_frame()
                .map_err(|e| format!("cpu read_frame: {e}"))?
                .ok_or("cpu reader EOF sớm")?
        };

        // Mở bằng IMFSourceReader + MF_SOURCE_READER_D3D_MANAGER + HW transforms
        let reader: IMFSourceReader = unsafe {
            let mut attrs: Option<IMFAttributes> = None;
            MFCreateAttributes(&mut attrs, 2).map_err(|e| format!("MFCreateAttributes: {e}"))?;
            let a = attrs.as_ref().unwrap();
            a.SetUnknown(&MF_SOURCE_READER_D3D_MANAGER, &sctx.manager)
                .map_err(|e| format!("SetUnknown(D3D_MANAGER): {e}"))?;
            a.SetUINT32(&MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS, 1)
                .map_err(|e| format!("SetUINT32(HW): {e}"))?;
            let url = HSTRING::from(clip_path.as_os_str());
            MFCreateSourceReaderFromURL(&url, attrs.as_ref())
                .map_err(|e| format!("MFCreateSourceReaderFromURL: {e}"))?
        };

        let video_stream = MF_SOURCE_READER_FIRST_VIDEO_STREAM.0 as u32;
        unsafe {
            let mt = MFCreateMediaType().map_err(|e| format!("MFCreateMediaType: {e}"))?;
            mt.SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Video)
                .map_err(|e| format!("SetGUID(Video): {e}"))?;
            mt.SetGUID(&MF_MT_SUBTYPE, &MFVideoFormat_NV12)
                .map_err(|e| format!("SetGUID(NV12): {e}"))?;
            reader
                .SetCurrentMediaType(video_stream, None, &mt)
                .map_err(|e| format!("SetCurrentMediaType(NV12): {e}"))?;
        }

        // Kiểm tra MFT giải mã thực tế qua IMFSourceReaderEx
        if let Ok(reader_ex) = reader.cast::<IMFSourceReaderEx>() {
            let mut idx = 0u32;
            loop {
                let mut cat = GUID::zeroed();
                let mut tf: Option<IMFTransform> = None;
                let hr = unsafe {
                    reader_ex.GetTransformForStream(video_stream, idx, Some(&mut cat), &mut tf)
                };
                if hr.is_err() {
                    break;
                }
                if let Some(t) = tf {
                    let name = unsafe { t.GetAttributes() }
                        .ok()
                        .and_then(|a| get_attr_string(&a, &MFT_FRIENDLY_NAME_Attribute))
                        .unwrap_or_else(|| "<không rõ>".to_string());
                    let is_async = unsafe { t.GetAttributes() }
                        .ok()
                        .and_then(|a| unsafe { a.GetUINT32(&MF_TRANSFORM_ASYNC).ok() })
                        .unwrap_or(0);
                    println!("  [Decoder MFT #{idx}] name=\"{name}\" | async={is_async}");
                }
                idx += 1;
            }
        }

        // Chuẩn bị texture NV12 có SRV + compute shader NV12->RGBA8
        let cs_nv12_to_rgba = compile_cs(&sctx.device, HLSL_NV12_TO_RGBA, "cs_main")?;
        let srv_nv12_tex = create_empty_tex(
            &sctx.device,
            w,
            h,
            DXGI_FORMAT_NV12,
            D3D11_BIND_SHADER_RESOURCE.0 as u32,
        )?;
        let mk_srv = |fmt: DXGI_FORMAT| -> Result<ID3D11ShaderResourceView, String> {
            let desc = D3D11_SHADER_RESOURCE_VIEW_DESC {
                Format: fmt,
                ViewDimension: D3D_SRV_DIMENSION_TEXTURE2D,
                Anonymous: windows::Win32::Graphics::Direct3D11::D3D11_SHADER_RESOURCE_VIEW_DESC_0 {
                    Texture2D: D3D11_TEX2D_SRV {
                        MostDetailedMip: 0,
                        MipLevels: 1,
                    },
                },
            };
            let mut srv: Option<ID3D11ShaderResourceView> = None;
            unsafe {
                sctx.device
                    .CreateShaderResourceView(&srv_nv12_tex, Some(&desc), Some(&mut srv))
                    .map_err(|e| format!("CreateSRV({fmt:?} on NV12): {e}"))?;
            }
            Ok(srv.unwrap())
        };
        let srv_y = mk_srv(DXGI_FORMAT_R8_UNORM)?;
        let srv_uv = mk_srv(DXGI_FORMAT_R8G8_UNORM)?;

        let rgba_out_tex = create_empty_tex(
            &sctx.device,
            w,
            h,
            DXGI_FORMAT_R8G8B8A8_UNORM,
            D3D11_BIND_UNORDERED_ACCESS.0 as u32,
        )?;
        let mut rgba_uav: Option<ID3D11UnorderedAccessView> = None;
        unsafe {
            sctx.device
                .CreateUnorderedAccessView(&rgba_out_tex, None, Some(&mut rgba_uav))
                .map_err(|e| format!("CreateUAV(RGBA): {e}"))?;
        }
        let rgba_uav = rgba_uav.unwrap();
        let cb = create_cbuffer(
            &sctx.device,
            &SizeParams {
                width: w,
                height: h,
                pad0: 0,
                pad1: 0,
            },
        )?;

        let mut decoded = 0u32;
        let mut dxgi_frames = 0u32;
        let t_start = Instant::now();

        loop {
            let mut flags = 0u32;
            let mut sample = None;
            unsafe {
                reader
                    .ReadSample(video_stream, 0, None, Some(&mut flags), None, Some(&mut sample))
                    .map_err(|e| format!("ReadSample: {e}"))?;
            }
            if (flags & MF_SOURCE_READERF_ENDOFSTREAM.0 as u32) != 0 {
                break;
            }
            let Some(sample) = sample else {
                continue;
            };

            let buf = unsafe {
                sample
                    .GetBufferByIndex(0)
                    .map_err(|e| format!("GetBufferByIndex: {e}"))?
            };

            if let Ok(dxgi_buf) = buf.cast::<IMFDXGIBuffer>() {
                dxgi_frames += 1;
                let mut tex_ptr: Option<ID3D11Texture2D> = None;
                unsafe {
                    dxgi_buf
                        .GetResource(&ID3D11Texture2D::IID, (&mut tex_ptr as *mut Option<ID3D11Texture2D>).cast())
                        .map_err(|e| format!("IMFDXGIBuffer::GetResource: {e}"))?;
                }
                let src_tex = tex_ptr.ok_or("decoded texture null")?;
                let sub_idx = unsafe {
                    dxgi_buf
                        .GetSubresourceIndex()
                        .map_err(|e| format!("GetSubresourceIndex: {e}"))?
                };

                if decoded == 0 {
                    let mut d = D3D11_TEXTURE2D_DESC::default();
                    unsafe {
                        src_tex.GetDesc(&mut d);
                    }
                    let has_srv = (d.BindFlags & D3D11_BIND_SHADER_RESOURCE.0 as u32) != 0;
                    let has_dec = (d.BindFlags & 0x200) != 0; // D3D11_BIND_DECODER
                    println!(
                        "  [Khung 0 IMFDXGIBuffer] subresource={sub_idx}, {}x{}, ArraySize={}, Format={:?}, BindFlags=0x{:X} (SRV={has_srv}, DECODER={has_dec}), Usage={:?}, Misc=0x{:X}",
                        d.Width, d.Height, d.ArraySize, d.Format, d.BindFlags, d.Usage, d.MiscFlags
                    );
                }

                // CopySubresourceRegion (cắt đúng w x h phòng coded_height > display_height)
                let src_box = D3D11_BOX {
                    left: 0,
                    top: 0,
                    front: 0,
                    right: w,
                    bottom: h,
                    back: 1,
                };
                unsafe {
                    sctx.context.CopySubresourceRegion(
                        &srv_nv12_tex,
                        0,
                        0,
                        0,
                        0,
                        &src_tex,
                        sub_idx,
                        Some(&src_box),
                    );

                    // Chạy CS NV12 -> RGBA8
                    sctx.context.CSSetShader(&cs_nv12_to_rgba, None);
                    sctx.context.CSSetConstantBuffers(0, Some(&[Some(cb.clone())]));
                    sctx.context
                        .CSSetShaderResources(0, Some(&[Some(srv_y.clone()), Some(srv_uv.clone())]));
                    sctx.context.CSSetUnorderedAccessViews(
                        0,
                        1,
                        Some([Some(rgba_uav.clone())].as_ptr()),
                        None,
                    );
                    sctx.context.Dispatch(w.div_ceil(16), h.div_ceil(16), 1);
                    sctx.context
                        .CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
                    sctx.context.CSSetShaderResources(0, Some(&[None, None]));
                }

                if decoded == 0 {
                    let gpu_rgba0 = download_rgba(&sctx.device, &sctx.context, &rgba_out_tex, w, h)?;
                    let (max_d, mean_d) = compare_rgba(&gpu_rgba0, cpu_frame0.data());
                    println!(
                        "  [Đối chiếu khung 0 GPU decode+CS vs CPU MfVideoReader] max_diff={max_d}, mean_diff={mean_d:.4}"
                    );
                }
            } else if decoded == 0 {
                println!("  [CẢNH BÁO] Buffer khung 0 KHÔNG triển khai IMFDXGIBuffer (fallback CPU?)");
            }

            decoded += 1;
        }
        unsafe {
            sctx.context.Flush();
        }
        let elapsed = t_start.elapsed().as_secs_f64();
        let fps = decoded as f64 / elapsed.max(1e-6);
        println!(
            "  [Kết quả giải mã 1080x1920] {decoded} khung ({dxgi_frames} khung DXGI zero-copy) trong {:.1} ms => {fps:.1} fps ({:.2} ms/khung)",
            elapsed * 1000.0,
            (elapsed * 1000.0) / decoded.max(1) as f64
        );

        let _ = std::fs::remove_file(&clip_path);
        Ok(())
    }

    // =========================================================================
    // SPIKE 3: MÃ HÓA 4K60 (600 KHUNG 3840x2160 NV12) — PHẦN CỨNG vs CPU
    // =========================================================================
    fn spike_4k60_encode(sctx: &SpikeCtx, hw_frames: u32, cpu_frames: u32) -> Result<(), String> {
        println!("\n================================================================");
        println!("[SPIKE 3] MÃ HÓA 4K60 (3840x2160@60fps): PHẦN CỨNG ({hw_frames} khung) vs CPU ({cpu_frames} khung)");
        println!("================================================================");

        let w = 3840u32;
        let h = 2160u32;
        let fps_num = 60u32;
        let fps_den = 1u32;
        let bitrate_kbps = 30_000u32;
        let frame_dur_100ns = (10_000_000i64 * fps_den as i64) / fps_num as i64;

        let tmp_dir = std::env::temp_dir().join("nz_media_gpu_spike");
        let _ = std::fs::create_dir_all(&tmp_dir);
        let hw_out_path = tmp_dir.join("spike_4k60_hw.mp4");
        let cpu_out_path = tmp_dir.join("spike_4k60_cpu.mp4");

        // Chuẩn bị vòng 8 texture NV12 4K tổng hợp trên VRAM (có chuyển động thật để encoder làm việc thật)
        let ring_len = 8usize;
        println!("  Đang dựng vòng {ring_len} texture NV12 3840x2160 tổng hợp trên VRAM...");
        let cs_rgba_to_nv12 = compile_cs(&sctx.device, HLSL_RGBA_TO_NV12, "cs_main")?;
        let cb = create_cbuffer(
            &sctx.device,
            &SizeParams {
                width: w,
                height: h,
                pad0: 0,
                pad1: 0,
            },
        )?;

        // Tạo 8 texture NV12 4K bằng CS UAV (1B) để kiểm chứng NVENC nhận trực tiếp texture NV12 do CS ghi!
        let mut nv12_ring: Vec<ID3D11Texture2D> = Vec::with_capacity(ring_len);
        let mut rgba_cpu_ring: Vec<Frame> = Vec::with_capacity(ring_len);
        let gx = (w / 2).div_ceil(8);
        let gy = (h / 2).div_ceil(8);

        let mut built_with = "CS UAV (R8+R8G8)";
        for i in 0..ring_len {
            let f = make_test_frame(w, h, i as u32 * 5);
            let src_rgba = create_rgba_tex(
                &sctx.device,
                w,
                h,
                f.data(),
                D3D11_BIND_SHADER_RESOURCE.0 as u32,
            )?;
            rgba_cpu_ring.push(f);

            let cs_try = (|| -> Result<ID3D11Texture2D, String> {
                let nv12_tex = create_empty_tex(
                    &sctx.device,
                    w,
                    h,
                    DXGI_FORMAT_NV12,
                    (D3D11_BIND_UNORDERED_ACCESS.0 | D3D11_BIND_SHADER_RESOURCE.0) as u32,
                )?;
                let mut srv: Option<ID3D11ShaderResourceView> = None;
                unsafe {
                    sctx.device
                        .CreateShaderResourceView(&src_rgba, None, Some(&mut srv))
                        .map_err(|e| format!("SRV: {e}"))?;
                }
                let mk_uav = |fmt: DXGI_FORMAT| -> Result<ID3D11UnorderedAccessView, String> {
                    let desc = D3D11_UNORDERED_ACCESS_VIEW_DESC {
                        Format: fmt,
                        ViewDimension: D3D11_UAV_DIMENSION_TEXTURE2D,
                        Anonymous: windows::Win32::Graphics::Direct3D11::D3D11_UNORDERED_ACCESS_VIEW_DESC_0 {
                            Texture2D: D3D11_TEX2D_UAV { MipSlice: 0 },
                        },
                    };
                    let mut uav = None;
                    unsafe {
                        sctx.device
                            .CreateUnorderedAccessView(&nv12_tex, Some(&desc), Some(&mut uav))
                            .map_err(|e| format!("UAV({fmt:?}): {e}"))?;
                    }
                    Ok(uav.unwrap())
                };
                let uav_y = mk_uav(DXGI_FORMAT_R8_UNORM)?;
                let uav_uv = mk_uav(DXGI_FORMAT_R8G8_UNORM)?;
                unsafe {
                    sctx.context.CSSetShader(&cs_rgba_to_nv12, None);
                    sctx.context.CSSetConstantBuffers(0, Some(&[Some(cb.clone())]));
                    sctx.context.CSSetShaderResources(0, Some(&[srv]));
                    sctx.context.CSSetUnorderedAccessViews(
                        0,
                        2,
                        Some([Some(uav_y), Some(uav_uv)].as_ptr()),
                        None,
                    );
                    sctx.context.Dispatch(gx, gy, 1);
                    sctx.context
                        .CSSetUnorderedAccessViews(0, 2, Some([None, None].as_ptr()), None);
                    sctx.context.CSSetShaderResources(0, Some(&[None]));
                }
                Ok(nv12_tex)
            })();

            let nv12_tex = match cs_try {
                Ok(t) => t,
                Err(_) => {
                    built_with = "VideoProcessorBlt";
                    let src_vp = create_rgba_tex(
                        &sctx.device,
                        w,
                        h,
                        rgba_cpu_ring[i].data(),
                        D3D11_BIND_RENDER_TARGET.0 as u32,
                    )?;
                    let vdev: ID3D11VideoDevice = sctx.device.cast().map_err(|e| format!("{e}"))?;
                    let vctx: ID3D11VideoContext = sctx.context.cast().map_err(|e| format!("{e}"))?;
                    let vp_content = D3D11_VIDEO_PROCESSOR_CONTENT_DESC {
                        InputFrameFormat: D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE,
                        InputFrameRate: DXGI_RATIONAL {
                            Numerator: fps_num,
                            Denominator: fps_den,
                        },
                        InputWidth: w,
                        InputHeight: h,
                        OutputFrameRate: DXGI_RATIONAL {
                            Numerator: fps_num,
                            Denominator: fps_den,
                        },
                        OutputWidth: w,
                        OutputHeight: h,
                        Usage: D3D11_VIDEO_USAGE_PLAYBACK_NORMAL,
                    };
                    let vp_enum = unsafe { vdev.CreateVideoProcessorEnumerator(&vp_content).map_err(|e| format!("{e}"))? };
                    let vp = unsafe { vdev.CreateVideoProcessor(&vp_enum, 0).map_err(|e| format!("{e}"))? };
                    if let Ok(vctx1) = sctx.context.cast::<ID3D11VideoContext1>() {
                        unsafe {
                            vctx1.VideoProcessorSetStreamColorSpace1(&vp, 0, DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709);
                            vctx1.VideoProcessorSetOutputColorSpace1(&vp, DXGI_COLOR_SPACE_YCBCR_STUDIO_G22_LEFT_P709);
                        }
                    }
                    let nv12_tex = create_empty_tex(
                        &sctx.device,
                        w,
                        h,
                        DXGI_FORMAT_NV12,
                        D3D11_BIND_RENDER_TARGET.0 as u32,
                    )?;
                    let in_desc = D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC {
                        FourCC: 0,
                        ViewDimension: D3D11_VPIV_DIMENSION_TEXTURE2D,
                        Anonymous: windows::Win32::Graphics::Direct3D11::D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC_0 {
                            Texture2D: windows::Win32::Graphics::Direct3D11::D3D11_TEX2D_VPIV { MipSlice: 0, ArraySlice: 0 },
                        },
                    };
                    let out_desc = D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC {
                        ViewDimension: D3D11_VPOV_DIMENSION_TEXTURE2D,
                        Anonymous: windows::Win32::Graphics::Direct3D11::D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC_0 {
                            Texture2D: windows::Win32::Graphics::Direct3D11::D3D11_TEX2D_VPOV { MipSlice: 0 },
                        },
                    };
                    unsafe {
                        let mut iv = None;
                        vdev.CreateVideoProcessorInputView(&src_vp, &vp_enum, &in_desc, Some(&mut iv)).map_err(|e| format!("VP in: {e}"))?;
                        let mut ov = None;
                        vdev.CreateVideoProcessorOutputView(&nv12_tex, &vp_enum, &out_desc, Some(&mut ov)).map_err(|e| format!("VP out: {e}"))?;
                        let mut st = D3D11_VIDEO_PROCESSOR_STREAM {
                            Enable: true.into(),
                            pInputSurface: std::mem::ManuallyDrop::new(iv),
                            ..Default::default()
                        };
                        vctx.VideoProcessorBlt(&vp, ov.as_ref().unwrap(), 0, &[st.clone()]).map_err(|e| format!("VP blt: {e}"))?;
                        std::mem::ManuallyDrop::drop(&mut st.pInputSurface);
                    }
                    nv12_tex
                }
            };
            nv12_ring.push(nv12_tex);
        }
        unsafe {
            sctx.context.Flush();
        }
        println!("  Đã dựng xong vòng {ring_len} texture NV12 4K bằng: {built_with}");

        // --- 3A. Mã hóa phần cứng 4K60 ---
        let (hw_fps, hw_total_ms, enc_name) =
            run_hw_encode_4k(sctx, &hw_out_path, w, h, fps_num, fps_den, bitrate_kbps, frame_dur_100ns, &nv12_ring, hw_frames)?;

        let hw_bytes = std::fs::metadata(&hw_out_path).map(|m| m.len()).unwrap_or(0);
        println!(
            "  [3A - HW 4K60 NV12 texture -> MP4] {hw_frames} khung trong {hw_total_ms:.1} ms => {hw_fps:.1} fps ({:.2} ms/khung) | file={:.2} MB | MFT=\"{enc_name}\"",
            hw_total_ms / hw_frames as f64,
            hw_bytes as f64 / (1024.0 * 1024.0)
        );

        // Kiểm chứng đọc lại file MP4 4K vừa mã hóa
        {
            let r = MfVideoReader::open(&hw_out_path).map_err(|e| format!("verify 4K mp4: {e}"))?;
            let info = r.info();
            println!(
                "  [Xác minh file MP4 4K] {}x{} @ {}/{} fps, thời lượng {:.2}s",
                info.width,
                info.height,
                info.fps.num,
                info.fps.den,
                info.duration.as_secs_f64()
            );
        }

        // --- 3B. Mã hóa CPU 4K60 baseline (MfVideoWriter hiện tại, dùng CÙNG vòng 8 khung như HW!) ---
        if cpu_frames > 0 {
            let opts = VideoOptions {
                width: w,
                height: h,
                fps: Rational::new(fps_num, fps_den).unwrap(),
                video_bitrate_kbps: bitrate_kbps,
                audio_bitrate_kbps: 128,
            };
            let t_cpu = Instant::now();
            let mut cpu_writer = MfVideoWriter::create(&cpu_out_path, opts, false)
                .map_err(|e| format!("CPU MfVideoWriter create: {e}"))?;
            for i in 0..cpu_frames {
                let f = &rgba_cpu_ring[(i as usize) % rgba_cpu_ring.len()];
                cpu_writer
                    .write_frame(f)
                    .map_err(|e| format!("CPU write_frame {i}: {e}"))?;
            }
            Box::new(cpu_writer).finish().map_err(|e| format!("CPU finish: {e}"))?;
            let cpu_ms = t_cpu.elapsed().as_secs_f64() * 1000.0;
            let cpu_fps = cpu_frames as f64 / (cpu_ms / 1000.0).max(1e-6);
            let cpu_bytes = std::fs::metadata(&cpu_out_path).map(|m| m.len()).unwrap_or(0);
            println!(
                "  [3B - CPU 4K60 MfVideoWriter (cùng 8 khung động + RGBA->NV12)] {cpu_frames} khung trong {cpu_ms:.1} ms => {cpu_fps:.1} fps ({:.2} ms/khung) | file={:.2} MB | tăng tốc HW/CPU = {:.1}x",
                cpu_ms / cpu_frames as f64,
                cpu_bytes as f64 / (1024.0 * 1024.0),
                hw_fps / cpu_fps.max(1e-6)
            );
        }

        let _ = std::fs::remove_file(&hw_out_path);
        let _ = std::fs::remove_file(&cpu_out_path);
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    fn run_hw_encode_4k(
        sctx: &SpikeCtx,
        out_path: &Path,
        w: u32,
        h: u32,
        fps_num: u32,
        fps_den: u32,
        bitrate_kbps: u32,
        frame_dur_100ns: i64,
        nv12_ring: &[ID3D11Texture2D],
        total_frames: u32,
    ) -> Result<(f64, f64, String), String> {
        unsafe {
            let mut attrs: Option<IMFAttributes> = None;
            MFCreateAttributes(&mut attrs, 3).map_err(|e| format!("MFCreateAttributes: {e}"))?;
            let a = attrs.as_ref().unwrap();
            a.SetUnknown(&MF_SINK_WRITER_D3D_MANAGER, &sctx.manager)
                .map_err(|e| format!("SetUnknown(MF_SINK_WRITER_D3D_MANAGER): {e}"))?;
            a.SetUINT32(&MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS, 1)
                .map_err(|e| format!("SetUINT32(HW): {e}"))?;
            a.SetUINT32(&MF_SINK_WRITER_DISABLE_THROTTLING, 1)
                .map_err(|e| format!("SetUINT32(DISABLE_THROTTLING): {e}"))?;

            let url = HSTRING::from(out_path.as_os_str());
            let writer: IMFSinkWriter = MFCreateSinkWriterFromURL(&url, None, attrs.as_ref())
                .map_err(|e| format!("MFCreateSinkWriterFromURL(HW): {e}"))?;

            let out_mt = MFCreateMediaType().map_err(|e| format!("out_mt: {e}"))?;
            out_mt.SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Video).unwrap();
            out_mt.SetGUID(&MF_MT_SUBTYPE, &MFVideoFormat_H264).unwrap();
            out_mt.SetUINT32(&MF_MT_AVG_BITRATE, bitrate_kbps * 1000).unwrap();
            out_mt.SetUINT32(&MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive.0 as u32).unwrap();
            out_mt.SetUINT64(&MF_MT_FRAME_SIZE, pack_u64(w, h)).unwrap();
            out_mt.SetUINT64(&MF_MT_FRAME_RATE, pack_u64(fps_num, fps_den)).unwrap();
            out_mt.SetUINT32(&MF_MT_YUV_MATRIX, MFVideoTransferMatrix_BT709.0 as u32).unwrap();
            out_mt.SetUINT32(&MF_MT_VIDEO_NOMINAL_RANGE, MFNominalRange_16_235.0 as u32).unwrap();

            let stream_idx = writer
                .AddStream(&out_mt)
                .map_err(|e| format!("AddStream(H264 4K): {e}"))?;

            let in_mt = MFCreateMediaType().map_err(|e| format!("in_mt: {e}"))?;
            in_mt.SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Video).unwrap();
            in_mt.SetGUID(&MF_MT_SUBTYPE, &MFVideoFormat_NV12).unwrap();
            in_mt.SetUINT32(&MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive.0 as u32).unwrap();
            in_mt.SetUINT64(&MF_MT_FRAME_SIZE, pack_u64(w, h)).unwrap();
            in_mt.SetUINT64(&MF_MT_FRAME_RATE, pack_u64(fps_num, fps_den)).unwrap();
            in_mt.SetUINT32(&MF_MT_YUV_MATRIX, MFVideoTransferMatrix_BT709.0 as u32).unwrap();
            in_mt.SetUINT32(&MF_MT_VIDEO_NOMINAL_RANGE, MFNominalRange_16_235.0 as u32).unwrap();

            writer
                .SetInputMediaType(stream_idx, &in_mt, None)
                .map_err(|e| format!("SetInputMediaType(NV12 4K): {e}"))?;

            writer
                .BeginWriting()
                .map_err(|e| format!("BeginWriting(HW 4K): {e}"))?;

            // Kiểm tra tên MFT thật đang chạy trong SinkWriter!
            let mut enc_name = String::from("<không lấy được>");
            if let Ok(writer_ex) = writer.cast::<IMFSinkWriterEx>() {
                let mut ti = 0u32;
                loop {
                    let mut cat = GUID::zeroed();
                    let mut tf: Option<IMFTransform> = None;
                    if writer_ex
                        .GetTransformForStream(stream_idx, ti, Some(&mut cat), &mut tf)
                        .is_err()
                    {
                        break;
                    }
                    if let Some(t) = tf {
                        if let Ok(ta) = t.GetAttributes() {
                            let name = get_attr_string(&ta, &MFT_FRIENDLY_NAME_Attribute)
                                .unwrap_or_else(|| "<unnamed>".to_string());
                            let url_attr = get_attr_string(&ta, &MFT_ENUM_HARDWARE_URL_Attribute);
                            let is_async = ta.GetUINT32(&MF_TRANSFORM_ASYNC).unwrap_or(0);
                            println!(
                                "  [Encoder MFT #{ti}] name=\"{name}\" | async={is_async} | hw_url={}",
                                url_attr.as_deref().unwrap_or("-")
                            );
                            enc_name = name;
                        }
                    }
                    ti += 1;
                }
            }

            let t0 = Instant::now();
            for i in 0..total_frames {
                let tex = &nv12_ring[(i as usize) % nv12_ring.len()];
                let buf = MFCreateDXGISurfaceBuffer(&ID3D11Texture2D::IID, tex, 0, false)
                    .map_err(|e| format!("MFCreateDXGISurfaceBuffer({i}): {e}"))?;
                let len = buf
                    .cast::<IMF2DBuffer>()
                    .and_then(|b2d| b2d.GetContiguousLength())
                    .unwrap_or(w * h * 3 / 2);
                buf.SetCurrentLength(len)
                    .map_err(|e| format!("SetCurrentLength: {e}"))?;

                let sample = MFCreateSample().map_err(|e| format!("MFCreateSample: {e}"))?;
                sample.AddBuffer(&buf).map_err(|e| format!("AddBuffer: {e}"))?;
                sample
                    .SetSampleTime(i as i64 * frame_dur_100ns)
                    .map_err(|e| format!("SetSampleTime: {e}"))?;
                sample
                    .SetSampleDuration(frame_dur_100ns)
                    .map_err(|e| format!("SetSampleDuration: {e}"))?;

                writer
                    .WriteSample(stream_idx, &sample)
                    .map_err(|e| format!("WriteSample({i}): {e}"))?;
            }
            writer.Finalize().map_err(|e| format!("Finalize(HW 4K): {e}"))?;
            let total_ms = t0.elapsed().as_secs_f64() * 1000.0;
            let fps = total_frames as f64 / (total_ms / 1000.0).max(1e-6);
            Ok((fps, total_ms, enc_name))
        }
    }

    pub fn run() -> Result<(), String> {
        let args = parse_args();
        let report = collect_gpu_info().map_err(|e| format!("collect_gpu_info: {e}"))?;

        if args.json_only {
            println!("{}", report.to_json());
            return Ok(());
        }

        println!("{}", report.format_human());
        if args.only == "gpu-info" {
            return Ok(());
        }

        let chosen = args
            .gpu_index
            .or(report.recommended_adapter)
            .ok_or("Không tìm thấy adapter GPU phù hợp")?;

        let sctx = init_spike_ctx(chosen)?;
        println!(
            "\n[SPIKE ADAPTER] Đang dùng adapter #{}: {} (LUID=0x{:016X}) — đã kiểm chứng LUID khớp giữa DXGI, ID3D11Device và IMFDXGIDeviceManager.",
            sctx.adapter_index, sctx.adapter_name, sctx.adapter_luid
        );

        if args.only == "all" || args.only == "nv12" {
            spike_nv12_write(&sctx)?;
        }
        if args.only == "all" || args.only == "decode" {
            spike_hw_decode(&sctx)?;
        }
        if args.only == "all" || args.only == "encode" {
            spike_4k60_encode(&sctx, args.hw_frames, args.cpu_frames)?;
        }

        // Thử chọn adapter khác nếu có (xác nhận chọn adapter rõ ràng hoạt động)
        if args.only == "all" {
            println!("\n================================================================");
            println!("[SPIKE 4] KIỂM TRA CHỌN ADAPTER (--gpu <n>)");
            println!("================================================================");
            for a in &report.adapters {
                match init_spike_ctx(a.index) {
                    Ok(other) => {
                        println!(
                            "  --gpu {} ({}): OK (LUID khớp 0x{:016X}, software={})",
                            other.adapter_index, other.adapter_name, other.adapter_luid, a.is_software
                        );
                    }
                    Err(e) => {
                        println!(
                            "  --gpu {} ({}): Lỗi có kiểm soát ({e})",
                            a.index, a.name
                        );
                    }
                }
            }
        }

        Ok(())
    }
}
