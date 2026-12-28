//! Hiệu ứng chuyển động khung hình: Ken Burns (zoom-pan mượt) và CameraShake (rung khung).
//! Tối ưu CPU bằng bảng tọa độ theo hàng + số nguyên cố định Q16 + nội suy SWAR 8-bit.

use std::f32::consts::TAU;

use nz_core::{Ctx, Error, Filter, Frame, Result, Time};
use rayon::prelude::*;

use crate::easing::{axis_coord, build_x_map, progress_in_window, sample_row_pair_swar, Easing};

/// Hiệu ứng Ken Burns: phóng to/thu nhỏ và lia máy mượt trên ảnh tĩnh hoặc video truyện tranh.
#[derive(Clone, Copy, Debug)]
pub struct KenBurns {
    /// Tỉ lệ phóng lúc bắt đầu (>= 1.0 để không hở viền; ví dụ 1.0).
    pub start_scale: f32,
    /// Tỉ lệ phóng lúc kết thúc (ví dụ 1.25).
    pub end_scale: f32,
    /// Tâm nhìn lúc bắt đầu chuẩn hóa `0.0..=1.0` (mặc định `(0.5, 0.5)`).
    pub start_center: (f32, f32),
    /// Tâm nhìn lúc kết thúc chuẩn hóa `0.0..=1.0`.
    pub end_center: (f32, f32),
    pub start: Time,
    pub duration: Time,
    pub easing: Easing,
}

impl KenBurns {
    pub fn zoom_in(start: Time, duration: Time, end_scale: f32) -> Result<Self> {
        let kb = Self {
            start_scale: 1.0,
            end_scale,
            start_center: (0.5, 0.5),
            end_center: (0.5, 0.5),
            start,
            duration,
            easing: Easing::EaseInOut,
        };
        kb.validate()?;
        Ok(kb)
    }

    pub fn validate(&self) -> Result<()> {
        if !self.start_scale.is_finite() || self.start_scale < 0.2 || self.start_scale > 10.0 {
            return Err(Error::invalid("ken_burns.start_scale", "phải nằm trong 0.2..=10.0"));
        }
        if !self.end_scale.is_finite() || self.end_scale < 0.2 || self.end_scale > 10.0 {
            return Err(Error::invalid("ken_burns.end_scale", "phải nằm trong 0.2..=10.0"));
        }
        if self.duration.micros() <= 0 {
            return Err(Error::invalid("ken_burns.duration", "thời lượng phải > 0"));
        }
        Ok(())
    }

    /// Tiến độ kẹp trong `[0.0, 1.0]` (giữ trạng thái đầu/cuối nếu ngoài khoảng).
    fn eval_progress(&self, now: Time) -> f32 {
        let dt = now.micros() - self.start.micros();
        let dur = self.duration.micros().max(1);
        let raw = (dt as f64 / dur as f64).clamp(0.0, 1.0) as f32;
        self.easing.eval(raw)
    }
}

impl Filter for KenBurns {
    fn name(&self) -> &str {
        "ken_burns"
    }

    fn apply(&self, frame: &mut Frame, ctx: &Ctx) -> Result<()> {
        self.validate()?;
        let t = self.eval_progress(ctx.time);
        let scale = self.start_scale + (self.end_scale - self.start_scale) * t;
        let cx_norm = self.start_center.0 + (self.end_center.0 - self.start_center.0) * t;
        let cy_norm = self.start_center.1 + (self.end_center.1 - self.start_center.1) * t;

        let wi = frame.width();
        let hi = frame.height();
        let w = wi as f32;
        let h = hi as f32;
        let inv_scale = 1.0 / scale;

        let half_vw = (w * 0.5) * inv_scale;
        let half_vh = (h * 0.5) * inv_scale;
        let src_cx = if scale >= 1.0 {
            (cx_norm.clamp(0.0, 1.0) * w).clamp(half_vw, (w - half_vw).max(half_vw))
        } else {
            cx_norm * w
        };
        let src_cy = if scale >= 1.0 {
            (cy_norm.clamp(0.0, 1.0) * h).clamp(half_vh, (h - half_vh).max(half_vh))
        } else {
            cy_norm * h
        };

        let dst_hw = (w - 1.0) * 0.5;
        let dst_hh = (h - 1.0) * 0.5;
        let x_origin = src_cx - dst_hw * inv_scale;
        let x_map = build_x_map(wi as usize, wi as usize, x_origin, inv_scale);

        // Ghi thẳng ra khung mới rồi hoán đổi (không clone khung nguồn 8 MB thừa).
        let mut out = Frame::new(wi, hi)?;
        out.pts = frame.pts;
        let stride = frame.stride();
        let src_data = frame.data();
        let max_y = hi as usize - 1;

        out.data_mut()
            .par_chunks_exact_mut(stride)
            .enumerate()
            .for_each(|(y, drow)| {
                let sy = src_cy + (y as f32 - dst_hh) * inv_scale;
                let (y0, y1, fy) = axis_coord(sy, max_y);
                let row0 = &src_data[y0 * stride..(y0 + 1) * stride];
                let row1 = &src_data[y1 * stride..(y1 + 1) * stride];
                for (px, &(x0_b, x1_b, fx)) in drow.as_chunks_mut::<4>().0.iter_mut().zip(x_map.iter()) {
                    *px = sample_row_pair_swar(row0, row1, x0_b, x1_b, fx, fy).to_ne_bytes();
                }
            });

        *frame = out;
        Ok(())
    }
}

/// Rung khung hình (tác động mạnh cho cảnh hành động/đánh nhau trong truyện tranh).
/// Tự phóng nhẹ theo biên độ để không bao giờ lộ viền đen ở bốn cạnh.
#[derive(Clone, Copy, Debug)]
pub struct CameraShake {
    /// Biên độ rung tối đa theo pixel (ví dụ 8.0..=30.0).
    pub amplitude_px: f32,
    /// Tần số rung (Hz, ví dụ 12.0..=25.0).
    pub frequency_hz: f32,
    /// Góc lắc xoay tối đa theo độ (ví dụ 0.0..=3.0).
    pub rotation_deg: f32,
    pub start: Time,
    pub duration: Time,
    /// `true`: rung mạnh lúc đầu rồi tắt dần mượt (kiểu va chạm).
    pub decay: bool,
    pub seed: u64,
}

impl CameraShake {
    pub fn impact(start: Time, duration: Time, amplitude_px: f32) -> Result<Self> {
        let s = Self {
            amplitude_px,
            frequency_hz: 18.0,
            rotation_deg: 1.2,
            start,
            duration,
            decay: true,
            seed: 42,
        };
        s.validate()?;
        Ok(s)
    }

    pub fn validate(&self) -> Result<()> {
        if !self.amplitude_px.is_finite() || !(0.0..=400.0).contains(&self.amplitude_px) {
            return Err(Error::invalid("camera_shake.amplitude_px", "phải nằm trong 0.0..=400.0"));
        }
        if !self.frequency_hz.is_finite() || !(0.1..=120.0).contains(&self.frequency_hz) {
            return Err(Error::invalid("camera_shake.frequency_hz", "phải nằm trong 0.1..=120.0"));
        }
        if !self.rotation_deg.is_finite() || !(0.0..=45.0).contains(&self.rotation_deg) {
            return Err(Error::invalid("camera_shake.rotation_deg", "phải nằm trong 0.0..=45.0"));
        }
        if self.duration.micros() <= 0 {
            return Err(Error::invalid("camera_shake.duration", "thời lượng phải > 0"));
        }
        Ok(())
    }
}

impl Filter for CameraShake {
    fn name(&self) -> &str {
        "camera_shake"
    }

    fn apply(&self, frame: &mut Frame, ctx: &Ctx) -> Result<()> {
        self.validate()?;
        let Some(p) = progress_in_window(ctx.time, self.start, self.duration) else {
            return Ok(());
        };
        if self.amplitude_px <= 1e-3 && self.rotation_deg <= 1e-3 {
            return Ok(());
        }

        let env = if self.decay { (1.0 - p).powi(2) } else { 1.0 };
        let secs = (ctx.time.micros() - self.start.micros()) as f32 / 1_000_000.0;
        let phase_x = (self.seed % 997) as f32 * 0.13;
        let phase_y = ((self.seed / 7) % 991) as f32 * 0.17;
        let phase_r = ((self.seed / 13) % 983) as f32 * 0.21;

        let w_freq = TAU * self.frequency_hz;
        let dx = (0.65 * (w_freq * secs + phase_x).sin()
            + 0.35 * (w_freq * 1.73 * secs + phase_x * 2.1).cos())
            * self.amplitude_px
            * env;
        let dy = (0.65 * (w_freq * 1.17 * secs + phase_y).cos()
            + 0.35 * (w_freq * 2.11 * secs + phase_y * 1.7).sin())
            * self.amplitude_px
            * env;
        let angle = (w_freq * 0.85 * secs + phase_r).sin() * self.rotation_deg.to_radians() * env;

        let wi = frame.width();
        let hi = frame.height();
        let w = wi as f32;
        let h = hi as f32;
        let rot_margin = angle.abs().sin() * w.max(h) * 0.5;
        let margin = self.amplitude_px * env + rot_margin;
        let scale = 1.0 + (2.0 * margin / w.min(h).max(1.0));
        let inv_scale = 1.0 / scale;

        let cos_a = angle.cos() * inv_scale;
        let sin_a = angle.sin() * inv_scale;
        let cx = (w - 1.0) * 0.5;
        let cy = (h - 1.0) * 0.5;

        let mut out = Frame::new(wi, hi)?;
        out.pts = frame.pts;
        let stride = frame.stride();
        let src_data = frame.data();
        let max_x_i = (wi - 1) as i32;
        let max_y_i = (hi - 1) as i32;
        let max_x_fp = max_x_i << 16;
        let max_y_fp = max_y_i << 16;

        // Bước tiến cố định Q16 theo trục X: mỗi pixel chỉ cần 2 phép cộng nguyên
        let step_sx = (cos_a * 65536.0) as i32;
        let step_sy = (sin_a * 65536.0) as i32;

        out.data_mut()
            .par_chunks_exact_mut(stride)
            .enumerate()
            .for_each(|(y, drow)| {
                let ry = y as f32 - cy;
                let sx_start = cx - cx * cos_a - ry * sin_a + dx;
                let sy_start = cy - cx * sin_a + ry * cos_a + dy;
                let mut sx_fp = (sx_start * 65536.0) as i32;
                let mut sy_fp = (sy_start * 65536.0) as i32;

                for px in drow.as_chunks_mut::<4>().0.iter_mut() {
                    let (x0, x1, fx) = if sx_fp <= 0 {
                        (0usize, 0usize, 0u32)
                    } else if sx_fp >= max_x_fp {
                        let m = max_x_i as usize;
                        (m, m, 0u32)
                    } else {
                        let i0 = (sx_fp >> 16) as usize;
                        let frac = ((sx_fp + 128) >> 8) & 0xFF;
                        // Nếu +128 tràn lên 256 thì làm tròn sang pixel kế
                        let fx = if (sx_fp & 0xFFFF) >= 0xFF80 { 256u32 } else { frac as u32 };
                        (i0, i0 + 1, fx)
                    };

                    let (y0, y1, fy) = if sy_fp <= 0 {
                        (0usize, 0usize, 0u32)
                    } else if sy_fp >= max_y_fp {
                        let m = max_y_i as usize;
                        (m, m, 0u32)
                    } else {
                        let i0 = (sy_fp >> 16) as usize;
                        let frac = ((sy_fp + 128) >> 8) & 0xFF;
                        let fy = if (sy_fp & 0xFFFF) >= 0xFF80 { 256u32 } else { frac as u32 };
                        (i0, i0 + 1, fy)
                    };

                    let row0 = &src_data[y0 * stride..(y0 + 1) * stride];
                    let row1 = &src_data[y1 * stride..(y1 + 1) * stride];
                    *px = sample_row_pair_swar(row0, row1, x0 * 4, x1 * 4, fx, fy).to_ne_bytes();

                    sx_fp = sx_fp.wrapping_add(step_sx);
                    sy_fp = sy_fp.wrapping_add(step_sy);
                }
            });

        *frame = out;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use nz_core::{Rational, Rgba};

    fn checkerboard(w: u32, h: u32) -> Frame {
        let mut f = Frame::new(w, h).unwrap();
        for y in 0..h {
            for x in 0..w {
                let c = if ((x / 8) + (y / 8)).is_multiple_of(2) {
                    Rgba::WHITE
                } else {
                    Rgba::new(40, 80, 200, 255)
                };
                f.set_pixel(x, y, c);
            }
        }
        f
    }

    #[test]
    fn ken_burns_zooms_smoothly() {
        let base = checkerboard(64, 64);
        let mut mid = base.clone();
        let kb = KenBurns::zoom_in(Time::ZERO, Time::from_secs_f64(2.0), 1.5).unwrap();
        let ctx = Ctx {
            time: Time::from_secs_f64(1.0),
            frame_index: 30,
            fps: Rational::new(30, 1).unwrap(),
        };
        kb.apply(&mut mid, &ctx).unwrap();
        assert_ne!(mid, base);
    }

    #[test]
    fn camera_shake_only_acts_inside_window() {
        let base = checkerboard(64, 64);
        let shake = CameraShake::impact(Time::from_secs_f64(1.0), Time::from_secs_f64(0.5), 10.0).unwrap();

        let mut before = base.clone();
        shake
            .apply(
                &mut before,
                &Ctx { time: Time::from_secs_f64(0.5), frame_index: 15, fps: Rational::new(30, 1).unwrap() },
            )
            .unwrap();
        assert_eq!(before, base);

        let mut during = base.clone();
        shake
            .apply(
                &mut during,
                &Ctx { time: Time::from_secs_f64(1.1), frame_index: 33, fps: Rational::new(30, 1).unwrap() },
            )
            .unwrap();
        assert_ne!(during, base);
    }
}
