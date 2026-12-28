//! Backend GPU (Direct3D 11) của timeline.
//!
//! Mỗi khung được ghép trên VRAM bằng kernel HLSL của `nz_gpu_d3d11`:
//! - ảnh nền của cảnh ảnh (đã khớp khung + hiệu ứng TĨNH, tính một lần trên CPU) được tải lên VRAM MỘT lần;
//! - hiệu ứng động: Ken Burns / camera shake -> `transform` (song tuyến), fade in/out -> `color_point`;
//! - chuyển cảnh -> `blend`; lớp chữ phụ đề -> `overlay` (lớp chữ tải lên khi đổi câu/từ);
//! - render_native giữ khung trên VRAM cho writer phần cứng. Preview mới tải khung về RAM.
//!
//! Cảnh clip video: giải mã + khớp khung + hiệu ứng tĩnh vẫn ở CPU (mỗi khung tải lên một lần), phần còn lại ở GPU.
//! Kết quả lệch CPU không quá vài/255 (dung sai của hợp đồng GPU), không còn giống từng bit.

use crate::backend::{FrameError, FrameSource, GpuFrame, Rendered};
use crate::render::{resolve, Renderer};
use crate::spec::{self, Effect, Fit, Media, Timeline};
use nz_core::{Ctx, Error, Frame, Time};
use nz_effects::{CameraShake, Easing, KenBurns};
use nz_gpu_d3d11::{
    blend, color_point_to, erase_roi, overlay, transform, transform_ex, Affine2D, EraseParams, GpuContext, GpuError,
    GpuFormat, GpuImage, GpuOptions, PointParams, Sampler, TransformParams, TransitionKind as GpuTransition,
};
use nz_recipe::{Issue, RecipeError};
use std::collections::HashMap;
use std::path::Path;
use std::sync::{Arc, Mutex, OnceLock};

/// Lỗi GPU -> lỗi dựng khung. `DeviceLost` giữ nguyên để `FallbackSource` lùi về CPU.
pub fn map_gpu_error(e: GpuError) -> FrameError {
    match e {
        GpuError::DeviceLost { reason_hr, detail } => FrameError::DeviceLost(format!("hr=0x{:08X}: {detail}", reason_hr as u32)),
        other => FrameError::Other(other.into_core_error()),
    }
}

/// Khóa toàn tiến trình cho mọi chuỗi lệnh GPU của `nz_timeline`. `ID3D11Multithread` chỉ làm từng lệnh D3D riêng lẻ
/// an toàn; một kernel là cả chuỗi bind + Dispatch trên immediate context nên hai luồng (bộ dựng ở luồng phụ, bộ ghi ở
/// luồng chính, hoặc các test song song cùng dùng thiết bị chung) chen nhau sẽ làm hỏng khung.
pub fn lock() -> std::sync::MutexGuard<'static, ()> {
    static GPU_LOCK: Mutex<()> = Mutex::new(());
    GPU_LOCK.lock().unwrap_or_else(|p| p.into_inner())
}

/// Thiết bị GPU theo `--gpu`, DÙNG CHUNG trong cả tiến trình (cùng adapter → cùng `GpuContext`): bộ dựng khung và
/// bộ mã hóa phải ở trên một thiết bị D3D11 thì khung mới đi thẳng từ VRAM sang bộ mã hóa phần cứng được.
/// Thiết bị đã hỏng/reset thì tạo lại. Lỗi nêu rõ vì sao không dùng được GPU.
pub fn open_context(adapter: Option<usize>) -> Result<Arc<GpuContext>, RecipeError> {
    static CTXS: OnceLock<Mutex<HashMap<Option<usize>, Arc<GpuContext>>>> = OnceLock::new();
    let mut map = CTXS.get_or_init(Default::default).lock().unwrap_or_else(|p| p.into_inner());
    if let Some(c) = map.get(&adapter).filter(|c| c.check_device_status().is_ok()) {
        return Ok(c.clone());
    }
    let ctx = Arc::new(
        GpuContext::new(GpuOptions { adapter, debug_layer: false })
            .map_err(|e| RecipeError::Exec(Error::Other(format!("không dùng được GPU: {e}"))))?,
    );
    map.insert(adapter, ctx.clone());
    Ok(ctx)
}

/// Hiệu ứng động của một cảnh, theo đúng thứ tự khai báo (giống `render::build_effects`).
enum DynFx {
    KenBurns(KenBurns),
    Shake(CameraShake),
    Fade { color: nz_core::Rgba, start: Time, duration: Time, fade_in: bool },
}

fn build_dynamic(effects: &[Effect], scene_secs: f64) -> Result<Vec<DynFx>, Error> {
    let mut out = Vec::new();
    for e in effects {
        match *e {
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
                out.push(DynFx::KenBurns(kb));
            }
            Effect::CameraShake { amplitude_px, start, duration } => {
                out.push(DynFx::Shake(CameraShake::impact(Time::from_secs_f64(start), Time::from_secs_f64(duration), amplitude_px)?));
            }
            Effect::FadeIn { duration, color } => {
                out.push(DynFx::Fade { color, start: Time::ZERO, duration: Time::from_secs_f64(duration), fade_in: true });
            }
            Effect::FadeOut { duration, color } => {
                let start = (scene_secs - duration).max(0.0);
                out.push(DynFx::Fade { color, start: Time::from_secs_f64(start), duration: Time::from_secs_f64(duration), fade_in: false });
            }
            // Màu, vignette, blur: hiệu ứng tĩnh, đã áp một lần trên CPU lúc nạp cảnh.
            Effect::Color { .. } | Effect::Vignette { .. } | Effect::Blur { .. } => {}
        }
    }
    Ok(out)
}

/// Tiến độ 0..1 trong cửa sổ `[start, start+duration]`; `None` nếu ngoài cửa sổ (khớp `nz_effects::progress_in_window`).
fn window_progress(now: Time, start: Time, duration: Time) -> Option<f32> {
    let dur = duration.micros();
    let dt = now.micros() - start.micros();
    if dur <= 0 || dt < 0 || dt > dur {
        return None;
    }
    Some((dt as f64 / dur as f64).clamp(0.0, 1.0) as f32)
}

fn gpu_transition(kind: spec::TransitionKind) -> GpuTransition {
    use spec::TransitionKind as K;
    match kind {
        K::Fade => GpuTransition::Fade,
        K::SlideLeft => GpuTransition::SlideLeft,
        K::SlideRight => GpuTransition::SlideRight,
        K::SlideUp => GpuTransition::SlideUp,
        K::SlideDown => GpuTransition::SlideDown,
        K::ZoomIn => GpuTransition::ZoomIn { max_zoom: 1.8 },
        K::ZoomOut => GpuTransition::ZoomOut { max_zoom: 1.8 },
        K::Glitch => GpuTransition::Glitch { intensity: 0.8, slices: 16, seed: 7 },
    }
}

/// Chạy chuỗi hiệu ứng động lên `src`, trả ảnh mới (không đụng `src`: ảnh nền được dùng lại cho mọi khung).
fn apply_dynamic(ctx: &GpuContext, (w, h): (u32, u32), src: &GpuImage, fx: &[DynFx], local: Time) -> Result<GpuImage, GpuError> {
    let mut cur: Option<GpuImage> = None;
    for f in fx {
        let input = cur.as_ref().unwrap_or(src);
        let next = match f {
            DynFx::KenBurns(kb) => {
                let dt = local.micros() - kb.start.micros();
                let raw = (dt as f64 / kb.duration.micros().max(1) as f64).clamp(0.0, 1.0) as f32;
                let t = kb.easing.eval(raw);
                let scale = kb.start_scale + (kb.end_scale - kb.start_scale) * t;
                let cx = kb.start_center.0 + (kb.end_center.0 - kb.start_center.0) * t;
                let cy = kb.start_center.1 + (kb.end_center.1 - kb.start_center.1) * t;
                let dst = ctx.image(w, h, GpuFormat::Rgba8)?;
                transform(ctx, input, &dst, &Affine2D::ken_burns(w, h, scale, cx, cy), Sampler::Bilinear)?;
                dst
            }
            DynFx::Shake(sh) => {
                let Some(p) = window_progress(local, sh.start, sh.duration) else { continue };
                if sh.amplitude_px <= 1e-3 && sh.rotation_deg <= 1e-3 {
                    continue;
                }
                let env = if sh.decay { (1.0 - p).powi(2) } else { 1.0 };
                let secs = (local.micros() - sh.start.micros()) as f32 / 1_000_000.0;
                let a = Affine2D::camera_shake(w, h, sh.amplitude_px, sh.frequency_hz, sh.rotation_deg, secs, env, sh.seed);
                let dst = ctx.image(w, h, GpuFormat::Rgba8)?;
                transform(ctx, input, &dst, &a, Sampler::Bilinear)?;
                dst
            }
            DynFx::Fade { color, start, duration, fade_in } => {
                let Some(p) = window_progress(local, *start, *duration) else { continue };
                // Cùng công thức làm tròn 1/256 của `FadeToColor` (làm mượt SmoothStep).
                let e = Easing::SmoothStep.eval(p);
                let weight = if *fade_in { 1.0 - e } else { e };
                let wk = (weight * 256.0 + 0.5) as u32;
                if wk == 0 {
                    continue;
                }
                let dst = ctx.image(w, h, GpuFormat::Rgba8)?;
                color_point_to(ctx, input, &dst, &PointParams { fade_weight: wk as f32 / 256.0, fade_color: *color, ..PointParams::default() })?;
                dst
            }
        };
        cur = Some(next);
    }
    match cur {
        Some(c) => Ok(c),
        None => {
            let dst = ctx.image(w, h, GpuFormat::Rgba8)?;
            ctx.copy(src, &dst)?;
            Ok(dst)
        }
    }
}

#[cfg(windows)]
struct GpuVideoState {
    reader: nz_videoio_mf::MfVideoReader,
    from: Time,
    cur: Option<(GpuImage, Time)>,
    next: Option<(GpuImage, Time)>,
    primed: bool,
    eof: bool,
}

#[cfg(windows)]
impl GpuVideoState {
    fn open(path: &Path, from: Time, ctx: Arc<GpuContext>) -> Option<Self> {
        let reader = nz_videoio_mf::MfVideoReader::open_video_only_with_gpu(
            path,
            Some(ctx),
            nz_videoio_mf::HardwareMode::Auto,
            true,
        )
        .ok()?;
        if !reader.is_hardware() || reader.rotation_deg() % 360 != 0 {
            return None;
        }
        Some(Self {
            reader,
            from,
            cur: None,
            next: None,
            primed: false,
            eof: false,
        })
    }

    fn frame_at(&mut self, local: Time) -> Result<&GpuImage, FrameError> {
        let target = self.from + local;
        let behind = self.cur.as_ref().is_some_and(|(_, pts)| target < *pts);
        let far = self
            .cur
            .as_ref()
            .is_some_and(|(_, pts)| target.micros() - pts.micros() > 2_000_000);
        if !self.primed || behind || far {
            self.reader.seek(target)?;
            self.primed = true;
            self.cur = None;
            self.next = None;
            self.eof = false;
        }
        loop {
            if self.next.is_none() && !self.eof {
                self.next = self.reader.read_frame_gpu()?;
                self.eof = self.next.is_none();
            }
            match &self.next {
                Some((_, pts)) if self.cur.is_none() || *pts <= target => {
                    self.cur = self.next.take();
                }
                _ => break,
            }
        }
        self.cur
            .as_ref()
            .map(|(img, _)| img)
            .ok_or_else(|| FrameError::Other(Error::Decode("clip video GPU không có khung hình nào".into())))
    }
}

pub struct GpuRenderer {
    cpu: Renderer,
    ctx: Arc<GpuContext>,
    fx: Vec<Vec<DynFx>>,
    kinds: Vec<Option<spec::TransitionKind>>,
    /// Ảnh nền cảnh ảnh trên VRAM (tải lên khi cần, bỏ khi đã qua cảnh).
    bases: Vec<Option<GpuImage>>,
    /// Bộ giải mã video trực tiếp trên VRAM (NVDEC -> NV12 -> RGBA8) cho cảnh video không có hiệu ứng tĩnh CPU.
    #[cfg(windows)]
    gpu_videos: Vec<Option<GpuVideoState>>,
    /// Bộ đệm mặt nạ + nền sạch của các vùng `erase_regions` đang hoạt động trên VRAM (giải phóng ngay khi qua `end_us`).
    erase_gpu: Vec<Option<(GpuImage, Option<GpuImage>)>>,
    /// Luồng nền giải mã trước mặt nạ PNG kế tiếp để không khựng khi chuyển câu.
    erase_prefetch: Option<crate::render::ErasePrefetcher>,
    /// Ảnh logo đã co trên VRAM cho từng lớp `overlays`: (phiên bản ảnh, ảnh).
    logo_gpu: Vec<Option<(u64, GpuImage)>>,
    pub(crate) actor_cache: crate::actors::PoseCache<GpuImage>,
    /// Lớp chữ trên VRAM: (phiên bản lớp, ảnh).
    layer: Option<(u64, GpuImage)>,
    warnings: Vec<Issue>,
}

impl GpuRenderer {
    pub fn new(tl: &Timeline, base: &Path, ctx: Arc<GpuContext>) -> Result<Self, RecipeError> {
        Self::with_animation(tl, base, ctx, crate::raw_animation(tl, base)?)
    }

    pub(crate) fn with_animation(tl: &Timeline, base: &Path, ctx: Arc<GpuContext>, animation: Arc<crate::PreparedAnimation>) -> Result<Self, RecipeError> {
        let _gpu = lock();
        let cpu = Renderer::with_animation(tl, base, animation)?;
        let warnings = cpu.warnings.clone();
        let mut fx = Vec::with_capacity(tl.scenes.len());
        #[cfg(windows)]
        let mut gpu_videos = Vec::with_capacity(tl.scenes.len());
        for (i, s) in tl.scenes.iter().enumerate() {
            fx.push(build_dynamic(&s.effects, s.duration).map_err(|e| RecipeError::Exec(Error::Other(format!("scenes[{i}]: {e}"))))?);
            #[cfg(windows)]
            {
                let gv = match &s.media {
                    Media::Video { path, from }
                        if s.fit == Fit::Cover && !s.effects.iter().any(|e| e.is_static()) =>
                    {
                        GpuVideoState::open(&resolve(base, path), Time::from_secs_f64(*from), ctx.clone())
                    }
                    _ => None,
                };
                gpu_videos.push(gv);
            }
        }
        let kinds = tl.scenes.iter().map(|s| s.transition_in.map(|t| t.kind)).collect();
        let bases = tl.scenes.iter().map(|_| None).collect();
        let erase_gpu = (0..cpu.erases.len()).map(|_| None).collect();
        let erase_prefetch = (cpu.erases.len() >= 2).then(|| crate::render::ErasePrefetcher::start(&cpu.erases));
        let logo_gpu = (0..cpu.logos.len()).map(|_| None).collect();
        Ok(GpuRenderer {
            cpu,
            ctx,
            fx,
            kinds,
            bases,
            #[cfg(windows)]
            gpu_videos,
            erase_gpu,
            erase_prefetch,
            logo_gpu,
            actor_cache: Default::default(),
            layer: None,
            warnings,
        })
    }

    fn draw_actors(&mut self, frame: &GpuImage, t: Time, index: u64, scene: Option<usize>) -> Result<(), FrameError> {
        let (w, h) = (self.cpu.width, self.cpu.height);
        // Actors share the CPU layout and alpha-correct resampler. Upload a group only on a cache miss.
        for layer in self.cpu.actors.layers(t, scene) {
            if layer.visible(w, h) {
                let texture = self.actor_cache.get(&layer, |sprite| self.ctx.upload(&sprite).map_err(map_gpu_error))?;
                nz_gpu_d3d11::overlay_opacity(&self.ctx, frame, texture, layer.x, layer.y, layer.alpha as f32)
                    .map_err(map_gpu_error)?;
            }
            if layer.debug {
                // Requested diagnostic preview only. Never read the scene back to draw the guides.
                let mut guides = Frame::new(w, h)?;
                layer.draw_debug(&mut guides, &Ctx { time: t, frame_index: index, fps: self.cpu.fps })?;
                let texture = self.ctx.upload(&guides).map_err(map_gpu_error)?;
                overlay(&self.ctx, frame, &texture, 0, 0).map_err(map_gpu_error)?;
            }
        }

        Ok(())
    }

    /// Khung của cảnh `i` ở `local_us` tính từ đầu cảnh, trên VRAM.
    fn scene(&mut self, i: usize, local_us: i64, index: u64) -> Result<GpuImage, FrameError> {
        let local = Time::from_micros(local_us);
        if self.cpu.has_group_filters(i) {
            // The static CPU filters must include actors before zoom/shake/fade on D3D11.
            let base = self.cpu.group_base(i, local_us, index)?;
            let group = self.ctx.upload(&base).map_err(map_gpu_error)?;
            return self.finish_group(i, group, local);
        }
        let grouped = self.cpu.actors.has_scene(i);
        let frame = self.scene_base(i, local_us, index, grouped)?;
        if !grouped { return Ok(frame); }
        let t = Time::from_micros(self.cpu.slots[i].start_us + local_us);
        self.draw_actors(&frame, t, index, Some(i))?;
        self.finish_group(i, frame, local)
    }

    fn finish_group(&self, i: usize, group: GpuImage, local: Time) -> Result<GpuImage, FrameError> {
        if self.fx[i].is_empty() { return Ok(group); }
        let size = (self.cpu.width, self.cpu.height);
        apply_dynamic(&self.ctx, size, &group, &self.fx[i], local).map_err(map_gpu_error)
    }

    fn scene_base(&mut self, i: usize, local_us: i64, index: u64, grouped: bool) -> Result<GpuImage, FrameError> {
        let size = (self.cpu.width, self.cpu.height);
        let local = Time::from_micros(local_us);
        let fx: &[DynFx] = if grouped { &[] } else { &self.fx[i] };
        if self.cpu.image_base(i).is_some() {
            if self.bases[i].is_none() {
                let up = self.ctx.upload(self.cpu.image_base(i).expect("đã kiểm")).map_err(map_gpu_error)?;
                self.bases[i] = Some(up);
            }
            let src = self.bases[i].as_ref().expect("vừa tải");
            apply_dynamic(&self.ctx, size, src, fx, local).map_err(map_gpu_error)
        } else {
            #[cfg(windows)]
            if let Some(gv) = self.gpu_videos[i].as_mut() {
                let raw = gv.frame_at(local)?;
                if raw.width() == size.0 && raw.height() == size.1 {
                    return apply_dynamic(&self.ctx, size, raw, fx, local).map_err(map_gpu_error);
                }
                let fitted = self.ctx.image(size.0, size.1, GpuFormat::Rgba8).map_err(map_gpu_error)?;
                let params = TransformParams::cover(raw.width(), raw.height(), size.0, size.1, 0.5, 0.5, Sampler::Lanczos3);
                transform_ex(&self.ctx, raw, &fitted, None, &params).map_err(map_gpu_error)?;
                if fx.is_empty() {
                    return Ok(fitted);
                }
                return apply_dynamic(&self.ctx, size, &fitted, fx, local).map_err(map_gpu_error);
            }
            let f = self.cpu.video_base(i, local_us, index)?;
            let src = self.ctx.upload(&f).map_err(map_gpu_error)?;
            apply_dynamic(&self.ctx, size, &src, fx, local).map_err(map_gpu_error)
        }
    }
}

impl GpuRenderer {
    /// Ghép trọn khung trên VRAM (nền + hiệu ứng + chuyển cảnh + chữ), chưa tải về RAM.
    fn compose(&mut self, t: Time, index: u64) -> Result<GpuImage, FrameError> {
        let (w, h) = (self.cpu.width, self.cpu.height);
        let tu = t.micros();
        let slots = self.cpu.slots.clone();
        let active: Vec<usize> = (0..slots.len()).filter(|&i| tu >= slots[i].start_us && tu < slots[i].end_us).collect();
        let first = active.first().copied().unwrap_or(slots.len() - 1);
        let frame = match active.as_slice() {
            [] => {
                let i = slots.len() - 1;
                let dur = self.cpu.durations_us[i];
                self.scene(i, dur, index)?
            }
            [i] => self.scene(*i, tu - slots[*i].start_us, index)?,
            [a, b, ..] => {
                let (a, b) = (*a, *b);
                let fa = self.scene(a, tu - slots[a].start_us, index)?;
                let fb = self.scene(b, tu - slots[b].start_us, index)?;
                let kind = self.kinds[b].ok_or_else(|| Error::Other(format!("scenes[{b}] chồng lên cảnh trước nhưng không có transition_in")))?;
                let dur = self.cpu.transition_duration_us(b).unwrap_or(1).max(1);
                let p = ((tu - slots[b].start_us) as f64 / dur as f64).clamp(0.0, 1.0) as f32;
                // Fade/Slide/Zoom nhận hệ số đã qua easing; Glitch nhận tiến độ tuyến tính (xem doc của `blend`).
                let k = if matches!(kind, spec::TransitionKind::Glitch) { p } else { Easing::EaseInOut.eval(p) };
                let out = self.ctx.image(w, h, GpuFormat::Rgba8).map_err(map_gpu_error)?;
                blend(&self.ctx, &fa, &fb, &out, gpu_transition(kind), k).map_err(map_gpu_error)?;
                out
            }
        };
        // Đã qua các cảnh trước thì giải phóng ảnh nền & bộ giải mã GPU của chúng khỏi VRAM.
        for b in self.bases.iter_mut().take(first) {
            *b = None;
        }
        #[cfg(windows)]
        for gv in self.gpu_videos.iter_mut().take(first) {
            *gv = None;
        }

        // Xóa chữ cứng 2 tầng trên VRAM (chạy TRƯỚC khi dán phụ đề mới).
        for idx in 0..self.cpu.erases.len() {
            let (start_us, end_us, x, y, thr_lo, thr_hi) = {
                let er = &self.cpu.erases[idx];
                (er.start_us, er.end_us, er.x, er.y, er.thr_lo, er.thr_hi)
            };
            if tu >= end_us {
                self.erase_gpu[idx] = None;
                self.cpu.erases[idx].evict_cpu();
                continue;
            }
            if tu >= start_us && tu < end_us {
                if self.erase_gpu[idx].is_none() {
                    let (m_gpu, c_gpu) = if let Some(prefetched) = self.erase_prefetch.as_mut().and_then(|p| p.take(idx)) {
                        let (mask_f, clean_f) = prefetched?;
                        let m_gpu = self.ctx.upload(&mask_f).map_err(map_gpu_error)?;
                        let c_gpu = match clean_f {
                            Some(cf) => Some(self.ctx.upload(&cf).map_err(map_gpu_error)?),
                            None => None,
                        };
                        (m_gpu, c_gpu)
                    } else {
                        let (mask_f, clean_f) = self.cpu.erases[idx].load_frames()?;
                        let m_gpu = self.ctx.upload(mask_f).map_err(map_gpu_error)?;
                        let c_gpu = match clean_f {
                            Some(cf) => Some(self.ctx.upload(cf).map_err(map_gpu_error)?),
                            None => None,
                        };
                        self.cpu.erases[idx].evict_cpu();
                        (m_gpu, c_gpu)
                    };
                    self.erase_gpu[idx] = Some((m_gpu, c_gpu));
                }
                let (m_gpu, c_gpu) = self.erase_gpu[idx].as_ref().expect("vừa tải");
                let params = EraseParams { x, y, thr_lo, thr_hi };
                erase_roi(&self.ctx, &frame, m_gpu, c_gpu.as_ref(), &params).map_err(map_gpu_error)?;
            }
        }

        self.draw_actors(&frame, t, index, None)?;

        // Logo/icon phủ (che vật chuyển động): dán sau xóa chữ, trước phụ đề.
        for idx in 0..self.cpu.logos.len() {
            let (start_us, end_us) = (self.cpu.logos[idx].start_us, self.cpu.logos[idx].end_us);
            if tu >= end_us {
                self.logo_gpu[idx] = None;
                continue;
            }
            if tu >= start_us {
                let (x, y, w, h) = self.cpu.logos[idx].rect_at(tu);
                self.cpu.logos[idx].scaled(w, h)?;
                let ver = self.cpu.logos[idx].version;
                if self.logo_gpu[idx].as_ref().map(|(v, _)| *v) != Some(ver) {
                    let img = self.cpu.logos[idx].scaled(w, h)?;
                    let up = self.ctx.upload(img).map_err(map_gpu_error)?;
                    self.logo_gpu[idx] = Some((ver, up));
                }
                let (_, g) = self.logo_gpu[idx].as_ref().expect("vừa tải");
                overlay(&self.ctx, &frame, g, x, y).map_err(map_gpu_error)?;
            }
        }

        if let Some(ov) = &mut self.cpu.overlay {
            let ctx = Ctx { time: t, frame_index: index, fps: self.cpu.fps };
            if let Some((ver, x, y, layer)) = ov.layer_at(&ctx)? {
                if self.layer.as_ref().map(|(v, _)| *v) != Some(ver) {
                    self.layer = Some((ver, self.ctx.upload(layer).map_err(map_gpu_error)?));
                }
                let (_, img) = self.layer.as_ref().expect("vừa tải");
                overlay(&self.ctx, &frame, img, x, y).map_err(map_gpu_error)?;
            }
        }
        Ok(frame)
    }
}

impl FrameSource for GpuRenderer {
    fn render_at(&mut self, t: Time, index: u64) -> Result<Frame, FrameError> {
        let _gpu = lock();
        let img = self.compose(t, index)?;
        let mut out = self.ctx.download(&img).map_err(map_gpu_error)?;
        out.pts = t;
        Ok(out)
    }

    fn render_native(&mut self, t: Time, index: u64) -> Result<Rendered, FrameError> {
        let _gpu = lock();
        let image = self.compose(t, index)?;
        Ok(Rendered::Gpu(GpuFrame { image, ctx: self.ctx.clone(), pts: t }))
    }

    fn warnings(&self) -> &[Issue] {
        &self.warnings
    }

    fn backend_name(&self) -> &'static str {
        "gpu"
    }

    fn adapter_name(&self) -> Option<String> {
        Some(self.ctx.info().name.clone())
    }
}
