//! Hàm gia tốc (easing) và lấy mẫu nội suy song tuyến (bilinear) bằng số nguyên cố định (SWAR 8-bit)
//! — không gọi `f32::round()`/`f32::floor()` trong vòng lặp pixel, sai lệch ≤ 1/255 so với f32 chuẩn.

use nz_core::{Frame, Time};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Easing {
    Linear,
    EaseIn,
    EaseOut,
    #[default]
    EaseInOut,
    SmoothStep,
}

impl Easing {
    #[inline]
    pub fn eval(self, t: f32) -> f32 {
        let t = t.clamp(0.0, 1.0);
        match self {
            Easing::Linear => t,
            Easing::EaseIn => t * t * t,
            Easing::EaseOut => {
                let u = 1.0 - t;
                1.0 - u * u * u
            }
            Easing::EaseInOut => {
                if t < 0.5 {
                    4.0 * t * t * t
                } else {
                    1.0 - (-2.0 * t + 2.0).powi(3) * 0.5
                }
            }
            Easing::SmoothStep => t * t * (3.0 - 2.0 * t),
        }
    }
}

/// Tính tiến độ chuẩn hóa `0.0..=1.0` của `now` trong khoảng `[start, start + duration)`.
/// Trả về `None` nếu `duration <= 0` hoặc `now` nằm ngoài khoảng hoạt động.
#[inline]
pub fn progress_in_window(now: Time, start: Time, duration: Time) -> Option<f32> {
    let dur = duration.micros();
    if dur <= 0 {
        return None;
    }
    let dt = now.micros() - start.micros();
    if dt < 0 || dt > dur {
        return None;
    }
    Some((dt as f64 / dur as f64).clamp(0.0, 1.0) as f32)
}

/// Nội suy tuyến tính 2 pixel RGBA8 đóng gói trong `u32` với hệ số nguyên `w` trong `0..=256`.
/// Không bao giờ tràn kênh: tối đa `255 * 256 + 128 = 65408 <= 65535 (0xFFFF)`.
#[inline(always)]
pub(crate) fn lerp_rgba_u32(p0: u32, p1: u32, w: u32) -> u32 {
    let iw = 256 - w;
    let rb0 = p0 & 0x00FF_00FF;
    let rb1 = p1 & 0x00FF_00FF;
    let ga0 = (p0 >> 8) & 0x00FF_00FF;
    let ga1 = (p1 >> 8) & 0x00FF_00FF;
    let rb = ((rb0 * iw + rb1 * w + 0x0080_0080) >> 8) & 0x00FF_00FF;
    let ga = ((ga0 * iw + ga1 * w + 0x0080_0080) >> 8) & 0x00FF_00FF;
    rb | (ga << 8)
}

#[inline(always)]
pub(crate) fn load_px(row: &[u8], byte_off: usize) -> u32 {
    u32::from_ne_bytes([row[byte_off], row[byte_off + 1], row[byte_off + 2], row[byte_off + 3]])
}

/// Nội suy song tuyến 4 điểm ảnh từ cặp hàng `(row0, row1)` bằng SWAR số nguyên 8-bit (`fx, fy ∈ 0..=256`).
#[inline(always)]
pub(crate) fn sample_row_pair_swar(
    row0: &[u8],
    row1: &[u8],
    x0_b: usize,
    x1_b: usize,
    fx: u32,
    fy: u32,
) -> u32 {
    let top = lerp_rgba_u32(load_px(row0, x0_b), load_px(row0, x1_b), fx);
    let bot = lerp_rgba_u32(load_px(row1, x0_b), load_px(row1, x1_b), fx);
    lerp_rgba_u32(top, bot, fy)
}

/// Tính trước bảng ánh xạ trục X `(x0_byte, x1_byte, fx_256)` một lần mỗi khung cho biến đổi thu phóng thẳng trục.
pub(crate) fn build_x_map(dst_w: usize, src_w: usize, origin: f32, step: f32) -> Vec<(usize, usize, u32)> {
    let max_i = src_w.saturating_sub(1);
    let max_f = max_i as f32;
    let mut out = Vec::with_capacity(dst_w);
    for x in 0..dst_w {
        let sx = origin + x as f32 * step;
        if sx <= 0.0 {
            out.push((0, 0, 0));
        } else if sx >= max_f {
            let b = max_i * 4;
            out.push((b, b, 0));
        } else {
            let x0 = sx as usize;
            let x1 = (x0 + 1).min(max_i);
            let fx = ((sx - x0 as f32) * 256.0 + 0.5) as u32;
            out.push((x0 * 4, x1 * 4, fx.min(256)));
        }
    }
    out
}

/// Quy đổi một tọa độ hàng `sy` sang `(y0, y1, fy_256)` kẹp biên.
#[inline(always)]
pub(crate) fn axis_coord(s: f32, max_i: usize) -> (usize, usize, u32) {
    let max_f = max_i as f32;
    if s <= 0.0 {
        (0, 0, 0)
    } else if s >= max_f {
        (max_i, max_i, 0)
    } else {
        let i0 = s as usize;
        let i1 = (i0 + 1).min(max_i);
        let f = ((s - i0 as f32) * 256.0 + 0.5) as u32;
        (i0, i1, f.min(256))
    }
}

/// Lấy mẫu điểm ảnh tại tọa độ thực `(x, y)` bằng nội suy song tuyến số nguyên cố định, kẹp biên chống viền đen.
#[inline]
pub fn sample_bilinear(src: &Frame, x: f32, y: f32) -> [u8; 4] {
    let max_x = src.width() as usize - 1;
    let max_y = src.height() as usize - 1;
    let (x0, x1, fx) = axis_coord(x, max_x);
    let (y0, y1, fy) = axis_coord(y, max_y);
    let data = src.data();
    let stride = src.stride();
    let row0 = &data[y0 * stride..(y0 + 1) * stride];
    let row1 = &data[y1 * stride..(y1 + 1) * stride];
    sample_row_pair_swar(row0, row1, x0 * 4, x1 * 4, fx, fy).to_ne_bytes()
}

/// Bộ sinh số giả ngẫu nhiên nhẹ (splitmix64), hoàn toàn tất định theo seed + frame.
#[inline]
pub fn hash_f32(seed: u64) -> f32 {
    let mut z = seed.wrapping_add(0x9E37_79B9_7F4A_7C15);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^= z >> 31;
    ((z >> 40) as f32) / ((1u32 << 24) as f32)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn swar_bilinear_matches_exact_f32_within_1_lsb() {
        let mut src = Frame::new(8, 8).unwrap();
        for y in 0..8u32 {
            for x in 0..8u32 {
                src.set_pixel(
                    x,
                    y,
                    nz_core::Rgba::new((x * 35) as u8, (y * 31) as u8, ((x + y) * 17) as u8, 255),
                );
            }
        }
        for iy in 0..25 {
            let y = iy as f32 * 0.29;
            for ix in 0..25 {
                let x = ix as f32 * 0.29;
                let got = sample_bilinear(&src, x, y);
                // Tham chiếu f32 chuẩn
                let cx = x.clamp(0.0, 7.0);
                let cy = y.clamp(0.0, 7.0);
                let x0 = cx.floor() as u32;
                let y0 = cy.floor() as u32;
                let x1 = (x0 + 1).min(7);
                let y1 = (y0 + 1).min(7);
                let fx = cx - x0 as f32;
                let fy = cy - y0 as f32;
                let p00 = src.pixel(x0, y0).unwrap();
                let p10 = src.pixel(x1, y0).unwrap();
                let p01 = src.pixel(x0, y1).unwrap();
                let p11 = src.pixel(x1, y1).unwrap();
                let lerp = |a: u8, b: u8, c: u8, d: u8| {
                    let top = a as f32 * (1.0 - fx) + b as f32 * fx;
                    let bot = c as f32 * (1.0 - fx) + d as f32 * fx;
                    (top * (1.0 - fy) + bot * fy).round() as i32
                };
                let exp = [
                    lerp(p00.r, p10.r, p01.r, p11.r),
                    lerp(p00.g, p10.g, p01.g, p11.g),
                    lerp(p00.b, p10.b, p01.b, p11.b),
                    lerp(p00.a, p10.a, p01.a, p11.a),
                ];
                for c in 0..4 {
                    assert!(
                        (got[c] as i32 - exp[c]).abs() <= 1,
                        "tại ({x},{y}) kênh {c}: got={} exp={}",
                        got[c],
                        exp[c]
                    );
                }
            }
        }
    }
}
