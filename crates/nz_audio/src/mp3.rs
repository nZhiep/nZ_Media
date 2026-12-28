//! Giải mã MP3 bằng `symphonia` (thuần Rust, biên dịch tĩnh) và `read_audio` tự chọn theo đuôi file.
//! Chỉ đọc MP3; ghi MP3 chưa hỗ trợ (xuất WAV).

use crate::resample::resample_stereo;
use crate::wav::read_wav;
use nz_core::{AudioBuffer, Error, Result, SAMPLE_RATE};
use std::fs::File;
use std::path::Path;
use symphonia::core::codecs::audio::AudioDecoderOptions;
use symphonia::core::errors::Error as SymError;
use symphonia::core::formats::probe::Hint;
use symphonia::core::formats::{FormatOptions, TrackType};
use symphonia::core::io::MediaSourceStream;
use symphonia::core::meta::MetadataOptions;

fn dec_err(e: SymError) -> Error {
    Error::Decode(format!("MP3: {e}"))
}

pub fn read_mp3(path: impl AsRef<Path>) -> Result<AudioBuffer> {
    let file = File::open(path.as_ref())?;
    let mss = MediaSourceStream::new(Box::new(file), Default::default());
    let mut hint = Hint::new();
    hint.with_extension("mp3");

    let mut format = symphonia::default::get_probe()
        .probe(&hint, mss, FormatOptions::default(), MetadataOptions::default())
        .map_err(dec_err)?;

    let track = format
        .default_track(TrackType::Audio)
        .ok_or_else(|| Error::Decode("MP3: không có luồng âm thanh".into()))?;
    let track_id = track.id;
    // Biết trước số khung thì cấp phát một lần (tránh Vec tăng gấp đôi làm đỉnh RAM ~2×).
    let est_frames = track.num_frames;
    let params = track
        .codec_params
        .as_ref()
        .and_then(|p| p.audio())
        .ok_or_else(|| Error::Decode("MP3: thiếu thông số codec".into()))?;
    let mut decoder = symphonia::default::get_codecs()
        .make_audio_decoder(params, &AudioDecoderOptions::default())
        .map_err(dec_err)?;

    let mut flat: Vec<f32> = Vec::new();
    let mut reserved = false;
    let mut tmp: Vec<f32> = Vec::new();
    let mut fmt: Option<(u32, usize)> = None; // (sample_rate, channels)
    let mut skipped = 0usize;

    while let Some(packet) = format.next_packet().map_err(dec_err)? {
        if packet.track_id != track_id {
            continue;
        }
        match decoder.decode(&packet) {
            Ok(buf) => {
                let spec = (buf.spec().rate(), buf.spec().channels().count());
                match fmt {
                    None => fmt = Some(spec),
                    Some(f) if f != spec => {
                        return Err(Error::unsupported("MP3 đổi tần số/số kênh giữa chừng"));
                    }
                    _ => {}
                }
                if !reserved {
                    reserved = true;
                    if let Some(n) = est_frames {
                        // Cộng thêm 1% đệm cho khung đầu/cuối; sai lệch chỉ làm Vec tăng thêm một lần.
                        let want = (n as usize).saturating_mul(spec.1) / 100 * 101;
                        let _ = flat.try_reserve_exact(want);
                    }
                }
                tmp.resize(buf.samples_interleaved(), 0.0);
                buf.copy_to_slice_interleaved(&mut tmp);
                flat.extend_from_slice(&tmp);
            }
            // Khung hỏng: bỏ qua khung đó, giống các trình phát (không làm hỏng cả file).
            Err(SymError::DecodeError(_)) => skipped += 1,
            Err(e) => return Err(dec_err(e)),
        }
    }
    let _ = skipped;

    let (rate, channels) = fmt.ok_or_else(|| Error::Decode("MP3: không giải mã được khung nào".into()))?;
    let stereo: Vec<f32> = match channels {
        1 => AudioBuffer::from_mono(&flat).into_samples(),
        2 => flat,
        n => return Err(Error::unsupported(format!("MP3 {n} kênh (chỉ mono/stereo)"))),
    };
    AudioBuffer::from_interleaved(resample_stereo(stereo, rate, SAMPLE_RATE)?)
}

/// Đọc WAV hoặc MP3 theo đuôi file; đuôi khác trả `Unsupported`.
pub fn read_audio(path: impl AsRef<Path>) -> Result<AudioBuffer> {
    let path = path.as_ref();
    match path.extension().and_then(|e| e.to_str()).map(str::to_ascii_lowercase).as_deref() {
        Some("wav") => read_wav(path),
        Some("mp3") => read_mp3(path),
        other => Err(Error::unsupported(format!("đuôi file {:?} (chỉ WAV, MP3)", other.unwrap_or("(không có)")))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unknown_extension_is_unsupported() {
        assert!(matches!(read_audio("x.ogg"), Err(Error::Unsupported(_))));
        assert!(matches!(read_audio("khong_co_duoi"), Err(Error::Unsupported(_))));
    }

    #[test]
    fn missing_file_is_io_error() {
        assert!(matches!(read_mp3("khong_ton_tai_123.mp3"), Err(Error::Io(_))));
    }

    #[test]
    fn garbage_mp3_is_decode_error() {
        let dir = std::env::temp_dir().join("nz_audio_test_garbage.mp3");
        std::fs::write(&dir, b"khong phai mp3, chi la chu thuong thoi").unwrap();
        let r = read_mp3(&dir);
        let _ = std::fs::remove_file(&dir);
        assert!(r.is_err());
    }
}
