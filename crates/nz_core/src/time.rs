//! Thời gian và tốc độ khung hình.

use crate::error::{Error, Result};
use std::ops::{Add, Sub};

/// Mốc thời gian tính bằng micro giây (số nguyên, tránh sai số dấu phẩy động khi đồng bộ A/V).
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Time(pub i64);

impl Time {
    pub const ZERO: Time = Time(0);

    pub fn from_micros(us: i64) -> Self {
        Time(us)
    }

    pub fn from_secs_f64(s: f64) -> Self {
        Time((s * 1_000_000.0).round() as i64)
    }

    pub fn micros(self) -> i64 {
        self.0
    }

    pub fn as_secs_f64(self) -> f64 {
        self.0 as f64 / 1_000_000.0
    }
}

impl Add for Time {
    type Output = Time;
    fn add(self, o: Time) -> Time {
        Time(self.0 + o.0)
    }
}

impl Sub for Time {
    type Output = Time;
    fn sub(self, o: Time) -> Time {
        Time(self.0 - o.0)
    }
}

/// Phân số, dùng cho fps (30000/1001 = 29.97).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rational {
    pub num: u32,
    pub den: u32,
}

impl Rational {
    pub fn new(num: u32, den: u32) -> Result<Self> {
        if num == 0 || den == 0 {
            return Err(Error::invalid("rational", "tử số và mẫu số phải khác 0"));
        }
        Ok(Rational { num, den })
    }

    pub fn as_f64(self) -> f64 {
        self.num as f64 / self.den as f64
    }

    /// Thời điểm bắt đầu của khung hình thứ `index` (đếm từ 0) khi chạy ở tốc độ này.
    pub fn frame_time(self, index: u64) -> Time {
        let us = index as i128 * 1_000_000 * self.den as i128 / self.num as i128;
        Time(us as i64)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn frame_time_30fps() {
        let fps = Rational::new(30, 1).unwrap();
        assert_eq!(fps.frame_time(30), Time::from_secs_f64(1.0));
    }

    #[test]
    fn frame_time_ntsc_has_no_drift() {
        let fps = Rational::new(30000, 1001).unwrap();
        // 30000 khung = đúng 1001 giây
        assert_eq!(fps.frame_time(30000), Time::from_secs_f64(1001.0));
    }

    #[test]
    fn zero_rational_rejected() {
        assert!(Rational::new(0, 1).is_err());
        assert!(Rational::new(30, 0).is_err());
    }
}
