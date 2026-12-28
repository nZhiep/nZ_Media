//! Optional per-command cache. Only the sparse, uncut mouth events are reusable.
use crate::render::resolve;
use nz_animation::{
    lip::{analyze, Mode},
    viseme::{Marks, Track},
    Rig,
};
use nz_core::AudioBuffer;
use nz_recipe::{Issue, RecipeError};
use serde::{Deserialize, Serialize};
use std::{
    fs,
    io::{self, Write},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc, Mutex,
    },
    time::Instant,
};

// Bump for any change in lip analysis, manual overlays or the entry format.
const VERSION: u32 = 1;

#[derive(Debug, Clone, Serialize, Default)]
pub struct CacheStats {
    pub hits: usize,
    pub misses: usize,
    pub invalid: usize,
    pub writes: usize,
    pub errors: usize,
    pub lookup_ms: f64,
    pub analysis_ms: f64,
    pub write_ms: f64,
    pub records: Vec<Record>,
}
#[derive(Debug, Clone, Serialize)]
pub struct Record {
    pub actor: String,
    pub start_us: i64,
    pub end_us: i64,
    pub key: String,
    pub hit: bool,
}

#[derive(Debug, Clone)]
pub(crate) struct Session {
    dir: PathBuf,
    stats: Arc<Mutex<CacheStats>>,
}
impl Session {
    pub fn new(root: &Path) -> Self {
        Self {
            dir: root.join(format!("mouth-v{VERSION}")),
            stats: Default::default(),
        }
    }
    pub fn snapshot(&self) -> CacheStats {
        self.stats.lock().unwrap().clone()
    }
}

#[derive(Serialize, Deserialize)]
struct Entry {
    version: u32,
    key: String,
    track: Track,
    checksum: String,
}
fn digest(key: &str, track: &Track) -> String {
    let mut h = blake3::Hasher::new();
    h.update(key.as_bytes());
    h.update(&serde_json::to_vec(track).unwrap());
    h.finalize().to_hex().to_string()
}
fn read_entry(path: &Path, key: &str, start: i64, end: i64) -> io::Result<Track> {
    let e: Entry =
        serde_json::from_slice(&fs::read(path)?).map_err(|_| io::ErrorKind::InvalidData)?;
    if e.version != VERSION
        || e.key != key
        || e.checksum != digest(key, &e.track)
        || e.track.iter().any(|(t, _)| *t < start || *t > end)
        || e.track.windows(2).any(|w| w[0].0 >= w[1].0)
    {
        return Err(io::ErrorKind::InvalidData.into());
    }
    Ok(e.track)
}

fn publish(path: &Path, entry: &Entry) -> io::Result<()> {
    static NEXT: AtomicU64 = AtomicU64::new(0);
    fs::create_dir_all(path.parent().unwrap())?;
    let temp = path.with_extension(format!(
        "{}.{}.tmp",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    ));
    let mut f = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temp)?;
    let written = f.write_all(&serde_json::to_vec(entry)?);
    drop(f);
    let result = written.and_then(|_| fs::rename(&temp, path));
    if result.is_err() {
        let _ = fs::remove_file(temp);
    }
    result
}

pub(crate) struct Cue<'a> {
    pub audio: &'a AudioBuffer,
    pub start: i64,
    pub end: i64,
    pub mode: Mode,
    pub actor: &'a str,
    pub offset: i64,
    pub marks: Option<(&'a str, &'a Rig, String)>,
}

impl Cue<'_> {
    pub fn prepare(self, base: &Path, cache: Option<&Session>) -> Result<Track, RecipeError> {
        let Self {
            audio,
            start,
            end,
            mode,
            actor,
            offset,
            marks,
        } = self;
        let fail = |msg: String| {
            let (file, _, field) = marks.as_ref().unwrap();
            RecipeError::Invalid(vec![Issue::error(field.clone(), format!("{file}: {msg}"))])
        };
        let text = marks
            .as_ref()
            .map(|(file, _, _)| fs::read_to_string(resolve(base, file)))
            .transpose()
            .map_err(|e| fail(e.to_string()))?;
        let compute = || {
            let energy = analyze(audio.samples(), start, end, mode)
                .into_iter()
                .map(|(t, s)| (t, s.into()))
                .collect();
            if let (Some(text), Some((_, rig, _))) = (&text, &marks) {
                let m: Marks = serde_json::from_str(text.trim_start_matches('\u{feff}'))
                    .map_err(|e| fail(e.to_string()))?;
                m.apply(rig, start, (end - start).max(0), energy)
                    .map_err(fail)
            } else {
                Ok(energy)
            }
        };
        let Some(cache) = cache else { return compute() };
        let timer = Instant::now();
        let mut h = blake3::Hasher::new();
        h.update(
            format!(
                "nzm-mouth:{VERSION}:{mode:?}:{start}:{end}:{}:",
                audio.frames()
            )
            .as_bytes(),
        );
        h.update(bytemuck::cast_slice(audio.samples()));
        if let (Some(text), Some((_, rig, _))) = (&text, &marks) {
            let m = &rig.mouth;
            h.update(&[
                m.half.is_some() as u8,
                m.open.is_some() as u8,
                m.round.is_some() as u8,
                m.flat.is_some() as u8,
            ]);
            h.update(text.as_bytes());
        }
        let key = h.finalize().to_hex().to_string();
        let path = cache.dir.join(format!("{key}.json"));
        let entry = read_entry(&path, &key, start, end);
        let mut stats = cache.stats.lock().unwrap();
        stats.lookup_ms += timer.elapsed().as_secs_f64() * 1e3;
        stats.records.push(Record {
            actor: actor.to_string(),
            start_us: offset + start,
            end_us: offset + end.max(start),
            key: key.clone(),
            hit: entry.is_ok(),
        });
        match entry {
            Ok(track) => {
                stats.hits += 1;
                return Ok(track);
            }
            Err(e) => match e.kind() {
                io::ErrorKind::InvalidData => stats.invalid += 1,
                io::ErrorKind::NotFound => (),
                _ => stats.errors += 1,
            },
        }
        stats.misses += 1;
        let timer = Instant::now();
        let track = compute()?;
        stats.analysis_ms += timer.elapsed().as_secs_f64() * 1e3;
        let timer = Instant::now();
        let entry = Entry {
            version: VERSION,
            checksum: digest(&key, &track),
            key,
            track,
        };
        if publish(&path, &entry).is_ok() {
            stats.writes += 1
        } else {
            stats.errors += 1
        }
        stats.write_ms += timer.elapsed().as_secs_f64() * 1e3;
        Ok(entry.track)
    }
}
