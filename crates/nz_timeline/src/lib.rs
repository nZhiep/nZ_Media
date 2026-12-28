//! nz_timeline — ghép ảnh + video + chữ + chuyển cảnh + giọng/nhạc thành một file MP4 (H.264 + AAC).
//!
//! Giao thức giống recipe: một file JSON mô tả cả video; `check` báo mọi lỗi một lần; `dry-run` dựng
//! thử vài khung đại diện + xử lý âm thanh thật để biết trước kết quả và thời gian; `run` xuất file;
//! `preview` xuất đúng một khung ra PNG để AI nhìn lại.
//!
//! Chính sách đồng bộ: timeline KHÔNG cho cắt lặng giọng bằng `audio_trim_silence` (xem `spec::parse_audio`), vì
//! hình và phụ đề giữ nguyên mốc giờ nên giọng ngắn đi sẽ lệch. Muốn cắt lặng đúng cách: `audio.jump_cut` (module
//! `jump`) cắt giọng, hình, chữ karaoke cùng các đoạn đó và có thể xuất SRT đã dịch mốc.

mod actors;
use actors::PreparedAnimation;
use std::sync::Arc;
pub mod backend;
pub mod bench;
mod dialogue;
mod cache;
pub use cache::CacheStats;
mod batch;
#[cfg(windows)]
mod film;
#[cfg(windows)]
pub use film::film;
pub use batch::run_batch;
mod parts;
pub mod gpu;
#[cfg(windows)]
mod hw;
pub mod jump;
pub mod render;
pub mod spec;

pub use backend::{open_source, resolve_gpu, Backend, BoxSource, FallbackSource, FrameError, FrameSource, GpuFrame, RenderOptions, Rendered};
pub use jump::{JumpCutReport, JumpMap, RetimedSource};
pub use render::Renderer;

/// Số khung dựng sẵn tối đa chờ mã hóa (mỗi khung 1080x1920 ≈ 8 MB).
const PIPELINE_DEPTH: usize = 4;
pub use spec::{parse, Timeline};

use nz_audio::measure;
use nz_core::{AudioBuffer, Error, Frame, Time, VideoOptions, VideoWriter};
use nz_recipe::{apply_pipeline, read_audio_file, Issue, RecipeError, Registry, StepReport};
use serde::Serialize;
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::time::Instant;

/// Văn bản JSON này là một timeline (có khóa `scenes`) hay một recipe âm thanh?
pub fn is_timeline_json(text: &str) -> bool {
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    serde_json::from_str::<Value>(text).ok().is_some_and(|v| v.get("scenes").is_some())
}

#[derive(Clone, Debug, Serialize)]
pub struct SceneReport {
    pub index: usize,
    pub kind: &'static str,
    pub source: String,
    pub start_s: f64,
    pub end_s: f64,
    pub transition_in: Option<String>,
}

#[derive(Clone, Debug, Serialize)]
pub struct AudioReport {
    pub voice: String,
    pub duration_s: f64,
    pub lufs: Option<f64>,
    pub true_peak_dbtp: Option<f64>,
    pub steps: Vec<StepReport>,
}

#[derive(Clone, Debug, Serialize)]
pub struct Report {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cache: Option<CacheStats>,
    pub output: Option<String>,
    pub width: u32,
    pub height: u32,
    pub fps: f64,
    pub duration_s: f64,
    pub frames: u64,
    /// Backend dựng khung thực sự đã dùng (`"cpu"`).
    pub backend: String,
    /// Adapter GPU đã dùng (chỉ khi backend là `gpu`).
    pub adapter: Option<String>,
    /// Bộ mã hóa H.264 thực sự đã dùng (vd `NVIDIA H.264 Encoder MFT` = phần cứng); `None` khi dry-run.
    pub encoder: Option<String>,
    pub scenes: Vec<SceneReport>,
    pub audio: Option<AudioReport>,
    /// Có khi bật `audio.jump_cut`: các đoạn đã bỏ và độ dài trước/sau.
    pub jump_cut: Option<JumpCutReport>,
    pub warnings: Vec<Issue>,
    /// `false` khi dry-run.
    pub wrote: bool,
    /// Dry-run: số khung đã dựng thử.
    pub probed_frames: u64,
    /// Thời gian dựng trung bình mỗi khung (ms), chưa tính mã hóa H.264 (mã hóa chạy song song với dựng).
    pub ms_per_frame: f64,
    /// Ước lượng tổng thời gian dựng (giây), đã tính mã hóa song song và thời gian nạp tài nguyên; sai số vài chục %.
    pub estimated_render_s: f64,
    pub elapsed_ms: f64,
}

impl Report {
    pub fn to_json(&self) -> String {
        serde_json::to_string_pretty(self).unwrap_or_else(|e| format!("{{\"error\":\"{e}\"}}"))
    }
}

fn ext_of(p: &str) -> String {
    Path::new(p).extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase()
}

/// Kiểm các file tham chiếu có tồn tại và đúng định dạng (khác với kiểm cú pháp ở `parse`).
pub fn check_files(tl: &Timeline, base: &Path) -> Vec<Issue> {
    let mut v = Vec::new();
    let mut need = |path: String, p: &str, exts: &[&str], what: &str| {
        if !exts.contains(&ext_of(p).as_str()) {
            v.push(Issue::error(path.clone(), format!("{what} `{p}`: chỉ nhận {}", exts.join(", "))));
        } else if !render::resolve(base, p).is_file() {
            v.push(Issue::error(path, format!("không tìm thấy file `{p}`")));
        }
    };
    for (i, s) in tl.scenes.iter().enumerate() {
        match &s.media {
            spec::Media::Image(p) => need(format!("scenes[{i}].image"), p, &["png", "jpg", "jpeg"], "ảnh"),
            spec::Media::Video { path, .. } => need(format!("scenes[{i}].video"), path, &["mp4", "m4v", "mov"], "video"),
        }
    }
    if let Some(a) = &tl.audio {
        if a.clips.is_empty() {
            need("audio.voice".into(), &a.voice, &["wav", "mp3"], "giọng");
        }
        for (i, clip) in a.clips.iter().enumerate() {
            need(format!("audio.clips[{i}].file"), &clip.file, &["wav", "mp3"], "câu thoại");
        }
    }
    if let Some(c) = &tl.captions {
        need("captions.srt".into(), &c.srt, &["srt"], "phụ đề");
    }
    for (i, er) in tl.erase_regions.iter().enumerate() {
        need(format!("erase_regions[{i}].mask"), &er.mask, &["png", "jpg", "jpeg"], "mặt nạ xóa chữ");
        if let Some(cp) = &er.clean_plate {
            need(
                format!("erase_regions[{i}].clean_plate"),
                cp,
                &["png", "jpg", "jpeg"],
                "mảnh nền sạch",
            );
        }
    }
    for (i, ov) in tl.overlays.iter().enumerate() {
        need(format!("overlays[{i}].image"), &ov.image, &["png", "jpg", "jpeg"], "ảnh phủ (logo)");
    }
    if let Some(animation) = &tl.animation {
        for (i, actor) in animation.actors.iter().enumerate() {
            if let Err(message) = actors::load_rig(actor, base) {
                v.push(Issue::error(format!("animation.actors[{i}].rig"), message));
            }
        }
    }
    if let Some(o) = &tl.output {
        if ext_of(o) != "mp4" {
            v.push(Issue::error("output", format!("chỉ ghi được .mp4, nhận `{o}`")));
        }
    }
    v
}

/// Đọc + kiểm toàn bộ (cú pháp, ngữ nghĩa, file tồn tại). `Err` chứa mọi vấn đề.
pub fn load(text: &str, base: &Path, reg: &Registry) -> Result<(Timeline, Vec<Issue>), Vec<Issue>> {
    let (tl, mut issues) = load_assets(text, base, reg)?;
    if tl.audio.as_ref().is_some_and(|a| !a.clips.is_empty()) ||
        tl.animation.as_ref().is_some_and(|a| a.actors.iter().any(|actor| actor.lip_sync.as_ref().is_some_and(|l| l.visemes.is_some()))) {
        // File length and overload cannot be determined by JSON validation alone.
        match raw_animation(&tl, base) {
            Ok(anim) => issues.extend(anim.warnings.clone()),
            Err(RecipeError::Invalid(errors)) => return Err(errors),
            Err(e) => return Err(vec![Issue::error("audio.clips", e.to_string())]),
        }
    }
    Ok((tl, issues))
}

// Executing commands validate and mix once in read_voice, before opening a writer.
fn load_assets(text: &str, base: &Path, reg: &Registry) -> Result<(Timeline, Vec<Issue>), Vec<Issue>> {
    let (tl, mut issues) = parse(text, reg)?;
    issues.extend(check_files(&tl, base));
    if issues.iter().any(Issue::is_error) {
        Err(issues)
    } else {
        Ok((tl, issues))
    }
}

fn scene_reports(tl: &Timeline) -> Vec<SceneReport> {
    let slots = tl.slots();
    tl.scenes
        .iter()
        .enumerate()
        .map(|(i, s)| SceneReport {
            index: i,
            kind: match s.media {
                spec::Media::Image(_) => "image",
                spec::Media::Video { .. } => "video",
            },
            source: match &s.media {
                spec::Media::Image(p) => p.clone(),
                spec::Media::Video { path, .. } => path.clone(),
            },
            start_s: slots[i].start_us as f64 / 1e6,
            end_s: slots[i].end_us as f64 / 1e6,
            transition_in: s.transition_in.map(|t| format!("{:?} {}s", t.kind, t.duration)),
        })
        .collect()
}

fn frame_count(total_us: i64, fps: nz_core::Rational) -> u64 {
    let den = fps.den as u128 * 1_000_000;
    ((total_us.max(0) as u128 * fps.num as u128).div_ceil(den) as u64).max(1)
}

/// Keep one copy of the decoded voice. Tracks always use the original clock.
struct VoiceInput {
    audio: Option<AudioBuffer>,
    jump: Option<JumpMap>,
    animation: Arc<PreparedAnimation>,
}

#[cfg(test)]
thread_local! {
    static VOICE_READS: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
}

fn decode_voice(base: &Path, voice: &str) -> Result<AudioBuffer, RecipeError> {
    #[cfg(test)]
    VOICE_READS.with(|n| n.set(n.get() + 1));
    Ok(read_audio_file(base, voice)?)
}

fn read_voice(tl: &Timeline, base: &Path, full: bool) -> Result<VoiceInput, RecipeError> {
    let needs_voice = PreparedAnimation::needs_voice(tl);
    let cut = tl.audio.as_ref().and_then(|a| a.jump_cut.as_ref());
    let (mut audio, animation) = if tl.audio.as_ref().is_some_and(|a| !a.clips.is_empty()) {
        let (mix, animation) = dialogue::prepare(tl, base)?;
        (Some(mix), animation)
    } else {
        let audio = tl.audio.as_ref().filter(|_| full || needs_voice || cut.is_some())
            .map(|a| decode_voice(base, &a.voice)).transpose()?;
        let animation = PreparedAnimation::new(tl, base, audio.as_ref())?;
        (audio, animation)
    };
    let jump = cut.zip(audio.as_mut()).map(|(j, buf)| {
        JumpMap::new(nz_audio::trim_silence_in_place(buf, &j.options).removed)
    }).filter(|map| !map.is_empty());
    Ok(VoiceInput { audio, jump, animation })
}

// Raw sources use original time. Only the caller wrapping RetimedSource needs a jump map.
fn raw_animation(tl: &Timeline, base: &Path) -> Result<Arc<PreparedAnimation>, RecipeError> {
    if tl.audio.as_ref().is_some_and(|a| !a.clips.is_empty()) {
        return Ok(dialogue::prepare(tl, base)?.1);
    }
    if !PreparedAnimation::needs_voice(tl) {
        return PreparedAnimation::new(tl, base, None);
    }
    let voice = tl.audio.as_ref().map(|a| decode_voice(base, &a.voice)).transpose()?;
    PreparedAnimation::new(tl, base, voice.as_ref())
}

type BuiltAudio = (Option<(AudioBuffer, Vec<StepReport>)>, Option<JumpMap>, Arc<PreparedAnimation>);

fn build_audio(tl: &Timeline, base: &Path, reg: &Registry) -> Result<BuiltAudio, RecipeError> {
    let VoiceInput { audio, jump, animation } = read_voice(tl, base, true)?;
    let processed = match (tl.audio.as_ref(), audio) {
        (Some(a), Some(mut buf)) => {
            let steps = apply_pipeline(reg, &a.pipeline, base, &mut buf, true)?;
            Some((buf, steps))
        }
        _ => None,
    };
    Ok((processed, jump, animation))
}

/// Dịch mốc file SRT theo bản đồ cắt rồi ghi ra `jump_cut.srt_out` (nếu được yêu cầu). Trả về đường dẫn đã ghi.
fn write_retimed_srt(tl: &Timeline, base: &Path, jump: &JumpMap, warnings: &mut Vec<Issue>) -> Result<Option<String>, RecipeError> {
    let (Some(cfg), Some(caps)) = (tl.audio.as_ref().and_then(|a| a.jump_cut.as_ref()), &tl.captions) else {
        return Ok(None);
    };
    let Some(out) = &cfg.srt_out else {
        return Ok(None);
    };
    let src = render::resolve(base, &caps.srt);
    let text = std::fs::read_to_string(&src).map_err(|e| Error::from(std::io::Error::new(e.kind(), format!("`{}`: {e}", src.display()))))?;
    let dst = render::resolve(base, out);
    if let Some(dir) = dst.parent().filter(|d| !d.as_os_str().is_empty()) {
        std::fs::create_dir_all(dir).map_err(Error::from)?;
    }
    let (srt, warns) = jump.retime_srt_with_warnings(&text);
    warnings.extend(warns.into_iter().map(|m| Issue::warning("jump_cut.srt_out", m)));
    std::fs::write(&dst, srt).map_err(Error::from)?;
    Ok(Some(dst.display().to_string()))
}

fn audio_report(tl: &Timeline, buf: &AudioBuffer, steps: Vec<StepReport>) -> AudioReport {
    let l = measure(buf).ok();
    AudioReport {
        voice: tl.audio.as_ref().map(|a| if a.clips.is_empty() { a.voice.clone() } else { format!("{} clips", a.clips.len()) }).unwrap_or_default(),
        duration_s: buf.duration().as_secs_f64(),
        lufs: l.as_ref().map(|l| l.integrated_lufs).filter(|v| v.is_finite()),
        true_peak_dbtp: l.as_ref().map(|l| l.true_peak_dbtp).filter(|v| v.is_finite()),
        steps,
    }
}

fn base_warnings(tl: &Timeline, mut w: Vec<Issue>) -> Vec<Issue> {
    if tl.audio.is_none() && tl.scenes.iter().any(|s| matches!(s.media, spec::Media::Video { .. })) {
        w.push(Issue::warning("audio", "không có `audio`: tiếng của các clip video sẽ bị bỏ, file xuất không có âm thanh"));
    }
    w
}

/// Tin nhắn từ luồng dựng khung sang luồng mã hóa.
enum Msg {
    /// Cảnh báo mới (nạp tài nguyên, hoặc phát sinh lúc dựng như lùi từ GPU sang CPU) + backend đang dùng.
    Ready(Vec<Issue>, &'static str, Option<String>),
    Frame(Frame),
    /// Khung còn nằm trên VRAM: đưa thẳng cho bộ mã hóa phần cứng nếu writer nhận được.
    Gpu(backend::GpuFrame),
    Failed(RecipeError),
}

/// Thông tin nguồn khung do luồng dựng báo về: cảnh báo khi nạp tài nguyên và backend đang dùng.
struct SourceInfo {
    warnings: Vec<Issue>,
    backend: &'static str,
    adapter: Option<String>,
}

/// Luồng chính: nhận khung theo thứ tự, mã hóa, và ghi phần âm thanh tương ứng xen kẽ.
fn drain_frames(
    rx: std::sync::mpsc::Receiver<Msg>,
    writer: &mut dyn VideoWriter,
    audio: Option<&AudioBuffer>,
    fps: nz_core::Rational,
    n: u64,
    info: &mut SourceInfo,
    progress: &mut dyn FnMut(u64, u64),
) -> Result<(), RecipeError> {
    let (mut written, mut done) = (0usize, 0u64);
    while done < n {
        match rx.recv() {
            Ok(Msg::Ready(w, b, a)) => {
                info.warnings.extend(w);
                info.backend = b;
                info.adapter = a;
            }
            Ok(msg @ (Msg::Frame(_) | Msg::Gpu(_))) => {
                match msg {
                    Msg::Frame(frame) => writer.write_frame(&frame)?,
                    Msg::Gpu(g) => {
                        // `HwWriter` tự khóa GPU rất ngắn chỉ ở pha `prepare_gpu_frame`; nhả khóa khi chờ fence & `WriteSample`.
                        if !writer.write_gpu_image(&g.image, g.pts)? {
                            // Writer không nhận ảnh GPU: khóa GPU để tải về RAM rồi ghi như khung thường.
                            let mut f = {
                                let _gpu = gpu::lock();
                                g.ctx.download(&g.image).map_err(|e| e.into_core_error())?
                            };
                            f.pts = g.pts;
                            writer.write_frame(&f)?;
                        }
                    }
                    _ => unreachable!("đã lọc ở mẫu trên"),
                }
                if let Some(a) = audio {
                    let upto = if done + 1 == n { a.frames() } else { AudioBuffer::frame_at(fps.frame_time(done + 1)).min(a.frames()) };
                    if upto > written {
                        writer.write_audio(&a.slice(written, upto))?;
                        written = upto;
                    }
                }
                done += 1;
                progress(done, n);
            }
            Ok(Msg::Failed(e)) => return Err(e),
            Err(_) => return Err(Error::Other("luồng dựng khung dừng đột ngột".into()).into()),
        }
    }
    Ok(())
}

/// Dựng toàn bộ video và ghi qua `writer`. `progress(đã_xong, tổng)` được gọi mỗi khung.
pub fn render_video(
    tl: &Timeline,
    base: &Path,
    reg: &Registry,
    writer: Box<dyn VideoWriter>,
    progress: &mut dyn FnMut(u64, u64),
) -> Result<Report, RecipeError> {
    render_video_with(tl, base, reg, writer, &RenderOptions::default(), progress)
}

/// Như `render_video`, chọn backend dựng khung qua `opts`.
pub fn render_video_with(
    tl: &Timeline,
    base: &Path,
    reg: &Registry,
    writer: Box<dyn VideoWriter>,
    opts: &RenderOptions,
    progress: &mut dyn FnMut(u64, u64),
) -> Result<Report, RecipeError> {
    render_video_core(tl, base, reg, writer, &|animation| backend::open_prepared(tl, base, opts, animation), progress)
}

/// Hàm tạo nguồn khung; được gọi trong luồng dựng.
type SourceFactory<'a> = dyn Fn(Arc<PreparedAnimation>) -> Result<BoxSource<'a>, RecipeError> + Sync + 'a;

/// Lõi của `render_video`: nhận hàm tạo nguồn khung để test được đường lùi GPU→CPU bằng nguồn giả lỗi.
pub(crate) fn render_video_core<'a>(
    tl: &'a Timeline,
    base: &Path,
    reg: &Registry,
    writer: Box<dyn VideoWriter>,
    make_source: &SourceFactory<'a>,
    progress: &mut dyn FnMut(u64, u64),
) -> Result<Report, RecipeError> {
    let t_all = Instant::now();
    let audio = build_audio(tl, base, reg)?;
    render_prepared(tl, base, writer, make_source, progress, audio, t_all)
}

fn render_prepared<'a>(
    tl: &'a Timeline,
    base: &Path,
    mut writer: Box<dyn VideoWriter>,
    make_source: &SourceFactory<'a>,
    progress: &mut dyn FnMut(u64, u64),
    (audio0, jump, animation): BuiltAudio,
    t_all: Instant,
) -> Result<Report, RecipeError> {
    let visual_us = tl.visual_duration_us();
    // Có jump_cut: phần hình ngắn đi đúng bằng các đoạn lặng đã bỏ khỏi giọng.
    let visual_us = jump.as_ref().map_or(visual_us, |j| j.new_len(visual_us));
    let total_us = visual_us.max(audio0.as_ref().map_or(0, |(b, _)| b.duration().micros()));
    let n = frame_count(total_us, tl.video.fps);
    let audio = audio0.map(|(mut b, s)| {
        let need = AudioBuffer::frame_at(tl.video.fps.frame_time(n));
        if b.frames() < need {
            b.append(&AudioBuffer::silence(need - b.frames()));
        }
        (b, s)
    });

    // Đường ống hai luồng: luồng phụ dựng khung (hiệu ứng, chuyển cảnh, chữ), luồng chính mã hóa H.264 và
    // ghi âm thanh. Hai việc chồng lên nhau nên tổng thời gian ≈ việc chậm hơn thay vì tổng hai việc.
    // Nguồn khung (`FrameSource`) được tạo NGAY TRONG luồng phụ (clip video mở ở đó) nên không cần chuyển qua luồng khác.
    let mut info = SourceInfo { warnings: Vec::new(), backend: "cpu", adapter: None };
    let mut result: Result<(), RecipeError> = Ok(());
    let jump_ref = jump.as_ref();
    std::thread::scope(|scope| {
        let (tx, rx) = std::sync::mpsc::sync_channel::<Msg>(PIPELINE_DEPTH);
        scope.spawn(move || {
            let mut r = match make_source(animation) {
                Ok(r) => r,
                Err(e) => {
                    let _ = tx.send(Msg::Failed(e));
                    return;
                }
            };
            if let Some(j) = jump_ref {
                r = Box::new(RetimedSource::new(r, j.clone()));
            }
            let mut backend = r.backend_name();
            if tx.send(Msg::Ready(r.warnings().to_vec(), backend, r.adapter_name())).is_err() {
                return;
            }
            for i in 0..n {
                match r.render_native(tl.video.fps.frame_time(i), i) {
                    Ok(f) => {
                        // Nguồn có thể vừa lùi từ GPU sang CPU ở khung này: báo cảnh báo + backend mới TRƯỚC khung.
                        let runtime = r.drain_runtime_warnings();
                        if !runtime.is_empty() || r.backend_name() != backend {
                            backend = r.backend_name();
                            if tx.send(Msg::Ready(runtime, backend, r.adapter_name())).is_err() {
                                return;
                            }
                        }
                        let msg = match f {
                            backend::Rendered::Cpu(f) => Msg::Frame(f),
                            backend::Rendered::Gpu(g) => Msg::Gpu(g),
                        };
                        if tx.send(msg).is_err() {
                            return; // luồng chính đã dừng (lỗi ghi file)
                        }
                    }
                    Err(e) => {
                        let _ = tx.send(Msg::Failed(e.into()));
                        return;
                    }
                }
            }
        });

        result = drain_frames(rx, writer.as_mut(), audio.as_ref().map(|(b, _)| b), tl.video.fps, n, &mut info, progress);
    });
    result?;
    let encoder = writer.encoder_name();
    let writer_warnings = writer.drain_warnings();
    writer.finish()?;
    let (backend, adapter) = (info.backend, info.adapter);
    let mut warnings = base_warnings(tl, info.warnings);
    warnings.extend(writer_warnings.into_iter().map(|m| Issue::warning("encoder", m)));
    let jump_cut = match &jump {
        Some(j) => {
            warnings.extend(j.transition_warnings(tl));
            let srt_out = write_retimed_srt(tl, base, j, &mut warnings)?;
            Some(JumpCutReport::new(j, tl.visual_duration_us(), srt_out))
        }
        None => None,
    };
    warnings.dedup();

    let elapsed = t_all.elapsed().as_secs_f64();
    Ok(Report {
        cache: tl.cache.as_ref().map(cache::Session::snapshot),
        output: tl.output.clone(),
        width: tl.video.width,
        height: tl.video.height,
        fps: tl.video.fps.as_f64(),
        duration_s: total_us as f64 / 1e6,
        frames: n,
        backend: backend.to_string(),
        adapter,
        encoder,
        scenes: scene_reports(tl),
        audio: audio.map(|(b, s)| audio_report(tl, &b, s)),
        jump_cut,
        warnings,
        wrote: true,
        probed_frames: n,
        ms_per_frame: elapsed * 1000.0 / n as f64,
        estimated_render_s: elapsed,
        elapsed_ms: elapsed * 1000.0,
    })
}

/// Dry-run: xử lý âm thanh thật, nạp mọi tài nguyên, dựng thử khung đại diện (đầu, giữa từng cảnh,
/// giữa từng chuyển cảnh, cuối) rồi ước lượng thời gian. Không ghi file.
pub fn dry_run(tl: &Timeline, base: &Path, reg: &Registry) -> Result<Report, RecipeError> {
    dry_run_with(tl, base, reg, &RenderOptions::default())
}

/// Như `dry_run`, chọn backend dựng khung qua `opts`.
pub fn dry_run_with(tl: &Timeline, base: &Path, reg: &Registry, opts: &RenderOptions) -> Result<Report, RecipeError> {
    let t_all = Instant::now();
    let (audio, jump, animation) = build_audio(tl, base, reg)?;
    let mut r = backend::open_prepared(tl, base, opts, animation)?;
    let orig_visual_us = tl.visual_duration_us();
    let visual_us = jump.as_ref().map_or(orig_visual_us, |j| j.new_len(orig_visual_us));
    let total_us = visual_us.max(audio.as_ref().map_or(0, |(b, _)| b.duration().micros()));
    let n = frame_count(total_us, tl.video.fps);
    // Các điểm dựng thử nằm trên timeline GỐC (nguồn khung chưa bọc jump_cut), nên đổi tổng độ dài về thời gian gốc.
    // Không vượt quá hết phần hình: giọng dài hơn hình thì khung cuối được giữ, không có gì thêm để đo.
    let probe_total = jump.as_ref().map_or(total_us, |j| j.to_orig(total_us)).min(orig_visual_us);

    let slots = tl.slots();
    let mut probes: Vec<i64> = vec![0];
    for (i, s) in slots.iter().enumerate() {
        probes.push((s.start_us + s.end_us) / 2);
        if let Some(t) = tl.scenes[i].transition_in {
            probes.push(s.start_us + spec::secs_to_us(t.duration) / 2);
        }
    }
    probes.push(probe_total - 1);
    probes.sort_unstable();
    probes.dedup();

    // Mỗi điểm dựng 2 khung liền nhau: khung đầu "làm nóng" (nạp font, dựng lớp chữ, giải mã từ keyframe), chỉ
    // đo khung thứ hai - đúng chi phí của khung bình thường khi chạy thật.
    let dt_us = (1e6 / tl.video.fps.as_f64()) as i64;
    let mut timed = std::time::Duration::ZERO;
    // Cảnh báo lúc nạp lấy TRƯỚC vòng đo: nếu GPU mất giữa chừng và nguồn lùi sang CPU thì `warnings()` về sau
    // là của nguồn CPU mới, còn cảnh báo lúc nạp của nguồn GPU sẽ mất.
    let init_warnings = r.warnings().to_vec();
    for &us in &probes {
        let us = us.min(probe_total - 2 * dt_us).max(0);
        let idx = (us as f64 * tl.video.fps.as_f64() / 1e6) as u64;
        r.render_at(Time::from_micros(us), idx)?;
        let t0 = Instant::now();
        r.render_at(Time::from_micros(us + dt_us), idx + 1)?;
        timed += t0.elapsed();
    }
    let per = timed.as_secs_f64() * 1000.0 / probes.len() as f64;
    let mut warnings = base_warnings(tl, init_warnings);
    warnings.extend(r.drain_runtime_warnings()); // vd "GPU bị mất ... chuyển sang CPU"
    let jump_cut = jump.as_ref().map(|j| {
        warnings.extend(j.transition_warnings(tl));
        JumpCutReport::new(j, orig_visual_us, None)
    });
    Ok(Report {
        cache: tl.cache.as_ref().map(cache::Session::snapshot),
        output: tl.output.clone(),
        width: tl.video.width,
        height: tl.video.height,
        fps: tl.video.fps.as_f64(),
        duration_s: total_us as f64 / 1e6,
        frames: n,
        backend: r.backend_name().to_string(),
        adapter: r.adapter_name(),
        encoder: None,
        scenes: scene_reports(tl),
        audio: audio.map(|(b, s)| audio_report(tl, &b, s)),
        jump_cut,
        warnings,
        wrote: false,
        probed_frames: probes.len() as u64,
        ms_per_frame: per,
        // Dựng và mã hóa chạy song song: chi phí mỗi khung là việc chậm hơn trong hai việc.
        estimated_render_s: per.max(encode_ms_per_frame(tl, r.backend_name())) * n as f64 / 1000.0 * 1.15 + 1.0,
        elapsed_ms: t_all.elapsed().as_secs_f64() * 1000.0,
    })
}

/// Ước lượng ms/khung của phần mã hóa + ghi file theo số điểm ảnh và backend. Hệ số đo trên i5-14600KF + RTX 5060
/// (`nzm bench video --encode`, đầu-cuối trừ phần dựng): CPU ~3,8 ns/điểm ảnh (1080x1920: ~7,5 ms; 4K: ~32 ms),
/// mã hóa phần cứng từ VRAM ~0,8 ns/điểm ảnh (4K: ~6,6 ms). Máy khác có thể lệch; chỉ để dự báo.
fn encode_ms_per_frame(tl: &Timeline, backend: &str) -> f64 {
    let px = f64::from(tl.video.width) * f64::from(tl.video.height);
    let ns_per_px = if backend == "gpu" { 0.8 } else { 3.8 };
    (px * ns_per_px / 1e6).max(1.0)
}

#[derive(Clone, Debug, Serialize)]
pub struct PreviewReport {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cache: Option<CacheStats>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub warnings: Vec<Issue>,
    pub at_s: f64,
    pub width: u32,
    pub height: u32,
    pub out: String,
    pub elapsed_ms: f64,
}

/// Dựng đúng một khung tại `at_s` giây rồi lưu PNG.
pub fn preview(tl: &Timeline, base: &Path, at_s: f64, out: &Path) -> Result<PreviewReport, RecipeError> {
    preview_with(tl, base, at_s, out, &RenderOptions::default())
}

/// Như `preview`, chọn backend dựng khung qua `opts`.
pub fn preview_with(tl: &Timeline, base: &Path, at_s: f64, out: &Path, opts: &RenderOptions) -> Result<PreviewReport, RecipeError> {
    let t0 = Instant::now();
    let VoiceInput { jump, animation, .. } = read_voice(tl, base, false)?;
    let mut r = backend::open_prepared(tl, base, opts, animation)?;
    let warnings = r.warnings().to_vec();
    if let Some(j) = jump {
        r = Box::new(RetimedSource::new(r, j));
    }
    let idx = (at_s * tl.video.fps.as_f64()).round().max(0.0) as u64;
    let f = r.render_at(Time::from_secs_f64(at_s.max(0.0)), idx)?;
    if let Some(dir) = out.parent().filter(|d| !d.as_os_str().is_empty()) {
        std::fs::create_dir_all(dir).map_err(Error::from)?;
    }
    nz_image::save_png(&f, out)?;
    Ok(PreviewReport {
        cache: tl.cache.as_ref().map(cache::Session::snapshot),
        warnings,
        at_s,
        width: f.width(),
        height: f.height(),
        out: out.display().to_string(),
        elapsed_ms: t0.elapsed().as_secs_f64() * 1000.0,
    })
}

#[cfg(windows)]
fn open_writer(tl: &Timeline, out: &Path, gpu: Option<std::sync::Arc<nz_gpu_d3d11::GpuContext>>) -> Result<Box<dyn VideoWriter>, Error> {
    let opts = VideoOptions {
        width: tl.video.width,
        height: tl.video.height,
        fps: tl.video.fps,
        video_bitrate_kbps: tl.video.video_bitrate_kbps,
        audio_bitrate_kbps: tl.video.audio_bitrate_kbps,
    };
    // Có GPU (backend gpu / auto chọn gpu): mã hóa phần cứng trên cùng thiết bị để khung đi thẳng từ VRAM.
    Ok(match gpu {
        Some(ctx) => Box::new(hw::HwWriter::create(out, opts, tl.audio.is_some(), ctx)?),
        None => Box::new(nz_videoio_mf::MfVideoWriter::create(out, opts, tl.audio.is_some())?),
    })
}

#[cfg(not(windows))]
fn open_writer(_tl: &Timeline, _out: &Path, _gpu: Option<std::sync::Arc<nz_gpu_d3d11::GpuContext>>) -> Result<Box<dyn VideoWriter>, Error> {
    Err(Error::unsupported("ghi video chỉ có trên Windows (Media Foundation)"))
}

fn read_spec(path: &Path) -> Result<String, RecipeError> {
    Ok(std::fs::read_to_string(path).map_err(|e| Error::from(std::io::Error::new(e.kind(), format!("`{}`: {e}", path.display()))))?)
}

fn base_of(path: &Path) -> PathBuf {
    path.parent().filter(|p| !p.as_os_str().is_empty()).map(Path::to_path_buf).unwrap_or_else(|| PathBuf::from("."))
}

/// Đọc file timeline rồi chạy. `write = false` là dry-run.
pub fn run_file(path: impl AsRef<Path>, reg: &Registry, write: bool, progress: &mut dyn FnMut(u64, u64)) -> Result<Report, RecipeError> {
    run_file_with(path, reg, write, &RenderOptions::default(), progress)
}

/// Như `run_file`, chọn backend dựng khung qua `opts`.
pub fn run_file_with(
    path: impl AsRef<Path>,
    reg: &Registry,
    write: bool,
    opts: &RenderOptions,
    progress: &mut dyn FnMut(u64, u64),
) -> Result<Report, RecipeError> {
    run_file_cached(path, reg, write, opts, None, progress)
}

pub fn run_file_cached(
    path: impl AsRef<Path>,
    reg: &Registry,
    write: bool,
    opts: &RenderOptions,
    cache_dir: Option<&Path>,
    progress: &mut dyn FnMut(u64, u64),
) -> Result<Report, RecipeError> {
    let path = path.as_ref();
    let text = read_spec(path)?;
    let base = base_of(path);
    let (mut tl, _) = load_assets(&text, &base, reg).map_err(RecipeError::Invalid)?;
    tl.cache = cache_dir.map(cache::Session::new);
    if !write {
        return dry_run_with(&tl, &base, reg, opts);
    }
    let gpu = backend::resolve_gpu(&tl, opts)?; // báo lỗi backend (vd không có GPU) trước khi tạo thư mục/file đầu ra
    let out = match &tl.output {
        Some(o) => render::resolve(&base, o),
        None => return Err(RecipeError::Invalid(vec![Issue::error("output", "thiếu `output` (.mp4) để ghi file; hoặc chạy dry-run")])),
    };
    if let Some(dir) = out.parent() {
        std::fs::create_dir_all(dir).map_err(Error::from)?;
    }
    // Báo lỗi backend (vd `--backend gpu` khi chưa có GPU) TRƯỚC khi tạo file đầu ra.
    let t_all = Instant::now();
    let audio = build_audio(&tl, &base, reg)?;
    let writer = open_writer(&tl, &out, gpu)?;
    let res = render_prepared(&tl, &base, writer, &|animation| backend::open_prepared(&tl, &base, opts, animation), progress, audio, t_all);
    if res.is_err() {
        // Lỗi giữa chừng (file giọng/ảnh hỏng, dựng hỏng khung đầu...): writer đã bị drop, bỏ file .mp4 rỗng/dở dang.
        let _ = std::fs::remove_file(&out);
    }
    res
}

/// Đọc file timeline và xuất một khung PNG.
pub fn preview_file(path: impl AsRef<Path>, reg: &Registry, at_s: f64, out: &Path) -> Result<PreviewReport, RecipeError> {
    preview_file_with(path, reg, at_s, out, &RenderOptions::default())
}

/// Như `preview_file`, chọn backend dựng khung qua `opts`.
pub fn preview_file_with(path: impl AsRef<Path>, reg: &Registry, at_s: f64, out: &Path, opts: &RenderOptions) -> Result<PreviewReport, RecipeError> {
    preview_file_debug(path, reg, at_s, out, opts, false)
}

pub fn preview_file_debug(path: impl AsRef<Path>, reg: &Registry, at_s: f64, out: &Path, opts: &RenderOptions, debug: bool) -> Result<PreviewReport, RecipeError> {
    preview_file_cached(path, reg, at_s, out, opts, debug, None)
}

pub fn preview_file_cached(path: impl AsRef<Path>, reg: &Registry, at_s: f64, out: &Path, opts: &RenderOptions, debug: bool, cache_dir: Option<&Path>) -> Result<PreviewReport, RecipeError> {
    let path = path.as_ref();
    let text = read_spec(path)?;
    let base = base_of(path);
    let (mut tl, _) = load_assets(&text, &base, reg).map_err(RecipeError::Invalid)?;
    tl.cache = cache_dir.map(cache::Session::new);
    tl.debug_rig = debug;
    preview_with(&tl, &base, at_s, out, opts)
}

/// Kiểm lỗi một file timeline (không dựng gì).
pub fn check_file(path: impl AsRef<Path>, reg: &Registry) -> Result<(Timeline, Vec<Issue>), Vec<Issue>> {
    let path = path.as_ref();
    let text = std::fs::read_to_string(path).map_err(|e| vec![Issue::error("$", format!("không đọc được `{}`: {e}", path.display()))])?;
    load(&text, &base_of(path), reg)
}

#[cfg(test)]
mod tests;
