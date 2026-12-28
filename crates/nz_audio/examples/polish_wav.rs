//! Chạy thử trên file thật (tạm thời, đến khi có nz_cli):
//!
//!   cargo run --release -p nz_audio --example polish_wav -- vao.(wav|mp3) ra.wav [nhac.(wav|mp3)]
//!
//! Có nhạc nền: trộn nhạc nền với auto-ducking (-14 dB, nhạc nền -8 dB) sau khi xử lý giọng.

use nz_audio::{
    measure, mix_with_ducking, read_audio, voice_polish, write_wav, DuckOptions, Limiter, PolishOptions, WavFormat,
};
use nz_core::AudioFilter;
use std::time::Instant;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.len() < 2 {
        eprintln!("dùng: polish_wav <vao.wav> <ra.wav> [nhac.wav]");
        std::process::exit(2);
    }
    if let Err(e) = run(&args) {
        eprintln!("lỗi: {e}");
        std::process::exit(1);
    }
}

fn run(args: &[String]) -> nz_core::Result<()> {
    let t0 = Instant::now();
    let input = read_audio(&args[0])?;
    let t_read = t0.elapsed();

    let t1 = Instant::now();
    let (mut out, rep) = voice_polish(&input, &PolishOptions::default())?;
    let t_polish = t1.elapsed();

    println!("giọng  : {:.2}s -> {:.2}s", rep.input_duration.as_secs_f64(), rep.output_duration.as_secs_f64());
    println!("LUFS   : {:.1} -> {:.1}   (gain {:+.1} dB)", rep.before.integrated_lufs, rep.after.integrated_lufs, rep.gain_db);
    println!("đỉnh   : {:.1} dBTP -> {:.1} dBTP", rep.before.true_peak_dbtp, rep.after.true_peak_dbtp);
    if let Some(t) = &rep.trim {
        println!("cắt lặng: bỏ {} đoạn, {:.2}s", t.removed.len(), (t.original_frames - t.kept_frames) as f64 / 48_000.0);
        for (a, b) in &t.removed {
            println!("   {:.2}s – {:.2}s", a.as_secs_f64(), b.as_secs_f64());
        }
    }

    let mut t_duck = None;
    if let Some(bgm_path) = args.get(2) {
        let bgm = read_audio(bgm_path)?;
        let t2 = Instant::now();
        let opts = DuckOptions { bgm_gain_db: -8.0, ..Default::default() };
        let (mixed, d) = mix_with_ducking(&out, &bgm, &opts)?;
        out = mixed;
        Limiter::new(-1.0).process(&mut out)?;
        t_duck = Some(t2.elapsed());
        println!("ducking: nhạc bị hạ {:.2}s, giọng có tiếng {:.0}% thời lượng", d.ducked_seconds, d.voiced_ratio * 100.0);
        let l = measure(&out)?;
        println!("bản trộn: {:.1} LUFS, {:.1} dBTP", l.integrated_lufs, l.true_peak_dbtp);
    }

    let t3 = Instant::now();
    write_wav(&args[1], &out, WavFormat::Pcm16)?;
    let t_write = t3.elapsed();

    let secs = input.duration().as_secs_f64().max(1e-9);
    println!(
        "thời gian: đọc {:.0?} | polish {:.0?} ({:.0}x realtime){} | ghi {:.0?}",
        t_read,
        t_polish,
        secs / t_polish.as_secs_f64().max(1e-9),
        t_duck.map(|d| format!(" | ducking {d:.0?}")).unwrap_or_default(),
        t_write
    );
    Ok(())
}
