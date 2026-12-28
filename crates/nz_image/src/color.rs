//! Bộ lọc màu: sáng/tương phản/bão hòa/gamma/nhiệt màu, làm nét (unsharp mask), 3D LUT (.cube) và preset màu.

use nz_core::{Ctx, Error, Filter, Frame, Result};
use rayon::prelude::*;

use crate::stylize::GaussianBlur;

#[inline]
fn clamp_u8(v: f32) -> u8 {
    v.round().clamp(0.0, 255.0) as u8
}

/// Chỉnh sáng, tương phản, độ bão hòa, gamma và nhiệt màu.
///
/// - `brightness`: -1.0..=1.0 (0.0 = giữ nguyên)
/// - `contrast`: -1.0..=2.0 (0.0 = giữ nguyên; 0.2 = tăng 20%)
/// - `saturation`: 0.0..=3.0 (1.0 = giữ nguyên; 0.0 = trắng đen)
/// - `gamma`: 0.1..=5.0 (1.0 = giữ nguyên)
/// - `temperature`: -1.0..=1.0 (> 0 ấm hơn, < 0 lạnh hơn)
#[derive(Clone, Copy, Debug)]
pub struct ColorAdjust {
    pub brightness: f32,
    pub contrast: f32,
    pub saturation: f32,
    pub gamma: f32,
    pub temperature: f32,
}

impl Default for ColorAdjust {
    fn default() -> Self {
        Self {
            brightness: 0.0,
            contrast: 0.0,
            saturation: 1.0,
            gamma: 1.0,
            temperature: 0.0,
        }
    }
}

impl ColorAdjust {
    pub fn validate(&self) -> Result<()> {
        if !self.brightness.is_finite() || !(-1.0..=1.0).contains(&self.brightness) {
            return Err(Error::invalid("color.brightness", "phải nằm trong -1.0..=1.0"));
        }
        if !self.contrast.is_finite() || !(-1.0..=2.0).contains(&self.contrast) {
            return Err(Error::invalid("color.contrast", "phải nằm trong -1.0..=2.0"));
        }
        if !self.saturation.is_finite() || !(0.0..=3.0).contains(&self.saturation) {
            return Err(Error::invalid("color.saturation", "phải nằm trong 0.0..=3.0"));
        }
        if !self.gamma.is_finite() || !(0.1..=5.0).contains(&self.gamma) {
            return Err(Error::invalid("color.gamma", "phải nằm trong 0.1..=5.0"));
        }
        if !self.temperature.is_finite() || !(-1.0..=1.0).contains(&self.temperature) {
            return Err(Error::invalid("color.temperature", "phải nằm trong -1.0..=1.0"));
        }
        Ok(())
    }
}

impl Filter for ColorAdjust {
    fn name(&self) -> &str {
        "color_adjust"
    }

    fn apply(&self, frame: &mut Frame, _ctx: &Ctx) -> Result<()> {
        self.validate()?;

        let c_factor = 1.0 + self.contrast;
        let inv_gamma = 1.0 / self.gamma;
        let temp_r = 1.0 + self.temperature * 0.15;
        let temp_b = 1.0 - self.temperature * 0.15;
        let sat = self.saturation;
        let bright = self.brightness;

        // Bảng tra 1D cho bước sáng + tương phản + gamma để tăng tốc vòng lặp pixel
        let mut lut_r = [0.0f32; 256];
        let mut lut_g = [0.0f32; 256];
        let mut lut_b = [0.0f32; 256];
        for i in 0..256 {
            let base = ((i as f32 / 255.0 + bright - 0.5) * c_factor + 0.5).clamp(0.0, 1.0);
            let g_val = if (inv_gamma - 1.0).abs() < 1e-4 {
                base
            } else {
                base.powf(inv_gamma)
            };
            lut_r[i] = (g_val * temp_r).clamp(0.0, 1.0);
            lut_g[i] = g_val;
            lut_b[i] = (g_val * temp_b).clamp(0.0, 1.0);
        }

        let stride = frame.stride();
        frame.data_mut().par_chunks_exact_mut(stride).for_each(|row| {
            for px in row.as_chunks_mut::<4>().0 {
                let mut r = lut_r[px[0] as usize];
                let mut g = lut_g[px[1] as usize];
                let mut b = lut_b[px[2] as usize];

                if (sat - 1.0).abs() > 1e-4 {
                    // Rec.709 luma
                    let luma = 0.2126 * r + 0.7152 * g + 0.0722 * b;
                    r = luma + (r - luma) * sat;
                    g = luma + (g - luma) * sat;
                    b = luma + (b - luma) * sat;
                }

                px[0] = clamp_u8(r * 255.0);
                px[1] = clamp_u8(g * 255.0);
                px[2] = clamp_u8(b * 255.0);
            }
        });
        Ok(())
    }
}

/// Làm nét ảnh bằng Unsharp Mask.
#[derive(Clone, Copy, Debug)]
pub struct Sharpen {
    /// Cường độ nét (0.0..=3.0; thường 0.4..=1.2).
    pub amount: f32,
    /// Bán kính mờ tham chiếu (px, thường 1.0..=3.0).
    pub radius: f32,
    /// Ngưỡng nhiễu tối thiểu (0..=255) để không khuếch đại hạt mịn.
    pub threshold: u8,
}

impl Sharpen {
    pub fn new(amount: f32, radius: f32, threshold: u8) -> Result<Self> {
        if !amount.is_finite() || !(0.0..=3.0).contains(&amount) {
            return Err(Error::invalid("sharpen.amount", "phải nằm trong 0.0..=3.0"));
        }
        if !radius.is_finite() || !(0.5..=10.0).contains(&radius) {
            return Err(Error::invalid("sharpen.radius", "phải nằm trong 0.5..=10.0"));
        }
        Ok(Self { amount, radius, threshold })
    }
}

impl Filter for Sharpen {
    fn name(&self) -> &str {
        "sharpen"
    }

    fn apply(&self, frame: &mut Frame, ctx: &Ctx) -> Result<()> {
        if self.amount <= 1e-4 {
            return Ok(());
        }
        let mut blurred = frame.clone();
        GaussianBlur::new(self.radius)?.apply(&mut blurred, ctx)?;

        let amount = self.amount;
        let thresh = self.threshold as f32;
        let stride = frame.stride();
        let b_data = blurred.data();

        frame
            .data_mut()
            .par_chunks_exact_mut(stride)
            .enumerate()
            .for_each(|(y, row)| {
                let brow = &b_data[y * stride..(y + 1) * stride];
                for (px, bpx) in row.as_chunks_mut::<4>().0.iter_mut().zip(brow.as_chunks::<4>().0) {
                    for c in 0..3 {
                        let diff = px[c] as f32 - bpx[c] as f32;
                        if diff.abs() >= thresh {
                            px[c] = clamp_u8(px[c] as f32 + diff * amount);
                        }
                    }
                }
            });
        Ok(())
    }
}

/// Bảng tra màu 3D LUT chuẩn `.cube` (nội suy tam tuyến, trộn cường độ `intensity`).
#[derive(Clone, Debug)]
pub struct Lut3D {
    pub size: usize,
    /// Dữ liệu `[R, G, B]` trong `0.0..=1.0`, thứ tự chuẩn `.cube`: R đổi nhanh nhất, rồi G, rồi B.
    pub table: Vec<[f32; 3]>,
    pub intensity: f32,
}

impl Lut3D {
    /// Tạo LUT đơn vị (identity) kích thước `size` (thường 17 hoặc 33).
    pub fn identity(size: usize) -> Result<Self> {
        if !(2..=65).contains(&size) {
            return Err(Error::invalid("lut.size", "kích thước LUT phải nằm trong 2..=65"));
        }
        let mut table = Vec::with_capacity(size * size * size);
        let denom = (size - 1) as f32;
        for b in 0..size {
            for g in 0..size {
                for r in 0..size {
                    table.push([r as f32 / denom, g as f32 / denom, b as f32 / denom]);
                }
            }
        }
        Ok(Self { size, table, intensity: 1.0 })
    }

    /// Đọc nội dung file `.cube` (Adobe/DaVinci Resolve).
    pub fn from_cube_str(text: &str, intensity: f32) -> Result<Self> {
        if !intensity.is_finite() || !(0.0..=1.0).contains(&intensity) {
            return Err(Error::invalid("lut.intensity", "cường độ phải nằm trong 0.0..=1.0"));
        }
        let mut size: Option<usize> = None;
        let mut table = Vec::new();
        for (lineno, raw) in text.lines().enumerate() {
            let line = raw.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            if let Some(rest) = line.strip_prefix("LUT_3D_SIZE") {
                let s: usize = rest.trim().parse().map_err(|_| {
                    Error::Decode(format!("dòng {}: LUT_3D_SIZE không hợp lệ", lineno + 1))
                })?;
                if !(2..=65).contains(&s) {
                    return Err(Error::Decode("LUT_3D_SIZE ngoài phạm vi 2..=65".into()));
                }
                size = Some(s);
                table.reserve(s * s * s);
                continue;
            }
            if line.starts_with("TITLE")
                || line.starts_with("DOMAIN_MIN")
                || line.starts_with("DOMAIN_MAX")
            {
                continue;
            }
            if line.starts_with("LUT_1D_SIZE") {
                return Err(Error::Unsupported("chưa hỗ trợ LUT 1D trong file .cube".into()));
            }
            let mut parts = line.split_whitespace();
            let (Some(rs), Some(gs), Some(bs)) = (parts.next(), parts.next(), parts.next()) else {
                continue;
            };
            let r: f32 = rs
                .parse()
                .map_err(|_| Error::Decode(format!("dòng {}: giá trị R sai", lineno + 1)))?;
            let g: f32 = gs
                .parse()
                .map_err(|_| Error::Decode(format!("dòng {}: giá trị G sai", lineno + 1)))?;
            let b: f32 = bs
                .parse()
                .map_err(|_| Error::Decode(format!("dòng {}: giá trị B sai", lineno + 1)))?;
            table.push([r.clamp(0.0, 1.0), g.clamp(0.0, 1.0), b.clamp(0.0, 1.0)]);
        }

        let s = size.ok_or_else(|| Error::Decode("thiếu LUT_3D_SIZE trong file .cube".into()))?;
        let expect = s * s * s;
        if table.len() != expect {
            return Err(Error::Decode(format!(
                "file .cube cần {expect} dòng màu, thực tế có {}",
                table.len()
            )));
        }
        Ok(Self { size: s, table, intensity })
    }

    #[inline]
    fn sample(&self, r: f32, g: f32, b: f32) -> [f32; 3] {
        let s = self.size;
        let max_i = (s - 1) as f32;
        let fr = r * max_i;
        let fg = g * max_i;
        let fb = b * max_i;

        let r0 = (fr.floor() as usize).min(s - 1);
        let g0 = (fg.floor() as usize).min(s - 1);
        let b0 = (fb.floor() as usize).min(s - 1);
        let r1 = (r0 + 1).min(s - 1);
        let g1 = (g0 + 1).min(s - 1);
        let b1 = (b0 + 1).min(s - 1);

        let dr = fr - r0 as f32;
        let dg = fg - g0 as f32;
        let db = fb - b0 as f32;

        let idx = |ri: usize, gi: usize, bi: usize| (bi * s + gi) * s + ri;
        let c000 = self.table[idx(r0, g0, b0)];
        let c100 = self.table[idx(r1, g0, b0)];
        let c010 = self.table[idx(r0, g1, b0)];
        let c110 = self.table[idx(r1, g1, b0)];
        let c001 = self.table[idx(r0, g0, b1)];
        let c101 = self.table[idx(r1, g0, b1)];
        let c011 = self.table[idx(r0, g1, b1)];
        let c111 = self.table[idx(r1, g1, b1)];

        let mut out = [0.0f32; 3];
        for c in 0..3 {
            let c00 = c000[c] + (c100[c] - c000[c]) * dr;
            let c10 = c010[c] + (c110[c] - c010[c]) * dr;
            let c01 = c001[c] + (c101[c] - c001[c]) * dr;
            let c11 = c011[c] + (c111[c] - c011[c]) * dr;
            let c0 = c00 + (c10 - c00) * dg;
            let c1 = c01 + (c11 - c01) * dg;
            out[c] = c0 + (c1 - c0) * db;
        }
        out
    }
}

impl Filter for Lut3D {
    fn name(&self) -> &str {
        "lut_3d"
    }

    fn apply(&self, frame: &mut Frame, _ctx: &Ctx) -> Result<()> {
        if self.intensity <= 1e-4 {
            return Ok(());
        }
        let t = self.intensity;
        let inv_t = 1.0 - t;
        let stride = frame.stride();

        frame.data_mut().par_chunks_exact_mut(stride).for_each(|row| {
            for px in row.as_chunks_mut::<4>().0 {
                let r = px[0] as f32 / 255.0;
                let g = px[1] as f32 / 255.0;
                let b = px[2] as f32 / 255.0;
                let mapped = self.sample(r, g, b);
                px[0] = clamp_u8((r * inv_t + mapped[0] * t) * 255.0);
                px[1] = clamp_u8((g * inv_t + mapped[1] * t) * 255.0);
                px[2] = clamp_u8((b * inv_t + mapped[2] * t) * 255.0);
            }
        });
        Ok(())
    }
}

/// Các preset màu dựng sẵn (dùng trực tiếp qua tên trong Recipe).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ColorPreset {
    /// Tươi, tương phản và sắc nét nhẹ — tối ưu cho truyện tranh (nZ_ComicVideoEditor).
    ComicVibrant,
    /// Ấm áp kiểu điện ảnh.
    CinematicWarm,
    /// Tông lạnh hiện đại.
    CinematicCool,
    /// Trắng đen tương phản cao.
    Noir,
    /// Nổi bật, rực rỡ cho video ngắn.
    VividPop,
}

impl ColorPreset {
    pub fn from_name(name: &str) -> Result<Self> {
        match name.to_ascii_lowercase().as_str() {
            "comic_vibrant" => Ok(Self::ComicVibrant),
            "cinematic_warm" => Ok(Self::CinematicWarm),
            "cinematic_cool" => Ok(Self::CinematicCool),
            "noir" => Ok(Self::Noir),
            "vivid_pop" => Ok(Self::VividPop),
            other => Err(Error::invalid(
                "color.preset",
                format!("không có preset màu `{other}`"),
            )),
        }
    }

    pub fn as_adjust(self) -> (ColorAdjust, Option<Sharpen>) {
        match self {
            ColorPreset::ComicVibrant => (
                ColorAdjust {
                    brightness: 0.02,
                    contrast: 0.16,
                    saturation: 1.28,
                    gamma: 0.96,
                    temperature: 0.06,
                },
                Some(Sharpen { amount: 0.45, radius: 1.2, threshold: 4 }),
            ),
            ColorPreset::CinematicWarm => (
                ColorAdjust {
                    brightness: -0.01,
                    contrast: 0.12,
                    saturation: 1.08,
                    gamma: 1.03,
                    temperature: 0.25,
                },
                None,
            ),
            ColorPreset::CinematicCool => (
                ColorAdjust {
                    brightness: -0.02,
                    contrast: 0.14,
                    saturation: 0.92,
                    gamma: 1.02,
                    temperature: -0.28,
                },
                None,
            ),
            ColorPreset::Noir => (
                ColorAdjust {
                    brightness: -0.02,
                    contrast: 0.35,
                    saturation: 0.0,
                    gamma: 1.08,
                    temperature: 0.0,
                },
                Some(Sharpen { amount: 0.35, radius: 1.0, threshold: 3 }),
            ),
            ColorPreset::VividPop => (
                ColorAdjust {
                    brightness: 0.03,
                    contrast: 0.20,
                    saturation: 1.35,
                    gamma: 0.95,
                    temperature: 0.08,
                },
                Some(Sharpen { amount: 0.3, radius: 1.0, threshold: 4 }),
            ),
        }
    }
}

impl Filter for ColorPreset {
    fn name(&self) -> &str {
        "color_preset"
    }

    fn apply(&self, frame: &mut Frame, ctx: &Ctx) -> Result<()> {
        let (adj, sharpen) = self.as_adjust();
        adj.apply(frame, ctx)?;
        if let Some(sh) = sharpen {
            sh.apply(frame, ctx)?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use nz_core::{Rational, Rgba, Time};

    fn ctx() -> Ctx {
        Ctx {
            time: Time::ZERO,
            frame_index: 0,
            fps: Rational::new(30, 1).unwrap(),
        }
    }

    #[test]
    fn identity_lut_keeps_pixels() {
        let mut f = Frame::filled(16, 16, Rgba::new(73, 149, 211, 255)).unwrap();
        let lut = Lut3D::identity(17).unwrap();
        lut.apply(&mut f, &ctx()).unwrap();
        assert_eq!(f.pixel(8, 8), Some(Rgba::new(73, 149, 211, 255)));
    }

    #[test]
    fn noir_preset_desaturates() {
        let mut f = Frame::filled(16, 16, Rgba::new(220, 40, 20, 255)).unwrap();
        ColorPreset::Noir.apply(&mut f, &ctx()).unwrap();
        let p = f.pixel(8, 8).unwrap();
        assert_eq!(p.r, p.g);
        assert_eq!(p.g, p.b);
    }

    #[test]
    fn cube_parser_roundtrip() {
        let cube = "\
TITLE \"Test\"
LUT_3D_SIZE 2
0.0 0.0 0.0
1.0 0.0 0.0
0.0 1.0 0.0
1.0 1.0 0.0
0.0 0.0 1.0
1.0 0.0 1.0
0.0 1.0 1.0
1.0 1.0 1.0
";
        let lut = Lut3D::from_cube_str(cube, 1.0).unwrap();
        let mut f = Frame::filled(4, 4, Rgba::new(128, 64, 192, 255)).unwrap();
        lut.apply(&mut f, &ctx()).unwrap();
        assert_eq!(f.pixel(2, 2), Some(Rgba::new(128, 64, 192, 255)));
    }
}
