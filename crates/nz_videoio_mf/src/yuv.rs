//! Chuyển đổi NV12 <-> RGBA8 song song bằng `rayon`, hỗ trợ chuẩn màu BT.709 & BT.601
//! (dải giới hạn 16–235 và dải đầy đủ 0–255) để không bị bạc màu khi đọc/ghi video.

use nz_core::{Error, Frame, Result};
use rayon::prelude::*;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ColorMatrix {
    Bt709,
    Bt601,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum NominalRange {
    /// Dải chuẩn video (Y: 16..=235, UV: 16..=240).
    Limited,
    /// Dải đầy đủ (Y/UV: 0..=255 — hay gặp ở một số máy điện thoại).
    Full,
}

#[inline]
fn clamp_u8(v: f32) -> u8 {
    v.round().clamp(0.0, 255.0) as u8
}

#[inline]
fn yuv_to_rgb_pixel(y: u8, u: u8, v: u8, matrix: ColorMatrix, range: NominalRange) -> (u8, u8, u8) {
    match (matrix, range) {
        (ColorMatrix::Bt709, NominalRange::Limited) => nz_core::color::yuv709_to_rgb(y, u, v),
        (ColorMatrix::Bt601, NominalRange::Limited) => {
            let yf = 1.16438 * (y as f32 - 16.0);
            let uf = u as f32 - 128.0;
            let vf = v as f32 - 128.0;
            let r = yf + 1.59603 * vf;
            let g = yf - 0.39176 * uf - 0.81297 * vf;
            let b = yf + 2.01723 * uf;
            (clamp_u8(r), clamp_u8(g), clamp_u8(b))
        }
        (ColorMatrix::Bt709, NominalRange::Full) => {
            let yf = y as f32;
            let uf = u as f32 - 128.0;
            let vf = v as f32 - 128.0;
            let r = yf + 1.57480 * vf;
            let g = yf - 0.18732 * uf - 0.46812 * vf;
            let b = yf + 1.85560 * uf;
            (clamp_u8(r), clamp_u8(g), clamp_u8(b))
        }
        (ColorMatrix::Bt601, NominalRange::Full) => {
            let yf = y as f32;
            let uf = u as f32 - 128.0;
            let vf = v as f32 - 128.0;
            let r = yf + 1.40200 * vf;
            let g = yf - 0.34414 * uf - 0.71414 * vf;
            let b = yf + 1.77200 * uf;
            (clamp_u8(r), clamp_u8(g), clamp_u8(b))
        }
    }
}

/// Đổi bộ đệm NV12 (mặt phẳng Y + mặt phẳng UV xen kẽ 4:2:0) sang `Frame` RGBA8.
#[allow(clippy::too_many_arguments)]
pub fn nv12_to_rgba(
    y_plane: &[u8],
    uv_plane: &[u8],
    y_stride: usize,
    uv_stride: usize,
    width: u32,
    height: u32,
    matrix: ColorMatrix,
    range: NominalRange,
) -> Result<Frame> {
    let w = width as usize;
    let h = height as usize;
    if y_stride < w || uv_stride < w {
        return Err(Error::Decode(format!(
            "stride NV12 quá nhỏ: y_stride={y_stride}, uv_stride={uv_stride}, width={w}"
        )));
    }
    let need_y = y_stride * h;
    let need_uv = uv_stride * h.div_ceil(2);
    if y_plane.len() < need_y || uv_plane.len() < need_uv {
        return Err(Error::Decode(format!(
            "bộ đệm NV12 thiếu dữ liệu (Y={}/{need_y}, UV={}/{need_uv})",
            y_plane.len(),
            uv_plane.len()
        )));
    }

    let mut frame = Frame::new(width, height)?;
    let dst_stride = frame.stride();

    frame
        .data_mut()
        .par_chunks_exact_mut(dst_stride)
        .enumerate()
        .for_each(|(y, drow)| {
            let yrow = &y_plane[y * y_stride..y * y_stride + w];
            let uvrow = &uv_plane[(y / 2) * uv_stride..(y / 2) * uv_stride + w.next_multiple_of(2).min(uv_stride)];
            for (x, px) in drow.as_chunks_mut::<4>().0.iter_mut().enumerate() {
                let uv_idx = (x & !1).min(uvrow.len().saturating_sub(2));
                let (r, g, b) = yuv_to_rgb_pixel(yrow[x], uvrow[uv_idx], uvrow[uv_idx + 1], matrix, range);
                px[0] = r;
                px[1] = g;
                px[2] = b;
                px[3] = 255;
            }
        });

    Ok(frame)
}

/// Đổi `Frame` RGBA8 sang NV12 chuẩn **BT.709 limited range (16–235)** (chạy song song với `rayon`).
/// Yêu cầu `width` và `height` là số chẵn.
pub fn rgba_to_nv12_bt709(frame: &Frame) -> Result<Vec<u8>> {
    let w = frame.width() as usize;
    let h = frame.height() as usize;
    if !w.is_multiple_of(2) || !h.is_multiple_of(2) {
        return Err(Error::invalid(
            "video.size",
            format!("H.264 NV12 yêu cầu kích thước chẵn, nhận {w}x{h}"),
        ));
    }

    let y_size = w * h;
    let uv_size = w * (h / 2);
    let mut nv12 = vec![0u8; y_size + uv_size];
    let (y_plane, uv_plane) = nv12.split_at_mut(y_size);
    let src = frame.data();
    let src_stride = frame.stride();

    // Tính Y cho từng hàng song song
    y_plane
        .par_chunks_exact_mut(w)
        .enumerate()
        .for_each(|(y, yrow)| {
            let srow = &src[y * src_stride..(y + 1) * src_stride];
            for (dst_y, px) in yrow.iter_mut().zip(srow.as_chunks::<4>().0) {
                let (yv, _, _) = nz_core::color::rgb_to_yuv709(px[0], px[1], px[2]);
                *dst_y = yv;
            }
        });

    // Tính UV theo khối 2x2 (trung bình 4 điểm ảnh để tránh răng cưa màu)
    uv_plane
        .par_chunks_exact_mut(w)
        .enumerate()
        .for_each(|(cy, uvrow)| {
            let y0 = cy * 2;
            let row0 = &src[y0 * src_stride..(y0 + 1) * src_stride];
            let row1 = &src[(y0 + 1) * src_stride..(y0 + 2) * src_stride];
            for (cx, uv_pair) in uvrow.as_chunks_mut::<2>().0.iter_mut().enumerate() {
                let i0 = cx * 8;
                let i1 = i0 + 4;
                let r = ((row0[i0] as u16 + row0[i1] as u16 + row1[i0] as u16 + row1[i1] as u16 + 2) / 4) as u8;
                let g = ((row0[i0 + 1] as u16 + row0[i1 + 1] as u16 + row1[i0 + 1] as u16 + row1[i1 + 1] as u16 + 2) / 4) as u8;
                let b = ((row0[i0 + 2] as u16 + row0[i1 + 2] as u16 + row1[i0 + 2] as u16 + row1[i1 + 2] as u16 + 2) / 4) as u8;
                let (_, u, v) = nz_core::color::rgb_to_yuv709(r, g, b);
                uv_pair[0] = u;
                uv_pair[1] = v;
            }
        });

    Ok(nv12)
}

#[cfg(test)]
mod tests {
    use super::*;
    use nz_core::Rgba;

    #[test]
    fn nv12_bt709_roundtrip_preserves_colors() {
        let colors = [
            Rgba::new(220, 40, 40, 255),
            Rgba::new(40, 200, 80, 255),
            Rgba::new(30, 120, 240, 255),
            Rgba::new(255, 215, 0, 255),
        ];
        for c in colors {
            let f = Frame::filled(16, 16, c).unwrap();
            let nv12 = rgba_to_nv12_bt709(&f).unwrap();
            let (yp, uvp) = nv12.split_at(16 * 16);
            let back = nv12_to_rgba(yp, uvp, 16, 16, 16, 16, ColorMatrix::Bt709, NominalRange::Limited).unwrap();
            let p = back.pixel(8, 8).unwrap();
            assert!((p.r as i32 - c.r as i32).abs() <= 3, "{c:?} -> {p:?}");
            assert!((p.g as i32 - c.g as i32).abs() <= 3, "{c:?} -> {p:?}");
            assert!((p.b as i32 - c.b as i32).abs() <= 3, "{c:?} -> {p:?}");
        }
    }

    #[test]
    fn rejects_odd_dimensions() {
        let f = Frame::new(15, 16).unwrap();
        assert!(rgba_to_nv12_bt709(&f).is_err());
    }
}
