//! Đo tốc độ dựng timeline trên dữ liệu tổng hợp, theo từng backend (CPU hiện tại; GPU khi có).
//!
//! Bốn kịch bản của việc nghiệm thu RTX (`gpu-9-nghiem-thu-rtx`): 1080x1920 cảnh ảnh, 1080x1920 có clip video,
//! 3840x2160@30 và 3840x2160@60. Ảnh, phụ đề karaoke và clip đều được sinh ngay trong thư mục làm việc, không
//! cần file có sẵn. Mỗi kịch bản có ảnh Ken Burns, vignette, camera shake, chuyển cảnh và chữ karaoke.
//!
//! Mặc định chỉ đo phần DỰNG khung (đối chiếu số đo nền trong chặng 4). `encode = true` chạy thêm toàn bộ
//! `render_video` (dựng + mã hóa H.264 + ghi MP4) để có tốc độ đầu-cuối.

use crate::{load, open_source, render_video_with, RenderOptions};
use nz_core::{Error, Frame, Rational};
use nz_recipe::{RecipeError, Registry};
use serde::Serialize;
use std::path::Path;
use std::time::Instant;

#[derive(Clone, Copy, Debug)]
pub struct Scenario {
    pub name: &'static str,
    pub width: u32,
    pub height: u32,
    pub fps: u32,
    /// Thêm một cảnh clip video (giải mã Media Foundation + co giãn): điểm nghẽn lớn nhất của đường CPU.
    pub with_clip: bool,
}

/// Bốn kịch bản chuẩn, theo thứ tự.
pub const SCENARIOS: [Scenario; 4] = [
    Scenario { name: "1080x1920-anh", width: 1080, height: 1920, fps: 30, with_clip: false },
    Scenario { name: "1080x1920-clip", width: 1080, height: 1920, fps: 30, with_clip: true },
    Scenario { name: "3840x2160@30-anh", width: 3840, height: 2160, fps: 30, with_clip: false },
    Scenario { name: "3840x2160@60-anh", width: 3840, height: 2160, fps: 60, with_clip: false },
];

/// Tìm kịch bản theo tên.
pub fn scenario(name: &str) -> Option<Scenario> {
    SCENARIOS.iter().copied().find(|s| s.name == name)
}

#[derive(Clone, Debug, Serialize)]
pub struct BenchResult {
    pub scenario: String,
    /// Backend đã yêu cầu (`auto`, `cpu`, `gpu`) và backend thực sự dùng.
    pub requested: String,
    pub backend: String,
    pub width: u32,
    pub height: u32,
    pub fps: u32,
    /// Số khung đã đo (đoạn `first_frame .. first_frame + frames`).
    pub frames: u64,
    /// Khung đầu của đoạn đo. Kịch bản có clip đo ĐOẠN CUỐI timeline (nơi có cảnh clip) để `--frames` nhỏ không
    /// toàn là cảnh ảnh; kịch bản ảnh đo từ khung 0.
    pub first_frame: u64,
    /// Adapter GPU đã dùng (backend gpu).
    pub adapter: Option<String>,
    pub ms_per_frame: f64,
    pub max_ms: f64,
    /// Tốc độ dựng (khung/giây) = 1000 / ms_per_frame; so với `fps` để biết có đạt thời gian thực.
    pub render_fps: f64,
    pub realtime: bool,
    /// Có đo đầu-cuối (dựng + mã hóa + ghi file) không; các trường dưới chỉ có khi có.
    pub encode_total_s: Option<f64>,
    pub encode_fps: Option<f64>,
    /// Số khung thật sự đã mã hóa: `--encode` luôn chạy CẢ timeline nên có thể khác `frames`.
    pub encode_frames: Option<u64>,
    /// Bộ mã hóa H.264 thực sự dùng (vd `NVIDIA H.264 Encoder MFT` = phần cứng).
    pub encoder: Option<String>,
}

/// Ảnh tổng hợp có cạnh sắc (ô cờ) + dải màu mượt, để lộ lỗi làm tròn/biên khi so CPU với GPU.
pub fn synth_image(w: u32, h: u32, variant: u32) -> Result<Frame, Error> {
    let mut data = Vec::with_capacity(w as usize * h as usize * 4);
    for y in 0..h {
        for x in 0..w {
            let checker = (x / 48 + y / 48) % 2;
            let r = (x as u64 * 255 / w.max(1) as u64) as u32;
            let g = (y as u64 * 255 / h.max(1) as u64) as u32;
            let b = 40 + checker * 170;
            let (r, g, b) = match variant % 3 {
                0 => (r, g, b),
                1 => (g, b, r),
                _ => (b, r, g),
            };
            data.extend_from_slice(&[r as u8, g as u8, b as u8, 255]);
        }
    }
    Frame::from_rgba(w, h, data)
}

fn srt(secs: f64) -> String {
    let t = |s: f64| {
        let ms = (s * 1000.0).round() as u64;
        format!("{:02}:{:02}:{:02},{:03}", ms / 3_600_000, ms / 60_000 % 60, ms / 1000 % 60, ms % 1000)
    };
    let words = ["Xin chào các bạn", "đây là bài đo tốc độ", "dựng video tự động"];
    let step = secs / words.len() as f64;
    words.iter().enumerate().map(|(i, w)| format!("{}\n{} --> {}\n{w}\n", i + 1, t(i as f64 * step), t((i + 1) as f64 * step - 0.05))).collect::<Vec<_>>().join("\n")
}

#[cfg(windows)]
fn make_clip(path: &Path) -> Result<(), Error> {
    use nz_core::{VideoOptions, VideoWriter};
    // Clip nhỏ hơn khung đích (720x1280 H.264): đúng trường hợp thực tế phải co giãn khi dựng.
    let (cw, ch) = (720u32, 1280u32);
    let opts = VideoOptions { width: cw, height: ch, fps: Rational::new(30, 1)?, video_bitrate_kbps: 4000, audio_bitrate_kbps: 128 };
    let mut w: Box<dyn VideoWriter> = Box::new(nz_videoio_mf::MfVideoWriter::create(path, opts, false)?);
    let frames: Vec<Frame> = (0..3).map(|v| synth_image(cw, ch, v)).collect::<Result<_, _>>()?;
    for i in 0..(30 * 3) {
        w.write_frame(&frames[(i / 10) % 3])?;
    }
    w.finish()
}

#[cfg(not(windows))]
fn make_clip(_path: &Path) -> Result<(), Error> {
    Err(Error::unsupported("tạo clip video chỉ có trên Windows (Media Foundation)"))
}

/// Ghi ảnh, phụ đề, (clip) và file timeline `<tên>.json` của kịch bản vào `dir`; trả về đường dẫn file timeline.
pub fn write_assets(s: &Scenario, dir: &Path) -> Result<std::path::PathBuf, Error> {
    std::fs::create_dir_all(dir)?;
    nz_image::save_png(&synth_image(s.width, s.height, 0)?, dir.join("a.png"))?;
    nz_image::save_png(&synth_image(s.width, s.height, 1)?, dir.join("b.png"))?;
    std::fs::write(dir.join("phu_de.srt"), srt(2.4))?;
    let clip = if s.with_clip {
        make_clip(&dir.join("clip.mp4"))?;
        r#",
    { "video": "clip.mp4", "from": 0.2, "duration": 1.0, "transition_in": { "type": "fade", "duration": 0.4 } }"#
    } else {
        ""
    };
    let spec = format!(
        r##"{{
  "name": "bench-{name}",
  "output": "out.mp4",
  "video": {{ "width": {w}, "height": {h}, "fps": {fps}, "video_bitrate_kbps": {kbps}, "background": "blur" }},
  "scenes": [
    {{ "image": "a.png", "duration": 1.0, "fit": "cover",
      "effects": [ {{ "op": "color", "preset": "comic_vibrant" }}, {{ "op": "vignette", "strength": 0.4 }}, {{ "op": "ken_burns", "end_scale": 1.2 }}, {{ "op": "fade_in", "duration": 0.2 }} ] }},
    {{ "image": "b.png", "duration": 1.4, "fit": "contain",
      "transition_in": {{ "type": "slide_left", "duration": 0.4 }},
      "effects": [ {{ "op": "camera_shake", "start": 0.2, "duration": 0.4, "amplitude_px": 14 }} ] }}{clip}
  ],
  "captions": {{ "srt": "phu_de.srt", "font": "Arial", "size_px": {size}, "karaoke": true, "backdrop": true }}
}}"##,
        name = s.name,
        w = s.width,
        h = s.height,
        fps = s.fps,
        kbps = if s.width >= 3000 { 20000 } else { 6000 },
        size = (s.height / 32).clamp(8, 400),
    );
    let path = dir.join(format!("{}.json", s.name));
    std::fs::write(&path, spec)?;
    Ok(path)
}

/// Đo một kịch bản. `max_frames`: chỉ đo tối đa chừng này khung đầu (`None` = cả timeline).
pub fn run_scenario(
    s: &Scenario,
    opts: &RenderOptions,
    max_frames: Option<u64>,
    encode: bool,
    dir: &Path,
) -> Result<BenchResult, RecipeError> {
    let spec_path = write_assets(s, dir)?;
    let text = std::fs::read_to_string(&spec_path).map_err(Error::from)?;
    let reg = Registry::builtin();
    let (tl, _) = load(&text, dir, &reg).map_err(RecipeError::Invalid)?;
    let fps = Rational::new(s.fps, 1)?;
    let total = crate::frame_count(tl.visual_duration_us(), fps);
    let n = max_frames.map_or(total, |m| m.clamp(1, total));
    let first = if s.with_clip { total - n } else { 0 };
    let gpu = crate::backend::resolve_gpu(&tl, opts)?; // `--backend gpu` mà không có GPU: lỗi rõ ràng

    let mut src = open_source(&tl, dir, opts)?;
    // Khung đầu làm nóng (nạp font, dựng lớp chữ, giải mã từ keyframe) nên không tính vào số đo.
    src.render_at(fps.frame_time(first), first)?;
    let (mut sum, mut max) = (0.0f64, 0.0f64);
    for i in first..first + n {
        let t0 = Instant::now();
        src.render_at(fps.frame_time(i), i)?;
        let ms = t0.elapsed().as_secs_f64() * 1000.0;
        sum += ms;
        max = max.max(ms);
    }
    let ms_per_frame = sum / n as f64;
    let render_fps = 1000.0 / ms_per_frame.max(1e-6);
    let backend = src.backend_name().to_string();
    let adapter = src.adapter_name();
    drop(src);

    let (encode_total_s, encode_fps, encode_frames, encoder) = if encode {
        let out = dir.join("out.mp4");
        let writer = crate::open_writer(&tl, &out, gpu)?;
        let t0 = Instant::now();
        let rep = render_video_with(&tl, dir, &reg, writer, opts, &mut |_, _| {})?;
        let secs = t0.elapsed().as_secs_f64();
        (Some(secs), Some(rep.frames as f64 / secs), Some(rep.frames), rep.encoder)
    } else {
        (None, None, None, None)
    };

    Ok(BenchResult {
        scenario: s.name.to_string(),
        requested: opts.backend.as_str().to_string(),
        backend,
        width: s.width,
        height: s.height,
        fps: s.fps,
        frames: n,
        first_frame: first,
        adapter,
        ms_per_frame,
        max_ms: max,
        render_fps,
        realtime: render_fps >= s.fps as f64,
        encode_total_s,
        encode_fps,
        encode_frames,
        encoder,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn synth_image_has_sharp_edges_and_is_deterministic() {
        let a = synth_image(100, 100, 0).unwrap();
        assert_eq!(a.data(), synth_image(100, 100, 0).unwrap().data());
        assert_ne!(a.data(), synth_image(100, 100, 1).unwrap().data());
        let (p0, p1) = (a.pixel(47, 0).unwrap(), a.pixel(48, 0).unwrap());
        assert!(p1.b.abs_diff(p0.b) >= 100, "cạnh ô cờ phải sắc: {p0:?} {p1:?}");
    }

    #[test]
    fn srt_is_valid_and_covers_the_range() {
        let t = srt(2.4);
        assert!(t.starts_with("1\n00:00:00,000 --> 00:00:00,750\n"), "{t}");
        assert!(t.contains("3\n00:00:01,600 --> 00:00:02,350\n"), "{t}");
    }

    #[test]
    fn scenarios_are_the_four_from_the_acceptance_plan() {
        let names: Vec<_> = SCENARIOS.iter().map(|s| s.name).collect();
        assert_eq!(names, ["1080x1920-anh", "1080x1920-clip", "3840x2160@30-anh", "3840x2160@60-anh"]);
        assert!(scenario("3840x2160@60-anh").is_some() && scenario("khong-co").is_none());
    }

    #[test]
    fn small_scenario_runs_and_matches_its_own_spec() {
        let d = std::env::temp_dir().join(format!("nz_bench_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        let s = Scenario { name: "nho", width: 160, height: 120, fps: 10, with_clip: false };
        let r = run_scenario(&s, &RenderOptions::default(), Some(8), false, &d).unwrap();
        assert_eq!((r.backend.as_str(), r.requested.as_str(), r.frames), ("cpu", "auto", 8));
        assert!(r.ms_per_frame > 0.0 && r.max_ms >= r.ms_per_frame && r.render_fps > 0.0);
        assert!(r.encode_fps.is_none());
        // File timeline sinh ra dùng lại được bằng `nzm run`/`dry-run`.
        let again = crate::run_file(d.join("nho.json"), &Registry::builtin(), false, &mut |_, _| {}).unwrap();
        assert_eq!(again.backend, "cpu");
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn gpu_backend_is_an_error_not_a_silent_cpu_run() {
        let d = std::env::temp_dir().join(format!("nz_bench_gpu_{}", std::process::id()));
        let s = Scenario { name: "nho", width: 64, height: 48, fps: 10, with_clip: false };
        let opts = RenderOptions { backend: crate::Backend::Gpu, gpu: Some(99) };
        assert!(run_scenario(&s, &opts, Some(2), false, &d).is_err());
        let _ = std::fs::remove_dir_all(&d);
    }
}
