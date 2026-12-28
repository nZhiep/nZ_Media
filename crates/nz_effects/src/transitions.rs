//! Chuyển cảnh (fade, slide, zoom, glitch) giữa 2 khung hình và bản `Filter` đơn khung tương ứng.
//! Tối ưu CPU bằng SWAR số nguyên 8-bit và bảng tọa độ tính sẵn theo hàng.

use nz_core::{Ctx, Error, Filter, Frame, Result, Rgba, Time};
use rayon::prelude::*;

use crate::easing::{
    axis_coord, build_x_map, hash_f32, lerp_rgba_u32, load_px, progress_in_window,
    sample_row_pair_swar, Easing,
};

/// Trait chuyển cảnh giữa 2 khung `from` và `to` tại tiến độ `t` (`0.0..=1.0`).
pub trait Transition: Send + Sync {
    fn name(&self) -> &str;
    fn blend(&self, from: &Frame, to: &Frame, t: f32) -> Result<Frame>;
}

fn check_same_size(from: &Frame, to: &Frame) -> Result<()> {
    if from.width() != to.width() || from.height() != to.height() {
        return Err(Error::invalid(
            "transition.size",
            format!(
                "hai khung khác kích thước: {}x{} vs {}x{}",
                from.width(),
                from.height(),
                to.width(),
                to.height()
            ),
        ));
    }
    Ok(())
}

/// Chuyển cảnh hòa tan (CrossFade) bằng SWAR số nguyên 8-bit.
#[derive(Clone, Copy, Debug, Default)]
pub struct CrossFade {
    pub easing: Easing,
}

impl Transition for CrossFade {
    fn name(&self) -> &str {
        "fade"
    }

    fn blend(&self, from: &Frame, to: &Frame, t: f32) -> Result<Frame> {
        check_same_size(from, to)?;
        let k = self.easing.eval(t);
        if k <= 1e-5 {
            return Ok(from.clone());
        }
        if k >= 1.0 - 1e-5 {
            return Ok(to.clone());
        }
        let wk = (k * 256.0 + 0.5) as u32;
        let mut out = Frame::new(from.width(), from.height())?;
        out.pts = from.pts;
        let stride = out.stride();
        let f_data = from.data();
        let t_data = to.data();

        out.data_mut()
            .par_chunks_exact_mut(stride)
            .enumerate()
            .for_each(|(y, drow)| {
                let arow = &f_data[y * stride..(y + 1) * stride];
                let brow = &t_data[y * stride..(y + 1) * stride];
                for ((d, a), b) in drow
                    .as_chunks_mut::<4>()
                    .0
                    .iter_mut()
                    .zip(arow.as_chunks::<4>().0)
                    .zip(brow.as_chunks::<4>().0)
                {
                    let pa = u32::from_ne_bytes(*a);
                    let pb = u32::from_ne_bytes(*b);
                    *d = lerp_rgba_u32(pa, pb, wk).to_ne_bytes();
                }
            });
        Ok(out)
    }
}

/// Hướng trượt cho `SlideTransition`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SlideDirection {
    Left,
    Right,
    Up,
    Down,
}

/// Chuyển cảnh trượt đẩy (Slide Push).
#[derive(Clone, Copy, Debug)]
pub struct SlideTransition {
    pub direction: SlideDirection,
    pub easing: Easing,
}

impl SlideTransition {
    pub fn new(direction: SlideDirection) -> Self {
        Self { direction, easing: Easing::EaseInOut }
    }
}

impl Transition for SlideTransition {
    fn name(&self) -> &str {
        "slide"
    }

    fn blend(&self, from: &Frame, to: &Frame, t: f32) -> Result<Frame> {
        check_same_size(from, to)?;
        let k = self.easing.eval(t);
        if k <= 1e-5 {
            return Ok(from.clone());
        }
        if k >= 1.0 - 1e-5 {
            return Ok(to.clone());
        }

        let w = from.width() as usize;
        let h = from.height() as usize;
        let mut out = Frame::new(from.width(), from.height())?;
        out.pts = from.pts;
        let stride = out.stride();
        let f_data = from.data();
        let t_data = to.data();

        match self.direction {
            SlideDirection::Left => {
                let shift = (w as f32 * k + 0.5) as usize;
                let split = w - shift;
                out.data_mut()
                    .par_chunks_exact_mut(stride)
                    .enumerate()
                    .for_each(|(y, drow)| {
                        let arow = &f_data[y * stride..(y + 1) * stride];
                        let brow = &t_data[y * stride..(y + 1) * stride];
                        drow[..split * 4].copy_from_slice(&arow[shift * 4..]);
                        drow[split * 4..].copy_from_slice(&brow[..shift * 4]);
                    });
            }
            SlideDirection::Right => {
                let shift = (w as f32 * k + 0.5) as usize;
                let split = shift;
                out.data_mut()
                    .par_chunks_exact_mut(stride)
                    .enumerate()
                    .for_each(|(y, drow)| {
                        let arow = &f_data[y * stride..(y + 1) * stride];
                        let brow = &t_data[y * stride..(y + 1) * stride];
                        drow[..split * 4].copy_from_slice(&brow[(w - shift) * 4..]);
                        drow[split * 4..].copy_from_slice(&arow[..(w - shift) * 4]);
                    });
            }
            SlideDirection::Up => {
                let shift = (h as f32 * k + 0.5) as usize;
                let split = h - shift;
                out.data_mut()
                    .par_chunks_exact_mut(stride)
                    .enumerate()
                    .for_each(|(y, drow)| {
                        if y < split {
                            let sy = y + shift;
                            drow.copy_from_slice(&f_data[sy * stride..(sy + 1) * stride]);
                        } else {
                            let sy = y - split;
                            drow.copy_from_slice(&t_data[sy * stride..(sy + 1) * stride]);
                        }
                    });
            }
            SlideDirection::Down => {
                let shift = (h as f32 * k + 0.5) as usize;
                let split = shift;
                out.data_mut()
                    .par_chunks_exact_mut(stride)
                    .enumerate()
                    .for_each(|(y, drow)| {
                        if y < split {
                            let sy = y + (h - shift);
                            drow.copy_from_slice(&t_data[sy * stride..(sy + 1) * stride]);
                        } else {
                            let sy = y - split;
                            drow.copy_from_slice(&f_data[sy * stride..(sy + 1) * stride]);
                        }
                    });
            }
        }
        Ok(out)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ZoomDirection {
    In,
    Out,
}

/// Chuyển cảnh Zoom (phóng lao tới hoặc lùi ra kết hợp hòa tan mượt) — tối ưu bảng X + SWAR 8-bit.
#[derive(Clone, Copy, Debug)]
pub struct ZoomTransition {
    pub direction: ZoomDirection,
    /// Hệ số phóng tối đa ở đỉnh chuyển cảnh (ví dụ 1.8).
    pub max_zoom: f32,
    pub easing: Easing,
}

impl ZoomTransition {
    pub fn new(direction: ZoomDirection, max_zoom: f32) -> Result<Self> {
        if !max_zoom.is_finite() || !(1.05..=5.0).contains(&max_zoom) {
            return Err(Error::invalid("zoom.max_zoom", "phải nằm trong 1.05..=5.0"));
        }
        Ok(Self { direction, max_zoom, easing: Easing::EaseInOut })
    }
}

impl Transition for ZoomTransition {
    fn name(&self) -> &str {
        "zoom"
    }

    fn blend(&self, from: &Frame, to: &Frame, t: f32) -> Result<Frame> {
        check_same_size(from, to)?;
        let k = self.easing.eval(t);
        if k <= 1e-5 {
            return Ok(from.clone());
        }
        if k >= 1.0 - 1e-5 {
            return Ok(to.clone());
        }

        let (scale_a, scale_b) = match self.direction {
            ZoomDirection::In => {
                let sa = 1.0 + (self.max_zoom - 1.0) * k;
                let sb = 1.0 / (1.0 + (self.max_zoom - 1.0) * (1.0 - k));
                (sa, sb)
            }
            ZoomDirection::Out => {
                let sa = 1.0 / (1.0 + (self.max_zoom - 1.0) * k);
                let sb = 1.0 + (self.max_zoom - 1.0) * (1.0 - k);
                (sa, sb)
            }
        };

        let inv_a = 1.0 / scale_a;
        let inv_b = 1.0 / scale_b;
        let wi = from.width() as usize;
        let hi = from.height() as usize;
        let cx = (wi as f32 - 1.0) * 0.5;
        let cy = (hi as f32 - 1.0) * 0.5;
        let wk = (k * 256.0 + 0.5) as u32;

        // Tính trước bảng tọa độ X cho cả 2 khung một lần duy nhất
        let x_map_a = build_x_map(wi, wi, cx - cx * inv_a, inv_a);
        let x_map_b = build_x_map(wi, wi, cx - cx * inv_b, inv_b);

        let mut out = Frame::new(from.width(), from.height())?;
        out.pts = from.pts;
        let stride = out.stride();
        let f_data = from.data();
        let t_data = to.data();
        let max_y = hi - 1;

        out.data_mut()
            .par_chunks_exact_mut(stride)
            .enumerate()
            .for_each(|(y, drow)| {
                let dy = y as f32 - cy;
                let (ya0, ya1, fya) = axis_coord(cy + dy * inv_a, max_y);
                let (yb0, yb1, fyb) = axis_coord(cy + dy * inv_b, max_y);
                let a_row0 = &f_data[ya0 * stride..(ya0 + 1) * stride];
                let a_row1 = &f_data[ya1 * stride..(ya1 + 1) * stride];
                let b_row0 = &t_data[yb0 * stride..(yb0 + 1) * stride];
                let b_row1 = &t_data[yb1 * stride..(yb1 + 1) * stride];

                for ((px, &(xa0, xa1, fxa)), &(xb0, xb1, fxb)) in drow
                    .as_chunks_mut::<4>()
                    .0
                    .iter_mut()
                    .zip(x_map_a.iter())
                    .zip(x_map_b.iter())
                {
                    let pa = sample_row_pair_swar(a_row0, a_row1, xa0, xa1, fxa, fya);
                    let pb = sample_row_pair_swar(b_row0, b_row1, xb0, xb1, fxb, fyb);
                    *px = lerp_rgba_u32(pa, pb, wk).to_ne_bytes();
                }
            });
        Ok(out)
    }
}

/// Chuyển cảnh Glitch (xé dải ngang + lệch kênh màu RGB, đạt đỉnh tại `t = 0.5`).
#[derive(Clone, Copy, Debug)]
pub struct GlitchTransition {
    /// Cường độ (0.0..=1.0).
    pub intensity: f32,
    /// Số dải ngang bị xé (ví dụ 12..=32).
    pub slices: u32,
    pub seed: u64,
}

impl GlitchTransition {
    pub fn new(intensity: f32, slices: u32, seed: u64) -> Result<Self> {
        if !intensity.is_finite() || !(0.0..=1.0).contains(&intensity) {
            return Err(Error::invalid("glitch.intensity", "phải nằm trong 0.0..=1.0"));
        }
        if !(1..=256).contains(&slices) {
            return Err(Error::invalid("glitch.slices", "số dải phải trong 1..=256"));
        }
        Ok(Self { intensity, slices, seed })
    }
}

impl Transition for GlitchTransition {
    fn name(&self) -> &str {
        "glitch"
    }

    fn blend(&self, from: &Frame, to: &Frame, t: f32) -> Result<Frame> {
        check_same_size(from, to)?;
        let t = t.clamp(0.0, 1.0);
        if t <= 1e-5 {
            return Ok(from.clone());
        }
        if t >= 1.0 - 1e-5 {
            return Ok(to.clone());
        }

        let peak = (1.0 - (t - 0.5).abs() * 2.0).clamp(0.0, 1.0);
        let power = peak * self.intensity;
        let w = from.width() as i32;
        let h = from.height() as usize;
        let slices = self.slices as usize;
        let tick = (t * 60.0) as u64;

        let max_shift = (w as f32 * 0.08 * power + 0.5) as i32;
        let rgb_split = (w as f32 * 0.018 * power + 0.5).max(1.0) as i32;

        let band_params: Vec<(i32, bool)> = (0..slices)
            .map(|b| {
                let s = self.seed ^ (tick.wrapping_mul(131)) ^ (b as u64).wrapping_mul(9973);
                let r1 = hash_f32(s);
                let r2 = hash_f32(s.wrapping_add(17));
                let shift = if r1 > 0.35 {
                    ((r1 * 2.0 - 1.0) * max_shift as f32) as i32
                } else {
                    0
                };
                let use_to = r2 < t;
                (shift, use_to)
            })
            .collect();

        let mut out = Frame::new(from.width(), from.height())?;
        out.pts = from.pts;
        let stride = out.stride();
        let f_data = from.data();
        let t_data = to.data();

        out.data_mut()
            .par_chunks_exact_mut(stride)
            .enumerate()
            .for_each(|(y, drow)| {
                let band = (y * slices / h).min(slices - 1);
                let (shift, use_to) = band_params[band];
                let src = if use_to { t_data } else { f_data };
                let srow = &src[y * stride..(y + 1) * stride];

                for (x, px) in drow.as_chunks_mut::<4>().0.iter_mut().enumerate() {
                    let xi = x as i32 + shift;
                    let xr = (xi - rgb_split).clamp(0, w - 1) as usize * 4;
                    let xg = xi.clamp(0, w - 1) as usize * 4;
                    let xb = (xi + rgb_split).clamp(0, w - 1) as usize * 4;
                    px[0] = srow[xr];
                    px[1] = srow[xg + 1];
                    px[2] = srow[xb + 2];
                    px[3] = srow[xg + 3];
                }
            });

        Ok(out)
    }
}

/// Hiệu ứng Glitch đơn khung cài `nz_core::Filter`.
#[derive(Clone, Copy, Debug)]
pub struct GlitchFilter {
    pub intensity: f32,
    pub slices: u32,
    pub start: Time,
    pub duration: Time,
    pub seed: u64,
}

impl GlitchFilter {
    pub fn new(intensity: f32, slices: u32, start: Time, duration: Time, seed: u64) -> Result<Self> {
        if !intensity.is_finite() || !(0.0..=1.0).contains(&intensity) {
            return Err(Error::invalid("glitch.intensity", "phải nằm trong 0.0..=1.0"));
        }
        if !(1..=256).contains(&slices) {
            return Err(Error::invalid("glitch.slices", "số dải phải trong 1..=256"));
        }
        if duration.micros() <= 0 {
            return Err(Error::invalid("glitch.duration", "thời lượng phải > 0"));
        }
        Ok(Self { intensity, slices, start, duration, seed })
    }
}

impl Filter for GlitchFilter {
    fn name(&self) -> &str {
        "glitch"
    }

    fn apply(&self, frame: &mut Frame, ctx: &Ctx) -> Result<()> {
        let Some(p) = progress_in_window(ctx.time, self.start, self.duration) else {
            return Ok(());
        };
        let tr = GlitchTransition::new(self.intensity, self.slices, self.seed ^ ctx.frame_index)?;
        let out = tr.blend(frame, frame, (0.2 + 0.6 * p).clamp(0.05, 0.95))?;
        *frame = out;
        Ok(())
    }
}

/// Fade in / Fade out từ/về một màu (mặc định đen) cài `nz_core::Filter` — tối ưu SWAR số nguyên.
#[derive(Clone, Copy, Debug)]
pub struct FadeToColor {
    pub color: Rgba,
    pub start: Time,
    pub duration: Time,
    /// `true` = fade in (từ màu -> hình); `false` = fade out (từ hình -> màu).
    pub fade_in: bool,
    pub easing: Easing,
}

impl FadeToColor {
    pub fn fade_in(start: Time, duration: Time, color: Rgba) -> Result<Self> {
        if duration.micros() <= 0 {
            return Err(Error::invalid("fade.duration", "thời lượng phải > 0"));
        }
        Ok(Self { color, start, duration, fade_in: true, easing: Easing::SmoothStep })
    }

    pub fn fade_out(start: Time, duration: Time, color: Rgba) -> Result<Self> {
        if duration.micros() <= 0 {
            return Err(Error::invalid("fade.duration", "thời lượng phải > 0"));
        }
        Ok(Self { color, start, duration, fade_in: false, easing: Easing::SmoothStep })
    }
}

impl Filter for FadeToColor {
    fn name(&self) -> &str {
        if self.fade_in { "fade_in" } else { "fade_out" }
    }

    fn apply(&self, frame: &mut Frame, ctx: &Ctx) -> Result<()> {
        let Some(p) = progress_in_window(ctx.time, self.start, self.duration) else {
            return Ok(());
        };
        let e = self.easing.eval(p);
        let color_weight = if self.fade_in { 1.0 - e } else { e };
        let wk = (color_weight * 256.0 + 0.5) as u32;
        if wk == 0 {
            return Ok(());
        }
        let target_u32 = u32::from_ne_bytes([self.color.r, self.color.g, self.color.b, 255]);
        let stride = frame.stride();
        frame.data_mut().par_chunks_exact_mut(stride).for_each(|row| {
            for px in row.as_chunks_mut::<4>().0 {
                let a = px[3];
                let blended = lerp_rgba_u32(load_px(px, 0), target_u32, wk).to_ne_bytes();
                px[0] = blended[0];
                px[1] = blended[1];
                px[2] = blended[2];
                px[3] = a;
            }
        });
        Ok(())
    }
}

/// Bọc bất kỳ `Transition` nào thành một `nz_core::Filter`.
pub struct TransitionFilter<T: Transition> {
    pub target: Frame,
    pub start: Time,
    pub duration: Time,
    pub transition: T,
}

impl<T: Transition> Filter for TransitionFilter<T> {
    fn name(&self) -> &str {
        self.transition.name()
    }

    fn apply(&self, frame: &mut Frame, ctx: &Ctx) -> Result<()> {
        let Some(p) = progress_in_window(ctx.time, self.start, self.duration) else {
            return Ok(());
        };
        let blended = self.transition.blend(frame, &self.target, p)?;
        *frame = blended;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use nz_core::Rational;

    #[test]
    fn crossfade_midpoint_averages_colors() {
        let a = Frame::filled(32, 32, Rgba::new(0, 0, 0, 255)).unwrap();
        let b = Frame::filled(32, 32, Rgba::new(200, 100, 50, 255)).unwrap();
        let out = CrossFade { easing: Easing::Linear }.blend(&a, &b, 0.5).unwrap();
        let p = out.pixel(16, 16).unwrap();
        assert_eq!(p, Rgba::new(100, 50, 25, 255));
    }

    #[test]
    fn slide_left_midpoint_shows_both_halves() {
        let a = Frame::filled(32, 16, Rgba::new(255, 0, 0, 255)).unwrap();
        let b = Frame::filled(32, 16, Rgba::new(0, 0, 255, 255)).unwrap();
        let out = SlideTransition { direction: SlideDirection::Left, easing: Easing::Linear }
            .blend(&a, &b, 0.5)
            .unwrap();
        assert_eq!(out.pixel(4, 8), Some(Rgba::new(255, 0, 0, 255)));
        assert_eq!(out.pixel(28, 8), Some(Rgba::new(0, 0, 255, 255)));
    }

    #[test]
    fn zoom_and_glitch_transitions_succeed() {
        let a = Frame::filled(64, 64, Rgba::new(220, 40, 40, 255)).unwrap();
        let b = Frame::filled(64, 64, Rgba::new(40, 120, 240, 255)).unwrap();
        let z = ZoomTransition::new(ZoomDirection::In, 1.8).unwrap().blend(&a, &b, 0.5).unwrap();
        assert_eq!((z.width(), z.height()), (64, 64));

        let g = GlitchTransition::new(0.8, 16, 99).unwrap().blend(&a, &b, 0.5).unwrap();
        assert_eq!((g.width(), g.height()), (64, 64));
    }

    #[test]
    fn transition_filter_wrapper_works_as_core_filter() {
        let mut a = Frame::filled(32, 32, Rgba::BLACK).unwrap();
        let b = Frame::filled(32, 32, Rgba::WHITE).unwrap();
        let f = TransitionFilter {
            target: b,
            start: Time::ZERO,
            duration: Time::from_secs_f64(1.0),
            transition: CrossFade { easing: Easing::Linear },
        };
        let ctx = Ctx {
            time: Time::from_secs_f64(0.5),
            frame_index: 15,
            fps: Rational::new(30, 1).unwrap(),
        };
        f.apply(&mut a, &ctx).unwrap();
        let p = a.pixel(10, 10).unwrap();
        assert!((p.r as i32 - 128).abs() <= 1);
    }
}
