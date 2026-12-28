//! Kiểu lỗi chung cho mọi crate của nZ_Media.

use std::fmt;

pub type Result<T> = std::result::Result<T, Error>;

#[derive(Debug)]
pub enum Error {
    /// Lỗi đọc/ghi file.
    Io(std::io::Error),
    /// Định dạng ngoài phạm vi hỗ trợ (chỉ H.264/AAC/WAV/PNG/JPG). Báo gọn, không cố xử lý.
    Unsupported(String),
    /// Tham số sai. `field` là đường dẫn trường, ví dụ `pipeline[2].duck_db`.
    InvalidArg { field: String, reason: String },
    /// Lỗi giải mã dữ liệu đầu vào.
    Decode(String),
    /// Lỗi mã hóa dữ liệu đầu ra.
    Encode(String),
    /// Lỗi khác.
    Other(String),
}

impl Error {
    pub fn unsupported(what: impl Into<String>) -> Self {
        Error::Unsupported(what.into())
    }

    pub fn invalid(field: impl Into<String>, reason: impl Into<String>) -> Self {
        Error::InvalidArg {
            field: field.into(),
            reason: reason.into(),
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::Io(e) => write!(f, "lỗi file: {e}"),
            Error::Unsupported(s) => write!(f, "chưa hỗ trợ: {s}"),
            Error::InvalidArg { field, reason } => write!(f, "tham số `{field}` sai: {reason}"),
            Error::Decode(s) => write!(f, "lỗi giải mã: {s}"),
            Error::Encode(s) => write!(f, "lỗi mã hóa: {s}"),
            Error::Other(s) => write!(f, "{s}"),
        }
    }
}

impl std::error::Error for Error {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Error::Io(e) => Some(e),
            _ => None,
        }
    }
}

impl From<std::io::Error> for Error {
    fn from(e: std::io::Error) -> Self {
        Error::Io(e)
    }
}
