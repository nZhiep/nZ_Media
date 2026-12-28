//! Energy-, adaptive-, and bandpass-filtered lip-sync analyzer for `nz_animation`
//! (ANIMATION_DESIGN.md 0.2 / ROADMAP_ANIMATION.md A2).
//!
//! Operates directly on an immutable interleaved stereo 48 kHz `&[f32]` buffer
//! without copying audio samples.

use std::collections::VecDeque;
use std::f64::consts::{FRAC_1_SQRT_2, PI};

const SAMPLE_RATE: i64 = 48_000;
const HOP_FRAMES: usize = 480; // 10 ms at 48 kHz; centered 20 ms window = 2 * HOP_FRAMES = 960 frames

const DB_FLOOR: f64 = -96.0;
const RMS_FLOOR: f64 = 1.584_893_192_461_113_4e-5; // 10^(-96 / 20)
const ABS_OPEN_MIN_DB: f64 = -50.0;
const CONTINUOUS_SPEECH_FLOOR_DB: f64 = -34.0;
const CONTINUOUS_SYNTH_NOISE_DB: f64 = -45.0;
const MIN_ACTIVE_SNR_DB: f64 = 6.0;
const MIN_HOLD_STEPS: usize = 3; // 30 ms minimum hold before stepping down or re-opening
const ADAPTIVE_RADIUS_STEPS: usize = 35; // ±350 ms local energy envelope

const BANDPASS_LOW_HZ: f64 = 300.0;
const BANDPASS_HIGH_HZ: f64 = 2_500.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Shape {
    Closed,
    Half,
    Open,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Energy,
    Adaptive,
    Filtered,
}

#[derive(Debug, Clone, Copy)]
struct Thresholds {
    half_open: f64,
    half_close: f64,
    open_open: f64,
    open_close: f64,
}

/// Analyzes interleaved stereo 48 kHz `samples` within `[start_us, end_us)` and
/// returns strictly ascending state-change events `(time_us, shape)` in absolute microseconds.
///
/// - Does not copy `samples`; scans the clamped analysis slice once in streaming fashion.
/// - Pure silence and steady low-level noise never open the mouth (returns empty `Vec`).
/// - Always forces `Shape::Closed` at the end of the clamped dialogue window if still open.
pub fn analyze(samples: &[f32], start_us: i64, end_us: i64, mode: Mode) -> Vec<(i64, Shape)> {
    let total_frames = samples.len() / 2;
    if total_frames == 0 || end_us <= start_us || end_us <= 0 {
        return Vec::new();
    }

    let eff_start_us = start_us.max(0);
    let start_frame = us_to_frame(eff_start_us, total_frames);
    let end_frame = us_to_frame(end_us, total_frames);
    if end_frame <= start_frame {
        return Vec::new();
    }

    let eff_end_us = if end_frame < total_frames {
        end_us
    } else {
        end_us.min(frame_to_us(total_frames))
    };

    // Single streaming pass into non-overlapping 10 ms (480-frame) energy blocks.
    let (block_sum_sq, block_counts) = accumulate_blocks(samples, start_frame, end_frame, mode);
    let num_windows = block_counts.len();
    if num_windows == 0 {
        return Vec::new();
    }

    // Build 20 ms (960-frame) centered window RMS dB values at 10 ms hops.
    // Window `k` is centered at `start_frame + k * HOP_FRAMES`:
    // - k == 0 covers [start_frame, start_frame + 480) (block 0)
    // - k >= 1 covers [center - 480, center + 480) (block k - 1 + block k)
    let mut db_values = Vec::with_capacity(num_windows);
    for k in 0..num_windows {
        let (sum_sq, frames) = if k == 0 {
            (block_sum_sq[0], block_counts[0])
        } else {
            (
                block_sum_sq[k - 1] + block_sum_sq[k],
                block_counts[k - 1] + block_counts[k],
            )
        };
        let rms = if frames > 0 {
            (sum_sq / (2.0 * frames as f64)).sqrt()
        } else {
            0.0
        };
        db_values.push(rms_to_db(rms));
    }

    // Estimate global noise floor and active speech level.
    let mut sorted = db_values.clone();
    sorted.sort_by(f64::total_cmp);

    // Short lead-in/out silence need not occupy a full fifth of a spoken clip.
    // Cap a high percentile floor so sustained vowels are not classified as noise.
    let noise_db = if percentile_sorted(&sorted, 0.20) > CONTINUOUS_SPEECH_FLOOR_DB {
        CONTINUOUS_SYNTH_NOISE_DB
    } else {
        percentile_sorted(&sorted, 0.20)
    };

    let active_gate = (noise_db + MIN_ACTIVE_SNR_DB).max(ABS_OPEN_MIN_DB);
    let mut active_db: Vec<f64> = db_values
        .iter()
        .copied()
        .filter(|&d| d >= active_gate)
        .collect();

    let min_active = if num_windows >= 3 { 2 } else { 1 };
    if active_db.len() < min_active {
        return Vec::new();
    }
    active_db.sort_by(f64::total_cmp);
    let global_speech_db = percentile_sorted(&active_db, 0.75);

    // Build per-window thresholds according to mode.
    let thresholds: Vec<Thresholds> = match mode {
        Mode::Energy => {
            let th = compute_energy_thresholds(noise_db, global_speech_db);
            vec![th; num_windows]
        }
        Mode::Adaptive | Mode::Filtered => {
            let local_peaks = local_sustained_peak(&db_values, ADAPTIVE_RADIUS_STEPS);
            let min_local_speech = (noise_db + 8.0).max(ABS_OPEN_MIN_DB + 4.0);
            local_peaks
                .into_iter()
                .map(|pk| {
                    let local_speech =
                        pk.clamp(min_local_speech, global_speech_db.max(min_local_speech));
                    compute_adaptive_thresholds(noise_db, local_speech)
                })
                .collect()
        }
    };

    // Hysteresis + hold + 1-step deglitch state machine.
    let mut events: Vec<(i64, Shape)> = Vec::new();
    let mut state = Shape::Closed;
    let mut hold_steps: usize = MIN_HOLD_STEPS;

    for k in 0..num_windows {
        let desired = classify_with_hysteresis(state, db_values[k], thresholds[k]);
        if desired == state {
            hold_steps = hold_steps.saturating_add(1);
            continue;
        }

        let cur_rank = shape_rank(state);
        let des_rank = shape_rank(desired);
        let transition_allowed = if des_rank > cur_rank {
            // Opening from Closed respects hold time; upgrading Half -> Open happens immediately.
            let hold_ok = state != Shape::Closed || hold_steps >= MIN_HOLD_STEPS;
            let confirmed = if k + 1 < num_windows {
                let next_desired =
                    classify_with_hysteresis(state, db_values[k + 1], thresholds[k + 1]);
                shape_rank(next_desired) > cur_rank
            } else {
                true
            };
            hold_ok && confirmed
        } else {
            // Stepping down requires minimum hold plus 1-step confirmation to suppress chatter.
            let hold_ok = hold_steps >= MIN_HOLD_STEPS;
            let confirmed = if k + 1 < num_windows {
                let next_desired =
                    classify_with_hysteresis(state, db_values[k + 1], thresholds[k + 1]);
                shape_rank(next_desired) < cur_rank
            } else {
                true
            };
            hold_ok && confirmed
        };

        if transition_allowed {
            let t_us = frame_to_us(start_frame + k * HOP_FRAMES).max(eff_start_us);
            if t_us < eff_end_us {
                events.push((t_us, desired));
                state = desired;
                hold_steps = 1;
            }
        } else {
            hold_steps = hold_steps.saturating_add(1);
        }
    }

    if state != Shape::Closed {
        events.push((eff_end_us, Shape::Closed));
    }

    events
}

fn accumulate_blocks(
    samples: &[f32],
    start_frame: usize,
    end_frame: usize,
    mode: Mode,
) -> (Vec<f64>, Vec<usize>) {
    let span = end_frame - start_frame;
    let num_blocks = span.div_ceil(HOP_FRAMES);
    let mut sum_sq = vec![0.0_f64; num_blocks];
    let mut counts = vec![0_usize; num_blocks];

    let mut filter = match mode {
        Mode::Filtered => Some(StereoBandpass::new(
            SAMPLE_RATE as f64,
            BANDPASS_LOW_HZ,
            BANDPASS_HIGH_HZ,
        )),
        Mode::Energy | Mode::Adaptive => None,
    };

    for rel in 0..span {
        let base = (start_frame + rel) * 2;
        let raw_l = samples[base];
        let raw_r = samples[base + 1];
        let mut l = if raw_l.is_finite() {
            f64::from(raw_l)
        } else {
            0.0
        };
        let mut r = if raw_r.is_finite() {
            f64::from(raw_r)
        } else {
            0.0
        };

        if let Some(bp) = filter.as_mut() {
            let (fl, fr) = bp.process(l, r);
            l = fl;
            r = fr;
        }

        let b = rel / HOP_FRAMES;
        sum_sq[b] += l * l + r * r;
        counts[b] += 1;
    }

    (sum_sq, counts)
}

fn compute_energy_thresholds(noise_db: f64, speech_db: f64) -> Thresholds {
    let base_floor = (noise_db + 7.0).max(ABS_OPEN_MIN_DB);
    let half_open = (speech_db - 18.0)
        .max(base_floor)
        .min(speech_db - 2.0)
        .max(ABS_OPEN_MIN_DB);
    let half_close = (half_open - 4.0).max(noise_db + 3.0).min(half_open - 1.5);

    let open_open = (speech_db - 7.0)
        .max(half_open + 5.0)
        .min(speech_db - 1.5)
        .max(half_open + 1.5);
    let open_close = (open_open - 4.0).max(half_close + 1.0).min(open_open - 1.5);

    Thresholds {
        half_open,
        half_close,
        open_open,
        open_close,
    }
}

fn compute_adaptive_thresholds(noise_db: f64, local_speech_db: f64) -> Thresholds {
    let base_floor = (noise_db + 7.0).max(ABS_OPEN_MIN_DB);
    let half_open = (local_speech_db - 14.0)
        .max(base_floor)
        .min(local_speech_db - 2.0)
        .max(ABS_OPEN_MIN_DB);
    let half_close = (half_open - 3.5).max(noise_db + 3.0).min(half_open - 1.5);

    // Leave room for a half-open mouth between syllables, even on leveled speech.
    let open_open = (local_speech_db - 3.0)
        .max(half_open + 4.0)
        .min(local_speech_db - 1.5)
        .max(half_open + 1.5);
    let open_close = (open_open - 2.5).max(half_close + 1.0).min(open_open - 1.5);

    Thresholds {
        half_open,
        half_close,
        open_open,
        open_close,
    }
}

fn classify_with_hysteresis(current: Shape, db: f64, th: Thresholds) -> Shape {
    match current {
        Shape::Closed => {
            if db >= th.open_open {
                Shape::Open
            } else if db >= th.half_open {
                Shape::Half
            } else {
                Shape::Closed
            }
        }
        Shape::Half => {
            if db >= th.open_open {
                Shape::Open
            } else if db < th.half_close {
                Shape::Closed
            } else {
                Shape::Half
            }
        }
        Shape::Open => {
            if db < th.half_close {
                Shape::Closed
            } else if db < th.open_close {
                Shape::Half
            } else {
                Shape::Open
            }
        }
    }
}

#[inline]
fn shape_rank(shape: Shape) -> u8 {
    match shape {
        Shape::Closed => 0,
        Shape::Half => 1,
        Shape::Open => 2,
    }
}

fn local_sustained_peak(db: &[f64], radius: usize) -> Vec<f64> {
    let n = db.len();
    if n == 0 {
        return Vec::new();
    }

    let mut sustained = Vec::with_capacity(n);
    for i in 0..n {
        let v = if n == 1 {
            db[0]
        } else if i + 1 < n {
            db[i].min(db[i + 1])
        } else {
            db[i - 1].min(db[i])
        };
        sustained.push(v);
    }

    let mut out = vec![DB_FLOOR; n];
    let mut dq: VecDeque<usize> = VecDeque::new();
    let mut right = 0usize;

    for i in 0..n {
        let hi = (i + radius).min(n - 1);
        while right <= hi {
            while let Some(&back) = dq.back() {
                if sustained[back] <= sustained[right] {
                    dq.pop_back();
                } else {
                    break;
                }
            }
            dq.push_back(right);
            right += 1;
        }
        let lo = i.saturating_sub(radius);
        while let Some(&front) = dq.front() {
            if front < lo {
                dq.pop_front();
            } else {
                break;
            }
        }
        if let Some(&best) = dq.front() {
            out[i] = sustained[best];
        }
    }

    out
}

fn percentile_sorted(sorted: &[f64], q: f64) -> f64 {
    if sorted.is_empty() {
        return DB_FLOOR;
    }
    let idx = ((sorted.len() - 1) as f64 * q.clamp(0.0, 1.0)).round() as usize;
    sorted[idx.min(sorted.len() - 1)]
}

#[inline]
fn rms_to_db(rms: f64) -> f64 {
    if !rms.is_finite() || rms <= RMS_FLOOR {
        DB_FLOOR
    } else {
        (20.0 * rms.log10()).max(DB_FLOOR)
    }
}

#[inline]
fn us_to_frame(us: i64, max_frames: usize) -> usize {
    if us <= 0 {
        return 0;
    }
    let f = (i128::from(us) * i128::from(SAMPLE_RATE)) / 1_000_000;
    f.clamp(0, max_frames as i128) as usize
}

#[inline]
fn frame_to_us(frame: usize) -> i64 {
    ((frame as i128 * 1_000_000) / i128::from(SAMPLE_RATE)) as i64
}

/// 2nd-order Biquad filter (Direct Form II Transposed).
#[derive(Debug, Clone, Copy)]
struct Biquad {
    b0: f64,
    b1: f64,
    b2: f64,
    a1: f64,
    a2: f64,
    z1: f64,
    z2: f64,
}

impl Biquad {
    fn highpass(fs: f64, fc: f64, q: f64) -> Self {
        let w0 = 2.0 * PI * fc / fs;
        let cos_w0 = w0.cos();
        let alpha = w0.sin() / (2.0 * q);
        let a0 = 1.0 + alpha;
        Self {
            b0: ((1.0 + cos_w0) * 0.5) / a0,
            b1: -(1.0 + cos_w0) / a0,
            b2: ((1.0 + cos_w0) * 0.5) / a0,
            a1: (-2.0 * cos_w0) / a0,
            a2: (1.0 - alpha) / a0,
            z1: 0.0,
            z2: 0.0,
        }
    }

    fn lowpass(fs: f64, fc: f64, q: f64) -> Self {
        let w0 = 2.0 * PI * fc / fs;
        let cos_w0 = w0.cos();
        let alpha = w0.sin() / (2.0 * q);
        let a0 = 1.0 + alpha;
        Self {
            b0: ((1.0 - cos_w0) * 0.5) / a0,
            b1: (1.0 - cos_w0) / a0,
            b2: ((1.0 - cos_w0) * 0.5) / a0,
            a1: (-2.0 * cos_w0) / a0,
            a2: (1.0 - alpha) / a0,
            z1: 0.0,
            z2: 0.0,
        }
    }

    #[inline]
    fn process(&mut self, x: f64) -> f64 {
        let y = self.b0 * x + self.z1;
        self.z1 = self.b1 * x - self.a1 * y + self.z2;
        self.z2 = self.b2 * x - self.a2 * y;
        y
    }
}

/// Cascaded Butterworth HPF + LPF bandpass per channel (300–2500 Hz).
struct StereoBandpass {
    hp_l: Biquad,
    lp_l: Biquad,
    hp_r: Biquad,
    lp_r: Biquad,
}

impl StereoBandpass {
    fn new(fs: f64, low_hz: f64, high_hz: f64) -> Self {
        let hp = Biquad::highpass(fs, low_hz, FRAC_1_SQRT_2);
        let lp = Biquad::lowpass(fs, high_hz, FRAC_1_SQRT_2);
        Self {
            hp_l: hp,
            lp_l: lp,
            hp_r: hp,
            lp_r: lp,
        }
    }

    #[inline]
    fn process(&mut self, l: f64, r: f64) -> (f64, f64) {
        let fl = self.lp_l.process(self.hp_l.process(l));
        let fr = self.lp_r.process(self.hp_r.process(r));
        (fl, fr)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ALL_MODES: [Mode; 3] = [Mode::Energy, Mode::Adaptive, Mode::Filtered];

    fn make_silence(dur_s: f64) -> Vec<f32> {
        let frames = (dur_s * SAMPLE_RATE as f64).round() as usize;
        vec![0.0_f32; frames * 2]
    }

    fn add_sine(buf: &mut [f32], start_s: f64, end_s: f64, freq_hz: f64, amp_l: f32, amp_r: f32) {
        let total_frames = buf.len() / 2;
        let s = ((start_s * SAMPLE_RATE as f64).round() as usize).min(total_frames);
        let e = ((end_s * SAMPLE_RATE as f64).round() as usize).min(total_frames);
        for i in s..e {
            let phase = 2.0 * PI * freq_hz * ((i - s) as f64 / SAMPLE_RATE as f64);
            let v = phase.sin() as f32;
            buf[i * 2] += v * amp_l;
            buf[i * 2 + 1] += v * amp_r;
        }
    }

    fn add_noise(buf: &mut [f32], amp: f32, mut state: u64) {
        for sample in buf.iter_mut() {
            state = state
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1);
            let unit = (((state >> 33) as f64) / ((1u64 << 31) as f64)) * 2.0 - 1.0;
            *sample += (unit as f32) * amp;
        }
    }

    fn shape_at(events: &[(i64, Shape)], t_us: i64) -> Shape {
        let idx = events.partition_point(|&(t, _)| t <= t_us);
        if idx == 0 {
            Shape::Closed
        } else {
            events[idx - 1].1
        }
    }

    fn assert_well_formed(events: &[(i64, Shape)], start_us: i64, end_us: i64) {
        for &(t, _) in events {
            assert!(
                t >= start_us && t <= end_us,
                "timestamp {t} out of [{start_us}, {end_us}]"
            );
        }
        for w in events.windows(2) {
            assert!(w[0].0 < w[1].0, "timestamps must strictly increase: {w:?}");
            assert_ne!(w[0].1, w[1].1, "consecutive shapes must change: {w:?}");
        }
        if let Some(&(_, last_shape)) = events.last() {
            assert_eq!(last_shape, Shape::Closed, "must end closed");
        }
        if let Some(&(_, first_shape)) = events.first() {
            assert_ne!(first_shape, Shape::Closed, "first change should open/half");
        }
    }

    #[test]
    fn silence_never_opens() {
        let buf = make_silence(3.0);
        for mode in ALL_MODES {
            let events = analyze(&buf, 0, 3_000_000, mode);
            assert!(events.is_empty(), "{mode:?} opened on silence: {events:?}");
        }
    }

    #[test]
    fn sustained_voice_with_short_silent_edges_has_nonempty_track() {
        let mut buf = make_silence(1.0);
        add_sine(&mut buf, 0.05, 0.95, 700.0, 0.22, 0.22);
        for mode in ALL_MODES {
            let keys = analyze(&buf, 101, 999_999, mode);
            assert_eq!(shape_at(&keys, 500_000), Shape::Open);
            assert_eq!(shape_at(&keys, 999_999), Shape::Closed);
            let slice = analyze(&buf, 101_111, 500_000, mode);
            assert_eq!(slice[0].0, 101_111);
            assert_eq!(shape_at(&slice, 500_000), Shape::Closed);
        }
    }

    #[test]
    fn low_noise_stays_closed() {
        for &amp in &[0.001_f32, 0.002_f32, 0.008_f32] {
            let mut buf = make_silence(3.0);
            add_noise(&mut buf, amp, 0x1234_5678);
            for mode in ALL_MODES {
                let events = analyze(&buf, 0, 3_000_000, mode);
                assert!(
                    events.is_empty(),
                    "{mode:?} opened on steady noise amp={amp}: {events:?}"
                );
            }
        }
    }

    #[test]
    fn quiet_and_loud_voice_detect_cleanly() {
        for &amp in &[0.015_f32, 0.7_f32] {
            let mut buf = make_silence(3.0);
            add_sine(&mut buf, 0.8, 1.8, 700.0, amp, amp);
            for mode in ALL_MODES {
                let events = analyze(&buf, 0, 3_000_000, mode);
                assert_well_formed(&events, 0, 3_000_000);
                assert!(!events.is_empty(), "{mode:?} missed voice amp={amp}");
                assert_eq!(shape_at(&events, 400_000), Shape::Closed);
                assert_eq!(shape_at(&events, 1_300_000), Shape::Open);
                assert_eq!(shape_at(&events, 2_200_000), Shape::Closed);
                assert!((events[0].0 - 800_000).abs() <= 20_000);
                assert!((events.last().unwrap().0 - 1_800_000).abs() <= 30_000);
            }
        }
    }

    #[test]
    fn single_channel_left_and_right() {
        let mut left_only = make_silence(2.5);
        add_sine(&mut left_only, 0.5, 1.5, 800.0, 0.12, 0.0);

        let mut right_only = make_silence(2.5);
        add_sine(&mut right_only, 0.5, 1.5, 800.0, 0.0, 0.12);

        for mode in ALL_MODES {
            let ev_l = analyze(&left_only, 0, 2_500_000, mode);
            let ev_r = analyze(&right_only, 0, 2_500_000, mode);
            assert_well_formed(&ev_l, 0, 2_500_000);
            assert_eq!(
                ev_l, ev_r,
                "{mode:?} should treat L-only and R-only symmetrically"
            );
            assert_eq!(shape_at(&ev_l, 200_000), Shape::Closed);
            assert_eq!(shape_at(&ev_l, 1_000_000), Shape::Open);
            assert_eq!(shape_at(&ev_l, 1_900_000), Shape::Closed);
        }
    }

    #[test]
    fn multi_pulses_and_fps_timing_within_80ms() {
        let pulses = [
            (500_000_i64, 1_100_000_i64),
            (1_600_000_i64, 2_250_000_i64),
            (2_800_000_i64, 3_400_000_i64),
        ];
        let mut buf = make_silence(4.0);
        add_noise(&mut buf, 0.001, 42);
        for &(on_us, off_us) in &pulses {
            add_sine(
                &mut buf,
                on_us as f64 / 1_000_000.0,
                off_us as f64 / 1_000_000.0,
                650.0,
                0.25,
                0.25,
            );
        }

        // 24 fps, 29.97 fps (30000/1001), 30 fps
        let frame_rates: [(i128, i128); 3] = [(24_000, 1_000), (30_000, 1_001), (30_000, 1_000)];

        for mode in ALL_MODES {
            let events = analyze(&buf, 0, 4_000_000, mode);
            assert_well_formed(&events, 0, 4_000_000);

            for &(num, den) in &frame_rates {
                let mut frame_times = Vec::new();
                let mut n = 0_i128;
                loop {
                    let t_us = (n * 1_000_000 * den / num) as i64;
                    if t_us > 4_000_000 {
                        break;
                    }
                    frame_times.push(t_us);
                    n += 1;
                }

                for &(on_us, off_us) in &pulses {
                    let open_frame = frame_times
                        .iter()
                        .copied()
                        .find(|&t| {
                            t >= on_us - 100_000
                                && t <= on_us + 100_000
                                && shape_at(&events, t) != Shape::Closed
                        })
                        .expect("expected open frame near pulse onset");
                    assert!(
                        (open_frame - on_us).abs() <= 80_000,
                        "{mode:?} @ {num}/{den} onset err {}us > 80ms",
                        open_frame - on_us
                    );

                    let close_frame = frame_times
                        .iter()
                        .copied()
                        .find(|&t| {
                            t >= off_us - 100_000
                                && t <= off_us + 100_000
                                && t > open_frame
                                && shape_at(&events, t) == Shape::Closed
                        })
                        .expect("expected close frame near pulse offset");
                    assert!(
                        (close_frame - off_us).abs() <= 80_000,
                        "{mode:?} @ {num}/{den} offset err {}us > 80ms",
                        close_frame - off_us
                    );
                }
            }
        }
    }

    #[test]
    fn soft_and_loud_pulses_produce_half_and_open() {
        let mut buf = make_silence(3.0);
        // Medium burst (~ -28 dBFS) and loud burst (~ -12 dBFS)
        add_sine(&mut buf, 0.4, 1.0, 700.0, 0.055, 0.055);
        add_sine(&mut buf, 1.5, 2.3, 700.0, 0.35, 0.35);

        let events = analyze(&buf, 0, 3_000_000, Mode::Energy);
        assert_well_formed(&events, 0, 3_000_000);
        assert_eq!(shape_at(&events, 700_000), Shape::Half);
        assert_eq!(shape_at(&events, 1_900_000), Shape::Open);
        assert_eq!(shape_at(&events, 1_250_000), Shape::Closed);
    }

    #[test]
    fn offset_window_absolute_timestamps_and_isolation() {
        let mut buf = make_silence(8.0);
        // Loud audio outside [4.6s, 7.4s) must be ignored
        add_sine(&mut buf, 1.0, 2.0, 700.0, 0.8, 0.8);
        add_sine(&mut buf, 7.6, 7.9, 700.0, 0.8, 0.8);
        // Target dialogue inside [4.6s, 7.4s)
        add_sine(&mut buf, 5.0, 6.5, 700.0, 0.25, 0.25);

        for mode in ALL_MODES {
            let events = analyze(&buf, 4_600_000, 7_400_000, mode);
            assert_well_formed(&events, 4_600_000, 7_400_000);
            assert_eq!(shape_at(&events, 4_700_000), Shape::Closed);
            assert_eq!(shape_at(&events, 5_750_000), Shape::Open);
            assert_eq!(shape_at(&events, 7_000_000), Shape::Closed);
            assert!((events[0].0 - 5_000_000).abs() <= 20_000);
            assert!((events.last().unwrap().0 - 6_500_000).abs() <= 30_000);
        }
    }

    #[test]
    fn short_file_clamping_and_force_close() {
        // File ends at 0.8s while dialogue window asks for [0, 4.0s]
        let mut short = make_silence(0.8);
        add_sine(&mut short, 0.2, 0.8, 700.0, 0.3, 0.3);
        for mode in ALL_MODES {
            let events = analyze(&short, 0, 4_000_000, mode);
            assert_well_formed(&events, 0, 800_000);
            assert_eq!(shape_at(&events, 500_000), Shape::Open);
            assert_eq!(events.last(), Some(&(800_000, Shape::Closed)));
        }

        // Analysis range completely beyond short file
        assert!(analyze(&short, 2_000_000, 4_000_000, Mode::Energy).is_empty());

        // Invalid ranges, empty buffer, odd trailing sample, and tiny 5 ms clip
        assert!(analyze(&short, 500_000, 500_000, Mode::Energy).is_empty());
        assert!(analyze(&short, 800_000, 200_000, Mode::Energy).is_empty());
        assert!(analyze(&[], 0, 1_000_000, Mode::Energy).is_empty());
        assert!(analyze(&[0.5_f32], 0, 1_000_000, Mode::Energy).is_empty());

        let mut tiny = make_silence(0.005);
        add_sine(&mut tiny, 0.0, 0.005, 800.0, 0.3, 0.3);
        let ev_tiny = analyze(&tiny, 0, 100_000, Mode::Energy);
        assert_well_formed(&ev_tiny, 0, 5_000);
        assert_eq!(ev_tiny.last(), Some(&(5_000, Shape::Closed)));
    }

    #[test]
    fn adaptive_handles_quiet_then_loud_and_compressed_dips() {
        // Quiet sentence followed by loud sentence
        let mut two_level = make_silence(6.0);
        add_sine(&mut two_level, 0.5, 2.0, 600.0, 0.025, 0.025);
        add_sine(&mut two_level, 3.5, 5.0, 600.0, 0.50, 0.50);

        let ev = analyze(&two_level, 0, 6_000_000, Mode::Adaptive);
        assert_well_formed(&ev, 0, 6_000_000);
        assert_eq!(shape_at(&ev, 1_200_000), Shape::Open);
        assert_eq!(shape_at(&ev, 2_750_000), Shape::Closed);
        assert_eq!(shape_at(&ev, 4_200_000), Shape::Open);

        // Compressed voice with an inter-syllable dip (-10 dB -> -21.4 dB -> -10 dB)
        let mut comp = make_silence(3.0);
        add_sine(&mut comp, 0.3, 1.0, 700.0, 0.45, 0.45);
        add_sine(&mut comp, 1.0, 1.4, 700.0, 0.12, 0.12);
        add_sine(&mut comp, 1.4, 2.2, 700.0, 0.45, 0.45);

        let ev_comp = analyze(&comp, 0, 3_000_000, Mode::Adaptive);
        assert_well_formed(&ev_comp, 0, 3_000_000);
        assert_eq!(shape_at(&ev_comp, 650_000), Shape::Open);
        assert_eq!(shape_at(&ev_comp, 1_200_000), Shape::Half);
        assert_eq!(shape_at(&ev_comp, 1_800_000), Shape::Open);
        assert_eq!(shape_at(&ev_comp, 2_600_000), Shape::Closed);
    }

    #[test]
    fn filtered_rejects_out_of_band_hum_and_hiss() {
        let mut hum = make_silence(2.0);
        add_sine(&mut hum, 0.0, 2.0, 60.0, 0.04, 0.04);
        assert!(analyze(&hum, 0, 2_000_000, Mode::Filtered).is_empty());

        let mut hiss = make_silence(2.0);
        add_sine(&mut hiss, 0.0, 2.0, 9_000.0, 0.04, 0.04);
        assert!(analyze(&hiss, 0, 2_000_000, Mode::Filtered).is_empty());

        // Speech at 800 Hz over continuous 60 Hz hum
        let mut mixed = make_silence(3.0);
        add_sine(&mut mixed, 0.0, 3.0, 60.0, 0.04, 0.04);
        add_sine(&mut mixed, 1.0, 2.0, 800.0, 0.25, 0.25);

        let ev = analyze(&mixed, 0, 3_000_000, Mode::Filtered);
        assert_well_formed(&ev, 0, 3_000_000);
        assert_eq!(shape_at(&ev, 400_000), Shape::Closed);
        assert_eq!(shape_at(&ev, 1_500_000), Shape::Open);
        assert_eq!(shape_at(&ev, 2_500_000), Shape::Closed);
    }
}
