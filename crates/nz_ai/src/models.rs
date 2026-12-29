//! Danh mục model & runtime AI, tải nguyên tử (`.part` + resume), kiểm chứng SHA-256 và xóa.

use crate::sha256;
use nz_core::{Error, Result};
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

#[cfg(windows)]
use std::os::windows::process::CommandExt;
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum ModelKind {
    RuntimeZip,
    WhisperModel,
    VadModel,
}

#[derive(Clone, Copy, Debug)]
pub struct ModelSpec {
    pub id: &'static str,
    pub kind: ModelKind,
    pub description: &'static str,
    pub url: &'static str,
    /// Đường dẫn tương đối: với `RuntimeZip` là thư mục đích dưới `NZM-AI/`, với model là file đích dưới `models/`.
    pub rel_path: &'static str,
    pub size_mb: f64,
    /// Tên file kiểm tra đã cài với `RuntimeZip` (tìm cả trực tiếp lẫn trong thư mục con `Release/`).
    pub entry_file: Option<&'static str>,
    /// Mã SHA-256 chính thức đã kiểm chứng của file tải về (model `.bin` hoặc archive `.zip`).
    pub expected_sha256: &'static str,
}

pub const CATALOG: &[ModelSpec] = &[
    ModelSpec {
        id: "whisper-runtime",
        kind: ModelKind::RuntimeZip,
        description: "whisper.cpp b5907 Windows x64 (CPU AVX2/SSE, không cần CUDA)",
        url: "https://github.com/ggml-org/whisper.cpp/releases/download/b5907/whisper-bin-x64.zip",
        rel_path: "whisper",
        size_mb: 8.74,
        entry_file: Some("whisper-cli.exe"),
        expected_sha256: "ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b",
    },
    ModelSpec {
        id: "whisper-runtime-blas",
        kind: ModelKind::RuntimeZip,
        description: "whisper.cpp b5907 Windows x64 (OpenBLAS tăng tốc CPU)",
        url: "https://github.com/ggml-org/whisper.cpp/releases/download/b5907/whisper-blas-bin-x64.zip",
        rel_path: "whisper",
        size_mb: 20.94,
        entry_file: Some("whisper-cli.exe"),
        expected_sha256: "98a4691eb23a3a2afe91b0773bea5b2b4bcd5e7432a49e588724e84268711f11",
    },
    ModelSpec {
        id: "whisper-runtime-vulkan",
        kind: ModelKind::RuntimeZip,
        description: "whisper.cpp Windows x64 (Vulkan GPU, không cần CUDA)",
        url: "https://github.com/jerryshell/whisper.cpp-windows-vulkan-bin/releases/download/v1.0.0/whisper.cpp-windows-vulkan.zip",
        rel_path: "whisper",
        size_mb: 17.49,
        entry_file: Some("whisper-cli.exe"),
        expected_sha256: "a5d408c72e460433b39875f74a0b6e27e60a3724301d478fe9873db7ff4098e0",
    },
    ModelSpec {
        id: "silero-vad",
        kind: ModelKind::VadModel,
        description: "Silero VAD v5.1.2 GGML (lọc im lặng, chống bịa chữ)",
        url: "https://huggingface.co/ggml-org/whisper-vad/resolve/main/ggml-silero-v5.1.2.bin",
        rel_path: "silero-vad/ggml-silero-v5.1.2.bin",
        size_mb: 0.84,
        entry_file: None,
        expected_sha256: "29940d98d42b91fbd05ce489f3ecf7c72f0a42f027e4875919a28fb4c04ea2cf",
    },
    ModelSpec {
        id: "tiny-q5",
        kind: ModelKind::WhisperModel,
        description: "Whisper tiny (q5_1) — siêu nhanh cho test/nháp",
        url: "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny-q5_1.bin",
        rel_path: "whisper/ggml-tiny-q5_1.bin",
        size_mb: 30.66,
        entry_file: None,
        expected_sha256: "818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7",
    },
    ModelSpec {
        id: "small-q5",
        kind: ModelKind::WhisperModel,
        description: "Whisper small (q5_1) — cân bằng tốc độ/chính xác tiếng Việt",
        url: "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small-q5_1.bin",
        rel_path: "whisper/ggml-small-q5_1.bin",
        size_mb: 181.28,
        entry_file: None,
        expected_sha256: "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb",
    },
    ModelSpec {
        id: "large-v3-turbo-q5",
        kind: ModelKind::WhisperModel,
        description: "Whisper large-v3-turbo (q5_0) — độ chính xác cao nhất",
        url: "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin",
        rel_path: "whisper/ggml-large-v3-turbo-q5_0.bin",
        size_mb: 547.45,
        entry_file: None,
        expected_sha256: "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
    },
];

#[derive(Clone, Debug, Serialize)]
pub struct ModelStatus {
    pub id: String,
    pub kind: ModelKind,
    pub description: String,
    pub size_mb: f64,
    pub installed: bool,
    pub path: String,
    pub bytes: u64,
    pub sha256_recorded: Option<String>,
}

#[derive(Clone, Debug, Serialize)]
pub struct VerifyResult {
    pub id: String,
    pub ok: bool,
    pub status: String,
    pub path: String,
    pub expected_sha256: Option<String>,
    pub actual_sha256: Option<String>,
}

pub fn find_spec(id: &str) -> Option<&'static ModelSpec> {
    CATALOG.iter().find(|s| s.id == id)
}

/// Tìm thư mục gốc workspace nếu exe đang nằm trong `dist/` hoặc `target/release/`.
fn workspace_root_from_exe() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let mut cur = exe.parent()?;
    for _ in 0..4 {
        if cur.join("Cargo.toml").is_file() || cur.join("models").is_dir() || cur.join("dist").is_dir() {
            return Some(cur.to_path_buf());
        }
        cur = cur.parent()?;
    }
    None
}

pub fn resolve_models_dir(override_dir: Option<&Path>) -> PathBuf {
    if let Some(d) = override_dir {
        return d.to_path_buf();
    }
    if let Ok(env) = std::env::var("NZM_MODELS_DIR") {
        let trimmed = env.trim();
        if !trimmed.is_empty() {
            return PathBuf::from(trimmed);
        }
    }
    if let Some(root) = workspace_root_from_exe() {
        return root.join("models");
    }
    std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.join("models")))
        .unwrap_or_else(|| PathBuf::from("models"))
}

pub fn resolve_ai_dir() -> PathBuf {
    if let Ok(env) = std::env::var("NZM_AI_DIR") {
        let trimmed = env.trim();
        if !trimmed.is_empty() {
            return PathBuf::from(trimmed);
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let beside = dir.join("NZM-AI");
            if beside.is_dir() {
                return beside;
            }
        }
    }
    if let Some(root) = workspace_root_from_exe() {
        return root.join("NZM-AI");
    }
    std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.join("NZM-AI")))
        .unwrap_or_else(|| PathBuf::from("NZM-AI"))
}

pub fn spec_target_path(spec: &ModelSpec, models_dir: &Path, ai_dir: &Path) -> PathBuf {
    match spec.kind {
        ModelKind::RuntimeZip => ai_dir.join(spec.rel_path),
        ModelKind::WhisperModel | ModelKind::VadModel => models_dir.join(spec.rel_path),
    }
}

pub fn find_entry_in_dir(dir: &Path, name: &str) -> Option<PathBuf> {
    find_entry_in_dir_depth(dir, name, 4)
}

fn find_entry_in_dir_depth(dir: &Path, name: &str, max_depth: usize) -> Option<PathBuf> {
    let direct = dir.join(name);
    if direct.is_file() {
        return Some(direct);
    }
    let release = dir.join("Release").join(name);
    if release.is_file() {
        return Some(release);
    }
    if max_depth == 0 {
        return None;
    }
    if let Ok(entries) = fs::read_dir(dir) {
        for e in entries.flatten() {
            let p = e.path();
            if p.is_dir() {
                if let Some(hit) = find_entry_in_dir_depth(&p, name, max_depth - 1) {
                    return Some(hit);
                }
            }
        }
    }
    None
}

fn sha_sidecar(path: &Path) -> PathBuf {
    let mut name = path.file_name().unwrap_or_default().to_os_string();
    name.push(".sha256");
    path.with_file_name(name)
}

fn read_sidecar_hash(path: &Path) -> Option<String> {
    let raw = fs::read_to_string(sha_sidecar(path)).ok()?;
    let h = raw.split_whitespace().next()?.trim().to_ascii_lowercase();
    if h.len() == 64 && h.bytes().all(|b| b.is_ascii_hexdigit()) {
        Some(h)
    } else {
        None
    }
}

fn read_runtime_id(dir: &Path) -> Option<String> {
    let raw = fs::read_to_string(dir.join(".runtime-id")).ok()?;
    let id = raw.trim();
    if id.is_empty() { None } else { Some(id.to_string()) }
}

fn read_archive_sha256(dir: &Path) -> Option<String> {
    let raw = fs::read_to_string(dir.join(".archive.sha256")).ok()?;
    let h = raw.split_whitespace().next()?.trim().to_ascii_lowercase();
    if h.len() == 64 && h.bytes().all(|b| b.is_ascii_hexdigit()) {
        Some(h)
    } else {
        None
    }
}

pub fn list_models(models_dir: &Path, ai_dir: &Path) -> Vec<ModelStatus> {
    CATALOG
        .iter()
        .map(|spec| {
            let target = spec_target_path(spec, models_dir, ai_dir);
            let (installed, path, bytes, sha256_recorded) = match spec.kind {
                ModelKind::RuntimeZip => {
                    let entry = spec.entry_file.and_then(|name| find_entry_in_dir(&target, name));
                    let runtime_id = read_runtime_id(&target);
                    let matches_variant = runtime_id
                        .as_deref()
                        .is_none_or(|rid| rid == spec.id);
                    let ok = entry.is_some() && matches_variant;
                    let sz = if ok {
                        entry
                            .as_ref()
                            .and_then(|p| fs::metadata(p).ok().map(|m| m.len()))
                            .unwrap_or(0)
                    } else {
                        0
                    };
                    let marker = target.join(".archive.sha256");
                    let rec = if ok {
                        fs::read_to_string(&marker)
                            .ok()
                            .and_then(|s| s.split_whitespace().next().map(|h| h.to_ascii_lowercase()))
                    } else {
                        None
                    };
                    (ok, entry.unwrap_or(target).display().to_string(), sz, rec)
                }
                ModelKind::WhisperModel | ModelKind::VadModel => {
                    let sz = fs::metadata(&target).map(|m| m.len()).unwrap_or(0);
                    let ok = target.is_file() && sz > 0;
                    (ok, target.display().to_string(), sz, read_sidecar_hash(&target))
                }
            };
            ModelStatus {
                id: spec.id.to_string(),
                kind: spec.kind,
                description: spec.description.to_string(),
                size_mb: spec.size_mb,
                installed,
                path,
                bytes,
                sha256_recorded,
            }
        })
        .collect()
}

fn run_curl_download(url: &str, dest_part: &Path) -> Result<()> {
    let mut cmd = Command::new("curl.exe");
    cmd.arg("-L")
        .arg("-C")
        .arg("-")
        .arg("--proto")
        .arg("=https")
        .arg("--connect-timeout")
        .arg("30")
        .arg("--max-time")
        .arg("600")
        .arg("--fail")
        .arg("--retry")
        .arg("2")
        .arg("--silent")
        .arg("--show-error")
        .arg("-A")
        .arg("nZ-Media/0.1")
        .arg("-o")
        .arg(dest_part)
        .arg(url);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let out = cmd
        .output()
        .map_err(|e| Error::Other(format!("không gọi được curl.exe để tải model: {e}")))?;
    if !out.status.success() {
        let stderr = String::from_utf8_lossy(&out.stderr).trim().to_string();
        return Err(Error::Other(format!("tải thất bại ({url}): {stderr}")));
    }
    Ok(())
}

fn extract_zip_to(zip_path: &Path, dest_dir: &Path) -> Result<()> {
    let script = concat!(
        "$ErrorActionPreference = 'Stop'; ",
        "Add-Type -AssemblyName System.IO.Compression.FileSystem; ",
        "$zipPath = $env:NZM_ZIP_PATH; ",
        "$destFull = [System.IO.Path]::GetFullPath($env:NZM_DEST_DIR); ",
        "$destPrefix = if ($destFull.EndsWith([System.IO.Path]::DirectorySeparatorChar) -or $destFull.EndsWith([System.IO.Path]::AltDirectorySeparatorChar)) { $destFull } else { $destFull + [System.IO.Path]::DirectorySeparatorChar }; ",
        "[System.IO.Directory]::CreateDirectory($destFull) | Out-Null; ",
        "$archive = [System.IO.Compression.ZipFile]::OpenRead($zipPath); ",
        "try { ",
        "  foreach ($entry in $archive.Entries) { ",
        "    if ([System.IO.Path]::IsPathRooted($entry.FullName)) { throw ('Zip Slip rejected (rooted path): ' + $entry.FullName) }; ",
        "    $targetPath = [System.IO.Path]::GetFullPath((Join-Path $destFull $entry.FullName)); ",
        "    $ok = $targetPath.Equals($destFull, [System.StringComparison]::OrdinalIgnoreCase) -or $targetPath.StartsWith($destPrefix, [System.StringComparison]::OrdinalIgnoreCase); ",
        "    if (-not $ok) { throw ('Zip Slip rejected (path traversal): ' + $entry.FullName) }; ",
        "  }; ",
        "  foreach ($entry in $archive.Entries) { ",
        "    $targetPath = [System.IO.Path]::GetFullPath((Join-Path $destFull $entry.FullName)); ",
        "    if ([string]::IsNullOrEmpty($entry.Name)) { ",
        "      [System.IO.Directory]::CreateDirectory($targetPath) | Out-Null; ",
        "    } else { ",
        "      $parent = [System.IO.Path]::GetDirectoryName($targetPath); ",
        "      if (-not [string]::IsNullOrEmpty($parent)) { [System.IO.Directory]::CreateDirectory($parent) | Out-Null }; ",
        "      [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $targetPath, $true); ",
        "    } ",
        "  } ",
        "} finally { $archive.Dispose() }"
    );
    let mut cmd = Command::new("powershell");
    cmd.args(["-NoProfile", "-NonInteractive", "-Command", script])
        .env("NZM_ZIP_PATH", zip_path)
        .env("NZM_DEST_DIR", dest_dir);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let out = cmd
        .output()
        .map_err(|e| Error::Other(format!("không giải nén được archive: {e}")))?;
    if !out.status.success() {
        let stderr = String::from_utf8_lossy(&out.stderr).trim().to_string();
        return Err(Error::Other(format!("giải nén thất bại: {stderr}")));
    }
    Ok(())
}

fn check_expected_sha256(id: &str, expected: &str, actual: &str, cleanup: &Path) -> Result<()> {
    if actual != expected {
        let _ = fs::remove_file(cleanup);
        return Err(Error::Other(format!(
            "SHA-256 không khớp cho `{id}`: expected={expected}, actual={actual}"
        )));
    }
    Ok(())
}

pub fn download_model(
    id: &str,
    models_dir: &Path,
    ai_dir: &Path,
    progress: &mut dyn FnMut(&str, f64),
) -> Result<ModelStatus> {
    let spec = find_spec(id).ok_or_else(|| Error::invalid("model", format!("không có model `{id}`")))?;
    let target = spec_target_path(spec, models_dir, ai_dir);
    progress(&format!("Đang tải {id} ({:.1} MB)...", spec.size_mb), 0.05);

    match spec.kind {
        ModelKind::WhisperModel | ModelKind::VadModel => {
            if let Some(parent) = target.parent() {
                fs::create_dir_all(parent)?;
            }
            let part = target.with_extension(format!(
                "{}.part",
                target.extension().and_then(|s| s.to_str()).unwrap_or("bin")
            ));
            run_curl_download(spec.url, &part)?;
            let digest = sha256::hash_file_hex(&part)?;
            let size = fs::metadata(&part)?.len();
            if size == 0 {
                let _ = fs::remove_file(&part);
                return Err(Error::Other(format!("file tải về rỗng: {id}")));
            }
            check_expected_sha256(id, spec.expected_sha256, &digest, &part)?;
            if target.exists() {
                fs::remove_file(&target)?;
            }
            fs::rename(&part, &target)?;
            fs::write(sha_sidecar(&target), format!("{digest}  {}\n", target.file_name().unwrap_or_default().to_string_lossy()))?;
            progress(&format!("Đã tải và kiểm chứng {id}"), 1.0);
            Ok(ModelStatus {
                id: spec.id.to_string(),
                kind: spec.kind,
                description: spec.description.to_string(),
                size_mb: spec.size_mb,
                installed: true,
                path: target.display().to_string(),
                bytes: size,
                sha256_recorded: Some(digest),
            })
        }
        ModelKind::RuntimeZip => {
            fs::create_dir_all(ai_dir)?;
            let pid = std::process::id();
            let zip_part = ai_dir.join(format!("{}-{pid}.zip.part", spec.id));
            let zip_file = ai_dir.join(format!("{}-{pid}.zip", spec.id));
            let staging = ai_dir.join(format!(".staging-{}-{pid}", spec.id));
            if staging.exists() {
                let _ = fs::remove_dir_all(&staging);
            }
            run_curl_download(spec.url, &zip_part)?;
            let digest = sha256::hash_file_hex(&zip_part)?;
            check_expected_sha256(id, spec.expected_sha256, &digest, &zip_part)?;
            if zip_file.exists() {
                fs::remove_file(&zip_file)?;
            }
            fs::rename(&zip_part, &zip_file)?;
            progress(&format!("Đang giải nén {id}..."), 0.65);
            fs::create_dir_all(&staging)?;
            let ext_res = extract_zip_to(&zip_file, &staging);
            let _ = fs::remove_file(&zip_file);
            if let Err(e) = ext_res {
                let _ = fs::remove_dir_all(&staging);
                return Err(e);
            }
            let entry = spec
                .entry_file
                .and_then(|name| find_entry_in_dir(&staging, name))
                .ok_or_else(|| {
                    let _ = fs::remove_dir_all(&staging);
                    Error::Other(format!("archive `{id}` không chứa {}", spec.entry_file.unwrap_or("entry")))
                })?;
            let src_root = entry.parent().unwrap_or(&staging).to_path_buf();
            let backup = target.with_file_name(format!("{}.bak-{pid}", spec.rel_path));
            if backup.exists() {
                let _ = fs::remove_dir_all(&backup);
            }
            let had_target = target.exists();
            if had_target {
                fs::rename(&target, &backup)?;
            }
            let swap_res = fs::rename(&src_root, &target).or_else(|_| {
                let _ = fs::remove_dir_all(&target);
                fs::create_dir_all(&target)?;
                copy_dir_all(&src_root, &target)
            });
            if let Err(e) = swap_res {
                let _ = fs::remove_dir_all(&target);
                if had_target && backup.exists() {
                    let _ = fs::rename(&backup, &target);
                }
                let _ = fs::remove_dir_all(&staging);
                return Err(e.into());
            }
            if had_target && backup.exists() {
                let _ = fs::remove_dir_all(&backup);
            }
            let _ = fs::remove_dir_all(&staging);
            fs::write(target.join(".archive.sha256"), format!("{digest}  {id}\n"))?;
            fs::write(target.join(".runtime-id"), id)?;
            let final_entry = spec
                .entry_file
                .and_then(|name| find_entry_in_dir(&target, name))
                .unwrap_or_else(|| target.clone());
            let size = fs::metadata(&final_entry).map(|m| m.len()).unwrap_or(0);
            progress(&format!("Đã cài runtime {id}"), 1.0);
            Ok(ModelStatus {
                id: spec.id.to_string(),
                kind: spec.kind,
                description: spec.description.to_string(),
                size_mb: spec.size_mb,
                installed: true,
                path: final_entry.display().to_string(),
                bytes: size,
                sha256_recorded: Some(digest),
            })
        }
    }
}

fn copy_dir_all(src: &Path, dst: &Path) -> std::io::Result<()> {
    for entry in fs::read_dir(src)? {
        let entry = entry?;
        let ty = entry.file_type()?;
        let to = dst.join(entry.file_name());
        if ty.is_dir() {
            fs::create_dir_all(&to)?;
            copy_dir_all(&entry.path(), &to)?;
        } else {
            fs::copy(entry.path(), to)?;
        }
    }
    Ok(())
}

pub fn verify_models(filter_id: Option<&str>, models_dir: &Path, ai_dir: &Path) -> Result<Vec<VerifyResult>> {
    let specs: Vec<&ModelSpec> = match filter_id {
        Some(id) => vec![find_spec(id).ok_or_else(|| Error::invalid("model", format!("không có model `{id}`")))?],
        None => CATALOG.iter().collect(),
    };
    let mut results = Vec::new();
    for spec in specs {
        let target = spec_target_path(spec, models_dir, ai_dir);
        match spec.kind {
            ModelKind::RuntimeZip => {
                let entry = spec.entry_file.and_then(|n| find_entry_in_dir(&target, n));
                let runtime_id = read_runtime_id(&target);
                let actual_archive_sha = read_archive_sha256(&target);
                let expected = Some(spec.expected_sha256.to_string());
                let (ok, status) = match (entry.is_some(), runtime_id.as_deref()) {
                    (false, _) => (false, "missing"),
                    (true, Some(rid)) if rid != spec.id => (false, "other_variant"),
                    (true, _) => match actual_archive_sha.as_deref() {
                        Some(actual) if actual != spec.expected_sha256 => (false, "sha256_mismatch"),
                        _ => (true, "ok"),
                    },
                };
                results.push(VerifyResult {
                    id: spec.id.to_string(),
                    ok,
                    status: status.to_string(),
                    path: entry.unwrap_or(target).display().to_string(),
                    expected_sha256: expected,
                    actual_sha256: actual_archive_sha,
                });
            }
            ModelKind::WhisperModel | ModelKind::VadModel => {
                let expected = Some(spec.expected_sha256.to_string());
                if !target.is_file() {
                    results.push(VerifyResult {
                        id: spec.id.to_string(),
                        ok: false,
                        status: "missing".to_string(),
                        path: target.display().to_string(),
                        expected_sha256: expected,
                        actual_sha256: None,
                    });
                    continue;
                }
                let size = fs::metadata(&target).map(|m| m.len()).unwrap_or(0);
                if size == 0 {
                    results.push(VerifyResult {
                        id: spec.id.to_string(),
                        ok: false,
                        status: "empty".to_string(),
                        path: target.display().to_string(),
                        expected_sha256: expected,
                        actual_sha256: None,
                    });
                    continue;
                }
                let actual = sha256::hash_file_hex(&target)?;
                let (ok, status) = if actual == spec.expected_sha256 {
                    (true, "ok")
                } else {
                    (false, "sha256_mismatch")
                };
                results.push(VerifyResult {
                    id: spec.id.to_string(),
                    ok,
                    status: status.to_string(),
                    path: target.display().to_string(),
                    expected_sha256: expected,
                    actual_sha256: Some(actual),
                });
            }
        }
    }
    Ok(results)
}

pub fn remove_model(id: &str, models_dir: &Path, ai_dir: &Path) -> Result<bool> {
    let spec = find_spec(id).ok_or_else(|| Error::invalid("model", format!("không có model `{id}`")))?;
    let target = spec_target_path(spec, models_dir, ai_dir);
    let mut removed = false;
    match spec.kind {
        ModelKind::RuntimeZip => {
            if target.exists() {
                fs::remove_dir_all(&target)?;
                removed = true;
            }
        }
        ModelKind::WhisperModel | ModelKind::VadModel => {
            if target.exists() {
                fs::remove_file(&target)?;
                removed = true;
            }
            let sc = sha_sidecar(&target);
            if sc.exists() {
                let _ = fs::remove_file(&sc);
            }
        }
    }
    Ok(removed)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(tag: &str) -> PathBuf {
        let p = std::env::temp_dir().join(format!(
            "nz_ai_models_{}_{}_{}",
            tag,
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir_all(&p).unwrap();
        p
    }

    #[test]
    fn catalog_contains_core_entries_and_pinned_hashes() {
        for id in [
            "whisper-runtime",
            "whisper-runtime-blas",
            "whisper-runtime-vulkan",
            "silero-vad",
            "tiny-q5",
            "small-q5",
            "large-v3-turbo-q5",
        ] {
            let spec = find_spec(id).unwrap_or_else(|| panic!("missing spec {id}"));
            assert_eq!(spec.expected_sha256.len(), 64, "bad sha length for {id}");
            assert!(
                spec.expected_sha256.bytes().all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase()),
                "bad sha chars for {id}"
            );
        }
    }

    #[test]
    fn list_verify_and_remove_detects_corruption_and_ignores_spoofed_sidecar() {
        let root = temp_dir("verify");
        let models = root.join("models");
        let ai = root.join("NZM-AI");
        let spec = find_spec("silero-vad").unwrap();
        let target = spec_target_path(spec, &models, &ai);
        fs::create_dir_all(target.parent().unwrap()).unwrap();
        // Fake bytes with a matching sidecar must STILL fail against the pinned expected_sha256.
        fs::write(&target, b"hello vad").unwrap();
        let spoofed = sha256::hash_bytes_hex(b"hello vad");
        fs::write(sha_sidecar(&target), format!("{spoofed}  ggml-silero-v5.1.2.bin\n")).unwrap();

        let bad_res = verify_models(Some("silero-vad"), &models, &ai).unwrap();
        assert_eq!(bad_res.len(), 1);
        assert!(!bad_res[0].ok);
        assert_eq!(bad_res[0].status, "sha256_mismatch");
        assert_eq!(bad_res[0].expected_sha256.as_deref(), Some(spec.expected_sha256));
        assert_eq!(bad_res[0].actual_sha256.as_deref(), Some(spoofed.as_str()));

        // check_expected_sha256 removes the staging file on mismatch
        let part = root.join("tmp.part");
        fs::write(&part, b"bad").unwrap();
        assert!(check_expected_sha256("silero-vad", spec.expected_sha256, &spoofed, &part).is_err());
        assert!(!part.exists());
        assert!(check_expected_sha256("silero-vad", &spoofed, &spoofed, &part).is_ok());

        assert!(remove_model("silero-vad", &models, &ai).unwrap());
        assert!(!target.exists());
        assert!(!sha_sidecar(&target).exists());
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn runtime_variant_mismatch_and_archive_sha_checked() {
        let root = temp_dir("variant");
        let models = root.join("models");
        let ai = root.join("NZM-AI");
        let rt_dir = ai.join("whisper");
        fs::create_dir_all(&rt_dir).unwrap();
        fs::write(rt_dir.join("whisper-cli.exe"), b"fake").unwrap();
        fs::write(rt_dir.join(".runtime-id"), "whisper-runtime").unwrap();
        let base_spec = find_spec("whisper-runtime").unwrap();
        fs::write(
            rt_dir.join(".archive.sha256"),
            format!("{}  whisper-runtime\n", base_spec.expected_sha256),
        )
        .unwrap();

        let listed = list_models(&models, &ai);
        let base = listed.iter().find(|m| m.id == "whisper-runtime").unwrap();
        let blas = listed.iter().find(|m| m.id == "whisper-runtime-blas").unwrap();
        assert!(base.installed);
        assert!(!blas.installed);

        let v_base = verify_models(Some("whisper-runtime"), &models, &ai).unwrap();
        let v_blas = verify_models(Some("whisper-runtime-blas"), &models, &ai).unwrap();
        assert!(v_base[0].ok && v_base[0].status == "ok");
        assert_eq!(v_base[0].expected_sha256.as_deref(), Some(base_spec.expected_sha256));
        assert_eq!(v_base[0].actual_sha256.as_deref(), Some(base_spec.expected_sha256));
        assert!(!v_blas[0].ok && v_blas[0].status == "other_variant");

        // Tamper archive sha sidecar -> verify must flag sha256_mismatch
        fs::write(rt_dir.join(".archive.sha256"), format!("{}\n", "0".repeat(64))).unwrap();
        let v_bad = verify_models(Some("whisper-runtime"), &models, &ai).unwrap();
        assert!(!v_bad[0].ok);
        assert_eq!(v_bad[0].status, "sha256_mismatch");
        let _ = fs::remove_dir_all(&root);
    }

    #[cfg(windows)]
    #[test]
    fn extract_zip_to_rejects_zip_slip() {
        let root = temp_dir("zipslip");
        let zip_path = root.join("evil.zip");
        let dest = root.join("dest");
        fs::create_dir_all(&dest).unwrap();

        // Build a minimal zip containing `../evil.txt` via .NET ZipArchive
        let ps = concat!(
            "$ErrorActionPreference = 'Stop'; ",
            "Add-Type -AssemblyName System.IO.Compression; ",
            "Add-Type -AssemblyName System.IO.Compression.FileSystem; ",
            "$z = [System.IO.Compression.ZipFile]::Open($env:NZM_ZIP_PATH, [System.IO.Compression.ZipArchiveMode]::Create); ",
            "$e = $z.CreateEntry('../evil.txt'); ",
            "$s = $e.Open(); ",
            "$b = [System.Text.Encoding]::UTF8.GetBytes('pwned'); ",
            "$s.Write($b, 0, $b.Length); ",
            "$s.Dispose(); ",
            "$z.Dispose();"
        );
        let st = Command::new("powershell")
            .args(["-NoProfile", "-NonInteractive", "-Command", ps])
            .env("NZM_ZIP_PATH", &zip_path)
            .creation_flags(CREATE_NO_WINDOW)
            .status()
            .unwrap();
        assert!(st.success(), "failed to create test zip");

        let err = extract_zip_to(&zip_path, &dest).unwrap_err();
        assert!(err.to_string().contains("Zip Slip"), "unexpected error: {err}");
        assert!(!root.join("evil.txt").exists(), "evil.txt must not be extracted");
        let _ = fs::remove_dir_all(&root);
    }
}
