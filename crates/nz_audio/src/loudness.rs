//! Đo và chuẩn hóa độ lớn theo EBU R128 (LUFS), bằng crate `ebur128`.

use nz_core::audio::{db_to_gain, gain_to_db, SAMPLE_RATE};
use nz_core::{AudioBuffer, AudioFilter, Error, Result};

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Loudness {
    /// LUFS tích hợp; `-inf` nếu quá nhỏ/im lặng (không đo được).
    pub integrated_lufs: f64,
    /// Đỉnh thật (dBTP); `-inf` nếu im lặng.
    pub true_peak_dbtp: f64,
}

fn meter_err(e: ebur128::Error) -> Error {
    Error::Other(format!("đo LUFS: {e:?}"))
}

pub fn measure(buf: &AudioBuffer) -> Result<Loudness> {
    use ebur128::{EbuR128, Mode};
    let mut m = EbuR128::new(2, SAMPLE_RATE, Mode::I | Mode::TRUE_PEAK).map_err(meter_err)?;
    m.add_frames_f32(buf.samples()).map_err(meter_err)?;
    let lufs = m.loudness_global().map_err(meter_err)?;
    let tp = (0..2)
        .map(|ch| m.true_peak(ch).map_err(meter_err))
        .collect::<Result<Vec<f64>>>()?
        .into_iter()
        .fold(0.0f64, f64::max);
    Ok(Loudness {
        integrated_lufs: lufs,
        true_peak_dbtp: if tp > 0.0 { 20.0 * tp.log10() } else { f64::NEG_INFINITY },
    })
}

/// Giới hạn mức tăng để không khuếch đại tạp âm nền khi nguồn gần như im lặng.
const MAX_GAIN_DB: f64 = 30.0;

/// Nhân hệ số để đạt `target_lufs`. Trả về mức tăng (dB) đã áp, `0.0` nếu không đo được (im lặng).
/// Chỉ đổi âm lượng; đỉnh vượt trần xử lý bằng `Limiter` chạy sau.
pub fn normalize_lufs(buf: &mut AudioBuffer, target_lufs: f32) -> Result<f64> {
    let l = measure(buf)?;
    if !l.integrated_lufs.is_finite() {
        return Ok(0.0);
    }
    let gain_db = (target_lufs as f64 - l.integrated_lufs).min(MAX_GAIN_DB);
    buf.apply_gain(db_to_gain(gain_db as f32));
    Ok(gain_db)
}

/// Bộ lọc chuẩn hóa LUFS.
pub struct LufsNormalize {
    pub target_lufs: f32,
    pub last_gain_db: Option<f64>,
}

impl LufsNormalize {
    pub fn new(target_lufs: f32) -> Self {
        LufsNormalize { target_lufs, last_gain_db: None }
    }
}

impl AudioFilter for LufsNormalize {
    fn name(&self) -> &str {
        "normalize_lufs"
    }

    fn process(&mut self, audio: &mut AudioBuffer) -> Result<()> {
        self.last_gain_db = Some(normalize_lufs(audio, self.target_lufs)?);
        Ok(())
    }
}

/// Đỉnh mẫu (dBFS) — tiện cho báo cáo.
pub fn sample_peak_db(buf: &AudioBuffer) -> f32 {
    let p = buf.peak();
    if p > 0.0 {
        gain_to_db(p)
    } else {
        f32::NEG_INFINITY
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::trim::testutil::*;

    #[test]
    fn silence_is_not_measurable() {
        let l = measure(&silence(1.0)).unwrap();
        assert!(!l.integrated_lufs.is_finite());
        let mut s = silence(1.0);
        assert_eq!(normalize_lufs(&mut s, -16.0).unwrap(), 0.0);
        assert_eq!(s.peak(), 0.0);
    }

    #[test]
    fn full_scale_stereo_1khz_is_about_zero_lufs() {
        // Sin 1 kHz full-scale: mỗi kênh có công suất 0,5; hai kênh giống nhau cộng lại = 1,0,
        // cộng hiệu chỉnh K-weighting ≈ -0,691 + 0,69 → ≈ 0 LUFS (đúng theo định nghĩa BS.1770).
        let l = measure(&tone(1000.0, 3.0, 1.0)).unwrap();
        assert!(l.integrated_lufs.abs() < 0.1, "{}", l.integrated_lufs);
    }

    #[test]
    fn below_absolute_gate_is_not_measurable() {
        // Dưới -70 LUFS (cổng tuyệt đối của R128) coi như im lặng: không khuếch đại.
        let mut a = tone(500.0, 3.0, 0.0001);
        assert!(!measure(&a).unwrap().integrated_lufs.is_finite());
        assert_eq!(normalize_lufs(&mut a, -16.0).unwrap(), 0.0);
    }

    #[test]
    fn normalize_hits_target() {
        for amp in [0.02f32, 0.1, 0.4] {
            let mut a = tone(500.0, 3.0, amp);
            normalize_lufs(&mut a, -16.0).unwrap();
            let l = measure(&a).unwrap();
            assert!((l.integrated_lufs + 16.0).abs() < 0.05, "amp {amp}: {}", l.integrated_lufs);
        }
    }

    #[test]
    fn gain_is_capped() {
        let mut a = tone(500.0, 3.0, 0.001); // ≈ -60 LUFS (đo được), cần +44 dB
        let g = normalize_lufs(&mut a, -16.0).unwrap();
        assert!((g - MAX_GAIN_DB).abs() < 1e-9, "gain = {g}");
    }

    #[test]
    fn filter_records_gain() {
        let mut f = LufsNormalize::new(-16.0);
        let mut a = tone(500.0, 2.0, 0.1);
        f.process(&mut a).unwrap();
        assert!(f.last_gain_db.unwrap() > 0.0);
    }
}
