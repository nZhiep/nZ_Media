//! Lệnh con `scan`, `mask`, `ocr-info` của `nzm` (gọi `nz_scan`).

use nz_scan::mask::{build_erase_masks, MaskSpec};
use nz_scan::strips::{scan_strips, StripScanOpts};
use nz_scan::winrt_ocr::ocr_info;
use nz_scan::zones::{scan_zones, ZoneInput};
use nz_scan::OcrEngineMode;
use std::io::Write;
use std::path::PathBuf;

fn say(out: &mut dyn Write, s: &str) {
    let _ = writeln!(out, "{s}");
}

fn fail_msg(msg: &str, json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    if json {
        let v = serde_json::json!({ "ok": false, "error": msg });
        say(out, &serde_json::to_string_pretty(&v).unwrap_or_default());
    } else {
        say(err, &format!("lỗi: {msg}"));
    }
    1
}

pub fn cmd_ocr_info(json: bool, out: &mut dyn Write) -> i32 {
    let info = ocr_info();
    if json {
        let v = serde_json::json!({
            "ok": true,
            "available": info.available,
            "zh_available": info.zh_available,
            "languages": info.languages,
        });
        say(out, &serde_json::to_string_pretty(&v).unwrap_or_default());
    } else {
        say(
            out,
            &format!(
                "WinRT OCR: {} | Tiếng Trung: {} | Ngôn ngữ: {}",
                if info.available { "có" } else { "không" },
                if info.zh_available { "có" } else { "chưa cài" },
                if info.languages.is_empty() {
                    "(trống)".to_string()
                } else {
                    info.languages.join(", ")
                }
            ),
        );
    }
    0
}

#[allow(clippy::too_many_arguments)]
pub fn cmd_scan(
    video: &str,
    mode: &str,
    interval: f64,
    top: f64,
    zones_file: Option<&str>,
    crops_dir: Option<&str>,
    ocr: OcrEngineMode,
    ocr_lang: Option<&str>,
    out_file: Option<&str>,
    t_start: Option<f64>,
    t_end: Option<f64>,
    gpu_idx: Option<usize>,
    allow_hevc: bool,
    json: bool,
    out: &mut dyn Write,
    err: &mut dyn Write,
) -> i32 {
    let vpath = PathBuf::from(video);
    if mode == "zones" {
        let Some(zf) = zones_file else {
            return fail_msg("`--mode zones` cần `--zones <zones.json>`", json, out, err);
        };
        let raw = match std::fs::read_to_string(zf) {
            Ok(s) => s,
            Err(e) => return fail_msg(&format!("không đọc được `{zf}`: {e}"), json, out, err),
        };
        let zones: Vec<ZoneInput> = match serde_json::from_str(raw.trim_start_matches('\u{feff}')) {
            Ok(z) => z,
            Err(e) => return fail_msg(&format!("JSON vùng chọn lỗi: {e}"), json, out, err),
        };
        match scan_zones(&vpath, &zones, interval, gpu_idx, allow_hevc) {
            Ok(res) => {
                let text = serde_json::to_string_pretty(&res).unwrap_or_default();
                if let Some(op) = out_file {
                    if let Err(e) = std::fs::write(op, &text) {
                        return fail_msg(&format!("không ghi được `{op}`: {e}"), json, out, err);
                    }
                }
                if json {
                    say(out, &text);
                } else {
                    say(
                        out,
                        &format!(
                            "scan zones ({}): {} vùng, {} khung trong {:.2}s",
                            res.backend,
                            res.zones.len(),
                            res.frames_scanned,
                            res.seconds
                        ),
                    );
                }
                0
            }
            Err(e) => fail_msg(&e.to_string(), json, out, err),
        }
    } else if mode == "strips" || mode == "full" {
        let opts = StripScanOpts {
            mode: mode.to_string(),
            interval,
            top,
            t_start,
            t_end,
            ocr,
            ocr_lang: ocr_lang.map(ToString::to_string),
            crops_dir: crops_dir.map(PathBuf::from),
            gpu_idx,
            allow_hevc,
        };
        match scan_strips(&vpath, &opts) {
            Ok(res) => {
                let text = serde_json::to_string_pretty(&res).unwrap_or_default();
                if let Some(op) = out_file {
                    if let Err(e) = std::fs::write(op, &text) {
                        return fail_msg(&format!("không ghi được `{op}`: {e}"), json, out, err);
                    }
                }
                if json {
                    say(out, &text);
                } else {
                    say(
                        out,
                        &format!(
                            "scan {} ({}, ocr={}): {}/{} khung đọc ({} dùng lại, {} dải) trong {:.2}s",
                            res.mode,
                            res.backend,
                            res.ocr_used,
                            res.frames_read,
                            res.frames_total,
                            res.frames_reused,
                            res.strips_count,
                            res.seconds
                        ),
                    );
                }
                0
            }
            Err(e) => fail_msg(&e.to_string(), json, out, err),
        }
    } else {
        fail_msg(&format!("`--mode {mode}` không hợp lệ (zones | strips | full)"), json, out, err)
    }
}

#[allow(clippy::too_many_arguments)]
pub fn cmd_mask(
    video: &str,
    spec_file: &str,
    out_dir: &str,
    refine_override: Option<bool>,
    gpu_idx: Option<usize>,
    json: bool,
    out: &mut dyn Write,
    err: &mut dyn Write,
) -> i32 {
    let raw = match std::fs::read_to_string(spec_file) {
        Ok(s) => s,
        Err(e) => return fail_msg(&format!("không đọc được `{spec_file}`: {e}"), json, out, err),
    };
    let mut spec: MaskSpec = match serde_json::from_str(raw.trim_start_matches('\u{feff}')) {
        Ok(s) => s,
        Err(e) => return fail_msg(&format!("JSON spec mặt nạ lỗi: {e}"), json, out, err),
    };
    if let Some(rf) = refine_override {
        spec.refine = rf;
    }
    match build_erase_masks(&PathBuf::from(video), &spec, &PathBuf::from(out_dir), gpu_idx) {
        Ok(res) => {
            if json {
                say(out, &serde_json::to_string_pretty(&res).unwrap_or_default());
            } else {
                say(
                    out,
                    &format!(
                        "mask ({}): {} mặt nạ ({} nền sạch) trong {:.2}s",
                        res.backend, res.regions_count, res.clean_count, res.seconds
                    ),
                );
            }
            0
        }
        Err(e) => fail_msg(&e.to_string(), json, out, err),
    }
}
