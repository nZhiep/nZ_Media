//! Đọc recipe JSON và kiểm lỗi. Nguyên tắc: báo MỌI vấn đề trong một lần, mỗi vấn đề có đường dẫn
//! chính xác và gợi ý sửa — để AI viết sai cũng tự sửa được trong một vòng.

use crate::issue::{suggest, Issue};
use crate::registry::Registry;
use crate::spec::{OpSpec, Status};
use serde_json::{Map, Value};

#[derive(Clone, Debug, PartialEq)]
pub struct Step {
    /// Rỗng nếu bước này sai cấu trúc (đã có `Issue` ghi lại); giữ chỗ để chỉ số trong đường dẫn khớp bản gốc.
    pub op: String,
    pub params: Map<String, Value>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Recipe {
    pub input: Option<String>,
    pub output: Option<String>,
    pub pipeline: Vec<Step>,
}

/// Tham số đã điền mặc định, đã được `validate` xác nhận hợp lệ.
#[derive(Clone, Debug)]
pub struct Params(Map<String, Value>);

impl Params {
    pub fn f64(&self, name: &str) -> f64 {
        self.0.get(name).and_then(Value::as_f64).unwrap_or_default()
    }

    pub fn i64(&self, name: &str) -> i64 {
        self.0.get(name).and_then(Value::as_i64).unwrap_or_default()
    }

    pub fn bool(&self, name: &str) -> bool {
        self.0.get(name).and_then(Value::as_bool).unwrap_or_default()
    }

    pub fn str(&self, name: &str) -> &str {
        self.0.get(name).and_then(Value::as_str).unwrap_or_default()
    }
}

impl Step {
    /// Điền mặc định cho tham số vắng mặt.
    pub fn resolve(&self, spec: &OpSpec) -> Params {
        let mut m = self.params.clone();
        for p in &spec.params {
            if !m.contains_key(&p.name) {
                if let Some(d) = &p.default {
                    m.insert(p.name.clone(), d.clone());
                }
            }
        }
        Params(m)
    }
}

const TOP_KEYS: &[&str] = &["$schema", "name", "note", "input", "output", "pipeline"];

fn unknown_key_message(key: &str, known: &[&str]) -> String {
    match suggest(key, known.iter().copied()) {
        Some(h) => format!("khóa lạ `{key}` — ý bạn là `{h}`?"),
        None => format!("khóa lạ `{key}`; hợp lệ: {}", known.join(", ")),
    }
}

/// Đọc cấu trúc. `Err` chỉ khi không đọc nổi (JSON sai cú pháp hoặc gốc không phải object).
/// Còn lại luôn trả recipe "tốt nhất có thể" kèm các vấn đề cấu trúc đã gặp.
pub fn parse(text: &str) -> Result<(Recipe, Vec<Issue>), Vec<Issue>> {
    // PowerShell 5.1 và Notepad ghi UTF-8 kèm BOM; serde_json không chấp nhận BOM.
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let v: Value = serde_json::from_str(text)
        .map_err(|e| vec![Issue::error("$", format!("JSON sai cú pháp (dòng {}, cột {}): {e}", e.line(), e.column()))])?;
    let obj = v.as_object().ok_or_else(|| vec![Issue::error("$", "recipe phải là một object JSON {...}")])?;

    let mut issues = Vec::new();
    for k in obj.keys() {
        if !TOP_KEYS.contains(&k.as_str()) {
            issues.push(Issue::error(k.as_str(), unknown_key_message(k, TOP_KEYS)));
        }
    }

    let mut string_field = |key: &str| -> Option<String> {
        match obj.get(key) {
            None => None,
            Some(Value::String(s)) => Some(s.clone()),
            Some(other) => {
                issues.push(Issue::error(key, format!("phải là chuỗi, nhận {other}")));
                None
            }
        }
    };
    let input = string_field("input");
    let output = string_field("output");

    let mut pipeline = Vec::new();
    match obj.get("pipeline") {
        None => issues.push(Issue::error("pipeline", "thiếu `pipeline` (mảng các bước)")),
        Some(Value::Array(items)) => {
            for (i, item) in items.iter().enumerate() {
                let path = format!("pipeline[{i}]");
                let Some(step) = item.as_object() else {
                    issues.push(Issue::error(path, "mỗi bước phải là object {\"op\": ..., ...}"));
                    pipeline.push(Step { op: String::new(), params: Map::new() });
                    continue;
                };
                let op = match step.get("op") {
                    Some(Value::String(s)) if !s.is_empty() => s.clone(),
                    Some(_) => {
                        issues.push(Issue::error(format!("{path}.op"), "`op` phải là chuỗi tên op"));
                        String::new()
                    }
                    None => {
                        issues.push(Issue::error(path.as_str(), "thiếu `op` (tên thao tác)"));
                        String::new()
                    }
                };
                let params = step.iter().filter(|(k, _)| k.as_str() != "op").map(|(k, v)| (k.clone(), v.clone())).collect();
                pipeline.push(Step { op, params });
            }
        }
        Some(other) => issues.push(Issue::error("pipeline", format!("phải là mảng, nhận {}", type_name(other)))),
    }

    Ok((Recipe { input, output, pipeline }, issues))
}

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

/// Kiểm ngữ nghĩa theo sổ đăng ký op. Trả cả lỗi lẫn cảnh báo.
pub fn validate(recipe: &Recipe, reg: &Registry) -> Vec<Issue> {
    let mut issues = Vec::new();
    if recipe.input.is_none() {
        issues.push(Issue::error("input", "thiếu `input` (file đầu vào)"));
    }
    if recipe.pipeline.is_empty() {
        issues.push(Issue::warning("pipeline", "pipeline rỗng: chỉ chép input sang output"));
    }

    for (i, step) in recipe.pipeline.iter().enumerate() {
        if step.op.is_empty() {
            continue; // đã báo ở bước `parse`
        }
        let path = format!("pipeline[{i}]");
        let Some(spec) = reg.get(&step.op) else {
            let msg = match suggest(&step.op, reg.names()) {
                Some(h) => format!("op `{}` không tồn tại — ý bạn là `{h}`?", step.op),
                None => format!("op `{}` không tồn tại; có: {}", step.op, reg.names().collect::<Vec<_>>().join(", ")),
            };
            issues.push(Issue::error(format!("{path}.op"), msg));
            continue;
        };
        if spec.status == Status::Planned {
            issues.push(Issue::warning(format!("{path}.op"), format!("op `{}` đã khai báo nhưng chưa có bộ thực thi", spec.name)));
        }

        let known: Vec<&str> = spec.params.iter().map(|p| p.name.as_str()).collect();
        for key in step.params.keys() {
            if spec.find_param(key).is_none() {
                let msg = match suggest(key, known.iter().copied()) {
                    Some(h) => format!("tham số lạ `{key}` — ý bạn là `{h}`?"),
                    None if known.is_empty() => format!("op `{}` không có tham số nào", spec.name),
                    None => format!("tham số lạ `{key}`; hợp lệ: {}", known.join(", ")),
                };
                issues.push(Issue::error(format!("{path}.{key}"), msg));
            }
        }
        for p in &spec.params {
            match step.params.get(&p.name) {
                Some(v) => {
                    if let Err(e) = p.check(v) {
                        issues.push(Issue::error(format!("{path}.{}", p.name), e));
                    }
                }
                None if p.required => {
                    issues.push(Issue::error(format!("{path}.{}", p.name), format!("thiếu tham số bắt buộc `{}`: {}", p.name, p.doc)));
                }
                None => {}
            }
        }
    }
    issues
}

/// Kết quả nạp thành công: recipe hợp lệ + các cảnh báo (nếu có).
#[derive(Clone, Debug)]
pub struct Loaded {
    pub recipe: Recipe,
    pub warnings: Vec<Issue>,
}

/// `parse` + `validate`. `Err` chứa mọi lỗi (và cả cảnh báo) khi có ít nhất một lỗi.
pub fn load(text: &str, reg: &Registry) -> Result<Loaded, Vec<Issue>> {
    let (recipe, mut issues) = parse(text)?;
    issues.extend(validate(&recipe, reg));
    if issues.iter().any(Issue::is_error) {
        Err(issues)
    } else {
        Ok(Loaded { recipe, warnings: issues })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn reg() -> Registry {
        Registry::builtin()
    }

    fn errors(text: &str) -> Vec<Issue> {
        load(text, &reg()).unwrap_err().into_iter().filter(Issue::is_error).collect()
    }

    fn has(issues: &[Issue], path: &str, needle: &str) -> bool {
        issues.iter().any(|i| i.path == path && i.message.contains(needle))
    }

    #[test]
    fn design_example_recipe_is_valid_with_warnings() {
        // Recipe mẫu trong bản thiết kế ban đầu (bỏ đuôi .mp4 vì chưa có video).
        let text = r##"{
            "input": "raw.wav",
            "pipeline": [
                { "op": "crop", "ratio": "9:16" },
                { "op": "color", "preset": "comic_vibrant" },
                { "op": "caption_karaoke", "srt": "vi.srt", "font": "BeVietnamPro-Bold", "highlight": "#FFD700" },
                { "op": "audio_voice_polish", "trim_silence": true },
                { "op": "audio_bgm_ducking", "file": "bgm.wav", "duck_db": -14 }
            ],
            "output": "final.wav"
        }"##;
        let l = load(text, &reg()).unwrap();
        assert_eq!(l.recipe.pipeline.len(), 5);
        // 3 op ảnh/chữ chưa chạy được → 3 cảnh báo, không lỗi
        assert_eq!(l.warnings.len(), 3);
        assert!(l.warnings.iter().all(|w| !w.is_error()));
    }

    #[test]
    fn syntax_error_reports_line_and_column() {
        let e = load("{\n  \"input\": \"a.wav\",\n  \"pipeline\": [\n}", &reg()).unwrap_err();
        assert_eq!(e.len(), 1);
        assert!(e[0].message.contains("dòng 4"), "{}", e[0]);
    }

    #[test]
    fn utf8_bom_is_tolerated() {
        let text = "\u{feff}{ \"input\": \"a.wav\", \"pipeline\": [] }";
        assert!(load(text, &reg()).is_ok());
    }

    #[test]
    fn root_must_be_object() {
        let e = load("[1,2]", &reg()).unwrap_err();
        assert!(e[0].message.contains("object"));
    }

    #[test]
    fn collects_all_errors_at_once() {
        let e = errors(
            r#"{
            "inptu": "a.wav",
            "pipeline": [
                { "op": "audio_voice_polsh" },
                { "op": "audio_bgm_ducking", "duck_db": 5, "fil": "x.wav" },
                { "op": "audio_limiter", "ceiling_db": "cao" },
                { "ratio": "9:16" },
                "oops"
            ]
        }"#,
        );
        assert!(has(&e, "inptu", "ý bạn là `input`"), "{e:#?}");
        assert!(has(&e, "input", "thiếu"));
        assert!(has(&e, "pipeline[0].op", "ý bạn là `audio_voice_polish`"));
        assert!(has(&e, "pipeline[1].duck_db", "ngoài phạm vi"));
        assert!(has(&e, "pipeline[1].fil", "ý bạn là `file`"));
        assert!(has(&e, "pipeline[1].file", "thiếu tham số bắt buộc"));
        assert!(has(&e, "pipeline[2].ceiling_db", "phải là số"));
        assert!(has(&e, "pipeline[3]", "thiếu `op`"));
        assert!(has(&e, "pipeline[4]", "phải là object"));
    }

    #[test]
    fn missing_pipeline_and_wrong_types() {
        let e = errors(r#"{ "input": 5 }"#);
        assert!(has(&e, "input", "phải là chuỗi"));
        assert!(has(&e, "pipeline", "thiếu `pipeline`"));
        let e = errors(r#"{ "input": "a.wav", "pipeline": {} }"#);
        assert!(has(&e, "pipeline", "phải là mảng, nhận object"));
    }

    #[test]
    fn op_without_params_rejects_extras() {
        let e = errors(r#"{ "input": "a.wav", "pipeline": [ { "op": "audio_eq_voice", "gain": 3 } ] }"#);
        assert!(has(&e, "pipeline[0].gain", "không có tham số nào"));
    }

    #[test]
    fn empty_pipeline_is_only_a_warning() {
        let l = load(r#"{ "input": "a.wav", "pipeline": [] }"#, &reg()).unwrap();
        assert_eq!(l.warnings.len(), 1);
    }

    #[test]
    fn metadata_keys_are_allowed() {
        let text = r#"{ "$schema": "x", "name": "n", "note": "m", "input": "a.wav", "pipeline": [] }"#;
        assert!(load(text, &reg()).is_ok());
    }

    #[test]
    fn resolve_fills_defaults() {
        let l = load(r#"{ "input": "a.wav", "pipeline": [ { "op": "audio_bgm_ducking", "file": "b.wav", "duck_db": -20 } ] }"#, &reg()).unwrap();
        let r = reg();
        let step = &l.recipe.pipeline[0];
        let p = step.resolve(r.get(&step.op).unwrap());
        assert_eq!(p.f64("duck_db"), -20.0); // do người dùng đặt
        assert_eq!(p.f64("hold_ms"), 250.0); // mặc định
        assert!(p.bool("loop"));
        assert_eq!(p.str("file"), "b.wav");
    }
}
