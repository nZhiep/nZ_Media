//! Các kiểu cấu hình, thông tin adapter và thống kê pool dùng chung cho `nz_gpu_d3d11`.

/// Tùy chọn khởi tạo `GpuContext`.
#[derive(Debug, Clone, Default)]
pub struct GpuOptions {
    /// Chỉ số adapter DXGI tường minh (`--gpu <n>`). `None` = tự chọn adapter tốt nhất.
    pub adapter: Option<usize>,
    /// Bật lớp debug D3D11 (`D3D11_CREATE_DEVICE_DEBUG`). Mặc định `false` để chạy nhanh.
    pub debug_layer: bool,
}

/// Định dạng pixel của ảnh trên VRAM (`GpuImage`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum GpuFormat {
    /// RGBA 8-bit/kênh, sRGB, straight alpha (`DXGI_FORMAT_R8G8B8A8_UNORM`).
    Rgba8,
    /// NV12 4:2:0 planar (Y + UV xen kẽ, `DXGI_FORMAT_NV12`), yêu cầu kích thước chẵn.
    Nv12,
}

impl GpuFormat {
    /// Ước lượng dung lượng VRAM (byte) cho kích thước `(w, h)`.
    pub fn byte_size(self, width: u32, height: u32) -> usize {
        let pixels = (width as usize).saturating_mul(height as usize);
        match self {
            GpuFormat::Rgba8 => pixels.saturating_mul(4),
            GpuFormat::Nv12 => pixels.saturating_mul(3) / 2,
        }
    }
}

/// Thông tin adapter DXGI đang được `GpuContext` sử dụng.
#[derive(Debug, Clone)]
pub struct AdapterInfo {
    pub index: usize,
    pub name: String,
    pub vendor_id: u32,
    pub vendor_name: String,
    pub device_id: u32,
    pub dedicated_vram_mb: u64,
    pub shared_memory_mb: u64,
    pub feature_level: String,
    pub luid: u64,
    pub luid_hex: String,
    /// `true` nếu GPU hỗ trợ ghi 2 UAV (`R8_UNORM` + `R8G8_UNORM`) trực tiếp lên texture NV12 (phương án chính 1B).
    pub nv12_uav_supported: bool,
    /// `true` nếu GPU hỗ trợ `VideoProcessorBlt` RGBA8 -> NV12 (phương án dự phòng 1C).
    pub nv12_vp_supported: bool,
}

/// Thống kê pool texture để theo dõi tái sử dụng và giới hạn VRAM.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct PoolStats {
    /// Tổng số texture đã cấp phát mới từ D3D11.
    pub created: u64,
    /// Tổng số lần lấy lại texture sẵn có từ pool.
    pub reused: u64,
    /// Số texture đang nằm chờ trong pool.
    pub cached_count: usize,
    /// Ước lượng VRAM (byte) của các texture đang nằm chờ trong pool.
    pub cached_bytes: usize,
}

pub(crate) fn vendor_name_from_id(id: u32) -> &'static str {
    match id {
        0x10DE => "NVIDIA",
        0x1002 | 0x1022 => "AMD",
        0x8086 => "Intel",
        0x1414 => "Microsoft",
        0x5143 => "Qualcomm",
        _ => "Unknown",
    }
}
