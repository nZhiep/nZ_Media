//! Lệnh con `models`, `transcribe`, `separate`, `classify` và `tts` của `nzm` (gọi `nz_ai`).

use nz_ai::{
    download_model, list_models, remove_model, resolve_ai_dir, resolve_models_dir, run_classify,
    run_separate, run_transcribe, run_tts, run_tts_list_voices, verify_models, ClassifyRequest,
    SeparateRequest, TranscribeRequest, TtsRequest,
};
use serde_json::json;
use std::io::Write;
use std::path::Path;

fn fail(msg: &str, json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    if json {
        super::json_out(out, &json!({ "ok": false, "error": msg }));
    } else {
        super::say(err, &format!("lỗi: {msg}"));
    }
    1
}

fn emit_progress_jsonl(err: &mut dyn Write, stage: &str, progress: f64) {
    let p = (progress.clamp(0.0, 1.0) * 1000.0).round() / 1000.0;
    let _ = writeln!(err, "{}", json!({ "stage": stage, "progress": p }));
    let _ = err.flush();
}

pub fn cmd_models(
    action: &str,
    model_id: Option<&str>,
    models_dir_override: Option<&Path>,
    as_json: bool,
    out: &mut dyn Write,
    err: &mut dyn Write,
) -> i32 {
    let models_dir = resolve_models_dir(models_dir_override);
    let ai_dir = resolve_ai_dir();
    match action {
        "list" => {
            let items = list_models(&models_dir, &ai_dir);
            if as_json {
                super::json_out(
                    out,
                    &json!({
                        "ok": true,
                        "models_dir": models_dir.display().to_string(),
                        "ai_dir": ai_dir.display().to_string(),
                        "models": items,
                    }),
                );
            } else {
                super::say(out, &format!("Kho model: {}", models_dir.display()));
                super::say(out, &format!("Runtime AI: {}", ai_dir.display()));
                for m in items {
                    let st = if m.installed { "đã cài" } else { "chưa có" };
                    super::say(
                        out,
                        &format!("  {:<22} {:<8} {:>6.1} MB  {}", m.id, st, m.size_mb, m.description),
                    );
                }
            }
            0
        }
        "download" => {
            let Some(id) = model_id else {
                return super::usage_fail(as_json, "lệnh `models download` cần `<model_id>`", out, err);
            };
            let res = download_model(id, &models_dir, &ai_dir, &mut |stage, p| {
                if as_json {
                    emit_progress_jsonl(err, stage, p);
                } else {
                    super::say(err, &format!("[{:>3}%] {stage}", (p * 100.0).round() as i32));
                }
            });
            match res {
                Ok(status) => {
                    if as_json {
                        super::json_out(out, &json!({ "ok": true, "model": status }));
                    } else {
                        super::say(out, &format!("✓ Đã cài `{}` tại {}", status.id, status.path));
                    }
                    0
                }
                Err(e) => fail(&e.to_string(), as_json, out, err),
            }
        }
        "verify" => match verify_models(model_id, &models_dir, &ai_dir) {
            Ok(results) => {
                let all_ok = results.iter().all(|r| r.ok);
                if as_json {
                    super::json_out(out, &json!({ "ok": all_ok, "results": results }));
                } else {
                    for r in &results {
                        let icon = if r.ok { "✓" } else { "✗" };
                        super::say(out, &format!("{icon} {:<22} {:<16} {}", r.id, r.status, r.path));
                    }
                }
                let has_corrupt = results
                    .iter()
                    .any(|r| matches!(r.status.as_str(), "sha256_mismatch" | "empty"));
                if model_id.is_some() {
                    if all_ok { 0 } else { 1 }
                } else if has_corrupt {
                    1
                } else {
                    0
                }
            }
            Err(e) => fail(&e.to_string(), as_json, out, err),
        },
        "remove" => {
            let Some(id) = model_id else {
                return super::usage_fail(as_json, "lệnh `models remove` cần `<model_id>`", out, err);
            };
            match remove_model(id, &models_dir, &ai_dir) {
                Ok(removed) => {
                    if as_json {
                        super::json_out(out, &json!({ "ok": true, "id": id, "removed": removed }));
                    } else if removed {
                        super::say(out, &format!("Đã gỡ `{id}`."));
                    } else {
                        super::say(out, &format!("`{id}` chưa được cài."));
                    }
                    0
                }
                Err(e) => fail(&e.to_string(), as_json, out, err),
            }
        }
        other => super::usage_fail(
            as_json,
            &format!("hành động `models {other}` không hợp lệ (chọn list | download | verify | remove)"),
            out,
            err,
        ),
    }
}

pub fn cmd_transcribe(
    req: TranscribeRequest,
    as_json: bool,
    out: &mut dyn Write,
    err: &mut dyn Write,
) -> i32 {
    let res = run_transcribe(&req, &mut |stage, p| {
        if as_json {
            emit_progress_jsonl(err, stage, p);
        } else {
            super::say(err, &format!("[{:>3}%] {stage}", (p * 100.0).round() as i32));
        }
    });
    match res {
        Ok(report) => {
            if as_json {
                match serde_json::to_value(&report) {
                    Ok(v) => super::json_out(out, &v),
                    Err(e) => return fail(&format!("lỗi serialize JSON: {e}"), true, out, err),
                }
            } else {
                super::say(
                    out,
                    &format!(
                        "Model: {} | Backend: {} | Thời lượng: {:.2}s | Xử lý: {} ms{}",
                        report.model,
                        report.backend_used,
                        report.duration,
                        report.elapsed_ms,
                        if report.cache_hit { " (cache)" } else { "" }
                    ),
                );
                for w in &report.warnings {
                    super::say(err, &format!("cảnh báo: {w}"));
                }
                for s in &report.segments {
                    super::say(out, &format!("[{:>6.2} → {:>6.2}] {}", s.start, s.end, s.text));
                }
            }
            0
        }
        Err(e) => fail(&e.to_string(), as_json, out, err),
    }
}

pub fn cmd_separate(
    req: SeparateRequest,
    as_json: bool,
    out: &mut dyn Write,
    err: &mut dyn Write,
) -> i32 {
    let res = run_separate(&req, &mut |stage, p| {
        if as_json {
            emit_progress_jsonl(err, stage, p);
        } else {
            super::say(err, &format!("[{:>3}%] {stage}", (p * 100.0).round() as i32));
        }
    });
    match res {
        Ok(report) => {
            if as_json {
                match serde_json::to_value(&report) {
                    Ok(v) => super::json_out(out, &v),
                    Err(e) => return fail(&format!("lỗi serialize JSON: {e}"), true, out, err),
                }
            } else {
                super::say(
                    out,
                    &format!(
                        "Model: {} | Backend: {} | {} Hz | {:.2}s | {} ms",
                        report.model, report.backend_used, report.sample_rate, report.duration, report.elapsed_ms
                    ),
                );
                for (k, v) in &report.outputs {
                    super::say(out, &format!("  {k}: {v}"));
                }
                for w in &report.warnings {
                    super::say(err, &format!("cảnh báo: {w}"));
                }
            }
            0
        }
        Err(e) => fail(&e.to_string(), as_json, out, err),
    }
}

pub fn cmd_classify(
    req: ClassifyRequest,
    as_json: bool,
    out: &mut dyn Write,
    err: &mut dyn Write,
) -> i32 {
    let res = run_classify(&req, &mut |stage, p| {
        if as_json {
            emit_progress_jsonl(err, stage, p);
        } else {
            super::say(err, &format!("[{:>3}%] {stage}", (p * 100.0).round() as i32));
        }
    });
    match res {
        Ok(report) => {
            if as_json {
                match serde_json::to_value(&report) {
                    Ok(v) => super::json_out(out, &v),
                    Err(e) => return fail(&format!("lỗi serialize JSON: {e}"), true, out, err),
                }
            } else {
                super::say(
                    out,
                    &format!(
                        "Model: {} | Backend: {} | {:.2}s | music_ratio: {:.3} | {} cửa sổ | {} ms",
                        report.model,
                        report.backend_used,
                        report.duration,
                        report.music_ratio,
                        report.scores.len(),
                        report.elapsed_ms
                    ),
                );
                for s in &report.scores {
                    super::say(
                        out,
                        &format!(
                            "  [{:>6.2} → {:>6.2}] speech={:.2} sing={:.2} music={:.2}",
                            s.start, s.end, s.speech, s.sing, s.music
                        ),
                    );
                }
                for w in &report.warnings {
                    super::say(err, &format!("cảnh báo: {w}"));
                }
            }
            0
        }
        Err(e) => fail(&e.to_string(), as_json, out, err),
    }
}

pub fn cmd_tts_list_voices(
    data_dirs: &[std::path::PathBuf],
    models_dir: Option<&Path>,
    as_json: bool,
    out: &mut dyn Write,
    err: &mut dyn Write,
) -> i32 {
    match run_tts_list_voices(data_dirs, models_dir) {
        Ok(v) => {
            if as_json {
                super::json_out(out, &v);
            } else if let Some(voices) = v["voices"].as_array() {
                for prof in voices {
                    let id = prof["id"].as_str().unwrap_or("");
                    let label = prof["label"].as_str().unwrap_or("");
                    super::say(out, &format!("  {id:<22} {label}"));
                }
            } else {
                super::json_out(out, &v);
            }
            0
        }
        Err(e) => fail(&e.to_string(), as_json, out, err),
    }
}

pub fn cmd_tts(
    req: TtsRequest,
    as_json: bool,
    out: &mut dyn Write,
    err: &mut dyn Write,
) -> i32 {
    let res = run_tts(&req, &mut |stage, p| {
        if as_json {
            emit_progress_jsonl(err, stage, p);
        } else {
            super::say(err, &format!("[{:>3}%] {stage}", (p * 100.0).round() as i32));
        }
    });
    match res {
        Ok(v) => {
            if as_json {
                super::json_out(out, &v);
            } else if let Some(cnt) = v["count"].as_u64() {
                super::say(
                    out,
                    &format!(
                        "Đã tổng hợp {} file (backend: {}, {} ms)",
                        cnt,
                        v["backend_used"].as_str().unwrap_or(""),
                        v["elapsed_ms"].as_u64().unwrap_or(0)
                    ),
                );
            } else {
                super::say(
                    out,
                    &format!(
                        "Đã xuất: {} ({:.2}s, {} Hz, backend: {})",
                        v["out"].as_str().unwrap_or(""),
                        v["duration_s"].as_f64().unwrap_or(0.0),
                        v["sample_rate"].as_u64().unwrap_or(0),
                        v["backend_used"].as_str().unwrap_or("")
                    ),
                );
            }
            0
        }
        Err(e) => fail(&e.to_string(), as_json, out, err),
    }
}
