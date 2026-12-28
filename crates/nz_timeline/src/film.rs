//! A film consists of complete, independently decodable shots and a master soundtrack.
use super::*;
use serde::Deserialize;
use std::{collections::HashSet, fs, io::Read};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Film {
    version: u32,
    output: String,
    shots: Vec<String>,
    audio: Option<String>,
}

fn bad(message: impl ToString) -> RecipeError {
    RecipeError::Invalid(vec![Issue::error("film", message.to_string())])
}

fn digest(p: &Path) -> Result<blake3::Hash, RecipeError> {
    let mut file = fs::File::open(p).map_err(bad)?;
    let mut h = blake3::Hasher::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = file.read(&mut buf).map_err(bad)?;
        if n == 0 {
            break;
        }
        h.update(&buf[..n]);
    }
    Ok(h.finalize())
}

fn dependencies(
    v: &Value,
    base: &Path,
    seen: &mut HashSet<PathBuf>,
    h: &mut blake3::Hasher,
) -> Result<(), RecipeError> {
    match v {
        Value::Object(obj) => {
            for (k, x) in obj {
                if k != "output" && k != "srt_out" {
                    dependencies(x, base, seen, h)?
                }
            }
        }
        Value::Array(arr) => {
            for x in arr {
                dependencies(x, base, seen, h)?
            }
        }
        Value::String(s)
            if matches!(
                ext_of(s).as_str(),
                "png"
                    | "jpg"
                    | "jpeg"
                    | "wav"
                    | "mp3"
                    | "mp4"
                    | "m4v"
                    | "mov"
                    | "json"
                    | "srt"
                    | "ttf"
                    | "otf"
            ) =>
        {
            let p = render::resolve(base, s);
            if p.is_file() {
                let id = p.canonicalize().map_err(bad)?;
                if seen.insert(id) {
                    h.update(digest(&p)?.as_bytes());
                    if ext_of(s) == "json" {
                        let obj: Value =
                            serde_json::from_str(read_spec(&p)?.trim_start_matches('\u{feff}'))
                                .map_err(bad)?;
                        dependencies(&obj, &base_of(&p), seen, h)?;
                    }
                }
            }
        }
        _ => (),
    }
    Ok(())
}

fn shot(
    p: &Path,
    root: &Path,
    opts: &RenderOptions,
    reg: &Registry,
    master: bool,
) -> Result<(PathBuf, bool), RecipeError> {
    let base = base_of(p);
    let text = read_spec(p)?;
    let (mut tl, _) = load_assets(&text, &base, reg).map_err(RecipeError::Invalid)?;
    if tl.audio.is_some() && !master {
        return Err(bad("cảnh có thoại cần audio tổng trong film"));
    }
    if tl
        .audio
        .as_ref()
        .and_then(|a| a.jump_cut.as_ref())
        .is_some_and(|j| j.srt_out.is_some())
    {
        return Err(bad("film không xuất srt_out từng cảnh"));
    }
    let v: Value = serde_json::from_str(text.trim_start_matches('\u{feff}')).map_err(bad)?;
    let mut h = blake3::Hasher::new();
    h.update(format!("nzm-shot-1:{opts:?}:").as_bytes());
    h.update(blake3::hash(text.as_bytes()).as_bytes());
    dependencies(&v, &base, &mut HashSet::new(), &mut h)?;
    let key = h.finalize().to_hex();
    let dir = root.join("shots-v1");
    let file = dir.join(format!("{key}.mp4"));
    let check = file.with_extension("sum");
    if let Ok(sum) = fs::read_to_string(&check) {
        if file.is_file() && digest(&file)?.to_hex().as_str() == sum {
            return Ok((file, true));
        }
    }
    fs::create_dir_all(&dir).map_err(bad)?;
    tl.cache = Some(cache::Session::new(root));
    let tmp = dir.join(format!("{key}.{}.part.mp4", std::process::id()));
    let result = (|| {
        let gpu = backend::resolve_gpu(&tl, opts)?;
        let audio = build_audio(&tl, &base, reg)?;
        let writer = open_writer(&tl, &tmp, gpu)?;
        render_prepared(
            &tl,
            &base,
            writer,
            &|animation| backend::open_prepared(&tl, &base, opts, animation),
            &mut |_, _| {},
            audio,
            Instant::now(),
        )?;
        let sum = digest(&tmp)?.to_hex();
        fs::rename(&tmp, &file).map_err(bad)?;
        fs::write(check, sum.as_bytes()).map_err(bad)?;
        Ok((file, false))
    })();
    if result.is_err() {
        let _ = fs::remove_file(tmp);
    }
    result
}

pub fn film(path: &Path, opts: &RenderOptions, cache: Option<&Path>) -> Result<Value, RecipeError> {
    let t = Instant::now();
    let spec: Film =
        serde_json::from_str(read_spec(path)?.trim_start_matches('\u{feff}')).map_err(bad)?;
    if spec.version != 1 || spec.shots.is_empty() || ext_of(&spec.output) != "mp4" {
        return Err(bad("cần version 1, shots và output MP4"));
    }
    let base = base_of(path);
    let root = base.join(".nzm-cache");
    let output = base.join(&spec.output);
    let audio = spec
        .audio
        .map(|s| nz_audio::read_audio(base.join(s)))
        .transpose()?;
    let mut paths = Vec::new();
    let (mut hits, mut misses, mut ready) = (0, 0, 0);
    let reg = Registry::builtin();
    for name in spec.shots {
        let p = base.join(&name);
        let src = match ext_of(&name).as_str() {
            "json" => {
                let (src, hit) = shot(&p, cache.unwrap_or(&root), opts, &reg, audio.is_some())?;
                if hit {
                    hits += 1
                } else {
                    misses += 1
                }
                src
            }
            "mp4" => {
                ready += 1;
                p
            }
            _ => return Err(bad("shots chỉ nhận timeline JSON hoặc MP4 H.264")),
        };
        if output.exists()
            && output.canonicalize().map_err(bad)? == src.canonicalize().map_err(bad)?
        {
            return Err(bad("trùng nguồn và đích"));
        }
        paths.push(src);
    }
    fs::create_dir_all(base_of(&output)).map_err(bad)?;
    let tmp = output.with_extension(format!("{}.part.mp4", std::process::id()));
    if tmp.exists() {
        return Err(bad("tệp tạm đã tồn tại"));
    }
    let now = Instant::now();
    let result = (|| {
        let counts = nz_videoio_mf::join_h264(&paths, audio.as_ref(), &tmp)?;
        fs::rename(&tmp, &output).map_err(bad)?;
        Ok(
            serde_json::json!({"output":spec.output,"hits":hits,"misses":misses,"preencoded":ready,"frames":counts,"join_ms":now.elapsed().as_secs_f64()*1000.0,"elapsed_ms":t.elapsed().as_secs_f64()*1000.0}),
        )
    })();
    if result.is_err() {
        let _ = fs::remove_file(tmp);
    }
    result
}
