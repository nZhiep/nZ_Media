//! `nzm transcribe` — nhận dạng lời nói bằng `whisper.cpp` (Vulkan / CPU, VAD, word timestamps, cache BLAKE3).

use crate::audio_prep::prepare_wav_16k;
use crate::models::{find_entry_in_dir, find_spec, resolve_ai_dir, resolve_models_dir, spec_target_path};
use flate2::write::ZlibEncoder;
use flate2::Compression;
use nz_core::{Error, Result};
use serde::{Deserialize, Serialize};
use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::time::{Duration, Instant, UNIX_EPOCH};

#[cfg(windows)]
use std::os::windows::process::CommandExt;
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Word {
    pub start: f64,
    pub end: f64,
    pub word: String,
    pub probability: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Segment {
    pub start: f64,
    pub end: f64,
    pub text: String,
    pub avg_logprob: f64,
    pub no_speech_prob: f64,
    pub compression_ratio: f64,
    pub words: Vec<Word>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct TranscribeReport {
    pub ok: bool,
    pub backend_used: String,
    pub device: String,
    pub model: String,
    pub language: String,
    pub duration: f64,
    pub elapsed_ms: u64,
    pub cache_hit: bool,
    pub segments: Vec<Segment>,
    pub warnings: Vec<String>,
}

#[derive(Clone, Debug)]
pub struct TranscribeRequest {
    pub input: PathBuf,
    pub model: String,
    pub lang: String,
    pub beam: u32,
    pub word_timestamps: bool,
    pub vad: bool,
    pub hotwords: Option<String>,
    pub backend: String,
    pub gpu: Option<usize>,
    pub models_dir: Option<PathBuf>,
    pub cache_dir: Option<PathBuf>,
    pub out_json: Option<PathBuf>,
}

pub const DEFAULT_ASR_MODEL: &str = "large-v3-turbo-q5";
const ASR_FALLBACK_ORDER: &[&str] = &["large-v3-turbo-q5", "small-q5", "tiny-q5"];

impl Default for TranscribeRequest {
    fn default() -> Self {
        Self {
            input: PathBuf::new(),
            model: DEFAULT_ASR_MODEL.to_string(),
            lang: "vi".to_string(),
            beam: 5,
            word_timestamps: true,
            vad: true,
            hotwords: None,
            backend: "auto".to_string(),
            gpu: None,
            models_dir: None,
            cache_dir: None,
            out_json: None,
        }
    }
}

pub fn normalize_model_id(name: &str) -> String {
    match name.trim().to_ascii_lowercase().as_str() {
        "" | "auto" => "auto".to_string(),
        "tiny" | "tiny-q5_1" => "tiny-q5".to_string(),
        "small" | "small-q5_1" => "small-q5".to_string(),
        "large-v3" | "large-v3-turbo" | "large-v3-turbo-q5_0" | "turbo" => {
            "large-v3-turbo-q5".to_string()
        }
        other => other.to_string(),
    }
}

fn resolve_asr_model(
    requested: &str,
    models_dir: &Path,
    ai_dir: &Path,
    warnings: &mut Vec<String>,
) -> Result<(String, PathBuf, Option<(u64, u128)>)> {
    let model_id = normalize_model_id(requested);
    let p = Path::new(&model_id);
    if p.is_file() {
        let stamp = fs::metadata(p).ok().map(|m| {
            let mtime_ns = m
                .modified()
                .ok()
                .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                .map(|d| d.as_nanos())
                .unwrap_or(0);
            (m.len(), mtime_ns)
        });
        let path_buf = p.to_path_buf();
        return Ok((model_id, path_buf, stamp));
    }

    if model_id == "auto" || model_id == DEFAULT_ASR_MODEL {
        for &cand in ASR_FALLBACK_ORDER {
            if let Some(spec) = find_spec(cand) {
                let target = spec_target_path(spec, models_dir, ai_dir);
                if target.is_file() {
                    if cand != DEFAULT_ASR_MODEL {
                        warnings.push(format!(
                            "Chưa tải model mặc định {DEFAULT_ASR_MODEL}; tự dùng model dự phòng {cand}."
                        ));
                    }
                    return Ok((cand.to_string(), target, None));
                }
            }
        }
        return Err(Error::Other(format!(
            "Chưa tải model ASR nào (mặc định: {DEFAULT_ASR_MODEL}; dự phòng: small-q5, tiny-q5). Chạy: nzm models download {DEFAULT_ASR_MODEL}"
        )));
    }

    if let Some(spec) = find_spec(&model_id) {
        let target = spec_target_path(spec, models_dir, ai_dir);
        if !target.is_file() {
            return Err(Error::Other(format!(
                "Chưa tải model `{model_id}` tại {}. Chạy: nzm models download {model_id}",
                target.display()
            )));
        }
        return Ok((model_id, target, None));
    }

    Err(Error::invalid(
        "model",
        format!(
            "không nhận ra model `{}` (hỗ trợ: large-v3-turbo-q5, small-q5, tiny-q5, auto hoặc đường dẫn .bin)",
            requested
        ),
    ))
}

pub fn find_whisper_exe(ai_dir: &Path) -> Option<PathBuf> {
    if let Ok(env) = std::env::var("NZM_WHISPER_EXE") {
        let p = PathBuf::from(env.trim());
        if p.is_file() {
            return Some(p);
        }
    }
    let dir = ai_dir.join("whisper");
    find_entry_in_dir(&dir, "whisper-cli.exe")
}

fn resolve_backend(requested: &str, whisper_dir: &Path) -> Result<(String, bool, String)> {
    let has_vulkan = whisper_dir.join("ggml-vulkan.dll").is_file();
    let has_cuda = whisper_dir.join("ggml-cuda.dll").is_file();
    match requested.trim().to_ascii_lowercase().as_str() {
        "cpu" => Ok(("cpu".to_string(), false, "CPU".to_string())),
        "gpu" => {
            if has_vulkan {
                Ok(("vulkan".to_string(), true, "Vulkan GPU".to_string()))
            } else if has_cuda {
                Ok(("cuda".to_string(), true, "CUDA GPU".to_string()))
            } else {
                Err(Error::Other(
                    "Chế độ --backend gpu cần ggml-vulkan.dll trong NZM-AI/whisper/ (bản mặc định b5907 hiện là CPU; dùng --backend auto hoặc --backend cpu).".to_string(),
                ))
            }
        }
        "auto" => {
            if has_vulkan {
                Ok(("vulkan".to_string(), true, "Vulkan GPU".to_string()))
            } else if has_cuda {
                Ok(("cuda".to_string(), true, "CUDA GPU".to_string()))
            } else {
                Ok(("cpu".to_string(), false, "CPU".to_string()))
            }
        }
        other => Err(Error::invalid("backend", format!("backend không hợp lệ `{other}` (auto|gpu|cpu)"))),
    }
}

fn round3(v: f64) -> f64 {
    (v * 1000.0).round() / 1000.0
}

fn is_special_token(txt: &str) -> bool {
    txt.starts_with("[_") && txt.ends_with(']')
}

fn has_cjk(s: &str) -> bool {
    s.chars().any(|c| {
        matches!(
            c as u32,
            0x3400..=0x9FFF | 0x3040..=0x30FF | 0xAC00..=0xD7AF | 0xF900..=0xFAFF
        )
    })
}

fn zlib_compression_ratio(text: &str) -> f64 {
    let raw_bytes = text.as_bytes();
    if raw_bytes.is_empty() {
        return 1.0;
    }
    let mut encoder = ZlibEncoder::new(Vec::new(), Compression::default());
    if encoder.write_all(raw_bytes).is_err() {
        return 1.0;
    }
    match encoder.finish() {
        Ok(compressed) => round3(raw_bytes.len() as f64 / compressed.len().max(1) as f64),
        Err(_) => 1.0,
    }
}

fn read_timeout_secs(env_name: &str, default_secs: u64) -> u64 {
    std::env::var(env_name)
        .ok()
        .and_then(|s| s.trim().parse::<u64>().ok())
        .filter(|&v| v > 0)
        .unwrap_or(default_secs)
}

/// Phân tích JSON đầu ra (`-ojf`) của `whisper-cli.exe` thành danh sách `Segment` & `Word`.
pub fn parse_whisper_json(raw: &str, include_words: bool) -> Result<Vec<Segment>> {
    let v: serde_json::Value = serde_json::from_str(raw)
        .map_err(|e| Error::Decode(format!("JSON từ whisper-cli không hợp lệ: {e}")))?;
    let arr = v
        .get("transcription")
        .and_then(|x| x.as_array())
        .ok_or_else(|| Error::Decode("JSON từ whisper-cli thiếu mảng `transcription`".to_string()))?;

    let mut segments = Vec::with_capacity(arr.len());
    for item in arr {
        let seg_from = round3(
            item.pointer("/offsets/from")
                .and_then(|x| x.as_f64())
                .unwrap_or(0.0)
                / 1000.0,
        );
        let seg_to = round3(
            item.pointer("/offsets/to")
                .and_then(|x| x.as_f64())
                .unwrap_or(seg_from * 1000.0)
                / 1000.0,
        )
        .max(seg_from);
        let text = item
            .get("text")
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .trim()
            .to_string();
        if text.is_empty() {
            continue;
        }

        let no_speech_prob = item
            .get("no_speech_prob")
            .and_then(|x| x.as_f64())
            .unwrap_or(0.0);

        let mut words: Vec<Word> = Vec::new();
        let mut logprob_sum = 0.0f64;
        let mut logprob_cnt = 0usize;

        if let Some(tokens) = item.get("tokens").and_then(|x| x.as_array()) {
            let mut cur_text = String::new();
            let mut cur_start = 0.0f64;
            let mut cur_end = 0.0f64;
            let mut cur_prob_sum = 0.0f64;
            let mut cur_prob_cnt = 0usize;

            let flush = |words: &mut Vec<Word>,
                         txt: &mut String,
                         start: f64,
                         end: f64,
                         psum: &mut f64,
                         pcnt: &mut usize| {
                let trimmed = txt.trim();
                if !trimmed.is_empty() && *pcnt > 0 {
                    words.push(Word {
                        start: round3(start),
                        end: round3(end.max(start)),
                        word: trimmed.to_string(),
                        probability: round3(*psum / *pcnt as f64),
                    });
                }
                txt.clear();
                *psum = 0.0;
                *pcnt = 0;
            };

            for tok in tokens {
                let t = tok.get("text").and_then(|x| x.as_str()).unwrap_or("");
                if t.is_empty() || is_special_token(t) {
                    continue;
                }
                let p = tok.get("p").and_then(|x| x.as_f64()).unwrap_or(0.0).clamp(0.0, 1.0);
                let from_ms = tok.pointer("/offsets/from").and_then(|x| x.as_f64()).unwrap_or(seg_from * 1000.0);
                let to_ms = tok.pointer("/offsets/to").and_then(|x| x.as_f64()).unwrap_or(from_ms);
                let t_start = from_ms / 1000.0;
                let t_end = to_ms / 1000.0;

                logprob_sum += p.max(1e-6).ln();
                logprob_cnt += 1;

                if include_words {
                    let starts_new = t.starts_with([' ', '\t', '\n', '\r']);
                    if (starts_new || has_cjk(t) || has_cjk(&cur_text)) && !cur_text.is_empty() {
                        flush(&mut words, &mut cur_text, cur_start, cur_end, &mut cur_prob_sum, &mut cur_prob_cnt);
                    }
                    if cur_text.is_empty() {
                        cur_start = t_start;
                        cur_end = t_end;
                    } else {
                        cur_end = cur_end.max(t_end);
                    }
                    cur_text.push_str(t);
                    cur_prob_sum += p;
                    cur_prob_cnt += 1;
                }
            }
            if include_words {
                flush(&mut words, &mut cur_text, cur_start, cur_end, &mut cur_prob_sum, &mut cur_prob_cnt);
            }
        }

        let avg_logprob = if logprob_cnt > 0 {
            round3(logprob_sum / logprob_cnt as f64)
        } else {
            0.0
        };
        let compression_ratio = zlib_compression_ratio(&text);

        if include_words && !words.is_empty() {
            remap_words_to_segment(&mut words, seg_from, seg_to);
        }

        segments.push(Segment {
            start: seg_from,
            end: seg_to,
            text,
            avg_logprob,
            no_speech_prob: round3(no_speech_prob),
            compression_ratio,
            words,
        });
    }
    Ok(segments)
}

/// Đảm bảo mọi mốc từ `words[]` nằm trong `[seg_from, seg_to]` và tăng dần.
/// Sửa lỗi thực tế ở `whisper.cpp b5907` khi bật `--vad`: mốc segment đã ánh xạ về trục gốc
/// nhưng mốc token trong `tokens[]` vẫn nằm trên trục đã nén VAD (hoặc dồn cục ở cuối đoạn).
fn remap_words_to_segment(words: &mut [Word], seg_from: f64, seg_to: f64) {
    if words.is_empty() {
        return;
    }
    let seg_dur = (seg_to - seg_from).max(0.0);
    let w_min = words.iter().map(|w| w.start).fold(f64::INFINITY, f64::min);
    let w_max = words.iter().map(|w| w.end).fold(f64::NEG_INFINITY, f64::max);
    let out_of_bounds = w_min < seg_from - 0.15 || w_max > seg_to + 0.15;
    let collapsed_tail = words.len() > 1 && {
        let zero_span = words.iter().filter(|w| w.end <= w.start + 1e-3).count();
        zero_span * 2 >= words.len() || w_max <= w_min + 1e-3
    };
    let non_monotonic = words
        .windows(2)
        .any(|p| p[1].start + 1e-3 < p[0].start || p[1].end + 1e-3 < p[0].end);

    if out_of_bounds || collapsed_tail || non_monotonic {
        if collapsed_tail || w_max <= w_min + 1e-3 {
            // Phân bổ theo tỷ trọng độ dài ký tự của từng từ trên [seg_from, seg_to]
            let weights: Vec<f64> = words
                .iter()
                .map(|w| (w.word.chars().count().max(1)) as f64)
                .collect();
            let total_w: f64 = weights.iter().sum();
            let mut cursor = seg_from;
            let last_idx = words.len() - 1;
            for (i, (w, weight)) in words.iter_mut().zip(weights.iter()).enumerate() {
                let next = if i == last_idx {
                    seg_to
                } else {
                    (cursor + seg_dur * (weight / total_w)).min(seg_to)
                };
                w.start = round3(cursor);
                w.end = round3(next.max(cursor));
                cursor = next;
            }
        } else {
            // Ánh xạ tuyến tính [w_min, w_max] -> [seg_from, seg_to]
            let span = w_max - w_min;
            let mut prev_start = seg_from;
            for w in words.iter_mut() {
                let s = seg_from + ((w.start - w_min) / span).clamp(0.0, 1.0) * seg_dur;
                let e = seg_from + ((w.end - w_min) / span).clamp(0.0, 1.0) * seg_dur;
                let s = s.max(prev_start).min(seg_to);
                let e = e.max(s).min(seg_to);
                w.start = round3(s);
                w.end = round3(e);
                prev_start = s;
            }
        }
    } else {
        // Đã nằm gần đúng trong segment — chỉ kẹp nhẹ biên cho chặt
        for w in words.iter_mut() {
            w.start = round3(w.start.clamp(seg_from, seg_to));
            w.end = round3(w.end.clamp(w.start, seg_to));
        }
    }
}

fn cache_key(
    audio_blake3: &str,
    req: &TranscribeRequest,
    model_id: &str,
    custom_model_stamp: Option<(u64, u128)>,
) -> String {
    let mut h = blake3::Hasher::new();
    h.update(b"asr-v1\0");
    h.update(audio_blake3.as_bytes());
    h.update(b"\0");
    h.update(model_id.as_bytes());
    h.update(b"\0");
    if let Some((size, mtime_ns)) = custom_model_stamp {
        h.update(b"custom:");
        h.update(size.to_string().as_bytes());
        h.update(b":");
        h.update(mtime_ns.to_string().as_bytes());
        h.update(b"\0");
    }
    h.update(req.lang.as_bytes());
    h.update(b"\0");
    h.update(req.beam.to_string().as_bytes());
    h.update(b"\0");
    h.update(if req.vad { b"1" } else { b"0" });
    h.update(b"\0");
    h.update(if req.word_timestamps { b"1" } else { b"0" });
    h.update(b"\0");
    h.update(req.hotwords.as_deref().unwrap_or("").as_bytes());
    h.finalize().to_hex().to_string()
}

pub fn run_transcribe(
    req: &TranscribeRequest,
    progress: &mut dyn FnMut(&str, f64),
) -> Result<TranscribeReport> {
    let t0 = Instant::now();
    if !req.input.is_file() {
        return Err(Error::Other(format!("không thấy file đầu vào: {}", req.input.display())));
    }
    let models_dir = resolve_models_dir(req.models_dir.as_deref());
    let ai_dir = resolve_ai_dir();
    let whisper_exe = find_whisper_exe(&ai_dir).ok_or_else(|| {
        Error::Other(
            "Thiếu whisper-cli.exe trong NZM-AI/whisper/. Chạy: nzm models download whisper-runtime"
                .to_string(),
        )
    })?;
    let whisper_dir = whisper_exe.parent().unwrap_or_else(|| Path::new("."));
    let (backend_used, use_gpu, mut device) = resolve_backend(&req.backend, whisper_dir)?;

    let mut model_warnings = Vec::new();
    let (model_id, model_path, custom_model_stamp) =
        resolve_asr_model(&req.model, &models_dir, &ai_dir, &mut model_warnings)?;

    let tmp_root = std::env::temp_dir().join(format!(
        "nzm_asr_{}_{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos()
    ));
    fs::create_dir_all(&tmp_root)?;
    let wav_16k = tmp_root.join("audio_16k.wav");
    let out_prefix = tmp_root.join("whisper_out");
    let out_json_tmp = tmp_root.join("whisper_out.json");

    let run_res: Result<TranscribeReport> = (|| {
        progress("Chuẩn bị âm thanh 16 kHz", 0.02);
        let prep = prepare_wav_16k(&req.input, &wav_16k)?;

        let c_key = cache_key(&prep.blake3_hex, req, &model_id, custom_model_stamp);
        let cache_file = req
            .cache_dir
            .as_ref()
            .map(|d| d.join("asr-v1").join(format!("{c_key}.json")));
        if let Some(cf) = &cache_file {
            if cf.is_file() {
                if let Ok(raw) = fs::read_to_string(cf) {
                    if let Ok(mut cached) = serde_json::from_str::<TranscribeReport>(&raw) {
                        cached.cache_hit = true;
                        cached.elapsed_ms = t0.elapsed().as_millis() as u64;
                        progress("Dùng lại kết quả từ bộ đệm", 1.0);
                        return Ok(cached);
                    }
                }
            }
        }

        let mut warnings = model_warnings.clone();
        let threads = resolve_whisper_threads();

        let mut cmd = Command::new(&whisper_exe);
        cmd.arg("-m")
            .arg(&model_path)
            .arg("-f")
            .arg(&wav_16k)
            .arg("-l")
            .arg(&req.lang)
            .arg("-bs")
            .arg(req.beam.max(1).to_string())
            .arg("-t")
            .arg(threads.to_string())
            .arg("-ojf")
            .arg("-of")
            .arg(&out_prefix)
            .arg("-pp")
            .arg("-np");

        if !use_gpu {
            cmd.arg("-ng");
        } else if let Some(gpu_id) = req.gpu {
            cmd.arg("-dev").arg(gpu_id.to_string());
        }
        if let Some(hot) = req.hotwords.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
            cmd.arg("--prompt").arg(hot);
        }
        if req.vad {
            let vad_spec = find_spec("silero-vad");
            let vad_path = vad_spec.map(|s| spec_target_path(s, &models_dir, &ai_dir));
            if let Some(vp) = vad_path.filter(|p| p.is_file()) {
                cmd.arg("--vad").arg("--vad-model").arg(vp);
            } else {
                warnings.push(
                    "Chưa tải model silero-vad (chạy: nzm models download silero-vad); đang chạy không có VAD."
                        .to_string(),
                );
            }
        }

        cmd.stdout(Stdio::null()).stderr(Stdio::piped());
        #[cfg(windows)]
        cmd.creation_flags(CREATE_NO_WINDOW);

        progress("Nhận dạng lời nói", 0.08);
        let mut child = cmd
            .spawn()
            .map_err(|e| Error::Other(format!("không chạy được whisper-cli.exe: {e}")))?;

        let timeout_s = read_timeout_secs("NZM_ASR_TIMEOUT_S", 1800);
        let deadline = Instant::now() + Duration::from_secs(timeout_s);
        let (tx, rx) = mpsc::channel::<String>();
        let stderr_thread = child.stderr.take().map(|stderr| {
            std::thread::spawn(move || {
                let reader = BufReader::new(stderr);
                for line in reader.lines().map_while(|l| l.ok()) {
                    if tx.send(line).is_err() {
                        break;
                    }
                }
            })
        });

        let target_gpu_idx = req.gpu.unwrap_or(0);
        let mut detected_device: Option<String> = None;
        let mut tail = Vec::new();
        let status = loop {
            while let Ok(line) = rx.try_recv() {
                if let Some(pct) = parse_progress_line(&line) {
                    progress("Nhận dạng lời nói", 0.08 + 0.90 * (pct / 100.0));
                }
                if use_gpu && backend_used == "vulkan" && detected_device.is_none() {
                    if let Some(name) = parse_vulkan_device_line(&line, target_gpu_idx) {
                        detected_device = Some(name);
                    }
                }
                if !line.trim().is_empty() {
                    tail.push(line);
                    if tail.len() > 20 {
                        tail.remove(0);
                    }
                }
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
                return Err(Error::Other(format!(
                    "whisper-cli quá thời gian chờ ({timeout_s}s, cấu hình qua NZM_ASR_TIMEOUT_S)"
                )));
            }
            if let Ok(line) = rx.recv_timeout(Duration::from_millis(100)) {
                if let Some(pct) = parse_progress_line(&line) {
                    progress("Nhận dạng lời nói", 0.08 + 0.90 * (pct / 100.0));
                }
                if use_gpu && backend_used == "vulkan" && detected_device.is_none() {
                    if let Some(name) = parse_vulkan_device_line(&line, target_gpu_idx) {
                        detected_device = Some(name);
                    }
                }
                if !line.trim().is_empty() {
                    tail.push(line);
                    if tail.len() > 20 {
                        tail.remove(0);
                    }
                }
            }
        };
        if let Some(th) = stderr_thread {
            let _ = th.join();
        }
        while let Ok(line) = rx.try_recv() {
            if let Some(pct) = parse_progress_line(&line) {
                progress("Nhận dạng lời nói", 0.08 + 0.90 * (pct / 100.0));
            }
            if use_gpu && backend_used == "vulkan" && detected_device.is_none() {
                if let Some(name) = parse_vulkan_device_line(&line, target_gpu_idx) {
                    detected_device = Some(name);
                }
            }
            if !line.trim().is_empty() {
                tail.push(line);
                if tail.len() > 20 {
                    tail.remove(0);
                }
            }
        }
        if let Some(name) = detected_device {
            device = name;
        }
        if !status.success() {
            return Err(Error::Other(format!(
                "whisper-cli lỗi (mã {:?}): {}",
                status.code(),
                tail.join(" | ")
            )));
        }

        let raw_json = fs::read_to_string(&out_json_tmp).map_err(|e| {
            Error::Other(format!(
                "whisper-cli chạy xong nhưng không thấy file JSON: {e}"
            ))
        })?;
        let segments = parse_whisper_json(&raw_json, req.word_timestamps)?;
        let report = TranscribeReport {
            ok: true,
            backend_used,
            device,
            model: model_id,
            language: req.lang.clone(),
            duration: round3(prep.duration_s),
            elapsed_ms: t0.elapsed().as_millis() as u64,
            cache_hit: false,
            segments,
            warnings,
        };

        if let Some(cf) = &cache_file {
            if let Some(parent) = cf.parent() {
                let _ = fs::create_dir_all(parent);
            }
            let pid = std::process::id();
            let tmp_cache = cf.with_file_name(format!("{c_key}.{pid}.json.tmp"));
            if let Ok(text) = serde_json::to_string_pretty(&report) {
                if fs::write(&tmp_cache, text).is_ok() {
                    let _ = fs::rename(&tmp_cache, cf);
                }
            }
        }
        progress("Hoàn tất", 1.0);
        Ok(report)
    })();

    let _ = fs::remove_dir_all(&tmp_root);
    let report = run_res?;
    if let Some(out_path) = &req.out_json {
        if let Some(parent) = out_path.parent().filter(|p| !p.as_os_str().is_empty()) {
            fs::create_dir_all(parent)?;
        }
        let text = serde_json::to_string_pretty(&report)
            .map_err(|e| Error::Other(format!("lỗi serialize JSON báo cáo transcribe: {e}")))?;
        fs::write(out_path, text)?;
    }
    Ok(report)
}

fn resolve_whisper_threads() -> usize {
    if let Ok(raw) = std::env::var("NZM_WHISPER_THREADS") {
        if let Ok(v) = raw.trim().parse::<usize>() {
            if v >= 1 {
                return v.clamp(1, 64);
            }
        }
    }
    std::thread::available_parallelism()
        .map(|n| n.get().clamp(1, 16))
        .unwrap_or(4)
}

fn parse_vulkan_device_line(line: &str, target_idx: usize) -> Option<String> {
    let rest = line.trim().strip_prefix("ggml_vulkan:")?.trim();
    let (idx_part, after_eq) = rest.split_once('=')?;
    let idx = idx_part.trim().parse::<usize>().ok()?;
    if idx != target_idx {
        return None;
    }
    let raw_name = after_eq.split('|').next()?.trim();
    if raw_name.is_empty() {
        return None;
    }
    let clean = raw_name
        .strip_suffix("(NVIDIA)")
        .or_else(|| raw_name.strip_suffix("(AMD)"))
        .or_else(|| raw_name.strip_suffix("(Intel)"))
        .map(str::trim)
        .unwrap_or(raw_name);
    Some(clean.to_string())
}

fn parse_progress_line(line: &str) -> Option<f64> {
    let idx = line.find("progress =")?;
    let rest = line[idx + "progress =".len()..].trim();
    let num = rest.split('%').next()?.trim();
    let v = num.parse::<f64>().ok()?;
    Some(v.clamp(0.0, 100.0))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_vietnamese_subword_tokens_and_skips_special() {
        let sample = r#"{
          "transcription": [
            {
              "offsets": { "from": 100, "to": 1400 },
              "text": " Cho mình ngủ thêm.",
              "tokens": [
                { "text": "[_BEG_]", "offsets": { "from": 100, "to": 100 }, "p": 0.99 },
                { "text": " Cho", "offsets": { "from": 150, "to": 320 }, "p": 0.95 },
                { "text": " m", "offsets": { "from": 320, "to": 410 }, "p": 0.90 },
                { "text": "ình", "offsets": { "from": 410, "to": 580 }, "p": 0.98 },
                { "text": " ng", "offsets": { "from": 600, "to": 710 }, "p": 0.92 },
                { "text": "ủ", "offsets": { "from": 710, "to": 890 }, "p": 0.96 },
                { "text": " th", "offsets": { "from": 900, "to": 1000 }, "p": 0.91 },
                { "text": "êm", "offsets": { "from": 1000, "to": 1200 }, "p": 0.97 },
                { "text": ".", "offsets": { "from": 1200, "to": 1250 }, "p": 0.99 },
                { "text": "[_TT_70]", "offsets": { "from": 1400, "to": 1400 }, "p": 0.99 }
              ]
            }
          ]
        }"#;
        let segs = parse_whisper_json(sample, true).unwrap();
        assert_eq!(segs.len(), 1);
        assert_eq!(segs[0].text, "Cho mình ngủ thêm.");
        assert_eq!(segs[0].words.len(), 4);
        assert_eq!(segs[0].words[0].word, "Cho");
        assert_eq!(segs[0].words[1].word, "mình");
        assert_eq!(segs[0].words[2].word, "ngủ");
        assert_eq!(segs[0].words[3].word, "thêm.");
        assert_eq!(segs[0].words[1].start, 0.32);
        assert_eq!(segs[0].words[1].end, 0.58);
        assert!(segs[0].words[1].probability > 0.93);
    }

    #[test]
    fn gpu_backend_fails_explicitly_without_dll() {
        let dir = std::env::temp_dir().join(format!("nz_ai_nobackend_{}", std::process::id()));
        let _ = fs::create_dir_all(&dir);
        let err = resolve_backend("gpu", &dir).unwrap_err();
        assert!(err.to_string().contains("ggml-vulkan.dll"));
        let (b, g, _) = resolve_backend("auto", &dir).unwrap();
        assert_eq!((b.as_str(), g), ("cpu", false));
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn progress_line_parser_works() {
        assert_eq!(
            parse_progress_line("whisper_print_progress_callback: progress =  42%"),
            Some(42.0)
        );
        assert_eq!(parse_progress_line("random log line"), None);
    }

    #[test]
    fn remaps_vad_compacted_and_collapsed_word_timestamps_into_segment() {
        // Tái hiện lỗi thực tế ở whisper.cpp b5907 --vad:
        // Segment 1 có mốc gốc [3.76 -> 5.76] nhưng token ở [2.05 -> 3.96].
        // Segment 2 có mốc gốc [23.65 -> 27.34] nhưng token dồn cục ở 16.0.
        let sample = r#"{
          "transcription": [
            {
              "offsets": { "from": 3760, "to": 5760 },
              "text": " ơi, 7h15 rồi",
              "tokens": [
                { "text": " ơi,", "offsets": { "from": 2050, "to": 2400 }, "p": 0.7 },
                { "text": " 7h15", "offsets": { "from": 2530, "to": 3560 }, "p": 0.8 },
                { "text": " rồi", "offsets": { "from": 3640, "to": 3960 }, "p": 0.9 }
              ]
            },
            {
              "offsets": { "from": 23650, "to": 27340 },
              "text": " May quá đúng giờ",
              "tokens": [
                { "text": " May", "offsets": { "from": 16000, "to": 16000 }, "p": 0.7 },
                { "text": " quá", "offsets": { "from": 16000, "to": 16000 }, "p": 0.8 },
                { "text": " đúng", "offsets": { "from": 16000, "to": 16000 }, "p": 0.9 },
                { "text": " giờ", "offsets": { "from": 16000, "to": 16000 }, "p": 0.8 }
              ]
            }
          ]
        }"#;
        let segs = parse_whisper_json(sample, true).unwrap();
        assert_eq!(segs.len(), 2);
        for seg in &segs {
            let mut prev = seg.start;
            for w in &seg.words {
                assert!(
                    w.start >= seg.start && w.end <= seg.end && w.start <= w.end && w.start >= prev,
                    "word {w:?} outside/unordered in [{}, {}]",
                    seg.start,
                    seg.end
                );
                prev = w.start;
            }
        }
        assert!((segs[0].words.first().unwrap().start - 3.76).abs() < 0.01);
        assert!((segs[0].words.last().unwrap().end - 5.76).abs() < 0.01);
        assert!((segs[1].words.first().unwrap().start - 23.65).abs() < 0.01);
        assert!((segs[1].words.last().unwrap().end - 27.34).abs() < 0.01);
        assert!(segs[1].words.iter().all(|w| w.end > w.start));
    }

    #[test]
    fn zlib_compression_ratio_distinguishes_normal_vs_hallucination() {
        let normal = "Hôm nay trời đẹp quá, chúng ta cùng ra ngoài đi dạo và uống cà phê sáng nhé.";
        let hallucination = "cảm ơn các bạn đã xem ".repeat(20);
        let r_normal = zlib_compression_ratio(normal);
        let r_hall = zlib_compression_ratio(&hallucination);
        assert!(r_normal < 2.0, "normal ratio={r_normal}");
        assert!(r_hall > 2.4, "hallucination ratio={r_hall}");
        assert_eq!(zlib_compression_ratio(""), 1.0);
    }

    #[test]
    fn splits_cjk_tokens_into_individual_words() {
        let sample = r#"{
          "transcription": [
            {
              "offsets": { "from": 0, "to": 1200 },
              "text": "你好世界",
              "tokens": [
                { "text": "你", "offsets": { "from": 0, "to": 300 }, "p": 0.9 },
                { "text": "好", "offsets": { "from": 300, "to": 600 }, "p": 0.95 },
                { "text": "世", "offsets": { "from": 600, "to": 900 }, "p": 0.92 },
                { "text": "界", "offsets": { "from": 900, "to": 1200 }, "p": 0.94 }
              ]
            }
          ]
        }"#;
        let segs = parse_whisper_json(sample, true).unwrap();
        assert_eq!(segs.len(), 1);
        assert_eq!(segs[0].words.len(), 4);
        assert_eq!(segs[0].words[0].word, "你");
        assert_eq!(segs[0].words[1].word, "好");
        assert_eq!(segs[0].words[2].word, "世");
        assert_eq!(segs[0].words[3].word, "界");
    }

    #[test]
    fn parses_vulkan_device_name_from_stderr() {
        let line = "ggml_vulkan: 0 = NVIDIA GeForce RTX 5060 (NVIDIA) | uma: 0 | fp16: 1 | bf16: 1";
        assert_eq!(
            parse_vulkan_device_line(line, 0).as_deref(),
            Some("NVIDIA GeForce RTX 5060")
        );
        assert_eq!(parse_vulkan_device_line(line, 1), None);
        assert_eq!(
            parse_vulkan_device_line("ggml_vulkan: Found 1 Vulkan devices:", 0),
            None
        );
    }

    #[test]
    fn default_asr_model_prefers_large_and_falls_back_to_small_or_tiny() {
        assert_eq!(TranscribeRequest::default().model, "large-v3-turbo-q5");
        assert_eq!(normalize_model_id(""), "auto");
        assert_eq!(normalize_model_id("auto"), "auto");

        let base = std::env::temp_dir().join(format!("nz_ai_asr_fb_{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        let models = base.join("models");
        let ai = base.join("ai");
        let wdir = models.join("whisper");
        fs::create_dir_all(&wdir).unwrap();

        // 1. Khi chỉ có tiny-q5 -> tự fallback sang tiny-q5 kèm warning
        let tiny = wdir.join("ggml-tiny-q5_1.bin");
        fs::write(&tiny, b"tiny").unwrap();
        let mut warns = Vec::new();
        let (id1, p1, _) = resolve_asr_model("large-v3-turbo-q5", &models, &ai, &mut warns).unwrap();
        assert_eq!(id1, "tiny-q5");
        assert_eq!(p1, tiny);
        assert_eq!(warns.len(), 1);
        assert!(warns[0].contains("tiny-q5"));

        // 2. Có thêm small-q5 -> ưu tiên small-q5 trước tiny-q5
        let small = wdir.join("ggml-small-q5_1.bin");
        fs::write(&small, b"small").unwrap();
        warns.clear();
        let (id2, p2, _) = resolve_asr_model("auto", &models, &ai, &mut warns).unwrap();
        assert_eq!(id2, "small-q5");
        assert_eq!(p2, small);
        assert_eq!(warns.len(), 1);

        // 3. Có large-v3-turbo-q5 -> chọn mặc định và không có warning fallback
        let large = wdir.join("ggml-large-v3-turbo-q5_0.bin");
        fs::write(&large, b"large").unwrap();
        warns.clear();
        let (id3, p3, _) = resolve_asr_model("large-v3-turbo-q5", &models, &ai, &mut warns).unwrap();
        assert_eq!(id3, "large-v3-turbo-q5");
        assert_eq!(p3, large);
        assert!(warns.is_empty());

        // 4. Yêu cầu tường minh small-q5 -> dùng đúng small-q5 dù large có sẵn
        let (id4, p4, _) = resolve_asr_model("small-q5", &models, &ai, &mut warns).unwrap();
        assert_eq!(id4, "small-q5");
        assert_eq!(p4, small);

        // 5. Yêu cầu tường minh model chưa cài -> báo lỗi rõ ràng
        let _ = fs::remove_file(&small);
        let err = resolve_asr_model("small-q5", &models, &ai, &mut warns).unwrap_err();
        assert!(err.to_string().contains("small-q5"));

        let _ = fs::remove_dir_all(&base);
    }
}
