//! nz_effects — Hiệu ứng chuyển cảnh (fade, slide, zoom, glitch), Ken Burns và rung khung cho nZ_Media.
//!
//! - Hiệu ứng đơn khung (Ken Burns, rung khung, fade-to-color, glitch) cài `nz_core::Filter`.
//! - Hiệu ứng chuyển cảnh giữa 2 khung (A -> B) cài `Transition`, và có thể bọc bằng `TransitionFilter`
//!   để chạy như một `nz_core::Filter` chuẩn.

pub mod easing;
pub mod motion;
pub mod transitions;

pub use easing::{sample_bilinear, Easing};
pub use motion::{CameraShake, KenBurns};
pub use transitions::{
    CrossFade, FadeToColor, GlitchFilter, GlitchTransition, SlideDirection, SlideTransition,
    Transition, TransitionFilter, ZoomDirection, ZoomTransition,
};
