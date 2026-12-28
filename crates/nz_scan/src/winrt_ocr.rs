//! WinRT OCR (`Windows.Media.Ocr`) tích hợp sẵn trên Windows 10/11 — 0 MB model thêm.

use crate::{OcrBox, OcrInfo};
use nz_core::{Error, Frame, Result};

fn is_cjk_char(ch: char) -> bool {
    let u = ch as u32;
    (0x4E00..=0x9FFF).contains(&u)
        || (0x3400..=0x4DBF).contains(&u)
        || (0xF900..=0xFAFF).contains(&u)
        || (0x3000..=0x303F).contains(&u)
        || (0xFF00..=0xFFEF).contains(&u)
}

/// Nối các từ trong một dòng OCR: không chèn khoảng trắng giữa hai ký tự CJK liền nhau.
pub(crate) fn join_line_words(words: &[String]) -> String {
    let mut out = String::new();
    for raw in words {
        let w = raw.trim();
        if w.is_empty() {
            continue;
        }
        if let (Some(prev_ch), Some(cur_ch)) = (out.chars().last(), w.chars().next()) {
            if !(is_cjk_char(prev_ch) && is_cjk_char(cur_ch)) {
                out.push(' ');
            }
        }
        out.push_str(w);
    }
    out
}

#[cfg(windows)]
mod imp {
    use super::*;
    use windows::Globalization::Language;
    use windows::Graphics::Imaging::{BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap};
    use windows::Media::Ocr::OcrEngine;
    use windows::Storage::Streams::DataWriter;
    use windows::Win32::System::Com::{CoInitializeEx, COINIT_MULTITHREADED};

    fn ensure_mta() {
        unsafe {
            let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        }
    }

    pub fn ocr_info() -> OcrInfo {
        ensure_mta();
        let Ok(langs) = OcrEngine::AvailableRecognizerLanguages() else {
            return OcrInfo {
                available: false,
                languages: Vec::new(),
                zh_available: false,
            };
        };
        let mut out = Vec::new();
        let mut zh = false;
        let n = langs.Size().unwrap_or(0);
        for i in 0..n {
            if let Ok(l) = langs.GetAt(i) {
                if let Ok(tag) = l.LanguageTag() {
                    let s = tag.to_string();
                    if s.to_ascii_lowercase().starts_with("zh") {
                        zh = true;
                    }
                    out.push(s);
                }
            }
        }
        OcrInfo {
            available: !out.is_empty(),
            languages: out,
            zh_available: zh,
        }
    }

    pub struct WinRtOcr {
        engine: OcrEngine,
    }

    impl WinRtOcr {
        pub fn new(lang_tag: Option<&str>) -> Result<Self> {
            ensure_mta();
            let try_lang = |tag: &str| -> Option<OcrEngine> {
                let l = Language::CreateLanguage(&tag.into()).ok()?;
                if OcrEngine::IsLanguageSupported(&l).ok()? {
                    OcrEngine::TryCreateFromLanguage(&l).ok()
                } else {
                    None
                }
            };

            if let Some(req) = lang_tag.filter(|s| !s.trim().is_empty()) {
                if let Some(engine) = try_lang(req.trim()) {
                    return Ok(Self { engine });
                }
            }
            for cand in ["zh-Hans-CN", "zh-Hans", "zh-Hant-TW", "zh-CN"] {
                if let Some(engine) = try_lang(cand) {
                    return Ok(Self { engine });
                }
            }
            // Thử bất kỳ gói tiếng Trung nào có sẵn trên máy
            let info = ocr_info();
            for tag in &info.languages {
                if tag.to_ascii_lowercase().starts_with("zh") {
                    if let Some(engine) = try_lang(tag) {
                        return Ok(Self { engine });
                    }
                }
            }
            Err(Error::unsupported(
                "WinRT OCR chưa có gói ngôn ngữ tiếng Trung (zh-Hans-CN)",
            ))
        }

        pub fn recognize_frame(&self, frame: &Frame) -> Result<Vec<OcrBox>> {
            let w = frame.width() as i32;
            let h = frame.height() as i32;
            if w <= 0 || h <= 0 {
                return Ok(Vec::new());
            }
            // Chuyển RGBA8 -> BGRA8 liền mạch
            let stride = frame.stride();
            let src = frame.data();
            let mut bgra = Vec::with_capacity((w as usize) * (h as usize) * 4);
            for y in 0..h as usize {
                let row = &src[y * stride..y * stride + (w as usize) * 4];
                for px in row.as_chunks::<4>().0 {
                    bgra.extend_from_slice(&[px[2], px[1], px[0], px[3]]);
                }
            }

            let writer = DataWriter::new()
                .map_err(|e| Error::Other(format!("WinRT DataWriter: {e}")))?;
            writer
                .WriteBytes(&bgra)
                .map_err(|e| Error::Other(format!("WinRT WriteBytes: {e}")))?;
            let buf = writer
                .DetachBuffer()
                .map_err(|e| Error::Other(format!("WinRT DetachBuffer: {e}")))?;
            let bmp = SoftwareBitmap::CreateCopyWithAlphaFromBuffer(
                &buf,
                BitmapPixelFormat::Bgra8,
                w,
                h,
                BitmapAlphaMode::Premultiplied,
            )
            .map_err(|e| Error::Other(format!("WinRT SoftwareBitmap: {e}")))?;

            let res = self
                .engine
                .RecognizeAsync(&bmp)
                .map_err(|e| Error::Other(format!("WinRT RecognizeAsync: {e}")))?
                .join()
                .map_err(|e| Error::Other(format!("WinRT RecognizeAsync join: {e}")))?;

            let lines = res
                .Lines()
                .map_err(|e| Error::Other(format!("WinRT Lines: {e}")))?;
            let n_lines = lines.Size().unwrap_or(0);
            let mut out = Vec::with_capacity(n_lines as usize);
            for li in 0..n_lines {
                let Ok(line) = lines.GetAt(li) else {
                    continue;
                };
                let Ok(words) = line.Words() else {
                    continue;
                };
                let nw = words.Size().unwrap_or(0);
                let mut texts = Vec::with_capacity(nw as usize);
                let mut x0 = f32::MAX;
                let mut y0 = f32::MAX;
                let mut x1 = f32::MIN;
                let mut y1 = f32::MIN;
                for wi in 0..nw {
                    let Ok(word) = words.GetAt(wi) else {
                        continue;
                    };
                    if let Ok(t) = word.Text() {
                        texts.push(t.to_string());
                    }
                    if let Ok(r) = word.BoundingRect() {
                        x0 = x0.min(r.X);
                        y0 = y0.min(r.Y);
                        x1 = x1.max(r.X + r.Width);
                        y1 = y1.max(r.Y + r.Height);
                    }
                }
                let joined = join_line_words(&texts);
                if joined.trim().is_empty() || x1 <= x0 || y1 <= y0 {
                    continue;
                }
                let bx = (x0.floor() as i32).max(0);
                let by = (y0.floor() as i32).max(0);
                let bw = ((x1.ceil() as i32) - bx).max(1);
                let bh = ((y1.ceil() as i32) - by).max(1);
                out.push(OcrBox {
                    x: bx,
                    y: by,
                    w: bw,
                    h: bh,
                    text: joined,
                    score: 0.92,
                });
            }
            Ok(out)
        }
    }
}

#[cfg(not(windows))]
mod imp {
    use super::*;

    pub fn ocr_info() -> OcrInfo {
        OcrInfo {
            available: false,
            languages: Vec::new(),
            zh_available: false,
        }
    }

    pub struct WinRtOcr;

    impl WinRtOcr {
        pub fn new(_lang_tag: Option<&str>) -> Result<Self> {
            Err(Error::unsupported("WinRT OCR chỉ hỗ trợ trên Windows"))
        }

        pub fn recognize_frame(&self, _frame: &Frame) -> Result<Vec<OcrBox>> {
            Err(Error::unsupported("WinRT OCR chỉ hỗ trợ trên Windows"))
        }
    }
}

pub use imp::{ocr_info, WinRtOcr};
