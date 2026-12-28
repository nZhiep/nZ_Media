//! Đo tốc độ trên tín hiệu tổng hợp giống tiếng nói (không phải giọng thật):
//!
//!   cargo run --release -p nz_audio --example bench -- [số_phút]

use nz_audio::{measure, mix_with_ducking, voice_polish, DuckOptions, Limiter, PolishOptions};
use nz_core::{AudioBuffer, AudioFilter, SAMPLE_RATE};
use std::time::Instant;

/// Giọng giả: nền hài 120 Hz + 8 họa âm, biên độ nhấp theo nhịp âm tiết ~4 Hz, cứ ~3 s lại nghỉ ~1,2 s.
fn fake_voice(secs: f32) -> AudioBuffer {
    let n = (secs * SAMPLE_RATE as f32) as usize;
    let mono: Vec<f32> = (0..n)
        .map(|i| {
            let t = i as f32 / SAMPLE_RATE as f32;
            let in_pause = (t % 4.2) > 3.0;
            if in_pause {
                return 0.0;
            }
            let syll = 0.5 + 0.5 * (2.0 * std::f32::consts::PI * 4.0 * t).sin().abs();
            let mut s = 0.0;
            for h in 1..=8 {
                s += (2.0 * std::f32::consts::PI * 120.0 * h as f32 * t).sin() / h as f32;
            }
            0.12 * syll * s
        })
        .collect();
    AudioBuffer::from_mono(&mono)
}

fn fake_music(secs: f32) -> AudioBuffer {
    let n = (secs * SAMPLE_RATE as f32) as usize;
    let mut v = Vec::with_capacity(n * 2);
    for i in 0..n {
        let t = i as f32 / SAMPLE_RATE as f32;
        let l = 0.2 * (2.0 * std::f32::consts::PI * 220.0 * t).sin() + 0.1 * (2.0 * std::f32::consts::PI * 330.0 * t).sin();
        let r = 0.2 * (2.0 * std::f32::consts::PI * 247.0 * t).sin() + 0.1 * (2.0 * std::f32::consts::PI * 370.0 * t).sin();
        v.push(l);
        v.push(r);
    }
    AudioBuffer::from_interleaved(v).expect("stereo")
}

fn main() {
    let minutes: f32 = std::env::args().nth(1).and_then(|s| s.parse().ok()).unwrap_or(5.0);
    let secs = minutes * 60.0;
    let voice = fake_voice(secs);
    let music = fake_music(secs);
    println!("tín hiệu tổng hợp: {minutes} phút ({} khung)", voice.frames());

    let t = Instant::now();
    let (polished, rep) = voice_polish(&voice, &PolishOptions::default()).unwrap();
    let d = t.elapsed();
    println!(
        "voice_polish : {d:.2?}  ({:.0}x realtime)  {:.0}s -> {:.0}s, {:.1} -> {:.1} LUFS",
        secs as f64 / d.as_secs_f64(),
        rep.input_duration.as_secs_f64(),
        rep.output_duration.as_secs_f64(),
        rep.before.integrated_lufs,
        rep.after.integrated_lufs
    );

    let t = Instant::now();
    let (mut mix, dr) = mix_with_ducking(&polished, &music, &DuckOptions::default()).unwrap();
    Limiter::new(-1.0).process(&mut mix).unwrap();
    let d = t.elapsed();
    println!(
        "ducking+limit: {d:.2?}  ({:.0}x realtime)  nhạc bị hạ {:.0}s",
        polished.duration().as_secs_f64() / d.as_secs_f64(),
        dr.ducked_seconds
    );

    let t = Instant::now();
    let l = measure(&mix).unwrap();
    println!("đo LUFS      : {:.2?}  -> {:.1} LUFS, {:.1} dBTP", t.elapsed(), l.integrated_lufs, l.true_peak_dbtp);
}
