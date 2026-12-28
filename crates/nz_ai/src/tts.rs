//! `nzm tts` — điều phối `tools/tts_dml.py` (VieNeu-TTS ONNX trên DirectML / CPU, 0% PyTorch/CUDA).

use crate::models::{resolve_ai_dir, resolve_models_dir};
use crate::separate::{find_python, find_tool_script, run_python_json, workspace_root_from_exe};
use nz_core::{Error, Result};
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::process::Command;

pub const VALID_TTS_MODES: &[&str] = &["auto", "dml", "cpu-int8", "cpu-nano", "nano-dml"];

#[derive(Clone, Debug)]
pub struct TtsRequest {
    pub text: Option<String>,
    pub jobs: Option<PathBuf>,
    pub voice: String,
    pub tone: String,
    pub speed: f64,
    pub mode: String,
    pub out: Option<PathBuf>,
    pub ref_audio: Option<PathBuf>,
    pub polish: bool,
    pub no_trim: bool,
    pub data_dirs: Vec<PathBuf>,
    pub models_dir: Option<PathBuf>,
}

impl Default for TtsRequest {
    fn default() -> Self {
        Self {
            text: None,
            jobs: None,
            voice: "mai_anh".to_string(),
            tone: "goc".to_string(),
            speed: 1.0,
            mode: "auto".to_string(),
            out: None,
            ref_audio: None,
            polish: false,
            no_trim: false,
            data_dirs: Vec::new(),
            models_dir: None,
        }
    }
}

pub fn find_tts_script(ai_dir: &Path) -> Option<PathBuf> {
    find_tool_script(ai_dir, "NZM_TTS_SCRIPT", "tts_dml.py")
}

fn find_tts_deps_dir() -> Option<PathBuf> {
    if let Some(root) = workspace_root_from_exe() {
        let cand = root.join("shared").join("tts_deps");
        if cand.is_dir() {
            return Some(cand);
        }
    }
    let cwd = PathBuf::from("shared").join("tts_deps");
    if cwd.is_dir() {
        return Some(cwd);
    }
    None
}

fn apply_tts_env(cmd: &mut Command, models_dir: &Path) {
    cmd.env("NZM_MODELS_DIR", models_dir);
    let already_set = std::env::var("NZM_TTS_DEPS_DIR")
        .ok()
        .is_some_and(|v| !v.trim().is_empty());
    if !already_set {
        if let Some(deps) = find_tts_deps_dir() {
            cmd.env("NZM_TTS_DEPS_DIR", deps);
        }
    }
}

pub fn validate_tts_request(req: &TtsRequest) -> Result<()> {
    if !VALID_TTS_MODES.contains(&req.mode.as_str()) {
        return Err(Error::invalid(
            "mode",
            format!(
                "mode TTS không hợp lệ `{}` (auto|dml|cpu-int8|cpu-nano|nano-dml)",
                req.mode
            ),
        ));
    }
    if !(req.speed.is_finite() && req.speed > 0.0 && req.speed <= 4.0) {
        return Err(Error::invalid(
            "speed",
            format!("speed phải hữu hạn và trong (0, 4] (nhận {})", req.speed),
        ));
    }
    if let Some(jobs) = &req.jobs {
        if jobs.as_os_str().is_empty() {
            return Err(Error::invalid("jobs", "đường dẫn --jobs không được rỗng"));
        }
        return Ok(());
    }
    let text = req.text.as_deref().map(str::trim).unwrap_or("");
    if text.is_empty() {
        return Err(Error::invalid(
            "text",
            "cần truyền văn bản cần đọc, `list-voices`, hoặc `--jobs <jobs.json>`",
        ));
    }
    if req.out.as_ref().is_none_or(|p| p.as_os_str().is_empty()) {
        return Err(Error::invalid("out", "cần truyền `--out <file.wav|file.mp3>`"));
    }
    Ok(())
}

pub fn run_tts_list_voices(data_dirs: &[PathBuf], models_dir: Option<&Path>) -> Result<Value> {
    let ai_dir = resolve_ai_dir();
    let models = resolve_models_dir(models_dir);
    let script = find_tts_script(&ai_dir).ok_or_else(|| {
        Error::Other("Thiếu tools/tts_dml.py (cạnh workspace hoặc NZM-AI/).".to_string())
    })?;
    let py = find_python();

    let mut cmd = Command::new(&py);
    cmd.arg(&script).arg("list-voices").arg("--json");
    for d in data_dirs {
        cmd.arg("--data-dir").arg(d);
    }
    apply_tts_env(&mut cmd, &models);

    run_python_json(
        cmd,
        &format!("tts_dml.py ({})", py.display()),
        "NZM_TTS_TIMEOUT_S",
        1800,
        &mut |_, _| {},
    )
}

pub fn run_tts(req: &TtsRequest, progress: &mut dyn FnMut(&str, f64)) -> Result<Value> {
    validate_tts_request(req)?;
    if let Some(jobs) = &req.jobs {
        if !jobs.is_file() {
            return Err(Error::Other(format!("không thấy file jobs: {}", jobs.display())));
        }
    }
    if let Some(ref_audio) = &req.ref_audio {
        if !ref_audio.is_file() {
            return Err(Error::Other(format!(
                "không thấy file ref-audio: {}",
                ref_audio.display()
            )));
        }
    }

    let ai_dir = resolve_ai_dir();
    let models = resolve_models_dir(req.models_dir.as_deref());
    let script = find_tts_script(&ai_dir).ok_or_else(|| {
        Error::Other("Thiếu tools/tts_dml.py (cạnh workspace hoặc NZM-AI/).".to_string())
    })?;
    let py = find_python();

    let mut cmd = Command::new(&py);
    cmd.arg(&script);
    if let Some(jobs) = &req.jobs {
        cmd.arg("--jobs").arg(jobs);
    } else if let Some(text) = &req.text {
        cmd.arg(text);
    }
    cmd.arg("--voice")
        .arg(&req.voice)
        .arg("--tone")
        .arg(&req.tone)
        .arg("--speed")
        .arg(req.speed.to_string())
        .arg("--mode")
        .arg(&req.mode)
        .arg("--json");

    if let Some(out) = &req.out {
        cmd.arg("--out").arg(out);
    }
    if let Some(ref_audio) = &req.ref_audio {
        cmd.arg("--ref-audio").arg(ref_audio);
    }
    if req.polish {
        cmd.arg("--polish");
    }
    if req.no_trim {
        cmd.arg("--no-trim");
    }
    for d in &req.data_dirs {
        cmd.arg("--data-dir").arg(d);
    }
    apply_tts_env(&mut cmd, &models);

    run_python_json(
        cmd,
        &format!("tts_dml.py ({})", py.display()),
        "NZM_TTS_TIMEOUT_S",
        1800,
        progress,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_tts_request_modes_speed_and_required_fields() {
        let mut req = TtsRequest::default();
        assert!(validate_tts_request(&req).unwrap_err().to_string().contains("text"));

        req.text = Some("Xin chào".to_string());
        assert!(validate_tts_request(&req).unwrap_err().to_string().contains("--out"));

        req.out = Some(PathBuf::from("out.wav"));
        req.mode = "cuda".to_string();
        assert!(validate_tts_request(&req).unwrap_err().to_string().contains("mode"));

        req.mode = "nano-dml".to_string();
        req.speed = 0.0;
        assert!(validate_tts_request(&req).unwrap_err().to_string().contains("speed"));

        req.speed = 5.0;
        assert!(validate_tts_request(&req).unwrap_err().to_string().contains("speed"));

        req.speed = 1.05;
        assert!(validate_tts_request(&req).is_ok());

        let jobs_req = TtsRequest {
            jobs: Some(PathBuf::from("jobs.json")),
            mode: "cpu-int8".to_string(),
            ..Default::default()
        };
        assert!(validate_tts_request(&jobs_req).is_ok());
    }

    #[test]
    fn rejects_missing_jobs_or_ref_audio() {
        let req = TtsRequest {
            jobs: Some(PathBuf::from("khong_ton_tai_jobs.json")),
            ..Default::default()
        };
        let err = run_tts(&req, &mut |_, _| {}).unwrap_err();
        assert!(err.to_string().contains("không thấy file jobs"));

        let req2 = TtsRequest {
            text: Some("Xin chào".to_string()),
            out: Some(PathBuf::from("out.wav")),
            ref_audio: Some(PathBuf::from("khong_ton_tai_ref.wav")),
            ..Default::default()
        };
        let err2 = run_tts(&req2, &mut |_, _| {}).unwrap_err();
        assert!(err2.to_string().contains("không thấy file ref-audio"));
    }
}
