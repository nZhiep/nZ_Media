//! Lỗi/cảnh báo của recipe: luôn kèm đường dẫn đến đúng chỗ sai (vd `pipeline[2].duck_db`)
//! để AI sửa được ngay mà không phải đoán.

use serde::Serialize;
use std::fmt;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Severity {
    Error,
    Warning,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Issue {
    pub severity: Severity,
    pub path: String,
    pub message: String,
}

impl Issue {
    pub fn error(path: impl Into<String>, message: impl Into<String>) -> Self {
        Issue { severity: Severity::Error, path: path.into(), message: message.into() }
    }

    pub fn warning(path: impl Into<String>, message: impl Into<String>) -> Self {
        Issue { severity: Severity::Warning, path: path.into(), message: message.into() }
    }

    pub fn is_error(&self) -> bool {
        self.severity == Severity::Error
    }
}

impl fmt::Display for Issue {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let tag = match self.severity {
            Severity::Error => "lỗi",
            Severity::Warning => "cảnh báo",
        };
        write!(f, "[{tag}] {}: {}", self.path, self.message)
    }
}

/// Lỗi khi chạy recipe.
#[derive(Debug)]
pub enum RecipeError {
    /// Recipe sai; chứa MỌI vấn đề tìm được trong một lần (không dừng ở lỗi đầu tiên).
    Invalid(Vec<Issue>),
    /// Lỗi lúc xử lý (đọc file, giải mã, ...).
    Exec(nz_core::Error),
}

impl fmt::Display for RecipeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            RecipeError::Invalid(v) => {
                for (i, issue) in v.iter().enumerate() {
                    if i > 0 {
                        writeln!(f)?;
                    }
                    write!(f, "{issue}")?;
                }
                Ok(())
            }
            RecipeError::Exec(e) => write!(f, "{e}"),
        }
    }
}

impl std::error::Error for RecipeError {}

impl From<nz_core::Error> for RecipeError {
    fn from(e: nz_core::Error) -> Self {
        RecipeError::Exec(e)
    }
}

/// Gợi ý tên gần đúng (sai chính tả ≤ 2 ký tự, hoặc là tiền tố).
pub fn suggest<'a>(word: &str, candidates: impl IntoIterator<Item = &'a str>) -> Option<&'a str> {
    let mut best: Option<(&str, usize)> = None;
    for c in candidates {
        let d = edit_distance(word, c);
        let close = d <= 2 || (word.len() >= 3 && c.starts_with(word));
        if close && best.is_none_or(|(_, bd)| d < bd) {
            best = Some((c, d));
        }
    }
    best.map(|(c, _)| c)
}

fn edit_distance(a: &str, b: &str) -> usize {
    let (a, b): (Vec<char>, Vec<char>) = (a.chars().collect(), b.chars().collect());
    let mut prev: Vec<usize> = (0..=b.len()).collect();
    for (i, ca) in a.iter().enumerate() {
        let mut cur = vec![i + 1];
        for (j, cb) in b.iter().enumerate() {
            let cost = usize::from(ca != cb);
            cur.push((prev[j] + cost).min(prev[j + 1] + 1).min(cur[j] + 1));
        }
        prev = cur;
    }
    prev[b.len()]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn suggests_close_names() {
        let c = ["audio_voice_polish", "audio_bgm_ducking", "crop"];
        assert_eq!(suggest("audio_voice_polsh", c), Some("audio_voice_polish"));
        assert_eq!(suggest("crap", c), Some("crop"));
        assert_eq!(suggest("audio_bgm", c), Some("audio_bgm_ducking")); // tiền tố
        assert_eq!(suggest("hoan_toan_khac", c), None);
    }

    #[test]
    fn edit_distance_basics() {
        assert_eq!(edit_distance("abc", "abc"), 0);
        assert_eq!(edit_distance("abc", "abd"), 1);
        assert_eq!(edit_distance("", "ab"), 2);
    }
}
