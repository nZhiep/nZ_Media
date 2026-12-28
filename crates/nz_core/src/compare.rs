//! So sánh hai khung hình điểm ảnh theo điểm ảnh: dùng để đối chiếu đường GPU với đường CPU chuẩn
//! (dung sai ghi trong mục "Hợp đồng chung cho mọi việc GPU" của chặng 4: `max_diff`, PSNR).

use crate::{Error, Frame, Result};

/// Độ lệch giữa hai khung cùng kích thước, tính trên cả 4 kênh RGBA (thang 0..=255).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct FrameDiff {
    /// Lệch lớn nhất của một kênh ở một điểm ảnh bất kỳ.
    pub max_diff: u8,
    /// Lệch tuyệt đối trung bình mỗi kênh.
    pub mean_abs: f64,
    /// PSNR (dB). `f64::INFINITY` khi hai khung giống hệt nhau.
    pub psnr_db: f64,
    /// Số kênh lệch (khác nhau dù chỉ 1).
    pub differing_channels: u64,
}

impl FrameDiff {
    /// Giống hệt từng byte?
    pub fn is_identical(&self) -> bool {
        self.differing_channels == 0
    }

    /// Lệch tối đa không quá `tol` (theo thang 0..=255)?
    pub fn within(&self, tol: u8) -> bool {
        self.max_diff <= tol
    }
}

/// So hai khung. Khác kích thước là lỗi (không phải "lệch vô hạn").
pub fn compare(a: &Frame, b: &Frame) -> Result<FrameDiff> {
    if a.width() != b.width() || a.height() != b.height() {
        return Err(Error::Other(format!("không so được hai khung khác kích thước: {}x{} và {}x{}", a.width(), a.height(), b.width(), b.height())));
    }
    let row = a.width() as usize * 4;
    let (sa, sb) = (a.stride(), b.stride());
    let (da, db) = (a.data(), b.data());
    let (mut max, mut sum, mut sq, mut differing) = (0u8, 0u64, 0u64, 0u64);
    for y in 0..a.height() as usize {
        let (ra, rb) = (&da[y * sa..y * sa + row], &db[y * sb..y * sb + row]);
        for (&x, &z) in ra.iter().zip(rb) {
            let d = x.abs_diff(z);
            if d != 0 {
                differing += 1;
                max = max.max(d);
                sum += d as u64;
                sq += d as u64 * d as u64;
            }
        }
    }
    let n = (row * a.height() as usize) as f64;
    let mse = sq as f64 / n;
    let psnr_db = if sq == 0 { f64::INFINITY } else { 10.0 * (255.0f64 * 255.0 / mse).log10() };
    Ok(FrameDiff { max_diff: max, mean_abs: sum as f64 / n, psnr_db, differing_channels: differing })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::Rgba;

    #[test]
    fn identical_frames() {
        let a = Frame::filled(7, 5, Rgba::new(10, 20, 30, 255)).unwrap();
        let d = compare(&a, &a.clone()).unwrap();
        assert!(d.is_identical() && d.within(0));
        assert_eq!((d.max_diff, d.differing_channels), (0, 0));
        assert!(d.psnr_db.is_infinite());
    }

    #[test]
    fn single_channel_difference() {
        let a = Frame::filled(4, 4, Rgba::new(100, 100, 100, 255)).unwrap();
        let mut b = a.clone();
        b.data_mut()[0] = 103; // một kênh của một điểm ảnh lệch 3
        let d = compare(&a, &b).unwrap();
        assert_eq!((d.max_diff, d.differing_channels), (3, 1));
        assert!(d.within(3) && !d.within(2));
        let mse = 9.0 / (4.0 * 4.0 * 4.0);
        assert!((d.psnr_db - 10.0 * (255.0f64 * 255.0 / mse).log10()).abs() < 1e-9);
        assert!((d.mean_abs - 3.0 / 64.0).abs() < 1e-12);
    }

    #[test]
    fn different_sizes_are_an_error() {
        let a = Frame::new(4, 4).unwrap();
        let b = Frame::new(4, 5).unwrap();
        assert!(compare(&a, &b).unwrap_err().to_string().contains("khác kích thước"));
    }
}
