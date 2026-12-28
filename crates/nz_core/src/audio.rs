//! Âm thanh nội bộ: f32, stereo, 48 kHz, xen kẽ (L R L R ...).
//! Mọi lớp đọc/ghi file tự resample/đổi kênh khi vào và ra; lõi không bao giờ phải đoán định dạng.

use crate::error::{Error, Result};
use crate::time::Time;

pub const SAMPLE_RATE: u32 = 48_000;
pub const CHANNELS: usize = 2;

#[derive(Clone, Debug, Default, PartialEq)]
pub struct AudioBuffer {
    samples: Vec<f32>,
}

impl AudioBuffer {
    pub fn new() -> Self {
        Self::default()
    }

    /// `frames` khung im lặng (1 khung = 1 mẫu L + 1 mẫu R).
    pub fn silence(frames: usize) -> Self {
        AudioBuffer { samples: vec![0.0; frames * CHANNELS] }
    }

    pub fn from_interleaved(samples: Vec<f32>) -> Result<Self> {
        if !samples.len().is_multiple_of(CHANNELS) {
            return Err(Error::invalid("audio.samples", "số mẫu phải chẵn (stereo xen kẽ)"));
        }
        Ok(AudioBuffer { samples })
    }

    pub fn from_planar(left: &[f32], right: &[f32]) -> Result<Self> {
        if left.len() != right.len() {
            return Err(Error::invalid("audio", "hai kênh L/R khác độ dài"));
        }
        let mut s = Vec::with_capacity(left.len() * CHANNELS);
        for (l, r) in left.iter().zip(right) {
            s.push(*l);
            s.push(*r);
        }
        Ok(AudioBuffer { samples: s })
    }

    /// Mono -> stereo bằng cách nhân đôi.
    pub fn from_mono(mono: &[f32]) -> Self {
        let mut s = Vec::with_capacity(mono.len() * CHANNELS);
        for m in mono {
            s.push(*m);
            s.push(*m);
        }
        AudioBuffer { samples: s }
    }

    pub fn samples(&self) -> &[f32] {
        &self.samples
    }

    pub fn samples_mut(&mut self) -> &mut [f32] {
        &mut self.samples
    }

    pub fn into_samples(self) -> Vec<f32> {
        self.samples
    }

    /// Số khung (mỗi khung gồm cả hai kênh).
    pub fn frames(&self) -> usize {
        self.samples.len() / CHANNELS
    }

    pub fn is_empty(&self) -> bool {
        self.samples.is_empty()
    }

    pub fn duration(&self) -> Time {
        Time::from_micros((self.frames() as i128 * 1_000_000 / SAMPLE_RATE as i128) as i64)
    }

    /// Đổi mốc thời gian thành chỉ số khung.
    pub fn frame_at(t: Time) -> usize {
        (t.micros().max(0) as i128 * SAMPLE_RATE as i128 / 1_000_000) as usize
    }

    pub fn apply_gain(&mut self, gain: f32) {
        for s in &mut self.samples {
            *s *= gain;
        }
    }

    /// Biên độ tuyệt đối lớn nhất (0.0 nếu rỗng).
    pub fn peak(&self) -> f32 {
        self.samples.iter().fold(0.0f32, |m, s| m.max(s.abs()))
    }

    pub fn append(&mut self, other: &AudioBuffer) {
        self.samples.extend_from_slice(&other.samples);
    }

    /// Cắt `[start, end)` theo khung; giới hạn vào phạm vi hợp lệ.
    pub fn slice(&self, start: usize, end: usize) -> AudioBuffer {
        let end = end.min(self.frames());
        let start = start.min(end);
        AudioBuffer { samples: self.samples[start * CHANNELS..end * CHANNELS].to_vec() }
    }

    /// Cộng `other * gain` vào vị trí `offset_frames`; tự kéo dài nếu `other` vượt cuối.
    pub fn mix_in(&mut self, other: &AudioBuffer, offset_frames: usize, gain: f32) {
        let need = (offset_frames + other.frames()) * CHANNELS;
        if self.samples.len() < need {
            self.samples.resize(need, 0.0);
        }
        let base = offset_frames * CHANNELS;
        for (i, s) in other.samples.iter().enumerate() {
            self.samples[base + i] += s * gain;
        }
    }
}

/// dB -> hệ số biên độ.
pub fn db_to_gain(db: f32) -> f32 {
    10f32.powf(db / 20.0)
}

/// Hệ số biên độ -> dB (im lặng trả về -inf).
pub fn gain_to_db(gain: f32) -> f32 {
    20.0 * gain.log10()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn odd_samples_rejected() {
        assert!(AudioBuffer::from_interleaved(vec![0.0; 3]).is_err());
        assert!(AudioBuffer::from_planar(&[0.0; 2], &[0.0; 3]).is_err());
    }

    #[test]
    fn duration_and_frame_at_are_inverse() {
        let b = AudioBuffer::silence(SAMPLE_RATE as usize * 2);
        assert_eq!(b.duration(), Time::from_secs_f64(2.0));
        assert_eq!(AudioBuffer::frame_at(Time::from_secs_f64(1.5)), 72_000);
    }

    #[test]
    fn mix_in_extends_and_gains() {
        let mut a = AudioBuffer::silence(2);
        let b = AudioBuffer::from_mono(&[1.0, 1.0, 1.0]);
        a.mix_in(&b, 1, 0.5);
        assert_eq!(a.frames(), 4);
        assert_eq!(a.samples(), &[0.0, 0.0, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5]);
    }

    #[test]
    fn slice_clamps() {
        let a = AudioBuffer::from_mono(&[1.0, 2.0, 3.0]);
        assert_eq!(a.slice(1, 99).frames(), 2);
        assert_eq!(a.slice(5, 2).frames(), 0);
    }

    #[test]
    fn db_conversions() {
        assert!((db_to_gain(-6.0) - 0.501).abs() < 0.001);
        assert!((gain_to_db(db_to_gain(-14.0)) + 14.0).abs() < 1e-4);
    }
}
