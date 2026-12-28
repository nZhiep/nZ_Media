//! Mô tả lớp chữ (chỉ dữ liệu). Việc vẽ chữ thuộc crate `nz_text`.

use crate::color::Rgba;
use crate::time::Time;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Anchor {
    TopLeft,
    TopCenter,
    TopRight,
    MiddleLeft,
    Center,
    MiddleRight,
    BottomLeft,
    BottomCenter,
    BottomRight,
}

/// Vị trí theo tỉ lệ khung hình (0.0..=1.0), không phụ thuộc độ phân giải.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Placement {
    pub x: f32,
    pub y: f32,
    /// Điểm của khối chữ đặt tại (x, y).
    pub anchor: Anchor,
    /// Bề rộng tối đa (tỉ lệ khung) trước khi xuống dòng; `None` = không giới hạn.
    pub max_width: Option<f32>,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Stroke {
    pub width_px: f32,
    pub color: Rgba,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Shadow {
    pub dx_px: f32,
    pub dy_px: f32,
    pub blur_px: f32,
    pub color: Rgba,
}

/// Hộp nền phía sau chữ.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Backdrop {
    pub color: Rgba,
    pub padding_px: f32,
    pub radius_px: f32,
}

/// Thời điểm xuất hiện của từng từ (cho karaoke). Thời gian tuyệt đối trên timeline.
#[derive(Clone, Debug, PartialEq)]
pub struct WordTiming {
    pub text: String,
    pub start: Time,
    pub end: Time,
}

#[derive(Clone, Debug, PartialEq)]
pub struct TextLayer {
    pub text: String,
    /// Tên font hoặc đường dẫn .ttf/.otf; crate `nz_text` quyết định cách tra.
    pub font: String,
    pub size_px: f32,
    pub color: Rgba,
    pub placement: Placement,
    /// Khoảng hiển thị `[start, end)`.
    pub start: Time,
    pub end: Time,
    pub stroke: Option<Stroke>,
    pub shadow: Option<Shadow>,
    pub backdrop: Option<Backdrop>,
    /// Rỗng = chữ tĩnh. Có dữ liệu = karaoke theo từ.
    pub words: Vec<WordTiming>,
    /// Màu của các từ đã/đang đọc trong karaoke.
    pub highlight: Option<Rgba>,
}

impl TextLayer {
    /// Chữ trắng, giữa đáy khung, hiển thị suốt timeline.
    pub fn new(text: impl Into<String>, font: impl Into<String>, size_px: f32) -> Self {
        TextLayer {
            text: text.into(),
            font: font.into(),
            size_px,
            color: Rgba::WHITE,
            placement: Placement { x: 0.5, y: 0.9, anchor: Anchor::BottomCenter, max_width: None },
            start: Time::ZERO,
            end: Time(i64::MAX),
            stroke: None,
            shadow: None,
            backdrop: None,
            words: Vec::new(),
            highlight: None,
        }
    }

    pub fn is_active(&self, t: Time) -> bool {
        t >= self.start && t < self.end
    }

    /// Chỉ số từ đang được đọc tại `t` (`start <= t < end`), nếu có.
    pub fn active_word(&self, t: Time) -> Option<usize> {
        self.words.iter().position(|w| t >= w.start && t < w.end)
    }

    /// Số từ đã bắt đầu được đọc tại `t` (gồm cả từ đang đọc) — dùng để tô màu karaoke.
    pub fn words_reached(&self, t: Time) -> usize {
        self.words.iter().filter(|w| t >= w.start).count()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn layer() -> TextLayer {
        let mut l = TextLayer::new("xin chào việt nam", "BeVietnamPro-Bold", 48.0);
        let w = |s: &str, a: f64, b: f64| WordTiming {
            text: s.into(),
            start: Time::from_secs_f64(a),
            end: Time::from_secs_f64(b),
        };
        l.words = vec![w("xin", 0.0, 0.4), w("chào", 0.4, 0.9), w("việt", 1.0, 1.4)];
        l
    }

    #[test]
    fn default_is_always_active() {
        let l = TextLayer::new("a", "f", 10.0);
        assert!(l.is_active(Time::ZERO));
        assert!(l.is_active(Time::from_secs_f64(3600.0)));
    }

    #[test]
    fn active_word_boundaries() {
        let l = layer();
        assert_eq!(l.active_word(Time::from_secs_f64(0.0)), Some(0));
        assert_eq!(l.active_word(Time::from_secs_f64(0.4)), Some(1));
        assert_eq!(l.active_word(Time::from_secs_f64(0.95)), None); // khe giữa hai từ
        assert_eq!(l.active_word(Time::from_secs_f64(1.4)), None);
    }

    #[test]
    fn words_reached_counts_started() {
        let l = layer();
        assert_eq!(l.words_reached(Time::from_secs_f64(0.5)), 2);
        assert_eq!(l.words_reached(Time::from_secs_f64(0.95)), 2);
        assert_eq!(l.words_reached(Time::from_secs_f64(5.0)), 3);
    }
}
