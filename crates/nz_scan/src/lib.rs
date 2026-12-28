//! `nz_scan` — Quét chữ Trung trên GPU (vùng cố định, dải chữ chồng, full-frame),
//! dựng mặt nạ nét chữ + nền sạch 1 lượt, và tích hợp WinRT OCR.

pub mod mask;
pub mod strips;
pub mod winrt_ocr;
pub mod zones;

use std::fs::File;
use std::io::BufWriter;
use std::path::Path;
use std::sync::Arc;

use nz_core::{Error, Frame, Result, Time};
use nz_gpu_d3d11::{GpuContext, GpuFormat, GpuImage, GpuOptions};
use nz_videoio_mf::{HardwareMode, MfVideoReader};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct OcrBox {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
    pub text: String,
    pub score: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct FrameDet {
    pub t: f64,
    pub boxes: Vec<OcrBox>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "lowercase")]
pub enum OcrEngineMode {
    #[default]
    Auto,
    WinRt,
    None,
}

impl OcrEngineMode {
    pub fn parse(s: &str) -> std::result::Result<Self, String> {
        match s.trim().to_ascii_lowercase().as_str() {
            "auto" => Ok(Self::Auto),
            "winrt" => Ok(Self::WinRt),
            "none" | "off" => Ok(Self::None),
            other => Err(format!("`--ocr` không hợp lệ `{other}` (chọn: auto | winrt | none)")),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OcrInfo {
    pub available: bool,
    pub languages: Vec<String>,
    pub zh_available: bool,
}

pub(crate) fn try_gpu_context(gpu_idx: Option<usize>) -> Option<Arc<GpuContext>> {
    GpuContext::new(GpuOptions {
        adapter: gpu_idx,
        debug_layer: false,
    })
    .ok()
    .map(Arc::new)
}

pub(crate) fn open_scan_reader(
    video: &Path,
    gpu: Option<Arc<GpuContext>>,
    allow_hevc: bool,
) -> Result<MfVideoReader> {
    let hw = if gpu.is_some() {
        HardwareMode::Auto
    } else {
        HardwareMode::Off
    };
    MfVideoReader::open_video_only_with_gpu(video, gpu, hw, allow_hevc)
}

/// Đọc khung hình tại `>= target_us` ở dạng `GpuImage` (nếu có GPU) hoặc `Frame` (CPU).
pub(crate) enum ScannedFrame {
    Gpu(GpuImage, Time),
    Cpu(Frame, Time),
}

pub(crate) fn read_next_at_or_after(
    reader: &mut MfVideoReader,
    target_us: i64,
    gpu: Option<&Arc<GpuContext>>,
) -> Result<Option<ScannedFrame>> {
    if gpu.is_some() && reader.is_hardware() {
        return Ok(reader
            .read_frame_gpu_at_or_after(target_us)?
            .map(|(img, pts)| ScannedFrame::Gpu(img, pts)));
    }
    if let Some(frame) = reader.read_frame_cpu_at_or_after(target_us)? {
        let pts = frame.pts;
        if let Some(ctx) = gpu {
            if let Ok(img) = ctx.upload(&frame) {
                return Ok(Some(ScannedFrame::Gpu(img, pts)));
            }
        }
        return Ok(Some(ScannedFrame::Cpu(frame, pts)));
    }
    Ok(None)
}

/// Bảo đảm `GpuImage` là `Rgba8` (hiện `read_frame_gpu_at_or_after` luôn trả `Rgba8`).
#[allow(dead_code)]
pub(crate) fn ensure_rgba_gpu(
    ctx: &GpuContext,
    src: &GpuImage,
) -> Result<Option<GpuImage>> {
    if src.format() == GpuFormat::Rgba8 {
        return Ok(None);
    }
    let dst = ctx
        .image(src.width(), src.height(), GpuFormat::Rgba8)
        .map_err(|e| e.into_core_error())?;
    nz_gpu_d3d11::nv12_to_rgba(ctx, src, &dst).map_err(|e| e.into_core_error())?;
    Ok(Some(dst))
}

/// Lấy màu trung vị vành đai ngoài 4px quanh `(x, y, w, h)` dạng `#rrggbb`.
pub fn sample_border_color_rgba(frame: &Frame, x: i32, y: i32, w: i32, h: i32) -> String {
    let fw = frame.width() as i32;
    let fh = frame.height() as i32;
    let ring = 4i32;
    let x0 = (x - ring).max(0);
    let y0 = (y - ring).max(0);
    let x1 = (x + w + ring).min(fw);
    let y1 = (y + h + ring).min(fh);
    let stride = frame.stride();
    let data = frame.data();

    let mut rs = Vec::new();
    let mut gs = Vec::new();
    let mut bs = Vec::new();
    for yy in y0..y1 {
        let row = &data[yy as usize * stride..];
        for xx in x0..x1 {
            if yy < y || yy >= y + h || xx < x || xx >= x + w {
                let off = xx as usize * 4;
                rs.push(row[off]);
                gs.push(row[off + 1]);
                bs.push(row[off + 2]);
            }
        }
    }
    if rs.is_empty() {
        return "#000000".to_string();
    }
    rs.sort_unstable();
    gs.sort_unstable();
    bs.sort_unstable();
    let mid = rs.len() / 2;
    format!("#{:02x}{:02x}{:02x}", rs[mid], gs[mid], bs[mid])
}

/// Lưu ảnh mặt nạ 8-bit grayscale (`L`).
pub fn save_gray_png(path: &Path, w: u32, h: u32, data: &[u8]) -> Result<()> {
    if let Some(p) = path.parent() {
        std::fs::create_dir_all(p)?;
    }
    let file = File::create(path)?;
    let wtr = BufWriter::new(file);
    let mut enc = png::Encoder::new(wtr, w, h);
    enc.set_color(png::ColorType::Grayscale);
    enc.set_depth(png::BitDepth::Eight);
    let mut writer = enc
        .write_header()
        .map_err(|e| Error::Encode(format!("PNG header(gray): {e}")))?;
    writer
        .write_image_data(data)
        .map_err(|e| Error::Encode(format!("PNG write(gray): {e}")))?;
    Ok(())
}

/// Lưu ảnh RGB 24-bit từ buffer RGB (`len == w * h * 3`).
pub fn save_rgb_png(path: &Path, w: u32, h: u32, rgb: &[u8]) -> Result<()> {
    if let Some(p) = path.parent() {
        std::fs::create_dir_all(p)?;
    }
    let file = File::create(path)?;
    let wtr = BufWriter::new(file);
    let mut enc = png::Encoder::new(wtr, w, h);
    enc.set_color(png::ColorType::Rgb);
    enc.set_depth(png::BitDepth::Eight);
    let mut writer = enc
        .write_header()
        .map_err(|e| Error::Encode(format!("PNG header(rgb): {e}")))?;
    writer
        .write_image_data(rgb)
        .map_err(|e| Error::Encode(format!("PNG write(rgb): {e}")))?;
    Ok(())
}

/// Lưu `Frame` RGBA8 ra file PNG RGB (dùng cho ảnh dải cắt đưa sang RapidOCR).
pub fn save_frame_png(path: &Path, frame: &Frame) -> Result<()> {
    if let Some(p) = path.parent() {
        std::fs::create_dir_all(p)?;
    }
    let bytes = nz_image::encode_png(frame)?;
    std::fs::write(path, bytes)?;
    Ok(())
}

/// Cắt một vùng hình chữ nhật `(x, y, w, h)` từ `Frame` RGBA8.
pub(crate) fn crop_frame(frame: &Frame, x: u32, y: u32, w: u32, h: u32) -> Result<Frame> {
    nz_image::CropRect {
        x,
        y,
        width: w,
        height: h,
    }
    .crop(frame)
}

/// Thu phóng song tuyến tính (bilinear) `Frame` RGBA8 (dùng cho đường dự phòng CPU).
pub(crate) fn resize_bilinear(frame: &Frame, dst_w: u32, dst_h: u32) -> Result<Frame> {
    let sw = frame.width();
    let sh = frame.height();
    if sw == dst_w && sh == dst_h {
        return Ok(frame.clone());
    }
    if sw == 0 || sh == 0 || dst_w == 0 || dst_h == 0 {
        return Err(Error::invalid("resize", "kích thước khung không hợp lệ"));
    }
    let mut out = Frame::new(dst_w, dst_h)?;
    out.pts = frame.pts;
    let src = frame.data();
    let dst = out.data_mut();
    let rx = sw as f32 / dst_w as f32;
    let ry = sh as f32 / dst_h as f32;
    for dy in 0..dst_h {
        let sy = ((dy as f32 + 0.5) * ry - 0.5).clamp(0.0, (sh - 1) as f32);
        let y0 = sy.floor() as u32;
        let y1 = (y0 + 1).min(sh - 1);
        let fy = sy - y0 as f32;
        for dx in 0..dst_w {
            let sx = ((dx as f32 + 0.5) * rx - 0.5).clamp(0.0, (sw - 1) as f32);
            let x0 = sx.floor() as u32;
            let x1 = (x0 + 1).min(sw - 1);
            let fx = sx - x0 as f32;
            let i00 = ((y0 * sw + x0) * 4) as usize;
            let i10 = ((y0 * sw + x1) * 4) as usize;
            let i01 = ((y1 * sw + x0) * 4) as usize;
            let i11 = ((y1 * sw + x1) * 4) as usize;
            let o = ((dy * dst_w + dx) * 4) as usize;
            for c in 0..4 {
                let top = src[i00 + c] as f32 * (1.0 - fx) + src[i10 + c] as f32 * fx;
                let bot = src[i01 + c] as f32 * (1.0 - fx) + src[i11 + c] as f32 * fx;
                dst[o + c] = (top * (1.0 - fy) + bot * fy).round().clamp(0.0, 255.0) as u8;
            }
        }
    }
    Ok(out)
}
