//! Trộn nhạc nền với giọng đọc và tự hạ nhạc khi có tiếng nói (auto-ducking).
//! Xử lý ngoại tuyến nên có thể "nhìn trước": nhạc bắt đầu hạ TRƯỚC khi giọng vào, không bị lấn câu đầu.

use crate::trim::{window_db, WINDOW_FRAMES};
use nz_core::audio::{db_to_gain, CHANNELS, SAMPLE_RATE};
use nz_core::{AudioBuffer, Error, Result};

#[derive(Clone, Debug)]
pub struct DuckOptions {
    /// Mức hạ nhạc khi có giọng (dB, âm). Ví dụ -14.
    pub duck_db: f32,
    /// Giọng trên ngưỡng này (dBFS, RMS 10 ms) mới tính là đang nói.
    pub threshold_db: f32,
    /// Thời gian hạ nhạc xuống mức duck.
    pub attack_ms: f32,
    /// Thời gian nhạc trở lại mức gốc sau khi giọng dứt.
    pub release_ms: f32,
    /// Giữ nhạc ở mức hạ thêm chừng này sau tiếng cuối, để quãng nghỉ giữa các từ không làm nhạc "nhấp nhô".
    pub hold_ms: f32,
    /// Bắt đầu hạ sớm hơn lúc giọng vào chừng này.
    pub lookahead_ms: f32,
    /// Âm lượng nền chung của nhạc (dB), áp trước ducking. Ví dụ -6.
    pub bgm_gain_db: f32,
    /// Nhạc ngắn hơn giọng thì lặp lại; tắt thì hết nhạc là im.
    pub loop_bgm: bool,
}

impl Default for DuckOptions {
    fn default() -> Self {
        DuckOptions {
            duck_db: -14.0,
            threshold_db: -45.0,
            attack_ms: 60.0,
            release_ms: 500.0,
            hold_ms: 250.0,
            lookahead_ms: 100.0,
            bgm_gain_db: 0.0,
            loop_bgm: true,
        }
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct DuckReport {
    /// Số giây nhạc ở trạng thái bị hạ.
    pub ducked_seconds: f64,
    /// Giọng có tiếng ở bao nhiêu phần thời lượng (0..1).
    pub voiced_ratio: f64,
}

fn win_count(ms: f32) -> usize {
    (ms.max(0.0) as f64 * SAMPLE_RATE as f64 / 1000.0 / WINDOW_FRAMES as f64).round() as usize
}

fn time_const(ms: f32) -> f64 {
    let s = (ms.max(0.01) as f64) / 1000.0;
    (-1.0 / (s * SAMPLE_RATE as f64)).exp()
}

/// Trả về `voice + nhạc_đã_hạ`. Độ dài kết quả = độ dài giọng. Có thể vượt ±1.0: đưa qua `Limiter` sau đó.
pub fn mix_with_ducking(voice: &AudioBuffer, bgm: &AudioBuffer, opts: &DuckOptions) -> Result<(AudioBuffer, DuckReport)> {
    let mut mixed = voice.clone();
    let report = mix_with_ducking_in_place(&mut mixed, bgm, opts)?;
    Ok((mixed, report))
}

/// Như `mix_with_ducking` nhưng cộng nhạc thẳng vào `voice` (không cấp phát thêm một bộ đệm dài bằng cả giọng).
pub fn mix_with_ducking_in_place(voice: &mut AudioBuffer, bgm: &AudioBuffer, opts: &DuckOptions) -> Result<DuckReport> {
    if opts.duck_db > 0.0 {
        return Err(Error::invalid("duck_db", "phải ≤ 0 (hạ nhạc, không phải tăng)"));
    }
    let n = voice.frames();
    if n == 0 || bgm.is_empty() {
        return Ok(DuckReport::default());
    }

    // 1. Cửa sổ 10 ms nào có giọng.
    let voiced: Vec<bool> = window_db(voice).iter().map(|d| *d > opts.threshold_db).collect();
    let nw = voiced.len();
    let voiced_ratio = voiced.iter().filter(|v| **v).count() as f64 / nw.max(1) as f64;

    // 2. Mở rộng: giữ sau (hold) và nhìn trước (lookahead) — dùng tổng cộng dồn để O(n).
    let (hold, look) = (win_count(opts.hold_ms), win_count(opts.lookahead_ms));
    let mut prefix = Vec::with_capacity(nw + 1);
    prefix.push(0u32);
    for v in &voiced {
        prefix.push(prefix.last().copied().unwrap_or(0) + u32::from(*v));
    }
    let duck_win: Vec<bool> = (0..nw)
        .map(|i| {
            let lo = i.saturating_sub(hold);
            let hi = (i + look + 1).min(nw);
            prefix[hi] - prefix[lo] > 0
        })
        .collect();
    let ducked_wins = duck_win.iter().filter(|d| **d).count();

    // 3. Đường cong gain làm mượt theo từng mẫu (miền dB), rồi trộn.
    let (att, rel) = (time_const(opts.attack_ms), time_const(opts.release_ms));
    let base = opts.bgm_gain_db;
    let mut g_db: f64 = if duck_win[0] { opts.duck_db as f64 } else { 0.0 };
    let bf = bgm.frames();
    let b = bgm.samples();
    let v = voice.samples_mut();
    // INFINITY (không phải NaN) để lần lặp đầu tiên chắc chắn tính gain: so sánh với NaN luôn sai.
    let mut last_g_db = f64::INFINITY;
    let mut gain = 1.0f32;
    for f in 0..n {
        let target = if duck_win[(f / WINDOW_FRAMES).min(nw - 1)] { opts.duck_db as f64 } else { 0.0 };
        let coef = if target < g_db { att } else { rel };
        g_db = coef * g_db + (1.0 - coef) * target;
        if (g_db - last_g_db).abs() > 0.001 {
            gain = db_to_gain(g_db as f32 + base);
            last_g_db = g_db;
        }
        let bi = if opts.loop_bgm { Some(f % bf) } else { (f < bf).then_some(f) };
        for ch in 0..CHANNELS {
            let m = bi.map_or(0.0, |i| b[i * CHANNELS + ch] * gain);
            v[f * CHANNELS + ch] += m;
        }
    }

    let report = DuckReport {
        ducked_seconds: ducked_wins as f64 * WINDOW_FRAMES as f64 / SAMPLE_RATE as f64,
        voiced_ratio,
    };
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::trim::testutil::*;

    /// RMS của (kết quả − giọng) = riêng phần nhạc, trong khoảng [from, to] giây.
    fn bgm_rms(mix: &AudioBuffer, voice: &AudioBuffer, from: f32, to: f32) -> f32 {
        let a = (from * SAMPLE_RATE as f32) as usize * CHANNELS;
        let b = (to * SAMPLE_RATE as f32) as usize * CHANNELS;
        let d: Vec<f32> = mix.samples()[a..b].iter().zip(&voice.samples()[a..b]).map(|(m, v)| m - v).collect();
        (d.iter().map(|x| x * x).sum::<f32>() / d.len() as f32).sqrt()
    }

    fn scene() -> (AudioBuffer, AudioBuffer) {
        // Giọng nói trong giây 1..2 của 5 s; nhạc 220 Hz liên tục.
        // (Giọng dứt lúc 2,0 s + giữ 0,25 s; release τ = 0,5 s nên cần ~2 s mới hồi đủ.)
        let voice = concat(&[&silence(1.0), &tone(300.0, 1.0, 0.4), &silence(3.0)]);
        let bgm = tone(220.0, 5.0, 0.3);
        (voice, bgm)
    }

    #[test]
    fn music_is_ducked_during_voice_and_recovers() {
        let (voice, bgm) = scene();
        let (mix, rep) = mix_with_ducking(&voice, &bgm, &DuckOptions::default()).unwrap();
        let full = 0.3 / 2f32.sqrt();
        let before = bgm_rms(&mix, &voice, 0.1, 0.5); // xa trước giọng: nguyên
        let during = bgm_rms(&mix, &voice, 1.3, 1.9); // đang nói: hạ -14 dB
        let after = bgm_rms(&mix, &voice, 4.5, 5.0); // đã hồi: nguyên
        assert!((before / full - 1.0).abs() < 0.03, "trước: {before}");
        assert!((during / full - db_to_gain(-14.0)).abs() < 0.03, "trong: {}", during / full);
        assert!((after / full - 1.0).abs() < 0.03, "sau: {after}");
        assert!((rep.voiced_ratio - 0.2).abs() < 0.02);
    }

    #[test]
    fn lookahead_ducks_before_voice_onset() {
        let (voice, bgm) = scene();
        let (mix, _) = mix_with_ducking(&voice, &bgm, &DuckOptions::default()).unwrap();
        let full = 0.3 / 2f32.sqrt();
        // 0,05 s trước khi giọng vào, nhạc đã bắt đầu hạ rõ rệt
        let pre_onset = bgm_rms(&mix, &voice, 0.95, 1.0);
        assert!(pre_onset < full * 0.9, "chưa hạ: {}", pre_onset / full);
    }

    #[test]
    fn hold_bridges_short_gaps_between_words() {
        // Hai từ cách nhau 150 ms: nhạc không được bật lại giữa chừng.
        let voice = concat(&[&silence(0.5), &tone(300.0, 0.5, 0.4), &silence(0.15), &tone(300.0, 0.5, 0.4), &silence(1.0)]);
        let bgm = tone(220.0, 2.65, 0.3);
        let (mix, _) = mix_with_ducking(&voice, &bgm, &DuckOptions::default()).unwrap();
        let full = 0.3 / 2f32.sqrt();
        let gap = bgm_rms(&mix, &voice, 1.02, 1.12);
        assert!(gap < full * 0.3, "nhạc nhấp nhô: {}", gap / full);
    }

    #[test]
    fn short_bgm_loops_and_can_be_disabled() {
        let voice = tone(300.0, 2.0, 0.1);
        let bgm = tone(220.0, 0.5, 0.2);
        let (looped, _) = mix_with_ducking(&voice, &bgm, &DuckOptions::default()).unwrap();
        assert_eq!(looped.frames(), voice.frames());
        assert!(bgm_rms(&looped, &voice, 1.5, 2.0) > 0.01);
        let (once, _) = mix_with_ducking(&voice, &bgm, &DuckOptions { loop_bgm: false, ..Default::default() }).unwrap();
        assert!(bgm_rms(&once, &voice, 1.5, 2.0) < 1e-6);
    }

    #[test]
    fn bgm_gain_applies_before_ducking() {
        let voice = silence(2.0);
        let bgm = tone(220.0, 2.0, 0.4);
        let opts = DuckOptions { bgm_gain_db: -6.0, ..Default::default() };
        let (mix, rep) = mix_with_ducking(&voice, &bgm, &opts).unwrap();
        assert_eq!(rep.voiced_ratio, 0.0);
        assert!((mix.peak() / 0.4 - db_to_gain(-6.0)).abs() < 0.01);
    }

    #[test]
    fn positive_duck_is_rejected_and_empty_bgm_passthrough() {
        let (voice, bgm) = scene();
        assert!(mix_with_ducking(&voice, &bgm, &DuckOptions { duck_db: 3.0, ..Default::default() }).is_err());
        let (m, _) = mix_with_ducking(&voice, &AudioBuffer::new(), &DuckOptions::default()).unwrap();
        assert_eq!(m, voice);
    }
}
