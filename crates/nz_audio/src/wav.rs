//! Đọc/ghi WAV. Đầu vào: PCM 8/16/24/32-bit hoặc float32, mono hoặc stereo, tần số bất kỳ
//! (tự resample về 48 kHz). Hơn 2 kênh: báo `Unsupported`.

use crate::resample::resample_stereo;
use nz_core::{AudioBuffer, Error, Result, SAMPLE_RATE};
use std::fs::File;
use std::io::{BufReader, BufWriter, Read, Seek, Write};
use std::path::Path;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WavFormat {
    /// PCM 16-bit: nhỏ, phát được ở mọi nơi.
    Pcm16,
    /// Float 32-bit: không mất chính xác khi còn xử lý tiếp.
    Float32,
}

fn map_err(e: hound::Error) -> Error {
    match e {
        hound::Error::IoError(e) => Error::Io(e),
        hound::Error::Unsupported => Error::unsupported("định dạng WAV này"),
        other => Error::Decode(other.to_string()),
    }
}

pub fn read_wav(path: impl AsRef<Path>) -> Result<AudioBuffer> {
    let f = File::open(path.as_ref())?;
    read_wav_from(BufReader::new(f))
}

pub fn read_wav_from<R: Read>(reader: R) -> Result<AudioBuffer> {
    let mut wav = hound::WavReader::new(reader).map_err(map_err)?;
    let spec = wav.spec();
    if spec.channels == 0 || spec.channels > 2 {
        return Err(Error::unsupported(format!("WAV {} kênh (chỉ mono/stereo)", spec.channels)));
    }

    // Cấp phát đúng một lần theo số mẫu khai trong header: `collect()` không biết trước độ dài nên Vec tăng gấp đôi
    // và đỉnh RAM chạm ~2× kích thước thật (60 phút stereo: 1,4 GB → ~2,8 GB).
    let mut flat: Vec<f32> = Vec::new();
    flat.try_reserve_exact(wav.len() as usize)
        .map_err(|_| Error::Other(format!("không đủ bộ nhớ để nạp WAV ({} mẫu)", wav.len())))?;
    match spec.sample_format {
        hound::SampleFormat::Float => {
            if spec.bits_per_sample != 32 {
                return Err(Error::unsupported(format!("WAV float {} bit", spec.bits_per_sample)));
            }
            for s in wav.samples::<f32>() {
                flat.push(s.map_err(map_err)?);
            }
        }
        hound::SampleFormat::Int => {
            if spec.bits_per_sample == 0 || spec.bits_per_sample > 32 {
                return Err(Error::unsupported(format!("WAV PCM {} bit", spec.bits_per_sample)));
            }
            let scale = 1.0 / (1u64 << (spec.bits_per_sample - 1)) as f64;
            for s in wav.samples::<i32>() {
                flat.push((s.map_err(map_err)? as f64 * scale) as f32);
            }
        }
    }

    if spec.channels == 1 {
        flat = AudioBuffer::from_mono(&flat).into_samples();
    } else if !flat.len().is_multiple_of(2) {
        flat.pop(); // dữ liệu cụt giữa chừng một khung
    }
    let samples = resample_stereo(flat, spec.sample_rate, SAMPLE_RATE)?;
    AudioBuffer::from_interleaved(samples)
}

pub fn write_wav(path: impl AsRef<Path>, audio: &AudioBuffer, format: WavFormat) -> Result<()> {
    let f = File::create(path.as_ref())?;
    write_wav_to(BufWriter::new(f), audio, format)
}

pub fn write_wav_to<W: Write + Seek>(writer: W, audio: &AudioBuffer, format: WavFormat) -> Result<()> {
    let (bits, fmt) = match format {
        WavFormat::Pcm16 => (16, hound::SampleFormat::Int),
        WavFormat::Float32 => (32, hound::SampleFormat::Float),
    };
    let spec = hound::WavSpec {
        channels: 2,
        sample_rate: SAMPLE_RATE,
        bits_per_sample: bits,
        sample_format: fmt,
    };
    let mut w = hound::WavWriter::new(writer, spec).map_err(map_err)?;
    match format {
        WavFormat::Pcm16 => {
            for s in audio.samples() {
                let v = (s.clamp(-1.0, 1.0) * 32767.0).round() as i16;
                w.write_sample(v).map_err(map_err)?;
            }
        }
        WavFormat::Float32 => {
            for s in audio.samples() {
                w.write_sample(*s).map_err(map_err)?;
            }
        }
    }
    w.finalize().map_err(map_err)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    fn tone(frames: usize) -> AudioBuffer {
        let mono: Vec<f32> = (0..frames).map(|i| 0.5 * (i as f32 * 0.05).sin()).collect();
        AudioBuffer::from_mono(&mono)
    }

    #[test]
    fn pcm16_roundtrip() {
        let a = tone(4800);
        let mut cur = Cursor::new(Vec::new());
        write_wav_to(&mut cur, &a, WavFormat::Pcm16).unwrap();
        cur.set_position(0);
        let b = read_wav_from(cur).unwrap();
        assert_eq!(a.frames(), b.frames());
        let max_err = a.samples().iter().zip(b.samples()).fold(0.0f32, |m, (x, y)| m.max((x - y).abs()));
        assert!(max_err < 1e-4, "max_err = {max_err}");
    }

    #[test]
    fn float32_roundtrip_is_exact() {
        let a = tone(1000);
        let mut cur = Cursor::new(Vec::new());
        write_wav_to(&mut cur, &a, WavFormat::Float32).unwrap();
        cur.set_position(0);
        assert_eq!(read_wav_from(cur).unwrap(), a);
    }

    #[test]
    fn mono_44k_is_converted() {
        let spec = hound::WavSpec { channels: 1, sample_rate: 44_100, bits_per_sample: 16, sample_format: hound::SampleFormat::Int };
        let mut cur = Cursor::new(Vec::new());
        {
            let mut w = hound::WavWriter::new(&mut cur, spec).unwrap();
            for i in 0..44_100 {
                w.write_sample((8000.0 * (i as f32 * 0.06).sin()) as i16).unwrap();
            }
            w.finalize().unwrap();
        }
        cur.set_position(0);
        let b = read_wav_from(cur).unwrap();
        assert!((b.frames() as i64 - 48_000).abs() <= 2, "frames = {}", b.frames());
        // hai kênh giống nhau (mono -> stereo)
        assert_eq!(b.samples()[2000], b.samples()[2001]);
    }

    #[test]
    fn rejects_more_than_two_channels() {
        let spec = hound::WavSpec { channels: 6, sample_rate: 48_000, bits_per_sample: 16, sample_format: hound::SampleFormat::Int };
        let mut cur = Cursor::new(Vec::new());
        {
            let mut w = hound::WavWriter::new(&mut cur, spec).unwrap();
            for _ in 0..60 {
                w.write_sample(0i16).unwrap();
            }
            w.finalize().unwrap();
        }
        cur.set_position(0);
        assert!(matches!(read_wav_from(cur), Err(Error::Unsupported(_))));
    }

    #[test]
    fn garbage_is_decode_error() {
        let r = read_wav_from(Cursor::new(vec![1u8, 2, 3, 4, 5]));
        assert!(r.is_err());
    }
}
