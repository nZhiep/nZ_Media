//! Đổi tần số lấy mẫu (resample) bằng `rubato` (FFT, chất lượng cao, biên dịch tĩnh).

use nz_core::{Error, Result};
use rubato::audioadapter_buffers::owned::InterleavedOwned;
use rubato::{Fft, FixedSync, Resampler};

/// Resample âm thanh stereo xen kẽ từ `from_rate` sang `to_rate`.
pub fn resample_stereo(samples: Vec<f32>, from_rate: u32, to_rate: u32) -> Result<Vec<f32>> {
    if from_rate == to_rate || samples.is_empty() {
        return Ok(samples);
    }
    if from_rate == 0 || to_rate == 0 {
        return Err(Error::invalid("sample_rate", "tần số phải khác 0"));
    }
    let frames = samples.len() / 2;
    let input = InterleavedOwned::new_from(samples, 2, frames)
        .map_err(|e| Error::Other(format!("resample (bộ đệm): {e:?}")))?;
    let mut rs = Fft::<f32>::new(from_rate as usize, to_rate as usize, 1024, 2, FixedSync::Both)
        .map_err(|e| Error::Other(format!("resample (khởi tạo): {e:?}")))?;
    let out = rs
        .process_all(&input, frames, None)
        .map_err(|e| Error::Other(format!("resample: {e:?}")))?;
    Ok(out.take_data())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sine_stereo(rate: u32, freq: f32, secs: f32, amp: f32) -> Vec<f32> {
        let n = (rate as f32 * secs) as usize;
        let mut v = Vec::with_capacity(n * 2);
        for i in 0..n {
            let s = amp * (2.0 * std::f32::consts::PI * freq * i as f32 / rate as f32).sin();
            v.push(s);
            v.push(s);
        }
        v
    }

    #[test]
    fn same_rate_is_identity() {
        let v = vec![0.1, 0.2, 0.3, 0.4];
        assert_eq!(resample_stereo(v.clone(), 48_000, 48_000).unwrap(), v);
    }

    #[test]
    fn length_and_amplitude_preserved() {
        let input = sine_stereo(44_100, 440.0, 1.0, 0.5);
        let out = resample_stereo(input, 44_100, 48_000).unwrap();
        let frames = out.len() / 2;
        assert!((frames as i64 - 48_000).abs() <= 2, "frames = {frames}");
        // bỏ 2000 mẫu đầu/cuối (biên), biên độ vẫn ≈ 0.5
        let peak = out[4000..out.len() - 4000].iter().fold(0.0f32, |m, s| m.max(s.abs()));
        assert!((peak - 0.5).abs() < 0.02, "peak = {peak}");
    }

    #[test]
    fn downsample_works() {
        let input = sine_stereo(96_000, 1000.0, 0.5, 0.4);
        let out = resample_stereo(input, 96_000, 48_000).unwrap();
        assert!((out.len() as i64 / 2 - 24_000).abs() <= 2);
    }

    #[test]
    fn zero_rate_rejected() {
        assert!(resample_stereo(vec![0.0; 4], 0, 48_000).is_err());
    }
}
