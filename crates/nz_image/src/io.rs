//! Đọc và ghi ảnh PNG/JPG. Định dạng khác trả `Error::Unsupported`.

use std::fs;
use std::io::Cursor;
use std::path::Path;

use nz_core::{Error, Frame, Result};

const PNG_MAGIC: &[u8; 8] = b"\x89PNG\r\n\x1a\n";
const JPEG_MAGIC: &[u8; 3] = &[0xFF, 0xD8, 0xFF];

/// Đọc file PNG hoặc JPG thành `Frame` (RGBA8).
pub fn load_image(path: impl AsRef<Path>) -> Result<Frame> {
    let bytes = fs::read(path.as_ref())?;
    decode_image(&bytes)
}

/// Giải mã PNG hoặc JPG từ bộ đệm byte theo magic bytes.
pub fn decode_image(bytes: &[u8]) -> Result<Frame> {
    if bytes.starts_with(PNG_MAGIC) {
        decode_png(bytes)
    } else if bytes.starts_with(JPEG_MAGIC) {
        decode_jpeg(bytes)
    } else {
        Err(Error::unsupported(
            "chỉ hỗ trợ ảnh PNG và JPG (magic bytes không khớp)",
        ))
    }
}

/// Giải mã PNG thành `Frame` RGBA8.
pub fn decode_png(bytes: &[u8]) -> Result<Frame> {
    if !bytes.starts_with(PNG_MAGIC) {
        return Err(Error::Decode("dữ liệu không phải PNG hợp lệ".into()));
    }
    let mut decoder = png::Decoder::new(Cursor::new(bytes));
    decoder.set_transformations(png::Transformations::EXPAND | png::Transformations::STRIP_16);

    let mut reader = decoder
        .read_info()
        .map_err(|e| Error::Decode(format!("lỗi đọc header PNG: {e}")))?;

    let buf_size = reader
        .output_buffer_size()
        .ok_or_else(|| Error::Decode("kích thước ảnh PNG vượt giới hạn bộ nhớ".into()))?;
    let mut raw = vec![0u8; buf_size];
    let info = reader
        .next_frame(&mut raw)
        .map_err(|e| Error::Decode(format!("lỗi giải mã PNG: {e}")))?;
    let slice = &raw[..info.buffer_size()];
    let w = info.width;
    let h = info.height;
    let pixels = (w as usize)
        .checked_mul(h as usize)
        .ok_or_else(|| Error::Decode("kích thước ảnh PNG tràn số".into()))?;

    let rgba = match info.color_type {
        png::ColorType::Rgba => slice.to_vec(),
        png::ColorType::Rgb => {
            let mut out = Vec::with_capacity(pixels * 4);
            for c in slice.as_chunks::<3>().0 {
                out.extend_from_slice(&[c[0], c[1], c[2], 255]);
            }
            out
        }
        png::ColorType::GrayscaleAlpha => {
            let mut out = Vec::with_capacity(pixels * 4);
            for c in slice.as_chunks::<2>().0 {
                out.extend_from_slice(&[c[0], c[0], c[0], c[1]]);
            }
            out
        }
        png::ColorType::Grayscale => {
            let mut out = Vec::with_capacity(pixels * 4);
            for &g in slice {
                out.extend_from_slice(&[g, g, g, 255]);
            }
            out
        }
        other => {
            return Err(Error::Decode(format!(
                "kiểu màu PNG không mong đợi sau EXPAND: {other:?}"
            )));
        }
    };

    Frame::from_rgba(w, h, rgba)
}

/// Giải mã JPEG thành `Frame` RGBA8 bằng `zune-jpeg` (SIMD).
pub fn decode_jpeg(bytes: &[u8]) -> Result<Frame> {
    if !bytes.starts_with(JPEG_MAGIC) {
        return Err(Error::Decode("dữ liệu không phải JPG hợp lệ".into()));
    }
    let options = zune_jpeg::zune_core::options::DecoderOptions::default()
        .jpeg_set_out_colorspace(zune_jpeg::zune_core::colorspace::ColorSpace::RGBA);
    let mut decoder = zune_jpeg::JpegDecoder::new_with_options(Cursor::new(bytes), options);
    decoder
        .decode_headers()
        .map_err(|e| Error::Decode(format!("lỗi đọc header JPG: {e}")))?;
    let (w, h) = decoder
        .dimensions()
        .ok_or_else(|| Error::Decode("không lấy được kích thước JPG".into()))?;
    let rgba = decoder
        .decode()
        .map_err(|e| Error::Decode(format!("lỗi giải mã JPG: {e}")))?;
    Frame::from_rgba(w as u32, h as u32, rgba)
}

/// Mã hóa `Frame` thành byte PNG (RGBA8).
pub fn encode_png(frame: &Frame) -> Result<Vec<u8>> {
    let mut out = Vec::new();
    {
        let mut encoder = png::Encoder::new(&mut out, frame.width(), frame.height());
        encoder.set_color(png::ColorType::Rgba);
        encoder.set_depth(png::BitDepth::Eight);
        let mut writer = encoder
            .write_header()
            .map_err(|e| Error::Encode(format!("lỗi ghi header PNG: {e}")))?;
        writer
            .write_image_data(frame.data())
            .map_err(|e| Error::Encode(format!("lỗi nén PNG: {e}")))?;
    }
    Ok(out)
}

/// Lưu `Frame` ra file PNG.
pub fn save_png(frame: &Frame, path: impl AsRef<Path>) -> Result<()> {
    let bytes = encode_png(frame)?;
    fs::write(path.as_ref(), bytes)?;
    Ok(())
}

/// Mã hóa `Frame` thành byte JPEG (quality 1..=100; alpha được trộn lên nền đen).
pub fn encode_jpeg(frame: &Frame, quality: u8) -> Result<Vec<u8>> {
    if !(1..=100).contains(&quality) {
        return Err(Error::invalid("jpeg.quality", "chất lượng phải nằm trong 1..=100"));
    }
    let w = u16::try_from(frame.width())
        .map_err(|_| Error::invalid("jpeg.width", "chiều rộng vượt giới hạn JPEG (65535)"))?;
    let h = u16::try_from(frame.height())
        .map_err(|_| Error::invalid("jpeg.height", "chiều cao vượt giới hạn JPEG (65535)"))?;

    let pixels = frame.width() as usize * frame.height() as usize;
    let mut rgb = Vec::with_capacity(pixels * 3);
    for px in frame.data().as_chunks::<4>().0 {
        let a = px[3] as u16;
        if a == 255 {
            rgb.extend_from_slice(&[px[0], px[1], px[2]]);
        } else {
            rgb.push(((px[0] as u16 * a + 127) / 255) as u8);
            rgb.push(((px[1] as u16 * a + 127) / 255) as u8);
            rgb.push(((px[2] as u16 * a + 127) / 255) as u8);
        }
    }

    let mut out = Vec::new();
    let encoder = jpeg_encoder::Encoder::new(&mut out, quality);
    encoder
        .encode(&rgb, w, h, jpeg_encoder::ColorType::Rgb)
        .map_err(|e| Error::Encode(format!("lỗi nén JPG: {e}")))?;
    Ok(out)
}

/// Lưu `Frame` ra file JPEG.
pub fn save_jpeg(frame: &Frame, path: impl AsRef<Path>, quality: u8) -> Result<()> {
    let bytes = encode_jpeg(frame, quality)?;
    fs::write(path.as_ref(), bytes)?;
    Ok(())
}

/// Lưu ảnh theo đuôi mở rộng (`.png`, `.jpg`, `.jpeg`, chất lượng JPG mặc định 90).
pub fn save_image(frame: &Frame, path: impl AsRef<Path>) -> Result<()> {
    let p = path.as_ref();
    let ext = p
        .extension()
        .and_then(|s| s.to_str())
        .map(|s| s.to_ascii_lowercase())
        .unwrap_or_default();
    match ext.as_str() {
        "png" => save_png(frame, p),
        "jpg" | "jpeg" => save_jpeg(frame, p, 90),
        other => Err(Error::unsupported(format!(
            "định dạng ảnh đầu ra `.{other}` chưa hỗ trợ (chỉ PNG, JPG)"
        ))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use nz_core::Rgba;

    #[test]
    fn png_roundtrip() {
        let mut f = Frame::filled(16, 12, Rgba::new(10, 120, 240, 200)).unwrap();
        f.set_pixel(3, 4, Rgba::new(255, 0, 128, 255));
        let bytes = encode_png(&f).unwrap();
        let decoded = decode_image(&bytes).unwrap();
        assert_eq!(decoded, f);
    }

    #[test]
    fn jpeg_roundtrip() {
        let f = Frame::filled(32, 24, Rgba::new(200, 100, 50, 255)).unwrap();
        let bytes = encode_jpeg(&f, 95).unwrap();
        let decoded = decode_image(&bytes).unwrap();
        assert_eq!(decoded.width(), 32);
        assert_eq!(decoded.height(), 24);
        let p = decoded.pixel(16, 12).unwrap();
        assert!((p.r as i32 - 200).abs() <= 4);
        assert!((p.g as i32 - 100).abs() <= 4);
        assert!((p.b as i32 - 50).abs() <= 4);
        assert_eq!(p.a, 255);
    }

    #[test]
    fn rejects_unsupported_format() {
        let err = decode_image(b"RIFF....WEBP").unwrap_err();
        assert!(matches!(err, Error::Unsupported(_)));
    }
}
