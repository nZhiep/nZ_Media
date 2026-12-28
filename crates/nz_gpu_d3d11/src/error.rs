//! Kiểu lỗi của `nz_gpu_d3d11`, phân biệt rõ `DeviceLost` để bên gọi fallback CPU đúng khung.

use std::fmt;

#[derive(Debug)]
pub enum GpuError {
    /// Nền tảng không hỗ trợ (vd không phải Windows) hoặc thiết bị thiếu tính năng cần thiết.
    Unsupported(String),
    /// Không tìm thấy adapter phù hợp hoặc chỉ số `--gpu` ngoài phạm vi.
    NoAdapter(String),
    /// GPU bị mất kết nối / TDR reset (`DXGI_ERROR_DEVICE_REMOVED` / `DEVICE_RESET` / `DEVICE_HUNG`).
    DeviceLost { reason_hr: i32, detail: String },
    /// Lỗi biên dịch hoặc nạp shader HLSL/DXBC.
    Shader(String),
    /// Tham số, kích thước hoặc định dạng đầu vào không hợp lệ.
    InvalidInput(String),
    /// Lỗi D3D11 / DXGI / Media Foundation khác.
    Backend(String),
}

pub type GpuResult<T> = std::result::Result<T, GpuError>;

impl GpuError {
    /// Trả về `true` nếu đây là lỗi mất thiết bị GPU (TDR / device removed / reset).
    pub fn is_device_lost(&self) -> bool {
        matches!(self, GpuError::DeviceLost { .. })
    }

    /// Chuyển sang `nz_core::Error` cho các tầng trên (ví dụ `nz_timeline`).
    pub fn into_core_error(self) -> nz_core::Error {
        match self {
            GpuError::Unsupported(s) => nz_core::Error::unsupported(s),
            GpuError::InvalidInput(s) => nz_core::Error::invalid("gpu", s),
            other => nz_core::Error::Other(other.to_string()),
        }
    }
}

impl fmt::Display for GpuError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            GpuError::Unsupported(s) => write!(f, "GPU không hỗ trợ: {s}"),
            GpuError::NoAdapter(s) => write!(f, "không chọn được adapter GPU: {s}"),
            GpuError::DeviceLost { reason_hr, detail } => {
                write!(
                    f,
                    "GPU bị mất kết nối (DeviceLost, hr=0x{:08X}): {detail}",
                    *reason_hr as u32
                )
            }
            GpuError::Shader(s) => write!(f, "lỗi shader GPU: {s}"),
            GpuError::InvalidInput(s) => write!(f, "tham số GPU không hợp lệ: {s}"),
            GpuError::Backend(s) => write!(f, "lỗi backend D3D11: {s}"),
        }
    }
}

impl std::error::Error for GpuError {}

impl From<nz_core::Error> for GpuError {
    fn from(e: nz_core::Error) -> Self {
        GpuError::InvalidInput(e.to_string())
    }
}

#[cfg(windows)]
pub(crate) fn map_d3d_err(
    device: Option<&windows::Win32::Graphics::Direct3D11::ID3D11Device>,
    ctx: &str,
    err: windows::core::Error,
) -> GpuError {
    use windows::Win32::Graphics::Dxgi::{
        DXGI_ERROR_DEVICE_HUNG, DXGI_ERROR_DEVICE_REMOVED, DXGI_ERROR_DEVICE_RESET,
        DXGI_ERROR_DRIVER_INTERNAL_ERROR,
    };

    let code = err.code();
    let is_lost_hr = code == DXGI_ERROR_DEVICE_REMOVED
        || code == DXGI_ERROR_DEVICE_RESET
        || code == DXGI_ERROR_DEVICE_HUNG
        || code == DXGI_ERROR_DRIVER_INTERNAL_ERROR;

    if is_lost_hr {
        let reason = device
            .map(|d| unsafe { d.GetDeviceRemovedReason() })
            .map(|r| match r {
                Ok(()) => code.0,
                Err(re) => re.code().0,
            })
            .unwrap_or(code.0);
        return GpuError::DeviceLost {
            reason_hr: reason,
            detail: format!("{ctx}: {err}"),
        };
    }

    if let Some(dev) = device {
        if let Err(reason_err) = unsafe { dev.GetDeviceRemovedReason() } {
            return GpuError::DeviceLost {
                reason_hr: reason_err.code().0,
                detail: format!("{ctx}: {err} (device removed reason: {reason_err})"),
            };
        }
    }

    GpuError::Backend(format!("{ctx}: {err}"))
}
