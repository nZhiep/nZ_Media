//! `nzm classify` — điều phối `tools/classify_dml.py` (YAMNet ONNX trên DirectML / CPU, 0% PyTorch/CUDA).

use crate::models::{resolve_ai_dir, resolve_models_dir};
use crate::separate::{find_python, find_tool_script, run_python_json};
use nz_core::{Error, Result};
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use std::process::Command;

#[derive(Clone, Debug)]
pub struct ClassifyRequest {
    pub input: PathBuf,
    pub spans: String,
    pub model: Option<String>,
    pub music_threshold: Option<f64>,
    pub audio_index: Option<u32>,
    pub backend: String,
    pub models_dir: Option<PathBuf>,
}

impl Default for ClassifyRequest {
    fn default() -> Self {
        Self {
            input: PathBuf::new(),
            spans: "prescan".to_string(),
            model: None,
            music_threshold: None,
            audio_index: None,
            backend: "auto".to_string(),
            models_dir: None,
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct ClassifyScore {
    pub start: f64,
    pub end: f64,
    pub speech: f64,
    pub sing: f64,
    pub music: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ClassifyReport {
    pub ok: bool,
    pub backend_used: String,
    pub model: String,
    pub duration: f64,
    pub music_ratio: f64,
    pub scores: Vec<ClassifyScore>,
    pub elapsed_ms: u64,
    #[serde(default)]
    pub warnings: Vec<String>,
}

pub fn find_classify_script(ai_dir: &Path) -> Option<PathBuf> {
    find_tool_script(ai_dir, "NZM_CLASSIFY_SCRIPT", "classify_dml.py")
}

pub fn validate_classify_request(req: &ClassifyRequest) -> Result<()> {
    if !matches!(req.backend.as_str(), "auto" | "gpu" | "cpu") {
        return Err(Error::invalid(
            "backend",
            format!("backend không hợp lệ `{}` (auto|gpu|cpu)", req.backend),
        ));
    }
    if req.spans.trim().is_empty() {
        return Err(Error::invalid(
            "spans",
            "tham số `spans` không được rỗng (`prescan` hoặc đường dẫn spans.json)",
        ));
    }
    if let Some(th) = req.music_threshold {
        if !(th.is_finite() && (0.0..=1.0).contains(&th)) {
            return Err(Error::invalid(
                "music_threshold",
                format!("music_threshold phải trong khoảng [0, 1] (nhận {th})"),
            ));
        }
    }
    Ok(())
}

pub fn run_classify(
    req: &ClassifyRequest,
    progress: &mut dyn FnMut(&str, f64),
) -> Result<ClassifyReport> {
    validate_classify_request(req)?;
    if !req.input.is_file() {
        return Err(Error::Other(format!(
            "không thấy file đầu vào: {}",
            req.input.display()
        )));
    }
    let ai_dir = resolve_ai_dir();
    let models_dir = resolve_models_dir(req.models_dir.as_deref());
    let script = find_classify_script(&ai_dir).ok_or_else(|| {
        Error::Other("Thiếu tools/classify_dml.py (cạnh workspace hoặc NZM-AI/).".to_string())
    })?;
    let py = find_python();

    let mut cmd = Command::new(&py);
    cmd.arg(&script)
        .arg(&req.input)
        .arg("--spans")
        .arg(req.spans.trim())
        .arg("--backend")
        .arg(&req.backend)
        .arg("--json");

    if let Some(m) = req.model.as_deref().filter(|s| !s.is_empty()) {
        cmd.arg("--model").arg(m);
    }
    if let Some(th) = req.music_threshold {
        cmd.arg("--music-threshold").arg(th.to_string());
    }
    if let Some(idx) = req.audio_index {
        cmd.arg("--audio-index").arg(idx.to_string());
    }
    cmd.env("NZM_MODELS_DIR", &models_dir);

    let v = run_python_json(
        cmd,
        &format!("classify_dml.py ({})", py.display()),
        "NZM_CLASSIFY_TIMEOUT_S",
        600,
        progress,
    )?;
    serde_json::from_value(v)
        .map_err(|e| Error::Decode(format!("lỗi đọc báo cáo classify_dml.py: {e}")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_classify_request() {
        let mut req = ClassifyRequest {
            input: PathBuf::from(file!()),
            backend: "cuda".to_string(),
            ..Default::default()
        };
        assert!(validate_classify_request(&req).unwrap_err().to_string().contains("backend"));

        req.backend = "auto".to_string();
        req.spans = "  ".to_string();
        assert!(validate_classify_request(&req).unwrap_err().to_string().contains("spans"));

        req.spans = "prescan".to_string();
        req.music_threshold = Some(1.5);
        assert!(validate_classify_request(&req).unwrap_err().to_string().contains("music_threshold"));

        req.music_threshold = Some(0.4);
        req.audio_index = Some(0);
        assert!(validate_classify_request(&req).is_ok());
    }

    #[test]
    fn rejects_missing_input_file() {
        let req = ClassifyRequest {
            input: PathBuf::from("khong_ton_tai_classify.wav"),
            ..Default::default()
        };
        let err = run_classify(&req, &mut |_, _| {}).unwrap_err();
        assert!(err.to_string().contains("không thấy file"));
    }

    #[test]
    fn parses_classify_report_json() {
        let raw = r#"{
            "ok": true,
            "backend_used": "cpu",
            "model": "yamnet-onnx-v1",
            "duration": 30.0,
            "music_ratio": 0.25,
            "scores": [
                { "start": 0.0, "end": 10.0, "speech": 0.91, "sing": 0.02, "music": 0.12 }
            ],
            "elapsed_ms": 420
        }"#;
        let rep: ClassifyReport = serde_json::from_str(raw).unwrap();
        assert!(rep.ok);
        assert_eq!(rep.model, "yamnet-onnx-v1");
        assert_eq!(rep.scores.len(), 1);
        assert!((rep.scores[0].speech - 0.91).abs() < 1e-6);
        assert!(rep.warnings.is_empty());
    }
}
