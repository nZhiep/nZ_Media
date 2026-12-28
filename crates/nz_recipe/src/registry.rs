//! Sổ đăng ký op. Crate nào có op (ảnh, chữ, hiệu ứng, video) cũng tự `register` vào đây;
//! `builtin()` chỉ chứa các op âm thanh (chạy được) và vài op ảnh/chữ đã khai báo (`Planned`).

use crate::spec::{Domain, OpSpec, ParamKind, ParamSpec, Status};
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;

#[derive(Clone, Debug, Default)]
pub struct Registry {
    ops: BTreeMap<String, OpSpec>,
}

impl Registry {
    pub fn new() -> Self {
        Self::default()
    }

    /// Đăng ký (hoặc thay thế) một op. Ví dụ `nz_image` thay bản `Planned` của `crop` bằng bản thật.
    pub fn register(&mut self, spec: OpSpec) {
        self.ops.insert(spec.name.clone(), spec);
    }

    pub fn get(&self, name: &str) -> Option<&OpSpec> {
        self.ops.get(name)
    }

    pub fn names(&self) -> impl Iterator<Item = &str> {
        self.ops.keys().map(String::as_str)
    }

    pub fn len(&self) -> usize {
        self.ops.len()
    }

    pub fn is_empty(&self) -> bool {
        self.ops.is_empty()
    }

    pub fn iter(&self) -> impl Iterator<Item = &OpSpec> {
        self.ops.values()
    }

    /// Các op âm thanh đã chạy được + khai báo sẵn các op trong recipe mẫu của thiết kế.
    pub fn builtin() -> Self {
        let mut r = Registry::new();
        for s in builtin_audio_ops() {
            r.register(s);
        }
        for s in planned_ops() {
            r.register(s);
        }
        r
    }

    /// JSON Schema (draft-07) cho toàn bộ recipe — đưa cho AI để viết đúng ngay từ đầu.
    pub fn json_schema(&self) -> Value {
        let variants: Vec<Value> = self.ops.values().map(op_schema).collect();
        json!({
            "$schema": "http://json-schema.org/draft-07/schema#",
            "title": "nZ_Media recipe",
            "type": "object",
            "properties": {
                "$schema": { "type": "string" },
                "name": { "type": "string" },
                "note": { "type": "string" },
                "input": { "type": "string", "description": "File đầu vào (.wav/.mp3). Đường dẫn tương đối so với file recipe." },
                "output": { "type": "string", "description": "File đầu ra (.wav). Bỏ trống khi chỉ dry-run." },
                "pipeline": { "type": "array", "items": { "oneOf": variants } }
            },
            "required": ["input", "pipeline"],
            "additionalProperties": false
        })
    }

    /// Tài liệu dạng markdown: liệt kê op, tham số, mặc định.
    pub fn help(&self) -> String {
        let mut out = String::new();
        for s in self.ops.values() {
            let tag = if s.status == Status::Planned { " _(chưa chạy được)_" } else { "" };
            out.push_str(&format!("### `{}` [{}]{}\n{}\n", s.name, s.domain.name(), tag, s.doc));
            for p in &s.params {
                let req = if p.required { "bắt buộc".to_string() } else { format!("mặc định {}", p.default.clone().unwrap_or(Value::Null)) };
                out.push_str(&format!("- `{}` ({}, {}): {}\n", p.name, kind_label(&p.kind), req, p.doc));
            }
            out.push('\n');
        }
        out
    }
}

fn kind_label(k: &ParamKind) -> String {
    match k {
        ParamKind::Number { min, max } => format!("số {}", bounds(min.map(|v| v.to_string()), max.map(|v| v.to_string()))),
        ParamKind::Int { min, max } => format!("số nguyên {}", bounds(min.map(|v| v.to_string()), max.map(|v| v.to_string()))),
        ParamKind::Bool => "true/false".into(),
        ParamKind::Str => "chuỗi".into(),
        ParamKind::Choice(o) => format!("một trong {o:?}"),
        ParamKind::Color => "màu #RRGGBB".into(),
        ParamKind::Path => "đường dẫn".into(),
        ParamKind::Ratio => "tỉ lệ W:H".into(),
    }
}

fn bounds(min: Option<String>, max: Option<String>) -> String {
    match (min, max) {
        (Some(a), Some(b)) => format!("{a}..{b}"),
        (Some(a), None) => format!("≥{a}"),
        (None, Some(b)) => format!("≤{b}"),
        (None, None) => String::new(),
    }
}

fn param_schema(p: &ParamSpec) -> Value {
    let mut m = Map::new();
    match &p.kind {
        ParamKind::Number { min, max } => {
            m.insert("type".into(), json!("number"));
            if let Some(v) = min {
                m.insert("minimum".into(), json!(v));
            }
            if let Some(v) = max {
                m.insert("maximum".into(), json!(v));
            }
        }
        ParamKind::Int { min, max } => {
            m.insert("type".into(), json!("integer"));
            if let Some(v) = min {
                m.insert("minimum".into(), json!(v));
            }
            if let Some(v) = max {
                m.insert("maximum".into(), json!(v));
            }
        }
        ParamKind::Bool => {
            m.insert("type".into(), json!("boolean"));
        }
        ParamKind::Str | ParamKind::Path => {
            m.insert("type".into(), json!("string"));
            m.insert("minLength".into(), json!(1));
        }
        ParamKind::Choice(o) => {
            m.insert("type".into(), json!("string"));
            m.insert("enum".into(), json!(o));
        }
        ParamKind::Color => {
            m.insert("type".into(), json!("string"));
            m.insert("pattern".into(), json!("^#?[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$"));
        }
        ParamKind::Ratio => {
            m.insert("type".into(), json!("string"));
            m.insert("pattern".into(), json!("^[1-9][0-9]*:[1-9][0-9]*$"));
        }
    }
    if !p.doc.is_empty() {
        m.insert("description".into(), json!(p.doc));
    }
    if let Some(d) = &p.default {
        m.insert("default".into(), d.clone());
    }
    Value::Object(m)
}

fn op_schema(s: &OpSpec) -> Value {
    let mut props = Map::new();
    props.insert("op".into(), json!({ "const": s.name }));
    let mut required = vec![json!("op")];
    for p in &s.params {
        props.insert(p.name.clone(), param_schema(p));
        if p.required {
            required.push(json!(p.name));
        }
    }
    json!({
        "title": s.name,
        "description": s.doc,
        "type": "object",
        "properties": props,
        "required": required,
        "additionalProperties": false
    })
}

// ───────────────────────── op âm thanh (chạy được) ─────────────────────────

fn builtin_audio_ops() -> Vec<OpSpec> {
    let a = Domain::Audio;
    vec![
        OpSpec::new("audio_trim_silence", a, "Cắt khoảng lặng đầu/cuối và rút ngắn quãng nghỉ quá dài ở giữa, luôn chừa đệm để không cụt âm.")
            .param(ParamSpec::number("threshold_db", -90.0, 0.0).default(-50.0).doc("Dưới mức này (dBFS) coi là im lặng."))
            .param(ParamSpec::int("min_silence_ms", 0, 10_000).default(250).doc("Chỉ rút ngắn quãng lặng giữa dài ít nhất chừng này."))
            .param(ParamSpec::int("pad_ms", 0, 2_000).default(100).doc("Đệm giữ lại quanh tiếng ở đầu/cuối."))
            .param(ParamSpec::int("max_gap_ms", 0, 60_000).default(450).doc("Quãng lặng giữa dài hơn mức này bị rút còn mức này. 0 = giữ nguyên.")),
        OpSpec::new("audio_normalize_lufs", a, "Chuẩn hóa độ lớn theo LUFS (chỉ nhân hệ số).")
            .param(ParamSpec::number("target_lufs", -70.0, 0.0).default(-16.0).doc("Độ lớn đích. Podcast/video ngắn thường -16.")),
        OpSpec::new("audio_eq_voice", a, "EQ cho giọng đọc: cắt ù thấp, ấm trầm, rõ chữ, dịu âm xì."),
        OpSpec::new("audio_compress", a, "Compressor làm đều giọng.")
            .param(ParamSpec::number("threshold_db", -60.0, 0.0).default(-20.0).doc("Ngưỡng bắt đầu nén (dBFS)."))
            .param(ParamSpec::number("ratio", 1.0, 20.0).default(3.0).doc("Tỉ lệ nén N:1."))
            .param(ParamSpec::number("attack_ms", 0.1, 500.0).default(8.0))
            .param(ParamSpec::number("release_ms", 1.0, 2_000.0).default(140.0))
            .param(ParamSpec::number("knee_db", 0.0, 24.0).default(8.0).doc("Độ mềm quanh ngưỡng."))
            .param(ParamSpec::number("makeup_db", -12.0, 24.0).default(0.0)),
        OpSpec::new("audio_limiter", a, "Limiter đỉnh: đảm bảo không mẫu nào vượt trần.")
            .param(ParamSpec::number("ceiling_db", -20.0, 0.0).default(-1.5).doc("Trần đỉnh mẫu (dBFS). Mặc định -1.5 để chừa chỗ cho đỉnh vọt khi nén AAC.")),
        OpSpec::new("audio_voice_polish", a, "Chuỗi dựng sẵn cho giọng TTS: cắt lặng → EQ → compressor → LUFS → limiter.")
            .param(ParamSpec::boolean("trim_silence").default(true))
            .param(ParamSpec::boolean("eq").default(true))
            .param(ParamSpec::boolean("compress").default(true))
            .param(ParamSpec::number("target_lufs", -70.0, 0.0).default(-16.0))
            .param(ParamSpec::number("ceiling_db", -20.0, 0.0).default(-1.5)),
        OpSpec::new("audio_bgm_ducking", a, "Trộn nhạc nền vào giọng; nhạc tự hạ khi có tiếng nói (có nhìn trước và giữ). Có limiter sau trộn.")
            .param(ParamSpec::path("file").required().doc("File nhạc nền (.wav/.mp3)."))
            .param(ParamSpec::number("duck_db", -60.0, 0.0).default(-14.0).doc("Mức hạ nhạc khi có giọng."))
            .param(ParamSpec::number("threshold_db", -80.0, 0.0).default(-45.0).doc("Giọng trên mức này mới tính là đang nói."))
            .param(ParamSpec::number("attack_ms", 1.0, 2_000.0).default(60.0))
            .param(ParamSpec::number("release_ms", 1.0, 5_000.0).default(500.0))
            .param(ParamSpec::number("hold_ms", 0.0, 5_000.0).default(250.0).doc("Giữ nhạc ở mức hạ thêm sau tiếng cuối."))
            .param(ParamSpec::number("lookahead_ms", 0.0, 2_000.0).default(100.0).doc("Bắt đầu hạ sớm trước khi giọng vào."))
            .param(ParamSpec::number("bgm_gain_db", -60.0, 12.0).default(0.0).doc("Âm lượng nền chung của nhạc."))
            .param(ParamSpec::boolean("loop").default(true).doc("Lặp nhạc nếu ngắn hơn giọng."))
            .param(ParamSpec::number("ceiling_db", -20.0, 0.0).default(-1.5).doc("Trần đỉnh sau khi trộn.")),
    ]
}

// ───────────────── op ảnh/chữ khai báo sẵn (chưa chạy được) ─────────────────

/// Op ảnh/chữ/hiệu ứng khớp tham số thật của `nz_image`, `nz_text`, `nz_effects` và `nz_timeline`.
/// Đánh dấu `Planned` trong `nz_recipe::exec` (vốn chỉ chạy audio đơn); thực thi video/ảnh qua `nz_timeline`.
fn planned_ops() -> Vec<OpSpec> {
    vec![
        OpSpec::new("crop", Domain::Image, "Cắt khung theo tỉ lệ (không méo ảnh).")
            .planned()
            .param(ParamSpec::ratio("ratio").required().doc("Tỉ lệ cắt W:H, ví dụ \"9:16\" hoặc \"16:9\"."))
            .param(
                ParamSpec::choice("focus", &["center", "top", "bottom", "left", "right"])
                    .default("center")
                    .doc("Điểm neo khi cắt khung."),
            ),
        OpSpec::new("resize", Domain::Image, "Đổi kích thước khung bằng bộ lọc Lanczos.")
            .planned()
            .param(ParamSpec::int("width", 16, 8192).required().doc("Chiều rộng đích (px)."))
            .param(ParamSpec::int("height", 16, 8192).required().doc("Chiều cao đích (px)."))
            .param(ParamSpec::number("lanczos_a", 1.0, 5.0).default(3.0).doc("Bán kính bộ lọc Lanczos (mặc định 3.0 = Lanczos3).")),
        OpSpec::new("fit_canvas", Domain::Image, "Đặt ảnh vào khung đích (contain) kèm hậu cảnh mờ hoặc màu đơn.")
            .planned()
            .param(ParamSpec::int("width", 16, 8192).required().doc("Chiều rộng khung đích (px)."))
            .param(ParamSpec::int("height", 16, 8192).required().doc("Chiều cao khung đích (px)."))
            .param(ParamSpec::choice("background", &["blur", "solid"]).default("blur").doc("Kiểu hậu cảnh."))
            .param(ParamSpec::color("color").default("#000000").doc("Màu nền khi background = solid."))
            .param(ParamSpec::number("blur_radius", 1.0, 128.0).default(24.0).doc("Bán kính làm mờ hậu cảnh (px)."))
            .param(ParamSpec::number("dim", 0.0, 1.0).default(0.35).doc("Độ làm tối hậu cảnh mờ (0..1).")),
        OpSpec::new("color", Domain::Image, "Chỉnh màu theo preset dựng sẵn hoặc các tham số rời (khớp nz_timeline).")
            .planned()
            .param(
                ParamSpec::choice("preset", &["none", "comic_vibrant", "cinematic_warm", "cinematic_cool", "noir", "vivid_pop"])
                    .default("none")
                    .doc("Preset màu dựng sẵn; để \"none\" khi chỉnh tay."),
            )
            .param(ParamSpec::number("brightness", -1.0, 1.0).default(0.0).doc("Độ sáng (-1..1)."))
            .param(ParamSpec::number("contrast", -1.0, 2.0).default(0.0).doc("Độ tương phản (-1..2)."))
            .param(ParamSpec::number("saturation", 0.0, 3.0).default(1.0).doc("Độ bão hòa (0 = trắng đen, 1 = gốc)."))
            .param(ParamSpec::number("gamma", 0.1, 5.0).default(1.0).doc("Gamma (1.0 = gốc)."))
            .param(ParamSpec::number("temperature", -1.0, 1.0).default(0.0).doc("Nhiệt màu (>0 ấm, <0 lạnh).")),
        OpSpec::new("vignette", Domain::Image, "Làm tối bốn góc khung hình.")
            .planned()
            .param(ParamSpec::number("strength", 0.0, 1.0).default(0.35).doc("Độ mạnh ở góc ngoài."))
            .param(ParamSpec::number("softness", 0.05, 1.0).default(0.5).doc("Độ mềm chuyển tiếp vào tâm.")),
        OpSpec::new("blur", Domain::Image, "Làm mờ Gaussian nhanh (3-pass sliding box).")
            .planned()
            .param(ParamSpec::number("radius", 0.5, 64.0).default(8.0).doc("Bán kính mờ (px).")),
        OpSpec::new("caption_karaoke", Domain::Text, "Phụ đề tiếng Việt (cosmic-text GPOS) tô karaoke từng từ theo SRT.")
            .planned()
            .param(ParamSpec::path("srt").required().doc("Đường dẫn file phụ đề .srt."))
            .param(ParamSpec::string("font").required().doc("Tên font hệ thống hoặc đường dẫn file .ttf/.otf."))
            .param(ParamSpec::number("size_px", 8.0, 512.0).default(56.0).doc("Cỡ chữ (px)."))
            .param(ParamSpec::color("color").default("#FFFFFF").doc("Màu chữ cơ bản."))
            .param(ParamSpec::color("highlight").default("#FFD700").doc("Màu tô từ đã/đang đọc trong karaoke."))
            .param(ParamSpec::number("stroke_px", 0.0, 32.0).default(4.0).doc("Độ dày viền chữ (px)."))
            .param(ParamSpec::color("stroke_color").default("#000000").doc("Màu viền chữ."))
            .param(ParamSpec::boolean("shadow").default(true).doc("Bật bóng đổ sau chữ."))
            .param(ParamSpec::boolean("backdrop").default(true).doc("Bật hộp nền bo góc sau chữ."))
            .param(ParamSpec::number("y", 0.0, 1.0).default(0.86).doc("Vị trí dọc chuẩn hóa (0 = trên, 1 = dưới)."))
            .param(ParamSpec::number("max_width", 0.1, 1.0).default(0.86).doc("Bề rộng tối đa khối chữ theo tỉ lệ khung."))
            .param(
                ParamSpec::choice(
                    "anchor",
                    &["top_left", "top_center", "top_right", "middle_left", "center", "middle_right", "bottom_left", "bottom_center", "bottom_right"],
                )
                .default("bottom_center")
                .doc("Điểm neo của khối chữ."),
            ),
        OpSpec::new("ken_burns", Domain::Video, "Phóng to/thu nhỏ và lia máy mượt (zoom-pan).")
            .planned()
            .param(ParamSpec::number("start_scale", 0.2, 10.0).default(1.0).doc("Tỉ lệ phóng ban đầu."))
            .param(ParamSpec::number("end_scale", 0.2, 10.0).default(1.2).doc("Tỉ lệ phóng kết thúc."))
            .param(ParamSpec::number("from_x", 0.0, 1.0).default(0.5).doc("Tâm nhìn X ban đầu (0..1)."))
            .param(ParamSpec::number("from_y", 0.0, 1.0).default(0.5).doc("Tâm nhìn Y ban đầu (0..1)."))
            .param(ParamSpec::number("to_x", 0.0, 1.0).default(0.5).doc("Tâm nhìn X kết thúc (0..1)."))
            .param(ParamSpec::number("to_y", 0.0, 1.0).default(0.5).doc("Tâm nhìn Y kết thúc (0..1)."))
            .param(ParamSpec::number("start", 0.0, 36_000.0).default(0.0).doc("Giây bắt đầu trong cảnh."))
            .param(ParamSpec::number("duration", 0.05, 36_000.0).default(3.0).doc("Thời lượng hiệu ứng (giây).")),
        OpSpec::new("camera_shake", Domain::Video, "Rung khung hình giảm dần (kiểu va chạm truyện tranh).")
            .planned()
            .param(ParamSpec::number("amplitude_px", 0.0, 400.0).default(12.0).doc("Biên độ rung tối đa (px)."))
            .param(ParamSpec::number("start", 0.0, 36_000.0).default(0.0).doc("Giây bắt đầu trong cảnh."))
            .param(ParamSpec::number("duration", 0.05, 60.0).default(0.6).doc("Thời lượng rung (giây).")),
        OpSpec::new("fade_in", Domain::Video, "Mờ dần từ màu nền vào hình ở đầu cảnh.")
            .planned()
            .param(ParamSpec::number("duration", 0.05, 60.0).default(0.5).doc("Thời lượng (giây)."))
            .param(ParamSpec::color("color").default("#000000").doc("Màu nền xuất phát.")),
        OpSpec::new("fade_out", Domain::Video, "Mờ dần từ hình về màu nền ở cuối cảnh.")
            .planned()
            .param(ParamSpec::number("duration", 0.05, 60.0).default(0.5).doc("Thời lượng (giây)."))
            .param(ParamSpec::color("color").default("#000000").doc("Màu nền kết thúc.")),
    ]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_optional_param_has_a_valid_default() {
        for s in Registry::builtin().iter() {
            for p in &s.params {
                if p.required {
                    assert!(p.default.is_none(), "{}.{}: bắt buộc thì không có mặc định", s.name, p.name);
                } else {
                    let d = p.default.as_ref().unwrap_or_else(|| panic!("{}.{} thiếu mặc định", s.name, p.name));
                    p.check(d).unwrap_or_else(|e| panic!("mặc định của {}.{} không hợp lệ: {e}", s.name, p.name));
                }
            }
        }
    }

    #[test]
    fn op_names_and_param_names_are_unique() {
        let r = Registry::builtin();
        assert!(r.len() >= 10);
        for s in r.iter() {
            let mut names: Vec<&str> = s.params.iter().map(|p| p.name.as_str()).collect();
            let n = names.len();
            names.sort();
            names.dedup();
            assert_eq!(names.len(), n, "{} trùng tên tham số", s.name);
            assert!(!s.params.iter().any(|p| p.name == "op"), "{}: `op` là tên giữ chỗ", s.name);
        }
    }

    #[test]
    fn register_replaces_planned_op() {
        let mut r = Registry::builtin();
        assert_eq!(r.get("crop").unwrap().status, Status::Planned);
        r.register(OpSpec::new("crop", Domain::Image, "bản thật"));
        assert_eq!(r.get("crop").unwrap().status, Status::Ready);
    }

    #[test]
    fn schema_covers_all_ops() {
        let r = Registry::builtin();
        let s = r.json_schema();
        let variants = s["properties"]["pipeline"]["items"]["oneOf"].as_array().unwrap();
        assert_eq!(variants.len(), r.len());
        assert_eq!(s["required"], json!(["input", "pipeline"]));
        // op có tham số bắt buộc thì schema yêu cầu nó
        let duck = variants.iter().find(|v| v["title"] == "audio_bgm_ducking").unwrap();
        assert_eq!(duck["required"], json!(["op", "file"]));
        assert_eq!(duck["properties"]["duck_db"]["maximum"], json!(0.0));
        // schema tuần tự hóa được
        serde_json::to_string(&s).unwrap();
    }

    #[test]
    fn help_mentions_ops_and_defaults() {
        let h = Registry::builtin().help();
        assert!(h.contains("`audio_bgm_ducking`"));
        assert!(h.contains("mặc định -14"));
        assert!(h.contains("chưa chạy được"));
    }
}
