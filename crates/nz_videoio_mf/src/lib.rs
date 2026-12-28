//! nz_videoio_mf — Backend Windows Media Foundation cho `nz_core::VideoReader` và `nz_core::VideoWriter`.
//!
//! Phạm vi & giới hạn đã biết:
//! - Chỉ chạy trên Windows (dùng H.264 + AAC MFT sẵn có của Windows Media Foundation).
//! - Chỉ hỗ trợ MP4 chứa H.264 (video) và AAC (audio, tùy chọn). Định dạng khác trả `Error::Unsupported`.
//! - Chiều rộng và chiều cao khi ghi H.264 (NV12 4:2:0) phải là số chẵn.
//! - Bitrate AAC trên Windows MF hỗ trợ các mức 96 / 128 / 160 / 192 kbps (tự làm tròn về mức gần nhất).
//! - Đổi màu YUV <-> RGBA hỗ trợ đúng cả BT.709 và BT.601 (dải limited 16-235 lẫn full 0-255).

/// Chế độ tăng tốc phần cứng Media Foundation (NVENC / AMF / QuickSync / DXVA) cho Reader & Writer.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum HardwareMode {
    /// Tự động bật phần cứng khi có `GpuContext` & MFT hỗ trợ; gặp lỗi sẽ tự lùi về CPU kèm cảnh báo.
    #[default]
    Auto,
    /// Ép chạy hoàn toàn trên CPU (`MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS = 0`).
    Off,
    /// Bắt buộc chạy phần cứng; thiếu GPU hoặc MFT phần cứng trả lỗi rõ ràng (không tự lùi).
    On,
}

pub mod gpu_info;
pub mod yuv;

#[cfg(windows)]
mod mf_init;
#[cfg(windows)]
mod reader;
#[cfg(windows)]
mod writer;

pub use gpu_info::{collect_gpu_info, AdapterReport, GpuInfoReport, HwMftInfo, Nv12FormatSupport};
pub use yuv::{nv12_to_rgba, rgba_to_nv12_bt709, ColorMatrix, NominalRange};

#[cfg(windows)]
pub use reader::MfVideoReader;
#[cfg(windows)]
pub use writer::MfVideoWriter;

#[cfg(windows)]
mod join;
#[cfg(windows)]
pub use join::join_h264;
