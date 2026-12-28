//! Mô tả một op và tham số của nó. Đây là NGUỒN SỰ THẬT DUY NHẤT: từ cùng một `OpSpec`
//! sinh ra kiểm lỗi, giá trị mặc định, JSON Schema và tài liệu cho AI.

use nz_core::Rgba;
use serde_json::Value;

#[derive(Clone, Debug, PartialEq)]
pub enum ParamKind {
    Number { min: Option<f64>, max: Option<f64> },
    Int { min: Option<i64>, max: Option<i64> },
    Bool,
    Str,
    Choice(Vec<String>),
    /// `#RRGGBB` hoặc `#RRGGBBAA`.
    Color,
    /// Đường dẫn file; tương đối so với thư mục chứa recipe.
    Path,
    /// Tỉ lệ khung `W:H`, vd `9:16`.
    Ratio,
}

#[derive(Clone, Debug)]
pub struct ParamSpec {
    pub name: String,
    pub kind: ParamKind,
    pub required: bool,
    /// Bắt buộc có nếu `required = false`.
    pub default: Option<Value>,
    pub doc: String,
}

impl ParamSpec {
    fn new(name: &str, kind: ParamKind) -> Self {
        ParamSpec { name: name.into(), kind, required: false, default: None, doc: String::new() }
    }

    pub fn number(name: &str, min: f64, max: f64) -> Self {
        Self::new(name, ParamKind::Number { min: Some(min), max: Some(max) })
    }

    pub fn int(name: &str, min: i64, max: i64) -> Self {
        Self::new(name, ParamKind::Int { min: Some(min), max: Some(max) })
    }

    pub fn boolean(name: &str) -> Self {
        Self::new(name, ParamKind::Bool)
    }

    pub fn string(name: &str) -> Self {
        Self::new(name, ParamKind::Str)
    }

    pub fn choice(name: &str, options: &[&str]) -> Self {
        Self::new(name, ParamKind::Choice(options.iter().map(|s| s.to_string()).collect()))
    }

    pub fn color(name: &str) -> Self {
        Self::new(name, ParamKind::Color)
    }

    pub fn path(name: &str) -> Self {
        Self::new(name, ParamKind::Path)
    }

    pub fn ratio(name: &str) -> Self {
        Self::new(name, ParamKind::Ratio)
    }

    pub fn required(mut self) -> Self {
        self.required = true;
        self
    }

    pub fn default(mut self, v: impl Into<Value>) -> Self {
        self.default = Some(v.into());
        self
    }

    pub fn doc(mut self, text: &str) -> Self {
        self.doc = text.into();
        self
    }

    /// Kiểm một giá trị JSON có hợp kiểu và trong phạm vi không. `Err` là câu giải thích cho người/AI.
    pub fn check(&self, v: &Value) -> Result<(), String> {
        match &self.kind {
            ParamKind::Number { min, max } => {
                let x = v.as_f64().ok_or_else(|| format!("phải là số, nhận {}", short(v)))?;
                range_check(x, *min, *max)
            }
            ParamKind::Int { min, max } => {
                let x = v.as_i64().ok_or_else(|| format!("phải là số nguyên, nhận {}", short(v)))?;
                range_check(x as f64, min.map(|m| m as f64), max.map(|m| m as f64))
            }
            ParamKind::Bool => v.as_bool().map(|_| ()).ok_or_else(|| format!("phải là true/false, nhận {}", short(v))),
            ParamKind::Str => match v.as_str() {
                Some(s) if !s.is_empty() => Ok(()),
                Some(_) => Err("chuỗi không được rỗng".into()),
                None => Err(format!("phải là chuỗi, nhận {}", short(v))),
            },
            ParamKind::Path => match v.as_str() {
                Some(s) if !s.trim().is_empty() => Ok(()),
                Some(_) => Err("đường dẫn không được rỗng".into()),
                None => Err(format!("phải là chuỗi đường dẫn, nhận {}", short(v))),
            },
            ParamKind::Choice(options) => {
                let s = v.as_str().ok_or_else(|| format!("phải là một trong {options:?}, nhận {}", short(v)))?;
                if options.iter().any(|o| o == s) {
                    Ok(())
                } else {
                    let hint = crate::issue::suggest(s, options.iter().map(String::as_str))
                        .map(|h| format!(" — ý bạn là \"{h}\"?"))
                        .unwrap_or_default();
                    Err(format!("\"{s}\" không hợp lệ; chọn một trong {options:?}{hint}"))
                }
            }
            ParamKind::Color => {
                let s = v.as_str().ok_or_else(|| format!("phải là chuỗi màu hex, nhận {}", short(v)))?;
                Rgba::from_hex(s).map(|_| ()).map_err(|_| format!("\"{s}\" không phải mã màu; dùng #RRGGBB hoặc #RRGGBBAA"))
            }
            ParamKind::Ratio => {
                let s = v.as_str().ok_or_else(|| format!("phải là chuỗi dạng \"9:16\", nhận {}", short(v)))?;
                let ok = s.split_once(':').is_some_and(|(a, b)| {
                    matches!((a.parse::<u32>(), b.parse::<u32>()), (Ok(a), Ok(b)) if a > 0 && b > 0)
                });
                if ok {
                    Ok(())
                } else {
                    Err(format!("\"{s}\" không phải tỉ lệ; dùng dạng \"9:16\""))
                }
            }
        }
    }
}

fn range_check(x: f64, min: Option<f64>, max: Option<f64>) -> Result<(), String> {
    if min.is_some_and(|m| x < m) || max.is_some_and(|m| x > m) {
        let lo = min.map_or("-∞".to_string(), |m| m.to_string());
        let hi = max.map_or("+∞".to_string(), |m| m.to_string());
        return Err(format!("{x} ngoài phạm vi [{lo}, {hi}]"));
    }
    Ok(())
}

/// Rút gọn giá trị để đưa vào thông báo lỗi.
fn short(v: &Value) -> String {
    let s = v.to_string();
    if s.chars().count() > 40 {
        format!("{}…", s.chars().take(40).collect::<String>())
    } else {
        s
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Domain {
    Audio,
    Image,
    Text,
    Video,
}

impl Domain {
    pub fn name(self) -> &'static str {
        match self {
            Domain::Audio => "audio",
            Domain::Image => "image",
            Domain::Text => "text",
            Domain::Video => "video",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Status {
    /// Có bộ thực thi, chạy được.
    Ready,
    /// Đã khai báo để recipe hợp lệ, nhưng chưa có bộ thực thi.
    Planned,
}

#[derive(Clone, Debug)]
pub struct OpSpec {
    pub name: String,
    pub domain: Domain,
    pub status: Status,
    pub doc: String,
    pub params: Vec<ParamSpec>,
}

impl OpSpec {
    pub fn new(name: &str, domain: Domain, doc: &str) -> Self {
        OpSpec { name: name.into(), domain, status: Status::Ready, doc: doc.into(), params: Vec::new() }
    }

    pub fn planned(mut self) -> Self {
        self.status = Status::Planned;
        self
    }

    pub fn param(mut self, p: ParamSpec) -> Self {
        self.params.push(p);
        self
    }

    pub fn find_param(&self, name: &str) -> Option<&ParamSpec> {
        self.params.iter().find(|p| p.name == name)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn number_range_and_type() {
        let p = ParamSpec::number("x", -10.0, 0.0);
        assert!(p.check(&json!(-3.5)).is_ok());
        assert!(p.check(&json!(-3)).is_ok());
        assert!(p.check(&json!(5)).unwrap_err().contains("ngoài phạm vi"));
        assert!(p.check(&json!("abc")).unwrap_err().contains("phải là số"));
    }

    #[test]
    fn int_rejects_fraction() {
        let p = ParamSpec::int("n", 0, 100);
        assert!(p.check(&json!(50)).is_ok());
        assert!(p.check(&json!(5.5)).unwrap_err().contains("số nguyên"));
        assert!(p.check(&json!(101)).is_err());
    }

    #[test]
    fn choice_suggests() {
        let p = ParamSpec::choice("m", &["fast", "slow"]);
        assert!(p.check(&json!("fast")).is_ok());
        let e = p.check(&json!("fsat")).unwrap_err();
        assert!(e.contains("ý bạn là \"fast\""), "{e}");
    }

    #[test]
    fn color_ratio_path_str() {
        assert!(ParamSpec::color("c").check(&json!("#FFD700")).is_ok());
        assert!(ParamSpec::color("c").check(&json!("vang")).is_err());
        assert!(ParamSpec::ratio("r").check(&json!("9:16")).is_ok());
        assert!(ParamSpec::ratio("r").check(&json!("9-16")).is_err());
        assert!(ParamSpec::ratio("r").check(&json!("0:16")).is_err());
        assert!(ParamSpec::path("p").check(&json!("")).is_err());
        assert!(ParamSpec::string("s").check(&json!(12)).is_err());
        assert!(ParamSpec::boolean("b").check(&json!("true")).is_err());
    }

    #[test]
    fn long_values_are_shortened() {
        let long = "x".repeat(200);
        let e = ParamSpec::number("x", 0.0, 1.0).check(&json!(long)).unwrap_err();
        assert!(e.len() < 120, "{e}");
    }
}
