//! Chuẩn hóa âm thanh đầu vào (WAV / MP3 / MP4 / M4V / MOV) về WAV 16 kHz mono PCM16 (streaming, không cần FFmpeg).

use nz_audio::read_mp3;
use nz_audio::resample::resample_stereo;
use nz_core::{Error, Result, SAMPLE_RATE};
use std::fs::File;
use std::io::BufWriter;
use std::path::Path;

pub const WHISPER_SAMPLE_RATE: u32 = 16_000;
/// Kích thước khối xử lý streaming (10 giây).
const CHUNK_SECONDS: usize = 10;
/// Đệm ngữ cảnh mỗi biên (mẫu ở tần số nguồn) để resample overlap-discard không bị bụp.
const OVERLAP_CONTEXT_FRAMES: usize = 2_400;

#[derive(Clone, Debug)]
pub struct PreparedAudio {
    pub duration_s: f64,
    pub sample_count: usize,
    pub blake3_hex: String,
}

fn ext_lower(path: &Path) -> String {
    path.extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase()
}

#[inline]
fn sanitize(v: f32) -> f32 {
    if v.is_finite() { v } else { 0.0 }
}

/// Downmix 1 khung bất kỳ số kênh về mono `f32`, khử `NaN`/`Inf` về `0.0`.
fn downmix_frame(frame: &[f32]) -> f32 {
    match frame.len() {
        0 => 0.0,
        1 => sanitize(frame[0]),
        2 => (sanitize(frame[0]) + sanitize(frame[1])) * 0.5,
        6 => {
            // 5.1 (FL, FR, FC, LFE, SL, SR) — giữ trọng số center 0.7071*ch2
            let fl = sanitize(frame[0]);
            let fr = sanitize(frame[1]);
            let fc = sanitize(frame[2]);
            let sl = sanitize(frame[4]);
            let sr = sanitize(frame[5]);
            ((fl + fr) * 0.5 + 0.7071 * fc + (sl + sr) * 0.3536).clamp(-1.0, 1.0)
        }
        n => frame.iter().copied().map(sanitize).sum::<f32>() / n as f32,
    }
}

struct WavPcm16Sink {
    writer: hound::WavWriter<BufWriter<File>>,
    hasher: blake3::Hasher,
    frames_written: usize,
}

impl WavPcm16Sink {
    fn create(out_wav: &Path) -> Result<Self> {
        let spec = hound::WavSpec {
            channels: 1,
            sample_rate: WHISPER_SAMPLE_RATE,
            bits_per_sample: 16,
            sample_format: hound::SampleFormat::Int,
        };
        let file = File::create(out_wav)?;
        let writer = hound::WavWriter::new(BufWriter::new(file), spec)
            .map_err(|e| Error::Other(format!("không tạo được WAV 16 kHz: {e}")))?;
        Ok(Self {
            writer,
            hasher: blake3::Hasher::new(),
            frames_written: 0,
        })
    }

    fn write_mono_slice(&mut self, samples: &[f32]) -> Result<()> {
        for &m in samples {
            let clamped = sanitize(m).clamp(-1.0, 1.0);
            let sample = (clamped * 32767.0).round() as i16;
            self.hasher.update(&sample.to_le_bytes());
            self.writer
                .write_sample(sample)
                .map_err(|e| Error::Other(format!("lỗi ghi WAV 16 kHz: {e}")))?;
            self.frames_written += 1;
        }
        Ok(())
    }

    fn finalize(self) -> Result<PreparedAudio> {
        if self.frames_written == 0 {
            return Err(Error::invalid("audio", "âm thanh đầu vào không có mẫu nào"));
        }
        self.writer
            .finalize()
            .map_err(|e| Error::Other(format!("lỗi đóng WAV 16 kHz: {e}")))?;
        Ok(PreparedAudio {
            duration_s: self.frames_written as f64 / WHISPER_SAMPLE_RATE as f64,
            sample_count: self.frames_written,
            blake3_hex: self.hasher.finalize().to_hex().to_string(),
        })
    }
}

/// Resampler streaming theo khối với overlap-discard `OVERLAP_CONTEXT_FRAMES` mỗi biên.
struct OverlapResampler {
    src_sr: u32,
    core_frames: usize,
    ctx_frames: usize,
    buf: Vec<f32>,
    left_ctx: usize,
    in_frames_committed: u64,
    out_frames_written: u64,
}

impl OverlapResampler {
    fn new(src_sr: u32) -> Self {
        let core_frames = (src_sr as usize).saturating_mul(CHUNK_SECONDS).max(1_024);
        let ctx_frames = OVERLAP_CONTEXT_FRAMES;
        Self {
            src_sr,
            core_frames,
            ctx_frames,
            buf: Vec::with_capacity(core_frames + ctx_frames * 2),
            left_ctx: 0,
            in_frames_committed: 0,
            out_frames_written: 0,
        }
    }

    fn push_and_drain(&mut self, mono: &[f32], sink: &mut WavPcm16Sink) -> Result<()> {
        if self.src_sr == WHISPER_SAMPLE_RATE {
            return sink.write_mono_slice(mono);
        }
        self.buf.extend_from_slice(mono);
        while self.buf.len() >= self.left_ctx + self.core_frames + self.ctx_frames {
            self.emit_one(false, sink)?;
        }
        Ok(())
    }

    fn finish(mut self, sink: &mut WavPcm16Sink) -> Result<()> {
        if self.src_sr == WHISPER_SAMPLE_RATE {
            return Ok(());
        }
        while self.buf.len() > self.left_ctx {
            let remaining_after_left = self.buf.len() - self.left_ctx;
            let is_last = remaining_after_left <= self.core_frames + self.ctx_frames;
            self.emit_one(is_last, sink)?;
            if is_last {
                break;
            }
        }
        Ok(())
    }

    fn emit_one(&mut self, is_last: bool, sink: &mut WavPcm16Sink) -> Result<()> {
        let win_end = if is_last {
            self.buf.len()
        } else {
            (self.left_ctx + self.core_frames + self.ctx_frames).min(self.buf.len())
        };
        let core_end = if is_last {
            self.buf.len()
        } else {
            self.left_ctx + self.core_frames
        };
        let core_len = core_end.saturating_sub(self.left_ctx);
        if core_len == 0 {
            return Ok(());
        }

        // Duplicate mono -> stereo cho `resample_stereo`.
        let mut stereo_in = Vec::with_capacity(win_end * 2);
        for &m in &self.buf[..win_end] {
            let s = sanitize(m);
            stereo_in.push(s);
            stereo_in.push(s);
        }
        let stereo_out = resample_stereo(stereo_in, self.src_sr, WHISPER_SAMPLE_RATE)?;
        let out_frames = stereo_out.len() / 2;

        let out_skip = (((self.left_ctx as u64) * (WHISPER_SAMPLE_RATE as u64)
            + (self.src_sr as u64 / 2))
            / (self.src_sr as u64)) as usize;
        let skip = out_skip.min(out_frames);

        let end = if is_last {
            out_frames
        } else {
            let target_total_out = ((self.in_frames_committed + core_len as u64)
                * (WHISPER_SAMPLE_RATE as u64)
                + (self.src_sr as u64 / 2))
                / (self.src_sr as u64);
            let take = target_total_out.saturating_sub(self.out_frames_written) as usize;
            (skip + take).min(out_frames)
        };

        let mut mono_out = Vec::with_capacity(end.saturating_sub(skip));
        for pair in stereo_out[skip * 2..end * 2].chunks_exact(2) {
            mono_out.push((pair[0] + pair[1]) * 0.5);
        }
        sink.write_mono_slice(&mono_out)?;
        self.out_frames_written += mono_out.len() as u64;
        self.in_frames_committed += core_len as u64;

        if is_last {
            self.buf.clear();
            self.left_ctx = 0;
        } else {
            // Giữ lại `ctx_frames` mẫu cuối của core làm left context cho khối kế tiếp.
            let keep_from = core_end.saturating_sub(self.ctx_frames);
            let new_left = core_end - keep_from;
            self.buf.drain(..keep_from);
            self.left_ctx = new_left;
        }
        Ok(())
    }
}

fn stream_wav(input: &Path, sink: &mut WavPcm16Sink) -> Result<()> {
    let mut reader = hound::WavReader::open(input)
        .map_err(|e| Error::Decode(format!("không đọc được WAV {}: {e}", input.display())))?;
    let spec = reader.spec();
    let channels = spec.channels as usize;
    let src_sr = spec.sample_rate;
    if channels == 0 || src_sr == 0 {
        return Err(Error::invalid("audio", "WAV có số kênh hoặc tần số mẫu bằng 0"));
    }

    let chunk_frames = (src_sr as usize).saturating_mul(CHUNK_SECONDS).max(1_024);
    let mut mono_chunk = Vec::with_capacity(chunk_frames);
    let mut frame_buf = vec![0.0f32; channels];
    let mut resampler = OverlapResampler::new(src_sr);
    let mut ch_idx = 0usize;

    let push_sample = |s: f32,
                           frame_buf: &mut [f32],
                           ch_idx: &mut usize,
                           mono_chunk: &mut Vec<f32>,
                           resampler: &mut OverlapResampler,
                           sink: &mut WavPcm16Sink|
     -> Result<()> {
        frame_buf[*ch_idx] = s;
        *ch_idx += 1;
        if *ch_idx == channels {
            *ch_idx = 0;
            mono_chunk.push(downmix_frame(frame_buf));
            if mono_chunk.len() >= chunk_frames {
                resampler.push_and_drain(mono_chunk, sink)?;
                mono_chunk.clear();
            }
        }
        Ok(())
    };

    match spec.sample_format {
        hound::SampleFormat::Float => {
            for s in reader.samples::<f32>() {
                let v = s.map_err(|e| Error::Decode(format!("lỗi đọc mẫu WAV float: {e}")))?;
                push_sample(
                    v,
                    &mut frame_buf,
                    &mut ch_idx,
                    &mut mono_chunk,
                    &mut resampler,
                    sink,
                )?;
            }
        }
        hound::SampleFormat::Int => {
            let bits = spec.bits_per_sample.clamp(1, 32);
            let scale = 1.0f32 / (1i64 << (bits - 1)) as f32;
            for s in reader.samples::<i32>() {
                let v = s.map_err(|e| Error::Decode(format!("lỗi đọc mẫu WAV int: {e}")))?;
                push_sample(
                    v as f32 * scale,
                    &mut frame_buf,
                    &mut ch_idx,
                    &mut mono_chunk,
                    &mut resampler,
                    sink,
                )?;
            }
        }
    }

    if !mono_chunk.is_empty() {
        resampler.push_and_drain(&mono_chunk, sink)?;
    }
    resampler.finish(sink)
}

fn stream_mp3(input: &Path, sink: &mut WavPcm16Sink) -> Result<()> {
    let audio = read_mp3(input)?;
    let samples = audio.into_samples();
    let chunk_stereo = (SAMPLE_RATE as usize) * CHUNK_SECONDS * 2;
    let mut resampler = OverlapResampler::new(SAMPLE_RATE);
    let mut mono_chunk = Vec::with_capacity((SAMPLE_RATE as usize) * CHUNK_SECONDS);

    for slice in samples.chunks(chunk_stereo) {
        mono_chunk.clear();
        for pair in slice.chunks_exact(2) {
            mono_chunk.push((sanitize(pair[0]) + sanitize(pair[1])) * 0.5);
        }
        if !mono_chunk.is_empty() {
            resampler.push_and_drain(&mono_chunk, sink)?;
        }
    }
    resampler.finish(sink)
}

#[cfg(windows)]
fn stream_video_mf(input: &Path, sink: &mut WavPcm16Sink) -> Result<()> {
    use nz_core::VideoReader;
    use nz_videoio_mf::MfVideoReader;

    let mut reader = MfVideoReader::open(input)?;
    if !reader.info().has_audio {
        return Err(Error::invalid(
            "audio",
            format!("file video không có luồng âm thanh: {}", input.display()),
        ));
    }
    let chunk_frames = (SAMPLE_RATE as usize) * CHUNK_SECONDS;
    let mut mono_chunk = Vec::with_capacity(chunk_frames);
    let mut resampler = OverlapResampler::new(SAMPLE_RATE);
    let mut got_any = false;

    while let Some(chunk) = reader.read_audio(SAMPLE_RATE as usize)? {
        if chunk.is_empty() {
            break;
        }
        got_any = true;
        for pair in chunk.samples().chunks_exact(2) {
            mono_chunk.push((sanitize(pair[0]) + sanitize(pair[1])) * 0.5);
        }
        if mono_chunk.len() >= chunk_frames {
            resampler.push_and_drain(&mono_chunk, sink)?;
            mono_chunk.clear();
        }
    }
    if !got_any {
        return Err(Error::invalid(
            "audio",
            format!("luồng âm thanh trống: {}", input.display()),
        ));
    }
    if !mono_chunk.is_empty() {
        resampler.push_and_drain(&mono_chunk, sink)?;
    }
    resampler.finish(sink)
}

/// Đọc và chuyển đổi âm thanh về WAV 16 kHz mono 16-bit PCM tại `out_wav`, kèm mã BLAKE3 của luồng mẫu.
pub fn prepare_wav_16k(input: &Path, out_wav: &Path) -> Result<PreparedAudio> {
    let ext = ext_lower(input);
    match ext.as_str() {
        "wav" => {
            let mut sink = WavPcm16Sink::create(out_wav)?;
            stream_wav(input, &mut sink)?;
            sink.finalize()
        }
        "mp3" => {
            let mut sink = WavPcm16Sink::create(out_wav)?;
            stream_mp3(input, &mut sink)?;
            sink.finalize()
        }
        #[cfg(windows)]
        "mp4" | "m4v" | "mov" => {
            let mut sink = WavPcm16Sink::create(out_wav)?;
            stream_video_mf(input, &mut sink)?;
            sink.finalize()
        }
        other => Err(Error::unsupported(format!(
            "định dạng `.{other}` (chỉ hỗ trợ wav, mp3, mp4, m4v, mov)"
        ))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use nz_audio::{write_wav, WavFormat};
    use nz_core::AudioBuffer;

    fn temp_dir(tag: &str) -> std::path::PathBuf {
        let root = std::env::temp_dir().join(format!(
            "nz_ai_audio_{tag}_{}_{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&root).unwrap();
        root
    }

    #[test]
    fn resamples_48k_stereo_to_16k_mono_deterministically() {
        let root = temp_dir("det");
        let src = root.join("src.wav");
        let dst1 = root.join("out1.wav");
        let dst2 = root.join("out2.wav");

        let n = SAMPLE_RATE as usize; // 1.0 second
        let mut s = Vec::with_capacity(n * 2);
        for i in 0..n {
            let v = 0.25 * (2.0 * std::f32::consts::PI * 440.0 * i as f32 / SAMPLE_RATE as f32).sin();
            s.push(v);
            s.push(v);
        }
        write_wav(&src, &AudioBuffer::from_interleaved(s).unwrap(), WavFormat::Pcm16).unwrap();

        let p1 = prepare_wav_16k(&src, &dst1).unwrap();
        let p2 = prepare_wav_16k(&src, &dst2).unwrap();
        assert_eq!(p1.blake3_hex, p2.blake3_hex);
        assert!((p1.duration_s - 1.0).abs() < 0.01, "duration={}", p1.duration_s);
        assert!((p1.sample_count as i64 - 16_000).abs() <= 16);

        let reader = hound::WavReader::open(&dst1).unwrap();
        assert_eq!(reader.spec().channels, 1);
        assert_eq!(reader.spec().sample_rate, 16_000);
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn streams_multi_chunk_wav_over_11_seconds_without_boundary_glitch() {
        let root = temp_dir("multichunk");
        let src = root.join("long_48k.wav");
        let dst = root.join("out_16k.wav");

        let sr = 48_000u32;
        let total_frames = (sr * 12) as usize; // 12 s > 10 s chunk boundary
        let spec = hound::WavSpec {
            channels: 2,
            sample_rate: sr,
            bits_per_sample: 16,
            sample_format: hound::SampleFormat::Int,
        };
        let mut w = hound::WavWriter::create(&src, spec).unwrap();
        for i in 0..total_frames {
            let v = 0.25 * (2.0 * std::f32::consts::PI * 440.0 * i as f32 / sr as f32).sin();
            let q = (v * 32767.0).round() as i16;
            w.write_sample(q).unwrap();
            w.write_sample(q).unwrap();
        }
        w.finalize().unwrap();

        let prep = prepare_wav_16k(&src, &dst).unwrap();
        assert!((prep.duration_s - 12.0).abs() < 0.05, "duration={}", prep.duration_s);
        assert!((prep.sample_count as i64 - 12 * 16_000).abs() <= 64);

        let samples: Vec<i16> = hound::WavReader::open(&dst)
            .unwrap()
            .samples::<i16>()
            .map(|s| s.unwrap())
            .collect();
        // Check continuity around the 10 s boundary (index 160_000).
        let boundary = 160_000usize;
        let max_diff = samples[boundary - 200..boundary + 200]
            .windows(2)
            .map(|p| (p[1] as i32 - p[0] as i32).abs())
            .max()
            .unwrap_or(0);
        // For 440 Hz @ 16 kHz amp ~0.25 (~8192), max adjacent delta is ~8192 * 2*pi*440/16000 ≈ 1415.
        assert!(max_diff < 2_500, "boundary discontinuity detected: max_diff={max_diff}");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn sanitizes_nan_and_inf_in_float_wav_and_downmixes_5_1() {
        let root = temp_dir("nan_51");
        let src = root.join("float_51.wav");
        let dst = root.join("out.wav");

        let spec = hound::WavSpec {
            channels: 6,
            sample_rate: WHISPER_SAMPLE_RATE,
            bits_per_sample: 32,
            sample_format: hound::SampleFormat::Float,
        };
        let mut w = hound::WavWriter::create(&src, spec).unwrap();
        // Frame 0: NaN / Inf values -> must become 0
        for v in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY, 1.0, f32::NAN, 0.0] {
            w.write_sample(v).unwrap();
        }
        // Frame 1: pure center channel = 0.5 -> 0.7071 * 0.5 ≈ 0.35355
        for v in [0.0f32, 0.0, 0.5, 0.0, 0.0, 0.0] {
            w.write_sample(v).unwrap();
        }
        w.finalize().unwrap();

        let prep = prepare_wav_16k(&src, &dst).unwrap();
        assert_eq!(prep.sample_count, 2);
        let samples: Vec<i16> = hound::WavReader::open(&dst)
            .unwrap()
            .samples::<i16>()
            .map(|s| s.unwrap())
            .collect();
        assert_eq!(samples[0], 0, "NaN/Inf frame must be sanitized to 0");
        let expected_center = (0.7071 * 0.5 * 32767.0f32).round() as i16;
        assert!(
            (samples[1] - expected_center).abs() <= 2,
            "center={}",
            samples[1]
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn rejects_unsupported_extension() {
        let err = prepare_wav_16k(Path::new("x.mkv"), Path::new("y.wav")).unwrap_err();
        assert!(err.to_string().contains("chưa hỗ trợ"));
    }
}
