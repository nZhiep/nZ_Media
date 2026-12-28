//! Đọc và kiểm lỗi spec timeline JSON. Cùng nguyên tắc với recipe: báo MỌI lỗi một lần, mỗi lỗi có
//! đường dẫn chính xác (`scenes[2].effects[0].strength`) và gợi ý sửa khi gõ nhầm tên.

use nz_audio::TrimOptions;
use nz_core::{Rational, Rgba};
use nz_image::ColorPreset;
use nz_recipe::{suggest, Issue, Registry, Step};
use serde_json::{json, Map, Value};

const TOP_KEYS: &[&str] = &[
    "$schema",
    "name",
    "note",
    "output",
    "video",
    "audio",
    "scenes",
    "captions",
    "erase_regions",
    "overlays",
    "animation",
];

#[derive(Clone, Debug, PartialEq)]
pub enum Background {
    /// Ảnh gốc phóng đầy, làm mờ và tối nhẹ làm nền (kiểu video dọc từ ảnh ngang).
    Blur,
    Solid(Rgba),
}

#[derive(Clone, Debug)]
pub struct VideoCfg {
    pub width: u32,
    pub height: u32,
    pub fps: Rational,
    pub video_bitrate_kbps: u32,
    pub audio_bitrate_kbps: u32,
    pub background: Background,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Fit {
    /// Cắt giữa cho đầy khung (không viền).
    Cover,
    /// Giữ nguyên toàn bộ ảnh, phần thừa là nền (`video.background`).
    Contain,
}

#[derive(Clone, Debug)]
pub enum Media {
    Image(String),
    /// `from` = giây bắt đầu lấy trong clip.
    Video { path: String, from: f64 },
}

#[derive(Clone, Debug)]
pub enum Effect {
    Color { preset: Option<ColorPreset>, brightness: f32, contrast: f32, saturation: f32, gamma: f32, temperature: f32 },
    Vignette { strength: f32, softness: f32 },
    Blur { radius: f32 },
    KenBurns { start_scale: f32, end_scale: f32, from: (f32, f32), to: (f32, f32), start: f64, duration: Option<f64> },
    CameraShake { amplitude_px: f32, start: f64, duration: f64 },
    FadeIn { duration: f64, color: Rgba },
    FadeOut { duration: f64, color: Rgba },
}

impl Effect {
    /// Hiệu ứng không đổi theo thời gian: với cảnh ảnh được tính một lần rồi dùng lại cho mọi khung.
    pub fn is_static(&self) -> bool {
        matches!(self, Effect::Color { .. } | Effect::Vignette { .. } | Effect::Blur { .. })
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TransitionKind {
    Fade,
    SlideLeft,
    SlideRight,
    SlideUp,
    SlideDown,
    ZoomIn,
    ZoomOut,
    Glitch,
}

pub const TRANSITION_NAMES: &[&str] =
    &["fade", "slide_left", "slide_right", "slide_up", "slide_down", "zoom_in", "zoom_out", "glitch"];

impl TransitionKind {
    pub fn from_name(s: &str) -> Option<Self> {
        Some(match s {
            "fade" => Self::Fade,
            "slide_left" => Self::SlideLeft,
            "slide_right" => Self::SlideRight,
            "slide_up" => Self::SlideUp,
            "slide_down" => Self::SlideDown,
            "zoom_in" => Self::ZoomIn,
            "zoom_out" => Self::ZoomOut,
            "glitch" => Self::Glitch,
            _ => return None,
        })
    }
}

#[derive(Clone, Copy, Debug)]
pub struct TransitionSpec {
    pub kind: TransitionKind,
    pub duration: f64,
}

#[derive(Clone, Debug)]
pub struct Scene {
    pub media: Media,
    pub duration: f64,
    pub fit: Fit,
    pub effects: Vec<Effect>,
    /// Chuyển từ cảnh trước vào cảnh này; hai cảnh chồng lên nhau đúng `duration` giây.
    pub transition_in: Option<TransitionSpec>,
}

/// Cắt lặng đồng bộ: giọng bị cắt thì hình, chữ và phụ đề cũng bị cắt theo cùng các đoạn đó (xem `jump.rs`).
#[derive(Clone, Debug)]
pub struct JumpCutCfg {
    pub options: TrimOptions,
    /// Ghi thêm bản SRT đã dịch mốc ra file này (tương đối so với file timeline). Cần có `captions`.
    pub srt_out: Option<String>,
}

#[derive(Clone, Debug)]
pub struct AudioCfg {
    /// Empty only for a clip timeline. File input remains compatible with A1–A3.
    pub voice: String,
    pub clips: Vec<DialogueClip>,
    pub pipeline: Vec<Step>,
    pub jump_cut: Option<JumpCutCfg>,
}

/// Điểm neo của khối phụ đề.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CaptionAnchor {
    /// Đáy-giữa của khối chữ nằm tại `(x, y)`; xuống dòng thì khối chữ mọc lên phía trên.
    Bottom,
    /// Tâm của khối chữ nằm tại `(x, y)`; xuống dòng thì khối chữ nở đều lên và xuống.
    Center,
}

#[derive(Clone, Debug)]
pub struct Captions {
    pub srt: String,
    pub font: String,
    pub size_px: f32,
    pub color: Rgba,
    pub highlight: Rgba,
    pub karaoke: bool,
    pub stroke_px: f32,
    /// Vị trí ngang (0 = trái, 1 = phải) của tâm khối chữ.
    pub x: f32,
    /// Vị trí dọc (0 = trên, 1 = dưới) của đáy khối chữ (`anchor = bottom`) hoặc của tâm khối chữ (`anchor = center`).
    pub y: f32,
    /// Điểm neo của khối chữ tại `(x, y)`: đáy-giữa hoặc tâm.
    pub anchor: CaptionAnchor,
    /// Bề rộng tối đa của khối chữ, theo tỉ lệ khung.
    pub max_width: f32,
    pub backdrop: bool,
}

/// Một vùng xóa chữ cứng theo khoảng thời gian `[start, end)` giây, dùng mặt nạ nét chữ `mask`
/// và mảnh nền sạch tùy chọn `clean_plate`.
#[derive(Clone, Debug)]
pub struct EraseRegion {
    pub start: f64,
    pub end: f64,
    pub x: i32,
    pub y: i32,
    pub w: Option<u32>,
    pub h: Option<u32>,
    pub mask: String,
    pub clean_plate: Option<String>,
    pub thr_lo: f32,
    pub thr_hi: f32,
}

/// Một mốc trên đường đi của lớp ảnh phủ: tại `t` giây, ảnh nằm ở góc trên trái `(x, y)` và co về `w x h` điểm ảnh.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct OverlayKey {
    pub t: f64,
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

/// Ảnh (logo/icon, có thể trong suốt) dán lên hình trong khoảng `[start, end)`, đi theo đường `keys`
/// (nội suy tuyến tính giữa các mốc; ngoài hai đầu giữ nguyên mốc đầu/cuối). Dùng để che vật chuyển động.
#[derive(Clone, Debug)]
pub struct Overlay {
    pub image: String,
    pub start: f64,
    pub end: f64,
    pub opacity: f32,
    pub keys: Vec<OverlayKey>,
}

#[derive(Clone, Debug)]
pub struct Timeline {
    pub name: Option<String>,
    pub output: Option<String>,
    pub video: VideoCfg,
    pub audio: Option<AudioCfg>,
    pub scenes: Vec<Scene>,
    pub captions: Option<Captions>,
    pub erase_regions: Vec<EraseRegion>,
    pub overlays: Vec<Overlay>,
    pub animation: Option<nz_animation::Animation>,
    pub debug_rig: bool,
    pub(crate) cache: Option<crate::cache::Session>,
}

/// Vị trí một cảnh trên trục thời gian (micro giây), đã trừ phần chồng của chuyển cảnh.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Slot {
    pub start_us: i64,
    pub end_us: i64,
}

impl Timeline {
    pub fn slots(&self) -> Vec<Slot> {
        let mut out: Vec<Slot> = Vec::with_capacity(self.scenes.len());
        for (i, s) in self.scenes.iter().enumerate() {
            let dur = secs_to_us(s.duration);
            let start = match (i, out.last()) {
                (0, _) | (_, None) => 0,
                (_, Some(prev)) => prev.end_us - s.transition_in.map_or(0, |t| secs_to_us(t.duration)),
            };
            out.push(Slot { start_us: start, end_us: start + dur });
        }
        out
    }

    /// Độ dài phần hình (giây), chưa tính âm thanh dài hơn.
    pub fn visual_duration_us(&self) -> i64 {
        self.slots().last().map_or(0, |s| s.end_us)
    }
}

pub fn secs_to_us(s: f64) -> i64 {
    (s * 1_000_000.0).round() as i64
}

// ───────────────────────── trợ giúp đọc JSON ─────────────────────────

fn type_name(v: &Value) -> &'static str {
    match v {
        Value::Null => "null",
        Value::Bool(_) => "boolean",
        Value::Number(_) => "number",
        Value::String(_) => "string",
        Value::Array(_) => "array",
        Value::Object(_) => "object",
    }
}

struct Obj<'a> {
    m: &'a Map<String, Value>,
    path: String,
    seen: Vec<&'static str>,
}

impl<'a> Obj<'a> {
    fn new(v: &'a Value, path: &str, issues: &mut Vec<Issue>) -> Option<Obj<'a>> {
        match v.as_object() {
            Some(m) => Some(Obj { m, path: path.to_string(), seen: Vec::new() }),
            None => {
                issues.push(Issue::error(path, format!("phải là object {{...}}, nhận {}", type_name(v))));
                None
            }
        }
    }

    fn p(&self, key: &str) -> String {
        if self.path.is_empty() {
            key.to_string()
        } else {
            format!("{}.{key}", self.path)
        }
    }

    fn get(&mut self, key: &'static str) -> Option<&'a Value> {
        self.seen.push(key);
        self.m.get(key)
    }

    fn num(&mut self, key: &'static str, range: (f64, f64), issues: &mut Vec<Issue>) -> Option<f64> {
        let v = self.get(key)?;
        match v.as_f64() {
            Some(x) if x.is_finite() && x >= range.0 && x <= range.1 => Some(x),
            Some(x) => {
                issues.push(Issue::error(self.p(key), format!("{x} nằm ngoài khoảng {}..={}", range.0, range.1)));
                None
            }
            None => {
                issues.push(Issue::error(self.p(key), format!("phải là số, nhận {}", type_name(v))));
                None
            }
        }
    }

    fn string(&mut self, key: &'static str, issues: &mut Vec<Issue>) -> Option<String> {
        let v = self.get(key)?;
        match v.as_str() {
            Some(s) => Some(s.to_string()),
            None => {
                issues.push(Issue::error(self.p(key), format!("phải là chuỗi, nhận {}", type_name(v))));
                None
            }
        }
    }

    fn boolean(&mut self, key: &'static str, issues: &mut Vec<Issue>) -> Option<bool> {
        let v = self.get(key)?;
        match v.as_bool() {
            Some(b) => Some(b),
            None => {
                issues.push(Issue::error(self.p(key), format!("phải là true/false, nhận {}", type_name(v))));
                None
            }
        }
    }

    fn color(&mut self, key: &'static str, issues: &mut Vec<Issue>) -> Option<Rgba> {
        let s = self.string(key, issues)?;
        match parse_color(&s) {
            Some(c) => Some(c),
            None => {
                issues.push(Issue::error(self.p(key), format!("màu `{s}` sai: dùng \"#RRGGBB\" hoặc \"#RRGGBBAA\"")));
                None
            }
        }
    }

    /// Báo mọi khóa chưa được hỏi tới (gõ nhầm tên), kèm gợi ý.
    fn finish(self, issues: &mut Vec<Issue>) {
        for k in self.m.keys() {
            if !self.seen.contains(&k.as_str()) {
                let msg = match suggest(k, self.seen.iter().copied()) {
                    Some(h) => format!("khóa lạ `{k}` — ý bạn là `{h}`?"),
                    None => format!("khóa lạ `{k}`; hợp lệ: {}", self.seen.join(", ")),
                };
                issues.push(Issue::error(self.p(k), msg));
            }
        }
    }
}

pub fn parse_color(s: &str) -> Option<Rgba> {
    let h = s.strip_prefix('#')?;
    if !(h.len() == 6 || h.len() == 8) || !h.is_ascii() {
        return None;
    }
    let b = |i: usize| u8::from_str_radix(&h[i..i + 2], 16).ok();
    Some(Rgba::new(b(0)?, b(2)?, b(4)?, if h.len() == 8 { b(6)? } else { 255 }))
}

// ───────────────────────── đọc từng phần ─────────────────────────

fn parse_video(v: Option<&Value>, issues: &mut Vec<Issue>) -> VideoCfg {
    let mut cfg = VideoCfg {
        width: 1080,
        height: 1920,
        fps: Rational { num: 30, den: 1 },
        video_bitrate_kbps: 6000,
        audio_bitrate_kbps: 128,
        background: Background::Blur,
    };
    let Some(v) = v else {
        return cfg;
    };
    let Some(mut o) = Obj::new(v, "video", issues) else {
        return cfg;
    };
    if let Some(w) = o.num("width", (16.0, 8192.0), issues) {
        cfg.width = w as u32;
    }
    if let Some(h) = o.num("height", (16.0, 8192.0), issues) {
        cfg.height = h as u32;
    }
    if !cfg.width.is_multiple_of(2) || !cfg.height.is_multiple_of(2) {
        issues.push(Issue::error("video", format!("H.264 cần width và height chẵn, nhận {}x{}", cfg.width, cfg.height)));
    }
    if let Some(f) = o.num("fps", (1.0, 120.0), issues) {
        // 29.97 / 23.976 → phân số chuẩn; còn lại coi là số nguyên.
        cfg.fps = if (f - 29.97).abs() < 0.005 {
            Rational { num: 30000, den: 1001 }
        } else if (f - 23.976).abs() < 0.005 {
            Rational { num: 24000, den: 1001 }
        } else if (f - 59.94).abs() < 0.005 {
            Rational { num: 60000, den: 1001 }
        } else if f.fract() == 0.0 {
            Rational { num: f as u32, den: 1 }
        } else {
            issues.push(Issue::error("video.fps", format!("{f} không phải fps chuẩn; dùng số nguyên, 23.976, 29.97 hoặc 59.94")));
            cfg.fps
        };
    }
    if let Some(b) = o.num("video_bitrate_kbps", (200.0, 100_000.0), issues) {
        cfg.video_bitrate_kbps = b as u32;
    }
    if let Some(b) = o.num("audio_bitrate_kbps", (96.0, 192.0), issues) {
        cfg.audio_bitrate_kbps = b as u32;
    }
    if let Some(s) = o.string("background", issues) {
        cfg.background = if s == "blur" {
            Background::Blur
        } else {
            match parse_color(&s) {
                Some(c) => Background::Solid(c),
                None => {
                    issues.push(Issue::error("video.background", format!("`{s}` sai: dùng \"blur\" hoặc màu \"#RRGGBB\"")));
                    Background::Blur
                }
            }
        };
    }
    o.finish(issues);
    cfg
}

fn parse_effect(v: &Value, path: &str, issues: &mut Vec<Issue>) -> Option<Effect> {
    const OPS: &[&str] = &["color", "vignette", "blur", "ken_burns", "camera_shake", "fade_in", "fade_out"];
    let mut o = Obj::new(v, path, issues)?;
    let op = match o.string("op", issues) {
        Some(s) => s,
        None => {
            if o.m.get("op").is_none() {
                issues.push(Issue::error(path, "thiếu `op` (tên hiệu ứng)"));
            }
            return None;
        }
    };
    let black = Rgba::new(0, 0, 0, 255);
    let e = match op.as_str() {
        "color" => {
            let preset = o.string("preset", issues).and_then(|s| match ColorPreset::from_name(&s) {
                Ok(p) => Some(p),
                Err(_) => {
                    issues.push(Issue::error(
                        format!("{path}.preset"),
                        format!("không có preset `{s}`; có: comic_vibrant, cinematic_warm, cinematic_cool, noir, vivid_pop"),
                    ));
                    None
                }
            });
            let brightness = o.num("brightness", (-1.0, 1.0), issues);
            let contrast = o.num("contrast", (-1.0, 2.0), issues);
            let saturation = o.num("saturation", (0.0, 3.0), issues);
            let gamma = o.num("gamma", (0.1, 5.0), issues);
            let temperature = o.num("temperature", (-1.0, 1.0), issues);
            if preset.is_some() && [brightness, contrast, saturation, gamma, temperature].iter().any(Option::is_some) {
                issues.push(Issue::error(path, "chọn `preset` HOẶC các tham số rời (brightness, contrast, ...), không dùng cả hai"));
            }
            Effect::Color {
                preset,
                brightness: brightness.unwrap_or(0.0) as f32,
                contrast: contrast.unwrap_or(0.0) as f32,
                saturation: saturation.unwrap_or(1.0) as f32,
                gamma: gamma.unwrap_or(1.0) as f32,
                temperature: temperature.unwrap_or(0.0) as f32,
            }
        }
        "vignette" => Effect::Vignette {
            strength: o.num("strength", (0.0, 1.0), issues).unwrap_or(0.35) as f32,
            softness: o.num("softness", (0.05, 1.0), issues).unwrap_or(0.5) as f32,
        },
        "blur" => Effect::Blur { radius: o.num("radius", (0.5, 64.0), issues).unwrap_or(8.0) as f32 },
        "ken_burns" => Effect::KenBurns {
            start_scale: o.num("start_scale", (0.2, 10.0), issues).unwrap_or(1.0) as f32,
            end_scale: o.num("end_scale", (0.2, 10.0), issues).unwrap_or(1.2) as f32,
            from: (
                o.num("from_x", (0.0, 1.0), issues).unwrap_or(0.5) as f32,
                o.num("from_y", (0.0, 1.0), issues).unwrap_or(0.5) as f32,
            ),
            to: (
                o.num("to_x", (0.0, 1.0), issues).unwrap_or(0.5) as f32,
                o.num("to_y", (0.0, 1.0), issues).unwrap_or(0.5) as f32,
            ),
            start: o.num("start", (0.0, 36_000.0), issues).unwrap_or(0.0),
            duration: o.num("duration", (0.05, 36_000.0), issues),
        },
        "camera_shake" => Effect::CameraShake {
            amplitude_px: o.num("amplitude_px", (0.0, 400.0), issues).unwrap_or(12.0) as f32,
            start: o.num("start", (0.0, 36_000.0), issues).unwrap_or(0.0),
            duration: o.num("duration", (0.05, 60.0), issues).unwrap_or(0.6),
        },
        "fade_in" | "fade_out" => {
            let duration = o.num("duration", (0.05, 60.0), issues).unwrap_or(0.5);
            let color = o.color("color", issues).unwrap_or(black);
            if op == "fade_in" {
                Effect::FadeIn { duration, color }
            } else {
                Effect::FadeOut { duration, color }
            }
        }
        other => {
            let msg = match suggest(other, OPS.iter().copied()) {
                Some(h) => format!("hiệu ứng `{other}` không tồn tại — ý bạn là `{h}`?"),
                None => format!("hiệu ứng `{other}` không tồn tại; có: {}", OPS.join(", ")),
            };
            issues.push(Issue::error(format!("{path}.op"), msg));
            return None;
        }
    };
    o.seen.push("op");
    o.finish(issues);
    Some(e)
}

fn parse_scene(v: &Value, i: usize, issues: &mut Vec<Issue>) -> Option<Scene> {
    let path = format!("scenes[{i}]");
    let mut o = Obj::new(v, &path, issues)?;
    let image = o.string("image", issues);
    let video = o.string("video", issues);
    let from = o.num("from", (0.0, 360_000.0), issues);
    let duration = o.num("duration", (0.1, 36_000.0), issues);
    let fit = o.string("fit", issues);
    let media = match (image, video) {
        (Some(p), None) => {
            if from.is_some() {
                issues.push(Issue::error(format!("{path}.from"), "`from` chỉ dùng cho cảnh `video`"));
            }
            Some(Media::Image(p))
        }
        (None, Some(p)) => Some(Media::Video { path: p, from: from.unwrap_or(0.0) }),
        (Some(_), Some(_)) => {
            issues.push(Issue::error(path.as_str(), "chọn `image` HOẶC `video`, không dùng cả hai"));
            None
        }
        (None, None) => {
            if o.m.get("image").is_none() && o.m.get("video").is_none() {
                issues.push(Issue::error(path.as_str(), "thiếu `image` hoặc `video`"));
            }
            None
        }
    };
    if duration.is_none() && o.m.get("duration").is_none() {
        issues.push(Issue::error(format!("{path}.duration"), "thiếu `duration` (giây)"));
    }
    let fit = match fit.as_deref() {
        None | Some("cover") => Fit::Cover,
        Some("contain") => Fit::Contain,
        Some(other) => {
            issues.push(Issue::error(format!("{path}.fit"), format!("`{other}` sai: dùng \"cover\" hoặc \"contain\"")));
            Fit::Cover
        }
    };

    let mut effects = Vec::new();
    match o.get("effects") {
        None => {}
        Some(Value::Array(items)) => {
            for (k, item) in items.iter().enumerate() {
                if let Some(e) = parse_effect(item, &format!("{path}.effects[{k}]"), issues) {
                    effects.push(e);
                }
            }
        }
        Some(other) => issues.push(Issue::error(format!("{path}.effects"), format!("phải là mảng, nhận {}", type_name(other)))),
    }

    let mut transition_in = None;
    if let Some(tv) = o.get("transition_in") {
        let tpath = format!("{path}.transition_in");
        if let Some(mut t) = Obj::new(tv, &tpath, issues) {
            let kind = t.string("type", issues);
            let dur = t.num("duration", (0.05, 30.0), issues).unwrap_or(0.5);
            let has_type = t.m.get("type").is_some();
            t.finish(issues);
            match kind {
                Some(k) => match TransitionKind::from_name(&k) {
                    Some(kind) => transition_in = Some(TransitionSpec { kind, duration: dur }),
                    None => {
                        let msg = match suggest(&k, TRANSITION_NAMES.iter().copied()) {
                            Some(h) => format!("chuyển cảnh `{k}` không tồn tại — ý bạn là `{h}`?"),
                            None => format!("chuyển cảnh `{k}` không tồn tại; có: {}", TRANSITION_NAMES.join(", ")),
                        };
                        issues.push(Issue::error(format!("{tpath}.type"), msg));
                    }
                },
                None => {
                    if !has_type {
                        issues.push(Issue::error(tpath, format!("thiếu `type`; có: {}", TRANSITION_NAMES.join(", "))));
                    }
                }
            }
        }
    }
    o.finish(issues);
    Some(Scene { media: media?, duration: duration?, fit, effects, transition_in })
}

#[derive(Clone, Debug, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DialogueClip {
    pub visemes: Option<String>,
    pub actor_id: String,
    pub file: String,
    pub start: f64,
}

fn parse_audio(v: &Value, reg: &Registry, issues: &mut Vec<Issue>) -> Option<AudioCfg> {
    let mut o = Obj::new(v, "audio", issues)?;
    let voice = o.string("voice", issues);
    let clips = match o.get("clips") {
        None => Vec::new(),
        Some(v) => {
            if voice.is_some() {
                issues.push(Issue::error("audio.clips", "chọn đúng một nguồn voice hoặc clips"));
            }
            match serde_json::from_value::<Vec<DialogueClip>>(v.clone()) {
                Ok(clips) if !clips.is_empty() => clips,
                Ok(_) => {
                    issues.push(Issue::error("audio.clips", "cần ít nhất một câu thoại"));
                    return None;
                }
                Err(e) => {
                    issues.push(Issue::error("audio.clips", e.to_string()));
                    return None;
                }
            }
        }
    };
    let pipeline_v = o.get("pipeline");
    let jump_v = o.get("jump_cut");
    o.finish(issues);
    let jump_cut = jump_v.and_then(|v| parse_jump_cut(v, issues));
    let voice = match voice {
        Some(v) => v,
        None if !clips.is_empty() => String::new(),
        None => {
            issues.push(Issue::error("audio.voice", "thiếu `voice` (file giọng .wav/.mp3) hoặc `clips`"));
            return None;
        }
    };
    // Dùng đúng bộ đọc/kiểm của recipe để lỗi âm thanh có cùng chất lượng thông báo.
    let input = clips.first().map_or(voice.as_str(), |clip| clip.file.as_str());
    let synthetic = json!({ "input": input, "pipeline": pipeline_v.cloned().unwrap_or_else(|| json!([])) });
    let remap = |mut i: Issue| {
        i.path = i.path.replacen("pipeline", "audio.pipeline", 1).replacen("input", "audio.voice", 1);
        i
    };
    let (mut recipe, parse_issues) = match nz_recipe::parse(&synthetic.to_string()) {
        Ok(x) => x,
        Err(e) => {
            issues.extend(e.into_iter().map(remap));
            return None;
        }
    };
    issues.extend(parse_issues.into_iter().map(remap));
    issues.extend(nz_recipe::validate(&recipe, reg).into_iter().filter(|i| i.path != "pipeline").map(remap));

    // Chính sách đồng bộ: cắt lặng làm âm thanh ngắn lại trong khi hình và phụ đề giữ nguyên → lệch.
    for (i, step) in recipe.pipeline.iter_mut().enumerate() {
        let p = format!("audio.pipeline[{i}]");
        match step.op.as_str() {
            "audio_trim_silence" => issues.push(Issue::error(
                format!("{p}.op"),
                "audio_trim_silence làm giọng ngắn hơn hình và lệch phụ đề; timeline không cho dùng. Dùng `audio.jump_cut` (cắt lặng kéo theo cả hình và phụ đề), hoặc cắt lặng trước bằng recipe riêng rồi dựng lại hình/phụ đề theo giọng đã cắt",
            )),
            "audio_voice_polish" => match step.params.get("trim_silence") {
                None => {
                    step.params.insert("trim_silence".into(), Value::Bool(false));
                }
                Some(Value::Bool(true)) => issues.push(Issue::error(
                    format!("{p}.trim_silence"),
                    "không bật trim_silence trong timeline: giọng sẽ ngắn hơn hình và lệch phụ đề (mặc định của timeline là false); muốn cắt lặng đồng bộ hãy dùng `audio.jump_cut`",
                )),
                _ => {}
            },
            _ => {}
        }
    }
    Some(AudioCfg { voice, clips, pipeline: recipe.pipeline, jump_cut })
}

/// `"jump_cut": true` (mặc định) hoặc `{ "threshold_db", "min_silence_ms", "pad_ms", "max_gap_ms", "srt_out" }`.
fn parse_jump_cut(v: &Value, issues: &mut Vec<Issue>) -> Option<JumpCutCfg> {
    let mut options = TrimOptions::default();
    let mut srt_out = None;
    match v {
        Value::Bool(false) => return None,
        Value::Bool(true) => {}
        Value::Object(_) => {
            let mut o = Obj::new(v, "audio.jump_cut", issues)?;
            if let Some(x) = o.num("threshold_db", (-90.0, -10.0), issues) {
                options.threshold_db = x as f32;
            }
            if let Some(x) = o.num("min_silence_ms", (20.0, 5000.0), issues) {
                options.min_silence_ms = x as u32;
            }
            if let Some(x) = o.num("pad_ms", (0.0, 1000.0), issues) {
                options.pad_ms = x as u32;
            }
            // `null` = không rút ngắn quãng nghỉ giữa câu (chỉ bỏ lặng đầu/cuối).
            if o.m.get("max_gap_ms").is_some_and(Value::is_null) {
                o.get("max_gap_ms");
                options.max_gap_ms = None;
            } else if let Some(x) = o.num("max_gap_ms", (0.0, 5000.0), issues) {
                options.max_gap_ms = Some(x as u32);
            }
            srt_out = o.string("srt_out", issues);
            o.finish(issues);
        }
        other => {
            issues.push(Issue::error("audio.jump_cut", format!("phải là true/false hoặc object {{...}}, nhận {}", type_name(other))));
            return None;
        }
    }
    if let Some(p) = &srt_out {
        if !p.to_ascii_lowercase().ends_with(".srt") {
            issues.push(Issue::error("audio.jump_cut.srt_out", format!("chỉ ghi được .srt, nhận `{p}`")));
        }
    }
    Some(JumpCutCfg { options, srt_out })
}

fn parse_captions(v: &Value, issues: &mut Vec<Issue>) -> Option<Captions> {
    let mut o = Obj::new(v, "captions", issues)?;
    let srt = o.string("srt", issues);
    let font = o.string("font", issues);
    let size = o.num("size_px", (8.0, 400.0), issues);
    let color = o.color("color", issues);
    let highlight = o.color("highlight", issues);
    let karaoke = o.boolean("karaoke", issues);
    let stroke = o.num("stroke_px", (0.0, 40.0), issues);
    let x = o.num("x", (0.0, 1.0), issues);
    let y = o.num("y", (0.0, 1.0), issues);
    let anchor_s = o.string("anchor", issues);
    let max_w = o.num("max_width", (0.1, 1.0), issues);
    let backdrop = o.boolean("backdrop", issues);
    o.finish(issues);
    let anchor = match anchor_s.as_deref().map(|a| a.trim().to_ascii_lowercase()) {
        None => CaptionAnchor::Bottom,
        Some(a) if a == "bottom" => CaptionAnchor::Bottom,
        Some(a) if a == "center" || a == "middle" => CaptionAnchor::Center,
        Some(other) => {
            issues.push(Issue::error("captions.anchor", format!("phải là `bottom` hoặc `center`, nhận `{other}`")));
            CaptionAnchor::Bottom
        }
    };
    let Some(srt) = srt else {
        issues.push(Issue::error("captions.srt", "thiếu `srt` (file phụ đề .srt)"));
        return None;
    };
    Some(Captions {
        srt,
        font: font.unwrap_or_else(|| "Arial".into()),
        size_px: size.unwrap_or(56.0) as f32,
        color: color.unwrap_or(Rgba::new(255, 255, 255, 255)),
        highlight: highlight.unwrap_or(Rgba::new(255, 215, 0, 255)),
        karaoke: karaoke.unwrap_or(false),
        stroke_px: stroke.unwrap_or(4.0) as f32,
        x: x.unwrap_or(0.5) as f32,
        y: y.unwrap_or(0.88) as f32,
        anchor,
        max_width: max_w.unwrap_or(0.9) as f32,
        backdrop: backdrop.unwrap_or(false),
    })
}

fn parse_erase_region(v: &Value, idx: usize, issues: &mut Vec<Issue>) -> Option<EraseRegion> {
    let p = format!("erase_regions[{idx}]");
    let mut o = Obj::new(v, &p, issues)?;
    let start = o.num("start", (0.0, 36_000.0), issues);
    let end = o.num("end", (0.0, 36_000.0), issues);
    let x = o.num("x", (-8192.0, 8192.0), issues);
    let y = o.num("y", (-8192.0, 8192.0), issues);
    let w = o.num("w", (2.0, 8192.0), issues).map(|v| v.round() as u32);
    let h = o.num("h", (2.0, 8192.0), issues).map(|v| v.round() as u32);
    let mask = o.string("mask", issues);
    let clean_plate = if o.m.get("clean_plate").is_some_and(Value::is_null) {
        o.get("clean_plate");
        None
    } else {
        o.string("clean_plate", issues).filter(|s| !s.trim().is_empty())
    };
    let thr_lo = o.num("thr_lo", (0.0, 10.0), issues).unwrap_or(0.020) as f32;
    let thr_hi = o.num("thr_hi", (0.0, 10.0), issues).unwrap_or(0.055) as f32;
    o.finish(issues);

    if start.is_none() {
        issues.push(Issue::error(format!("{p}.start"), "thiếu `start` (giây bắt đầu vùng xóa)"));
    }
    if end.is_none() {
        issues.push(Issue::error(format!("{p}.end"), "thiếu `end` (giây kết thúc vùng xóa)"));
    }
    if x.is_none() {
        issues.push(Issue::error(format!("{p}.x"), "thiếu `x` (tọa độ ngang vùng xóa)"));
    }
    if y.is_none() {
        issues.push(Issue::error(format!("{p}.y"), "thiếu `y` (tọa độ dọc vùng xóa)"));
    }
    if mask.is_none() {
        issues.push(Issue::error(format!("{p}.mask"), "thiếu `mask` (file ảnh mặt nạ nét chữ)"));
    }
    if let (Some(s), Some(e)) = (start, end) {
        if e <= s {
            issues.push(Issue::error(format!("{p}.end"), format!("`end` ({e}) phải lớn hơn `start` ({s})")));
            return None;
        }
    }
    if thr_hi < thr_lo {
        issues.push(Issue::error(
            format!("{p}.thr_hi"),
            format!("`thr_hi` ({thr_hi}) phải >= `thr_lo` ({thr_lo})"),
        ));
        return None;
    }

    Some(EraseRegion {
        start: start?,
        end: end?,
        x: x?.round() as i32,
        y: y?.round() as i32,
        w,
        h,
        mask: mask?,
        clean_plate,
        thr_lo,
        thr_hi,
    })
}

fn parse_overlay(v: &Value, idx: usize, issues: &mut Vec<Issue>) -> Option<Overlay> {
    let p = format!("overlays[{idx}]");
    let mut o = Obj::new(v, &p, issues)?;
    let image = o.string("image", issues);
    let start = o.num("start", (0.0, 36_000.0), issues);
    let end = o.num("end", (0.0, 36_000.0), issues);
    let opacity = o.num("opacity", (0.0, 1.0), issues).unwrap_or(1.0) as f32;
    let x = o.num("x", (-8192.0, 8192.0), issues);
    let y = o.num("y", (-8192.0, 8192.0), issues);
    let w = o.num("w", (2.0, 8192.0), issues);
    let h = o.num("h", (2.0, 8192.0), issues);
    let path = o.get("path");
    o.finish(issues);

    if image.is_none() {
        issues.push(Issue::error(format!("{p}.image"), "thiếu `image` (file ảnh logo/icon, nên là PNG có nền trong suốt)"));
    }
    let (Some(start), Some(end)) = (start, end) else {
        for (k, val) in [("start", start), ("end", end)] {
            if val.is_none() {
                issues.push(Issue::error(format!("{p}.{k}"), format!("thiếu `{k}` (giây)")));
            }
        }
        return None;
    };
    if end <= start {
        issues.push(Issue::error(format!("{p}.end"), format!("`end` ({end}) phải lớn hơn `start` ({start})")));
        return None;
    }

    let mut keys: Vec<OverlayKey> = Vec::new();
    match path {
        Some(Value::Array(items)) => {
            if x.is_some() || y.is_some() || w.is_some() || h.is_some() {
                issues.push(Issue::error(format!("{p}.path"), "dùng `path` HOẶC `x`,`y`,`w`,`h`, không dùng cả hai"));
                return None;
            }
            for (k, it) in items.iter().enumerate() {
                let kp = format!("{p}.path[{k}]");
                let nums: Option<Vec<f64>> = it.as_array().and_then(|a| a.iter().map(Value::as_f64).collect());
                match nums {
                    Some(n) if n.len() == 5 && n.iter().all(|v| v.is_finite()) => {
                        let key = OverlayKey { t: n[0], x: n[1], y: n[2], w: n[3], h: n[4] };
                        if key.w < 2.0 || key.h < 2.0 || key.w > 8192.0 || key.h > 8192.0 {
                            issues.push(Issue::error(kp, format!("`w`/`h` ({}x{}) phải trong 2..=8192", key.w, key.h)));
                        } else if keys.last().is_some_and(|prev| key.t <= prev.t) {
                            issues.push(Issue::error(kp, format!("thời điểm {} phải lớn hơn mốc trước", key.t)));
                        } else {
                            keys.push(key);
                        }
                    }
                    _ => issues.push(Issue::error(kp, "mỗi mốc phải là mảng 5 số [t, x, y, w, h]")),
                }
            }
            if keys.is_empty() && items.is_empty() {
                issues.push(Issue::error(format!("{p}.path"), "`path` cần ít nhất một mốc [t, x, y, w, h]"));
            }
        }
        Some(other) => {
            issues.push(Issue::error(format!("{p}.path"), format!("phải là mảng, nhận {}", type_name(other))));
            return None;
        }
        None => match (x, y, w, h) {
            (Some(x), Some(y), Some(w), Some(h)) => keys.push(OverlayKey { t: start, x, y, w, h }),
            _ => {
                issues.push(Issue::error(p.clone(), "cần `path` hoặc đủ bốn số `x`, `y`, `w`, `h`"));
                return None;
            }
        },
    }
    if keys.is_empty() {
        return None;
    }
    Some(Overlay { image: image?, start, end, opacity, keys })
}

/// Đọc spec. `Err` chứa mọi lỗi (và cả cảnh báo) khi có ít nhất một lỗi.
pub fn parse(text: &str, reg: &Registry) -> Result<(Timeline, Vec<Issue>), Vec<Issue>> {
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let v: Value = serde_json::from_str(text)
        .map_err(|e| vec![Issue::error("$", format!("JSON sai cú pháp (dòng {}, cột {}): {e}", e.line(), e.column()))])?;
    let Some(root) = v.as_object() else {
        return Err(vec![Issue::error("$", "timeline phải là một object JSON {...}")]);
    };
    let mut issues = Vec::new();
    for k in root.keys() {
        if !TOP_KEYS.contains(&k.as_str()) {
            let msg = match suggest(k, TOP_KEYS.iter().copied()) {
                Some(h) => format!("khóa lạ `{k}` — ý bạn là `{h}`?"),
                None => format!("khóa lạ `{k}`; hợp lệ: {}", TOP_KEYS.join(", ")),
            };
            issues.push(Issue::error(k.as_str(), msg));
        }
    }
    let str_key = |k: &str, issues: &mut Vec<Issue>| match root.get(k) {
        None => None,
        Some(Value::String(s)) => Some(s.clone()),
        Some(o) => {
            issues.push(Issue::error(k, format!("phải là chuỗi, nhận {}", type_name(o))));
            None
        }
    };
    let name = str_key("name", &mut issues);
    let output = str_key("output", &mut issues);
    let video = parse_video(root.get("video"), &mut issues);
    let audio = root.get("audio").and_then(|a| parse_audio(a, reg, &mut issues));

    let mut scenes = Vec::new();
    match root.get("scenes") {
        None => issues.push(Issue::error("scenes", "thiếu `scenes` (mảng các cảnh)")),
        Some(Value::Array(items)) if items.is_empty() => issues.push(Issue::error("scenes", "cần ít nhất một cảnh")),
        Some(Value::Array(items)) => {
            for (i, item) in items.iter().enumerate() {
                if let Some(s) = parse_scene(item, i, &mut issues) {
                    scenes.push(s);
                }
            }
        }
        Some(o) => issues.push(Issue::error("scenes", format!("phải là mảng, nhận {}", type_name(o)))),
    }
    let captions = root.get("captions").and_then(|c| parse_captions(c, &mut issues));
    let mut erase_regions = Vec::new();
    match root.get("erase_regions") {
        None | Some(Value::Null) => {}
        Some(Value::Array(items)) => {
            for (i, item) in items.iter().enumerate() {
                if let Some(er) = parse_erase_region(item, i, &mut issues) {
                    erase_regions.push(er);
                }
            }
        }
        Some(o) => issues.push(Issue::error("erase_regions", format!("phải là mảng, nhận {}", type_name(o)))),
    }
    let mut overlays = Vec::new();
    match root.get("overlays") {
        None | Some(Value::Null) => {}
        Some(Value::Array(items)) => {
            for (i, item) in items.iter().enumerate() {
                if let Some(ov) = parse_overlay(item, i, &mut issues) {
                    overlays.push(ov);
                }
            }
        }
        Some(o) => issues.push(Issue::error("overlays", format!("phải là mảng, nhận {}", type_name(o)))),
    }

    // Chuyển cảnh: phải ngắn hơn cả hai cảnh, và hai chuyển cảnh liền kề không chồng nhau.
    if scenes.len() == items_len(root.get("scenes")) {
        for (i, s) in scenes.iter().enumerate() {
            let Some(t) = s.transition_in else { continue };
            let p = format!("scenes[{i}].transition_in.duration");
            if i == 0 {
                issues.push(Issue::error(format!("scenes[{i}].transition_in"), "cảnh đầu tiên không có cảnh trước để chuyển vào; dùng hiệu ứng fade_in"));
                continue;
            }
            let prev = &scenes[i - 1];
            if t.duration >= prev.duration || t.duration >= s.duration {
                issues.push(Issue::error(p, format!("chuyển cảnh {}s phải ngắn hơn cả hai cảnh ({}s và {}s)", t.duration, prev.duration, s.duration)));
            }
            let next_t = scenes.get(i + 1).and_then(|n| n.transition_in).map_or(0.0, |n| n.duration);
            if t.duration + next_t > s.duration + 1e-9 {
                issues.push(Issue::error(
                    format!("scenes[{i}].duration"),
                    format!("cảnh {}s không đủ chứa chuyển cảnh vào ({}s) và chuyển cảnh ra ({}s)", s.duration, t.duration, next_t),
                ));
            }
        }
    }

    if audio.as_ref().and_then(|a| a.jump_cut.as_ref()).is_some_and(|j| j.srt_out.is_some()) && captions.is_none() {
        issues.push(Issue::error("audio.jump_cut.srt_out", "`srt_out` dịch mốc phụ đề nên cần có `captions.srt`"));
    }

    if issues.iter().any(Issue::is_error) {
        return Err(issues);
    }
    let mut tl = Timeline { name, output, video, audio, scenes, captions, erase_regions, overlays, animation: None, debug_rig: false, cache: None };
    if let Some(value) = root.get("animation") {
        let anim: nz_animation::Animation = serde_json::from_value(value.clone())
            .map_err(|e| vec![Issue::error("animation", e.to_string())])?;
        let errors = anim.validate(tl.visual_duration_us() as f64 / 1e6);
        if !errors.is_empty() {
            return Err(errors.into_iter().map(|(p,m)| Issue::error(format!("animation.{p}"),m)).collect());
        }
        if tl.audio.is_none() && anim.actors.iter().any(|a| a.lip_sync.is_some()) {
            return Err(vec![Issue::error("audio.voice", "lip_sync cần tệp giọng gốc")]);
        }
        let slots = tl.slots();
        for (i, actor) in anim.actors.iter().enumerate() {
            if let Some(scene) = actor.scene {
                if !slots.get(scene).is_some_and(|slot| {
                    secs_to_us(actor.start) >= slot.start_us && secs_to_us(actor.end) <= slot.end_us
                }) {
                    issues.push(Issue::error(format!("animation.actors[{i}].scene"),
                        "cảnh không tồn tại hoặc khoảng nhân vật vượt thời gian cảnh sau khi trừ chuyển cảnh"));
                }
            }
        }
        tl.animation = Some(anim);
    }
    if let Some(audio) = tl.audio.as_ref().filter(|a| !a.clips.is_empty()) {
        let actors = tl.animation.as_ref().map_or(&[][..], |a| a.actors.as_slice());
        for (i, actor) in actors.iter().enumerate() {
            if actor.lip_sync.is_some() {
                issues.push(Issue::error(format!("animation.actors[{i}].lip_sync"), "clips đã tự gán khẩu hình, bỏ lip_sync thủ công"));
            }
        }
        for (i, clip) in audio.clips.iter().enumerate() {
            let p = format!("audio.clips[{i}]");
            match actors.iter().find(|a| a.id == clip.actor_id) {
                None => issues.push(Issue::error(format!("{p}.actor_id"), "không có nhân vật này")),
                Some(a) if clip.start < a.start || clip.start >= a.end =>
                    issues.push(Issue::error(format!("{p}.start"), "mốc thoại nằm ngoài khoảng nhân vật")),
                _ => {}
            }
        }
    }
    if issues.iter().any(Issue::is_error) { return Err(issues); }
    Ok((tl, issues))
}

fn items_len(v: Option<&Value>) -> usize {
    v.and_then(Value::as_array).map_or(0, Vec::len)
}
