//! Bộ lọc phong cách: vignette, viền khung, bo góc (khử răng cưa), làm mờ Gaussian nhanh, và trộn alpha.

use nz_core::{Ctx, Error, Filter, Frame, Result, Rgba};
use rayon::prelude::*;

/// Trộn `src` đè lên `dst` tại `(dst_x, dst_y)` theo quy ước straight alpha (Porter-Duff source-over).
pub fn alpha_composite_over(dst: &mut Frame, src: &Frame, dst_x: i32, dst_y: i32) {
    let dw = dst.width() as i32;
    let dh = dst.height() as i32;
    let sw = src.width() as i32;
    let sh = src.height() as i32;

    let x0 = dst_x.max(0);
    let y0 = dst_y.max(0);
    let x1 = (dst_x + sw).min(dw);
    let y1 = (dst_y + sh).min(dh);
    if x0 >= x1 || y0 >= y1 {
        return;
    }

    let d_stride = dst.stride();
    let s_stride = src.stride();
    let s_data = src.data();
    let span = (x1 - x0) as usize;
    let sx0 = (x0 - dst_x) as usize;
    let dx0 = x0 as usize;

    dst.data_mut()[y0 as usize * d_stride..y1 as usize * d_stride]
        .par_chunks_exact_mut(d_stride)
        .enumerate()
        .for_each(|(i, drow)| {
            let sy = (y0 - dst_y) as usize + i;
            let srow = &s_data[sy * s_stride..(sy + 1) * s_stride];
            for k in 0..span {
                let si = (sx0 + k) * 4;
                let sa = srow[si + 3];
                if sa == 0 {
                    continue;
                }
                let di = (dx0 + k) * 4;
                if sa == 255 {
                    drow[di..di + 4].copy_from_slice(&srow[si..si + 4]);
                    continue;
                }
                let sa_f = sa as f32 / 255.0;
                let da_f = drow[di + 3] as f32 / 255.0;
                let out_a = sa_f + da_f * (1.0 - sa_f);
                if out_a <= 1e-6 {
                    drow[di..di + 4].copy_from_slice(&[0, 0, 0, 0]);
                    continue;
                }
                let inv_out = 1.0 / out_a;
                let d_weight = da_f * (1.0 - sa_f);
                for c in 0..3 {
                    let v = (srow[si + c] as f32 * sa_f + drow[di + c] as f32 * d_weight) * inv_out;
                    drow[di + c] = v.round().clamp(0.0, 255.0) as u8;
                }
                drow[di + 3] = (out_a * 255.0).round().clamp(0.0, 255.0) as u8;
            }
        });
}

/// Tối bốn góc (vignette) mượt theo bán kính elip.
#[derive(Clone, Copy, Debug)]
pub struct Vignette {
    /// Độ mạnh ở góc ngoài cùng (0.0..=1.0).
    pub strength: f32,
    /// Độ mềm chuyển tiếp (0.05..=1.0; lớn = lan vào tâm nhiều hơn).
    pub softness: f32,
    /// Màu phủ tối (mặc định đen).
    pub color: Rgba,
}

impl Vignette {
    pub fn new(strength: f32, softness: f32) -> Result<Self> {
        if !strength.is_finite() || !(0.0..=1.0).contains(&strength) {
            return Err(Error::invalid("vignette.strength", "phải nằm trong 0.0..=1.0"));
        }
        if !softness.is_finite() || !(0.05..=1.0).contains(&softness) {
            return Err(Error::invalid("vignette.softness", "phải nằm trong 0.05..=1.0"));
        }
        Ok(Self { strength, softness, color: Rgba::BLACK })
    }
}

impl Filter for Vignette {
    fn name(&self) -> &str {
        "vignette"
    }

    fn apply(&self, frame: &mut Frame, _ctx: &Ctx) -> Result<()> {
        if self.strength <= 1e-4 {
            return Ok(());
        }
        let w = frame.width() as f32;
        let h = frame.height() as f32;
        let cx = (w - 1.0) * 0.5;
        let cy = (h - 1.0) * 0.5;
        let inv_rx = 1.0 / (cx.max(1.0));
        let inv_ry = 1.0 / (cy.max(1.0));
        let inner = (1.0 - self.softness).clamp(0.0, 0.95);
        let inv_span = 1.0 / (std::f32::consts::SQRT_2 - inner).max(1e-4);
        let strength = self.strength;
        let (cr, cg, cb) = (self.color.r as f32, self.color.g as f32, self.color.b as f32);
        let stride = frame.stride();

        frame
            .data_mut()
            .par_chunks_exact_mut(stride)
            .enumerate()
            .for_each(|(y, row)| {
                let ny = (y as f32 - cy) * inv_ry;
                let ny2 = ny * ny;
                for (x, px) in row.as_chunks_mut::<4>().0.iter_mut().enumerate() {
                    let nx = (x as f32 - cx) * inv_rx;
                    let d = (nx * nx + ny2).sqrt();
                    if d <= inner {
                        continue;
                    }
                    let u = ((d - inner) * inv_span).clamp(0.0, 1.0);
                    // smoothstep
                    let k = u * u * (3.0 - 2.0 * u) * strength;
                    let keep = 1.0 - k;
                    px[0] = (px[0] as f32 * keep + cr * k).round().clamp(0.0, 255.0) as u8;
                    px[1] = (px[1] as f32 * keep + cg * k).round().clamp(0.0, 255.0) as u8;
                    px[2] = (px[2] as f32 * keep + cb * k).round().clamp(0.0, 255.0) as u8;
                }
            });
        Ok(())
    }
}

/// Khoảng cách có dấu (SDF) tới hình chữ nhật bo góc (âm = bên trong, dương = bên ngoài).
#[inline]
fn rounded_rect_sdf(px: f32, py: f32, half_w: f32, half_h: f32, r: f32) -> f32 {
    let qx = px.abs() - (half_w - r);
    let qy = py.abs() - (half_h - r);
    let out_dist = (qx.max(0.0).powi(2) + qy.max(0.0).powi(2)).sqrt();
    let in_dist = qx.max(qy).min(0.0);
    out_dist + in_dist - r
}

/// Bo tròn 4 góc bằng SDF có khử răng cưa mượt (nhân vào kênh alpha).
#[derive(Clone, Copy, Debug)]
pub struct RoundedCorners {
    pub radius_px: f32,
}

impl RoundedCorners {
    pub fn new(radius_px: f32) -> Result<Self> {
        if !radius_px.is_finite() || radius_px < 0.0 {
            return Err(Error::invalid("rounded_corners.radius_px", "bán kính phải >= 0"));
        }
        Ok(Self { radius_px })
    }
}

impl Filter for RoundedCorners {
    fn name(&self) -> &str {
        "rounded_corners"
    }

    fn apply(&self, frame: &mut Frame, _ctx: &Ctx) -> Result<()> {
        if self.radius_px <= 0.5 {
            return Ok(());
        }
        let w = frame.width() as f32;
        let h = frame.height() as f32;
        let r = self.radius_px.min(w * 0.5).min(h * 0.5);
        let half_w = w * 0.5;
        let half_h = h * 0.5;
        let stride = frame.stride();

        frame
            .data_mut()
            .par_chunks_exact_mut(stride)
            .enumerate()
            .for_each(|(y, row)| {
                let fy = y as f32 + 0.5;
                // Chỉ hàng gần góc trên/dưới mới cần tính SDF
                if fy > r + 2.0 && fy < h - r - 2.0 {
                    return;
                }
                let py = fy - half_h;
                for (x, px) in row.as_chunks_mut::<4>().0.iter_mut().enumerate() {
                    let fx = x as f32 + 0.5;
                    if fx > r + 2.0 && fx < w - r - 2.0 {
                        continue;
                    }
                    let d = rounded_rect_sdf(fx - half_w, py, half_w, half_h, r);
                    if d >= 0.5 {
                        px[3] = 0;
                    } else if d > -0.5 {
                        let cov = (0.5 - d).clamp(0.0, 1.0);
                        px[3] = (px[3] as f32 * cov).round() as u8;
                    }
                }
            });
        Ok(())
    }
}

/// Vẽ viền khung (hỗ trợ bo góc ngoài & góc trong, khử răng cưa).
#[derive(Clone, Copy, Debug)]
pub struct BorderFrame {
    pub thickness_px: f32,
    pub color: Rgba,
    pub radius_px: f32,
}

impl BorderFrame {
    pub fn new(thickness_px: f32, color: Rgba, radius_px: f32) -> Result<Self> {
        if !thickness_px.is_finite() || thickness_px < 0.0 {
            return Err(Error::invalid("border.thickness_px", "độ dày viền phải >= 0"));
        }
        if !radius_px.is_finite() || radius_px < 0.0 {
            return Err(Error::invalid("border.radius_px", "bán kính góc phải >= 0"));
        }
        Ok(Self { thickness_px, color, radius_px })
    }
}

impl Filter for BorderFrame {
    fn name(&self) -> &str {
        "border_frame"
    }

    fn apply(&self, frame: &mut Frame, _ctx: &Ctx) -> Result<()> {
        if self.thickness_px <= 0.0 || self.color.a == 0 {
            return Ok(());
        }
        let w = frame.width() as f32;
        let h = frame.height() as f32;
        let half_w = w * 0.5;
        let half_h = h * 0.5;
        let t = self.thickness_px.min(half_w).min(half_h);
        let r_out = self.radius_px.min(half_w).min(half_h);
        let r_in = (r_out - t).max(0.0);
        let in_hw = (half_w - t).max(0.0);
        let in_hh = (half_h - t).max(0.0);
        let ba = self.color.a as f32 / 255.0;
        let (br, bg, bb) = (self.color.r as f32, self.color.g as f32, self.color.b as f32);
        let stride = frame.stride();

        frame
            .data_mut()
            .par_chunks_exact_mut(stride)
            .enumerate()
            .for_each(|(y, row)| {
                let fy = y as f32 + 0.5;
                let py = fy - half_h;
                let in_mid_y = fy > t + r_out + 2.0 && fy < h - t - r_out - 2.0;

                for (x, px) in row.as_chunks_mut::<4>().0.iter_mut().enumerate() {
                    let fx = x as f32 + 0.5;
                    if in_mid_y && fx > t + 2.0 && fx < w - t - 2.0 {
                        continue;
                    }
                    let d_out = rounded_rect_sdf(fx - half_w, py, half_w, half_h, r_out);
                    if d_out >= 0.5 {
                        continue;
                    }
                    let d_in = rounded_rect_sdf(fx - half_w, py, in_hw, in_hh, r_in);
                    if d_in <= -0.5 {
                        continue;
                    }
                    let cov_out = (0.5 - d_out).clamp(0.0, 1.0);
                    let cov_in = (d_in + 0.5).clamp(0.0, 1.0);
                    let sa = cov_out.min(cov_in) * ba;
                    if sa <= 1e-4 {
                        continue;
                    }
                    let da = px[3] as f32 / 255.0;
                    let out_a = sa + da * (1.0 - sa);
                    if out_a <= 1e-6 {
                        continue;
                    }
                    let dw = da * (1.0 - sa);
                    let inv = 1.0 / out_a;
                    px[0] = ((br * sa + px[0] as f32 * dw) * inv).round().clamp(0.0, 255.0) as u8;
                    px[1] = ((bg * sa + px[1] as f32 * dw) * inv).round().clamp(0.0, 255.0) as u8;
                    px[2] = ((bb * sa + px[2] as f32 * dw) * inv).round().clamp(0.0, 255.0) as u8;
                    px[3] = (out_a * 255.0).round().clamp(0.0, 255.0) as u8;
                }
            });
        Ok(())
    }
}

/// Làm mờ xấp xỉ Gaussian bằng 3 lượt Box Blur cửa sổ trượt O(1)/pixel — rất nhanh kể cả bán kính lớn.
#[derive(Clone, Copy, Debug)]
pub struct GaussianBlur {
    pub radius_px: f32,
}

impl GaussianBlur {
    pub fn new(radius_px: f32) -> Result<Self> {
        if !radius_px.is_finite() || !(0.0..=250.0).contains(&radius_px) {
            return Err(Error::invalid("blur.radius_px", "bán kính phải nằm trong 0.0..=250.0"));
        }
        Ok(Self { radius_px })
    }
}

fn box_blur_radii(sigma: f32) -> [usize; 3] {
    // Công thức Peter Kovesi xấp xỉ Gaussian bằng 3 box blur
    let w_ideal = ((12.0 * sigma * sigma / 3.0) + 1.0).sqrt();
    let mut wl = w_ideal.floor() as usize;
    if wl.is_multiple_of(2) {
        wl = wl.saturating_sub(1);
    }
    let wl = wl.max(1);
    let wu = wl + 2;
    let m_ideal =
        (12.0 * sigma * sigma - 3.0 * (wl * wl) as f32 - 12.0 * wl as f32 - 9.0) / (-4.0 * wl as f32 - 4.0);
    let m = (m_ideal.round() as isize).clamp(0, 3) as usize;
    let mut out = [0usize; 3];
    for (i, slot) in out.iter_mut().enumerate() {
        let w = if i < m { wl } else { wu };
        *slot = (w - 1) / 2;
    }
    out
}

fn box_blur_h(src: &[u8], dst: &mut [u8], w: usize, _h: usize, r: usize) {
    if r == 0 {
        dst.copy_from_slice(src);
        return;
    }
    let stride = w * 4;
    let inv = 1.0 / (2 * r + 1) as f32;
    let max_x = w - 1;

    dst.par_chunks_exact_mut(stride)
        .enumerate()
        .for_each(|(y, drow)| {
            let srow = &src[y * stride..(y + 1) * stride];
            let mut acc = [0i32; 4];
            for dx in -(r as isize)..=(r as isize) {
                let sx = dx.clamp(0, max_x as isize) as usize * 4;
                acc[0] += srow[sx] as i32;
                acc[1] += srow[sx + 1] as i32;
                acc[2] += srow[sx + 2] as i32;
                acc[3] += srow[sx + 3] as i32;
            }
            for x in 0..w {
                let di = x * 4;
                drow[di] = (acc[0] as f32 * inv).round() as u8;
                drow[di + 1] = (acc[1] as f32 * inv).round() as u8;
                drow[di + 2] = (acc[2] as f32 * inv).round() as u8;
                drow[di + 3] = (acc[3] as f32 * inv).round() as u8;

                let old_x = (x as isize - r as isize).clamp(0, max_x as isize) as usize * 4;
                let new_x = (x as isize + r as isize + 1).clamp(0, max_x as isize) as usize * 4;
                acc[0] += srow[new_x] as i32 - srow[old_x] as i32;
                acc[1] += srow[new_x + 1] as i32 - srow[old_x + 1] as i32;
                acc[2] += srow[new_x + 2] as i32 - srow[old_x + 2] as i32;
                acc[3] += srow[new_x + 3] as i32 - srow[old_x + 3] as i32;
            }
        });
}

fn box_blur_v(src: &[u8], dst: &mut [u8], w: usize, h: usize, r: usize) {
    if r == 0 {
        dst.copy_from_slice(src);
        return;
    }
    let stride = w * 4;
    let inv = 1.0 / (2 * r + 1) as f32;
    let max_y = h - 1;

    // Xử lý song song theo dải cột (mỗi dải 32 pixel rộng để thân thiện bộ nhớ đệm L1)
    let tile_w = 32usize;
    let num_tiles = w.div_ceil(tile_w);

    // Chuyển vị sang cột hoặc ghi trực tiếp theo hàng bằng cách chia theo hàng không an toàn với sliding window;
    // ta tích lũy từng cột trên 1 buffer phụ song song theo tile rồi chép hoặc xử lý từng lát dọc.
    let tiles: Vec<(usize, usize, Vec<u8>)> = (0..num_tiles)
        .into_par_iter()
        .map(|t| {
            let x0 = t * tile_w;
            let x1 = (x0 + tile_w).min(w);
            let tw = x1 - x0;
            let mut local = vec![0u8; tw * h * 4];
            let mut acc = vec![[0i32; 4]; tw];

            for dy in -(r as isize)..=(r as isize) {
                let sy = dy.clamp(0, max_y as isize) as usize;
                let srow = &src[sy * stride + x0 * 4..sy * stride + x1 * 4];
                for (a, s) in acc.iter_mut().zip(srow.as_chunks::<4>().0) {
                    a[0] += s[0] as i32;
                    a[1] += s[1] as i32;
                    a[2] += s[2] as i32;
                    a[3] += s[3] as i32;
                }
            }

            for y in 0..h {
                let lrow = &mut local[y * tw * 4..(y + 1) * tw * 4];
                for (o, a) in lrow.as_chunks_mut::<4>().0.iter_mut().zip(acc.iter()) {
                    o[0] = (a[0] as f32 * inv).round() as u8;
                    o[1] = (a[1] as f32 * inv).round() as u8;
                    o[2] = (a[2] as f32 * inv).round() as u8;
                    o[3] = (a[3] as f32 * inv).round() as u8;
                }
                let old_y = (y as isize - r as isize).clamp(0, max_y as isize) as usize;
                let new_y = (y as isize + r as isize + 1).clamp(0, max_y as isize) as usize;
                let orow = &src[old_y * stride + x0 * 4..old_y * stride + x1 * 4];
                let nrow = &src[new_y * stride + x0 * 4..new_y * stride + x1 * 4];
                for ((a, n), o) in acc
                    .iter_mut()
                    .zip(nrow.as_chunks::<4>().0)
                    .zip(orow.as_chunks::<4>().0)
                {
                    a[0] += n[0] as i32 - o[0] as i32;
                    a[1] += n[1] as i32 - o[1] as i32;
                    a[2] += n[2] as i32 - o[2] as i32;
                    a[3] += n[3] as i32 - o[3] as i32;
                }
            }
            (x0, tw, local)
        })
        .collect();

    dst.par_chunks_exact_mut(stride)
        .enumerate()
        .for_each(|(y, drow)| {
            for (x0, tw, local) in &tiles {
                let s = y * tw * 4;
                drow[x0 * 4..(x0 + tw) * 4].copy_from_slice(&local[s..s + tw * 4]);
            }
        });
}

impl Filter for GaussianBlur {
    fn name(&self) -> &str {
        "gaussian_blur"
    }

    fn apply(&self, frame: &mut Frame, _ctx: &Ctx) -> Result<()> {
        if self.radius_px <= 0.1 {
            return Ok(());
        }
        let w = frame.width() as usize;
        let h = frame.height() as usize;
        let radii = box_blur_radii(self.radius_px);
        let mut scratch = vec![0u8; frame.data().len()];
        let data = frame.data_mut();
        for r in radii {
            if r == 0 {
                continue;
            }
            box_blur_h(data, &mut scratch, w, h, r);
            box_blur_v(&scratch, data, w, h, r);
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use nz_core::{Rational, Time};

    fn ctx() -> Ctx {
        Ctx {
            time: Time::ZERO,
            frame_index: 0,
            fps: Rational::new(30, 1).unwrap(),
        }
    }

    #[test]
    fn rounded_corners_clears_corner_and_keeps_center() {
        let mut f = Frame::filled(64, 64, Rgba::WHITE).unwrap();
        RoundedCorners::new(16.0).unwrap().apply(&mut f, &ctx()).unwrap();
        assert_eq!(f.pixel(0, 0).unwrap().a, 0);
        assert_eq!(f.pixel(32, 32).unwrap().a, 255);
    }

    #[test]
    fn border_draws_edge_only() {
        let mut f = Frame::filled(64, 64, Rgba::BLACK).unwrap();
        BorderFrame::new(4.0, Rgba::WHITE, 0.0)
            .unwrap()
            .apply(&mut f, &ctx())
            .unwrap();
        assert_eq!(f.pixel(1, 1), Some(Rgba::WHITE));
        assert_eq!(f.pixel(32, 32), Some(Rgba::BLACK));
    }

    #[test]
    fn vignette_darkens_corner_more_than_center() {
        let mut f = Frame::filled(64, 64, Rgba::WHITE).unwrap();
        Vignette::new(0.8, 0.6).unwrap().apply(&mut f, &ctx()).unwrap();
        assert!(f.pixel(0, 0).unwrap().r < f.pixel(32, 32).unwrap().r);
    }

    #[test]
    fn blur_preserves_uniform_frame() {
        let c = Rgba::new(100, 150, 200, 255);
        let mut f = Frame::filled(48, 48, c).unwrap();
        GaussianBlur::new(5.0).unwrap().apply(&mut f, &ctx()).unwrap();
        let p = f.pixel(24, 24).unwrap();
        assert!((p.r as i32 - c.r as i32).abs() <= 1);
        assert!((p.g as i32 - c.g as i32).abs() <= 1);
        assert!((p.b as i32 - c.b as i32).abs() <= 1);
    }
}
