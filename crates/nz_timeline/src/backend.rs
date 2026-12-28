//! Chọn nơi dựng khung (CPU hay GPU) và giao diện chung `FrameSource`.
//!
//! `render_video`, `dry_run` và `preview` chỉ làm việc với `FrameSource`, nên thêm backend GPU (V2) không đòi
//! sửa lại đường ống dựng/mã hóa. Hiện chỉ có backend CPU (`Renderer`).
//!
//! Quy ước (xem mục "Fallback & lỗi" của chặng 4):
//! - `cpu`: không đụng tới GPU.
//! - `gpu`: bắt buộc GPU; không có thì báo lỗi rõ ràng, KHÔNG tự lùi.
//! - `auto` (mặc định): dùng GPU khi có, không thì CPU.

use crate::render::Renderer;
use crate::spec::Timeline;
use nz_core::{Error, Frame, Time};
use nz_recipe::{Issue, RecipeError};
use nz_gpu_d3d11::GpuContext;
use std::path::Path;
use std::sync::Arc;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Backend {
    #[default]
    Auto,
    Cpu,
    Gpu,
}

impl Backend {
    /// Đọc giá trị của `--backend`: `auto`, `cpu` hoặc `gpu`.
    pub fn parse(s: &str) -> std::result::Result<Self, String> {
        match s.trim().to_ascii_lowercase().as_str() {
            "auto" => Ok(Backend::Auto),
            "cpu" => Ok(Backend::Cpu),
            "gpu" => Ok(Backend::Gpu),
            other => Err(format!("`--backend {other}` không hợp lệ: chỉ nhận auto, cpu hoặc gpu")),
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Backend::Auto => "auto",
            Backend::Cpu => "cpu",
            Backend::Gpu => "gpu",
        }
    }
}

/// Tùy chọn dựng chung cho `run`, `dry-run` và `preview`.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct RenderOptions {
    pub backend: Backend,
    /// Chỉ số adapter GPU ép dùng (`--gpu <n>`); `None` = tự chọn.
    pub gpu: Option<usize>,
}

/// Lỗi khi dựng một khung. Tách riêng `DeviceLost` để bên gọi biết có thể làm tiếp bằng CPU.
#[derive(Debug)]
pub enum FrameError {
    /// Thiết bị GPU bị gỡ/reset (TDR, driver reset, rút card...). Khung đang dựng chưa có; làm tiếp được bằng CPU.
    DeviceLost(String),
    Other(Error),
}

impl std::fmt::Display for FrameError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            FrameError::DeviceLost(s) => write!(f, "thiết bị GPU bị mất hoặc reset: {s}"),
            FrameError::Other(e) => write!(f, "{e}"),
        }
    }
}

impl std::error::Error for FrameError {}

impl From<Error> for FrameError {
    fn from(e: Error) -> Self {
        FrameError::Other(e)
    }
}

impl From<FrameError> for Error {
    fn from(e: FrameError) -> Self {
        match e {
            FrameError::Other(e) => e,
            lost @ FrameError::DeviceLost(_) => Error::Other(lost.to_string()),
        }
    }
}

impl From<FrameError> for RecipeError {
    fn from(e: FrameError) -> Self {
        RecipeError::Exec(e.into())
    }
}

/// Khung nằm sẵn trên VRAM (kèm thiết bị chứa nó, để tải về hoặc đưa thẳng cho bộ mã hóa phần cứng).
pub struct GpuFrame {
    pub image: nz_gpu_d3d11::GpuImage,
    pub ctx: std::sync::Arc<nz_gpu_d3d11::GpuContext>,
    pub pts: Time,
}

/// Khung dựng xong ở dạng gốc của backend.
pub enum Rendered {
    Cpu(Frame),
    Gpu(GpuFrame),
}

/// Nơi sinh ra từng khung hoàn chỉnh (hình + chuyển cảnh + chữ) của timeline.
pub trait FrameSource {
    /// Khung tại thời điểm `t` trên timeline; `t` vượt cuối thì giữ khung cuối.
    fn render_at(&mut self, t: Time, index: u64) -> std::result::Result<Frame, FrameError>;
    /// Như `render_at` nhưng giữ khung ở dạng gốc (GPU không phải tải về RAM). Mặc định = `render_at`.
    fn render_native(&mut self, t: Time, index: u64) -> std::result::Result<Rendered, FrameError> {
        Ok(Rendered::Cpu(self.render_at(t, index)?))
    }
    /// Cảnh báo phát sinh khi nạp tài nguyên.
    fn warnings(&self) -> &[Issue];
    /// Tên backend thực sự đang dùng (`"cpu"`, về sau `"gpu"`), để ghi vào báo cáo.
    fn backend_name(&self) -> &'static str;
    /// Cảnh báo phát sinh LÚC DỰNG (vd chuyển từ GPU sang CPU giữa chừng); gọi xong thì xóa. Mặc định không có.
    fn drain_runtime_warnings(&mut self) -> Vec<Issue> {
        Vec::new()
    }
    /// Tên adapter GPU đang dùng (chỉ backend GPU có).
    fn adapter_name(&self) -> Option<String> {
        None
    }
}

/// Nguồn khung có thể sống ngắn hơn `'static` (vd mượn `Timeline`).
pub type BoxSource<'a> = Box<dyn FrameSource + 'a>;

impl FrameSource for Renderer {
    fn render_at(&mut self, t: Time, index: u64) -> std::result::Result<Frame, FrameError> {
        // Gọi hàm riêng của `Renderer` (hàm riêng được ưu tiên hơn hàm của trait).
        Ok(Renderer::render_at(self, t, index)?)
    }

    fn warnings(&self) -> &[Issue] {
        &self.warnings
    }

    fn backend_name(&self) -> &'static str {
        "cpu"
    }
}

/// Bọc nguồn khung chính (GPU) kèm đường lùi: khi gặp `DeviceLost` thì dựng nguồn CPU, làm tiếp TỪ ĐÚNG KHUNG ĐANG
/// DỰNG (không dựng lại từ đầu), ghi một cảnh báo; các khung sau đều dùng CPU. Lỗi khác không được che giấu.
pub struct FallbackSource<'a> {
    active: BoxSource<'a>,
    on_lost: Option<Box<dyn FnOnce() -> std::result::Result<BoxSource<'a>, RecipeError> + 'a>>,
    runtime: Vec<Issue>,
}

impl<'a> FallbackSource<'a> {
    pub fn new(primary: BoxSource<'a>, on_lost: impl FnOnce() -> std::result::Result<BoxSource<'a>, RecipeError> + 'a) -> Self {
        FallbackSource { active: primary, on_lost: Some(Box::new(on_lost)), runtime: Vec::new() }
    }
}

impl FallbackSource<'_> {
    /// Chạy `f` trên nguồn đang dùng; mất thiết bị thì dựng nguồn CPU rồi chạy lại `f` (đúng khung `index`).
    fn with_fallback<T>(
        &mut self,
        index: u64,
        f: impl Fn(&mut dyn FrameSource) -> std::result::Result<T, FrameError>,
    ) -> std::result::Result<T, FrameError> {
        match f(self.active.as_mut()) {
            Err(FrameError::DeviceLost(why)) => {
                // Đã lùi một lần rồi mà vẫn mất thiết bị: không còn đường lùi nữa.
                let Some(make) = self.on_lost.take() else {
                    return Err(FrameError::DeviceLost(why));
                };
                let cpu = make().map_err(|e| FrameError::Other(Error::Other(format!("GPU bị mất ({why}) và không dựng được nguồn CPU để làm tiếp: {e}"))))?;
                self.runtime.push(Issue::warning(
                    "backend",
                    format!("GPU bị mất hoặc reset ở khung {index} ({why}): chuyển sang CPU từ khung này, kết quả vẫn đầy đủ"),
                ));
                self.active = cpu;
                f(self.active.as_mut())
            }
            other => other,
        }
    }
}

impl FrameSource for FallbackSource<'_> {
    fn render_at(&mut self, t: Time, index: u64) -> std::result::Result<Frame, FrameError> {
        self.with_fallback(index, |s| s.render_at(t, index))
    }

    fn render_native(&mut self, t: Time, index: u64) -> std::result::Result<Rendered, FrameError> {
        self.with_fallback(index, |s| s.render_native(t, index))
    }

    fn warnings(&self) -> &[Issue] {
        self.active.warnings()
    }

    fn backend_name(&self) -> &'static str {
        self.active.backend_name()
    }

    fn adapter_name(&self) -> Option<String> {
        self.active.adapter_name()
    }

    fn drain_runtime_warnings(&mut self) -> Vec<Issue> {
        let mut w = std::mem::take(&mut self.runtime);
        w.extend(self.active.drain_runtime_warnings());
        w
    }
}

/// Số điểm ảnh tối thiểu của khung để `auto` chọn GPU (khung nhỏ không đáng chi phí khởi tạo thiết bị). Đo trên
/// RTX 5060 (`nzm bench video --frames 120 --encode`, đầu-cuối khung/s CPU → GPU, mã hóa phần cứng thẳng từ VRAM):
/// 1080x1920 ảnh 147 → 286, 1080x1920 clip 109 → 163, 4K@30 25 → 83, 4K@60 30 → 132: GPU nhanh hơn ở mọi kịch bản.
pub const AUTO_MIN_PIXELS: u64 = 1_000_000;

/// `auto` chọn GPU khi khung đủ lớn (và mở được GPU thật, không phải bộ vẽ phần mềm — xem `resolve_gpu`).
pub fn auto_prefers_gpu(tl: &Timeline) -> bool {
    u64::from(tl.video.width) * u64::from(tl.video.height) >= AUTO_MIN_PIXELS
}

fn wants_gpu(tl: &Timeline, opts: &RenderOptions) -> bool {
    match opts.backend {
        Backend::Cpu => false,
        Backend::Gpu => true,
        Backend::Auto => auto_prefers_gpu(tl),
    }
}

/// GPU thật = có VRAM riêng hoặc không phải bộ vẽ phần mềm của Microsoft.
fn is_hardware(ctx: &GpuContext) -> bool {
    let i = ctx.info();
    i.vendor_id != 0x1414 && (i.dedicated_vram_mb > 0 || i.shared_memory_mb > 0)
}

/// Quyết định có dùng GPU không và trả thiết bị DÙNG CHUNG (cùng một `GpuContext` cho bộ dựng khung và bộ mã hóa,
/// để khung đi thẳng từ VRAM sang NVENC/AMF/QSV). Gọi TRƯỚC khi nạp tài nguyên hay tạo file đầu ra.
/// - `cpu` → `None`; `gpu` → thiết bị, hoặc LỖI nêu rõ nếu không mở được (adapter `--gpu` không có, D3D11 hỏng);
/// - `auto` → thiết bị nếu `auto_prefers_gpu` và là GPU thật, còn lại `None`.
pub fn resolve_gpu(tl: &Timeline, opts: &RenderOptions) -> std::result::Result<Option<Arc<GpuContext>>, RecipeError> {
    if !wants_gpu(tl, opts) {
        return Ok(None);
    }
    match crate::gpu::open_context(opts.gpu) {
        Ok(ctx) if opts.backend == Backend::Auto && !is_hardware(&ctx) => Ok(None), // auto: bộ vẽ phần mềm → CPU
        Ok(ctx) => Ok(Some(ctx)),
        Err(e) if opts.backend == Backend::Gpu => Err(e),
        Err(_) => Ok(None), // auto: không có GPU thì dùng CPU
    }
}

/// Tạo nguồn khung theo `opts`:
/// - `cpu`: `Renderer`.
/// - `gpu`: `GpuRenderer` bọc `FallbackSource` (mất thiết bị giữa chừng thì làm tiếp bằng CPU); không có GPU thì LỖI.
/// - `auto`: như `gpu` nếu `auto_prefers_gpu` và mở được GPU thật, còn lại dùng CPU.
pub fn open_source<'a>(tl: &'a Timeline, base: &'a Path, opts: &RenderOptions) -> std::result::Result<BoxSource<'a>, RecipeError> {
    open_prepared(tl, base, opts, crate::raw_animation(tl, base)?)
}

pub(crate) fn open_prepared<'a>(
    tl: &'a Timeline, base: &'a Path, opts: &RenderOptions, animation: Arc<crate::PreparedAnimation>,
) -> std::result::Result<BoxSource<'a>, RecipeError> {
    if let Some(ctx) = resolve_gpu(tl, opts)? {
        let primary: BoxSource<'a> = Box::new(crate::gpu::GpuRenderer::with_animation(tl, base, ctx, animation.clone())?);
        return Ok(Box::new(FallbackSource::new(primary, move || Ok(Box::new(Renderer::with_animation(tl, base, animation.clone())?) as BoxSource<'a>))));
    }
    Ok(Box::new(Renderer::with_animation(tl, base, animation)?))
}
