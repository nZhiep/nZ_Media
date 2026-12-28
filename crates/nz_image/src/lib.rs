//! nz_image — Đọc/ghi PNG/JPG và các bộ lọc ảnh CPU đa luồng (rayon) cho nZ_Media.
//!
//! Quy ước:
//! - Chỉ hỗ trợ PNG và JPG; định dạng khác trả `nz_core::Error::Unsupported`.
//! - Mọi bộ lọc hoạt động trên `nz_core::Frame` (RGBA8, sRGB, straight alpha).
//! - Bộ lọc tại chỗ cài `nz_core::Filter`; bộ biến đổi kích thước cài `nz_core::FrameTransform`.

pub mod color;
pub mod geometry;
pub mod io;
pub mod stylize;

pub use color::{ColorAdjust, ColorPreset, Lut3D, Sharpen};
pub use geometry::{BackgroundMode, CropFocus, CropRatio, CropRect, FitCanvas, ResizeLanczos};
pub use io::{decode_image, decode_jpeg, decode_png, encode_jpeg, encode_png, load_image, save_image, save_jpeg, save_png};
pub use stylize::{alpha_composite_over, BorderFrame, GaussianBlur, RoundedCorners, Vignette};
