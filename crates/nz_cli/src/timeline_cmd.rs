//! Lệnh `nzm` cho timeline (file JSON có khóa `scenes`): check / dry-run / run / preview / timeline.

use nz_recipe::{Issue, RecipeError, Registry};
use nz_timeline::{RenderOptions, Report};
use serde_json::{json, Value};
use std::io::Write;
use std::path::Path;

pub const EXAMPLE: &str = r##"{
  "name": "video-mau",
  "output": "out/video.mp4",
  "video": { "width": 1080, "height": 1920, "fps": 30, "video_bitrate_kbps": 6000, "background": "blur" },
  "audio": {
    "voice": "giong.mp3",
    "pipeline": [ { "op": "audio_voice_polish" },
                  { "op": "audio_bgm_ducking", "file": "nhac.mp3" } ]
  },
  "scenes": [
    { "image": "anh1.png", "duration": 4.0, "fit": "cover",
      "effects": [ { "op": "color", "preset": "comic_vibrant" },
                   { "op": "ken_burns", "end_scale": 1.2 },
                   { "op": "fade_in", "duration": 0.5 } ] },
    { "image": "anh2.png", "duration": 5.0, "fit": "contain",
      "transition_in": { "type": "slide_left", "duration": 0.5 },
      "effects": [ { "op": "vignette", "strength": 0.4 }, { "op": "camera_shake", "start": 0.6, "amplitude_px": 14 } ] },
    { "video": "clip.mp4", "from": 2.0, "duration": 6.0, "transition_in": { "type": "fade" } }
  ],
  "captions": { "srt": "phu_de.srt", "font": "Arial", "size_px": 60, "karaoke": true, "backdrop": true }
}

Ghi chú:
- Cảnh: `image` (png/jpg) hoặc `video` (mp4 H.264), `duration` giây. `fit`: cover (cắt đầy khung) | contain (giữ nguyên, nền theo video.background).
- `transition_in` chuyển TỪ cảnh trước VÀO cảnh này, hai cảnh chồng nhau `duration` giây. Loại: fade, slide_left, slide_right, slide_up, slide_down, zoom_in, zoom_out, glitch.
- Hiệu ứng: color (preset hoặc brightness/contrast/saturation/gamma/temperature), vignette, blur, ken_burns, camera_shake, fade_in, fade_out. Hiệu ứng tĩnh (color, vignette, blur) chạy trước, động chạy sau.
- `audio.pipeline` dùng đúng các op của recipe (xem `nzm ops`). KHÔNG dùng audio_trim_silence / trim_silence=true: giọng ngắn đi sẽ lệch hình và phụ đề.
- Giọng dài hơn hình: khung cuối được giữ lại. Giọng ngắn hơn: đệm im lặng.
- Tiếng gốc của clip video không được đưa vào; dùng `audio.voice` hoặc `audio.clips` (actor_id, start, file).
- Đường dẫn tương đối tính từ thư mục chứa file này."##;

fn say(out: &mut dyn Write, s: &str) {
    let _ = writeln!(out, "{s}");
}

fn fail_issues(issues: &[Issue], json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    if json {
        let v = serde_json::to_value(issues).unwrap_or(Value::Null);
        say(out, &serde_json::to_string_pretty(&json!({ "ok": false, "issues": v })).unwrap_or_default());
    } else {
        for i in issues {
            say(err, &i.to_string());
        }
    }
    1
}

fn fail_msg(msg: &str, json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    if json {
        say(out, &serde_json::to_string_pretty(&json!({ "ok": false, "error": msg })).unwrap_or_default());
    } else {
        say(err, &format!("lỗi: {msg}"));
    }
    1
}

fn fail(e: RecipeError, json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    match e {
        RecipeError::Invalid(v) => fail_issues(&v, json, out, err),
        RecipeError::Exec(e) => fail_msg(&e.to_string(), json, out, err),
    }
}

pub fn check(file: &str, json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    match nz_timeline::check_file(file, &Registry::builtin()) {
        Ok((tl, warnings)) => {
            let dur = tl.visual_duration_us() as f64 / 1e6;
            if json {
                let w = serde_json::to_value(&warnings).unwrap_or(Value::Null);
                say(out, &serde_json::to_string_pretty(&json!({ "ok": true, "scenes": tl.scenes.len(), "visual_duration_s": dur, "warnings": w })).unwrap_or_default());
            } else {
                say(out, &format!("hợp lệ: {} cảnh, hình dài {dur:.1}s, {} cảnh báo", tl.scenes.len(), warnings.len()));
                for w in &warnings {
                    say(out, &w.to_string());
                }
            }
            0
        }
        Err(issues) => fail_issues(&issues, json, out, err),
    }
}

pub fn run(file: &str, write: bool, render: &RenderOptions, cache: Option<&Path>, json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    let mut last_pct = 0u64;
    let mut progress = |done: u64, total: u64| {
        let pct = done * 100 / total.max(1);
        if !json && pct >= last_pct + 10 {
            last_pct = pct;
            say(err, &format!("  ... {pct}% ({done}/{total} khung)"));
        }
    };
    match nz_timeline::run_file_cached(file, &Registry::builtin(), write, render, cache, &mut progress) {
        Ok(rep) => {
            if json {
                say(out, &serde_json::to_string_pretty(&json!({ "ok": true, "report": rep })).unwrap_or_default());
            } else {
                human(&rep, out);
            }
            0
        }
        Err(e) => fail(e, json, out, err),
    }
}

pub fn preview(file: &str, at: f64, png: &str, render: &RenderOptions, debug_rig: bool, cache: Option<&Path>, json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    match nz_timeline::preview_file_cached(file, &Registry::builtin(), at, Path::new(png), render, debug_rig, cache) {
        Ok(rep) => {
            if json {
                say(out, &serde_json::to_string_pretty(&json!({ "ok": true, "preview": rep })).unwrap_or_default());
            } else {
                cache_summary(rep.cache.as_ref(), out);
                for w in &rep.warnings { say(out, &w.to_string()); }
                say(out, &format!("đã ghi khung tại {:.2}s ({}x{}) → {}  ({:.0} ms)", rep.at_s, rep.width, rep.height, rep.out, rep.elapsed_ms));
            }
            0
        }
        Err(e) => fail(e, json, out, err),
    }
}

pub fn batch(file: &str, render: &RenderOptions, cache: Option<&Path>, json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    match nz_timeline::run_batch(Path::new(file), &Registry::builtin(), render, cache) {
        Ok(reports) => {
            if json {
                say(out, &json!({"ok":true,"reports":reports}).to_string());
            } else {
                for report in reports { human(&report, out); }
            }
            0
        }
        Err(e) => fail(e, json, out, err),
    }
}

fn cache_summary(stats: Option<&nz_timeline::CacheStats>, out: &mut dyn Write) {
    if let Some(c) = stats {
        say(out, &format!("Khẩu hình dùng lại {} câu, phân tích {} câu, {} bản hỏng, {} lỗi I/O", c.hits, c.misses, c.invalid, c.errors));
    }
}

fn human(r: &Report, out: &mut dyn Write) {
    cache_summary(r.cache.as_ref(), out);
    say(out, &format!("{} {}x{} @{:.2}fps, {:.1}s, {} khung", if r.wrote { "ĐÃ DỰNG" } else { "DRY-RUN" }, r.width, r.height, r.fps, r.duration_s, r.frames));
    for s in &r.scenes {
        let tr = s.transition_in.as_deref().map(|t| format!("  (chuyển vào: {t})")).unwrap_or_default();
        say(out, &format!("  cảnh {:>2} {:<5} {:>7.2}s → {:>7.2}s  {}{tr}", s.index + 1, s.kind, s.start_s, s.end_s, s.source));
    }
    let adapter = r.adapter.as_deref().map_or(String::new(), |a| format!(" ({a})"));
    let encoder = r.encoder.as_deref().map_or(String::new(), |e| format!(", mã hóa: {e}"));
    say(out, &format!("  backend dựng khung: {}{adapter}{encoder}", r.backend));
    if let Some(a) = &r.audio {
        let f =|v: Option<f64>| v.map_or("—".to_string(), |x| format!("{x:.1}"));
        say(out, &format!("  tiếng: {} {:.1}s  {} LUFS  {} dBTP", a.voice, a.duration_s, f(a.lufs), f(a.true_peak_dbtp)));
        for s in &a.steps {
            say(out, &format!("     {}. {:<20} {}", s.index + 1, s.op, s.note));
        }
    }
    if let Some(j) = &r.jump_cut {
        say(out, &format!("  jump-cut: bỏ {} đoạn lặng, {:.2}s → {:.2}s (−{:.2}s){}", j.removed.len(), j.original_s, j.final_s, j.removed_s, j.srt_out.as_deref().map(|p| format!(", SRT: {p}")).unwrap_or_default()));
    }
    for w in &r.warnings {
        say(out, &w.to_string());
    }
    if r.wrote {
        say(out, &format!("  ghi: {}   ({:.1}s, {:.0} ms/khung)", r.output.as_deref().unwrap_or("?"), r.elapsed_ms / 1000.0, r.ms_per_frame));
    } else {
        say(out, &format!("  dựng thử {} khung: {:.0} ms/khung → ước lượng {:.0}s khi chạy thật (sẽ ghi {})", r.probed_frames, r.ms_per_frame, r.estimated_render_s, r.output.as_deref().unwrap_or("— (chưa có output)")));
    }
}

#[cfg(windows)]
pub fn film(file:&str, render:&RenderOptions, cache:Option<&Path>, json:bool, out:&mut dyn Write, err:&mut dyn Write)->i32 {
    match nz_timeline::film(Path::new(file),render,cache) {
        Ok(report) => {
            if json { say(out,&json!({"ok":true,"report":report}).to_string()); }
            else { say(out,&format!("{} · dùng lại {} cảnh, dựng {} cảnh, {} cảnh có sẵn, {:.0} ms",
                report["output"],report["hits"],report["misses"],report["preencoded"],report["elapsed_ms"].as_f64().unwrap_or_default())); }
            0
        }
        Err(e)=>fail(e,json,out,err),
    }
}
