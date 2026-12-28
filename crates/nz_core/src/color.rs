//! Màu sắc. Quy ước toàn hệ: RGBA8, sRGB, alpha KHÔNG nhân trước (straight alpha).
//! Chuyển YUV <-> RGB dùng BT.709, dải giới hạn (limited range 16-235) — chuẩn cho video HD.

use crate::error::{Error, Result};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub struct Rgba {
    pub r: u8,
    pub g: u8,
    pub b: u8,
    pub a: u8,
}

impl Rgba {
    pub const TRANSPARENT: Rgba = Rgba::new(0, 0, 0, 0);
    pub const BLACK: Rgba = Rgba::new(0, 0, 0, 255);
    pub const WHITE: Rgba = Rgba::new(255, 255, 255, 255);

    pub const fn new(r: u8, g: u8, b: u8, a: u8) -> Self {
        Rgba { r, g, b, a }
    }

    /// Đọc `#RRGGBB` hoặc `#RRGGBBAA` (dấu `#` có thể bỏ).
    pub fn from_hex(s: &str) -> Result<Self> {
        let h = s.strip_prefix('#').unwrap_or(s);
        let bad = || Error::invalid("color", format!("không phải mã màu hex: `{s}`"));
        if !h.is_ascii() || (h.len() != 6 && h.len() != 8) {
            return Err(bad());
        }
        let byte = |i: usize| u8::from_str_radix(&h[i..i + 2], 16).map_err(|_| bad());
        let a = if h.len() == 8 { byte(6)? } else { 255 };
        Ok(Rgba::new(byte(0)?, byte(2)?, byte(4)?, a))
    }
}

fn clamp_u8(v: f32) -> u8 {
    v.round().clamp(0.0, 255.0) as u8
}

/// RGB (0-255) -> YUV BT.709 limited range.
pub fn rgb_to_yuv709(r: u8, g: u8, b: u8) -> (u8, u8, u8) {
    let (r, g, b) = (r as f32, g as f32, b as f32);
    let y = 16.0 + 0.18259 * r + 0.61423 * g + 0.06201 * b;
    let u = 128.0 - 0.10064 * r - 0.33857 * g + 0.43922 * b;
    let v = 128.0 + 0.43922 * r - 0.39894 * g - 0.04027 * b;
    (clamp_u8(y), clamp_u8(u), clamp_u8(v))
}

/// YUV BT.709 limited range -> RGB (0-255).
pub fn yuv709_to_rgb(y: u8, u: u8, v: u8) -> (u8, u8, u8) {
    let y = 1.16438 * (y as f32 - 16.0);
    let u = u as f32 - 128.0;
    let v = v as f32 - 128.0;
    let r = y + 1.79274 * v;
    let g = y - 0.21325 * u - 0.53291 * v;
    let b = y + 2.11240 * u;
    (clamp_u8(r), clamp_u8(g), clamp_u8(b))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hex_parse() {
        assert_eq!(Rgba::from_hex("#FFD700").unwrap(), Rgba::new(255, 215, 0, 255));
        assert_eq!(Rgba::from_hex("00000080").unwrap(), Rgba::new(0, 0, 0, 128));
        assert!(Rgba::from_hex("#12345").is_err());
        assert!(Rgba::from_hex("#GGGGGG").is_err());
        assert!(Rgba::from_hex("#ếếếếếế").is_err());
    }

    #[test]
    fn yuv_roundtrip_is_close() {
        for &(r, g, b) in &[(0u8, 0u8, 0u8), (255, 255, 255), (255, 215, 0), (30, 144, 255), (200, 40, 90)] {
            let (y, u, v) = rgb_to_yuv709(r, g, b);
            let (r2, g2, b2) = yuv709_to_rgb(y, u, v);
            for (a, b) in [(r, r2), (g, g2), (b, b2)] {
                assert!((a as i32 - b as i32).abs() <= 3, "({r},{g},{b}) -> ({r2},{g2},{b2})");
            }
        }
    }

    #[test]
    fn black_and_white_levels() {
        assert_eq!(rgb_to_yuv709(0, 0, 0), (16, 128, 128));
        assert_eq!(rgb_to_yuv709(255, 255, 255).0, 235);
    }
}
