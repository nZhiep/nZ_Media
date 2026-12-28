//! nz_core — hợp đồng chung của nZ_Media. Không phụ thuộc crate ngoài.
//!
//! Xem `CONTRACT.md` ở thư mục gốc workspace để biết quy ước đầy đủ.

pub mod audio;
pub mod color;
pub mod compare;
pub mod error;
pub mod filter;
pub mod frame;
pub mod text;
pub mod time;
pub mod videoio;

pub use audio::{AudioBuffer, CHANNELS, SAMPLE_RATE};
pub use color::Rgba;
pub use compare::{compare, FrameDiff};
pub use error::{Error, Result};
pub use filter::{AudioFilter, Ctx, Filter, FrameTransform};
pub use frame::Frame;
pub use text::{Anchor, Backdrop, Placement, Shadow, Stroke, TextLayer, WordTiming};
pub use time::{Rational, Time};
pub use videoio::{VideoInfo, VideoOptions, VideoReader, VideoWriter};
