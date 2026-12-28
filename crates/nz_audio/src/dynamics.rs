//! EQ (biquad RBJ), compressor và limiter đỉnh — để giọng đọc ấm, đều và không vỡ tiếng.

use nz_core::audio::{db_to_gain, CHANNELS, SAMPLE_RATE};
use nz_core::{AudioBuffer, AudioFilter, Result};
use std::collections::VecDeque;
use std::f64::consts::PI;

// ───────────────────────────── EQ ─────────────────────────────

/// Một bộ lọc bậc hai (RBJ Audio EQ Cookbook), dạng transposed direct form II.
#[derive(Clone, Debug)]
pub struct Biquad {
    b0: f64,
    b1: f64,
    b2: f64,
    a1: f64,
    a2: f64,
    z: [[f64; 2]; CHANNELS],
}

impl Biquad {
    fn from_coeffs(b0: f64, b1: f64, b2: f64, a0: f64, a1: f64, a2: f64) -> Self {
        Biquad { b0: b0 / a0, b1: b1 / a0, b2: b2 / a0, a1: a1 / a0, a2: a2 / a0, z: [[0.0; 2]; CHANNELS] }
    }

    fn params(f0: f64, q: f64) -> (f64, f64, f64) {
        let w0 = 2.0 * PI * f0 / SAMPLE_RATE as f64;
        (w0.cos(), w0.sin(), w0.sin() / (2.0 * q))
    }

    pub fn highpass(f0: f64, q: f64) -> Self {
        let (c, _, alpha) = Self::params(f0, q);
        Self::from_coeffs((1.0 + c) / 2.0, -(1.0 + c), (1.0 + c) / 2.0, 1.0 + alpha, -2.0 * c, 1.0 - alpha)
    }

    pub fn peaking(f0: f64, q: f64, gain_db: f64) -> Self {
        let (c, _, alpha) = Self::params(f0, q);
        let a = 10f64.powf(gain_db / 40.0);
        Self::from_coeffs(
            1.0 + alpha * a,
            -2.0 * c,
            1.0 - alpha * a,
            1.0 + alpha / a,
            -2.0 * c,
            1.0 - alpha / a,
        )
    }

    pub fn low_shelf(f0: f64, gain_db: f64) -> Self {
        let (c, _, alpha) = Self::params(f0, std::f64::consts::FRAC_1_SQRT_2);
        let a = 10f64.powf(gain_db / 40.0);
        let beta = 2.0 * a.sqrt() * alpha;
        Self::from_coeffs(
            a * ((a + 1.0) - (a - 1.0) * c + beta),
            2.0 * a * ((a - 1.0) - (a + 1.0) * c),
            a * ((a + 1.0) - (a - 1.0) * c - beta),
            (a + 1.0) + (a - 1.0) * c + beta,
            -2.0 * ((a - 1.0) + (a + 1.0) * c),
            (a + 1.0) + (a - 1.0) * c - beta,
        )
    }

    pub fn high_shelf(f0: f64, gain_db: f64) -> Self {
        let (c, _, alpha) = Self::params(f0, std::f64::consts::FRAC_1_SQRT_2);
        let a = 10f64.powf(gain_db / 40.0);
        let beta = 2.0 * a.sqrt() * alpha;
        Self::from_coeffs(
            a * ((a + 1.0) + (a - 1.0) * c + beta),
            -2.0 * a * ((a - 1.0) + (a + 1.0) * c),
            a * ((a + 1.0) + (a - 1.0) * c - beta),
            (a + 1.0) - (a - 1.0) * c + beta,
            2.0 * ((a - 1.0) - (a + 1.0) * c),
            (a + 1.0) - (a - 1.0) * c - beta,
        )
    }

    /// Xử lý mảng stereo xen kẽ tại chỗ, giữ trạng thái giữa các lần gọi.
    pub fn process(&mut self, samples: &mut [f32]) {
        for frame in samples.chunks_exact_mut(CHANNELS) {
            for (ch, s) in frame.iter_mut().enumerate() {
                let x = *s as f64;
                let z = &mut self.z[ch];
                let y = self.b0 * x + z[0];
                z[0] = self.b1 * x - self.a1 * y + z[1];
                z[1] = self.b2 * x - self.a2 * y;
                *s = y as f32;
            }
        }
    }

    pub fn reset(&mut self) {
        self.z = [[0.0; 2]; CHANNELS];
    }
}

/// Chuỗi các biquad.
#[derive(Clone, Debug, Default)]
pub struct Eq {
    pub bands: Vec<Biquad>,
}

impl Eq {
    /// Cấu hình cho giọng đọc: cắt ù thấp, ấm thêm ở trầm, rõ chữ ở dải 3 kHz, dịu bớt âm xì.
    pub fn voice_preset() -> Self {
        Eq {
            bands: vec![
                Biquad::highpass(80.0, std::f64::consts::FRAC_1_SQRT_2),
                Biquad::low_shelf(180.0, 2.0),
                Biquad::peaking(3000.0, 0.9, 2.0),
                Biquad::high_shelf(9000.0, -1.5),
            ],
        }
    }
}

impl AudioFilter for Eq {
    fn name(&self) -> &str {
        "eq"
    }

    fn process(&mut self, audio: &mut AudioBuffer) -> Result<()> {
        // Giữ trạng thái giữa các lần gọi để xử lý theo từng đoạn (streaming) không bị lách tách
        // ở ranh giới đoạn. Muốn bắt đầu sạch thì gọi `reset()` hoặc tạo `Eq` mới.
        for b in &mut self.bands {
            b.process(audio.samples_mut());
        }
        Ok(())
    }
}

impl Eq {
    /// Xóa trạng thái bộ lọc (dùng khi chuyển sang một luồng âm thanh khác).
    pub fn reset(&mut self) {
        for b in &mut self.bands {
            b.reset();
        }
    }
}

// ─────────────────────────── Compressor ───────────────────────────

/// Compressor feed-forward, dò đỉnh liên kết hai kênh, làm mượt trong miền dB.
#[derive(Clone, Debug)]
pub struct Compressor {
    pub threshold_db: f32,
    pub ratio: f32,
    pub attack_ms: f32,
    pub release_ms: f32,
    /// Độ rộng vùng chuyển mềm quanh ngưỡng (dB); 0 = góc cạnh.
    pub knee_db: f32,
    pub makeup_db: f32,
    gr_db: f64,
}

impl Compressor {
    pub fn new(threshold_db: f32, ratio: f32, attack_ms: f32, release_ms: f32, knee_db: f32, makeup_db: f32) -> Self {
        Compressor { threshold_db, ratio, attack_ms, release_ms, knee_db, makeup_db, gr_db: 0.0 }
    }

    /// Cấu hình nhẹ nhàng cho giọng đọc: làm đều mà không "bóp" tiếng.
    pub fn voice_preset() -> Self {
        Compressor::new(-20.0, 3.0, 8.0, 140.0, 8.0, 0.0)
    }

    fn reduction_db(&self, level_db: f64) -> f64 {
        let thr = self.threshold_db as f64;
        let knee = self.knee_db as f64;
        let slope = 1.0 / (self.ratio.max(1.0) as f64) - 1.0; // ≤ 0
        let over = level_db - thr;
        if over < -knee / 2.0 {
            0.0
        } else if over > knee / 2.0 || knee <= 0.0 {
            slope * over
        } else {
            slope * (over + knee / 2.0).powi(2) / (2.0 * knee)
        }
    }
}

fn time_const(ms: f32) -> f64 {
    let s = (ms.max(0.01) as f64) / 1000.0;
    (-1.0 / (s * SAMPLE_RATE as f64)).exp()
}

impl AudioFilter for Compressor {
    fn name(&self) -> &str {
        "compressor"
    }

    fn process(&mut self, audio: &mut AudioBuffer) -> Result<()> {
        let att = time_const(self.attack_ms);
        let rel = time_const(self.release_ms);
        let makeup = self.makeup_db as f64;
        for frame in audio.samples_mut().chunks_exact_mut(CHANNELS) {
            let level = frame[0].abs().max(frame[1].abs()) as f64;
            let level_db = 20.0 * level.max(1e-9).log10();
            let target = self.reduction_db(level_db);
            // gr càng âm càng giảm nhiều: đi xuống = attack, đi lên = release.
            let coef = if target < self.gr_db { att } else { rel };
            self.gr_db = coef * self.gr_db + (1.0 - coef) * target;
            let g = db_to_gain((self.gr_db + makeup) as f32);
            frame[0] *= g;
            frame[1] *= g;
        }
        Ok(())
    }
}

// ───────────────────────────── Limiter ─────────────────────────────

/// Limiter đỉnh nhìn trước (xử lý cả khối, không thêm độ trễ). Đảm bảo `|mẫu| ≤ ceiling`.
#[derive(Clone, Debug)]
pub struct Limiter {
    pub ceiling_db: f32,
    pub lookahead_ms: f32,
}

impl Limiter {
    pub fn new(ceiling_db: f32) -> Self {
        Limiter { ceiling_db, lookahead_ms: 5.0 }
    }
}

impl AudioFilter for Limiter {
    fn name(&self) -> &str {
        "limiter"
    }

    fn process(&mut self, audio: &mut AudioBuffer) -> Result<()> {
        let ceiling = db_to_gain(self.ceiling_db);
        let n = audio.frames();
        if n == 0 || audio.peak() <= ceiling {
            return Ok(());
        }
        let la = ((self.lookahead_ms.max(0.1) / 1000.0) * SAMPLE_RATE as f32) as usize;
        let la = la.max(1);

        // g[i]: hệ số tối đa được phép tại khung i. m[j] = min g trong cửa sổ [j-pad, j] (ngoài file coi là 1.0),
        // rồi s[i] = trung bình m[i..i+la]  →  s[i] ≤ g[i] và đường cong trơn (không méo răng cưa).
        // s[i] chỉ phụ thuộc g trong [i-pad, i+pad] nên xử lý theo khối: mỗi lúc chỉ giữ vài trăm nghìn giá trị thay
        // vì ba mảng dài bằng cả file (g, m và prefix f64 = 2,5× kích thước bộ đệm).
        let pad = la - 1;
        let g_of = |f: &[f32]| {
            let p = f[0].abs().max(f[1].abs());
            if p > ceiling {
                ceiling / p
            } else {
                1.0
            }
        };
        let mut g: Vec<f32> = Vec::new(); // g[k - g_base] với k ∈ [g_base, g_end)
        let (mut g_base, mut g_end) = (0usize, 0usize);
        let mut m: Vec<f32> = Vec::new();
        let mut prefix: Vec<f64> = Vec::new();
        let mut dq: VecDeque<(isize, f32)> = VecDeque::new();
        let mut a = 0usize;
        while a < n {
            let b = (a + LIMITER_BLOCK).min(n);
            // g mới chỉ lấy từ mẫu CHƯA bị sửa (mọi mẫu ≥ g_end đều chưa đụng tới vì ta chỉ ghi ở khung < a).
            let need_end = (b + pad).min(n);
            let src = audio.samples();
            g.extend(src[g_end * CHANNELS..need_end * CHANNELS].chunks_exact(CHANNELS).map(g_of));
            g_end = need_end;

            // m[j] với j ∈ [a, b + pad): quét k từ a - pad, phát ra khi k ≥ a.
            m.clear();
            dq.clear();
            for k in (a as isize - pad as isize)..(b + pad) as isize {
                let v = if k < 0 || k as usize >= n { 1.0f32 } else { g[k as usize - g_base] };
                while dq.back().is_some_and(|&(_, x)| x >= v) {
                    dq.pop_back();
                }
                dq.push_back((k, v));
                if k >= a as isize {
                    while dq.front().is_some_and(|&(i, _)| i < k - pad as isize) {
                        dq.pop_front();
                    }
                    m.push(dq.front().map_or(1.0, |&(_, x)| x));
                }
            }
            prefix.clear();
            prefix.push(0.0);
            for v in &m {
                prefix.push(prefix.last().copied().unwrap_or(0.0) + *v as f64);
            }
            for (i, frame) in audio.samples_mut()[a * CHANNELS..b * CHANNELS].chunks_exact_mut(CHANNELS).enumerate() {
                let s = ((prefix[i + la] - prefix[i]) / la as f64) as f32;
                frame[0] *= s;
                frame[1] *= s;
            }
            // Khối sau cần g từ b - pad trở đi.
            let keep_from = b.saturating_sub(pad).max(g_base);
            g.drain(..keep_from - g_base);
            g_base = keep_from;
            a = b;
        }
        Ok(())
    }
}

/// Số khung mỗi khối của `Limiter` (bộ nhớ làm việc ≈ 20 byte/khung).
const LIMITER_BLOCK: usize = 1 << 18;

#[cfg(test)]
mod tests {
    use super::*;
    use crate::trim::testutil::*;

    fn rms(buf: &AudioBuffer, from_s: f32, to_s: f32) -> f32 {
        let a = (from_s * SAMPLE_RATE as f32) as usize * CHANNELS;
        let b = (to_s * SAMPLE_RATE as f32) as usize * CHANNELS;
        let s = &buf.samples()[a..b];
        (s.iter().map(|x| x * x).sum::<f32>() / s.len() as f32).sqrt()
    }

    #[test]
    fn highpass_cuts_lows_keeps_mids() {
        let mut low = tone(30.0, 1.0, 0.5);
        let mut mid = tone(1000.0, 1.0, 0.5);
        let mut eq = Eq { bands: vec![Biquad::highpass(80.0, 0.707)] };
        eq.process(&mut low).unwrap();
        eq.process(&mut mid).unwrap();
        let (rl, rm) = (rms(&low, 0.5, 1.0), rms(&mid, 0.5, 1.0));
        let ref_rms = 0.5 / 2f32.sqrt();
        assert!(rl < ref_rms * 0.25, "30 Hz còn {rl}");
        assert!((rm / ref_rms - 1.0).abs() < 0.05, "1 kHz còn {rm}");
    }

    #[test]
    fn peaking_boosts_by_gain() {
        let mut a = tone(3000.0, 1.0, 0.1);
        let mut eq = Eq { bands: vec![Biquad::peaking(3000.0, 1.0, 6.0)] };
        eq.process(&mut a).unwrap();
        let ratio = rms(&a, 0.5, 1.0) / (0.1 / 2f32.sqrt());
        assert!((ratio - 2.0).abs() < 0.1, "tăng {ratio}x, kỳ vọng ≈2x (+6 dB)");
    }

    #[test]
    fn shelves_have_expected_gain() {
        let mut lo = tone(50.0, 1.0, 0.1);
        Eq { bands: vec![Biquad::low_shelf(200.0, 6.0)] }.process(&mut lo).unwrap();
        let r_lo = rms(&lo, 0.5, 1.0) / (0.1 / 2f32.sqrt());
        assert!((r_lo - 2.0).abs() < 0.15, "low shelf {r_lo}");

        let mut hi = tone(15000.0, 1.0, 0.1);
        Eq { bands: vec![Biquad::high_shelf(8000.0, -6.0)] }.process(&mut hi).unwrap();
        let r_hi = rms(&hi, 0.5, 1.0) / (0.1 / 2f32.sqrt());
        assert!((r_hi - 0.5).abs() < 0.05, "high shelf {r_hi}");
    }

    #[test]
    fn compressor_reduces_loud_steady_tone() {
        // -0,9 dBFS, ngưỡng -18, tỉ lệ 4:1, không knee → giảm ≈ 12,8 dB → biên độ ≈ 0,21.
        let mut a = tone(440.0, 2.0, 0.9);
        let mut c = Compressor::new(-18.0, 4.0, 5.0, 100.0, 0.0, 0.0);
        c.process(&mut a).unwrap();
        let tail = a.slice(SAMPLE_RATE as usize, a.frames());
        assert!((0.15..0.32).contains(&tail.peak()), "đỉnh = {}", tail.peak());
    }

    #[test]
    fn compressor_leaves_quiet_signal_alone() {
        let a = tone(440.0, 1.0, 0.02); // -34 dBFS, dưới ngưỡng
        let mut b = a.clone();
        Compressor::new(-18.0, 4.0, 5.0, 100.0, 0.0, 0.0).process(&mut b).unwrap();
        assert!((b.peak() - a.peak()).abs() < 1e-4);
    }

    #[test]
    fn compressor_makeup_applies() {
        let mut a = tone(440.0, 1.0, 0.02);
        Compressor::new(-18.0, 4.0, 5.0, 100.0, 0.0, 6.0).process(&mut a).unwrap();
        assert!((a.peak() / 0.02 - 2.0).abs() < 0.02);
    }

    #[test]
    fn limiter_enforces_ceiling() {
        let mut a = concat(&[&tone(300.0, 0.5, 0.1), &tone(300.0, 0.5, 1.5), &tone(300.0, 0.5, 0.1)]);
        let mut l = Limiter::new(-1.0);
        l.process(&mut a).unwrap();
        let ceiling = db_to_gain(-1.0);
        assert!(a.peak() <= ceiling + 1e-4, "đỉnh {} > trần {}", a.peak(), ceiling);
        // đoạn nhỏ ở xa chỗ vượt vẫn nguyên
        let quiet = a.slice(0, SAMPLE_RATE as usize / 4);
        assert!((quiet.peak() - 0.1).abs() < 1e-3);
    }

    #[test]
    fn limiter_bypasses_when_under_ceiling() {
        let a = tone(300.0, 0.5, 0.3);
        let mut b = a.clone();
        Limiter::new(-1.0).process(&mut b).unwrap();
        assert_eq!(a, b);
    }

    #[test]
    fn limiter_single_spike_at_edges() {
        let mut v = vec![0.0f32; 2000];
        v[0] = 2.0;
        v[1] = 2.0;
        v[1998] = -3.0;
        v[1999] = -3.0;
        let mut a = AudioBuffer::from_interleaved(v).unwrap();
        Limiter::new(-1.0).process(&mut a).unwrap();
        assert!(a.peak() <= db_to_gain(-1.0) + 1e-4, "đỉnh {}", a.peak());
    }

    #[test]
    fn eq_in_chunks_equals_whole_buffer() {
        let a = tone(440.0, 1.0, 0.4);
        let mut whole = a.clone();
        Eq::voice_preset().process(&mut whole).unwrap();

        let n = a.frames() / 3;
        let mut eq = Eq::voice_preset();
        let (mut p1, mut p2) = (a.slice(0, n), a.slice(n, a.frames()));
        eq.process(&mut p1).unwrap();
        eq.process(&mut p2).unwrap();
        let mut joined = p1.samples().to_vec();
        joined.extend_from_slice(p2.samples());
        assert_eq!(joined, whole.samples(), "xử lý theo đoạn phải ra đúng bản xử lý một lần");
    }
}
