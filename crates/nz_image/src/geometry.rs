//! Biến đổi hình học: cắt (crop theo vùng/tỉ lệ), resize Lanczos, ghép lên khung đích có hậu cảnh mờ.

use std::f32::consts::PI;

use nz_core::{Ctx, Error, Filter, Frame, FrameTransform, Result, Rgba};
use rayon::prelude::*;

use crate::stylize::{alpha_composite_over, GaussianBlur};

/// Điểm neo khi cắt khung theo tỉ lệ.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum CropFocus {
    Center,
    Top,
    Bottom,
    Left,
    Right,
    /// Điểm neo chuẩn hóa (0.0..=1.0, 0.0..=1.0).
    Point(f32, f32),
}

impl CropFocus {
    fn normalized(self) -> (f32, f32) {
        match self {
            CropFocus::Center => (0.5, 0.5),
            CropFocus::Top => (0.5, 0.0),
            CropFocus::Bottom => (0.5, 1.0),
            CropFocus::Left => (0.0, 0.5),
            CropFocus::Right => (1.0, 0.5),
            CropFocus::Point(x, y) => (x.clamp(0.0, 1.0), y.clamp(0.0, 1.0)),
        }
    }
}

/// Cắt một vùng hình chữ nhật cố định `(x, y, width, height)`.
#[derive(Clone, Copy, Debug)]
pub struct CropRect {
    pub x: u32,
    pub y: u32,
    pub width: u32,
    pub height: u32,
}

impl CropRect {
    pub fn crop(&self, frame: &Frame) -> Result<Frame> {
        if self.width == 0 || self.height == 0 {
            return Err(Error::invalid("crop.size", "chiều rộng và chiều cao phải > 0"));
        }
        let end_x = self.x.saturating_add(self.width);
        let end_y = self.y.saturating_add(self.height);
        if end_x > frame.width() || end_y > frame.height() {
            return Err(Error::invalid(
                "crop.bounds",
                format!(
                    "vùng cắt ({}, {}, {}x{}) vượt kích thước khung {}x{}",
                    self.x,
                    self.y,
                    self.width,
                    self.height,
                    frame.width(),
                    frame.height()
                ),
            ));
        }

        let mut out = Frame::new(self.width, self.height)?;
        out.pts = frame.pts;
        let x0 = self.x as usize * 4;
        let row_bytes = self.width as usize * 4;

        out.data_mut()
            .par_chunks_exact_mut(row_bytes)
            .enumerate()
            .for_each(|(dy, dst_row)| {
                let src_row = frame.row(self.y + dy as u32);
                dst_row.copy_from_slice(&src_row[x0..x0 + row_bytes]);
            });
        Ok(out)
    }
}

impl FrameTransform for CropRect {
    fn name(&self) -> &str {
        "crop_rect"
    }

    fn apply(&self, frame: &Frame, _ctx: &Ctx) -> Result<Frame> {
        self.crop(frame)
    }
}

/// Cắt giữ đúng tỉ lệ khung hình (ví dụ 9:16, 16:9, 1:1) không méo ảnh.
#[derive(Clone, Copy, Debug)]
pub struct CropRatio {
    pub num: u32,
    pub den: u32,
    pub focus: CropFocus,
}

impl CropRatio {
    pub fn new(num: u32, den: u32, focus: CropFocus) -> Result<Self> {
        if num == 0 || den == 0 {
            return Err(Error::invalid("crop.ratio", "tỉ lệ phải khác 0"));
        }
        Ok(Self { num, den, focus })
    }

    pub fn vertical_9_16(focus: CropFocus) -> Self {
        Self { num: 9, den: 16, focus }
    }

    pub fn landscape_16_9(focus: CropFocus) -> Self {
        Self { num: 16, den: 9, focus }
    }

    pub fn square_1_1(focus: CropFocus) -> Self {
        Self { num: 1, den: 1, focus }
    }

    pub fn compute_rect(&self, src_w: u32, src_h: u32) -> Result<CropRect> {
        if self.num == 0 || self.den == 0 {
            return Err(Error::invalid("crop.ratio", "tỉ lệ phải khác 0"));
        }
        let target = self.num as f64 / self.den as f64;
        let current = src_w as f64 / src_h as f64;

        let (cw, ch) = if current > target {
            let w = ((src_h as f64 * target).round() as u32).clamp(1, src_w);
            (w, src_h)
        } else {
            let h = ((src_w as f64 / target).round() as u32).clamp(1, src_h);
            (src_w, h)
        };

        let (fx, fy) = self.focus.normalized();
        let x = ((src_w - cw) as f32 * fx).round() as u32;
        let y = ((src_h - ch) as f32 * fy).round() as u32;
        Ok(CropRect { x, y, width: cw, height: ch })
    }
}

impl FrameTransform for CropRatio {
    fn name(&self) -> &str {
        "crop_ratio"
    }

    fn apply(&self, frame: &Frame, _ctx: &Ctx) -> Result<Frame> {
        let rect = self.compute_rect(frame.width(), frame.height())?;
        rect.crop(frame)
    }
}

#[inline]
fn sinc(x: f32) -> f32 {
    if x.abs() < 1e-6 {
        1.0
    } else {
        let px = PI * x;
        px.sin() / px
    }
}

#[inline]
fn lanczos_weight(x: f32, a: f32) -> f32 {
    let ax = x.abs();
    if ax >= a {
        0.0
    } else {
        sinc(x) * sinc(x / a)
    }
}

struct AxisCoeffs {
    start: usize,
    weights: Vec<f32>,
}

fn build_lanczos_table(src_len: u32, dst_len: u32, a: f32) -> Vec<AxisCoeffs> {
    let ratio = src_len as f32 / dst_len as f32;
    let filter_scale = ratio.max(1.0);
    let support = a * filter_scale;

    (0..dst_len)
        .map(|dst_i| {
            let center = (dst_i as f32 + 0.5) * ratio - 0.5;
            let left = (center - support).floor().max(0.0) as isize;
            let right = (center + support).ceil().min((src_len - 1) as f32) as isize;

            let mut weights = Vec::with_capacity((right - left + 1).max(1) as usize);
            let mut sum = 0.0f32;
            for src_i in left..=right {
                let w = lanczos_weight((src_i as f32 - center) / filter_scale, a);
                weights.push(w);
                sum += w;
            }
            if sum.abs() > 1e-6 {
                let inv = 1.0 / sum;
                for w in &mut weights {
                    *w *= inv;
                }
            } else if !weights.is_empty() {
                weights[0] = 1.0;
            }
            AxisCoeffs {
                start: left as usize,
                weights,
            }
        })
        .collect()
}

/// Đổi kích thước bằng bộ lọc Lanczos tách 2 chiều (mặc định Lanczos3) chạy song song với `rayon`.
#[derive(Clone, Copy, Debug)]
pub struct ResizeLanczos {
    pub width: u32,
    pub height: u32,
    /// Bán kính a (thường là 3.0 cho Lanczos3, 2.0 cho Lanczos2).
    pub a: f32,
}

impl ResizeLanczos {
    pub fn new(width: u32, height: u32) -> Result<Self> {
        Self::with_radius(width, height, 3.0)
    }

    pub fn with_radius(width: u32, height: u32, a: f32) -> Result<Self> {
        if width == 0 || height == 0 {
            return Err(Error::invalid("resize.size", "kích thước đích phải > 0"));
        }
        if !a.is_finite() || a < 1.0 || a > 5.0 {
            return Err(Error::invalid("resize.a", "bán kính Lanczos phải trong 1.0..=5.0"));
        }
        Ok(Self { width, height, a })
    }

    pub fn resize(&self, frame: &Frame) -> Result<Frame> {
        let src_w = frame.width();
        let src_h = frame.height();
        if src_w == self.width && src_h == self.height {
            return Ok(frame.clone());
        }

        let x_table = build_lanczos_table(src_w, self.width, self.a);
        let y_table = build_lanczos_table(src_h, self.height, self.a);

        // Bước 1: lọc ngang (src_w x src_h -> dst_w x src_h) lưu f32 tránh sai số làm tròn kép
        let tmp_stride = self.width as usize * 4;
        let mut tmp = vec![0.0f32; tmp_stride * src_h as usize];
        let src_data = frame.data();
        let src_stride = frame.stride();

        tmp.par_chunks_exact_mut(tmp_stride)
            .enumerate()
            .for_each(|(y, dst_row)| {
                let srow = &src_data[y * src_stride..(y + 1) * src_stride];
                for (dx, coeff) in x_table.iter().enumerate() {
                    let mut r = 0.0f32;
                    let mut g = 0.0f32;
                    let mut b = 0.0f32;
                    let mut a = 0.0f32;
                    let mut idx = coeff.start * 4;
                    for &w in &coeff.weights {
                        r += srow[idx] as f32 * w;
                        g += srow[idx + 1] as f32 * w;
                        b += srow[idx + 2] as f32 * w;
                        a += srow[idx + 3] as f32 * w;
                        idx += 4;
                    }
                    let o = dx * 4;
                    dst_row[o] = r;
                    dst_row[o + 1] = g;
                    dst_row[o + 2] = b;
                    dst_row[o + 3] = a;
                }
            });

        // Bước 2: lọc dọc (dst_w x src_h -> dst_w x dst_h)
        let mut out = Frame::new(self.width, self.height)?;
        out.pts = frame.pts;
        let dst_w = self.width as usize;

        out.data_mut()
            .par_chunks_exact_mut(dst_w * 4)
            .enumerate()
            .for_each(|(dy, dst_row)| {
                let coeff = &y_table[dy];
                for dx in 0..dst_w {
                    let mut r = 0.0f32;
                    let mut g = 0.0f32;
                    let mut b = 0.0f32;
                    let mut a = 0.0f32;
                    let col_off = dx * 4;
                    for (k, &w) in coeff.weights.iter().enumerate() {
                        let row_off = (coeff.start + k) * tmp_stride + col_off;
                        r += tmp[row_off] * w;
                        g += tmp[row_off + 1] * w;
                        b += tmp[row_off + 2] * w;
                        a += tmp[row_off + 3] * w;
                    }
                    let o = dx * 4;
                    dst_row[o] = r.round().clamp(0.0, 255.0) as u8;
                    dst_row[o + 1] = g.round().clamp(0.0, 255.0) as u8;
                    dst_row[o + 2] = b.round().clamp(0.0, 255.0) as u8;
                    dst_row[o + 3] = a.round().clamp(0.0, 255.0) as u8;
                }
            });

        Ok(out)
    }
}

impl FrameTransform for ResizeLanczos {
    fn name(&self) -> &str {
        "resize_lanczos"
    }

    fn apply(&self, frame: &Frame, _ctx: &Ctx) -> Result<Frame> {
        self.resize(frame)
    }
}

/// Kiểu nền khi đặt khung ảnh vào khung đích khác tỉ lệ (ví dụ ảnh 16:9 đặt vào 9:16).
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum BackgroundMode {
    Solid(Rgba),
    /// Phóng đầy khung đích, làm mờ và làm tối nhẹ hậu cảnh.
    BlurredBackdrop { blur_radius: f32, dim: f32 },
}

/// Đặt vừa ảnh gốc (contain) vào khung đích kèm nền màu hoặc hậu cảnh làm mờ.
#[derive(Clone, Copy, Debug)]
pub struct FitCanvas {
    pub width: u32,
    pub height: u32,
    pub background: BackgroundMode,
}

impl FitCanvas {
    pub fn new(width: u32, height: u32, background: BackgroundMode) -> Result<Self> {
        if width == 0 || height == 0 {
            return Err(Error::invalid("fit_canvas.size", "kích thước đích phải > 0"));
        }
        Ok(Self { width, height, background })
    }
}

impl FrameTransform for FitCanvas {
    fn name(&self) -> &str {
        "fit_canvas"
    }

    fn apply(&self, frame: &Frame, ctx: &Ctx) -> Result<Frame> {
        let mut canvas = match self.background {
            BackgroundMode::Solid(c) => Frame::filled(self.width, self.height, c)?,
            BackgroundMode::BlurredBackdrop { blur_radius, dim } => {
                // Cắt phủ đầy (cover) rồi hạ độ phân giải nhẹ để blur siêu nhanh, sau đó phóng lên đích
                let crop = CropRatio::new(self.width, self.height, CropFocus::Center)?;
                let covered = crop.apply(frame, ctx)?;
                let ds_w = (self.width / 2).max(1);
                let ds_h = (self.height / 2).max(1);
                let mut bg = ResizeLanczos::with_radius(ds_w, ds_h, 2.0)?.resize(&covered)?;
                let blur = GaussianBlur::new((blur_radius * 0.5).max(1.0))?;
                blur.apply(&mut bg, ctx)?;
                let mut bg = ResizeLanczos::with_radius(self.width, self.height, 2.0)?.resize(&bg)?;
                let factor = (1.0 - dim.clamp(0.0, 1.0)).clamp(0.0, 1.0);
                if (factor - 1.0).abs() > 1e-4 {
                    bg.data_mut().par_chunks_exact_mut(4).for_each(|px| {
                        px[0] = (px[0] as f32 * factor).round() as u8;
                        px[1] = (px[1] as f32 * factor).round() as u8;
                        px[2] = (px[2] as f32 * factor).round() as u8;
                    });
                }
                bg
            }
        };
        canvas.pts = frame.pts;

        // Tính kích thước contain giữ nguyên tỉ lệ gốc
        let scale = (self.width as f64 / frame.width() as f64)
            .min(self.height as f64 / frame.height() as f64);
        let fg_w = ((frame.width() as f64 * scale).round() as u32).clamp(1, self.width);
        let fg_h = ((frame.height() as f64 * scale).round() as u32).clamp(1, self.height);
        let fg = ResizeLanczos::new(fg_w, fg_h)?.resize(frame)?;

        let ox = ((self.width - fg_w) / 2) as i32;
        let oy = ((self.height - fg_h) / 2) as i32;
        alpha_composite_over(&mut canvas, &fg, ox, oy);
        Ok(canvas)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use nz_core::{Rational, Time};

    fn dummy_ctx() -> Ctx {
        Ctx {
            time: Time::ZERO,
            frame_index: 0,
            fps: Rational::new(30, 1).unwrap(),
        }
    }

    #[test]
    fn crop_ratio_9_16_from_16_9() {
        let f = Frame::filled(1920, 1080, Rgba::WHITE).unwrap();
        let out = CropRatio::vertical_9_16(CropFocus::Center)
            .apply(&f, &dummy_ctx())
            .unwrap();
        assert_eq!(out.height(), 1080);
        assert_eq!(out.width(), 608);
    }

    #[test]
    fn resize_lanczos_solid_color_preserved() {
        let c = Rgba::new(42, 128, 220, 255);
        let f = Frame::filled(64, 48, c).unwrap();
        let out = ResizeLanczos::new(30, 20).unwrap().resize(&f).unwrap();
        assert_eq!(out.width(), 30);
        assert_eq!(out.height(), 20);
        assert_eq!(out.pixel(15, 10), Some(c));
    }

    #[test]
    fn fit_canvas_blurred_backdrop_dimensions() {
        let f = Frame::filled(160, 90, Rgba::new(200, 80, 40, 255)).unwrap();
        let fit = FitCanvas::new(
            90,
            160,
            BackgroundMode::BlurredBackdrop { blur_radius: 12.0, dim: 0.35 },
        )
        .unwrap();
        let out = fit.apply(&f, &dummy_ctx()).unwrap();
        assert_eq!(out.width(), 90);
        assert_eq!(out.height(), 160);
    }
}
