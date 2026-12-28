//! `voice_polish`: chuỗi xử lý sẵn cho giọng đọc TTS.
//! Thứ tự: cắt lặng → EQ → compressor → chuẩn hóa LUFS → limiter (trần đỉnh).

use crate::dynamics::{Compressor, Eq, Limiter};
use crate::loudness::{measure, normalize_lufs, Loudness};
use crate::trim::{trim_silence_in_place, TrimOptions, TrimReport};
use nz_core::{AudioBuffer, AudioFilter, Result, Time};

#[derive(Clone, Debug)]
pub struct PolishOptions {
    /// `None` = không cắt lặng.
    pub trim: Option<TrimOptions>,
    pub eq: bool,
    pub compress: bool,
    pub target_lufs: f32,
    /// Trần đỉnh mẫu sau cùng (dBFS).
    pub ceiling_db: f32,
}

impl Default for PolishOptions {
    fn default() -> Self {
        PolishOptions { trim: Some(TrimOptions::default()), eq: true, compress: true, target_lufs: -16.0, ceiling_db: -1.5 }
    }
}

#[derive(Clone, Debug)]
pub struct PolishReport {
    pub input_duration: Time,
    pub output_duration: Time,
    pub before: Loudness,
    pub after: Loudness,
    /// Mức tăng đã áp khi chuẩn hóa (dB).
    pub gain_db: f64,
    pub trim: Option<TrimReport>,
}

/// Chạy chuỗi xử lý trên bản sao của `input` (giữ nguyên `input`).
pub fn voice_polish(input: &AudioBuffer, opts: &PolishOptions) -> Result<(AudioBuffer, PolishReport)> {
    let mut audio = input.clone();
    let report = voice_polish_in_place(&mut audio, opts)?;
    Ok((audio, report))
}

/// Như `voice_polish` nhưng xử lý thẳng trong `audio`: cắt lặng nén tại chỗ, các bước còn lại vốn đã tại chỗ, nên
/// đỉnh RAM chỉ còn ≈ một bộ đệm (thay vì giữ cả bản gốc lẫn bản đã cắt).
pub fn voice_polish_in_place(audio: &mut AudioBuffer, opts: &PolishOptions) -> Result<PolishReport> {
    let input_duration = audio.duration();
    let before = measure(audio)?;
    let trim = opts.trim.as_ref().map(|t| trim_silence_in_place(audio, t));
    if opts.eq {
        Eq::voice_preset().process(audio)?;
    }
    if opts.compress {
        Compressor::voice_preset().process(audio)?;
    }
    let gain_db = normalize_lufs(audio, opts.target_lufs)?;
    Limiter::new(opts.ceiling_db).process(audio)?;

    let after = measure(audio)?;
    Ok(PolishReport { input_duration, output_duration: audio.duration(), before, after, gain_db, trim })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::trim::testutil::*;
    use nz_core::audio::db_to_gain;

    fn fake_voice() -> AudioBuffer {
        // "câu" 1 (to), nghỉ dài, "câu" 2 (nhỏ), lặng đầu/cuối
        concat(&[
            &silence(0.8),
            &tone(250.0, 1.0, 0.5),
            &silence(1.5),
            &tone(250.0, 1.0, 0.05),
            &silence(0.8),
        ])
    }

    #[test]
    fn polish_hits_target_and_ceiling() {
        let input = fake_voice();
        let (out, rep) = voice_polish(&input, &PolishOptions::default()).unwrap();
        assert!(out.peak() <= db_to_gain(-1.0) + 1e-4, "đỉnh {}", out.peak());
        assert!(
            (rep.after.integrated_lufs + 16.0).abs() < 1.0,
            "LUFS sau = {} (trước {})",
            rep.after.integrated_lufs,
            rep.before.integrated_lufs
        );
        assert!(rep.output_duration < rep.input_duration, "phải ngắn hơn nhờ cắt lặng");
        assert!(rep.trim.as_ref().unwrap().speech_found);
    }

    #[test]
    fn polish_with_everything_off_only_normalizes() {
        let input = tone(250.0, 2.0, 0.05);
        let opts = PolishOptions { trim: None, eq: false, compress: false, ..Default::default() };
        let (out, rep) = voice_polish(&input, &opts).unwrap();
        assert_eq!(out.frames(), input.frames());
        assert!(rep.trim.is_none());
        assert!((rep.after.integrated_lufs + 16.0).abs() < 0.2);
    }

    #[test]
    fn polish_on_silence_does_not_blow_up() {
        let (out, rep) = voice_polish(&silence(1.0), &PolishOptions::default()).unwrap();
        assert_eq!(out.peak(), 0.0);
        assert_eq!(rep.gain_db, 0.0);
    }
}
