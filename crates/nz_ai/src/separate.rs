//! `nzm separate` — điều phối `tools/separate_dml.py` (MDX-Net ONNX trên DirectML / CPU, 0% PyTorch/CUDA).
//! Đồng thời cung cấp các helper dùng chung (`find_python`, `find_tool_script`, `run_python_json`)
//! cho `classify.rs` và `tts.rs`.

use crate::models::{resolve_ai_dir, resolve_models_dir};
use nz_core::{Error, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;
use std::io::{BufRead, BufReader, Read};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::time::{Duration, Instant};

#[cfg(windows)]
use std::os::windows::process::CommandExt;
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Clone, Debug)]
pub struct SeparateRequest {
    pub input: PathBuf,
    pub out_dir: PathBuf,
    pub stem: String,
    pub model: Option<String>,
    pub sample_rate: Option<u32>,
    pub mono: bool,
    pub block_s: Option<f64>,
    pub context_s: Option<f64>,
    pub audio_index: Option<u32>,
    pub overlap: Option<f64>,
    pub backend: String,
    pub models_dir: Option<PathBuf>,
}

impl Default for SeparateRequest {
    fn default() -> Self {
        Self {
            input: PathBuf::new(),
            out_dir: PathBuf::new(),
            stem: "both".to_string(),
            model: None,
            sample_rate: None,
            mono: false,
            block_s: None,
            context_s: None,
            audio_index: None,
            overlap: None,
            backend: "auto".to_string(),
            models_dir: None,
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct SeparateReport {
    pub ok: bool,
    pub backend_used: String,
    pub model: String,
    pub sample_rate: u32,
    pub outputs: BTreeMap<String, String>,
    pub duration: f64,
    pub elapsed_ms: u64,
    #[serde(default)]
    pub warnings: Vec<String>,
}

pub(crate) fn workspace_root_from_exe() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let mut cur = exe.parent()?;
    for _ in 0..4 {
        if cur.join("Cargo.toml").is_file() || cur.join("tools").is_dir() || cur.join("dist").is_dir() {
            return Some(cur.to_path_buf());
        }
        cur = cur.parent()?;
    }
    None
}

pub(crate) fn find_tool_script(ai_dir: &Path, env_var: &str, filename: &str) -> Option<PathBuf> {
    if let Ok(env) = std::env::var(env_var) {
        let trimmed = env.trim();
        if !trimmed.is_empty() {
            let p = PathBuf::from(trimmed);
            if p.is_file() {
                return Some(p);
            }
        }
    }
    let beside = ai_dir.join(filename);
    if beside.is_file() {
        return Some(beside);
    }
    if let Some(root) = workspace_root_from_exe() {
        let cand = root.join("tools").join(filename);
        if cand.is_file() {
            return Some(cand);
        }
    }
    let cwd = PathBuf::from("tools").join(filename);
    if cwd.is_file() {
        return Some(cwd);
    }
    None
}

pub fn find_separate_script(ai_dir: &Path) -> Option<PathBuf> {
    find_tool_script(ai_dir, "NZM_SEPARATE_SCRIPT", "separate_dml.py")
}

/// Tìm Python portable theo thứ tự:
/// `NZM_PYTHON` -> `<workspace>/.venv/Scripts/python.exe`
/// -> `<workspace>/shared/py312/Scripts/python.exe`
/// -> `python`.
pub fn find_python() -> PathBuf {
    if let Ok(env) = std::env::var("NZM_PYTHON") {
        let trimmed = env.trim();
        if !trimmed.is_empty() {
            let p = PathBuf::from(trimmed);
            if p.is_file() {
                return p;
            }
        }
    }
    let mut roots = Vec::new();
    if let Some(root) = workspace_root_from_exe() {
        roots.push(root);
    }
    if let Ok(cwd) = std::env::current_dir() {
        if !roots.iter().any(|r| r == &cwd) {
            roots.push(cwd);
        }
    }
    for root in &roots {
        let candidates = [
            root.join(".venv").join("Scripts").join("python.exe"),
            root.join("shared").join("py312").join("Scripts").join("python.exe"),
        ];
        for cand in candidates {
            if cand.is_file() {
                return cand;
            }
        }
    }
    PathBuf::from("python")
}

pub(crate) fn read_timeout_secs(env_name: &str, default_secs: u64) -> u64 {
    std::env::var(env_name)
        .ok()
        .and_then(|s| s.trim().parse::<u64>().ok())
        .filter(|&v| v > 0)
        .unwrap_or(default_secs)
}

/// Chạy sidecar Python trả JSON trên stdout và tiến trình JSONL trên stderr.
/// Đọc cả `stdout` và `stderr` trên thread riêng để chống deadlock pipe, có timeout & `kill()`.
pub(crate) fn run_python_json(
    mut cmd: Command,
    tool_label: &str,
    timeout_env: &str,
    default_timeout_s: u64,
    progress: &mut dyn FnMut(&str, f64),
) -> Result<Value> {
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd
        .spawn()
        .map_err(|e| Error::Other(format!("không chạy được {tool_label}: {e}")))?;

    let stdout_thread = child.stdout.take().map(|mut stdout| {
        std::thread::spawn(move || {
            let mut buf = Vec::new();
            let _ = stdout.read_to_end(&mut buf);
            String::from_utf8_lossy(&buf).into_owned()
        })
    });

    let (err_tx, err_rx) = mpsc::channel::<String>();
    let stderr_thread = child.stderr.take().map(|stderr| {
        std::thread::spawn(move || {
            let reader = BufReader::new(stderr);
            for line in reader.lines().map_while(|l| l.ok()) {
                if err_tx.send(line).is_err() {
                    break;
                }
            }
        })
    });

    let timeout_s = read_timeout_secs(timeout_env, default_timeout_s);
    let deadline = Instant::now() + Duration::from_secs(timeout_s);
    let mut err_tail = Vec::new();
    let handle_err_line = |line: String, tail: &mut Vec<String>, progress: &mut dyn FnMut(&str, f64)| {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            return;
        }
        if let Ok(evt) = serde_json::from_str::<Value>(trimmed) {
            if let (Some(st), Some(p)) = (evt["stage"].as_str(), evt["progress"].as_f64()) {
                progress(st, p);
                return;
            }
        }
        tail.push(trimmed.to_string());
        if tail.len() > 20 {
            tail.remove(0);
        }
    };

    let status = loop {
        while let Ok(line) = err_rx.try_recv() {
            handle_err_line(line, &mut err_tail, progress);
        }
        if let Some(st) = child.try_wait()? {
            break st;
        }
        if Instant::now() >= deadline {
            let _ = child.kill();
            let _ = child.wait();
            if let Some(th) = stderr_thread {
                let _ = th.join();
            }
            if let Some(th) = stdout_thread {
                let _ = th.join();
            }
            return Err(Error::Other(format!(
                "{tool_label} quá thời gian chờ ({timeout_s}s, cấu hình qua {timeout_env})"
            )));
        }
        if let Ok(line) = err_rx.recv_timeout(Duration::from_millis(100)) {
            handle_err_line(line, &mut err_tail, progress);
        }
    };

    if let Some(th) = stderr_thread {
        let _ = th.join();
    }
    while let Ok(line) = err_rx.try_recv() {
        handle_err_line(line, &mut err_tail, progress);
    }
    let stdout = stdout_thread
        .and_then(|th| th.join().ok())
        .unwrap_or_default();
    let stdout_trimmed = stdout.trim();
    let v: Value = serde_json::from_str(stdout_trimmed).map_err(|_| {
        Error::Other(format!(
            "{tool_label} không trả về JSON hợp lệ (mã {:?}): {} | {}",
            status.code(),
            stdout_trimmed,
            err_tail.join(" | ")
        ))
    })?;
    if !status.success() || v["ok"] != true {
        let msg = v["error"]
            .as_str()
            .map(str::to_string)
            .unwrap_or_else(|| format!("{tool_label} lỗi (mã {:?})", status.code()));
        return Err(Error::Other(msg));
    }
    Ok(v)
}

pub fn validate_separate_request(req: &SeparateRequest) -> Result<()> {
    if !matches!(req.stem.as_str(), "vocals" | "music" | "both") {
        return Err(Error::invalid(
            "stem",
            format!("stem không hợp lệ `{}` (vocals|music|both)", req.stem),
        ));
    }
    if !matches!(req.backend.as_str(), "auto" | "gpu" | "cpu") {
        return Err(Error::invalid(
            "backend",
            format!("backend không hợp lệ `{}` (auto|gpu|cpu)", req.backend),
        ));
    }
    if let Some(b) = req.block_s {
        if !(b.is_finite() && b > 0.0) {
            return Err(Error::invalid(
                "block_s",
                format!("block_s phải hữu hạn và > 0 (nhận {b})"),
            ));
        }
    }
    if let Some(c) = req.context_s {
        if !(c.is_finite() && c >= 0.0) {
            return Err(Error::invalid(
                "context_s",
                format!("context_s phải hữu hạn và >= 0 (nhận {c})"),
            ));
        }
    }
    if let Some(sr) = req.sample_rate {
        if !matches!(sr, 16_000 | 44_100 | 48_000) {
            return Err(Error::invalid(
                "sample_rate",
                format!("sample_rate không hợp lệ `{sr}` (16000|44100|48000)"),
            ));
        }
    }
    if let Some(ov) = req.overlap {
        if !(ov.is_finite() && (0.0..1.0).contains(&ov)) {
            return Err(Error::invalid(
                "overlap",
                format!("overlap phải trong khoảng [0, 1) (nhận {ov})"),
            ));
        }
    }
    Ok(())
}

pub fn run_separate(
    req: &SeparateRequest,
    progress: &mut dyn FnMut(&str, f64),
) -> Result<SeparateReport> {
    validate_separate_request(req)?;
    if !req.input.is_file() {
        return Err(Error::Other(format!(
            "không thấy file đầu vào: {}",
            req.input.display()
        )));
    }
    let ai_dir = resolve_ai_dir();
    let models_dir = resolve_models_dir(req.models_dir.as_deref());
    let script = find_separate_script(&ai_dir).ok_or_else(|| {
        Error::Other("Thiếu tools/separate_dml.py (cạnh workspace hoặc NZM-AI/).".to_string())
    })?;
    let py = find_python();

    let mut cmd = Command::new(&py);
    cmd.arg(&script)
        .arg(&req.input)
        .arg("--stem")
        .arg(&req.stem)
        .arg("--out-dir")
        .arg(&req.out_dir)
        .arg("--backend")
        .arg(&req.backend)
        .arg("--json");

    if let Some(m) = req.model.as_deref().filter(|s| !s.is_empty()) {
        cmd.arg("--model").arg(m);
    }
    if let Some(sr) = req.sample_rate {
        cmd.arg("--sr").arg(sr.to_string());
    }
    if req.mono {
        cmd.arg("--mono");
    }
    if let Some(b) = req.block_s {
        cmd.arg("--block-s").arg(b.to_string());
    }
    if let Some(c) = req.context_s {
        cmd.arg("--context-s").arg(c.to_string());
    }
    if let Some(idx) = req.audio_index {
        cmd.arg("--audio-index").arg(idx.to_string());
    }
    if let Some(ov) = req.overlap {
        cmd.arg("--overlap").arg(ov.to_string());
    }
    cmd.env("NZM_MODELS_DIR", &models_dir);

    let v = run_python_json(
        cmd,
        &format!("separate_dml.py ({})", py.display()),
        "NZM_SEPARATE_TIMEOUT_S",
        1800,
        progress,
    )?;
    serde_json::from_value(v)
        .map_err(|e| Error::Decode(format!("lỗi đọc báo cáo separate_dml.py: {e}")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_invalid_stem_backend_and_numeric_params() {
        let mut req = SeparateRequest {
            input: PathBuf::from(file!()),
            out_dir: std::env::temp_dir(),
            stem: "drums".to_string(),
            ..Default::default()
        };
        assert!(run_separate(&req, &mut |_, _| {}).unwrap_err().to_string().contains("stem"));

        req.stem = "vocals".to_string();
        req.backend = "cuda".to_string();
        assert!(run_separate(&req, &mut |_, _| {}).unwrap_err().to_string().contains("backend"));

        req.backend = "auto".to_string();
        req.block_s = Some(0.0);
        assert!(validate_separate_request(&req).unwrap_err().to_string().contains("block_s"));

        req.block_s = Some(f64::NAN);
        assert!(validate_separate_request(&req).unwrap_err().to_string().contains("block_s"));

        req.block_s = Some(60.0);
        req.context_s = Some(-1.0);
        assert!(validate_separate_request(&req).unwrap_err().to_string().contains("context_s"));

        req.context_s = Some(2.0);
        req.sample_rate = Some(22_050);
        assert!(validate_separate_request(&req).unwrap_err().to_string().contains("sample_rate"));

        req.sample_rate = Some(44_100);
        req.overlap = Some(1.0);
        assert!(validate_separate_request(&req).unwrap_err().to_string().contains("overlap"));

        req.overlap = Some(0.25);
        req.audio_index = Some(1);
        assert!(validate_separate_request(&req).is_ok());
    }

    #[test]
    fn rejects_missing_input_file() {
        let req = SeparateRequest {
            input: PathBuf::from("khong_ton_tai_xyz.wav"),
            out_dir: std::env::temp_dir(),
            ..Default::default()
        };
        let err = run_separate(&req, &mut |_, _| {}).unwrap_err();
        assert!(err.to_string().contains("không thấy file"));
    }

    #[test]
    fn parses_separate_report_json() {
        let raw = r#"{
            "ok": true,
            "backend_used": "dml",
            "model": "mdx-vocals-v1",
            "sample_rate": 44100,
            "outputs": { "vocals": "out/vocals.wav", "music": "out/music.wav" },
            "duration": 12.5,
            "elapsed_ms": 1234
        }"#;
        let rep: SeparateReport = serde_json::from_str(raw).unwrap();
        assert!(rep.ok);
        assert_eq!(rep.backend_used, "dml");
        assert_eq!(rep.sample_rate, 44100);
        assert_eq!(rep.outputs.len(), 2);
        assert!(rep.warnings.is_empty());
    }
}
