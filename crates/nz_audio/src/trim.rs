//! Cắt khoảng lặng cho giọng đọc (TTS). Mục tiêu: bỏ khoảng lặng đầu/cuối và rút ngắn các quãng
//! nghỉ quá dài ở giữa, nhưng KHÔNG cụt âm cuối câu — luôn chừa một đoạn đệm (`pad_ms`) quanh tiếng.

use nz_core::audio::{CHANNELS, SAMPLE_RATE};
use nz_core::{AudioBuffer, AudioFilter, Result, Time};

/// Một cửa sổ đo = 10 ms.
pub(crate) const WINDOW_FRAMES: usize = SAMPLE_RATE as usize / 100;

#[derive(Clone, Debug)]
pub struct TrimOptions {
    /// Dưới ngưỡng này (dBFS, RMS cửa sổ 10 ms) coi là im lặng.
    pub threshold_db: f32,
    /// Chỉ xét rút ngắn quãng lặng ở giữa nếu dài ít nhất chừng này.
    pub min_silence_ms: u32,
    /// Phần lặng giữ lại quanh tiếng ở đầu và cuối (chống cụt âm).
    pub pad_ms: u32,
    /// Quãng lặng ở giữa dài hơn mức này sẽ bị rút còn đúng mức này. `None` = giữ nguyên.
    pub max_gap_ms: Option<u32>,
}

impl Default for TrimOptions {
    fn default() -> Self {
        TrimOptions { threshold_db: -50.0, min_silence_ms: 250, pad_ms: 100, max_gap_ms: Some(450) }
    }
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct TrimReport {
    pub original_frames: usize,
    pub kept_frames: usize,
    /// Các đoạn đã bỏ, theo thời gian của bản gốc.
    pub removed: Vec<(Time, Time)>,
    /// `false` nếu toàn bộ đều dưới ngưỡng: khi đó không cắt gì.
    pub speech_found: bool,
}

/// RMS (dB) của từng cửa sổ 10 ms.
pub(crate) fn window_db(buf: &AudioBuffer) -> Vec<f32> {
    buf.samples()
        .chunks(WINDOW_FRAMES * CHANNELS)
        .map(|c| {
            let ms = c.iter().map(|s| (*s as f64) * (*s as f64)).sum::<f64>() / c.len() as f64;
            (10.0 * ms.max(1e-12).log10()) as f32
        })
        .collect()
}

/// Độ dài trộn chéo / mờ tại mối cắt (ms).
const SPLICE_MS: u32 = 5;

fn ms_to_frames(ms: u32) -> usize {
    ms as usize * SAMPLE_RATE as usize / 1000
}

fn frame_time(f: usize) -> Time {
    Time::from_micros((f as i128 * 1_000_000 / SAMPLE_RATE as i128) as i64)
}

/// Lập kế hoạch cắt: các đoạn bỏ (theo khung, tăng dần, không chồng nhau). `Err(speech_found)` = không cắt gì.
fn plan_trim(buf: &AudioBuffer, opts: &TrimOptions) -> std::result::Result<Vec<(usize, usize)>, bool> {
    let frames = buf.frames();
    let voiced: Vec<bool> = window_db(buf).iter().map(|d| *d > opts.threshold_db).collect();
    let (first, last) = match (voiced.iter().position(|v| *v), voiced.iter().rposition(|v| *v)) {
        (Some(a), Some(b)) => (a, b),
        _ => return Err(false),
    };

    let pad = ms_to_frames(opts.pad_ms);
    let start_f = (first * WINDOW_FRAMES).saturating_sub(pad);
    let end_f = ((last + 1) * WINDOW_FRAMES + pad).min(frames);

    // Các đoạn bỏ, đã xếp theo thứ tự và không chồng nhau: đầu, giữa..., cuối.
    let mut removed: Vec<(usize, usize)> = Vec::new();
    if start_f > 0 {
        removed.push((0, start_f));
    }
    if let Some(g) = opts.max_gap_ms {
        let gap = ms_to_frames(g);
        let min_run = (ms_to_frames(opts.min_silence_ms) / WINDOW_FRAMES).max(1);
        let mut i = first;
        while i <= last {
            if voiced[i] {
                i += 1;
                continue;
            }
            let a = i;
            while i <= last && !voiced[i] {
                i += 1;
            }
            // Quãng lặng [a, i) luôn có tiếng ở cả hai phía (vì voiced[last] = true).
            if i - a >= min_run {
                let (a_f, b_f) = (a * WINDOW_FRAMES, (i * WINDOW_FRAMES).min(frames));
                if b_f - a_f > gap {
                    // Giữ gap/2 sát tiếng ở mỗi phía. Phần bỏ đi toàn là im lặng nên không gây tiếng lách tách.
                    removed.push((a_f + gap / 2, b_f - (gap - gap / 2)));
                }
            }
        }
    }
    if end_f < frames {
        removed.push((end_f, frames));
    }
    if removed.is_empty() {
        Err(true)
    } else {
        Ok(removed)
    }
}

/// Cắt lặng NGAY TRONG bộ đệm: nén dần về phía đầu (vị trí ghi luôn ≤ vị trí đọc) nên không cần bản sao thứ hai
/// của cả file (với 60 phút stereo f32 là 1,38 GB). Kết quả giống hệt `trim_silence`.
pub fn trim_silence_in_place(buf: &mut AudioBuffer, opts: &TrimOptions) -> TrimReport {
    let frames = buf.frames();
    let removed = match plan_trim(buf, opts) {
        Ok(r) => r,
        Err(speech_found) => {
            return TrimReport { original_frames: frames, kept_frames: frames, removed: vec![], speech_found };
        }
    };

    let mut v = std::mem::take(buf).into_samples();
    let xf = ms_to_frames(SPLICE_MS);
    let mut w = 0usize; // vị trí ghi (khung)
    let mut cursor = 0usize; // vị trí đọc (khung)
    let mut head_cut = false;
    let mut tail_cut = false;
    for &(a, b) in &removed {
        if a == 0 {
            head_cut = true;
            cursor = b;
        } else if b >= frames {
            tail_cut = true;
            v.copy_within(cursor * CHANNELS..a * CHANNELS, w * CHANNELS);
            w += a - cursor;
            cursor = frames;
        } else {
            // Mối nối giữa: trộn chéo `n` khung cuối trước chỗ cắt với `n` khung cuối của đoạn bị bỏ,
            // kết thúc đúng bằng mẫu `b - 1` nên nối tiếp liền mạch với mẫu `b` (không tiếng tách).
            let n = xf.min(a - cursor).min(b - a);
            v.copy_within(cursor * CHANNELS..(a - n) * CHANNELS, w * CHANNELS);
            w += a - n - cursor;
            for i in 0..n {
                let t = (i + 1) as f32 / n as f32;
                for c in 0..CHANNELS {
                    // Đọc x ở (a-n+i) và y ở (b-n+i) đều ≥ vị trí ghi w+i nên chưa bị ghi đè.
                    let x = v[(a - n + i) * CHANNELS + c];
                    let y = v[(b - n + i) * CHANNELS + c];
                    v[(w + i) * CHANNELS + c] = x * (1.0 - t) + y * t;
                }
            }
            w += n;
            cursor = b;
        }
    }
    v.copy_within(cursor * CHANNELS..frames * CHANNELS, w * CHANNELS);
    w += frames - cursor;
    v.truncate(w * CHANNELS);
    v.shrink_to_fit();

    // Đầu/cuối bị cắt giữa chừng: vào/ra mờ ngắn để không có bước nhảy biên độ.
    let total = v.len() / CHANNELS;
    let n = xf.min(total / 2);
    for i in 0..n {
        let g = (i + 1) as f32 / (n + 1) as f32;
        for c in 0..CHANNELS {
            if head_cut {
                v[i * CHANNELS + c] *= g;
            }
            if tail_cut {
                v[(total - 1 - i) * CHANNELS + c] *= g;
            }
        }
    }

    *buf = AudioBuffer::from_interleaved(v).expect("giữ nguyên số mẫu chẵn");
    TrimReport {
        original_frames: frames,
        kept_frames: buf.frames(),
        removed: removed.iter().map(|&(a, b)| (frame_time(a), frame_time(b))).collect(),
        speech_found: true,
    }
}

/// Như `trim_silence_in_place` nhưng giữ nguyên `buf` và trả bản mới.
pub fn trim_silence(buf: &AudioBuffer, opts: &TrimOptions) -> (AudioBuffer, TrimReport) {
    let mut out = buf.clone();
    let report = trim_silence_in_place(&mut out, opts);
    (out, report)
}

/// Bộ lọc cắt lặng. Báo cáo của lần chạy gần nhất nằm ở `last_report`.
pub struct SilenceTrim {
    pub options: TrimOptions,
    pub last_report: Option<TrimReport>,
}

impl SilenceTrim {
    pub fn new(options: TrimOptions) -> Self {
        SilenceTrim { options, last_report: None }
    }
}

impl AudioFilter for SilenceTrim {
    fn name(&self) -> &str {
        "trim_silence"
    }

    fn process(&mut self, audio: &mut AudioBuffer) -> Result<()> {
        self.last_report = Some(trim_silence_in_place(audio, &self.options));
        Ok(())
    }
}

#[cfg(test)]
pub(crate) mod testutil {
    use super::*;

    pub fn tone(freq: f32, secs: f32, amp: f32) -> AudioBuffer {
        let n = (SAMPLE_RATE as f32 * secs) as usize;
        let mono: Vec<f32> = (0..n)
            .map(|i| amp * (2.0 * std::f32::consts::PI * freq * i as f32 / SAMPLE_RATE as f32).sin())
            .collect();
        AudioBuffer::from_mono(&mono)
    }

    pub fn silence(secs: f32) -> AudioBuffer {
        AudioBuffer::silence((SAMPLE_RATE as f32 * secs) as usize)
    }

    pub fn concat(parts: &[&AudioBuffer]) -> AudioBuffer {
        let mut out = AudioBuffer::new();
        for p in parts {
            out.append(p);
        }
        out
    }

    pub fn secs(buf: &AudioBuffer) -> f64 {
        buf.duration().as_secs_f64()
    }
}

#[cfg(test)]
mod tests {
    use super::testutil::*;
    use super::*;

    #[test]
    fn trims_head_and_tail_but_keeps_padding() {
        let a = concat(&[&silence(1.0), &tone(440.0, 1.0, 0.3), &silence(1.0)]);
        let (out, rep) = trim_silence(&a, &TrimOptions::default());
        // 1 s tiếng + 2 × 0,1 s đệm (cửa sổ 10 ms nên lệch ≤ 0,03 s)
        assert!((secs(&out) - 1.2).abs() < 0.03, "dài {} s", secs(&out));
        assert!(rep.speech_found);
        assert_eq!(rep.original_frames, a.frames());
        assert_eq!(rep.kept_frames, out.frames());
        assert_eq!(rep.removed.len(), 2);
        // tiếng còn nguyên biên độ
        assert!((out.peak() - 0.3).abs() < 1e-3);
    }

    #[test]
    fn long_internal_pause_is_shortened() {
        let a = concat(&[&tone(440.0, 0.5, 0.3), &silence(2.0), &tone(440.0, 0.5, 0.3)]);
        let (out, rep) = trim_silence(&a, &TrimOptions::default());
        // 0,5 + 0,45 + 0,5 = 1,45 s (đầu/cuối không có lặng để cắt)
        assert!((secs(&out) - 1.45).abs() < 0.03, "dài {} s", secs(&out));
        assert_eq!(rep.removed.len(), 1);
    }

    #[test]
    fn short_pause_is_kept() {
        let a = concat(&[&tone(440.0, 0.5, 0.3), &silence(0.2), &tone(440.0, 0.5, 0.3)]);
        let (out, rep) = trim_silence(&a, &TrimOptions::default());
        assert_eq!(out, a);
        assert!(rep.removed.is_empty());
    }

    #[test]
    fn max_gap_none_keeps_internal_pause() {
        let a = concat(&[&tone(440.0, 0.5, 0.3), &silence(2.0), &tone(440.0, 0.5, 0.3)]);
        let opts = TrimOptions { max_gap_ms: None, ..Default::default() };
        let (out, _) = trim_silence(&a, &opts);
        assert_eq!(out, a);
    }

    #[test]
    fn all_silent_is_untouched() {
        let a = silence(2.0);
        let (out, rep) = trim_silence(&a, &TrimOptions::default());
        assert_eq!(out, a);
        assert!(!rep.speech_found);
    }

    #[test]
    fn quiet_speech_tail_survives() {
        // Đuôi nhỏ dần (-30 dB, vẫn trên ngưỡng -50 dB) không được bị cắt.
        let a = concat(&[&silence(0.5), &tone(300.0, 0.5, 0.3), &tone(300.0, 0.3, 0.01), &silence(1.0)]);
        let (out, _) = trim_silence(&a, &TrimOptions::default());
        // 0,5 + 0,3 tiếng + 0,1 đệm đầu + 0,1 đệm cuối = 1,0 s
        assert!((secs(&out) - 1.0).abs() < 0.03, "dài {} s", secs(&out));
    }

    #[test]
    fn filter_stores_report() {
        let mut f = SilenceTrim::new(TrimOptions::default());
        let mut a = concat(&[&silence(1.0), &tone(440.0, 0.5, 0.3)]);
        f.process(&mut a).unwrap();
        assert!(f.last_report.as_ref().unwrap().speech_found);
        assert!(secs(&a) < 0.7);
    }

    #[test]
    fn mid_gap_splice_has_no_click() {
        // Giọng - quãng "lặng" dài có nền nhiễu 100 Hz rất nhỏ (-57 dB, dưới ngưỡng) - giọng.
        let a = concat(&[&tone(250.0, 1.0, 0.5), &tone(100.0, 3.0, 0.002), &tone(250.0, 1.0, 0.5)]);
        let (out, rep) = trim_silence(&a, &TrimOptions::default());
        assert!(!rep.removed.is_empty());
        let s = out.samples();
        // Vùng nền nhiễu hoàn toàn nằm trong khoảng 49000..69000 của bản đầu ra (đã chứa mối nối).
        let max_step = (49_000..69_000).map(|i| (s[i * 2] - s[(i - 1) * 2]).abs()).fold(0.0f32, f32::max);
        assert!(max_step < 0.0005, "bước nhảy tại mối nối = {max_step}");
        assert_eq!(out.frames(), rep.kept_frames);
    }

    #[test]
    fn head_and_tail_cuts_fade_instead_of_clicking() {
        let a = concat(&[&tone(100.0, 1.0, 0.002), &tone(250.0, 1.0, 0.5), &tone(100.0, 1.0, 0.002)]);
        let (out, _) = trim_silence(&a, &TrimOptions { pad_ms: 100, ..Default::default() });
        let s = out.samples();
        assert!(s[0].abs() < 1e-4 && s[1].abs() < 1e-4, "đầu phải bắt đầu từ ~0");
        let n = s.len();
        assert!(s[n - 1].abs() < 1e-4 && s[n - 2].abs() < 1e-4, "cuối phải kết thúc ở ~0");
    }
}
