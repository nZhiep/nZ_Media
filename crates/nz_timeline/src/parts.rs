//! Affine sprite compositing. Interpolate premultiplied samples and store straight RGBA.
use nz_animation::skeleton::Joint;
use nz_core::Frame;
use nz_image::alpha_composite_over;

pub(super) fn stamp(dst: &mut Frame, src: &Frame, joint: Joint, pivot: [f64; 2]) {
    let (w, h) = (src.width() as i32, src.height() as i32);
    let (dw, dh) = (dst.width() as i32, dst.height() as i32);
    let [px, py] = pivot;
    if joint.angle == 0. && (joint.x - px).fract() == 0. && (joint.y - py).fract() == 0. {
        alpha_composite_over(dst, src, (joint.x - px) as i32, (joint.y - py) as i32);
        return;
    }
    let (s, c) = joint.angle.to_radians().sin_cos();
    let [cx, cy] = joint.map([w as f64 * 0.5 - px, h as f64 * 0.5 - py]);
    let rx = (w as f64 * c.abs() + h as f64 * s.abs()) * 0.5 + 1.;
    let ry = (h as f64 * c.abs() + w as f64 * s.abs()) * 0.5 + 1.;
    let x0 = ((cx - rx).floor() as i32).max(0);
    let x1 = ((cx + rx).ceil() as i32).min(dw);
    let y0 = ((cy - ry).floor() as i32).max(0);
    let y1 = ((cy + ry).ceil() as i32).min(dh);
    if x0 >= x1 || y0 >= y1 {
        return;
    }
    let img = src.data();
    let row = src.stride();
    let pitch = dst.stride();
    let data = dst.data_mut();
    for y in y0..y1 {
        let dy = y as f64 + 0.5 - joint.y;
        for x in x0..x1 {
            let dx = x as f64 + 0.5 - joint.x;
            let u = dx * c + dy * s + px - 0.5;
            let v = dy * c - dx * s + py - 0.5;
            if u <= -1. || u >= w as f64 || v <= -1. || v >= h as f64 {
                continue;
            }
            let (i, j) = (u.floor() as i32, v.floor() as i32);
            let (fx, fy) = ((u - i as f64) as f32, (v - j as f64) as f32);
            let mut a = 0f32;
            let mut rgb = [0f32; 3];
            for (xx, yy, k) in [
                (i, j, (1. - fx) * (1. - fy)),
                (i + 1, j, fx * (1. - fy)),
                (i, j + 1, (1. - fx) * fy),
                (i + 1, j + 1, fx * fy),
            ] {
                if k == 0. || xx < 0 || yy < 0 || xx >= w || yy >= h {
                    continue;
                }
                let off = yy as usize * row + xx as usize * 4;
                let weight = img[off + 3] as f32 * k;
                a += weight;
                for z in 0..3 {
                    rgb[z] += img[off + z] as f32 * weight;
                }
            }
            if a <= 0. {
                continue;
            }
            let off = y as usize * pitch + x as usize * 4;
            let back = data[off + 3] as f32 * (1. - a / 255.);
            let out = a + back;
            for z in 0..3 {
                data[off + z] = ((rgb[z] + data[off + z] as f32 * back) / out + 0.5) as u8;
            }
            data[off + 3] = (out + 0.5) as u8;
        }
    }
}
