//! Bộ kernel HLSL Compute Shader của `nz_gpu_d3d11`.

pub mod blend;
pub mod blur;
pub mod color_point;
pub mod erase;
pub mod nv12;
pub mod overlay;
pub mod scan;
pub mod transform;

pub use blend::{blend, TransitionKind};
pub use blur::blur;
pub use color_point::{color_point, color_point_to, PointParams};
pub use erase::{erase_roi, EraseParams};
#[cfg(windows)]
pub use nv12::copy_nv12_subresource;
pub use nv12::{download_nv12, nv12_to_rgba, nv12_to_rgba_with, rgba_to_nv12, upload_nv12, YuvColorSpace};
pub use overlay::{overlay, overlay_opacity};
pub use scan::{download_roi, mask_iou, text_mask, zone_edge, ZoneEdgeMetrics};
pub use transform::{
    transform, transform_ex, Affine2D, BorderMode, Sampler, TransformParams,
};
