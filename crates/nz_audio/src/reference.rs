//! Bản cài đặt GỐC (trước khi giảm RAM) của cắt lặng, limiter và ducking, giữ lại làm chuẩn so sánh:
//! các bản mới (tại chỗ / theo khối) phải ra kết quả trùng (cắt lặng, ducking: từng bit; limiter: ≤ 1e-6).

use crate::trim::{window_db, TrimOptions, TrimReport, WINDOW_FRAMES};
use crate::ducking::{DuckOptions, DuckReport};
use nz_core::audio::{db_to_gain, CHANNELS, SAMPLE_RATE};
use nz_core::{AudioBuffer, Error, Result, Time};
use std::collections::VecDeque;

fn ms_to_frames(ms: u32) -> usize {
    ms as usize * SAMPLE_RATE as usize / 1000
}

fn frame_time(f: usize) -> Time {
    Time::from_micros((f as i128 * 1_000_000 / SAMPLE_RATE as i128) as i64)
}

const SPLICE_MS: u32 = 5;

fn win_count(ms: f32) -> usize {
    (ms.max(0.0) as f64 * SAMPLE_RATE as f64 / 1000.0 / WINDOW_FRAMES as f64).round() as usize
}

fn time_const(ms: f32) -> f64 {
    let s = (ms.max(0.01) as f64) / 1000.0;
    (-1.0 / (s * SAMPLE_RATE as f64)).exp()
}

pub fn trim_silence_reference(buf: &AudioBuffer, opts: &TrimOptions) -> (AudioBuffer, TrimReport) {
    let frames = buf.frames();
    let unchanged = |speech_found| {
        (
            buf.clone(),
            TrimReport { original_frames: frames, kept_frames: frames, removed: vec![], speech_found },
        )
    };

    let voiced: Vec<bool> = window_db(buf).iter().map(|d| *d > opts.threshold_db).collect();
    let (first, last) = match (voiced.iter().position(|v| *v), voiced.iter().rposition(|v| *v)) {
        (Some(a), Some(b)) => (a, b),
        _ => return unchanged(false),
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
        return unchanged(true);
    }

    let src = buf.samples();
    let xf = ms_to_frames(SPLICE_MS);
    let mut out: Vec<f32> = Vec::with_capacity(src.len());
    let mut cursor = 0usize;
    let mut head_cut = false;
    let mut tail_cut = false;
    for &(a, b) in &removed {
        if a == 0 {
            head_cut = true;
            cursor = b;
        } else if b >= frames {
            tail_cut = true;
            out.extend_from_slice(&src[cursor * CHANNELS..a * CHANNELS]);
            cursor = frames;
        } else {
            // Mối nối giữa: trộn chéo `n` khung cuối trước chỗ cắt với `n` khung cuối của đoạn bị bỏ,
            // kết thúc đúng bằng mẫu `b - 1` nên nối tiếp liền mạch với mẫu `b` (không tiếng tách).
            let n = xf.min(a - cursor).min(b - a);
            out.extend_from_slice(&src[cursor * CHANNELS..(a - n) * CHANNELS]);
            for i in 0..n {
                let t = (i + 1) as f32 / n as f32;
                for c in 0..CHANNELS {
                    let x = src[(a - n + i) * CHANNELS + c];
                    let y = src[(b - n + i) * CHANNELS + c];
                    out.push(x * (1.0 - t) + y * t);
                }
            }
            cursor = b;
        }
    }
    out.extend_from_slice(&src[cursor * CHANNELS..]);
    // Đầu/cuối bị cắt giữa chừng: vào/ra mờ ngắn để không có bước nhảy biên độ.
    let total = out.len() / CHANNELS;
    let n = xf.min(total / 2);
    for i in 0..n {
        let g = (i + 1) as f32 / (n + 1) as f32;
        for c in 0..CHANNELS {
            if head_cut {
                out[i * CHANNELS + c] *= g;
            }
            if tail_cut {
                out[(total - 1 - i) * CHANNELS + c] *= g;
            }
        }
    }

    let audio = AudioBuffer::from_interleaved(out).expect("giữ nguyên số mẫu chẵn");
    let report = TrimReport {
        original_frames: frames,
        kept_frames: audio.frames(),
        removed: removed.iter().map(|&(a, b)| (frame_time(a), frame_time(b))).collect(),
        speech_found: true,
    };
    (audio, report)
}


/// Limiter gốc: `g`, `m`, `prefix` đều dài bằng cả file.
pub fn limiter_reference(ceiling_db: f32, lookahead_ms: f32, audio: &mut AudioBuffer) {
        let ceiling = db_to_gain(ceiling_db);
        let n = audio.frames();
        if n == 0 || audio.peak() <= ceiling {
            return;
        }
        let la = ((lookahead_ms.max(0.1) / 1000.0) * SAMPLE_RATE as f32) as usize;
        let la = la.max(1);

        // g[i]: hệ số tối đa được phép tại khung i.
        let g: Vec<f32> = audio
            .samples()
            .chunks_exact(CHANNELS)
            .map(|f| {
                let p = f[0].abs().max(f[1].abs());
                if p > ceiling {
                    ceiling / p
                } else {
                    1.0
                }
            })
            .collect();

        // m[k] = min g trong cửa sổ rộng `la` (đệm 1.0 hai đầu), rồi s[i] = trung bình `la` giá trị m
        // bao trùm i  →  s[i] ≤ g[i] và đường cong trơn (không méo răng cưa).
        let pad = la - 1;
        let total = n + 2 * pad;
        let at = |k: usize| if k < pad || k >= pad + n { 1.0f32 } else { g[k - pad] };
        let mut m: Vec<f32> = Vec::with_capacity(n + pad);
        let mut dq: VecDeque<(usize, f32)> = VecDeque::new();
        for k in 0..total {
            let v = at(k);
            while dq.back().is_some_and(|&(_, x)| x >= v) {
                dq.pop_back();
            }
            dq.push_back((k, v));
            if k + 1 >= la {
                let start = k + 1 - la;
                while dq.front().is_some_and(|&(i, _)| i < start) {
                    dq.pop_front();
                }
                m.push(dq.front().map(|&(_, x)| x).unwrap_or(1.0));
            }
        }
        // m.len() = total - la + 1 = n + pad
        let mut prefix: Vec<f64> = Vec::with_capacity(m.len() + 1);
        prefix.push(0.0);
        for v in &m {
            prefix.push(prefix.last().copied().unwrap_or(0.0) + *v as f64);
        }
        for (i, frame) in audio.samples_mut().chunks_exact_mut(CHANNELS).enumerate() {
            let s = ((prefix[i + la] - prefix[i]) / la as f64) as f32;
            frame[0] *= s;
            frame[1] *= s;
        }
}

pub fn mix_with_ducking_reference(voice: &AudioBuffer, bgm: &AudioBuffer, opts: &DuckOptions) -> Result<(AudioBuffer, DuckReport)> {
    if opts.duck_db > 0.0 {
        return Err(Error::invalid("duck_db", "phải ≤ 0 (hạ nhạc, không phải tăng)"));
    }
    let n = voice.frames();
    if n == 0 || bgm.is_empty() {
        return Ok((voice.clone(), DuckReport::default()));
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
    let (v, b) = (voice.samples(), bgm.samples());
    let mut out = Vec::with_capacity(v.len());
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
            out.push(v[f * CHANNELS + ch] + m);
        }
    }

    let report = DuckReport {
        ducked_seconds: ducked_wins as f64 * WINDOW_FRAMES as f64 / SAMPLE_RATE as f64,
        voiced_ratio,
    };
    Ok((AudioBuffer::from_interleaved(out)?, report))
}


#[cfg(test)]
mod equivalence {
    use super::*;
    use crate::{mix_with_ducking_in_place, trim_silence_in_place, Limiter};
    use nz_core::AudioFilter;

    /// Giọng giả: các đoạn tiếng (biên độ ngẫu nhiên) xen kẽ lặng dài ngắn khác nhau, có thể bắt đầu/kết thúc bằng lặng.
    fn speech_like(seed: u64, secs: f32, loud: f32) -> AudioBuffer {
        let mut x = seed.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
        let mut next = move || {
            x = x.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
            ((x >> 33) as f32) / (u32::MAX >> 1) as f32 // 0..1
        };
        let total = (SAMPLE_RATE as f32 * secs) as usize;
        let mut mono = Vec::with_capacity(total);
        let mut voiced = next() > 0.5;
        while mono.len() < total {
            let len = ((0.1 + next() * 1.4) * SAMPLE_RATE as f32) as usize;
            let amp = loud * (0.2 + 0.8 * next());
            let f0 = 120.0 + 300.0 * next();
            let start = mono.len();
            for i in 0..len.min(total - mono.len()) {
                let t = (start + i) as f32 / SAMPLE_RATE as f32;
                mono.push(if voiced { amp * (2.0 * std::f32::consts::PI * f0 * t).sin() } else { 0.0 });
            }
            voiced = !voiced;
        }
        AudioBuffer::from_mono(&mono)
    }

    #[test]
    fn trim_in_place_is_bit_identical_to_reference() {
        let opts = [
            TrimOptions::default(),
            TrimOptions { max_gap_ms: None, ..Default::default() },
            TrimOptions { threshold_db: -30.0, min_silence_ms: 100, pad_ms: 20, max_gap_ms: Some(120) },
        ];
        for seed in 1..=8u64 {
            let a = speech_like(seed, 6.0 + seed as f32, 0.4);
            for o in &opts {
                let (want, want_rep) = trim_silence_reference(&a, o);
                let mut got = a.clone();
                let rep = trim_silence_in_place(&mut got, o);
                assert_eq!(got.samples(), want.samples(), "seed {seed} {o:?}");
                assert_eq!(rep, want_rep, "seed {seed} {o:?}");
            }
        }
        // im lặng toàn phần và rỗng: không đổi.
        for a in [AudioBuffer::silence(48_000), AudioBuffer::new()] {
            let mut got = a.clone();
            assert_eq!(trim_silence_in_place(&mut got, &TrimOptions::default()), trim_silence_reference(&a, &TrimOptions::default()).1);
            assert_eq!(got, a);
        }
    }

    #[test]
    fn limiter_blocks_match_reference_within_1e6() {
        // Nhiều lần vượt trần, đỉnh gần biên khối (khối = 2^18 khung ≈ 5,5 s) và hai đầu file.
        for (seed, secs) in [(1u64, 0.2f32), (2, 3.0), (3, 12.0), (4, 17.3)] {
            let mut a = speech_like(seed, secs, 1.6);
            let n = a.frames();
            for f in [0, 1, n / 2, (1 << 18) - 1, 1 << 18, (1 << 18) + 1, n - 1] {
                if f < n {
                    a.samples_mut()[f * CHANNELS] = 1.9;
                }
            }
            let mut want = a.clone();
            limiter_reference(-1.5, 5.0, &mut want);
            let mut got = a.clone();
            Limiter::new(-1.5).process(&mut got).unwrap();
            let worst = got.samples().iter().zip(want.samples()).fold(0.0f32, |m, (x, y)| m.max((x - y).abs()));
            assert!(worst <= 1e-6, "seed {seed}: lệch tối đa {worst}");
            assert!(got.peak() <= db_to_gain(-1.5) + 1e-6, "đỉnh {}", got.peak());
        }
    }

    #[test]
    fn limiter_noop_when_under_ceiling() {
        let a = speech_like(9, 2.0, 0.3);
        let mut got = a.clone();
        Limiter::new(-1.5).process(&mut got).unwrap();
        assert_eq!(got, a);
    }

    #[test]
    fn ducking_in_place_is_bit_identical_to_reference() {
        let voice = speech_like(5, 9.0, 0.5);
        let bgm = speech_like(6, 2.5, 0.4); // ngắn hơn giọng → lặp
        for o in [DuckOptions::default(), DuckOptions { loop_bgm: false, bgm_gain_db: -6.0, ..Default::default() }] {
            let (want, want_rep) = mix_with_ducking_reference(&voice, &bgm, &o).unwrap();
            let mut got = voice.clone();
            let rep = mix_with_ducking_in_place(&mut got, &bgm, &o).unwrap();
            assert_eq!(got.samples(), want.samples());
            assert_eq!(rep, want_rep);
            // Bản bọc `mix_with_ducking` vẫn giữ nguyên giọng gốc.
            let (wrapped, _) = crate::mix_with_ducking(&voice, &bgm, &o).unwrap();
            assert_eq!(wrapped.samples(), want.samples());
        }
        // Nhạc rỗng: không đổi gì.
        let mut got = voice.clone();
        let rep = mix_with_ducking_in_place(&mut got, &AudioBuffer::new(), &DuckOptions::default()).unwrap();
        assert_eq!((got, rep), (voice.clone(), DuckReport::default()));
    }

    #[test]
    fn voice_polish_in_place_equals_voice_polish() {
        let a = speech_like(7, 10.0, 0.5);
        let (out, rep) = crate::voice_polish(&a, &crate::PolishOptions::default()).unwrap();
        let mut b = a.clone();
        let rep2 = crate::voice_polish_in_place(&mut b, &crate::PolishOptions::default()).unwrap();
        assert_eq!(b, out);
        assert_eq!((rep.input_duration, rep.output_duration, rep.gain_db), (rep2.input_duration, rep2.output_duration, rep2.gain_db));
        assert_eq!(rep.trim, rep2.trim);
    }
}
