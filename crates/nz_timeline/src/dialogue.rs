//! Place dialogue on the original, uncut 48 kHz timeline. Only the final mix is retimed.
use super::{actors, decode_voice, PreparedAnimation, Timeline};
use nz_animation::lip::Mode;
use nz_animation::viseme::Track;
use nz_core::{AudioBuffer, AudioFilter, SAMPLE_RATE};
use nz_recipe::{Issue, RecipeError};
use std::{collections::HashMap, path::Path, sync::Arc};

fn invalid(i: usize, field: &str, message: impl Into<String>) -> RecipeError {
    RecipeError::Invalid(vec![Issue::error(
        format!("audio.clips[{i}].{field}"),
        message.into(),
    )])
}

fn sample(t: f64) -> usize {
    (t * SAMPLE_RATE as f64).round() as usize
}

pub(super) fn prepare(
    tl: &Timeline,
    base: &Path,
) -> Result<(AudioBuffer, Arc<PreparedAnimation>), RecipeError> {
    let Some(cfg) = tl.audio.as_ref() else {
        return Err(invalid(0, "file", "thiếu cấu hình thoại"));
    };
    let actors = tl
        .animation
        .as_ref()
        .map_or(&[][..], |a| a.actors.as_slice());
    let mut ordered: Vec<_> = cfg
        .clips
        .iter()
        .enumerate()
        .map(|(i, c)| (sample(c.start), i, c))
        .collect();
    ordered.sort_by_key(|(start, _, _)| *start);
    let mut mix: Vec<f32> = Vec::new();
    let mut ends = HashMap::new();
    let mut mouths: HashMap<String, Track> = HashMap::new();
    let mut rigs = HashMap::new();
    for (start, i, clip) in ordered {
        let actor = actors
            .iter()
            .find(|a| a.id == clip.actor_id)
            .ok_or_else(|| invalid(i, "actor_id", "không có nhân vật này"))?;
        if start < *ends.get(&actor.id).unwrap_or(&0) {
            return Err(invalid(
                i,
                "start",
                format!("hai câu của {} chồng nhau", actor.id),
            ));
        }
        if !rigs.contains_key(&actor.id) {
            let (rig, _) = actors::load_rig(actor, base).map_err(|e| invalid(i, "actor_id", e))?;
            if rig.mouth.half.is_none() || rig.mouth.open.is_none() {
                return Err(invalid(
                    i,
                    "actor_id",
                    "nhân vật nói cần mouth.half và mouth.open",
                ));
            }
            rigs.insert(&actor.id, rig);
        }
        let voice =
            decode_voice(base, &clip.file).map_err(|e| invalid(i, "file", e.to_string()))?;
        let end = start.saturating_add(voice.frames());
        if voice.is_empty() || start < sample(actor.start) || end > sample(actor.end) {
            return Err(invalid(
                i,
                "file",
                format!("câu thoại rỗng hoặc vượt khoảng xuất hiện của {}", actor.id),
            ));
        }
        ends.insert(&actor.id, end);
        let offset =
            ((start as u64 * 1_000_000 + SAMPLE_RATE as u64 / 2) / SAMPLE_RATE as u64) as i64;
        let events = crate::cache::Cue {
            audio: &voice,
            start: 0,
            end: voice.duration().micros(),
            mode: Mode::Adaptive,
            actor: &actor.id,
            offset,
            marks: clip
                .visemes
                .as_deref()
                .map(|file| (file, &rigs[&actor.id], format!("audio.clips[{i}].visemes"))),
        }
        .prepare(base, tl.cache.as_ref())?;
        let track = mouths.entry(actor.id.clone()).or_default();
        for (us, shape) in events {
            // An adjacent clip can open on the previous clip's closing sample.
            let at = offset + us;
            if track.last().is_some_and(|(t, _)| *t == at) {
                track.pop();
            }
            track.push((at, shape));
        }
        let n = end * 2;
        if n > mix.len() {
            mix.try_reserve(n - mix.len())
                .map_err(|_| invalid(i, "start", "không đủ bộ nhớ cho khoảng thoại"))?;
            mix.resize(n, 0.);
        }
        for (dst, src) in mix[start * 2..n].iter_mut().zip(voice.samples()) {
            *dst += src;
        }
    }
    // A shared cut map also covers silence after the last line, up to the end of the film.
    if cfg.jump_cut.is_some() {
        let n = sample(tl.visual_duration_us() as f64 / 1e6) * 2;
        if n > mix.len() {
            mix.try_reserve(n - mix.len()).map_err(|_| {
                RecipeError::Invalid(vec![Issue::error(
                    "audio.clips",
                    "không đủ bộ nhớ cho phần lặng cuối phim",
                )])
            })?;
            mix.resize(n, 0.);
        }
    }
    let mut warnings = Vec::new();
    let mut audio = AudioBuffer::from_interleaved(mix)?;
    let peak = audio.peak();
    if peak > 1.0 {
        nz_audio::Limiter::new(-1.).process(&mut audio)?;
        warnings.push(Issue::warning(
            "audio.clips",
            format!("đỉnh mẫu {peak:.3} vượt 1, đã giới hạn ở -1 dBFS trước pipeline"),
        ));
    }
    let tracks = PreparedAnimation::with_dialogue(tl, base, None, mouths, warnings)?;
    Ok((audio, tracks))
}
