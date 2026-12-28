//! Frame ảnh/video: RGBA8, sRGB, straight alpha, các điểm ảnh xếp liền nhau (không padding).

use crate::color::Rgba;
use crate::error::{Error, Result};
use crate::time::Time;

/// Cạnh tối đa, chặn cấp phát khổng lồ do dữ liệu hỏng (16384x16384x4 = 1 GiB).
pub const MAX_DIM: u32 = 16384;

#[derive(Clone, Debug, PartialEq)]
pub struct Frame {
    width: u32,
    height: u32,
    data: Vec<u8>,
    /// Thời điểm hiển thị. Ảnh tĩnh để `Time::ZERO`.
    pub pts: Time,
}

impl Frame {
    fn byte_len(width: u32, height: u32) -> Result<usize> {
        if width == 0 || height == 0 || width > MAX_DIM || height > MAX_DIM {
            return Err(Error::invalid(
                "frame.size",
                format!("{width}x{height} ngoài phạm vi 1..={MAX_DIM}"),
            ));
        }
        Ok(width as usize * height as usize * 4)
    }

    /// Khung trong suốt hoàn toàn.
    pub fn new(width: u32, height: u32) -> Result<Self> {
        let n = Self::byte_len(width, height)?;
        Ok(Frame { width, height, data: vec![0; n], pts: Time::ZERO })
    }

    pub fn filled(width: u32, height: u32, c: Rgba) -> Result<Self> {
        let mut f = Self::new(width, height)?;
        let px = [c.r, c.g, c.b, c.a];
        for chunk in f.data.chunks_exact_mut(px.len()) {
            chunk.copy_from_slice(&px);
        }
        Ok(f)
    }

    /// Dùng lại bộ đệm RGBA có sẵn. `data.len()` phải đúng `width*height*4`.
    pub fn from_rgba(width: u32, height: u32, data: Vec<u8>) -> Result<Self> {
        let n = Self::byte_len(width, height)?;
        if data.len() != n {
            return Err(Error::invalid(
                "frame.data",
                format!("cần {n} byte cho {width}x{height}, nhận {}", data.len()),
            ));
        }
        Ok(Frame { width, height, data, pts: Time::ZERO })
    }

    pub fn width(&self) -> u32 {
        self.width
    }

    pub fn height(&self) -> u32 {
        self.height
    }

    /// Số byte một hàng (luôn `width*4`).
    pub fn stride(&self) -> usize {
        self.width as usize * 4
    }

    pub fn data(&self) -> &[u8] {
        &self.data
    }

    pub fn data_mut(&mut self) -> &mut [u8] {
        &mut self.data
    }

    pub fn into_data(self) -> Vec<u8> {
        self.data
    }

    pub fn row(&self, y: u32) -> &[u8] {
        let s = self.stride();
        &self.data[y as usize * s..(y as usize + 1) * s]
    }

    pub fn row_mut(&mut self, y: u32) -> &mut [u8] {
        let s = self.stride();
        &mut self.data[y as usize * s..(y as usize + 1) * s]
    }

    /// Các hàng, để dùng với rayon: `frame.rows_mut().enumerate()`.
    pub fn rows_mut(&mut self) -> std::slice::ChunksExactMut<'_, u8> {
        let s = self.stride();
        self.data.chunks_exact_mut(s)
    }

    pub fn pixel(&self, x: u32, y: u32) -> Option<Rgba> {
        if x >= self.width || y >= self.height {
            return None;
        }
        let i = (y as usize * self.width as usize + x as usize) * 4;
        let p = &self.data[i..i + 4];
        Some(Rgba::new(p[0], p[1], p[2], p[3]))
    }

    /// Bỏ qua nếu ngoài khung. Trả về true nếu đã ghi.
    pub fn set_pixel(&mut self, x: u32, y: u32, c: Rgba) -> bool {
        if x >= self.width || y >= self.height {
            return false;
        }
        let i = (y as usize * self.width as usize + x as usize) * 4;
        self.data[i..i + 4].copy_from_slice(&[c.r, c.g, c.b, c.a]);
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn new_is_transparent() {
        let f = Frame::new(4, 3).unwrap();
        assert_eq!(f.data().len(), 48);
        assert!(f.data().iter().all(|&b| b == 0));
    }

    #[test]
    fn rejects_bad_sizes() {
        assert!(Frame::new(0, 10).is_err());
        assert!(Frame::new(MAX_DIM + 1, 1).is_err());
        assert!(Frame::from_rgba(2, 2, vec![0; 15]).is_err());
    }

    #[test]
    fn pixel_roundtrip_and_bounds() {
        let mut f = Frame::filled(2, 2, Rgba::WHITE).unwrap();
        assert!(f.set_pixel(1, 1, Rgba::new(1, 2, 3, 4)));
        assert_eq!(f.pixel(1, 1), Some(Rgba::new(1, 2, 3, 4)));
        assert_eq!(f.pixel(0, 0), Some(Rgba::WHITE));
        assert!(!f.set_pixel(2, 0, Rgba::BLACK));
        assert_eq!(f.pixel(0, 2), None);
    }

    #[test]
    fn rows_have_stride() {
        let mut f = Frame::new(5, 2).unwrap();
        f.row_mut(1)[0] = 9;
        assert_eq!(f.row(1).len(), 20);
        assert_eq!(f.data()[20], 9);
        assert_eq!(f.rows_mut().count(), 2);
    }
}
