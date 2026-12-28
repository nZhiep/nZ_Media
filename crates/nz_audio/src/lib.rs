//! nz_audio — DSP âm thanh thuần Rust cho giọng đọc TTS và nhạc nền.
//!
//! Quy ước nội bộ giống `nz_core`: f32, stereo, 48 kHz. File vào/ra được chuyển đổi ở biên (`wav`).

// Dữ liệu là stereo xen kẽ nên `chunks_exact(CHANNELS)` là chủ ý; `as_chunks` không làm code rõ hơn.
#![allow(clippy::chunks_exact_to_as_chunks)]

pub mod ducking;
pub mod dynamics;
pub mod loudness;
pub mod mp3;
pub mod polish;
#[cfg(test)]
mod reference;
pub mod resample;
pub mod trim;
pub mod wav;

pub use ducking::{mix_with_ducking, mix_with_ducking_in_place, DuckOptions, DuckReport};
pub use dynamics::{Biquad, Compressor, Eq, Limiter};
pub use loudness::{measure, normalize_lufs, sample_peak_db, Loudness, LufsNormalize};
pub use mp3::{read_audio, read_mp3};
pub use polish::{voice_polish, voice_polish_in_place, PolishOptions, PolishReport};
pub use trim::{trim_silence, trim_silence_in_place, SilenceTrim, TrimOptions, TrimReport};
pub use wav::{read_wav, read_wav_from, write_wav, write_wav_to, WavFormat};
