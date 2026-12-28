//! nz_text — Vẽ chữ tiếng Việt bằng `cosmic-text`/`swash` (đúng OpenType GPOS),
//! hỗ trợ viền (stroke), bóng đổ (drop shadow), hộp nền bo góc, và karaoke theo timestamp từ SRT.

pub mod renderer;
pub mod srt;

pub use renderer::{TextEngine, TextOverlay};
pub use srt::{cue_to_words, parse_srt, parse_srt_with_warnings, srt_to_layers, strip_subtitle_tags, SrtCue, SrtWarning};
