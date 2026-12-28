//! Truy vấn thông tin GPU DXGI, khả năng D3D11/NV12 và MFT H.264 phần cứng của Media Foundation.
//!
//! Dùng cho lệnh chẩn đoán `nzm gpu-info [--json]` và chọn adapter mặc định.

use std::fmt::Write as _;

use nz_core::Result;

/// Báo cáo tổng hợp GPU & MFT phần cứng trên máy hiện tại.
#[derive(Debug, Clone)]
pub struct GpuInfoReport {
    pub adapters: Vec<AdapterReport>,
    pub recommended_adapter: Option<usize>,
    pub hw_h264_encoders: Vec<HwMftInfo>,
    pub hw_h264_decoders: Vec<HwMftInfo>,
}

/// Thông tin một adapter DXGI kèm khả năng D3D11 & Video Processor.
#[derive(Debug, Clone)]
pub struct AdapterReport {
    pub index: usize,
    pub name: String,
    pub vendor_id: u32,
    pub vendor_name: String,
    pub device_id: u32,
    pub dedicated_vram_mb: u64,
    pub shared_memory_mb: u64,
    pub luid: u64,
    pub luid_hex: String,
    pub is_software: bool,
    pub d3d11_ok: bool,
    pub video_support: bool,
    pub d3d11_video_device: bool,
    pub feature_level: String,
    pub compute_shaders: bool,
    pub typed_uav_load_additional: bool,
    pub nv12: Nv12FormatSupport,
    pub rgba8_uav: bool,
    pub bgra8_uav: bool,
    pub r8_uav: bool,
    pub r8g8_uav: bool,
    pub hw_h264_encoders: Vec<String>,
    pub hw_h264_decoders: Vec<String>,
    pub init_error: Option<String>,
}

/// Chi tiết hỗ trợ định dạng `DXGI_FORMAT_NV12` trên adapter.
#[derive(Debug, Clone, Default)]
pub struct Nv12FormatSupport {
    pub raw_flags: u32,
    pub texture2d: bool,
    pub shader_sample: bool,
    pub render_target: bool,
    pub typed_uav_store: bool,
    pub video_processor_input: bool,
    pub video_processor_output: bool,
    pub rgba8_vp_input: bool,
}

/// Thông tin một MFT phần cứng H.264 (mã hóa hoặc giải mã).
#[derive(Debug, Clone)]
pub struct HwMftInfo {
    pub friendly_name: String,
    pub clsid: String,
    pub hardware_url: Option<String>,
    pub vendor_id: Option<String>,
    pub flags: u32,
    pub adapter_indices: Vec<usize>,
}

/// Chọn chỉ số adapter mặc định tốt nhất:
/// bỏ qua adapter phần mềm, yêu cầu D3D11 hoạt động, ưu tiên có video support,
/// hãng NVIDIA > AMD > Intel > khác, rồi VRAM chuyên dụng lớn nhất.
pub fn pick_recommended_adapter(adapters: &[AdapterReport]) -> Option<usize> {
    adapters
        .iter()
        .filter(|a| !a.is_software && a.d3d11_ok)
        .max_by_key(|a| {
            let vendor_rank: u8 = match a.vendor_id {
                0x10DE => 3, // NVIDIA
                0x1002 => 2, // AMD
                0x8086 => 1, // Intel
                _ => 0,
            };
            (
                a.video_support as u8,
                (!a.hw_h264_encoders.is_empty()) as u8,
                vendor_rank,
                a.dedicated_vram_mb,
            )
        })
        .map(|a| a.index)
}

fn vendor_name_from_id(id: u32) -> &'static str {
    match id {
        0x10DE => "NVIDIA",
        0x1002 | 0x1022 => "AMD",
        0x8086 => "Intel",
        0x1414 => "Microsoft",
        0x5143 => "Qualcomm",
        _ => "Unknown",
    }
}

impl GpuInfoReport {
    /// Định dạng bảng văn bản dễ đọc cho CLI `nzm gpu-info`.
    pub fn format_human(&self) -> String {
        let mut s = String::new();
        let _ = writeln!(s, "=== nZ_Media GPU Info ===");
        match self.recommended_adapter {
            Some(idx) => {
                if let Some(a) = self.adapters.iter().find(|a| a.index == idx) {
                    let _ = writeln!(
                        s,
                        "Adapter đề xuất: #{idx} — {} ({}, {} MB VRAM)",
                        a.name, a.vendor_name, a.dedicated_vram_mb
                    );
                }
            }
            None => {
                let _ = writeln!(s, "Adapter đề xuất: không có (sẽ chạy CPU)");
            }
        }

        let _ = writeln!(s, "\n[Adapters DXGI: {}]", self.adapters.len());
        for a in &self.adapters {
            let tag = if Some(a.index) == self.recommended_adapter {
                " [RECOMMENDED]"
            } else if a.is_software {
                " [SOFTWARE]"
            } else {
                ""
            };
            let _ = writeln!(
                s,
                "  #{}: {} ({}, vid=0x{:04X}, did=0x{:04X}, LUID={}){tag}",
                a.index, a.name, a.vendor_name, a.vendor_id, a.device_id, a.luid_hex
            );
            let _ = writeln!(
                s,
                "      VRAM: {} MB dedicated | {} MB shared | FL: {} | VideoSupport: {} | VideoDevice: {}",
                a.dedicated_vram_mb,
                a.shared_memory_mb,
                a.feature_level,
                a.video_support,
                a.d3d11_video_device
            );
            let _ = writeln!(
                s,
                "      Compute: {} | TypedUAVLoadAdd: {} | UAV(RGBA8/BGRA8/R8/R8G8): {}/{}/{}/{}",
                a.compute_shaders,
                a.typed_uav_load_additional,
                a.rgba8_uav,
                a.bgra8_uav,
                a.r8_uav,
                a.r8g8_uav
            );
            let _ = writeln!(
                s,
                "      NV12: tex2d={} srv_sample={} rtv={} typed_uav={} vp_in={} vp_out={} (rgba8_vp_in={}) [raw=0x{:08X}]",
                a.nv12.texture2d,
                a.nv12.shader_sample,
                a.nv12.render_target,
                a.nv12.typed_uav_store,
                a.nv12.video_processor_input,
                a.nv12.video_processor_output,
                a.nv12.rgba8_vp_input,
                a.nv12.raw_flags
            );
            if !a.hw_h264_encoders.is_empty() || !a.hw_h264_decoders.is_empty() {
                let _ = writeln!(
                    s,
                    "      MFT theo LUID: enc=[{}] | dec=[{}]",
                    a.hw_h264_encoders.join(", "),
                    a.hw_h264_decoders.join(", ")
                );
            }
            if let Some(ref err) = a.init_error {
                let _ = writeln!(s, "      Init error: {err}");
            }
        }

        let _ = writeln!(s, "\n[HW H.264 Encoders (MFTEnumEx): {}]", self.hw_h264_encoders.len());
        for m in &self.hw_h264_encoders {
            let _ = writeln!(
                s,
                "  - {} | clsid={} | vendor={} | url={} | adapters={:?} | flags=0x{:X}",
                m.friendly_name,
                m.clsid,
                m.vendor_id.as_deref().unwrap_or("-"),
                m.hardware_url.as_deref().unwrap_or("-"),
                m.adapter_indices,
                m.flags
            );
        }

        let _ = writeln!(s, "\n[HW H.264 Decoders (MFTEnumEx): {}]", self.hw_h264_decoders.len());
        for m in &self.hw_h264_decoders {
            let _ = writeln!(
                s,
                "  - {} | clsid={} | vendor={} | url={} | adapters={:?} | flags=0x{:X}",
                m.friendly_name,
                m.clsid,
                m.vendor_id.as_deref().unwrap_or("-"),
                m.hardware_url.as_deref().unwrap_or("-"),
                m.adapter_indices,
                m.flags
            );
        }

        s
    }

    /// Xuất JSON đẹp không cần phụ thuộc serde cho `nzm gpu-info --json`.
    pub fn to_json(&self) -> String {
        let mut s = String::from("{\n");
        match self.recommended_adapter {
            Some(i) => {
                let _ = writeln!(s, "  \"recommended_adapter\": {i},");
            }
            None => {
                let _ = writeln!(s, "  \"recommended_adapter\": null,");
            }
        }

        s.push_str("  \"adapters\": [\n");
        for (idx, a) in self.adapters.iter().enumerate() {
            let comma = if idx + 1 < self.adapters.len() { "," } else { "" };
            s.push_str("    {\n");
            let _ = writeln!(s, "      \"index\": {},", a.index);
            let _ = writeln!(s, "      \"name\": {},", json_str(&a.name));
            let _ = writeln!(s, "      \"vendor_id\": {},", a.vendor_id);
            let _ = writeln!(s, "      \"vendor_name\": {},", json_str(&a.vendor_name));
            let _ = writeln!(s, "      \"device_id\": {},", a.device_id);
            let _ = writeln!(s, "      \"dedicated_vram_mb\": {},", a.dedicated_vram_mb);
            let _ = writeln!(s, "      \"shared_memory_mb\": {},", a.shared_memory_mb);
            let _ = writeln!(s, "      \"luid\": {},", a.luid);
            let _ = writeln!(s, "      \"luid_hex\": {},", json_str(&a.luid_hex));
            let _ = writeln!(s, "      \"is_software\": {},", a.is_software);
            let _ = writeln!(s, "      \"d3d11_ok\": {},", a.d3d11_ok);
            let _ = writeln!(s, "      \"video_support\": {},", a.video_support);
            let _ = writeln!(s, "      \"d3d11_video_device\": {},", a.d3d11_video_device);
            let _ = writeln!(s, "      \"feature_level\": {},", json_str(&a.feature_level));
            let _ = writeln!(s, "      \"compute_shaders\": {},", a.compute_shaders);
            let _ = writeln!(
                s,
                "      \"typed_uav_load_additional\": {},",
                a.typed_uav_load_additional
            );
            let _ = writeln!(s, "      \"rgba8_uav\": {},", a.rgba8_uav);
            let _ = writeln!(s, "      \"bgra8_uav\": {},", a.bgra8_uav);
            let _ = writeln!(s, "      \"r8_uav\": {},", a.r8_uav);
            let _ = writeln!(s, "      \"r8g8_uav\": {},", a.r8g8_uav);
            s.push_str("      \"nv12\": {\n");
            let _ = writeln!(s, "        \"raw_flags\": {},", a.nv12.raw_flags);
            let _ = writeln!(s, "        \"texture2d\": {},", a.nv12.texture2d);
            let _ = writeln!(s, "        \"shader_sample\": {},", a.nv12.shader_sample);
            let _ = writeln!(s, "        \"render_target\": {},", a.nv12.render_target);
            let _ = writeln!(s, "        \"typed_uav_store\": {},", a.nv12.typed_uav_store);
            let _ = writeln!(
                s,
                "        \"video_processor_input\": {},",
                a.nv12.video_processor_input
            );
            let _ = writeln!(
                s,
                "        \"video_processor_output\": {},",
                a.nv12.video_processor_output
            );
            let _ = writeln!(s, "        \"rgba8_vp_input\": {}", a.nv12.rgba8_vp_input);
            s.push_str("      },\n");
            let _ = writeln!(
                s,
                "      \"hw_h264_encoders\": {},",
                json_str_list(&a.hw_h264_encoders)
            );
            let _ = writeln!(
                s,
                "      \"hw_h264_decoders\": {},",
                json_str_list(&a.hw_h264_decoders)
            );
            match &a.init_error {
                Some(e) => {
                    let _ = writeln!(s, "      \"init_error\": {}", json_str(e));
                }
                None => {
                    let _ = writeln!(s, "      \"init_error\": null");
                }
            }
            let _ = writeln!(s, "    }}{comma}");
        }
        s.push_str("  ],\n");

        write_mft_array(&mut s, "hw_h264_encoders", &self.hw_h264_encoders, true);
        write_mft_array(&mut s, "hw_h264_decoders", &self.hw_h264_decoders, false);
        s.push_str("}\n");
        s
    }
}

fn write_mft_array(out: &mut String, key: &str, items: &[HwMftInfo], trailing_comma: bool) {
    let _ = writeln!(out, "  \"{key}\": [");
    for (idx, m) in items.iter().enumerate() {
        let comma = if idx + 1 < items.len() { "," } else { "" };
        out.push_str("    {\n");
        let _ = writeln!(out, "      \"friendly_name\": {},", json_str(&m.friendly_name));
        let _ = writeln!(out, "      \"clsid\": {},", json_str(&m.clsid));
        match &m.hardware_url {
            Some(u) => {
                let _ = writeln!(out, "      \"hardware_url\": {},", json_str(u));
            }
            None => {
                let _ = writeln!(out, "      \"hardware_url\": null,");
            }
        }
        match &m.vendor_id {
            Some(v) => {
                let _ = writeln!(out, "      \"vendor_id\": {},", json_str(v));
            }
            None => {
                let _ = writeln!(out, "      \"vendor_id\": null,");
            }
        }
        let _ = writeln!(out, "      \"flags\": {},", m.flags);
        let indices: Vec<String> = m.adapter_indices.iter().map(|i| i.to_string()).collect();
        let _ = writeln!(out, "      \"adapter_indices\": [{}]", indices.join(", "));
        let _ = writeln!(out, "    }}{comma}");
    }
    let end_comma = if trailing_comma { "," } else { "" };
    let _ = writeln!(out, "  ]{end_comma}");
}

fn json_str(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                let _ = write!(out, "\\u{:04x}", c as u32);
            }
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn json_str_list(items: &[String]) -> String {
    let parts: Vec<String> = items.iter().map(|s| json_str(s)).collect();
    format!("[{}]", parts.join(", "))
}

/// Thu thập toàn bộ thông tin GPU DXGI, hỗ trợ định dạng NV12 và MFT H.264 phần cứng.
#[cfg(windows)]
pub fn collect_gpu_info() -> Result<GpuInfoReport> {
    win_impl::collect_gpu_info_windows()
}

#[cfg(not(windows))]
pub fn collect_gpu_info() -> Result<GpuInfoReport> {
    Err(nz_core::Error::unsupported("gpu-info chỉ hỗ trợ trên Windows"))
}

#[cfg(windows)]
mod win_impl {
    use std::ffi::c_void;
    use std::mem::size_of;

    use nz_core::{Error, Result};
    use windows::core::{Interface, GUID};
    use windows::Win32::Foundation::HMODULE;
    use windows::Win32::Graphics::Direct3D::{
        D3D_DRIVER_TYPE_UNKNOWN, D3D_FEATURE_LEVEL, D3D_FEATURE_LEVEL_10_0,
        D3D_FEATURE_LEVEL_10_1, D3D_FEATURE_LEVEL_11_0, D3D_FEATURE_LEVEL_11_1,
    };
    use windows::Win32::Graphics::Direct3D11::{
        D3D11CreateDevice, ID3D11Device, ID3D11VideoDevice, D3D11_CREATE_DEVICE_BGRA_SUPPORT,
        D3D11_CREATE_DEVICE_VIDEO_SUPPORT, D3D11_FEATURE_D3D10_X_HARDWARE_OPTIONS,
        D3D11_FEATURE_D3D11_OPTIONS2, D3D11_FEATURE_DATA_D3D10_X_HARDWARE_OPTIONS,
        D3D11_FEATURE_DATA_D3D11_OPTIONS2, D3D11_FORMAT_SUPPORT_RENDER_TARGET,
        D3D11_FORMAT_SUPPORT_SHADER_SAMPLE, D3D11_FORMAT_SUPPORT_TEXTURE2D,
        D3D11_FORMAT_SUPPORT_TYPED_UNORDERED_ACCESS_VIEW, D3D11_SDK_VERSION,
        D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE, D3D11_VIDEO_PROCESSOR_CONTENT_DESC,
        D3D11_VIDEO_PROCESSOR_FORMAT_SUPPORT_INPUT, D3D11_VIDEO_PROCESSOR_FORMAT_SUPPORT_OUTPUT,
        D3D11_VIDEO_USAGE_PLAYBACK_NORMAL,
    };
    use windows::Win32::Graphics::Dxgi::Common::{
        DXGI_FORMAT_B8G8R8A8_UNORM, DXGI_FORMAT_NV12, DXGI_FORMAT_R8G8B8A8_UNORM,
        DXGI_FORMAT_R8G8_UNORM, DXGI_FORMAT_R8_UNORM, DXGI_RATIONAL,
    };
    use windows::Win32::Graphics::Dxgi::{
        CreateDXGIFactory1, IDXGIAdapter, IDXGIAdapter1, IDXGIFactory1,
        DXGI_ADAPTER_FLAG_SOFTWARE, DXGI_ERROR_NOT_FOUND,
    };
    use windows::Win32::Media::MediaFoundation::{
        IMFActivate, IMFAttributes, MFCreateAttributes, MFMediaType_Video, MFTEnum2, MFTEnumEx,
        MFVideoFormat_H264, MFT_CATEGORY_VIDEO_DECODER, MFT_CATEGORY_VIDEO_ENCODER,
        MFT_ENUM_ADAPTER_LUID, MFT_ENUM_FLAG_HARDWARE, MFT_ENUM_FLAG_SORTANDFILTER,
        MFT_ENUM_HARDWARE_URL_Attribute, MFT_ENUM_HARDWARE_VENDOR_ID_Attribute,
        MFT_FRIENDLY_NAME_Attribute, MFT_REGISTER_TYPE_INFO, MFT_TRANSFORM_CLSID_Attribute,
        MF_TRANSFORM_FLAGS_Attribute,
    };
    use windows::Win32::System::Com::CoTaskMemFree;

    use crate::gpu_info::{
        pick_recommended_adapter, vendor_name_from_id, AdapterReport, GpuInfoReport, HwMftInfo,
        Nv12FormatSupport,
    };
    use crate::mf_init::{ensure_mf_started, mf_err};

    fn fl_to_string(fl: D3D_FEATURE_LEVEL) -> String {
        match fl {
            D3D_FEATURE_LEVEL_11_1 => "11_1".to_string(),
            D3D_FEATURE_LEVEL_11_0 => "11_0".to_string(),
            D3D_FEATURE_LEVEL_10_1 => "10_1".to_string(),
            D3D_FEATURE_LEVEL_10_0 => "10_0".to_string(),
            other => format!("0x{:x}", other.0),
        }
    }

    fn utf16z_to_string(buf: &[u16]) -> String {
        let len = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
        String::from_utf16_lossy(&buf[..len])
    }

    fn guid_to_string(g: &GUID) -> String {
        format!(
            "{:08X}-{:04X}-{:04X}-{:02X}{:02X}-{:02X}{:02X}{:02X}{:02X}{:02X}{:02X}",
            g.data1,
            g.data2,
            g.data3,
            g.data4[0],
            g.data4[1],
            g.data4[2],
            g.data4[3],
            g.data4[4],
            g.data4[5],
            g.data4[6],
            g.data4[7]
        )
    }

    fn get_attr_string(attrs: &IMFAttributes, key: &GUID) -> Option<String> {
        unsafe {
            let len = attrs.GetStringLength(key).ok()? as usize;
            let mut buf = vec![0u16; len + 1];
            let mut out_len = 0u32;
            attrs.GetString(key, &mut buf, Some(&mut out_len)).ok()?;
            Some(utf16z_to_string(&buf))
        }
    }

    fn probe_adapter(index: usize, adapter: &IDXGIAdapter1) -> AdapterReport {
        let desc = match unsafe { adapter.GetDesc1() } {
            Ok(d) => d,
            Err(e) => {
                return AdapterReport {
                    index,
                    name: String::from("<GetDesc1 error>"),
                    vendor_id: 0,
                    vendor_name: String::from("Unknown"),
                    device_id: 0,
                    dedicated_vram_mb: 0,
                    shared_memory_mb: 0,
                    luid: 0,
                    luid_hex: String::from("0x0000000000000000"),
                    is_software: false,
                    d3d11_ok: false,
                    video_support: false,
                    d3d11_video_device: false,
                    feature_level: String::from("-"),
                    compute_shaders: false,
                    typed_uav_load_additional: false,
                    nv12: Nv12FormatSupport::default(),
                    rgba8_uav: false,
                    bgra8_uav: false,
                    r8_uav: false,
                    r8g8_uav: false,
                    hw_h264_encoders: Vec::new(),
                    hw_h264_decoders: Vec::new(),
                    init_error: Some(format!("GetDesc1 thất bại: {e}")),
                };
            }
        };

        let name = utf16z_to_string(&desc.Description);
        let vendor_id = desc.VendorId;
        let vendor_name = vendor_name_from_id(vendor_id).to_string();
        let device_id = desc.DeviceId;
        let dedicated_vram_mb = (desc.DedicatedVideoMemory as u64) / (1024 * 1024);
        let shared_memory_mb = (desc.SharedSystemMemory as u64) / (1024 * 1024);
        let luid = ((desc.AdapterLuid.HighPart as u64) << 32) | (desc.AdapterLuid.LowPart as u64);
        let luid_hex = format!("0x{luid:016X}");
        let is_software = (desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE.0 as u32) != 0;

        let levels = [
            D3D_FEATURE_LEVEL_11_1,
            D3D_FEATURE_LEVEL_11_0,
            D3D_FEATURE_LEVEL_10_1,
            D3D_FEATURE_LEVEL_10_0,
        ];

        let base_adapter: IDXGIAdapter = adapter.cast().unwrap();
        let mut device: Option<ID3D11Device> = None;
        let mut actual_fl = D3D_FEATURE_LEVEL::default();
        let mut video_support = true;
        let mut init_error = None;

        let hr_video = unsafe {
            D3D11CreateDevice(
                &base_adapter,
                D3D_DRIVER_TYPE_UNKNOWN,
                HMODULE::default(),
                D3D11_CREATE_DEVICE_VIDEO_SUPPORT | D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                Some(&levels),
                D3D11_SDK_VERSION,
                Some(&mut device),
                Some(&mut actual_fl),
                None,
            )
        };

        if hr_video.is_err() {
            video_support = false;
            let hr_plain = unsafe {
                D3D11CreateDevice(
                    &base_adapter,
                    D3D_DRIVER_TYPE_UNKNOWN,
                    HMODULE::default(),
                    D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                    Some(&levels),
                    D3D11_SDK_VERSION,
                    Some(&mut device),
                    Some(&mut actual_fl),
                    None,
                )
            };
            if let Err(e) = hr_plain {
                init_error = Some(format!(
                    "D3D11CreateDevice thất bại (video: {:?}, thường: {e})",
                    hr_video.err()
                ));
            }
        }

        let Some(dev) = device else {
            return AdapterReport {
                index,
                name,
                vendor_id,
                vendor_name,
                device_id,
                dedicated_vram_mb,
                shared_memory_mb,
                luid,
                luid_hex,
                is_software,
                d3d11_ok: false,
                video_support: false,
                d3d11_video_device: false,
                feature_level: String::from("-"),
                compute_shaders: false,
                typed_uav_load_additional: false,
                nv12: Nv12FormatSupport::default(),
                rgba8_uav: false,
                bgra8_uav: false,
                r8_uav: false,
                r8g8_uav: false,
                hw_h264_encoders: Vec::new(),
                hw_h264_decoders: Vec::new(),
                init_error,
            };
        };

        let feature_level = fl_to_string(actual_fl);
        let d3d11_video_device = dev.cast::<ID3D11VideoDevice>().is_ok();

        let compute_shaders = if actual_fl.0 >= D3D_FEATURE_LEVEL_11_0.0 {
            true
        } else {
            let mut hw_opts = D3D11_FEATURE_DATA_D3D10_X_HARDWARE_OPTIONS::default();
            unsafe {
                dev.CheckFeatureSupport(
                    D3D11_FEATURE_D3D10_X_HARDWARE_OPTIONS,
                    (&mut hw_opts as *mut D3D11_FEATURE_DATA_D3D10_X_HARDWARE_OPTIONS)
                        .cast::<c_void>(),
                    size_of::<D3D11_FEATURE_DATA_D3D10_X_HARDWARE_OPTIONS>() as u32,
                )
                .is_ok()
                    && hw_opts
                        .ComputeShaders_Plus_RawAndStructuredBuffers_Via_Shader_4_x
                        .as_bool()
            }
        };

        let mut opts2 = D3D11_FEATURE_DATA_D3D11_OPTIONS2::default();
        let typed_uav_load_additional = unsafe {
            dev.CheckFeatureSupport(
                D3D11_FEATURE_D3D11_OPTIONS2,
                (&mut opts2 as *mut D3D11_FEATURE_DATA_D3D11_OPTIONS2).cast::<c_void>(),
                size_of::<D3D11_FEATURE_DATA_D3D11_OPTIONS2>() as u32,
            )
            .is_ok()
                && opts2.TypedUAVLoadAdditionalFormats.as_bool()
        };

        let check_uav = |fmt| -> bool {
            unsafe { dev.CheckFormatSupport(fmt) }
                .map(|f| (f & D3D11_FORMAT_SUPPORT_TYPED_UNORDERED_ACCESS_VIEW.0 as u32) != 0)
                .unwrap_or(false)
        };

        let rgba8_uav = check_uav(DXGI_FORMAT_R8G8B8A8_UNORM);
        let bgra8_uav = check_uav(DXGI_FORMAT_B8G8R8A8_UNORM);
        let r8_uav = check_uav(DXGI_FORMAT_R8_UNORM);
        let r8g8_uav = check_uav(DXGI_FORMAT_R8G8_UNORM);

        let nv12_flags = unsafe { dev.CheckFormatSupport(DXGI_FORMAT_NV12) }.unwrap_or(0);
        let mut nv12 = Nv12FormatSupport {
            raw_flags: nv12_flags,
            texture2d: (nv12_flags & D3D11_FORMAT_SUPPORT_TEXTURE2D.0 as u32) != 0,
            shader_sample: (nv12_flags & D3D11_FORMAT_SUPPORT_SHADER_SAMPLE.0 as u32) != 0,
            render_target: (nv12_flags & D3D11_FORMAT_SUPPORT_RENDER_TARGET.0 as u32) != 0,
            typed_uav_store: (nv12_flags
                & D3D11_FORMAT_SUPPORT_TYPED_UNORDERED_ACCESS_VIEW.0 as u32)
                != 0,
            video_processor_input: false,
            video_processor_output: false,
            rgba8_vp_input: false,
        };

        if let Ok(vdev) = dev.cast::<ID3D11VideoDevice>() {
            let content = D3D11_VIDEO_PROCESSOR_CONTENT_DESC {
                InputFrameFormat: D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE,
                InputFrameRate: DXGI_RATIONAL {
                    Numerator: 60,
                    Denominator: 1,
                },
                InputWidth: 1920,
                InputHeight: 1080,
                OutputFrameRate: DXGI_RATIONAL {
                    Numerator: 60,
                    Denominator: 1,
                },
                OutputWidth: 1920,
                OutputHeight: 1080,
                Usage: D3D11_VIDEO_USAGE_PLAYBACK_NORMAL,
            };
            if let Ok(vp_enum) = unsafe { vdev.CreateVideoProcessorEnumerator(&content) } {
                if let Ok(f) = unsafe { vp_enum.CheckVideoProcessorFormat(DXGI_FORMAT_NV12) } {
                    nv12.video_processor_input =
                        (f & D3D11_VIDEO_PROCESSOR_FORMAT_SUPPORT_INPUT.0 as u32) != 0;
                    nv12.video_processor_output =
                        (f & D3D11_VIDEO_PROCESSOR_FORMAT_SUPPORT_OUTPUT.0 as u32) != 0;
                }
                if let Ok(f) =
                    unsafe { vp_enum.CheckVideoProcessorFormat(DXGI_FORMAT_R8G8B8A8_UNORM) }
                {
                    nv12.rgba8_vp_input =
                        (f & D3D11_VIDEO_PROCESSOR_FORMAT_SUPPORT_INPUT.0 as u32) != 0;
                }
            }
        }

        let hw_h264_encoders =
            enum_hw_mfts_for_adapter(MFT_CATEGORY_VIDEO_ENCODER, false, luid, vendor_id, is_software);
        let hw_h264_decoders =
            enum_hw_mfts_for_adapter(MFT_CATEGORY_VIDEO_DECODER, true, luid, vendor_id, is_software);

        AdapterReport {
            index,
            name,
            vendor_id,
            vendor_name,
            device_id,
            dedicated_vram_mb,
            shared_memory_mb,
            luid,
            luid_hex,
            is_software,
            d3d11_ok: true,
            video_support,
            d3d11_video_device,
            feature_level,
            compute_shaders,
            typed_uav_load_additional,
            nv12,
            rgba8_uav,
            bgra8_uav,
            r8_uav,
            r8g8_uav,
            hw_h264_encoders,
            hw_h264_decoders,
            init_error,
        }
    }

    fn parse_mft_vendor_id(s: &str) -> Option<u32> {
        // Dạng chuẩn Windows MF: "VEN_10DE", "VEN_1002", "VEN_8086"
        let hex = s
            .strip_prefix("VEN_")
            .or_else(|| s.strip_prefix("ven_"))
            .unwrap_or(s);
        u32::from_str_radix(hex.trim(), 16).ok()
    }

    fn enum_hw_mfts_for_adapter(
        category: GUID,
        is_decoder: bool,
        luid: u64,
        adapter_vendor_id: u32,
        is_software: bool,
    ) -> Vec<String> {
        if is_software {
            return Vec::new();
        }
        let h264 = MFT_REGISTER_TYPE_INFO {
            guidMajorType: MFMediaType_Video,
            guidSubtype: MFVideoFormat_H264,
        };
        let (in_ty, out_ty) = if is_decoder {
            (Some(&h264 as *const MFT_REGISTER_TYPE_INFO), None)
        } else {
            (None, Some(&h264 as *const MFT_REGISTER_TYPE_INFO))
        };

        unsafe {
            let mut attrs: Option<IMFAttributes> = None;
            if MFCreateAttributes(&mut attrs, 1).is_err() {
                return Vec::new();
            }
            if let Some(ref a) = attrs {
                let _ = a.SetUINT64(&MFT_ENUM_ADAPTER_LUID, luid);
            }

            let mut activates_ptr: *mut Option<IMFActivate> = std::ptr::null_mut();
            let mut count = 0u32;
            let flags = MFT_ENUM_FLAG_HARDWARE | MFT_ENUM_FLAG_SORTANDFILTER;
            if MFTEnum2(
                category,
                flags,
                in_ty,
                out_ty,
                attrs.as_ref(),
                &mut activates_ptr,
                &mut count,
            )
            .is_err()
            {
                return Vec::new();
            }

            let mut names = Vec::with_capacity(count as usize);
            if !activates_ptr.is_null() {
                let slice = std::slice::from_raw_parts_mut(activates_ptr, count as usize);
                for slot in slice.iter_mut() {
                    if let Some(act) = slot.take() {
                        let attr: IMFAttributes = act.cast().unwrap();
                        if let Some(v_str) =
                            get_attr_string(&attr, &MFT_ENUM_HARDWARE_VENDOR_ID_Attribute)
                        {
                            if let Some(mft_vid) = parse_mft_vendor_id(&v_str) {
                                if mft_vid != adapter_vendor_id {
                                    continue;
                                }
                            }
                        }
                        let name = get_attr_string(&attr, &MFT_FRIENDLY_NAME_Attribute)
                            .unwrap_or_else(|| String::from("<unnamed MFT>"));
                        names.push(name);
                    }
                }
                CoTaskMemFree(Some(activates_ptr.cast::<c_void>()));
            }
            names
        }
    }

    fn enum_hw_mfts_global(
        category: GUID,
        is_decoder: bool,
        adapters: &[AdapterReport],
    ) -> Vec<HwMftInfo> {
        let h264 = MFT_REGISTER_TYPE_INFO {
            guidMajorType: MFMediaType_Video,
            guidSubtype: MFVideoFormat_H264,
        };
        let (in_ty, out_ty) = if is_decoder {
            (Some(&h264 as *const MFT_REGISTER_TYPE_INFO), None)
        } else {
            (None, Some(&h264 as *const MFT_REGISTER_TYPE_INFO))
        };

        unsafe {
            let mut activates_ptr: *mut Option<IMFActivate> = std::ptr::null_mut();
            let mut count = 0u32;
            let flags = MFT_ENUM_FLAG_HARDWARE | MFT_ENUM_FLAG_SORTANDFILTER;
            if MFTEnumEx(
                category,
                flags,
                in_ty,
                out_ty,
                &mut activates_ptr,
                &mut count,
            )
            .is_err()
            {
                return Vec::new();
            }

            let mut out = Vec::with_capacity(count as usize);
            if !activates_ptr.is_null() {
                let slice = std::slice::from_raw_parts_mut(activates_ptr, count as usize);
                for slot in slice.iter_mut() {
                    if let Some(act) = slot.take() {
                        let attr: IMFAttributes = act.cast().unwrap();
                        let friendly_name = get_attr_string(&attr, &MFT_FRIENDLY_NAME_Attribute)
                            .unwrap_or_else(|| String::from("<unnamed MFT>"));
                        let clsid = attr
                            .GetGUID(&MFT_TRANSFORM_CLSID_Attribute)
                            .map(|g| guid_to_string(&g))
                            .unwrap_or_else(|_| String::from("-"));
                        let hardware_url =
                            get_attr_string(&attr, &MFT_ENUM_HARDWARE_URL_Attribute);
                        let vendor_id =
                            get_attr_string(&attr, &MFT_ENUM_HARDWARE_VENDOR_ID_Attribute);
                        let mft_flags = attr.GetUINT32(&MF_TRANSFORM_FLAGS_Attribute).unwrap_or(0);

                        let adapter_indices: Vec<usize> = adapters
                            .iter()
                            .filter(|a| {
                                let list = if is_decoder {
                                    &a.hw_h264_decoders
                                } else {
                                    &a.hw_h264_encoders
                                };
                                list.iter().any(|n| n == &friendly_name)
                            })
                            .map(|a| a.index)
                            .collect();

                        out.push(HwMftInfo {
                            friendly_name,
                            clsid,
                            hardware_url,
                            vendor_id,
                            flags: mft_flags,
                            adapter_indices,
                        });
                    }
                }
                CoTaskMemFree(Some(activates_ptr.cast::<c_void>()));
            }
            out
        }
    }

    pub fn collect_gpu_info_windows() -> Result<GpuInfoReport> {
        ensure_mf_started()?;

        let factory: IDXGIFactory1 = unsafe {
            CreateDXGIFactory1().map_err(|e| mf_err("CreateDXGIFactory1", e))?
        };

        let mut adapters = Vec::new();
        let mut idx = 0u32;
        loop {
            match unsafe { factory.EnumAdapters1(idx) } {
                Ok(adapter) => {
                    adapters.push(probe_adapter(idx as usize, &adapter));
                    idx += 1;
                }
                Err(e) if e.code() == DXGI_ERROR_NOT_FOUND => break,
                Err(e) => {
                    return Err(Error::Other(format!("EnumAdapters1({idx}) thất bại: {e}")));
                }
            }
        }

        let hw_h264_encoders = enum_hw_mfts_global(MFT_CATEGORY_VIDEO_ENCODER, false, &adapters);
        let hw_h264_decoders = enum_hw_mfts_global(MFT_CATEGORY_VIDEO_DECODER, true, &adapters);
        let recommended_adapter = pick_recommended_adapter(&adapters);

        Ok(GpuInfoReport {
            adapters,
            recommended_adapter,
            hw_h264_encoders,
            hw_h264_decoders,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn recommended_adapter_prefers_nvidia_then_vram_and_skips_software() {
        let mk = |index, vendor_id, vram, is_software, has_enc| AdapterReport {
            index,
            name: format!("GPU {index}"),
            vendor_id,
            vendor_name: vendor_name_from_id(vendor_id).to_string(),
            device_id: 1,
            dedicated_vram_mb: vram,
            shared_memory_mb: 8192,
            luid: index as u64 + 1,
            luid_hex: format!("0x{:016X}", index + 1),
            is_software,
            d3d11_ok: true,
            video_support: !is_software,
            d3d11_video_device: !is_software,
            feature_level: "11_1".to_string(),
            compute_shaders: true,
            typed_uav_load_additional: true,
            nv12: Nv12FormatSupport::default(),
            rgba8_uav: true,
            bgra8_uav: true,
            r8_uav: true,
            r8g8_uav: true,
            hw_h264_encoders: if has_enc {
                vec!["HW Enc".to_string()]
            } else {
                Vec::new()
            },
            hw_h264_decoders: Vec::new(),
            init_error: None,
        };

        let adapters = vec![
            mk(0, 0x8086, 128, false, true),   // Intel iGPU
            mk(1, 0x10DE, 8192, false, true),  // RTX 4060
            mk(2, 0x10DE, 12288, false, true), // RTX 5060 / 12GB
            mk(3, 0x1414, 0, true, false),     // Microsoft Basic Render Driver
        ];
        assert_eq!(pick_recommended_adapter(&adapters), Some(2));
    }

    #[cfg(windows)]
    #[test]
    fn collect_gpu_info_produces_valid_report_and_json() {
        let report = collect_gpu_info().expect("collect_gpu_info must succeed on Windows");
        assert!(!report.adapters.is_empty(), "phải có ít nhất 1 adapter DXGI");
        let text = report.format_human();
        assert!(text.contains("nZ_Media GPU Info"));
        let json = report.to_json();
        assert!(json.starts_with('{') && json.trim_end().ends_with('}'));
        assert!(json.contains("\"adapters\""));
        assert!(json.contains("\"hw_h264_encoders\""));
    }
}

