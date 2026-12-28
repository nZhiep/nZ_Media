//! Validate all manifest targets before starting the first encoder.
use super::{
    base_of, load_assets, read_spec, render::resolve, run_file_cached, Registry, RenderOptions,
    Report,
};
use nz_recipe::{Issue, RecipeError};
use serde::Deserialize;
use std::{
    collections::HashSet,
    path::{Component, Path, PathBuf},
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Manifest {
    version: u32,
    episodes: Vec<String>,
}

fn invalid(msg: impl Into<String>) -> RecipeError {
    RecipeError::Invalid(vec![Issue::error("batch", msg.into())])
}

// Account for relative aliases and existing directory links even for a new target.
fn identity(path: &Path) -> Result<PathBuf, RecipeError> {
    let abs = std::path::absolute(path).map_err(|e| invalid(e.to_string()))?;
    let mut out = PathBuf::new();
    for part in abs.components() {
        match part {
            Component::ParentDir => {
                out.pop();
            }
            Component::CurDir => (),
            Component::Normal(name) => {
                out.push(name);
                if let Ok(p) = out.canonicalize() {
                    out = p
                }
            }
            other => out.push(other),
        }
    }
    #[cfg(windows)]
    let out = PathBuf::from(out.to_string_lossy().to_lowercase());
    Ok(out)
}

pub fn run_batch(
    path: &Path,
    reg: &Registry,
    opts: &RenderOptions,
    cache: Option<&Path>,
) -> Result<Vec<Report>, RecipeError> {
    let manifest: Manifest = serde_json::from_str(read_spec(path)?.trim_start_matches('\u{feff}'))
        .map_err(|e| invalid(e.to_string()))?;
    if manifest.version != 1 || manifest.episodes.is_empty() {
        return Err(invalid("cần version 1 và ít nhất một tập"));
    }
    let base = base_of(path);
    let default = base.join(".nzm-cache");
    let mut outputs = HashSet::new();
    let mut inputs = HashSet::new();
    let mut jobs = Vec::new();
    for file in manifest.episodes {
        let ep = base.join(&file);
        let dir = base_of(&ep);
        let (tl, _) = load_assets(&read_spec(&ep)?, &dir, reg).map_err(RecipeError::Invalid)?;
        let mp4 = tl
            .output
            .as_deref()
            .ok_or_else(|| invalid(format!("{file} thiếu output")))?;
        let srt = tl
            .audio
            .as_ref()
            .and_then(|a| a.jump_cut.as_ref())
            .and_then(|j| j.srt_out.as_deref());
        for name in std::iter::once(mp4).chain(srt) {
            let target = resolve(&dir, name);
            if target.is_dir() || !outputs.insert(identity(&target)?) {
                return Err(invalid(format!(
                    "đầu ra trùng hoặc là thư mục: {}",
                    target.display()
                )));
            }
        }
        for scene in &tl.scenes {
            if let crate::spec::Media::Video { path, .. } = &scene.media {
                inputs.insert(identity(&resolve(&dir, path))?);
            }
        }
        if let Some(c) = tl.captions {
            inputs.insert(identity(&resolve(&dir, &c.srt))?);
        }
        jobs.push(ep);
    }
    if !inputs.is_disjoint(&outputs) {
        return Err(invalid("đầu ra trùng video hoặc phụ đề nguồn"));
    }
    jobs.iter()
        .map(|ep| {
            run_file_cached(
                ep,
                reg,
                true,
                opts,
                Some(cache.unwrap_or(&default)),
                &mut |_, _| {},
            )
            .map_err(|e| invalid(format!("{}: {e}", ep.display())))
        })
        .collect()
}
