//! Deterministic motion interpolation, pose phase selection, blink scheduling,
//! and actor opacity evaluation for `nz_animation` (ANIMATION_DESIGN.md 0.2).

const AUTO_BLINK_GAP_MIN_S: f64 = 2.0;
const AUTO_BLINK_GAP_MAX_S: f64 = 5.0;
const AUTO_BLINK_DUR_MIN_S: f64 = 0.10;
const AUTO_BLINK_DUR_MAX_S: f64 = 0.16;
const MANUAL_BLINK_DUR_S: f64 = 0.13;
const MANUAL_BLINK_GUARD_S: f64 = 0.5;

/// Precomputed piecewise-linear motion path with deterministic facing per segment.
#[derive(Debug, Clone)]
pub struct Motion {
    times: Vec<f64>,
    xs: Vec<f64>,
    ys: Vec<f64>,
    cum_dist: Vec<f64>,
    seg_flipped: Vec<bool>,
    before_flipped: bool,
    after_flipped: bool,
}

impl Motion {
    /// Builds a motion track from validated non-empty `[t, x, y]` keyframes
    /// and a facing mode (`"right"`, `"left"`, or `"auto"`).
    pub fn new(path: &[[f64; 3]], facing: &str) -> Self {
        let n = path.len();
        let mut times = Vec::with_capacity(n);
        let mut xs = Vec::with_capacity(n);
        let mut ys = Vec::with_capacity(n);
        let mut cum_dist = Vec::with_capacity(n);

        for (i, &[t, x, y]) in path.iter().enumerate() {
            times.push(t);
            xs.push(x);
            ys.push(y);
            if i == 0 {
                cum_dist.push(0.0);
            } else {
                let seg_len = (x - xs[i - 1]).hypot(y - ys[i - 1]);
                cum_dist.push(cum_dist[i - 1] + seg_len);
            }
        }

        let seg_count = n.saturating_sub(1);
        let mut seg_flipped = Vec::with_capacity(seg_count);
        let (before_flipped, after_flipped) = match facing {
            "left" => {
                seg_flipped.resize(seg_count, true);
                (true, true)
            }
            "auto" => {
                let mut last_flipped = false;
                for i in 0..seg_count {
                    let dt = times[i + 1] - times[i];
                    let dx = xs[i + 1] - xs[i];
                    if dt > 0.0 {
                        if dx < 0.0 {
                            last_flipped = true;
                        } else if dx > 0.0 {
                            last_flipped = false;
                        }
                    }
                    seg_flipped.push(last_flipped);
                }
                (false, last_flipped)
            }
            _ => {
                seg_flipped.resize(seg_count, false);
                (false, false)
            }
        };

        Self {
            times,
            xs,
            ys,
            cum_dist,
            seg_flipped,
            before_flipped,
            after_flipped,
        }
    }

    /// Evaluates `(x, y, cumulative_distance, flipped)` at timestamp `t` (seconds).
    ///
    /// Uses binary search over keyframe timestamps and is independent of playback order.
    pub fn at(&self, t: f64) -> (f64, f64, f64, bool) {
        let n = self.times.len();
        if n == 0 {
            return (0.0, 0.0, 0.0, self.before_flipped);
        }
        if t.is_nan() || t < self.times[0] {
            return (self.xs[0], self.ys[0], 0.0, self.before_flipped);
        }
        let last = n - 1;
        if t >= self.times[last] {
            return (
                self.xs[last],
                self.ys[last],
                self.cum_dist[last],
                self.after_flipped,
            );
        }

        // Binary search: `k` is the first index where `times[k] > t`.
        // Since `times[0] <= t < times[last]`, `idx = k - 1` satisfies
        // `times[idx] <= t < times[idx + 1]`.
        let k = self.times.partition_point(|&kt| kt <= t);
        let idx = k.saturating_sub(1).min(last - 1);
        let t0 = self.times[idx];
        let t1 = self.times[idx + 1];
        let dt = t1 - t0;
        let alpha = if dt > 0.0 {
            ((t - t0) / dt).clamp(0.0, 1.0)
        } else {
            0.0
        };

        let x = self.xs[idx] + (self.xs[idx + 1] - self.xs[idx]) * alpha;
        let y = self.ys[idx] + (self.ys[idx + 1] - self.ys[idx]) * alpha;
        let dist = self.cum_dist[idx] + (self.cum_dist[idx + 1] - self.cum_dist[idx]) * alpha;
        let flipped = self.seg_flipped[idx];

        (x, y, dist, flipped)
    }
}

/// Selects a pose index in `0..count` from action distance/elapsed time and cycle config.
///
/// For `stride_px`, phase depends only on traveled `distance`, so stopping holds the current pose.
pub fn pose_index(
    count: usize,
    distance: f64,
    elapsed: f64,
    stride_px: Option<f64>,
    cycle_s: Option<f64>,
    scale: f64,
) -> usize {
    if count <= 1 {
        return 0;
    }

    let raw_cycles = if let Some(stride) = stride_px {
        if stride.is_finite() && stride > 0.0 && scale.is_finite() && scale > 0.0 {
            let d = if distance.is_finite() && distance > 0.0 {
                distance
            } else {
                0.0
            };
            d / (stride * scale)
        } else {
            return 0;
        }
    } else if let Some(cycle) = cycle_s {
        if cycle.is_finite() && cycle > 0.0 {
            let e = if elapsed.is_finite() && elapsed > 0.0 {
                elapsed
            } else {
                0.0
            };
            e / cycle
        } else {
            return 0;
        }
    } else {
        return 0;
    };

    if !raw_cycles.is_finite() || raw_cycles <= 0.0 {
        return 0;
    }

    let phase = raw_cycles.fract();
    let idx = (phase * (count as f64)).floor() as usize;
    idx.min(count - 1)
}

/// Generates sorted, merged closed-eye intervals `(start_s, end_s)` within `[start, end)`.
///
/// Manual blink marks take priority; automatic blinks are generated deterministically
/// from `(seed, id)` with 2–5 s intervals and 100–160 ms durations, skipping candidates
/// within 0.5 s of any manual blink mark.
pub fn blink_schedule(
    seed: u64,
    id: &str,
    start: f64,
    end: f64,
    automatic: bool,
    manual: &[f64],
) -> Vec<(f64, f64)> {
    if !start.is_finite() || !end.is_finite() || end <= start {
        return Vec::new();
    }

    let mut manual_marks: Vec<f64> = manual
        .iter()
        .copied()
        .filter(|&m| m.is_finite() && m >= start && m < end)
        .collect();
    manual_marks.sort_by(f64::total_cmp);

    let mut intervals: Vec<(f64, f64)> = Vec::with_capacity(manual_marks.len());
    for &m in &manual_marks {
        let b_end = (m + MANUAL_BLINK_DUR_S).min(end);
        if b_end > m {
            intervals.push((m, b_end));
        }
    }

    if automatic {
        let mut rng = SplitMix64::new(stable_seed(seed, id));
        let mut t = start + rng.range(AUTO_BLINK_GAP_MIN_S, AUTO_BLINK_GAP_MAX_S);
        while t < end {
            let dur = rng.range(AUTO_BLINK_DUR_MIN_S, AUTO_BLINK_DUR_MAX_S);
            let b_end = (t + dur).min(end);
            if !is_near_manual(&manual_marks, t, b_end, MANUAL_BLINK_GUARD_S) && b_end > t {
                intervals.push((t, b_end));
            }
            t += rng.range(AUTO_BLINK_GAP_MIN_S, AUTO_BLINK_GAP_MAX_S);
        }
    }

    intervals.sort_by(|a, b| a.0.total_cmp(&b.0).then_with(|| a.1.total_cmp(&b.1)));

    let mut merged: Vec<(f64, f64)> = Vec::with_capacity(intervals.len());
    for (s, e) in intervals {
        if let Some(last) = merged.last_mut() {
            if s <= last.1 {
                if e > last.1 {
                    last.1 = e;
                }
                continue;
            }
        }
        merged.push((s, e));
    }

    merged
}

/// Evaluates effective actor opacity in `[0.0, 1.0]` on half-open `[start, end)`.
///
/// Zero-length fade ramps evaluate to factor `1.0`.
pub fn opacity(t: f64, start: f64, end: f64, base: f64, fade_in: f64, fade_out: f64) -> f64 {
    if !t.is_finite()
        || !start.is_finite()
        || !end.is_finite()
        || !base.is_finite()
        || end <= start
        || t < start
        || t >= end
    {
        return 0.0;
    }

    let in_factor = if fade_in.is_finite() && fade_in > 0.0 {
        ((t - start) / fade_in).clamp(0.0, 1.0)
    } else {
        1.0
    };
    let out_factor = if fade_out.is_finite() && fade_out > 0.0 {
        ((end - t) / fade_out).clamp(0.0, 1.0)
    } else {
        1.0
    };

    (base.clamp(0.0, 1.0) * in_factor * out_factor).clamp(0.0, 1.0)
}

fn is_near_manual(manual_marks: &[f64], blink_start: f64, blink_end: f64, guard: f64) -> bool {
    let low = blink_start - guard;
    let high = blink_end + guard;
    let idx = manual_marks.partition_point(|&m| m < low);
    matches!(manual_marks.get(idx), Some(&m) if m <= high)
}

fn stable_seed(seed: u64, id: &str) -> u64 {
    // 64-bit FNV-1a over `id`, mixed with `seed` through a SplitMix64 finalizer.
    let mut h: u64 = 0xcbf2_9ce4_8422_2325;
    for &b in id.as_bytes() {
        h ^= u64::from(b);
        h = h.wrapping_mul(0x0000_0100_0000_01b3);
    }
    let mut x = seed.wrapping_add(0x9e37_79b9_7f4a_7c15) ^ h.rotate_left(17);
    x = (x ^ (x >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
    x = (x ^ (x >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
    x ^ (x >> 31)
}

struct SplitMix64(u64);

impl SplitMix64 {
    fn new(seed: u64) -> Self {
        Self(seed)
    }

    fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9e37_79b9_7f4a_7c15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
        z ^ (z >> 31)
    }

    fn next_f64(&mut self) -> f64 {
        ((self.next_u64() >> 11) as f64) * (1.0 / ((1u64 << 53) as f64))
    }

    fn range(&mut self, min: f64, max: f64) -> f64 {
        min + (max - min) * self.next_f64()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn assert_close(a: f64, b: f64) {
        assert!((a - b).abs() < 1e-9, "expected {a} ≈ {b}");
    }

    fn assert_motion(got: (f64, f64, f64, bool), exp: (f64, f64, f64, bool)) {
        assert_close(got.0, exp.0);
        assert_close(got.1, exp.1);
        assert_close(got.2, exp.2);
        assert_eq!(got.3, exp.3);
    }

    #[test]
    fn motion_send_sync() {
        fn assert_send_sync<T: Send + Sync>() {}
        assert_send_sync::<Motion>();
    }

    #[test]
    fn motion_bong_walk_and_hold() {
        let m = Motion::new(&[[0.0, 320.0, 910.0], [4.0, 960.0, 910.0]], "auto");
        assert_motion(m.at(-1.0), (320.0, 910.0, 0.0, false));
        assert_motion(m.at(0.0), (320.0, 910.0, 0.0, false));
        assert_motion(m.at(2.0), (640.0, 910.0, 320.0, false));
        assert_motion(m.at(4.0), (960.0, 910.0, 640.0, false));
        assert_motion(m.at(6.5), (960.0, 910.0, 640.0, false));
    }

    #[test]
    fn motion_auto_facing_multi_segment_and_reverse_scrub() {
        let path = [
            [1.0, 960.0, 910.0],
            [3.0, 320.0, 910.0], // walk left (-640)
            [5.0, 320.0, 910.0], // stand still -> keep left
            [7.0, 320.0, 710.0], // walk straight up (-200) -> keep left
            [9.0, 520.0, 710.0], // walk right (+200)
        ];
        let m = Motion::new(&path, "auto");

        let cases = [
            (0.5, (960.0, 910.0, 0.0, false)),
            (1.0, (960.0, 910.0, 0.0, true)),
            (2.0, (640.0, 910.0, 320.0, true)),
            (4.0, (320.0, 910.0, 640.0, true)),
            (6.0, (320.0, 810.0, 740.0, true)),
            (7.0, (320.0, 710.0, 840.0, false)),
            (8.0, (420.0, 710.0, 940.0, false)),
            (10.0, (520.0, 710.0, 1040.0, false)),
        ];

        for &(t, expected) in &cases {
            assert_motion(m.at(t), expected);
        }
        // Scrubbing backward must produce identical results.
        for &(t, expected) in cases.iter().rev() {
            assert_motion(m.at(t), expected);
        }
    }

    #[test]
    fn motion_auto_vertical_start_defaults_right() {
        let path = [
            [0.0, 500.0, 900.0],
            [2.0, 500.0, 700.0], // vertical first -> default right
            [4.0, 300.0, 700.0], // then left
        ];
        let m = Motion::new(&path, "auto");
        assert_motion(m.at(0.0), (500.0, 900.0, 0.0, false));
        assert_motion(m.at(1.0), (500.0, 800.0, 100.0, false));
        assert_motion(m.at(2.0), (500.0, 700.0, 200.0, true));
        assert_motion(m.at(3.0), (400.0, 700.0, 300.0, true));
        assert_motion(m.at(5.0), (300.0, 700.0, 400.0, true));
    }

    #[test]
    fn motion_fixed_facing_diagonal_and_single_point() {
        let m_left = Motion::new(&[[0.0, 0.0, 0.0], [2.0, 300.0, 400.0]], "left");
        assert_motion(m_left.at(-1.0), (0.0, 0.0, 0.0, true));
        assert_motion(m_left.at(1.0), (150.0, 200.0, 250.0, true));
        assert_motion(m_left.at(3.0), (300.0, 400.0, 500.0, true));

        let m_right = Motion::new(&[[0.0, 300.0, 0.0], [2.0, 0.0, 0.0]], "right");
        assert_motion(m_right.at(1.0), (150.0, 0.0, 150.0, false));

        let m_single = Motion::new(&[[2.0, 100.0, 200.0]], "auto");
        assert_motion(m_single.at(0.0), (100.0, 200.0, 0.0, false));
        assert_motion(m_single.at(2.0), (100.0, 200.0, 0.0, false));
        assert_motion(m_single.at(5.0), (100.0, 200.0, 0.0, false));
    }

    #[test]
    fn pose_index_stride_scale_and_hold() {
        assert_eq!(pose_index(4, 0.0, 0.0, Some(128.0), None, 1.0), 0);
        assert_eq!(pose_index(4, 32.0, 0.2, Some(128.0), None, 1.0), 1);
        assert_eq!(pose_index(4, 64.0, 0.4, Some(128.0), None, 1.0), 2);
        assert_eq!(pose_index(4, 96.0, 0.6, Some(128.0), None, 1.0), 3);
        assert_eq!(pose_index(4, 640.0, 4.0, Some(128.0), None, 1.0), 0);

        // Holding constant distance while time advances keeps the same pose.
        assert_eq!(pose_index(4, 40.0, 1.0, Some(128.0), None, 1.0), 1);
        assert_eq!(pose_index(4, 40.0, 9.5, Some(128.0), None, 1.0), 1);

        // Scale adjusts effective stride length: stride_px * scale.
        assert_eq!(pose_index(4, 32.0, 0.0, Some(128.0), None, 0.5), 2);
        assert_eq!(pose_index(4, 64.0, 0.0, Some(128.0), None, 0.5), 0);
        assert_eq!(pose_index(4, 64.0, 0.0, Some(128.0), None, 2.0), 1);
        assert_eq!(pose_index(4, 256.0, 0.0, Some(128.0), None, 2.0), 0);
    }

    #[test]
    fn pose_index_cycle_s_and_edge_cases() {
        assert_eq!(pose_index(2, 0.0, 0.0, None, Some(2.4), 1.0), 0);
        assert_eq!(pose_index(2, 0.0, 1.19, None, Some(2.4), 1.0), 0);
        assert_eq!(pose_index(2, 0.0, 1.2, None, Some(2.4), 1.0), 1);
        assert_eq!(pose_index(2, 0.0, 2.4, None, Some(2.4), 1.0), 0);
        assert_eq!(pose_index(2, 0.0, 3.6, None, Some(2.4), 1.0), 1);

        assert_eq!(pose_index(1, 50.0, 2.0, None, None, 1.0), 0);
        assert_eq!(pose_index(0, 50.0, 2.0, Some(128.0), None, 1.0), 0);
        assert_eq!(pose_index(4, -10.0, -1.0, Some(128.0), None, 1.0), 0);
        assert_eq!(pose_index(4, f64::NAN, 0.0, Some(128.0), None, 1.0), 0);
    }

    #[test]
    fn blink_schedule_manual_merge_and_clipping() {
        let sched = blink_schedule(17, "bong", 0.0, 8.0, false, &[4.25, 4.2, -1.0, 8.0, 7.95]);
        assert_eq!(sched.len(), 2);
        assert_close(sched[0].0, 4.2);
        assert_close(sched[0].1, 4.25 + MANUAL_BLINK_DUR_S);
        assert_close(sched[1].0, 7.95);
        assert_close(sched[1].1, 8.0);
    }

    #[test]
    fn blink_schedule_auto_deterministic_and_manual_priority() {
        let manual = [4.2, 15.0];
        let a = blink_schedule(17, "bong", 0.0, 30.0, true, &manual);
        let b = blink_schedule(17, "bong", 0.0, 30.0, true, &manual);
        assert_eq!(a, b);
        assert!(a.len() > manual.len());

        // Strictly ascending and non-overlapping within [0, 30].
        for &(s, e) in &a {
            assert!(s >= 0.0 && s < e && e <= 30.0);
        }
        for w in a.windows(2) {
            assert!(w[0].1 < w[1].0, "intervals must be merged and ascending");
        }

        // Manual marks are preserved and no auto blink intrudes within 0.5 s.
        for &m in &manual {
            assert!(a.iter().any(|&(s, e)| s <= m && m < e));
            for &(s, e) in &a {
                if !(s <= m && m < e) {
                    assert!(
                        e < m - MANUAL_BLINK_GUARD_S || s > m + MANUAL_BLINK_GUARD_S,
                        "auto blink ({s}, {e}) too close to manual mark {m}"
                    );
                }
            }
        }

        // Changing seed or actor ID changes the generated schedule.
        let diff_seed = blink_schedule(18, "bong", 0.0, 30.0, true, &[]);
        let same_seed = blink_schedule(17, "bong", 0.0, 30.0, true, &[]);
        let diff_id = blink_schedule(17, "gau", 0.0, 30.0, true, &[]);
        assert_ne!(same_seed, diff_seed);
        assert_ne!(same_seed, diff_id);
    }

    #[test]
    fn opacity_ramps_and_boundaries() {
        assert_close(opacity(-0.01, 0.0, 8.0, 1.0, 0.0, 0.0), 0.0);
        assert_close(opacity(0.0, 0.0, 8.0, 0.8, 0.0, 0.0), 0.8);
        assert_close(opacity(7.999, 0.0, 8.0, 0.8, 0.0, 0.0), 0.8);
        assert_close(opacity(8.0, 0.0, 8.0, 0.8, 0.0, 0.0), 0.0);

        assert_close(opacity(0.0, 0.0, 8.0, 0.8, 0.2, 0.4), 0.0);
        assert_close(opacity(0.1, 0.0, 8.0, 0.8, 0.2, 0.4), 0.4);
        assert_close(opacity(0.2, 0.0, 8.0, 0.8, 0.2, 0.4), 0.8);
        assert_close(opacity(4.0, 0.0, 8.0, 0.8, 0.2, 0.4), 0.8);
        assert_close(opacity(7.6, 0.0, 8.0, 0.8, 0.2, 0.4), 0.8);
        assert_close(opacity(7.8, 0.0, 8.0, 0.8, 0.2, 0.4), 0.4);
        assert_close(opacity(8.0, 0.0, 8.0, 0.8, 0.2, 0.4), 0.0);
        assert_close(opacity(f64::NAN, 0.0, 8.0, 0.8, 0.2, 0.4), 0.0);
    }
}
