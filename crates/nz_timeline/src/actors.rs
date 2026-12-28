//! One ordered layer evaluator for CPU and D3D11. Only new poses need rasterization.
use crate::{
    render::{premultiply, resolve, unpremultiply},
    Timeline,
};
use nz_animation::skeleton::Joint;
use nz_animation::viseme::Viseme as Shape;
use nz_animation::{
    motion::{self, Motion},
    Actor, Rig,
};
use nz_core::{Ctx, Filter, Frame, Result, Rgba, TextLayer, Time};
use nz_image::{alpha_composite_over, ResizeLanczos};
use nz_recipe::{Issue, RecipeError};
use std::sync::Arc;
use std::{
    collections::HashMap,
    path::{Path, PathBuf},
};

pub(crate) fn load_rig(actor: &Actor, base: &Path) -> std::result::Result<(Rig, PathBuf), String> {
    let path = resolve(base, &actor.rig);
    let raw = std::fs::read(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut rig: Rig =
        serde_json::from_slice(&raw).map_err(|e| format!("{}: {e}", path.display()))?;
    let dir = path.parent().unwrap_or(base).to_owned();
    if let Some(skeleton) = &mut rig.skeleton {
        let file = resolve(&dir, &skeleton.library);
        let data = std::fs::read(&file).map_err(|e| format!("{}: {e}", file.display()))?;
        let library =
            serde_json::from_slice(&data).map_err(|e| format!("{}: {e}", file.display()))?;
        skeleton
            .compile(library)
            .map_err(|e| format!("{}: {e}", file.display()))?;
    }
    rig.validate(actor)?;
    // Read only PNG headers during check. Decoding happens once when opening the cast.
    let mut dimensions = HashMap::new();
    for name in images(&rig) {
        if dimensions.contains_key(name) {
            continue;
        }
        let p = resolve(&dir, name);
        if !p.extension().is_some_and(|x| x.eq_ignore_ascii_case("png")) || !p.is_file() {
            return Err(format!("cần ảnh PNG: {}", p.display()));
        }
        use std::io::Read;
        let mut head = [0u8; 24];
        std::fs::File::open(&p)
            .and_then(|mut f| f.read_exact(&mut head))
            .map_err(|e| format!("{}: {e}", p.display()))?;
        if &head[..8] != b"\x89PNG\r\n\x1a\n" || &head[12..16] != b"IHDR" {
            return Err(format!("{}: sai tiêu đề PNG", p.display()));
        }
        let [w, h] =
            [16, 20].map(|i| u32::from_be_bytes([head[i], head[i + 1], head[i + 2], head[i + 3]]));
        if !(1..=8192).contains(&w) || !(1..=8192).contains(&h) {
            return Err(format!("{name}: kích thước ảnh ngoài 1..8192 px"));
        }
        dimensions.insert(name, [w, h]);
    }
    for pose in rig.poses.values() {
        if dimensions[pose.image.as_str()] != rig.size {
            return Err(format!("{} khác rig.size {:?}", pose.image, rig.size));
        }
    }
    Ok((rig, dir))
}
fn images(r: &Rig) -> Vec<&str> {
    let mut files: Vec<&str> = r.poses.values().map(|p| p.image.as_str()).collect();
    if let Some(s) = &r.skeleton {
        files.extend(s.bones.iter().filter_map(|b| b.image.as_deref()));
    }
    files.extend([r.eyes.open.as_str(), &r.eyes.closed, &r.mouth.closed]);
    files.extend(
        [
            r.mouth.half.as_deref(),
            r.mouth.open.as_deref(),
            r.mouth.round.as_deref(),
            r.mouth.flat.as_deref(),
        ]
        .into_iter()
        .flatten(),
    );
    for v in r.expressions.values() {
        files.extend(
            [
                v.eyes.open.as_deref(),
                v.eyes.closed.as_deref(),
                v.mouth.closed.as_deref(),
                v.mouth.half.as_deref(),
                v.mouth.open.as_deref(),
                v.mouth.round.as_deref(),
                v.mouth.flat.as_deref(),
            ]
            .into_iter()
            .flatten(),
        );
    }
    files
}

// Immutable source-time tracks. Indexed in declaration order even after z sorting.
#[derive(Default)]
pub(crate) struct PreparedAnimation {
    tracks: Vec<Track>,
    pub warnings: Vec<Issue>,
}
struct Track {
    path: Motion,
    blinks: Vec<(f64, f64)>,
    mouth: Vec<(i64, Shape)>,
}

impl PreparedAnimation {
    pub fn needs_voice(tl: &Timeline) -> bool {
        if tl.audio.as_ref().is_some_and(|a| !a.clips.is_empty()) {
            return true;
        }
        tl.animation
            .as_ref()
            .is_some_and(|anim| anim.actors.iter().any(|a| a.lip_sync.is_some()))
    }

    pub fn new(
        tl: &Timeline,
        base: &Path,
        voice: Option<&nz_core::AudioBuffer>,
    ) -> std::result::Result<Arc<Self>, RecipeError> {
        Self::with_dialogue(tl, base, voice, HashMap::new(), Vec::new())
    }

    pub(crate) fn with_dialogue(
        tl: &Timeline,
        base: &Path,
        voice: Option<&nz_core::AudioBuffer>,
        mut mouths: HashMap<String, Vec<(i64, Shape)>>,
        warnings: Vec<Issue>,
    ) -> std::result::Result<Arc<Self>, RecipeError> {
        let mut prepared = Self {
            tracks: Vec::new(),
            warnings,
        };
        if let Some(anim) = &tl.animation {
            for (i, a) in anim.actors.iter().enumerate() {
                let mouth =
                    if let Some(l) = &a.lip_sync {
                        let buf = voice.ok_or_else(|| {
                            RecipeError::Invalid(vec![Issue::error(
                                "audio.voice",
                                "lip_sync cần có giọng",
                            )])
                        })?;
                        let start = crate::spec::secs_to_us(l.start);
                        let end = crate::spec::secs_to_us(l.end);
                        let limit = buf.duration().micros();
                        if end > limit {
                            prepared.warnings.push(Issue::warning(
                                format!("animation.actors[{i}].lip_sync.end"),
                                format!(
                                    "vượt độ dài giọng {:.3}s, khép miệng sau khi hết tiếng",
                                    limit as f64 / 1e6
                                ),
                            ));
                        }
                        let end = end.min(limit);
                        let rig = l
                            .visemes
                            .as_ref()
                            .map(|_| {
                                load_rig(a, base).map_err(|e| {
                                    RecipeError::Invalid(vec![Issue::error(
                                        format!("animation.actors[{i}].rig"),
                                        e,
                                    )])
                                })
                            })
                            .transpose()?;
                        crate::cache::Cue {
                            audio: buf,
                            start,
                            end,
                            mode: l.mode.into(),
                            actor: &a.id,
                            offset: 0,
                            marks: l.visemes.as_deref().zip(rig.as_ref()).map(
                                |(file, (rig, _))| {
                                    (file, rig, format!("animation.actors[{i}].lip_sync.visemes"))
                                },
                            ),
                        }
                        .prepare(base, tl.cache.as_ref())?
                    } else {
                        mouths.remove(&a.id).unwrap_or_default()
                    };
                let (auto, manual) = a
                    .blink
                    .as_ref()
                    .map_or((false, &[][..]), |b| (b.mode == "auto", b.at.as_slice()));
                prepared.tracks.push(Track {
                    path: Motion::new(&a.path, &a.facing),
                    blinks: motion::blink_schedule(anim.seed, &a.id, a.start, a.end, auto, manual),
                    mouth,
                });
            }
        }
        Ok(Arc::new(prepared))
    }
}

pub(crate) struct Cast {
    actors: Vec<Player>,
    debug: bool,
    prepared: Arc<PreparedAnimation>,
}
struct Player {
    spec: Actor,
    rig: Rig,
    images: HashMap<String, Frame>,
    track_index: usize,
}
#[derive(Clone, PartialEq)]
struct PoseKey {
    joints: Vec<Joint>,
    actor: usize,
    pose: String,
    eyes: String,
    mouth: String,
    left: bool,
}

impl Cast {
    pub fn new(
        tl: &Timeline,
        base: &Path,
        prepared: Arc<PreparedAnimation>,
    ) -> std::result::Result<Self, RecipeError> {
        let mut actors = Vec::new();
        if let Some(anim) = &tl.animation {
            for (i, a) in anim.actors.iter().enumerate() {
                let fail = |m: String| {
                    RecipeError::Invalid(vec![Issue::error(
                        format!("animation.actors[{i}].rig"),
                        m,
                    )])
                };
                let (rig, dir) = load_rig(a, base).map_err(fail)?;
                let mut sprites = HashMap::new();
                for name in images(&rig) {
                    if !sprites.contains_key(name) {
                        let f = nz_image::load_image(resolve(&dir, name))
                            .map_err(|e| fail(format!("{name}: {e}")))?;
                        sprites.insert(name.to_owned(), f);
                    }
                }
                for p in rig.poses.values() {
                    let f = &sprites[&p.image];
                    if [f.width(), f.height()] != rig.size {
                        return Err(fail(format!("{} khác rig.size {:?}", p.image, rig.size)));
                    }
                }
                actors.push(Player {
                    spec: a.clone(),
                    rig,
                    images: sprites,
                    track_index: i,
                });
            }
            actors.sort_by_key(|p| p.spec.z);
        }
        Ok(Self {
            actors,
            debug: tl.debug_rig,
            prepared,
        })
    }
    pub(crate) fn has_scene(&self, scene: usize) -> bool {
        self.actors.iter().any(|p| p.spec.scene == Some(scene))
    }

    pub(crate) fn layers(
        &self,
        time: Time,
        scene: Option<usize>,
    ) -> impl Iterator<Item = Layer<'_>> {
        let t = time.as_secs_f64();
        self.actors
            .iter()
            .filter(move |p| p.spec.scene == scene && t >= p.spec.start && t < p.spec.end)
            .map(move |p| {
                // Foot anchors are independent of sprite orientation, even for mutual looks.
                let target = p.spec.look_at.as_ref().and_then(|id| {
                    self.actors
                        .iter()
                        .find(|q| &q.spec.id == id)
                        .map(|q| (&q.spec, &self.prepared.tracks[q.track_index].path))
                });
                p.evaluate(
                    &self.prepared.tracks[p.track_index],
                    time,
                    self.debug,
                    target,
                )
            })
    }

    pub fn draw(
        &self,
        cache: &mut PoseCache<Frame>,
        dst: &mut Frame,
        ctx: &Ctx,
        scene: Option<usize>,
    ) -> Result<()> {
        for layer in self.layers(ctx.time, scene) {
            if layer.visible(dst.width(), dst.height()) {
                let group = cache.get(&layer, Ok::<_, nz_core::Error>)?;
                if layer.alpha >= 1.0 {
                    alpha_composite_over(dst, group, layer.x, layer.y);
                } else {
                    let mut faded = group.clone();
                    for a in faded.data_mut().iter_mut().skip(3).step_by(4) {
                        *a = (*a as f64 * layer.alpha).round() as u8;
                    }
                    alpha_composite_over(dst, &faded, layer.x, layer.y);
                }
            }
            if layer.debug {
                layer.draw_debug(dst, ctx)?;
            }
        }
        Ok(())
    }
}

// Only assembled pixel content belongs in the key. Position and group opacity vary each frame.
// One cache per renderer, shared across all its actors and dropped with the D3D device.
struct Cached<T> {
    key: PoseKey,
    bytes: usize,
    image: T,
}
pub(crate) struct PoseCache<T> {
    entries: std::collections::VecDeque<Cached<T>>,
    bytes: usize,
    pub(crate) misses: u64,
}
impl<T> Default for PoseCache<T> {
    fn default() -> Self {
        Self {
            entries: Default::default(),
            bytes: 0,
            misses: 0,
        }
    }
}
impl<T> PoseCache<T> {
    pub(crate) fn get<E: From<nz_core::Error>>(
        &mut self,
        layer: &Layer<'_>,
        convert: impl FnOnce(Frame) -> std::result::Result<T, E>,
    ) -> std::result::Result<&T, E> {
        // Bounded MRU list. Keep at most one oversized group when a single sprite exceeds budget.
        const LIMIT: usize = 64 * 1024 * 1024;
        if let Some(i) = self.entries.iter().position(|e| e.key == layer.key) {
            if i > 0 {
                if let Some(hit) = self.entries.remove(i) {
                    self.entries.push_front(hit);
                }
            }
        } else {
            let bytes = layer.w as usize * layer.h as usize * 4;
            while !self.entries.is_empty()
                && (self.entries.len() >= 128 || self.bytes + bytes > LIMIT)
            {
                if let Some(old) = self.entries.pop_back() {
                    self.bytes -= old.bytes;
                }
            }
            let image = convert(layer.rasterize()?)?;
            self.entries.push_front(Cached {
                key: layer.key.clone(),
                bytes,
                image,
            });
            self.bytes += bytes;
            self.misses += 1;
        }
        Ok(&self.entries[0].image)
    }
}

pub(crate) struct Layer<'a> {
    player: &'a Player,
    key: PoseKey,
    pub x: i32,
    pub y: i32,
    w: u32,
    h: u32,
    pub alpha: f64,
    pub debug: bool,
    anchor: (f64, f64),
    face: (f64, f64),
    action: String,
    contact: Option<[f64; 2]>,
    shut: bool,
    shape: Shape,
}
impl Player {
    fn evaluate(
        &self,
        track: &Track,
        time: Time,
        debug: bool,
        target: Option<(&Actor, &Motion)>,
    ) -> Layer<'_> {
        let t = time.as_secs_f64();
        let (a, r) = (&self.spec, &self.rig);
        let (x, y, d, facing_left) = track.path.at(t);
        let facing = |time, origin, default| {
            target
                .filter(|(q, _)| time >= q.start && time < q.end)
                .map(|(_, path)| path.at(time).0)
                .filter(|tx| *tx != origin)
                .map_or(default, |tx| tx < origin)
        };
        let mut left = facing(t, x, facing_left);
        let n = a.actions.partition_point(|k| k.start <= t);
        let last = n.checked_sub(1).map(|i| &a.actions[i]);
        let (name, start) = match last {
            Some(k) if t < k.end => (k.name.as_str(), k.start),
            Some(k) => ("idle", k.end),
            None => ("idle", a.start),
        };
        let cycle = r.actions.get(name).unwrap_or_else(|| &r.actions["idle"]);
        let i = motion::pose_index(
            cycle.poses.len(),
            (d - track.path.at(start).2).max(0.),
            t - start,
            cycle.stride_px,
            cycle.cycle_s,
            a.scale,
        );
        let pose = &cycle.poses[i];
        let body = &r.poses[pose];
        let closed = track.blinks.partition_point(|b| b.1 <= t);
        let shut = track.blinks.get(closed).is_some_and(|b| t >= b.0);
        let variant = a
            .expressions
            .partition_point(|k| k.t <= t)
            .checked_sub(1)
            .filter(|&i| a.expressions[i].name != "default")
            .and_then(|i| r.expressions.get(&a.expressions[i].name));
        let eyes = if shut {
            variant
                .and_then(|v| v.eyes.closed.as_ref())
                .unwrap_or(&r.eyes.closed)
        } else {
            variant
                .and_then(|v| v.eyes.open.as_ref())
                .unwrap_or(&r.eyes.open)
        };
        let shape = track
            .mouth
            .partition_point(|(us, _)| *us <= time.micros())
            .checked_sub(1)
            .map_or(Shape::Closed, |i| track.mouth[i].1);
        let mouth = match shape {
            Shape::Round => variant
                .and_then(|v| v.mouth.round.as_ref())
                .or(r.mouth.round.as_ref()),
            Shape::Flat => variant
                .and_then(|v| v.mouth.flat.as_ref())
                .or(r.mouth.flat.as_ref()),
            Shape::Open => variant
                .and_then(|v| v.mouth.open.as_ref())
                .or(r.mouth.open.as_ref()),
            Shape::Half => variant
                .and_then(|v| v.mouth.half.as_ref())
                .or(r.mouth.half.as_ref()),
            Shape::Closed => variant.and_then(|v| v.mouth.closed.as_ref()),
        }
        .unwrap_or(&r.mouth.closed);
        let mut dir = if left { -1. } else { 1. };
        let [ax, ay] = r.anchor.map(f64::from);
        let [mut fx, mut fy] = body.face.map(f64::from);
        let (mut x, mut y) = (x, y);
        let mut joints = Vec::new();
        let mut contact = None;
        if let Some(s) = &r.skeleton {
            let p = s.pose(name, t - start);
            joints = p.joints;
            if !p.locks.is_empty() {
                // Giữ nguyên công thức cũ khi chỉ có 1 điểm trụ; nội suy có trọng số khi 2 chân cùng trụ.
                let mut total_w = 0.0;
                let mut max_w = 0.0_f64;
                let mut sum_dx = 0.0;
                let mut sum_dy = 0.0;
                let mut last_dir = dir;
                let mut last_pin = p.locks[0];
                for pin in &p.locks {
                    let (tx, ty, _, flipped) = track.path.at(t - pin.age);
                    let pin_left = facing(t - pin.age, tx, flipped);
                    let pin_dir = if pin_left { -1. } else { 1. };
                    let dx = tx - x + pin_dir * (pin.then[0] - pin.now[0]) * a.scale;
                    let dy = ty - y + (pin.then[1] - pin.now[1]) * a.scale;
                    sum_dx += pin.weight * dx;
                    sum_dy += pin.weight * dy;
                    total_w += pin.weight;
                    if pin.weight >= max_w {
                        max_w = pin.weight;
                        left = pin_left;
                        last_dir = pin_dir;
                        last_pin = *pin;
                    }
                }
                dir = last_dir;
                if total_w > 1e-9 {
                    let blend = if p.locks.len() == 1 { total_w } else { max_w.clamp(0.0, 1.0) };
                    x += blend * (sum_dx / total_w);
                    y += blend * (sum_dy / total_w);
                }
                contact = Some([
                    x + dir * (last_pin.now[0] - ax) * a.scale,
                    y + (last_pin.now[1] - ay) * a.scale,
                ]);
            }
            if let Some(i) = s.plan.face {
                [fx, fy] = joints[i].map([fx - s.plan.rest[i].x, fy - s.plan.rest[i].y]);
            }
        }
        let key = PoseKey {
            joints,
            actor: self.track_index,
            pose: pose.clone(),
            eyes: eyes.clone(),
            mouth: mouth.clone(),
            left,
        };
        let w = (r.size[0] as f64 * a.scale).round() as u32;
        let h = (r.size[1] as f64 * a.scale).round() as u32;
        let x0 = (x - if left {
            (r.size[0] as f64 - ax) * a.scale
        } else {
            ax * a.scale
        })
        .round() as i32;
        let y0 = (y - ay * a.scale).round() as i32;
        Layer {
            action: name.to_owned(),
            contact,
            player: self,
            key,
            x: x0,
            y: y0,
            w,
            h,
            debug,
            alpha: motion::opacity(t, a.start, a.end, a.opacity, a.fade_in, a.fade_out),
            anchor: (x, y),
            face: (x + dir * (fx - ax) * a.scale, y + (fy - ay) * a.scale),
            shut,
            shape,
        }
    }
}
impl Layer<'_> {
    pub fn visible(&self, w: u32, h: u32) -> bool {
        self.alpha > 0.
            && self.x < w as i32
            && self.y < h as i32
            && self.x > -(self.w as i32)
            && self.y > -(self.h as i32)
    }
    fn rasterize(&self) -> Result<Frame> {
        let r = &self.player.rig;
        let body = &r.poses[&self.key.pose];
        let (eyes, mouth, left) = (&self.key.eyes, &self.key.mouth, self.key.left);
        let (w, h) = (self.w, self.h);
        let mut f = self.player.images[&body.image].clone();
        let draw_face = |frame: &mut Frame, head: Option<(Joint, Joint)>| {
            for (file, offset) in [(eyes, r.eyes.offset), (mouth, r.mouth.offset)] {
                let x = body.face[0] + offset[0];
                let y = body.face[1] + offset[1];
                if let Some((rest, now)) = head {
                    crate::parts::stamp(
                        frame,
                        &self.player.images[file],
                        now,
                        [rest.x - x as f64, rest.y - y as f64],
                    );
                } else {
                    alpha_composite_over(frame, &self.player.images[file], x, y);
                }
            }
        };
        if let Some(s) = &r.skeleton {
            for &i in &s.plan.paint {
                let b = &s.bones[i];
                if let Some(file) = &b.image {
                    crate::parts::stamp(
                        &mut f,
                        &self.player.images[file],
                        self.key.joints[i],
                        b.pivot,
                    );
                }
                if Some(i) == s.plan.face {
                    draw_face(&mut f, Some((s.plan.rest[i], self.key.joints[i])));
                }
            }
        }
        if r.skeleton.as_ref().and_then(|s| s.plan.face).is_none() {
            draw_face(&mut f, None);
        }
        if left {
            let width = f.width() as usize;
            for row in f.data_mut().chunks_exact_mut(width * 4) {
                for i in 0..width / 2 {
                    for c in 0..4 {
                        row.swap(4 * i + c, 4 * (width - 1 - i) + c);
                    }
                }
            }
        }
        if [w, h] != r.size {
            f = unpremultiply(&ResizeLanczos::new(w, h)?.resize(&premultiply(&f)?)?, 1.)?;
        }
        Ok(f)
    }
    pub fn draw_debug(&self, dst: &mut Frame, ctx: &Ctx) -> Result<()> {
        let (x0, y0, w, h) = (self.x, self.y, self.w, self.h);
        let (a, pose, left, shut, shape) = (
            &self.player.spec,
            &self.key.pose,
            self.key.left,
            self.shut,
            self.shape,
        );
        let x = self.anchor.0;
        let cyan = Rgba::new(0, 255, 255, 255);
        for i in 0..w as i32 {
            for j in [0, h as i32 - 1] {
                dst.set_pixel((x0 + i) as u32, (y0 + j) as u32, cyan);
            }
        }
        for j in 0..h as i32 {
            for i in [0, w as i32 - 1] {
                dst.set_pixel((x0 + i) as u32, (y0 + j) as u32, cyan);
            }
        }
        for (cx, cy) in [self.anchor, self.face] {
            let (cx, cy) = (cx.round() as i32, cy.round() as i32);
            for i in -10..=10 {
                for (j, k) in [(i, 0), (0, i)] {
                    dst.set_pixel((cx + j) as u32, (cy + k) as u32, Rgba::new(255, 0, 95, 255));
                }
            }
        }
        if let Some(s) = &self.player.rig.skeleton {
            let project = |p: Joint| {
                let x = if left {
                    self.player.rig.size[0] as f64 - p.x
                } else {
                    p.x
                };
                (
                    (x0 as f64 + x * a.scale).round() as i32,
                    (y0 as f64 + p.y * a.scale).round() as i32,
                )
            };
            for (i, &joint) in self.key.joints.iter().enumerate() {
                let (x, y) = project(joint);
                if let Some(parent) = s.plan.parents[i] {
                    let (px, py) = project(self.key.joints[parent]);
                    let steps = (px - x).abs().max((py - y).abs()).clamp(1, 8192);
                    for k in 0..=steps {
                        let u = k as f64 / steps as f64;
                        dst.set_pixel(
                            (x + ((px - x) as f64 * u) as i32) as u32,
                            (y + ((py - y) as f64 * u) as i32) as u32,
                            cyan,
                        );
                    }
                }
                for j in -3..=3 {
                    for k in -3..=3 {
                        if j * j + k * k <= 9 {
                            dst.set_pixel(
                                (x + j) as u32,
                                (y + k) as u32,
                                Rgba::new(245, 32, 156, 255),
                            );
                        }
                    }
                }
            }
            if let Some([x, y]) = self.contact {
                for j in -8..=8 {
                    for k in -8..=8 {
                        if (28..=64).contains(&(j * j + k * k)) {
                            dst.set_pixel(
                                (x.round() as i32 + j) as u32,
                                (y.round() as i32 + k) as u32,
                                Rgba::new(0, 255, 70, 255),
                            );
                        }
                    }
                }
            }
        }
        let mut label = TextLayer::new(
            format!(
                "{} | {} | {} | eyes {} | mouth {:?}",
                a.id,
                if self.key.joints.is_empty() {
                    pose
                } else {
                    &self.action
                },
                if left { "L" } else { "R" },
                if shut { "closed" } else { "open" },
                shape
            ),
            r"C:\Windows\Fonts\arialbd.ttf",
            18.,
        );
        label.placement.x = (x as f32 / dst.width() as f32).clamp(0.2, 0.8);
        label.placement.y = ((y0 - 4) as f32 / dst.height() as f32).clamp(0.06, 0.98);
        label.stroke = Some(nz_core::Stroke {
            color: Rgba::new(20, 28, 60, 255),
            width_px: 2.,
        });
        nz_text::TextOverlay::new(vec![label]).apply(dst, ctx)?;
        Ok(())
    }
}
