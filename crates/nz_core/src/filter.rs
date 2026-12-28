//! Trait bộ lọc. Mọi bộ lọc ảnh/hiệu ứng/âm thanh cài một trong hai trait này
//! để Recipe và Timeline gọi chúng theo cùng một cách.

use crate::audio::AudioBuffer;
use crate::error::Result;
use crate::frame::Frame;
use crate::time::{Rational, Time};

/// Ngữ cảnh khi áp bộ lọc lên một khung hình.
#[derive(Clone, Copy, Debug)]
pub struct Ctx {
    /// Thời điểm khung trên timeline.
    pub time: Time,
    /// Thứ tự khung (từ 0).
    pub frame_index: u64,
    pub fps: Rational,
}

/// Bộ lọc hình: sửa trực tiếp `frame` (in-place).
/// Bộ lọc đổi kích thước (crop/resize) dùng `FrameTransform` thay vì trait này.
pub trait Filter: Send + Sync {
    fn name(&self) -> &str;
    fn apply(&self, frame: &mut Frame, ctx: &Ctx) -> Result<()>;
}

/// Bộ biến đổi tạo khung mới, có thể khác kích thước (crop, resize, xoay).
pub trait FrameTransform: Send + Sync {
    fn name(&self) -> &str;
    fn apply(&self, frame: &Frame, ctx: &Ctx) -> Result<Frame>;
}

/// Bộ lọc âm thanh xử lý cả khối. Có trạng thái nội bộ thì dùng `&mut self`.
pub trait AudioFilter: Send {
    fn name(&self) -> &str;
    fn process(&mut self, audio: &mut AudioBuffer) -> Result<()>;
}
