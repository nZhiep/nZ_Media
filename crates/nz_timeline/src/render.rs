//! Dựng từng khung của timeline (streaming): mỗi khung chỉ giữ vài khung hình trong RAM.
//! Cảnh ảnh: ảnh đã khớp khung + hiệu ứng tĩnh được tính MỘT lần; chỉ hiệu ứng động chạy mỗi khung.
//! Cảnh video: đọc tuần tự, giữ khung gần nhất ≤ thời điểm cần (khác fps vẫn đúng giờ).

use crate::spec::*;
use nz_core::{Ctx, Error, Filter, Frame, FrameTransform, Result, Rgba, Time, VideoReader};
use nz_effects::transitions::{
    CrossFade, FadeToColor, GlitchTransition, SlideDirection, SlideTransition, Transition, ZoomDirection, ZoomTransition,
};
use nz_effects::{CameraShake, Easing, KenBurns};
use nz_image::{BackgroundMode, ColorAdjust, CropFocus, CropRatio, FitCanvas, GaussianBlur, ResizeLanczos, Vignette};
use nz_recipe::{Issue, RecipeError};
use nz_text::{parse_srt_with_warnings, srt_to_layers, TextOverlay};
use std::path::{Path, PathBuf};

/// Nguồn video có thể nhảy tới một thời điểm (seek về keyframe gần nhất phía trước).
pub trait ClipReader: VideoReader {
    fn seek(&mut self, t: Time) -> Result<()>;
}

#[cfg(windows)]
impl ClipReader for nz_videoio_mf::MfVideoReader {
    fn seek(&mut self, t: Time) -> Result<()> {
        nz_videoio_mf::MfVideoReader::seek(self, t)
    }
}

#[cfg(windows)]
pub fn open_clip(path: &Path) -> Result<Box<dyn ClipReader>> {
    Ok(Box::new(nz_videoio_mf::MfVideoReader::open_video_only_with_gpu(
        path,
        None,
        nz_videoio_mf::HardwareMode::Off,
        true,
    )?))
}

#[cfg(not(windows))]
pub fn open_clip(_path: &Path) -> Result<Box<dyn ClipReader>> {
    Err(Error::unsupported("đọc video chỉ có trên Windows (Media Foundation)"))
}

pub(crate) fn resolve(base: &Path, p: &str) -> PathBuf {
    let path = Path::new(p);
    if path.is_absolute() {
        path.to_path_buf()
    } else {
        base.join(path)
    }
}

fn with_path(path: &Path, e: Error) -> Error {
    match e {
        Error::Io(io) => Error::Io(std::io::Error::new(io.kind(), format!("`{}`: {io}", path.display()))),
        Error::Decode(s) => Error::Decode(format!("`{}`: {s}", path.display())),
        Error::Unsupported(s) => Error::Unsupported(format!("`{}`: {s}", path.display())),
        other => other,
    }
}

/// Đưa khung nguồn về đúng kích thước canvas.
struct Fitter {
    w: u32,
    h: u32,
    fit: Fit,
    bg: Background,
}

impl Fitter {
    fn fit(&self, f: &Frame, ctx: &Ctx) -> Result<Frame> {
        if f.width() == self.w && f.height() == self.h {
            return Ok(f.clone());
        }
        match self.fit {
            Fit::Cover => {
                let cropped = CropRatio::new(self.w, self.h, CropFocus::Center)?.apply(f, ctx)?;
                if cropped.width() == self.w && cropped.height() == self.h {
                    Ok(cropped)
                } else {
                    ResizeLanczos::new(self.w, self.h)?.resize(&cropped)
                }
            }
            Fit::Contain => {
                let bg = match self.bg {
                    Background::Blur => BackgroundMode::BlurredBackdrop { blur_radius: 24.0, dim: 0.35 },
                    Background::Solid(c) => BackgroundMode::Solid(c),
                };
                FitCanvas::new(self.w, self.h, bg)?.apply(f, ctx)
            }
        }
    }
}

struct VideoState {
    reader: Box<dyn ClipReader>,
    from: Time,
    cur: Option<Frame>,
    next: Option<Frame>,
    primed: bool,
    eof: bool,
}

impl VideoState {
    /// Khung của clip tại thời điểm `local` (tính từ đầu cảnh).
    fn frame_at(&mut self, local: Time) -> Result<&Frame> {
        let target = self.from + local;
        let behind = self.cur.as_ref().is_some_and(|c| target < c.pts);
        let far = self.cur.as_ref().is_some_and(|c| target.micros() - c.pts.micros() > 2_000_000);
        if !self.primed || behind || far {
            self.reader.seek(target)?;
            self.primed = true;
            self.cur = None;
            self.next = None;
            self.eof = false;
        }
        loop {
            if self.next.is_none() && !self.eof {
                self.next = self.reader.read_frame()?;
                self.eof = self.next.is_none();
            }
            match &self.next {
                Some(n) if self.cur.is_none() || n.pts <= target => self.cur = self.next.take(),
                _ => break,
            }
        }
        self.cur.as_ref().ok_or_else(|| Error::Decode("clip video không có khung hình nào".into()))
    }
}

enum Kind {
    Image(Frame),
    Video(Box<VideoState>),
}

struct SceneSource {
    kind: Kind,
    group_filters: Filters,
    stat: Vec<Box<dyn Filter>>,
    dynamic: Vec<Box<dyn Filter>>,
    fitter: Fitter,
}

type Filters = Vec<Box<dyn Filter>>;

fn build_effects(effects: &[Effect], scene_secs: f64) -> Result<(Filters, Filters)> {
    let (mut stat, mut dynamic): (Filters, Filters) = (Vec::new(), Vec::new());
    for e in effects {
        let f: Box<dyn Filter> = match *e {
            Effect::Color { preset: Some(p), .. } => Box::new(p),
            Effect::Color { preset: None, brightness, contrast, saturation, gamma, temperature } => {
                Box::new(ColorAdjust { brightness, contrast, saturation, gamma, temperature })
            }
            Effect::Vignette { strength, softness } => Box::new(Vignette::new(strength, softness)?),
            Effect::Blur { radius } => Box::new(GaussianBlur::new(radius)?),
            Effect::KenBurns { start_scale, end_scale, from, to, start, duration } => {
                let dur = duration.unwrap_or((scene_secs - start).max(0.05));
                let kb = KenBurns {
                    start_scale,
                    end_scale,
                    start_center: from,
                    end_center: to,
                    start: Time::from_secs_f64(start),
                    duration: Time::from_secs_f64(dur),
                    easing: Easing::EaseInOut,
                };
                kb.validate()?;
                Box::new(kb)
            }
            Effect::CameraShake { amplitude_px, start, duration } => {
                Box::new(CameraShake::impact(Time::from_secs_f64(start), Time::from_secs_f64(duration), amplitude_px)?)
            }
            Effect::FadeIn { duration, color } => Box::new(FadeToColor::fade_in(Time::ZERO, Time::from_secs_f64(duration), color)?),
            Effect::FadeOut { duration, color } => {
                let start = (scene_secs - duration).max(0.0);
                Box::new(FadeToColor::fade_out(Time::from_secs_f64(start), Time::from_secs_f64(duration), color)?)
            }
        };
        if e.is_static() {
            stat.push(f);
        } else {
            dynamic.push(f);
        }
    }
    Ok((stat, dynamic))
}

fn make_transition(kind: TransitionKind) -> Result<Box<dyn Transition>> {
    Ok(match kind {
        TransitionKind::Fade => Box::new(CrossFade::default()),
        TransitionKind::SlideLeft => Box::new(SlideTransition::new(SlideDirection::Left)),
        TransitionKind::SlideRight => Box::new(SlideTransition::new(SlideDirection::Right)),
        TransitionKind::SlideUp => Box::new(SlideTransition::new(SlideDirection::Up)),
        TransitionKind::SlideDown => Box::new(SlideTransition::new(SlideDirection::Down)),
        TransitionKind::ZoomIn => Box::new(ZoomTransition::new(ZoomDirection::In, 1.8)?),
        TransitionKind::ZoomOut => Box::new(ZoomTransition::new(ZoomDirection::Out, 1.8)?),
        TransitionKind::Glitch => Box::new(GlitchTransition::new(0.8, 16, 7)?),
    })
}

pub(crate) struct EraseSlot {
    pub start_us: i64,
    pub end_us: i64,
    pub x: i32,
    pub y: i32,
    pub expected_w: Option<u32>,
    pub expected_h: Option<u32>,
    pub mask_path: PathBuf,
    pub clean_path: Option<PathBuf>,
    pub thr_lo: f32,
    pub thr_hi: f32,
    cpu_cache: Option<(Frame, Option<Frame>)>,
}

impl EraseSlot {
    fn decode_pair(
        mask_path: &Path,
        clean_path: Option<&Path>,
        expected_w: Option<u32>,
        expected_h: Option<u32>,
    ) -> Result<(Frame, Option<Frame>)> {
        let mask = nz_image::load_image(mask_path).map_err(|e| with_path(mask_path, e))?;
        if let Some(ew) = expected_w {
            if mask.width() != ew {
                return Err(Error::Decode(format!(
                    "`{}`: bề rộng mặt nạ {} khác `w` ({ew})",
                    mask_path.display(),
                    mask.width()
                )));
            }
        }
        if let Some(eh) = expected_h {
            if mask.height() != eh {
                return Err(Error::Decode(format!(
                    "`{}`: chiều cao mặt nạ {} khác `h` ({eh})",
                    mask_path.display(),
                    mask.height()
                )));
            }
        }
        let clean = match clean_path {
            Some(cp) => {
                let cf = nz_image::load_image(cp).map_err(|e| with_path(cp, e))?;
                if cf.width() != mask.width() || cf.height() != mask.height() {
                    return Err(Error::Decode(format!(
                        "`{}`: kích thước nền sạch {}x{} không khớp mặt nạ {}x{}",
                        cp.display(),
                        cf.width(),
                        cf.height(),
                        mask.width(),
                        mask.height()
                    )));
                }
                Some(cf)
            }
            None => None,
        };
        Ok((mask, clean))
    }

    pub(crate) fn load_frames(&mut self) -> Result<&(Frame, Option<Frame>)> {
        if self.cpu_cache.is_none() {
            let pair = Self::decode_pair(
                &self.mask_path,
                self.clean_path.as_deref(),
                self.expected_w,
                self.expected_h,
            )?;
            self.cpu_cache = Some(pair);
        }
        Ok(self.cpu_cache.as_ref().expect("vừa nạp"))
    }

    pub(crate) fn evict_cpu(&mut self) {
        self.cpu_cache = None;
    }
}

type ErasePairResult = Result<(Frame, Option<Frame>)>;

/// Luồng nền giải mã trước các cặp `(mask, clean_plate)` PNG kế tiếp để luồng dựng GPU không khựng khi chuyển câu.
pub(crate) struct ErasePrefetcher {
    rx: std::sync::mpsc::Receiver<(usize, ErasePairResult)>,
    ready: std::collections::HashMap<usize, ErasePairResult>,
    _worker: Option<std::thread::JoinHandle<()>>,
}

impl ErasePrefetcher {
    pub(crate) fn start(slots: &[EraseSlot]) -> Self {
        let mut jobs: Vec<_> = slots
            .iter()
            .enumerate()
            .map(|(idx, s)| {
                (
                    s.start_us,
                    idx,
                    s.mask_path.clone(),
                    s.clean_path.clone(),
                    s.expected_w,
                    s.expected_h,
                )
            })
            .collect();
        jobs.sort_by_key(|(start_us, idx, ..)| (*start_us, *idx));
        let (tx, rx) = std::sync::mpsc::sync_channel(4);
        let handle = std::thread::spawn(move || {
            for (_, idx, mask_path, clean_path, ew, eh) in jobs {
                let res = EraseSlot::decode_pair(&mask_path, clean_path.as_deref(), ew, eh);
                if tx.send((idx, res)).is_err() {
                    break;
                }
            }
        });
        Self {
            rx,
            ready: std::collections::HashMap::new(),
            _worker: Some(handle),
        }
    }

    pub(crate) fn take(&mut self, idx: usize) -> Option<Result<(Frame, Option<Frame>)>> {
        if let Some(v) = self.ready.remove(&idx) {
            return Some(v);
        }
        while let Ok((got_idx, res)) = self.rx.try_recv() {
            if got_idx == idx {
                return Some(res);
            }
            self.ready.insert(got_idx, res);
        }
        None
    }
}

/// Lớp ảnh phủ (logo/icon) đi theo một đường: nạp ảnh một lần, co về cỡ yêu cầu theo từng khung (nhớ cỡ vừa dùng).
pub(crate) struct OverlaySlot {
    pub start_us: i64,
    pub end_us: i64,
    /// Mốc đường đi: `(t_us, x, y, w, h)`, tăng dần theo `t_us`.
    keys: Vec<(i64, f64, f64, f64, f64)>,
    opacity: f32,
    path: PathBuf,
    /// Ảnh gốc đã nhân sẵn alpha (premultiplied) để co ảnh không bị viền đen ở mép trong suốt.
    src: Option<Frame>,
    cache: Option<((u32, u32), Frame)>,
    /// Tăng mỗi lần co lại ảnh (backend GPU biết khi nào phải tải lại lên VRAM).
    pub(crate) version: u64,
}

impl OverlaySlot {
    fn new(ov: &Overlay, base: &Path) -> Self {
        OverlaySlot {
            start_us: secs_to_us(ov.start),
            end_us: secs_to_us(ov.end),
            keys: ov.keys.iter().map(|k| (secs_to_us(k.t), k.x, k.y, k.w, k.h)).collect(),
            opacity: ov.opacity,
            path: resolve(base, &ov.image),
            src: None,
            cache: None,
            version: 0,
        }
    }

    /// Hình chữ nhật `(x, y, w, h)` (điểm ảnh) tại thời điểm `tu` (µs): nội suy tuyến tính giữa hai mốc kề nhau.
    pub(crate) fn rect_at(&self, tu: i64) -> (i32, i32, u32, u32) {
        let k = &self.keys;
        let (x, y, w, h) = if tu <= k[0].0 {
            (k[0].1, k[0].2, k[0].3, k[0].4)
        } else if tu >= k[k.len() - 1].0 {
            let l = &k[k.len() - 1];
            (l.1, l.2, l.3, l.4)
        } else {
            let i = k.partition_point(|m| m.0 <= tu) - 1;
            let (a, b) = (&k[i], &k[i + 1]);
            let f = (tu - a.0) as f64 / (b.0 - a.0).max(1) as f64;
            (a.1 + (b.1 - a.1) * f, a.2 + (b.2 - a.2) * f, a.3 + (b.3 - a.3) * f, a.4 + (b.4 - a.4) * f)
        };
        (x.round() as i32, y.round() as i32, w.round().max(2.0) as u32, h.round().max(2.0) as u32)
    }

    /// Ảnh đã co về `w x h` (straight alpha, đã nhân độ mờ); dùng lại nếu cỡ không đổi.
    pub(crate) fn scaled(&mut self, w: u32, h: u32) -> Result<&Frame> {
        if self.cache.as_ref().map(|(sz, _)| *sz) != Some((w, h)) {
            if self.src.is_none() {
                let img = nz_image::load_image(&self.path).map_err(|e| with_path(&self.path, e))?;
                self.src = Some(premultiply(&img)?);
            }
            let small = ResizeLanczos::new(w, h)?.resize(self.src.as_ref().expect("vừa nạp"))?;
            self.cache = Some(((w, h), unpremultiply(&small, self.opacity)?));
            self.version += 1;
        }
        Ok(&self.cache.as_ref().expect("vừa co").1)
    }
}

pub(crate) fn premultiply(f: &Frame) -> Result<Frame> {
    let mut out = f.clone();
    for px in out.data_mut().as_chunks_mut::<4>().0 {
        let a = px[3] as u32;
        for c in &mut px[..3] {
            *c = ((*c as u32 * a + 127) / 255) as u8;
        }
    }
    Ok(out)
}

/// Trả về straight alpha và nhân alpha với `opacity`.
pub(crate) fn unpremultiply(f: &Frame, opacity: f32) -> Result<Frame> {
    let mut out = f.clone();
    for px in out.data_mut().as_chunks_mut::<4>().0 {
        let a = px[3] as u32;
        for c in &mut px[..3] {
            if let Some(v) = (*c as u32 * 255 + a / 2).checked_div(a) {
                *c = v.min(255) as u8;
            }
        }
        px[3] = (a as f32 * opacity).round().clamp(0.0, 255.0) as u8;
    }
    Ok(out)
}

pub struct Renderer {
    pub width: u32,
    pub height: u32,
    pub fps: nz_core::Rational,
    pub(crate) slots: Vec<Slot>,
    pub(crate) durations_us: Vec<i64>,
    sources: Vec<SceneSource>,
    transitions: Vec<Option<(Box<dyn Transition>, i64)>>,
    pub(crate) erases: Vec<EraseSlot>,
    pub(crate) actors: crate::actors::Cast,
    actor_cache: crate::actors::PoseCache<Frame>,
    pub(crate) logos: Vec<OverlaySlot>,
    pub(crate) overlay: Option<CaptionCache>,
    pub warnings: Vec<Issue>,
}

impl Renderer {
    /// Nạp mọi tài nguyên (ảnh, clip, phụ đề) và biên dịch hiệu ứng. Lỗi đều nêu rõ file/cảnh nào.
    pub fn new(tl: &Timeline, base: &Path) -> std::result::Result<Self, RecipeError> {
        Self::with_animation(tl, base, crate::raw_animation(tl, base)?)
    }

    pub(crate) fn with_animation(tl: &Timeline, base: &Path, animation: std::sync::Arc<crate::PreparedAnimation>) -> std::result::Result<Self, RecipeError> {
        let (w, h) = (tl.video.width, tl.video.height);
        let mut sources = Vec::with_capacity(tl.scenes.len());
        let mut transitions = Vec::with_capacity(tl.scenes.len());
        let mut warnings = animation.warnings.clone();
        for (i, s) in tl.scenes.iter().enumerate() {
            let ctx_err = |e: Error| RecipeError::Exec(Error::Other(format!("scenes[{i}]: {e}")));
            let fitter = Fitter { w, h, fit: s.fit, bg: tl.video.background.clone() };
            let (mut stat, dynamic) = build_effects(&s.effects, s.duration).map_err(ctx_err)?;
            // Static filters can be baked into a background only if no actor shares its scene.
            let grouped = tl.animation.as_ref().is_some_and(|anim| anim.actors.iter().any(|a| a.scene == Some(i)));
            let group_filters = if grouped { std::mem::take(&mut stat) } else { Vec::new() };
            let ctx0 = Ctx { time: Time::ZERO, frame_index: 0, fps: tl.video.fps };
            let kind = match &s.media {
                Media::Image(p) => {
                    let path = resolve(base, p);
                    let img = nz_image::load_image(&path).map_err(|e| ctx_err(with_path(&path, e)))?;
                    let mut f = fitter.fit(&img, &ctx0).map_err(ctx_err)?;
                    for fl in &stat {
                        fl.apply(&mut f, &ctx0).map_err(ctx_err)?;
                    }
                    Kind::Image(f)
                }
                Media::Video { path, from } => {
                    let path = resolve(base, path);
                    let reader = open_clip(&path).map_err(|e| ctx_err(with_path(&path, e)))?;
                    let avail = reader.info().duration.as_secs_f64();
                    if avail > 0.0 && from + s.duration > avail + 0.05 {
                        warnings.push(Issue::warning(
                            format!("scenes[{i}]"),
                            format!("clip chỉ dài {avail:.2}s nhưng cảnh cần đến {:.2}s: khung cuối sẽ được giữ lại", from + s.duration),
                        ));
                    }
                    Kind::Video(Box::new(VideoState { reader, from: Time::from_secs_f64(*from), cur: None, next: None, primed: false, eof: false }))
                }
            };
            sources.push(SceneSource { kind, stat, group_filters, dynamic, fitter });
            transitions.push(match s.transition_in {
                Some(t) => Some((make_transition(t.kind).map_err(ctx_err)?, secs_to_us(t.duration))),
                None => None,
            });
        }

        let erases: Vec<EraseSlot> = tl
            .erase_regions
            .iter()
            .map(|er| EraseSlot {
                start_us: secs_to_us(er.start),
                end_us: secs_to_us(er.end),
                x: er.x,
                y: er.y,
                expected_w: er.w,
                expected_h: er.h,
                mask_path: resolve(base, &er.mask),
                clean_path: er.clean_plate.as_deref().map(|p| resolve(base, p)),
                thr_lo: er.thr_lo,
                thr_hi: er.thr_hi,
                cpu_cache: None,
            })
            .collect();

        let logos: Vec<OverlaySlot> = tl.overlays.iter().map(|ov| OverlaySlot::new(ov, base)).collect();

        let overlay = match &tl.captions {
            Some(c) => Some(CaptionCache::new(build_captions(c, base, &mut warnings)?, w, h)),
            None => None,
        };
        let slots = tl.slots();
        let durations_us = tl.scenes.iter().map(|s| secs_to_us(s.duration)).collect();
        Ok(Renderer { actor_cache: Default::default(), actors: crate::actors::Cast::new(tl, base, animation)?, width: w, height: h, fps: tl.video.fps, slots, durations_us, sources, transitions, erases, logos, overlay, warnings })
    }

    /// Thời lượng (µs) chuyển cảnh vào cảnh `i`, nếu có.
    pub(crate) fn transition_duration_us(&self, i: usize) -> Option<i64> {
        self.transitions[i].as_ref().map(|(_, d)| *d)
    }

    /// Khung nền của cảnh ảnh (đã khớp khung + hiệu ứng tĩnh), `None` nếu là cảnh clip.
    pub(crate) fn image_base(&self, i: usize) -> Option<&Frame> {
        match &self.sources[i].kind {
            Kind::Image(f) => Some(f),
            Kind::Video(_) => None,
        }
    }

    /// Khung clip tại `local_us` sau khi khớp khung + hiệu ứng tĩnh, CHƯA chạy hiệu ứng động.
    pub(crate) fn video_base(&mut self, i: usize, local_us: i64, index: u64) -> Result<Frame> {
        let ctx = Ctx { time: Time::from_micros(local_us), frame_index: index, fps: self.fps };
        let src = &mut self.sources[i];
        let Kind::Video(v) = &mut src.kind else {
            return Err(Error::Other(format!("scenes[{i}] không phải clip video")));
        };
        let raw = v.frame_at(ctx.time)?;
        let mut f = src.fitter.fit(raw, &ctx)?;
        for fl in &src.stat {
            fl.apply(&mut f, &ctx)?;
        }
        Ok(f)
    }

    pub(crate) fn has_group_filters(&self, i: usize) -> bool {
        !self.sources[i].group_filters.is_empty()
    }

    pub(crate) fn group_base(&mut self, i: usize, local_us: i64, index: u64) -> Result<Frame> {
        let ctx = Ctx { time: Time::from_micros(local_us), frame_index: index, fps: self.fps };
        let mut f = match self.image_base(i) {
            Some(base) => base.clone(),
            None => self.video_base(i, local_us, index)?,
        };
        if self.actors.has_scene(i) {
            let global = Ctx { time: Time::from_micros(self.slots[i].start_us + local_us), frame_index: index, fps: self.fps };
            self.actors.draw(&mut self.actor_cache, &mut f, &global, Some(i))?;
            for fl in &self.sources[i].group_filters {
                fl.apply(&mut f, &ctx)?;
            }
        }
        Ok(f)
    }

    fn render_scene(&mut self, i: usize, local_us: i64, index: u64) -> Result<Frame> {
        let ctx = Ctx { time: Time::from_micros(local_us), frame_index: index, fps: self.fps };
        let mut f = self.group_base(i, local_us, index)?;
        for fl in &self.sources[i].dynamic {
            fl.apply(&mut f, &ctx)?;
        }
        Ok(f)
    }

    /// Khung hoàn chỉnh (hình + chuyển cảnh + chữ) tại thời điểm `t` trên timeline.
    /// `t` vượt cuối cảnh cuối thì giữ nguyên khung cuối.
    pub fn render_at(&mut self, t: Time, index: u64) -> Result<Frame> {
        let tu = t.micros();
        let active: Vec<usize> = (0..self.slots.len()).filter(|&i| tu >= self.slots[i].start_us && tu < self.slots[i].end_us).collect();
        let mut frame = match active.as_slice() {
            [] => {
                let i = self.slots.len() - 1;
                let dur = self.durations_us[i];
                self.render_scene(i, dur, index)?
            }
            [i] => {
                let i = *i;
                self.render_scene(i, tu - self.slots[i].start_us, index)?
            }
            [a, b, ..] => {
                let (a, b) = (*a, *b);
                let fa = self.render_scene(a, tu - self.slots[a].start_us, index)?;
                let fb = self.render_scene(b, tu - self.slots[b].start_us, index)?;
                let (tr, dur) = self.transitions[b].as_ref().ok_or_else(|| Error::Other(format!("scenes[{b}] chồng lên cảnh trước nhưng không có transition_in")))?;
                let p = ((tu - self.slots[b].start_us) as f64 / (*dur).max(1) as f64).clamp(0.0, 1.0) as f32;
                tr.blend(&fa, &fb, p)?
            }
        };
        for er in &mut self.erases {
            if tu >= er.end_us {
                er.evict_cpu();
                continue;
            }
            if tu >= er.start_us && tu < er.end_us {
                let (x, y, thr_lo, thr_hi) = (er.x, er.y, er.thr_lo, er.thr_hi);
                let (mask, clean) = er.load_frames()?;
                erase_roi_cpu(&mut frame, mask, clean.as_ref(), x, y, thr_lo, thr_hi);
            }
        }
        // Logo/icon che vật chuyển động: dán SAU khi xóa chữ, TRƯỚC phụ đề (phụ đề luôn nằm trên cùng).
        self.actors.draw(&mut self.actor_cache, &mut frame, &Ctx { time: t, frame_index: index, fps: self.fps }, None)?;
        for lg in &mut self.logos {
            if tu >= lg.start_us && tu < lg.end_us {
                let (x, y, w, h) = lg.rect_at(tu);
                nz_image::alpha_composite_over(&mut frame, lg.scaled(w, h)?, x, y);
            }
        }
        if let Some(ov) = &mut self.overlay {
            ov.apply(&mut frame, &Ctx { time: t, frame_index: index, fps: self.fps })?;
        }
        frame.pts = t;
        Ok(frame)
    }
}

/// Xóa chữ 2 tầng trên CPU (khớp công thức với kernel HLSL `nz_gpu_d3d11::erase_roi`):
/// đo `MAD` nền (`mask.r < 16/255`) để trộn mượt `clean_plate` với tháp `Push-Pull` chuẩn hóa.
pub(crate) fn erase_roi_cpu(
    dst: &mut Frame,
    mask: &Frame,
    clean: Option<&Frame>,
    x: i32,
    y: i32,
    thr_lo: f32,
    thr_hi: f32,
) {
    let dw = dst.width() as i32;
    let dh = dst.height() as i32;
    let mw = mask.width() as i32;
    let mh = mask.height() as i32;

    let x0 = x.max(0);
    let y0 = y.max(0);
    let x1 = (x + mw).min(dw);
    let y1 = (y + mh).min(dh);
    if x0 >= x1 || y0 >= y1 {
        return;
    }

    let dx0 = x0 as usize;
    let dy0 = y0 as usize;
    let sx0 = (x0 - x) as usize;
    let sy0 = (y0 - y) as usize;
    let sw = (x1 - x0) as usize;
    let sh = (y1 - y0) as usize;

    let dstride = dst.stride();
    let mstride = mask.stride();
    let ddata = dst.data();
    let mdata = mask.data();

    // 1. Đo MAD nền để tính w_clean
    let w_clean = match clean {
        None => 0.0f32,
        Some(_) if thr_lo >= 1.0 => 1.0f32,
        Some(cf) => {
            let cstride = cf.stride();
            let cdata = cf.data();
            let mut sum_diff = 0.0f64;
            let mut cnt = 0usize;
            for py in 0..sh {
                let drow = &ddata[(dy0 + py) * dstride..];
                let mrow = &mdata[(sy0 + py) * mstride..];
                let crow = &cdata[(sy0 + py) * cstride..];
                for px in 0..sw {
                    let m = mrow[(sx0 + px) * 4];
                    if m < 16 {
                        let di = (dx0 + px) * 4;
                        let ci = (sx0 + px) * 4;
                        sum_diff += (drow[di] as f64 - crow[ci] as f64).abs()
                            + (drow[di + 1] as f64 - crow[ci + 1] as f64).abs()
                            + (drow[di + 2] as f64 - crow[ci + 2] as f64).abs();
                        cnt += 1;
                    }
                }
            }
            if cnt >= 24 {
                let mad = (sum_diff / (3.0 * 255.0 * cnt as f64)) as f32;
                let denom = (thr_hi - thr_lo).max(1e-5);
                ((thr_hi - mad) / denom).clamp(0.0, 1.0)
            } else {
                0.0
            }
        }
    };

    // 2. Tháp Push-Pull (bỏ qua nếu ép dùng 100% clean_plate)
    let force_clean = clean.is_some() && w_clean >= 0.9999;
    let pull0: Vec<[f32; 4]> = if force_clean {
        Vec::new()
    } else {
        let mut pyr: Vec<(usize, usize, Vec<[f32; 4]>)> = Vec::new();
        let mut lvl0 = vec![[0.0f32; 4]; sw * sh];
        for py in 0..sh {
            let drow = &ddata[(dy0 + py) * dstride..];
            let mrow = &mdata[(sy0 + py) * mstride..];
            for px in 0..sw {
                let m = mrow[(sx0 + px) * 4];
                if m < 32 {
                    let di = (dx0 + px) * 4;
                    lvl0[py * sw + px] = [
                        drow[di] as f32 / 255.0,
                        drow[di + 1] as f32 / 255.0,
                        drow[di + 2] as f32 / 255.0,
                        1.0,
                    ];
                }
            }
        }
        pyr.push((sw, sh, lvl0));
        for _ in 0..12 {
            let (pw, ph, ref prev) = *pyr.last().unwrap();
            if pw <= 1 && ph <= 1 {
                break;
            }
            let nw = pw.div_ceil(2).max(1);
            let nh = ph.div_ceil(2).max(1);
            let mut next = vec![[0.0f32; 4]; nw * nh];
            for ny in 0..nh {
                let y_a = (ny * 2).min(ph - 1);
                let y_b = (ny * 2 + 1).min(ph - 1);
                for nx in 0..nw {
                    let x_a = (nx * 2).min(pw - 1);
                    let x_b = (nx * 2 + 1).min(pw - 1);
                    let s00 = prev[y_a * pw + x_a];
                    let s10 = prev[y_a * pw + x_b];
                    let s01 = prev[y_b * pw + x_a];
                    let s11 = prev[y_b * pw + x_b];
                    let w_sum = s00[3] + s10[3] + s01[3] + s11[3];
                    if w_sum > 1e-5 {
                        let inv = 1.0 / w_sum;
                        next[ny * nw + nx] = [
                            (s00[0] * s00[3] + s10[0] * s10[3] + s01[0] * s01[3] + s11[0] * s11[3]) * inv,
                            (s00[1] * s00[3] + s10[1] * s10[3] + s01[1] * s01[3] + s11[1] * s11[3]) * inv,
                            (s00[2] * s00[3] + s10[2] * s10[3] + s01[2] * s01[3] + s11[2] * s11[3]) * inv,
                            (0.25 * w_sum).clamp(1.0 / 255.0, 1.0),
                        ];
                    }
                }
            }
            pyr.push((nw, nh, next));
        }

        let (mut cw, mut ch, mut cur) = pyr.pop().unwrap();
        while let Some((fw, fh, fine)) = pyr.pop() {
            let mut out = vec![[0.0f32; 4]; fw * fh];
            for fy in 0..fh {
                let gy = ((fy as f32 + 0.5) * ch as f32 / fh as f32) - 0.5;
                let iy = gy.floor() as i32;
                let ty = gy - iy as f32;
                let cy0 = iy.clamp(0, ch as i32 - 1) as usize;
                let cy1 = (iy + 1).clamp(0, ch as i32 - 1) as usize;
                for fx in 0..fw {
                    let fpix = fine[fy * fw + fx];
                    if fpix[3] >= 0.999 {
                        out[fy * fw + fx] = [fpix[0], fpix[1], fpix[2], 1.0];
                        continue;
                    }
                    let gx = ((fx as f32 + 0.5) * cw as f32 / fw as f32) - 0.5;
                    let ix = gx.floor() as i32;
                    let tx = gx - ix as f32;
                    let cx0 = ix.clamp(0, cw as i32 - 1) as usize;
                    let cx1 = (ix + 1).clamp(0, cw as i32 - 1) as usize;

                    let q00 = cur[cy0 * cw + cx0];
                    let q10 = cur[cy0 * cw + cx1];
                    let q01 = cur[cy1 * cw + cx0];
                    let q11 = cur[cy1 * cw + cx1];

                    let b00 = (1.0 - tx) * (1.0 - ty) * q00[3];
                    let b10 = tx * (1.0 - ty) * q10[3];
                    let b01 = (1.0 - tx) * ty * q01[3];
                    let b11 = tx * ty * q11[3];
                    let wsum = b00 + b10 + b01 + b11;
                    let up = if wsum > 1e-5 {
                        let inv = 1.0 / wsum;
                        [
                            (q00[0] * b00 + q10[0] * b10 + q01[0] * b01 + q11[0] * b11) * inv,
                            (q00[1] * b00 + q10[1] * b10 + q01[1] * b01 + q11[1] * b11) * inv,
                            (q00[2] * b00 + q10[2] * b10 + q01[2] * b01 + q11[2] * b11) * inv,
                        ]
                    } else {
                        [fpix[0], fpix[1], fpix[2]]
                    };
                    let wk = (fpix[3] * 2.0).clamp(0.0, 1.0);
                    let oa = if wsum > 1e-5 || fpix[3] > 1e-5 {
                        fpix[3].max(wsum).clamp(1.0 / 255.0, 1.0)
                    } else {
                        0.0
                    };
                    out[fy * fw + fx] = [
                        up[0] + (fpix[0] - up[0]) * wk,
                        up[1] + (fpix[1] - up[1]) * wk,
                        up[2] + (fpix[2] - up[2]) * wk,
                        oa,
                    ];
                }
            }
            cw = fw;
            ch = fh;
            cur = out;
        }
        cur
    };

    // 3. Ghép vào dst theo mask (kết hợp bắn tia giữ cạnh 8 trục đồng nhất màu + tiên nghiệm Push-Pull, khớp HLSL)
    const AXES: [(f32, f32); 8] = [
        (0.0, 1.0),
        (1.0, 0.0),
        (1.0, 1.0),
        (1.0, -1.0),
        (0.5, 1.0),
        (-0.5, 1.0),
        (1.0, 0.5),
        (1.0, -0.5),
    ];
    const MAX_RAY_STEPS: i32 = 256;
    const INV_2SIGMA2: f32 = 100.34722;

    // Lưu bản sao ROI gốc để bắn tia đọc pixel nền sạch mà không bị ghi đè trong lúc lặp
    let mut bg_roi: Vec<[f32; 3]> = Vec::new();
    if !force_clean {
        bg_roi = vec![[0.0; 3]; sw * sh];
        for py in 0..sh {
            let drow = &ddata[(dy0 + py) * dstride..];
            for px in 0..sw {
                let di = (dx0 + px) * 4;
                bg_roi[py * sw + px] = [
                    drow[di] as f32 / 255.0,
                    drow[di + 1] as f32 / 255.0,
                    drow[di + 2] as f32 / 255.0,
                ];
            }
        }
    }

    let cast_ray = |ox: i32, oy: i32, dx: f32, dy: f32, slen: f32| -> Option<(f32, [f32; 3])> {
        let sw_i = sw as i32;
        let sh_i = sh as i32;
        for s in 1..=MAX_RAY_STEPS {
            let px = (ox as f32 + dx * s as f32).round() as i32;
            let py = (oy as f32 + dy * s as f32).round() as i32;
            if px < 0 || px >= sw_i || py < 0 || py >= sh_i {
                break;
            }
            let m = mdata[(sy0 + py as usize) * mstride + (sx0 + px as usize) * 4];
            if m < 32 {
                return Some((s as f32 * slen, bg_roi[py as usize * sw + px as usize]));
            }
        }
        None
    };

    let dst_mut = dst.data_mut();
    for py in 0..sh {
        let drow = &mut dst_mut[(dy0 + py) * dstride..];
        let mrow = &mdata[(sy0 + py) * mstride..];
        for px in 0..sw {
            let m_u8 = mrow[(sx0 + px) * 4];
            if m_u8 == 0 {
                continue;
            }
            let m = m_u8 as f32 / 255.0;
            let di = (dx0 + px) * 4;
            let bg = [drow[di] as f32 / 255.0, drow[di + 1] as f32 / 255.0, drow[di + 2] as f32 / 255.0];
            let fill = if force_clean {
                let cf = clean.unwrap();
                let ci = (sy0 + py) * cf.stride() + (sx0 + px) * 4;
                let cd = cf.data();
                [cd[ci] as f32 / 255.0, cd[ci + 1] as f32 / 255.0, cd[ci + 2] as f32 / 255.0]
            } else {
                let pp = pull0[py * sw + px];
                let mut num = [0.0f32; 3];
                let mut den = 0.0f32;
                let mut max_coh = 0.0f32;
                for &(dx, dy) in &AXES {
                    let slen = dx.hypot(dy);
                    if let (Some((dp, cp)), Some((dn, cn))) = (
                        cast_ray(px as i32, py as i32, dx, dy, slen),
                        cast_ray(px as i32, py as i32, -dx, -dy, slen),
                    ) {
                        let span = dp + dn;
                        let dr = cp[0] - cn[0];
                        let dg = cp[1] - cn[1];
                        let db = cp[2] - cn[2];
                        let diff2 = (dr * dr + dg * dg + db * db) * (1.0 / 3.0);
                        let coh = (-diff2 * INV_2SIGMA2).exp();
                        if coh > max_coh {
                            max_coh = coh;
                        }
                        let w = coh / (span + 2.0).powf(1.25);
                        num[0] += ((dn * cp[0] + dp * cn[0]) / span) * w;
                        num[1] += ((dn * cp[1] + dp * cn[1]) / span) * w;
                        num[2] += ((dn * cp[2] + dp * cn[2]) / span) * w;
                        den += w;
                    }
                }
                let prior_w = 0.0001 + (1.0 - max_coh) * 0.02;
                let inv = 1.0 / (den + prior_w);
                let edge_pp = [
                    (num[0] + pp[0] * prior_w) * inv,
                    (num[1] + pp[1] * prior_w) * inv,
                    (num[2] + pp[2] * prior_w) * inv,
                ];
                if let Some(cf) = clean {
                    if w_clean > 0.0 {
                        let ci = (sy0 + py) * cf.stride() + (sx0 + px) * 4;
                        let cd = cf.data();
                        let cl = [cd[ci] as f32 / 255.0, cd[ci + 1] as f32 / 255.0, cd[ci + 2] as f32 / 255.0];
                        [
                            edge_pp[0] + (cl[0] - edge_pp[0]) * w_clean,
                            edge_pp[1] + (cl[1] - edge_pp[1]) * w_clean,
                            edge_pp[2] + (cl[2] - edge_pp[2]) * w_clean,
                        ]
                    } else {
                        edge_pp
                    }
                } else {
                    edge_pp
                }
            };
            drow[di] = ((bg[0] + (fill[0] - bg[0]) * m).clamp(0.0, 1.0) * 255.0).round() as u8;
            drow[di + 1] = ((bg[1] + (fill[1] - bg[1]) * m).clamp(0.0, 1.0) * 255.0).round() as u8;
            drow[di + 2] = ((bg[2] + (fill[2] - bg[2]) * m).clamp(0.0, 1.0) * 255.0).round() as u8;
        }
    }
}

pub(crate) fn build_captions(c: &Captions, base: &Path, warnings: &mut Vec<Issue>) -> std::result::Result<TextOverlay, RecipeError> {
    use nz_core::{Anchor, Backdrop, Placement, Shadow, Stroke, TextLayer};
    let path = resolve(base, &c.srt);
    let text = std::fs::read_to_string(&path).map_err(|e| Error::from(std::io::Error::new(e.kind(), format!("`{}`: {e}", path.display()))))?;
    let (cues, warns) = parse_srt_with_warnings(&text);
    for w in warns {
        warnings.push(Issue::warning("captions.srt", format!("dòng {}: {}", w.line, w.message)));
    }
    if cues.is_empty() {
        warnings.push(Issue::warning("captions.srt", format!("`{}` không có câu phụ đề nào", c.srt)));
    }
    let mut t = TextLayer::new("", c.font.clone(), c.size_px);
    t.color = c.color;
    let anchor = match c.anchor {
        CaptionAnchor::Bottom => Anchor::BottomCenter,
        CaptionAnchor::Center => Anchor::Center,
    };
    t.placement = Placement { x: c.x, y: c.y, anchor, max_width: Some(c.max_width) };
    if c.stroke_px > 0.0 {
        t.stroke = Some(Stroke { width_px: c.stroke_px, color: Rgba::new(0, 0, 0, 255) });
    }
    t.shadow = Some(Shadow { dx_px: 2.0, dy_px: 2.0, blur_px: 4.0, color: Rgba::new(0, 0, 0, 160) });
    if c.backdrop {
        t.backdrop = Some(Backdrop { color: Rgba::new(0, 0, 0, 150), padding_px: c.size_px * 0.3, radius_px: c.size_px * 0.3 });
    }
    t.highlight = c.karaoke.then_some(c.highlight);
    let mut layers = srt_to_layers(&cues, &t);
    if !c.karaoke {
        for l in &mut layers {
            l.words.clear();
        }
    }
    Ok(TextOverlay::new(layers))
}

/// Phụ đề thay đổi rất ít giữa các khung (chữ tĩnh trong suốt cả câu, karaoke đổi theo từng từ), nhưng
/// dựng chữ (dàn trang + vẽ nét + đổ bóng + nền) tốn ~35 ms/khung ở 1080x1920. Ta dựng lớp chữ lên nền trong
/// suốt MỘT lần cho mỗi "trạng thái" (câu nào đang hiện, đã đọc tới từ thứ mấy), cắt sát vùng có chữ, rồi mỗi
/// khung chỉ cần dán lớp nhỏ đó lên hình (~1 ms).
pub(crate) struct CaptionCache {
    overlay: TextOverlay,
    width: u32,
    height: u32,
    key: Option<Vec<(usize, usize)>>,
    /// Lớp chữ đã cắt sát + vị trí góc trên trái trong khung.
    layer: Option<(i32, i32, Frame)>,
    /// Tăng mỗi lần dựng lại lớp chữ (để backend GPU biết khi nào phải tải lại lên VRAM).
    version: u64,
}

impl CaptionCache {
    fn new(overlay: TextOverlay, width: u32, height: u32) -> Self {
        CaptionCache { overlay, width, height, key: None, layer: None, version: 0 }
    }

    /// Lớp chữ cần dán ở thời điểm `ctx.time`: `(phiên bản, x, y, ảnh)`; `None` nếu lúc này không có chữ.
    pub(crate) fn layer_at(&mut self, ctx: &Ctx) -> Result<Option<(u64, i32, i32, &Frame)>> {
        let t = ctx.time;
        let key: Vec<(usize, usize)> =
            self.overlay.layers().iter().enumerate().filter(|(_, l)| l.is_active(t)).map(|(i, l)| (i, l.words_reached(t))).collect();
        if key.is_empty() {
            return Ok(None);
        }
        if self.key.as_ref() != Some(&key) {
            let mut canvas = Frame::new(self.width, self.height)?;
            self.overlay.apply(&mut canvas, ctx)?;
            self.layer = crop_to_content(&canvas)?;
            self.key = Some(key);
            self.version += 1;
        }
        Ok(self.layer.as_ref().map(|(x, y, f)| (self.version, *x, *y, f)))
    }

    fn apply(&mut self, frame: &mut Frame, ctx: &Ctx) -> Result<()> {
        if let Some((_, x, y, layer)) = self.layer_at(ctx)? {
            nz_image::alpha_composite_over(frame, layer, x, y);
        }
        Ok(())
    }
}

/// Cắt sát vùng có điểm ảnh không trong suốt; `None` nếu không có gì.
fn crop_to_content(f: &Frame) -> Result<Option<(i32, i32, Frame)>> {
    let (w, h) = (f.width() as usize, f.height() as usize);
    let stride = f.stride();
    let data = f.data();
    let (mut x0, mut y0, mut x1, mut y1) = (w, h, 0usize, 0usize);
    for y in 0..h {
        let row = &data[y * stride..y * stride + w * 4];
        let first = row.as_chunks::<4>().0.iter().position(|p| p[3] != 0);
        if let Some(a) = first {
            let b = row.as_chunks::<4>().0.iter().rposition(|p| p[3] != 0).unwrap_or(a);
            x0 = x0.min(a);
            x1 = x1.max(b + 1);
            y0 = y0.min(y);
            y1 = y1.max(y + 1);
        }
    }
    if x0 >= x1 || y0 >= y1 {
        return Ok(None);
    }
    let (cw, ch) = (x1 - x0, y1 - y0);
    let mut out = Frame::new(cw as u32, ch as u32)?;
    let ostride = out.stride();
    for (i, orow) in out.data_mut().chunks_exact_mut(ostride).enumerate() {
        let s = (y0 + i) * stride + x0 * 4;
        orow.copy_from_slice(&data[s..s + cw * 4]);
    }
    Ok(Some((x0 as i32, y0 as i32, out)))
}
