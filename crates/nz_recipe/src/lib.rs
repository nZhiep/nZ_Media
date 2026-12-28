//! nz_recipe — giao thức điều khiển AI-first của nZ_Media.
//!
//! Một recipe JSON mô tả cả quy trình; AI viết/đọc được ngay nhờ:
//! - `Registry::json_schema()` và `Registry::help()` để biết có op nào, tham số gì;
//! - `load` báo MỌI lỗi trong một lần, kèm đường dẫn và gợi ý sửa;
//! - `run` với `write: false` là dry-run: xử lý thật trong bộ nhớ và báo từng bước.

pub mod exec;
pub mod issue;
pub mod recipe;
pub mod registry;
pub mod spec;

pub use exec::{apply_pipeline, read_audio_file, run, RunOptions, RunReport, StepReport};
pub use issue::{suggest, Issue, RecipeError, Severity};
pub use recipe::{load, parse, validate, Loaded, Params, Recipe, Step};
pub use registry::Registry;
pub use spec::{Domain, OpSpec, ParamKind, ParamSpec, Status};

use std::path::Path;

/// Đọc file recipe rồi chạy; đường dẫn tương đối trong recipe được hiểu so với thư mục chứa file recipe.
pub fn run_file(path: impl AsRef<Path>, reg: &Registry, opts: &RunOptions) -> Result<RunReport, RecipeError> {
    let path = path.as_ref();
    let text = std::fs::read_to_string(path).map_err(nz_core::Error::from)?;
    let loaded = load(&text, reg).map_err(RecipeError::Invalid)?;
    let base = path.parent().filter(|p| !p.as_os_str().is_empty()).unwrap_or_else(|| Path::new("."));
    run(&loaded, reg, base, opts)
}
