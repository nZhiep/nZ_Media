//! `nzm bench`: đo tốc độ trên tín hiệu tổng hợp giống tiếng nói (KHÔNG phải giọng thật).

use nz_audio::{measure, mix_with_ducking, voice_polish, DuckOptions, Limiter, PolishOptions};
use nz_core::{AudioBuffer, AudioFilter, Result, SAMPLE_RATE};
use nz_timeline::bench::{scenario, BenchResult, Scenario, SCENARIOS};
use serde_json::json;
use std::f32::consts::PI;
use std::io::Write;
use std::time::Instant;

/// Giọng giả: nền hài 120 Hz + 8 họa âm, nhấp theo nhịp âm tiết ~4 Hz, cứ 4,2 s lại nghỉ 1,2 s.
fn fake_voice(secs: f32) -> AudioBuffer {
    let n = (secs * SAMPLE_RATE as f32) as usize;
    let mono: Vec<f32> = (0..n)
        .map(|i| {
            let t = i as f32 / SAMPLE_RATE as f32;
            if (t % 4.2) > 3.0 {
                return 0.0;
            }
            let syll = 0.5 + 0.5 * (2.0 * PI * 4.0 * t).sin().abs();
            let s: f32 = (1..=8).map(|h| (2.0 * PI * 120.0 * h as f32 * t).sin() / h as f32).sum();
            0.12 * syll * s
        })
        .collect();
    AudioBuffer::from_mono(&mono)
}

fn fake_music(secs: f32) -> Result<AudioBuffer> {
    let n = (secs * SAMPLE_RATE as f32) as usize;
    let mut v = Vec::with_capacity(n * 2);
    for i in 0..n {
        let t = i as f32 / SAMPLE_RATE as f32;
        v.push(0.2 * (2.0 * PI * 220.0 * t).sin() + 0.1 * (2.0 * PI * 330.0 * t).sin());
        v.push(0.2 * (2.0 * PI * 247.0 * t).sin() + 0.1 * (2.0 * PI * 370.0 * t).sin());
    }
    AudioBuffer::from_interleaved(v)
}

pub fn run(minutes: f32, out: &mut dyn Write) -> Result<()> {
    let secs = minutes * 60.0;
    let voice = fake_voice(secs);
    let music = fake_music(secs)?;
    let _ = writeln!(out, "bench tổng hợp {minutes} phút ({} khung) — không phải giọng thật", voice.frames());

    let t = Instant::now();
    let (polished, rep) = voice_polish(&voice, &PolishOptions::default())?;
    let d = t.elapsed();
    let _ = writeln!(
        out,
        "voice_polish  : {d:.2?}  ({:.0}x realtime)  {:.0}s -> {:.0}s, {:.1} -> {:.1} LUFS",
        secs as f64 / d.as_secs_f64(),
        rep.input_duration.as_secs_f64(),
        rep.output_duration.as_secs_f64(),
        rep.before.integrated_lufs,
        rep.after.integrated_lufs
    );

    let t = Instant::now();
    let (mut mix, dr) = mix_with_ducking(&polished, &music, &DuckOptions::default())?;
    Limiter::new(-1.0).process(&mut mix)?;
    let d = t.elapsed();
    let _ = writeln!(
        out,
        "ducking+limit : {d:.2?}  ({:.0}x realtime)  nhạc bị hạ {:.0}s",
        polished.duration().as_secs_f64() / d.as_secs_f64(),
        dr.ducked_seconds
    );

    let t = Instant::now();
    let l = measure(&mix)?;
    let _ = writeln!(out, "đo LUFS       : {:.2?}  -> {:.1} LUFS, {:.1} dBTP", t.elapsed(), l.integrated_lufs, l.true_peak_dbtp);
    Ok(())
}

fn bench_dir(keep: Option<&str>) -> (std::path::PathBuf, bool) {
    match keep {
        Some(d) => (std::path::PathBuf::from(d), false),
        None => (std::env::temp_dir().join(format!("nzm_bench_{}", std::process::id())), true),
    }
}

fn print_table(rs: &[BenchResult], out: &mut dyn Write) {
    let _ = writeln!(out, "{:<18} {:<5} {:>6} {:>10} {:>9} {:>9} {:>9}  thời gian thực", "kịch bản", "b.end", "khung", "ms/khung", "tối đa", "dựng fps", "yêu cầu");
    for r in rs {
        let _ = writeln!(
            out,
            "{:<18} {:<5} {:>6} {:>10.1} {:>9.1} {:>9.1} {:>9}  {}",
            r.scenario,
            r.backend,
            r.frames,
            r.ms_per_frame,
            r.max_ms,
            r.render_fps,
            r.fps,
            if r.realtime { "đạt" } else { "chưa đạt" }
        );
        if let Some(ad) = &r.adapter {
            let _ = writeln!(out, "{}adapter: {ad}", " ".repeat(25));
        }
        if let (Some(t), Some(f)) = (r.encode_total_s, r.encode_fps) {
            let n = r.encode_frames.map_or(String::new(), |n| format!(", {n} khung"));
            let enc = r.encoder.as_deref().map_or(String::new(), |e| format!(", mã hóa: {e}"));
            let _ = writeln!(out, "{}đầu-cuối (dựng + mã hóa + ghi MP4): {t:.1}s, {f:.1} khung/s{n}{enc}", " ".repeat(25));
        }
    }
}

/// `nzm bench video`: đo tốc độ dựng timeline trên dữ liệu tổng hợp. Mã thoát: 0 ổn, 1 lỗi đo, 2 dùng sai lệnh.
pub fn run_video(o: &super::Opts, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    let list: Vec<Scenario> = match o.scenario.as_deref() {
        Some(name) => match scenario(name) {
            Some(s) => vec![s],
            None => {
                let names: Vec<_> = SCENARIOS.iter().map(|s| s.name).collect();
                return super::usage_fail(o.json, &format!("kịch bản `{name}` không có; chọn một trong: {}", names.join(", ")), out, err);
            }
        },
        None => SCENARIOS.to_vec(),
    };
    let (dir, temp) = bench_dir(o.keep.as_deref());
    let mut results = Vec::new();
    let mut failure: Option<(String, String)> = None;
    for s in &list {
        if !o.json {
            let _ = writeln!(err, "  ... đo {} ({}, {} khung/s)", s.name, o.render.backend.as_str(), s.fps);
        }
        match nz_timeline::bench::run_scenario(s, &o.render, o.frames, o.encode, &dir.join(s.name)) {
            Ok(r) => results.push(r),
            Err(e) => {
                failure = Some((s.name.to_string(), e.to_string()));
                break;
            }
        }
    }
    if temp {
        let _ = std::fs::remove_dir_all(&dir);
    }
    let code = if failure.is_some() { 1 } else { 0 };
    if o.json {
        let v = match &failure {
            None => json!({ "ok": true, "results": results }),
            Some((name, msg)) => json!({ "ok": false, "error": msg, "scenario": name, "results": results }),
        };
        super::json_out(out, &v);
    } else {
        print_table(&results, out);
        if let Some((name, msg)) = &failure {
            let _ = writeln!(err, "lỗi ở kịch bản {name}: {msg}");
        }
    }
    code
}
