//! Chạy recipe trên âm thanh. `write = false` chính là **dry-run**: xử lý đầy đủ trong bộ nhớ,
//! đo từng bước, nhưng không ghi file — AI biết kết quả trước khi tốn công xuất thật.
//! (Op ảnh/chữ/video sẽ có bộ thực thi riêng khi nối `nz_image`/`nz_text`/`nz_videoio_mf` — việc `a-timeline`.)

use crate::issue::{Issue, RecipeError};
use crate::recipe::{Loaded, Params, Step};
use crate::registry::Registry;
use crate::spec::Domain;
use nz_audio::{
    measure, mix_with_ducking_in_place, read_audio, trim_silence_in_place, voice_polish_in_place, write_wav, Compressor,
    DuckOptions, Eq, Limiter, PolishOptions, TrimOptions, WavFormat,
};
use nz_core::{AudioBuffer, AudioFilter, Error};
use serde::Serialize;
use std::path::{Path, PathBuf};
use std::time::Instant;

#[derive(Clone, Debug, Serialize)]
pub struct StepReport {
    pub index: usize,
    pub op: String,
    /// Độ dài sau bước này (giây).
    pub duration_s: f64,
    /// Độ lớn tích hợp sau bước (LUFS); `None` nếu quá nhỏ để đo hoặc không đo.
    pub lufs: Option<f64>,
    pub true_peak_dbtp: Option<f64>,
    /// Tóm tắt bước đã làm gì, bằng lời.
    pub note: String,
    pub elapsed_ms: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct RunReport {
    pub input: String,
    pub output: Option<String>,
    pub input_duration_s: f64,
    pub input_lufs: Option<f64>,
    pub input_true_peak_dbtp: Option<f64>,
    pub output_duration_s: f64,
    pub steps: Vec<StepReport>,
    pub warnings: Vec<Issue>,
    /// `false` khi dry-run.
    pub wrote: bool,
    pub elapsed_ms: f64,
}

impl RunReport {
    pub fn to_json(&self) -> String {
        serde_json::to_string_pretty(self).unwrap_or_else(|e| format!("{{\"error\":\"{e}\"}}"))
    }
}

#[derive(Clone, Debug)]
pub struct RunOptions {
    /// `false` = dry-run (không ghi file).
    pub write: bool,
    /// Đo LUFS/đỉnh sau mỗi bước (tốn thêm ~1 s cho mỗi 5 phút âm thanh/bước).
    pub measure_each_step: bool,
}

impl Default for RunOptions {
    fn default() -> Self {
        RunOptions { write: false, measure_each_step: true }
    }
}

fn resolve(base: &Path, p: &str) -> PathBuf {
    let path = Path::new(p);
    if path.is_absolute() {
        path.to_path_buf()
    } else {
        base.join(path)
    }
}

/// Đọc file âm thanh, gắn đường dẫn vào lỗi (lỗi gốc của hệ điều hành không nói file nào).
fn read_audio_ctx(path: &Path) -> Result<AudioBuffer, Error> {
    read_audio(path).map_err(|e| match e {
        Error::Io(io) => Error::Io(std::io::Error::new(io.kind(), format!("`{}`: {io}", path.display()))),
        Error::Decode(s) => Error::Decode(format!("`{}`: {s}", path.display())),
        Error::Unsupported(s) => Error::Unsupported(format!("`{}`: {s}", path.display())),
        other => other,
    })
}

fn ext_of(p: &str) -> String {
    Path::new(p).extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase()
}

fn loud(buf: &AudioBuffer) -> (Option<f64>, Option<f64>) {
    match measure(buf) {
        Ok(l) => (Some(l.integrated_lufs).filter(|v| v.is_finite()), Some(l.true_peak_dbtp).filter(|v| v.is_finite())),
        Err(_) => (None, None),
    }
}

/// Chạy một bước âm thanh; trả về câu tóm tắt.
fn apply_step(op: &str, p: &Params, base: &Path, buf: &mut AudioBuffer) -> Result<String, Error> {
    match op {
        "audio_trim_silence" => {
            let gap = p.i64("max_gap_ms");
            let opts = TrimOptions {
                threshold_db: p.f64("threshold_db") as f32,
                min_silence_ms: p.i64("min_silence_ms") as u32,
                pad_ms: p.i64("pad_ms") as u32,
                max_gap_ms: (gap > 0).then_some(gap as u32),
            };
            let rep = trim_silence_in_place(buf, &opts);
            Ok(if rep.speech_found {
                format!(
                    "bỏ {} đoạn, {:.2}s",
                    rep.removed.len(),
                    (rep.original_frames - rep.kept_frames) as f64 / nz_core::SAMPLE_RATE as f64
                )
            } else {
                "không thấy tiếng nói trên ngưỡng: giữ nguyên".into()
            })
        }
        "audio_normalize_lufs" => {
            let g = nz_audio::normalize_lufs(buf, p.f64("target_lufs") as f32)?;
            Ok(if g == 0.0 { "không đo được (quá nhỏ): giữ nguyên".into() } else { format!("gain {g:+.1} dB") })
        }
        "audio_eq_voice" => {
            Eq::voice_preset().process(buf)?;
            Ok("EQ giọng".into())
        }
        "audio_compress" => {
            Compressor::new(
                p.f64("threshold_db") as f32,
                p.f64("ratio") as f32,
                p.f64("attack_ms") as f32,
                p.f64("release_ms") as f32,
                p.f64("knee_db") as f32,
                p.f64("makeup_db") as f32,
            )
            .process(buf)?;
            Ok(format!("nén {:.1}:1 từ {:.0} dB", p.f64("ratio"), p.f64("threshold_db")))
        }
        "audio_limiter" => {
            Limiter::new(p.f64("ceiling_db") as f32).process(buf)?;
            Ok(format!("trần {:.1} dBFS", p.f64("ceiling_db")))
        }
        "audio_voice_polish" => {
            let opts = PolishOptions {
                trim: p.bool("trim_silence").then(TrimOptions::default),
                eq: p.bool("eq"),
                compress: p.bool("compress"),
                target_lufs: p.f64("target_lufs") as f32,
                ceiling_db: p.f64("ceiling_db") as f32,
            };
            let rep = voice_polish_in_place(buf, &opts)?;
            let cut = rep.trim.as_ref().map_or(0, |t| t.removed.len());
            Ok(format!("gain {:+.1} dB, cắt lặng {cut} đoạn", rep.gain_db))
        }
        "audio_bgm_ducking" => {
            let bgm = read_audio_ctx(&resolve(base, p.str("file")))?;
            let opts = DuckOptions {
                duck_db: p.f64("duck_db") as f32,
                threshold_db: p.f64("threshold_db") as f32,
                attack_ms: p.f64("attack_ms") as f32,
                release_ms: p.f64("release_ms") as f32,
                hold_ms: p.f64("hold_ms") as f32,
                lookahead_ms: p.f64("lookahead_ms") as f32,
                bgm_gain_db: p.f64("bgm_gain_db") as f32,
                loop_bgm: p.bool("loop"),
            };
            let rep = mix_with_ducking_in_place(buf, &bgm, &opts)?;
            Limiter::new(p.f64("ceiling_db") as f32).process(buf)?;
            Ok(format!("nhạc bị hạ {:.1}s, giọng có tiếng {:.0}%", rep.ducked_seconds, rep.voiced_ratio * 100.0))
        }
        other => Err(Error::unsupported(format!("op `{other}` chưa có bộ thực thi âm thanh"))),
    }
}

/// Áp chuỗi bước âm thanh lên `buf` trong bộ nhớ (các op phải đã qua `validate`).
/// Dùng chung cho `run` và cho timeline (`nz_timeline`) để hai nơi không lệch hành vi.
pub fn apply_pipeline(
    reg: &Registry,
    pipeline: &[Step],
    base_dir: &Path,
    buf: &mut AudioBuffer,
    measure_each_step: bool,
) -> Result<Vec<StepReport>, RecipeError> {
    let mut steps = Vec::with_capacity(pipeline.len());
    for (i, step) in pipeline.iter().enumerate() {
        let t = Instant::now();
        let spec = reg
            .get(&step.op)
            .ok_or_else(|| RecipeError::Exec(Error::Other(format!("pipeline[{i}]: op `{}` không tồn tại", step.op))))?;
        let params = Step::resolve(step, spec);
        let note = apply_step(&step.op, &params, base_dir, buf)
            .map_err(|e| RecipeError::Exec(Error::Other(format!("pipeline[{i}] `{}`: {e}", step.op))))?;
        let (lufs, true_peak_dbtp) = if measure_each_step { loud(buf) } else { (None, None) };
        steps.push(StepReport {
            index: i,
            op: step.op.clone(),
            duration_s: buf.duration().as_secs_f64(),
            lufs,
            true_peak_dbtp,
            note,
            elapsed_ms: t.elapsed().as_secs_f64() * 1000.0,
        });
    }
    Ok(steps)
}

/// Đọc file âm thanh (.wav/.mp3), lỗi có kèm đường dẫn. `base_dir` giải đường dẫn tương đối.
pub fn read_audio_file(base_dir: &Path, path: &str) -> Result<AudioBuffer, Error> {
    read_audio_ctx(&resolve(base_dir, path))
}

/// Chạy recipe đã nạp. `base_dir` là thư mục để giải đường dẫn tương đối (thường là thư mục chứa file recipe).
pub fn run(loaded: &Loaded, reg: &Registry, base_dir: &Path, opts: &RunOptions) -> Result<RunReport, RecipeError> {
    let t_all = Instant::now();
    let recipe = &loaded.recipe;
    let input = recipe.input.as_deref().unwrap_or_default();

    // Kiểm tra khả năng chạy (khác với kiểm tra cú pháp ở `load`).
    let mut problems = Vec::new();
    for (i, step) in recipe.pipeline.iter().enumerate() {
        if let Some(spec) = reg.get(&step.op) {
            if spec.domain != Domain::Audio {
                problems.push(Issue::error(
                    format!("pipeline[{i}].op"),
                    format!("op `{}` thuộc miền {}, không áp dụng được cho input âm thanh `{input}`", spec.name, spec.domain.name()),
                ));
            }
        }
    }
    if opts.write {
        match recipe.output.as_deref() {
            None => problems.push(Issue::error("output", "thiếu `output` để ghi file (hoặc chạy dry-run)")),
            Some(o) if ext_of(o) != "wav" => {
                problems.push(Issue::error("output", format!("chỉ ghi được .wav, nhận `{o}`")));
            }
            _ => {}
        }
    }
    if !problems.is_empty() {
        return Err(RecipeError::Invalid(problems));
    }
    match ext_of(input).as_str() {
        "wav" | "mp3" => {}
        "mp4" | "mov" | "mkv" => {
            return Err(Error::unsupported(format!("input video `{input}`: bộ chạy hiện chỉ xử lý âm thanh (video chờ a-timeline)")).into());
        }
        other => return Err(Error::unsupported(format!("input `.{other}` (chỉ .wav, .mp3)")).into()),
    }

    let mut buf = read_audio_ctx(&resolve(base_dir, input))?;
    let input_duration_s = buf.duration().as_secs_f64();
    let (input_lufs, input_tp) = if opts.measure_each_step { loud(&buf) } else { (None, None) };

    let steps = apply_pipeline(reg, &recipe.pipeline, base_dir, &mut buf, opts.measure_each_step)?;

    let mut wrote = false;
    if opts.write {
        let out = resolve(base_dir, recipe.output.as_deref().unwrap_or_default());
        if let Some(dir) = out.parent() {
            std::fs::create_dir_all(dir).map_err(Error::from)?;
        }
        write_wav(&out, &buf, WavFormat::Pcm16)?;
        wrote = true;
    }

    Ok(RunReport {
        input: input.to_string(),
        output: recipe.output.clone(),
        input_duration_s,
        input_lufs,
        input_true_peak_dbtp: input_tp,
        output_duration_s: buf.duration().as_secs_f64(),
        steps,
        warnings: loaded.warnings.clone(),
        wrote,
        elapsed_ms: t_all.elapsed().as_secs_f64() * 1000.0,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::recipe::load;
    use nz_core::SAMPLE_RATE;

    struct TempDir(PathBuf);

    impl TempDir {
        fn new(tag: &str) -> Self {
            let d = std::env::temp_dir().join(format!("nz_recipe_{tag}_{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&d);
            std::fs::create_dir_all(&d).unwrap();
            TempDir(d)
        }
    }

    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn tone(freq: f32, secs: f32, amp: f32) -> AudioBuffer {
        let n = (SAMPLE_RATE as f32 * secs) as usize;
        AudioBuffer::from_mono(
            &(0..n).map(|i| amp * (2.0 * std::f32::consts::PI * freq * i as f32 / SAMPLE_RATE as f32).sin()).collect::<Vec<_>>(),
        )
    }

    fn silence(secs: f32) -> AudioBuffer {
        AudioBuffer::silence((SAMPLE_RATE as f32 * secs) as usize)
    }

    fn voice() -> AudioBuffer {
        let mut v = silence(1.0);
        v.append(&tone(250.0, 1.0, 0.2));
        v.append(&silence(1.0));
        v
    }

    fn go(dir: &TempDir, json: &str, write: bool) -> Result<RunReport, RecipeError> {
        let reg = Registry::builtin();
        let loaded = load(json, &reg).map_err(RecipeError::Invalid)?;
        run(&loaded, &reg, &dir.0, &RunOptions { write, ..Default::default() })
    }

    #[test]
    fn end_to_end_writes_output() {
        let d = TempDir::new("e2e");
        write_wav(d.0.join("giong.wav"), &voice(), WavFormat::Float32).unwrap();
        write_wav(d.0.join("nhac.wav"), &tone(220.0, 4.0, 0.3), WavFormat::Float32).unwrap();
        let rep = go(
            &d,
            r#"{
              "input": "giong.wav",
              "pipeline": [
                { "op": "audio_voice_polish" },
                { "op": "audio_bgm_ducking", "file": "nhac.wav", "duck_db": -14 }
              ],
              "output": "out/final.wav"
            }"#,
            true,
        )
        .unwrap();
        assert!(rep.wrote);
        assert_eq!(rep.steps.len(), 2);
        assert!(rep.steps[0].duration_s < rep.input_duration_s, "polish phải cắt lặng");
        let out = read_audio(d.0.join("out").join("final.wav")).unwrap();
        assert!((out.duration().as_secs_f64() - rep.output_duration_s).abs() < 0.01);
        assert!(out.peak() <= nz_core::audio::db_to_gain(-1.0) + 1e-3, "đỉnh {}", out.peak());
    }

    #[test]
    fn dry_run_writes_nothing_but_reports() {
        let d = TempDir::new("dry");
        write_wav(d.0.join("a.wav"), &voice(), WavFormat::Float32).unwrap();
        let rep = go(
            &d,
            r#"{ "input": "a.wav", "output": "b.wav", "pipeline": [ { "op": "audio_trim_silence" } ] }"#,
            false,
        )
        .unwrap();
        assert!(!rep.wrote);
        assert!(!d.0.join("b.wav").exists());
        assert!(rep.output_duration_s < rep.input_duration_s);
        assert!(rep.steps[0].note.contains("bỏ"));
        assert!(rep.to_json().contains("\"steps\""));
    }

    #[test]
    fn normalize_step_reports_target_lufs() {
        let d = TempDir::new("norm");
        write_wav(d.0.join("a.wav"), &tone(500.0, 3.0, 0.05), WavFormat::Float32).unwrap();
        let rep = go(&d, r#"{ "input": "a.wav", "pipeline": [ { "op": "audio_normalize_lufs", "target_lufs": -20 } ] }"#, false).unwrap();
        let l = rep.steps[0].lufs.unwrap();
        assert!((l + 20.0).abs() < 0.1, "{l}");
        assert!(rep.input_lufs.unwrap() < -20.0);
    }

    #[test]
    fn image_op_on_audio_input_is_rejected() {
        let d = TempDir::new("dom");
        write_wav(d.0.join("a.wav"), &voice(), WavFormat::Float32).unwrap();
        let e = go(&d, r#"{ "input": "a.wav", "pipeline": [ { "op": "crop", "ratio": "9:16" } ] }"#, false).unwrap_err();
        match e {
            RecipeError::Invalid(v) => {
                assert_eq!(v[0].path, "pipeline[0].op");
                assert!(v[0].message.contains("miền image"), "{}", v[0]);
            }
            other => panic!("{other}"),
        }
    }

    #[test]
    fn video_input_is_unsupported() {
        let d = TempDir::new("vid");
        let e = go(&d, r#"{ "input": "raw.mp4", "pipeline": [] }"#, false).unwrap_err();
        assert!(matches!(e, RecipeError::Exec(Error::Unsupported(_))), "{e}");
    }

    #[test]
    fn writing_requires_wav_output() {
        let d = TempDir::new("out");
        write_wav(d.0.join("a.wav"), &voice(), WavFormat::Float32).unwrap();
        let e = go(&d, r#"{ "input": "a.wav", "pipeline": [] }"#, true).unwrap_err();
        assert!(e.to_string().contains("thiếu `output`"), "{e}");
        let e = go(&d, r#"{ "input": "a.wav", "output": "b.mp3", "pipeline": [] }"#, true).unwrap_err();
        assert!(e.to_string().contains("chỉ ghi được .wav"), "{e}");
    }

    #[test]
    fn missing_input_file_is_io_error_with_context() {
        let d = TempDir::new("miss");
        let e = go(&d, r#"{ "input": "khong_co.wav", "pipeline": [] }"#, false).unwrap_err();
        assert!(matches!(e, RecipeError::Exec(Error::Io(_))), "{e}");
        assert!(e.to_string().contains("khong_co.wav"), "lỗi phải nêu tên file: {e}");
    }

    #[test]
    fn step_error_names_the_step() {
        let d = TempDir::new("step");
        write_wav(d.0.join("a.wav"), &voice(), WavFormat::Float32).unwrap();
        let e = go(&d, r#"{ "input": "a.wav", "pipeline": [ { "op": "audio_bgm_ducking", "file": "khong_co.wav" } ] }"#, false).unwrap_err();
        assert!(e.to_string().contains("pipeline[0] `audio_bgm_ducking`"), "{e}");
    }
}
