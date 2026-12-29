//! nzm — dòng lệnh của nZ_Media. Toàn bộ logic nằm ở đây (có test); `main.rs` chỉ gọi `main_with`.
//!
//! Quy ước cho AI: thêm `--json` thì MỌI kết quả (cả lỗi) là một object JSON trên stdout,
//! có trường `"ok"`. Không có `--json` thì in tóm tắt cho người đọc; lỗi ra stderr.
//! Mã thoát: 0 = ổn, 1 = recipe/xử lý lỗi, 2 = dùng sai lệnh.

mod ai_cmd;
mod bench;
mod scan_cmd;
mod timeline_cmd;
mod voice_cmd;

use nz_audio::{measure, read_audio, sample_peak_db};
use nz_recipe::{load, run_file, Issue, RecipeError, Registry, RunOptions, RunReport};
use nz_scan::OcrEngineMode;
use nz_timeline::{Backend, RenderOptions};
use serde_json::{json, Value};
use std::io::Write;

pub const USAGE: &str = "\
nzm — công cụ âm thanh/video độc lập của nZ_Media

Dùng:
  nzm check   <recipe.json>   Kiểm lỗi recipe (báo mọi lỗi một lần, có gợi ý sửa)
  nzm dry-run <recipe.json>   Chạy thật trong bộ nhớ, in báo cáo từng bước, KHÔNG ghi file
  nzm run     <recipe.json>   Chạy và ghi file output
  nzm voice   <voices.json|list>  Đổi giọng từng vai, chỉnh ngữ điệu và trộn WAV (gói A9)
  nzm models  list|download|verify|remove [id]   Quản lý kho model & runtime AI không-CUDA
  nzm transcribe <audio|video> [--model large-v3-turbo-q5] [--lang vi] [--beam 5] [--hotwords ...] [--vad|--no-vad] [--out f.json]
  nzm separate   <audio|video> --out-dir <dir> [--stem vocals|music|both] [--sr 16000|44100|48000] [--mono] [--audio-index N] [--overlap F] [--backend auto|gpu|cpu]
  nzm classify   <audio|video> [--spans prescan|spans.json] [--model yamnet-onnx-v1] [--music-threshold 0.4] [--audio-index N] [--backend auto|gpu|cpu]
  nzm tts        <text|list-voices> [--voice mai_anh] [--tone goc] [--speed 1.0] [--mode auto|dml|cpu-int8|cpu-nano|nano-dml] --out <file.wav|mp3>
  nzm tts        --jobs <jobs.json> [--voice ...] [--tone ...] [--speed ...] [--mode ...] [--polish] [--no-trim] [--data-dir <dir>]
  nzm film    <film.json>     Ghép các cảnh H.264 và một bản tiếng tổng
  nzm batch   <manifest.json> Dựng lần lượt các tập dùng chung bộ đệm khẩu hình
  nzm schema                  In JSON Schema của recipe (đưa cho AI)
  nzm ops                     Liệt kê các op và tham số
  nzm info    <file.wav|mp3>  Thời lượng, LUFS, đỉnh
  nzm preview <timeline.json> --at <giây> --out <khung.png>   Dựng đúng một khung ra PNG
  nzm scan    <video.mp4> [--mode zones|strips|full] ...     Quét chữ Trung / vùng cố định trên GPU
  nzm mask    <video.mp4> --spec <spec.json> --out-dir <dir> Dựng mặt nạ nét chữ + nền sạch 1 lượt
  nzm ocr-info                Kiểm tra WinRT OCR và gói ngôn ngữ đã cài trên Windows
  nzm gpu-info                Liệt kê adapter GPU, hỗ trợ NV12 và bộ mã hóa/giải mã H.264 phần cứng (thêm --json)
  nzm timeline                In ví dụ + quy tắc của file timeline (có khóa \"scenes\")
  nzm bench   [số_phút]       Đo tốc độ trên tín hiệu tổng hợp (mặc định 5 phút)
  nzm bench video             Đo tốc độ dựng timeline (4 kịch bản chuẩn) theo --backend; xem tùy chọn bên dưới
  nzm version

Tùy chọn:
  --json         Kết quả dạng JSON trên stdout (có trường \"ok\")
  --no-measure   Bỏ đo LUFS sau từng bước (nhanh hơn trên file dài)
  --at <giây>    Thời điểm khung cần xem (lệnh preview)
  --cache <dir>  Thư mục đệm cho run, dry-run, preview, batch, film, voice hoặc transcribe
  --models-dir <dir> Thư mục lưu model AI (mặc định `<nZ_Media>/models` hoặc env `NZM_MODELS_DIR`)
  --model <id>   Model ASR cho `transcribe`: large-v3-turbo-q5 (mặc định) | small-q5 | tiny-q5 | auto | đường dẫn .bin
  --lang <code>  Ngôn ngữ cho `transcribe` (mặc định: vi)
  --beam <n>     Beam size cho `transcribe` (mặc định: 5)
  --hotwords <s> Từ khóa / tên riêng gợi ý cho `transcribe`
  --vad/--no-vad Bật/tắt lọc im lặng Silero VAD (mặc định: bật)
  --word-timestamps/--no-word-timestamps Bật/tắt mốc thời gian từng từ (mặc định: bật)
  --stem <k>     Luồng cần tách cho `separate`: vocals | music | both (mặc định: both)
  --sr <hz>      Tần số mẫu đầu ra cho `separate`: 16000 | 44100 | 48000
  --mono         Xuất âm thanh mono cho `separate`
  --block-s <s>  Kích thước khối streaming cho `separate` (mặc định: 60)
  --context-s <s> Đệm ngữ cảnh mỗi biên cho `separate` (mặc định: 2)
  --audio-index <n> Chỉ số luồng âm thanh trong video (separate, classify)
  --overlap <f>  Tỉ lệ chồng lấp cửa sổ [0, 1) cho `separate`
  --spans <s>    `prescan` hoặc file spans.json cho `classify`
  --music-threshold <f> Ngưỡng xác suất nhạc [0, 1] cho `classify`
  --voice <id>   Mã giọng đọc cho `tts` (mặc định: mai_anh)
  --tone <id>    Sắc thái giọng DSP cho `tts` (mặc định: goc)
  --speed <f>    Tốc độ đọc cho `tts` (mặc định: 1.0)
  --jobs <file>  File jobs.json tổng hợp hàng loạt cho `tts`
  --ref-audio <file> File giọng mẫu để clone giọng cho `tts`
  --polish       Hậu kỳ âm thanh chuẩn hóa -16 LUFS cho `tts`
  --no-trim      Không cắt khoảng lặng đầu/cuối cho `tts`
  --data-dir <dir> Thư mục dữ liệu chứa custom_voices.json cho `tts` (lặp được)
  --debug-rig    Vẽ khung, điểm neo và tư thế nhân vật (preview)
  --out <file>   File PNG đầu ra (lệnh preview)
  --backend <b>  Nơi dựng khung timeline: auto (mặc định) | cpu | gpu. `gpu` mà chưa có GPU thì báo lỗi, không tự lùi
  --gpu <n>      Ép dùng adapter GPU số n (chỉ có tác dụng khi backend dùng GPU)
  --scenario <t> (bench video) Chỉ chạy kịch bản này: 1080x1920-anh | 1080x1920-clip | 3840x2160@30-anh | 3840x2160@60-anh
  --frames <n>   (bench video) Chỉ đo n khung đầu của mỗi kịch bản (mặc định: cả timeline)
  --encode       (bench video) Đo thêm đầu-cuối: dựng + mã hóa H.264 + ghi MP4
  --keep <dir>   (bench video) Giữ lại ảnh/phụ đề/clip/timeline JSON đã sinh trong <dir> (chạy lại được bằng `nzm run`)

(check, dry-run, run nhận cả recipe âm thanh lẫn timeline; tự nhận biết qua khóa \"scenes\")

Mã thoát: 0 ổn | 1 lỗi recipe/xử lý | 2 dùng sai lệnh";

struct Opts {
    json: bool,
    measure: bool,
    at: Option<f64>,
    out: Option<String>,
    cache: Option<String>,
    debug_rig: bool,
    render: RenderOptions,
    scenario: Option<String>,
    frames: Option<u64>,
    encode: bool,
    keep: Option<String>,
    scan_mode: String,
    mode_raw: Option<String>,
    interval: f64,
    top: f64,
    zones_file: Option<String>,
    crops_dir: Option<String>,
    ocr: OcrEngineMode,
    ocr_lang: Option<String>,
    spec_file: Option<String>,
    out_dir: Option<String>,
    refine: Option<bool>,
    allow_hevc: bool,
    t_start: Option<f64>,
    t_end: Option<f64>,
    models_dir: Option<String>,
    asr_model: Option<String>,
    asr_lang: String,
    asr_beam: u32,
    asr_hotwords: Option<String>,
    asr_vad: bool,
    asr_word_timestamps: bool,
    sep_stem: String,
    sep_sr: Option<u32>,
    sep_mono: bool,
    sep_block_s: Option<f64>,
    sep_context_s: Option<f64>,
    audio_index: Option<u32>,
    sep_overlap: Option<f64>,
    cls_spans: String,
    cls_music_threshold: Option<f64>,
    tts_voice: String,
    tts_tone: String,
    tts_speed: f64,
    tts_jobs: Option<String>,
    tts_ref_audio: Option<String>,
    tts_polish: bool,
    tts_no_trim: bool,
    tts_data_dirs: Vec<String>,
    positional: Vec<String>,
}

fn parse_args(args: &[String]) -> Result<(String, Opts), String> {
    let mut cmd: Option<String> = None;
    let mut o = Opts {
        json: false,
        measure: true,
        at: None,
        out: None,
        cache: None,
        debug_rig: false,
        render: RenderOptions::default(),
        scenario: None,
        frames: None,
        encode: false,
        keep: None,
        scan_mode: "strips".to_string(),
        mode_raw: None,
        interval: 0.2,
        top: 0.0,
        zones_file: None,
        crops_dir: None,
        ocr: OcrEngineMode::Auto,
        ocr_lang: None,
        spec_file: None,
        out_dir: None,
        refine: None,
        allow_hevc: true,
        t_start: None,
        t_end: None,
        models_dir: None,
        asr_model: None,
        asr_lang: "vi".to_string(),
        asr_beam: 5,
        asr_hotwords: None,
        asr_vad: true,
        asr_word_timestamps: true,
        sep_stem: "both".to_string(),
        sep_sr: None,
        sep_mono: false,
        sep_block_s: None,
        sep_context_s: None,
        audio_index: None,
        sep_overlap: None,
        cls_spans: "prescan".to_string(),
        cls_music_threshold: None,
        tts_voice: "mai_anh".to_string(),
        tts_tone: "goc".to_string(),
        tts_speed: 1.0,
        tts_jobs: None,
        tts_ref_audio: None,
        tts_polish: false,
        tts_no_trim: false,
        tts_data_dirs: Vec::new(),
        positional: Vec::new(),
    };
    let mut it = args.iter();
    while let Some(a) = it.next() {
        match a.as_str() {
            "--cache" => o.cache = Some(it.next().filter(|p| !p.is_empty() && !p.starts_with("--")).ok_or("--cache cần đường dẫn thư mục")?.clone()),
            "--debug-rig" => o.debug_rig = true,
            "--at" => {
                let v = it.next().ok_or("`--at` cần một số giây")?;
                o.at = Some(v.parse::<f64>().ok().filter(|x| x.is_finite() && *x >= 0.0).ok_or_else(|| format!("`--at {v}` phải là số giây >= 0"))?);
            }
            "--out" => o.out = Some(it.next().ok_or("`--out` cần một đường dẫn")?.clone()),
            "--backend" => o.render.backend = Backend::parse(it.next().ok_or("`--backend` cần một giá trị: auto, cpu hoặc gpu")?)?,
            "--gpu" => {
                let v = it.next().ok_or("`--gpu` cần số thứ tự adapter (0, 1, ...)")?;
                o.render.gpu = Some(v.parse::<usize>().map_err(|_| format!("`--gpu {v}` phải là số nguyên >= 0"))?);
            }
            "--scenario" => o.scenario = Some(it.next().ok_or("`--scenario` cần tên kịch bản")?.clone()),
            "--frames" => {
                let v = it.next().ok_or("`--frames` cần số khung")?;
                o.frames = Some(v.parse::<u64>().ok().filter(|n| *n > 0).ok_or_else(|| format!("`--frames {v}` phải là số nguyên > 0"))?);
            }
            "--encode" => o.encode = true,
            "--keep" => o.keep = Some(it.next().ok_or("`--keep` cần một thư mục")?.clone()),
            "--mode" => {
                let v = it.next().ok_or("`--mode` cần giá trị (vd zones | strips | full cho scan, hoặc auto | dml | cpu-int8 | cpu-nano | nano-dml cho tts)")?.clone();
                o.mode_raw = Some(v);
            }
            "--interval" => {
                let v = it.next().ok_or("`--interval` cần số giây")?;
                o.interval = v.parse::<f64>().ok().filter(|x| x.is_finite() && *x > 0.0).ok_or_else(|| format!("`--interval {v}` phải > 0"))?;
            }
            "--top" => {
                let v = it.next().ok_or("`--top` cần tỉ lệ 0..0.9")?;
                o.top = v.parse::<f64>().ok().filter(|x| x.is_finite() && *x >= 0.0 && *x < 0.95).ok_or_else(|| format!("`--top {v}` không hợp lệ"))?;
            }
            "--zones" => o.zones_file = Some(it.next().ok_or("`--zones` cần đường dẫn JSON")?.clone()),
            "--crops-dir" => o.crops_dir = Some(it.next().ok_or("`--crops-dir` cần đường dẫn thư mục")?.clone()),
            "--ocr" => o.ocr = OcrEngineMode::parse(it.next().ok_or("`--ocr` cần auto | winrt | none")?)?,
            "--ocr-lang" => o.ocr_lang = Some(it.next().ok_or("`--ocr-lang` cần mã ngôn ngữ (vd zh-Hans-CN)")?.clone()),
            "--spec" => o.spec_file = Some(it.next().ok_or("`--spec` cần đường dẫn JSON")?.clone()),
            "--out-dir" => o.out_dir = Some(it.next().ok_or("`--out-dir` cần đường dẫn thư mục")?.clone()),
            "--refine" => o.refine = Some(true),
            "--no-refine" => o.refine = Some(false),
            "--no-hevc" => o.allow_hevc = false,
            "--t-start" => {
                let v = it.next().ok_or("`--t-start` cần số giây")?;
                o.t_start = Some(v.parse::<f64>().ok().filter(|x| x.is_finite() && *x >= 0.0).ok_or_else(|| format!("`--t-start {v}` không hợp lệ"))?);
            }
            "--t-end" => {
                let v = it.next().ok_or("`--t-end` cần số giây")?;
                o.t_end = Some(v.parse::<f64>().ok().filter(|x| x.is_finite() && *x > 0.0).ok_or_else(|| format!("`--t-end {v}` không hợp lệ"))?);
            }
            "--models-dir" => o.models_dir = Some(it.next().filter(|p| !p.is_empty() && !p.starts_with("--")).ok_or("`--models-dir` cần đường dẫn thư mục")?.clone()),
            "--model" => o.asr_model = Some(it.next().filter(|p| !p.is_empty() && !p.starts_with("--")).ok_or("`--model` cần tên hoặc đường dẫn model")?.clone()),
            "--lang" => o.asr_lang = it.next().filter(|p| !p.is_empty() && !p.starts_with("--")).ok_or("`--lang` cần mã ngôn ngữ (vd vi, zh, en)")?.clone(),
            "--beam" => {
                let v = it.next().ok_or("`--beam` cần số nguyên >= 1")?;
                o.asr_beam = v.parse::<u32>().ok().filter(|n| *n >= 1 && *n <= 16).ok_or_else(|| format!("`--beam {v}` phải trong 1..=16"))?;
            }
            "--hotwords" => o.asr_hotwords = Some(it.next().ok_or("`--hotwords` cần chuỗi từ khóa")?.clone()),
            "--vad" => o.asr_vad = true,
            "--no-vad" => o.asr_vad = false,
            "--word-timestamps" => o.asr_word_timestamps = true,
            "--no-word-timestamps" => o.asr_word_timestamps = false,
            "--stem" => o.sep_stem = it.next().filter(|p| !p.is_empty() && !p.starts_with("--")).ok_or("`--stem` cần vocals | music | both")?.clone(),
            "--sr" => {
                let v = it.next().ok_or("`--sr` cần 16000 | 44100 | 48000")?;
                o.sep_sr = Some(v.parse::<u32>().ok().filter(|n| matches!(n, 16000 | 44100 | 48000)).ok_or_else(|| format!("`--sr {v}` phải là 16000, 44100 hoặc 48000"))?);
            }
            "--mono" => o.sep_mono = true,
            "--block-s" => {
                let v = it.next().ok_or("`--block-s` cần số giây > 0")?;
                o.sep_block_s = Some(v.parse::<f64>().ok().filter(|x| x.is_finite() && *x > 0.0).ok_or_else(|| format!("`--block-s {v}` không hợp lệ"))?);
            }
            "--context-s" => {
                let v = it.next().ok_or("`--context-s` cần số giây >= 0")?;
                o.sep_context_s = Some(v.parse::<f64>().ok().filter(|x| x.is_finite() && *x >= 0.0).ok_or_else(|| format!("`--context-s {v}` không hợp lệ"))?);
            }
            "--audio-index" => {
                let v = it.next().ok_or("`--audio-index` cần số nguyên >= 0")?;
                o.audio_index = Some(v.parse::<u32>().map_err(|_| format!("`--audio-index {v}` phải là số nguyên >= 0"))?);
            }
            "--overlap" => {
                let v = it.next().ok_or("`--overlap` cần số thực trong [0, 1)")?;
                o.sep_overlap = Some(v.parse::<f64>().ok().filter(|x| x.is_finite() && *x >= 0.0 && *x < 1.0).ok_or_else(|| format!("`--overlap {v}` phải trong [0, 1)"))?);
            }
            "--spans" => o.cls_spans = it.next().filter(|p| !p.is_empty() && !p.starts_with("--")).ok_or("`--spans` cần `prescan` hoặc đường dẫn spans.json")?.clone(),
            "--music-threshold" => {
                let v = it.next().ok_or("`--music-threshold` cần số thực trong [0, 1]")?;
                o.cls_music_threshold = Some(v.parse::<f64>().ok().filter(|x| x.is_finite() && *x >= 0.0 && *x <= 1.0).ok_or_else(|| format!("`--music-threshold {v}` phải trong [0, 1]"))?);
            }
            "--voice" => o.tts_voice = it.next().filter(|p| !p.is_empty() && !p.starts_with("--")).ok_or("`--voice` cần mã giọng")?.clone(),
            "--tone" => o.tts_tone = it.next().filter(|p| !p.is_empty() && !p.starts_with("--")).ok_or("`--tone` cần mã sắc thái")?.clone(),
            "--speed" => {
                let v = it.next().ok_or("`--speed` cần số thực trong (0, 4]")?;
                o.tts_speed = v.parse::<f64>().ok().filter(|x| x.is_finite() && *x > 0.0 && *x <= 4.0).ok_or_else(|| format!("`--speed {v}` phải trong (0, 4]"))?;
            }
            "--jobs" => o.tts_jobs = Some(it.next().filter(|p| !p.is_empty() && !p.starts_with("--")).ok_or("`--jobs` cần đường dẫn jobs.json")?.clone()),
            "--ref-audio" => o.tts_ref_audio = Some(it.next().filter(|p| !p.is_empty() && !p.starts_with("--")).ok_or("`--ref-audio` cần đường dẫn file âm thanh mẫu")?.clone()),
            "--polish" => o.tts_polish = true,
            "--no-trim" => o.tts_no_trim = true,
            "--data-dir" => o.tts_data_dirs.push(it.next().filter(|p| !p.is_empty() && !p.starts_with("--")).ok_or("`--data-dir` cần đường dẫn thư mục")?.clone()),
            "--json" => o.json = true,
            "--no-measure" => o.measure = false,
            "-h" | "--help" => cmd = Some("help".into()),
            f if f.starts_with("--") => return Err(format!("tùy chọn lạ `{f}`")),
            _ if cmd.is_none() => cmd = Some(a.clone()),
            _ => o.positional.push(a.clone()),
        }
    }
    cmd.map(|c| (c, o)).ok_or_else(|| "thiếu lệnh".to_string())
}

/// File JSON này là timeline (có khóa `scenes`) chứ không phải recipe âm thanh?
fn is_timeline(file: &str) -> bool {
    std::fs::read_to_string(file).is_ok_and(|t| nz_timeline::is_timeline_json(&t))
}

fn say(out: &mut dyn Write, s: &str) {
    let _ = writeln!(out, "{s}");
}

fn json_out(out: &mut dyn Write, v: &Value) {
    say(out, &serde_json::to_string_pretty(v).unwrap_or_else(|e| format!("{{\"ok\":false,\"error\":\"{e}\"}}")));
}

fn issues_json(issues: &[Issue]) -> Value {
    serde_json::to_value(issues).unwrap_or(Value::Null)
}

/// Điểm vào có thể test: trả mã thoát.
pub fn main_with(args: &[String], out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    let (cmd, o) = match parse_args(args) {
        Ok(x) => x,
        Err(e) => return usage_fail(args.iter().any(|a| a == "--json"), &e, out, err),
    };
    let file = || -> Result<&str, ()> { o.positional.first().map(String::as_str).ok_or(()) };
    let json = o.json;
    let need_file = |out: &mut dyn Write, err: &mut dyn Write| {
        usage_fail(json, &format!("lệnh `{cmd}` cần một đường dẫn file"), out, err)
    };

    let cache = o.cache.as_deref().map(std::path::Path::new);
    if cache.is_some() && !matches!(cmd.as_str(), "run" | "dry-run" | "preview" | "batch" | "film" | "voice" | "transcribe") {
        return usage_fail(json, "--cache chỉ dùng với timeline, batch, film, voice hoặc transcribe", out, err);
    }
    if o.debug_rig && cmd != "preview" { return usage_fail(json, "--debug-rig chỉ dùng cho preview", out, err); }
    match cmd.as_str() {
        "help" => {
            say(out, USAGE);
            0
        }
        "version" => {
            say(out, &format!("nzm {}", env!("CARGO_PKG_VERSION")));
            0
        }
        "schema" => {
            json_out(out, &Registry::builtin().json_schema());
            0
        }
        "ops" => {
            out.write_all(Registry::builtin().help().as_bytes()).ok();
            0
        }
        "check" => match file() {
            Ok(f) if is_timeline(f) => timeline_cmd::check(f, o.json, out, err),
            Ok(f) => cmd_check(f, o.json, out, err),
            Err(()) => need_file(out, err),
        },
        #[cfg(windows)]
        "film" => match file() {
            Ok(f) if o.positional.len()==1 => timeline_cmd::film(f,&o.render,cache,json,out,err),
            _ => need_file(out,err),
        },
        "voice" => match file() {
            Ok(f) if o.positional.len()==1 => voice_cmd::run(f, cache, json, out, err),
            _ => need_file(out, err),
        },
        "models" => match o.positional.first().map(String::as_str) {
            Some(action) => ai_cmd::cmd_models(
                action,
                o.positional.get(1).map(String::as_str),
                o.models_dir.as_deref().map(std::path::Path::new),
                json,
                out,
                err,
            ),
            None => usage_fail(json, "lệnh `models` cần `list | download | verify | remove`", out, err),
        },
        "transcribe" => match file() {
            Ok(f) => {
                let backend = match o.render.backend {
                    Backend::Auto => "auto",
                    Backend::Cpu => "cpu",
                    Backend::Gpu => "gpu",
                };
                let req = nz_ai::TranscribeRequest {
                    input: std::path::PathBuf::from(f),
                    model: o.asr_model.clone().unwrap_or_else(|| nz_ai::DEFAULT_ASR_MODEL.to_string()),
                    lang: o.asr_lang.clone(),
                    beam: o.asr_beam,
                    word_timestamps: o.asr_word_timestamps,
                    vad: o.asr_vad,
                    hotwords: o.asr_hotwords.clone(),
                    backend: backend.to_string(),
                    gpu: o.render.gpu,
                    models_dir: o.models_dir.as_deref().map(std::path::PathBuf::from),
                    cache_dir: cache.map(std::path::Path::to_path_buf),
                    out_json: o.out.as_deref().map(std::path::PathBuf::from),
                };
                ai_cmd::cmd_transcribe(req, json, out, err)
            }
            Err(()) => need_file(out, err),
        },
        "separate" => match (file(), o.out_dir.as_deref()) {
            (Ok(f), Some(od)) => {
                let backend = match o.render.backend {
                    Backend::Auto => "auto",
                    Backend::Cpu => "cpu",
                    Backend::Gpu => "gpu",
                };
                let req = nz_ai::SeparateRequest {
                    input: std::path::PathBuf::from(f),
                    out_dir: std::path::PathBuf::from(od),
                    stem: o.sep_stem.clone(),
                    model: o.asr_model.clone(),
                    sample_rate: o.sep_sr,
                    mono: o.sep_mono,
                    block_s: o.sep_block_s,
                    context_s: o.sep_context_s,
                    audio_index: o.audio_index,
                    overlap: o.sep_overlap,
                    backend: backend.to_string(),
                    models_dir: o.models_dir.as_deref().map(std::path::PathBuf::from),
                };
                ai_cmd::cmd_separate(req, json, out, err)
            }
            (Err(()), _) => need_file(out, err),
            _ => usage_fail(json, "lệnh `separate` cần `--out-dir <dir>`", out, err),
        },
        "classify" => match file() {
            Ok(f) => {
                let backend = match o.render.backend {
                    Backend::Auto => "auto",
                    Backend::Cpu => "cpu",
                    Backend::Gpu => "gpu",
                };
                let req = nz_ai::ClassifyRequest {
                    input: std::path::PathBuf::from(f),
                    spans: o.cls_spans.clone(),
                    model: o.asr_model.clone(),
                    music_threshold: o.cls_music_threshold,
                    audio_index: o.audio_index,
                    backend: backend.to_string(),
                    models_dir: o.models_dir.as_deref().map(std::path::PathBuf::from),
                };
                ai_cmd::cmd_classify(req, json, out, err)
            }
            Err(()) => need_file(out, err),
        },
        "tts" => {
            let data_dirs: Vec<std::path::PathBuf> = o
                .tts_data_dirs
                .iter()
                .map(std::path::PathBuf::from)
                .collect();
            let models_dir = o.models_dir.as_deref().map(std::path::Path::new);
            let first = o.positional.first().map(String::as_str);
            if first == Some("list-voices") {
                ai_cmd::cmd_tts_list_voices(&data_dirs, models_dir, json, out, err)
            } else if o.tts_jobs.is_none() && first.is_none() {
                usage_fail(json, "lệnh `tts` cần `<text>`, `list-voices` hoặc `--jobs <jobs.json>`", out, err)
            } else if o.tts_jobs.is_none() && o.out.is_none() {
                usage_fail(json, "lệnh `tts` cần `--out <file.wav|file.mp3>`", out, err)
            } else {
                let mode = o.mode_raw.as_deref().unwrap_or("auto").to_string();
                let req = nz_ai::TtsRequest {
                    text: if o.tts_jobs.is_some() { None } else { first.map(str::to_string) },
                    jobs: o.tts_jobs.as_deref().map(std::path::PathBuf::from),
                    voice: o.tts_voice.clone(),
                    tone: o.tts_tone.clone(),
                    speed: o.tts_speed,
                    mode,
                    out: o.out.as_deref().map(std::path::PathBuf::from),
                    ref_audio: o.tts_ref_audio.as_deref().map(std::path::PathBuf::from),
                    polish: o.tts_polish,
                    no_trim: o.tts_no_trim,
                    data_dirs,
                    models_dir: o.models_dir.as_deref().map(std::path::PathBuf::from),
                };
                ai_cmd::cmd_tts(req, json, out, err)
            }
        }
        "batch" => match file() {
            Ok(f) if o.positional.len()==1 => timeline_cmd::batch(f, &o.render, cache, o.json, out, err),
            _ => need_file(out, err),
        },
        "dry-run" | "run" => match file() {
            Ok(f) if is_timeline(f) => timeline_cmd::run(f, cmd == "run", &o.render, cache, o.json, out, err),
            Ok(_) if cache.is_some() => usage_fail(json, "--cache cần timeline", out, err),
            Ok(f) => cmd_run(f, cmd == "run", &o, out, err),
            Err(()) => need_file(out, err),
        },
        "preview" => match (file(), o.at, o.out.as_deref()) {
            (Ok(f), Some(at), Some(png)) => timeline_cmd::preview(f, at, png, &o.render, o.debug_rig, cache, o.json, out, err),
            (Err(()), _, _) => need_file(out, err),
            _ => usage_fail(o.json, "lệnh `preview` cần `--at <giây>` và `--out <file.png>`", out, err),
        },
        "ocr-info" => scan_cmd::cmd_ocr_info(o.json, out),
        "scan" => match file() {
            Ok(f) => scan_cmd::cmd_scan(
                f,
                o.mode_raw.as_deref().unwrap_or(&o.scan_mode),
                o.interval,
                o.top,
                o.zones_file.as_deref(),
                o.crops_dir.as_deref(),
                o.ocr,
                o.ocr_lang.as_deref(),
                o.out.as_deref(),
                o.t_start,
                o.t_end,
                o.render.gpu,
                o.allow_hevc,
                o.json,
                out,
                err,
            ),
            Err(()) => need_file(out, err),
        },
        "mask" => match (file(), o.spec_file.as_deref(), o.out_dir.as_deref()) {
            (Ok(f), Some(sp), Some(od)) => scan_cmd::cmd_mask(f, sp, od, o.refine, o.render.gpu, o.json, out, err),
            (Err(()), _, _) => need_file(out, err),
            _ => usage_fail(o.json, "lệnh `mask` cần `--spec <spec.json>` và `--out-dir <dir>`", out, err),
        },
        "gpu-info" => gpu_info(o.json, out, err),
        "timeline" => {
            say(out, timeline_cmd::EXAMPLE);
            0
        }
        "info" => match file() {
            Ok(f) => cmd_info(f, o.json, out, err),
            Err(()) => need_file(out, err),
        },
        "bench" if o.positional.first().map(String::as_str) == Some("video") => bench::run_video(&o, out, err),
        "bench" => {
            // Không đưa số phút: mặc định 5. Đưa mà sai (`abc`, `-5`, `0`, `nan`): lỗi dùng sai lệnh (mã 2), không lặng lẽ đo 5 phút.
            let minutes = match o.positional.first() {
                None => 5.0,
                Some(s) => match s.parse::<f32>() {
                    Ok(m) if m.is_finite() && m > 0.0 => m,
                    _ => return usage_fail(o.json, &format!("`bench` cần số phút > 0 (nhận `{s}`), hoặc `bench video`"), out, err),
                },
            };
            match bench::run(minutes, out) {
                Ok(()) => 0,
                Err(e) => {
                    say(err, &format!("lỗi: {e}"));
                    1
                }
            }
        }
        other => usage_fail(o.json, &format!("lệnh lạ `{other}`"), out, err),
    }
}

/// `nzm gpu-info`: thông tin GPU để biết máy dùng được backend GPU và mã hóa phần cứng không.
fn gpu_info(json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    match nz_videoio_mf::collect_gpu_info() {
        Ok(rep) => {
            if json {
                // JSON do chính nz_videoio_mf sinh; nếu không đọc lại được thì báo lỗi, không in `"gpu": null` kèm ok:true.
                return match serde_json::from_str::<Value>(&rep.to_json()) {
                    Ok(gpu) => {
                        json_out(out, &json!({ "ok": true, "gpu": gpu }));
                        0
                    }
                    Err(e) => {
                        json_out(out, &json!({ "ok": false, "error": format!("JSON thông tin GPU không hợp lệ: {e}") }));
                        1
                    }
                };
            } else {
                say(out, rep.format_human().trim_end());
            }
            0
        }
        Err(e) => {
            if json {
                json_out(out, &json!({ "ok": false, "error": e.to_string() }));
            } else {
                say(err, &format!("lỗi: {e}"));
            }
            1
        }
    }
}

/// Dùng sai lệnh (mã 2). Có `--json` thì vẫn trả JSON `ok:false` trên stdout cho AI đọc.
fn usage_fail(json: bool, msg: &str, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    if json {
        json_out(out, &json!({ "ok": false, "error": msg, "usage": USAGE }));
    } else {
        say(err, &format!("{msg}\n\n{USAGE}"));
    }
    2
}

fn fail_issues(issues: &[Issue], json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    if json {
        json_out(out, &json!({ "ok": false, "issues": issues_json(issues) }));
    } else {
        for i in issues {
            say(err, &i.to_string());
        }
    }
    1
}

fn fail_msg(msg: &str, json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    if json {
        json_out(out, &json!({ "ok": false, "error": msg }));
    } else {
        say(err, &format!("lỗi: {msg}"));
    }
    1
}

fn cmd_check(file: &str, json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    let text = match std::fs::read_to_string(file) {
        Ok(t) => t,
        Err(e) => return fail_msg(&format!("không đọc được `{file}`: {e}"), json, out, err),
    };
    match load(&text, &Registry::builtin()) {
        Ok(l) => {
            if json {
                json_out(out, &json!({ "ok": true, "steps": l.recipe.pipeline.len(), "warnings": issues_json(&l.warnings) }));
            } else {
                say(out, &format!("hợp lệ: {} bước, {} cảnh báo", l.recipe.pipeline.len(), l.warnings.len()));
                for w in &l.warnings {
                    say(out, &w.to_string());
                }
            }
            0
        }
        Err(issues) => fail_issues(&issues, json, out, err),
    }
}

fn cmd_run(file: &str, write: bool, o: &Opts, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    let opts = RunOptions { write, measure_each_step: o.measure };
    match run_file(file, &Registry::builtin(), &opts) {
        Ok(rep) => {
            if o.json {
                json_out(out, &json!({ "ok": true, "report": rep }));
            } else {
                human_report(&rep, write, out);
            }
            0
        }
        Err(RecipeError::Invalid(v)) => fail_issues(&v, o.json, out, err),
        Err(RecipeError::Exec(e)) => fail_msg(&e.to_string(), o.json, out, err),
    }
}

fn cmd_info(file: &str, json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    let buf = match read_audio(file) {
        Ok(b) => b,
        Err(e) => return fail_msg(&format!("`{file}`: {e}"), json, out, err),
    };
    let l = match measure(&buf) {
        Ok(l) => l,
        Err(e) => return fail_msg(&e.to_string(), json, out, err),
    };
    let dur = buf.duration().as_secs_f64();
    let sp = sample_peak_db(&buf);
    if json {
        json_out(
            out,
            &json!({ "ok": true, "file": file, "duration_s": dur, "lufs": finite(l.integrated_lufs),
                     "true_peak_dbtp": finite(l.true_peak_dbtp), "sample_peak_db": finite(sp as f64) }),
        );
    } else {
        say(out, &format!("{file}\n  thời lượng : {} ({dur:.2}s)\n  độ lớn     : {} LUFS\n  đỉnh thật  : {} dBTP\n  đỉnh mẫu   : {} dBFS", mmss(dur), f1(Some(l.integrated_lufs)), f1(Some(l.true_peak_dbtp)), f1(Some(sp as f64))));
    }
    0
}

fn finite(v: f64) -> Value {
    if v.is_finite() {
        json!(v)
    } else {
        Value::Null
    }
}

fn f1(v: Option<f64>) -> String {
    match v {
        Some(x) if x.is_finite() => format!("{x:.1}"),
        _ => "—".into(),
    }
}

fn mmss(secs: f64) -> String {
    let t = secs.round() as u64;
    if t >= 3600 {
        format!("{}:{:02}:{:02}", t / 3600, (t % 3600) / 60, t % 60)
    } else {
        format!("{}:{:02}", t / 60, t % 60)
    }
}

fn human_report(r: &RunReport, write: bool, out: &mut dyn Write) {
    say(out, &format!("{} ({})", if write { "CHẠY" } else { "DRY-RUN" }, r.input));
    say(out, &format!("  vào : {:>8.1}s  {:>6} LUFS  {:>6} dBTP", r.input_duration_s, f1(r.input_lufs), f1(r.input_true_peak_dbtp)));
    for s in &r.steps {
        say(
            out,
            &format!(
                "  {:>2}. {:<22} {:>8.1}s  {:>6} LUFS  {:>6} dBTP  {}  ({:.0} ms)",
                s.index + 1,
                s.op,
                s.duration_s,
                f1(s.lufs),
                f1(s.true_peak_dbtp),
                s.note,
                s.elapsed_ms
            ),
        );
    }
    let dest = match (&r.output, r.wrote) {
        (Some(o), true) => format!("đã ghi {o}"),
        (Some(o), false) => format!("sẽ ghi {o} khi chạy `run`"),
        (None, _) => "không có output".into(),
    };
    say(out, &format!("  ra  : {:>8.1}s  — {dest}", r.output_duration_s));
    for w in &r.warnings {
        say(out, &w.to_string());
    }
    say(out, &format!("  tổng: {:.1}s", r.elapsed_ms / 1000.0));
}

#[cfg(test)]
mod tests {
    mod cache_tests { include!("cache_tests.rs"); }
    use super::*;
    use nz_audio::{write_wav, WavFormat};
    use nz_core::{AudioBuffer, SAMPLE_RATE};
    use std::path::PathBuf;

    struct TempDir(PathBuf);

    impl TempDir {
        fn new(tag: &str) -> Self {
            let d = std::env::temp_dir().join(format!("nzm_cli_{tag}_{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&d);
            std::fs::create_dir_all(&d).unwrap();
            TempDir(d)
        }

        fn path(&self, name: &str) -> String {
            self.0.join(name).to_string_lossy().into_owned()
        }
    }

    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn voice() -> AudioBuffer {
        let tone = |secs: f32| {
            let n = (SAMPLE_RATE as f32 * secs) as usize;
            AudioBuffer::from_mono(&(0..n).map(|i| 0.2 * (i as f32 * 0.03).sin()).collect::<Vec<_>>())
        };
        let mut v = AudioBuffer::silence(SAMPLE_RATE as usize);
        v.append(&tone(1.0));
        v.append(&AudioBuffer::silence(SAMPLE_RATE as usize));
        v
    }

    fn cli(args: &[&str]) -> (i32, String, String) {
        let a: Vec<String> = args.iter().map(|s| s.to_string()).collect();
        let (mut o, mut e) = (Vec::new(), Vec::new());
        let code = main_with(&a, &mut o, &mut e);
        (code, String::from_utf8(o).unwrap(), String::from_utf8(e).unwrap())
    }

    fn setup(tag: &str, recipe: &str) -> (TempDir, String) {
        let d = TempDir::new(tag);
        write_wav(d.path("giong.wav"), &voice(), WavFormat::Float32).unwrap();
        let r = d.path("r.json");
        std::fs::write(&r, recipe).unwrap();
        (d, r)
    }

    const GOOD: &str = r#"{ "input": "giong.wav", "output": "ra.wav", "pipeline": [ { "op": "audio_voice_polish" } ] }"#;

    #[test]
    fn no_args_and_unknown_command_are_usage_errors() {
        let (c, _, e) = cli(&[]);
        assert_eq!(c, 2);
        assert!(e.contains("thiếu lệnh") && e.contains("Dùng:"));
        let (c, _, e) = cli(&["bay"]);
        assert_eq!(c, 2);
        assert!(e.contains("lệnh lạ `bay`"));
        let (c, _, e) = cli(&["check", "--xyz"]);
        assert_eq!(c, 2);
        assert!(e.contains("tùy chọn lạ"));
    }

    #[test]
    fn command_without_file_is_usage_error() {
        for c in ["check", "dry-run", "run", "info"] {
            let (code, _, e) = cli(&[c]);
            assert_eq!(code, 2, "{c}");
            assert!(e.contains("cần một đường dẫn file"), "{c}: {e}");
        }
    }

    #[test]
    fn help_version_schema_ops() {
        assert_eq!(cli(&["help"]).0, 0);
        assert!(cli(&["--help"]).1.contains("nzm check"));
        let (c, o, _) = cli(&["version"]);
        assert!(c == 0 && o.starts_with("nzm "));
        let (c, o, _) = cli(&["schema"]);
        assert_eq!(c, 0);
        let v: Value = serde_json::from_str(&o).unwrap();
        assert!(v["properties"]["pipeline"]["items"]["oneOf"].as_array().unwrap().len() >= 10);
        let (c, o, _) = cli(&["ops"]);
        assert!(c == 0 && o.contains("`audio_bgm_ducking`"));
    }

    #[test]
    fn check_good_and_bad() {
        let (_d, r) = setup("check", GOOD);
        let (c, o, _) = cli(&["check", &r]);
        assert!(c == 0 && o.contains("hợp lệ: 1 bước"), "{o}");

        let (_d2, bad) = setup("checkbad", r#"{ "input": "a.wav", "pipeline": [ { "op": "audio_bgm_duck" } ] }"#);
        let (c, _, e) = cli(&["check", &bad]);
        assert_eq!(c, 1);
        assert!(e.contains("ý bạn là `audio_bgm_ducking`"), "{e}");

        let (c, o, _) = cli(&["check", &bad, "--json"]);
        assert_eq!(c, 1);
        let v: Value = serde_json::from_str(&o).unwrap();
        assert_eq!(v["ok"], json!(false));
        assert_eq!(v["issues"][0]["path"], json!("pipeline[0].op"));
        assert_eq!(v["issues"][0]["severity"], json!("error"));
    }

    #[test]
    fn check_missing_file_is_error_not_panic() {
        let (c, _, e) = cli(&["check", "khong_ton_tai.json"]);
        assert_eq!(c, 1);
        assert!(e.contains("không đọc được"), "{e}");
        let (c, o, _) = cli(&["check", "khong_ton_tai.json", "--json"]);
        assert_eq!(c, 1);
        assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["ok"], json!(false));
    }

    #[test]
    fn check_accepts_bom() {
        let (_d, r) = setup("bom", &format!("\u{feff}{GOOD}"));
        assert_eq!(cli(&["check", &r]).0, 0);
    }

    #[test]
    fn dry_run_reports_and_writes_nothing() {
        let (d, r) = setup("dry", GOOD);
        let (c, o, e) = cli(&["dry-run", &r]);
        assert_eq!(c, 0, "{e}");
        assert!(o.contains("DRY-RUN") && o.contains("audio_voice_polish") && o.contains("sẽ ghi"), "{o}");
        assert!(!std::path::Path::new(&d.path("ra.wav")).exists());

        let (c, o, _) = cli(&["dry-run", &r, "--json", "--no-measure"]);
        assert_eq!(c, 0);
        let v: Value = serde_json::from_str(&o).unwrap();
        assert_eq!(v["ok"], json!(true));
        assert_eq!(v["report"]["wrote"], json!(false));
        assert_eq!(v["report"]["steps"].as_array().unwrap().len(), 1);
        assert!(v["report"]["steps"][0]["lufs"].is_null(), "--no-measure phải bỏ đo");
    }

    #[test]
    fn run_writes_output_and_info_reads_it() {
        let (d, r) = setup("run", GOOD);
        let (c, o, e) = cli(&["run", &r]);
        assert_eq!(c, 0, "{e}");
        assert!(o.contains("CHẠY") && o.contains("đã ghi ra.wav"), "{o}");
        let out = d.path("ra.wav");
        assert!(std::path::Path::new(&out).exists());

        let (c, o, _) = cli(&["info", &out, "--json"]);
        assert_eq!(c, 0);
        let v: Value = serde_json::from_str(&o).unwrap();
        let lufs = v["lufs"].as_f64().unwrap();
        assert!((lufs + 16.0).abs() < 1.0, "{lufs}");
        assert!(v["duration_s"].as_f64().unwrap() < 2.0, "polish phải cắt lặng");
        let (c, o, _) = cli(&["info", &out]);
        assert!(c == 0 && o.contains("LUFS"), "{o}");
    }

    #[test]
    fn run_errors_are_reported_in_both_modes() {
        let (_d, r) = setup("err", r#"{ "input": "khong_co.wav", "pipeline": [] }"#);
        let (c, _, e) = cli(&["dry-run", &r]);
        assert_eq!(c, 1);
        assert!(e.contains("lỗi:"), "{e}");
        let (c, o, _) = cli(&["dry-run", &r, "--json"]);
        assert_eq!(c, 1);
        let v: Value = serde_json::from_str(&o).unwrap();
        assert_eq!(v["ok"], json!(false));
        assert!(v["error"].as_str().unwrap().contains("khong_co"));
    }

    #[test]
    fn run_without_output_field_fails_clearly() {
        let (_d, r) = setup("noout", r#"{ "input": "giong.wav", "pipeline": [] }"#);
        let (c, _, e) = cli(&["run", &r]);
        assert_eq!(c, 1);
        assert!(e.contains("thiếu `output`"), "{e}");
    }

    #[test]
    fn info_on_bad_file_fails() {
        assert_eq!(cli(&["info", "khong_co.wav"]).0, 1);
        assert_eq!(cli(&["info", "x.ogg"]).0, 1);
    }

    #[test]
    fn bench_runs_quickly_on_tiny_input() {
        let (c, o, e) = cli(&["bench", "0.1"]);
        assert_eq!(c, 0, "{e}");
        assert!(o.contains("voice_polish") && o.contains("ducking"), "{o}");
    }

    #[test]
    fn formatting_helpers() {
        assert_eq!(mmss(75.0), "1:15");
        assert_eq!(mmss(3725.0), "1:02:05");
        assert_eq!(f1(None), "—");
        assert_eq!(f1(Some(f64::NEG_INFINITY)), "—");
        assert_eq!(f1(Some(-16.04)), "-16.0");
    }

    #[test]
    fn usage_errors_are_json_when_asked() {
        for args in [&["--json"][..], &["foo", "--json"], &["check", "--json"], &["--bay", "--json"]] {
            let (c, o, e) = cli(args);
            assert_eq!(c, 2, "{args:?}");
            let v: Value = serde_json::from_str(&o).unwrap_or_else(|_| panic!("stdout phải là JSON cho {args:?}: {o}"));
            assert_eq!(v["ok"], json!(false));
            assert!(v["error"].is_string());
            assert!(e.is_empty(), "stderr phải trống khi có --json: {e}");
        }
    }

    #[test]
    fn timeline_files_are_detected_and_checked() {
        let (c, o, _) = cli(&["timeline"]);
        assert_eq!(c, 0);
        assert!(o.contains("transition_in") && o.contains("scenes"));

        let d = TempDir::new("tl");
        let spec = d.path("t.json");
        std::fs::write(&spec, r#"{ "scenes": [ { "image": "khong_co.png", "duration": 1 } ] }"#).unwrap();
        let (c, o, _) = cli(&["check", &spec, "--json"]);
        assert_eq!(c, 1);
        let v: Value = serde_json::from_str(&o).unwrap();
        assert_eq!(v["ok"], json!(false));
        assert_eq!(v["issues"][0]["path"], json!("scenes[0].image"), "{v}");

        // preview thiếu tham số là lỗi dùng sai lệnh (mã 2), vẫn là JSON khi có --json
        let (c, o, _) = cli(&["preview", &spec, "--json"]);
        assert_eq!(c, 2);
        assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["ok"], json!(false));
    }

    #[test]
    fn gpu_info_reports_json_or_a_clear_error() {
        let (c, o, e) = cli(&["gpu-info", "--json"]);
        let v: Value = serde_json::from_str(&o).unwrap_or_else(|_| panic!("stdout phải là JSON: {o}"));
        assert!(e.is_empty(), "stderr phải trống khi có --json: {e}");
        if c == 0 {
            assert_eq!(v["ok"], json!(true));
            assert!(v["gpu"].is_object(), "{v}");
        } else {
            assert_eq!((c, v["ok"].clone()), (1, json!(false)));
            assert!(v["error"].is_string());
        }
        let (c, o, _) = cli(&["gpu-info"]);
        assert!(c == 0 && !o.trim().is_empty() || c == 1);
    }

    #[test]
    fn backend_flags_are_validated_and_gpu_is_not_silently_replaced() {
        // Giá trị sai / thiếu giá trị là lỗi dùng sai lệnh (mã 2), vẫn trả JSON khi có --json.
        for args in [&["dry-run", "x.json", "--backend", "cuda", "--json"][..], &["dry-run", "x.json", "--backend", "--json"], &["dry-run", "x.json", "--gpu", "a", "--json"], &["dry-run", "x.json", "--gpu", "--json"]] {
            let (c, o, _) = cli(args);
            assert_eq!(c, 2, "{args:?}");
            let v: Value = serde_json::from_str(&o).unwrap_or_else(|_| panic!("stdout phải là JSON cho {args:?}: {o}"));
            assert_eq!(v["ok"], json!(false));
        }

        let d = TempDir::new("backend");
        let spec = d.path("t.json");
        nz_image::save_png(&nz_core::Frame::filled(64, 48, nz_core::Rgba::new(200, 30, 30, 255)).unwrap(), d.path("a.png")).unwrap();
        std::fs::write(&spec, r#"{ "video": { "width": 64, "height": 48, "fps": 10 }, "scenes": [ { "image": "a.png", "duration": 0.5 } ] }"#).unwrap();

        let (c, o, _) = cli(&["dry-run", &spec, "--backend", "cpu", "--json"]);
        assert_eq!(c, 0, "{o}");
        assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["report"]["backend"], json!("cpu"));
        let (c, o, _) = cli(&["dry-run", &spec, "--json"]);
        assert_eq!(c, 0, "{o}");
        assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["report"]["backend"], json!("cpu"), "auto lùi về cpu");

        // `gpu` mà không khởi tạo được (adapter 99 không có): lỗi xử lý (mã 1) có thông điệp rõ ràng, không tự lùi về CPU.
        let (c, o, _) = cli(&["dry-run", &spec, "--backend", "gpu", "--gpu", "99", "--json"]);
        assert_eq!(c, 1, "{o}");
        let v: Value = serde_json::from_str(&o).unwrap();
        assert_eq!(v["ok"], json!(false));
        assert!(v["error"].as_str().unwrap_or("").contains("GPU"), "{v}");
    }

    #[test]
    fn bench_video_runs_validates_and_never_hides_a_missing_gpu() {
        // Kịch bản lạ / số khung sai là lỗi dùng sai lệnh (mã 2).
        for args in [&["bench", "video", "--scenario", "khong-co", "--json"][..], &["bench", "video", "--frames", "0", "--json"], &["bench", "video", "--frames", "--json"]] {
            let (c, o, _) = cli(args);
            assert_eq!(c, 2, "{args:?}");
            assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["ok"], json!(false));
        }
        // GPU không dùng được: lỗi mã 1, thông điệp có chữ GPU, không chạy lặng lẽ bằng CPU.
        let (c, o, _) = cli(&["bench", "video", "--scenario", "1080x1920-anh", "--backend", "gpu", "--gpu", "99", "--json"]);
        assert_eq!(c, 1, "{o}");
        let v: Value = serde_json::from_str(&o).unwrap();
        assert_eq!((v["ok"].clone(), v["scenario"].clone()), (json!(false), json!("1080x1920-anh")));
        assert!(v["error"].as_str().unwrap_or("").contains("GPU"), "{v}");
        assert_eq!(v["results"], json!([]));

        // Chạy thật bằng CPU: 2 khung đầu của kịch bản 1080x1920, giữ lại file sinh ra.
        let d = TempDir::new("benchvideo");
        let keep = d.path("giu");
        let (c, o, e) = cli(&["bench", "video", "--scenario", "1080x1920-anh", "--frames", "2", "--backend", "cpu", "--keep", &keep, "--json"]);
        assert_eq!(c, 0, "{o} {e}");
        let v: Value = serde_json::from_str(&o).unwrap();
        let r = &v["results"][0];
        assert_eq!((r["scenario"].clone(), r["backend"].clone(), r["frames"].clone()), (json!("1080x1920-anh"), json!("cpu"), json!(2)));
        assert!(r["ms_per_frame"].as_f64().unwrap() > 0.0);
        assert!(std::path::Path::new(&keep).join("1080x1920-anh").join("1080x1920-anh.json").is_file(), "--keep phải giữ timeline đã sinh");

        // Bản dạng bảng cho người đọc.
        let (c, o, _) = cli(&["bench", "video", "--scenario", "1080x1920-anh", "--frames", "1"]);
        assert_eq!(c, 0);
        assert!(o.contains("1080x1920-anh") && o.contains("ms/khung"), "{o}");
    }

    #[test]
    fn ai_models_and_transcribe_cli_contracts() {
        let d = TempDir::new("ai_cli");
        let (c, o, e) = cli(&["models", "list", "--models-dir", &d.path("models"), "--json"]);
        assert_eq!(c, 0, "{e}");
        let v: Value = serde_json::from_str(&o).unwrap();
        assert_eq!(v["ok"], json!(true));
        let ids: Vec<&str> = v["models"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|m| m["id"].as_str())
            .collect();
        assert!(ids.contains(&"whisper-runtime") && ids.contains(&"small-q5") && ids.contains(&"silero-vad"));

        let (c, o, _) = cli(&["models", "verify", "--models-dir", &d.path("models"), "--json"]);
        assert_eq!(c, 0);
        let v: Value = serde_json::from_str(&o).unwrap();
        assert_eq!(v["ok"], json!(false), "chưa tải model nên ok phải false");
        assert!(v["results"].is_array());

        let (c, o, _) = cli(&["models", "--json"]);
        assert_eq!(c, 2);
        assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["ok"], json!(false));

        let (c, o, _) = cli(&["transcribe", "--json"]);
        assert_eq!(c, 2);
        assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["ok"], json!(false));

        let (c, o, _) = cli(&["separate", "--json"]);
        assert_eq!(c, 2);
        assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["ok"], json!(false));

        let (c, o, _) = cli(&["separate", "x.wav", "--json"]);
        assert_eq!(c, 2);
        assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["ok"], json!(false));

        // Corrupted model file must make `models verify` (even without model_id) exit 1.
        let bad_model = std::path::PathBuf::from(d.path("models")).join("silero-vad").join("ggml-silero-v5.1.2.bin");
        std::fs::create_dir_all(bad_model.parent().unwrap()).unwrap();
        std::fs::write(&bad_model, b"corrupted-model-bytes").unwrap();
        let (c, o, _) = cli(&["models", "verify", "--models-dir", &d.path("models"), "--json"]);
        assert_eq!(c, 1, "model hỏng phải trả exit 1: {o}");
        let v: Value = serde_json::from_str(&o).unwrap();
        assert_eq!(v["ok"], json!(false));
        let vad = v["results"].as_array().unwrap().iter().find(|r| r["id"] == "silero-vad").unwrap();
        assert_eq!(vad["status"], json!("sha256_mismatch"));

        // classify CLI contracts
        let (c, o, _) = cli(&["classify", "--json"]);
        assert_eq!(c, 2);
        assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["ok"], json!(false));
        let (c, o, _) = cli(&["classify", "x.wav", "--music-threshold", "1.5", "--json"]);
        assert_eq!(c, 2);
        assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["ok"], json!(false));

        // tts CLI contracts & --mode separation from scan
        let (c, o, _) = cli(&["tts", "--json"]);
        assert_eq!(c, 2);
        assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["ok"], json!(false));
        let (c, o, _) = cli(&["tts", "Xin chào", "--json"]);
        assert_eq!(c, 2);
        assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["ok"], json!(false));
        let (c, o, _) = cli(&["tts", "Xin chào", "--out", "o.wav", "--speed", "0", "--json"]);
        assert_eq!(c, 2);
        assert_eq!(serde_json::from_str::<Value>(&o).unwrap()["ok"], json!(false));
        let (c, o, _) = cli(&["tts", "Xin chào", "--out", "o.wav", "--mode", "cuda", "--json"]);
        assert_eq!(c, 1, "tts --mode cuda phải bị nz_ai từ chối với exit 1: {o}");
        let v: Value = serde_json::from_str(&o).unwrap();
        assert_eq!(v["ok"], json!(false));
        assert!(v["error"].as_str().unwrap_or("").contains("mode"));

        // parse_args: scan defaults to strips, tts defaults to auto, --mode passes through to each
        let (_, scan_opts) = parse_args(&["scan".into(), "a.mp4".into()]).unwrap();
        assert_eq!(scan_opts.mode_raw.as_deref().unwrap_or(&scan_opts.scan_mode), "strips");
        let (_, tts_opts) = parse_args(&["tts".into(), "hi".into(), "--out".into(), "a.wav".into()]).unwrap();
        assert_eq!(tts_opts.mode_raw.as_deref().unwrap_or("auto"), "auto");
        let (_, tts_nano) = parse_args(&["tts".into(), "hi".into(), "--mode".into(), "nano-dml".into(), "--out".into(), "a.wav".into(), "--polish".into(), "--no-trim".into(), "--data-dir".into(), "d1".into(), "--data-dir".into(), "d2".into()]).unwrap();
        assert_eq!(tts_nano.mode_raw.as_deref(), Some("nano-dml"));
        assert!(tts_nano.tts_polish && tts_nano.tts_no_trim);
        assert_eq!(tts_nano.tts_data_dirs, vec!["d1", "d2"]);
    }
}
