//! Deterministic animation data. No I/O, graphics device or playback cursor.
use serde::Deserialize;
use std::collections::{BTreeMap, HashSet};

pub mod lip;
pub mod motion;
pub mod skeleton;
pub mod viseme;

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LipSync {
    pub visemes: Option<String>,
    pub mode: LipMode,
    pub start: f64,
    pub end: f64,
}

#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum LipMode {
    Energy,
    Adaptive,
    Filtered,
}

impl From<LipMode> for lip::Mode {
    fn from(mode: LipMode) -> Self {
        match mode {
            LipMode::Energy => Self::Energy,
            LipMode::Adaptive => Self::Adaptive,
            LipMode::Filtered => Self::Filtered,
        }
    }
}
fn one() -> f64 {
    1.0
}
fn right() -> String {
    "right".into()
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Animation {
    pub version: u32,
    #[serde(default)]
    pub seed: u64,
    pub actors: Vec<Actor>,
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Actor {
    pub id: String,
    pub rig: String,
    pub start: f64,
    pub end: f64,
    #[serde(default)]
    pub z: i32,
    #[serde(default = "right")]
    pub facing: String,
    pub scene: Option<usize>,
    pub look_at: Option<String>,
    #[serde(default = "one")]
    pub scale: f64,
    #[serde(default = "one")]
    pub opacity: f64,
    #[serde(default)]
    pub fade_in: f64,
    #[serde(default)]
    pub fade_out: f64,
    pub path: Vec<[f64; 3]>,
    #[serde(default)]
    pub actions: Vec<Action>,
    #[serde(default)]
    pub expressions: Vec<Expression>,
    pub blink: Option<Blink>,
    pub lip_sync: Option<LipSync>,
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Action {
    pub name: String,
    pub start: f64,
    pub end: f64,
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Expression {
    pub name: String,
    pub t: f64,
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Blink {
    pub mode: String,
    #[serde(default)]
    pub at: Vec<f64>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Rig {
    pub skeleton: Option<skeleton::Skeleton>,
    pub version: u32,
    pub size: [u32; 2],
    pub anchor: [i32; 2],
    pub poses: BTreeMap<String, Pose>,
    pub actions: BTreeMap<String, Cycle>,
    pub eyes: Eyes,
    pub mouth: Mouth,
    #[serde(default)]
    pub expressions: BTreeMap<String, Variant>,
}
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Pose {
    pub image: String,
    pub face: [i32; 2],
}
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Cycle {
    pub poses: Vec<String>,
    pub stride_px: Option<f64>,
    pub cycle_s: Option<f64>,
}
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Eyes {
    pub offset: [i32; 2],
    pub open: String,
    pub closed: String,
}
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Mouth {
    pub round: Option<String>,
    pub flat: Option<String>,
    pub offset: [i32; 2],
    pub closed: String,
    pub half: Option<String>,
    pub open: Option<String>,
}
#[derive(Debug, Deserialize, Default)]
#[serde(deny_unknown_fields)]
pub struct Variant {
    #[serde(default)]
    pub eyes: EyeOverride,
    #[serde(default)]
    pub mouth: MouthOverride,
}
#[derive(Debug, Deserialize, Default)]
#[serde(deny_unknown_fields)]
pub struct EyeOverride {
    pub open: Option<String>,
    pub closed: Option<String>,
}
#[derive(Debug, Deserialize, Default)]
#[serde(deny_unknown_fields)]
pub struct MouthOverride {
    pub round: Option<String>,
    pub flat: Option<String>,
    pub closed: Option<String>,
    pub half: Option<String>,
    pub open: Option<String>,
}

impl Animation {
    pub fn validate(&self, duration: f64) -> Vec<(String, String)> {
        let mut issues = vec![];
        if self.version != 1 {
            issues.push(("version".into(), "chỉ hỗ trợ phiên bản 1".into()));
        }
        if self.actors.is_empty() {
            issues.push(("actors".into(), "cần ít nhất một nhân vật".into()));
        }
        let mut ids = HashSet::new();
        for (i, a) in self.actors.iter().enumerate() {
            let mut err = |p: &str, m: &str| issues.push((format!("actors[{i}].{p}"), m.into()));
            if a.id.trim().is_empty() || !ids.insert(&a.id) {
                err("id", "ID trống hoặc trùng")
            }
            if a.rig.trim().is_empty() {
                err("rig", "thiếu đường dẫn")
            }
            if a.start < 0. || a.end <= a.start || a.end > duration + 1e-6 || a.end > 36000. {
                err("end", "khoảng nhân vật phải nằm trong phần hình")
            }
            if let Some(id) = &a.look_at {
                if id == &a.id || !self.actors.iter().any(|target| &target.id == id) {
                    err("look_at", "cần ID của một nhân vật khác")
                }
            }
            if !matches!(a.facing.as_str(), "left" | "right" | "auto") {
                err("facing", "cần left, right hoặc auto")
            }
            if !(0.0..=1.0).contains(&a.opacity) {
                err("opacity", "ngoài 0..1")
            }
            if a.scale <= 0. {
                err("scale", "phải dương")
            }
            if a.fade_in < 0. || a.fade_out < 0. || a.fade_in + a.fade_out > a.end - a.start + 1e-9
            {
                err("fade_in", "khoảng mờ không hợp lệ")
            }
            if a.path.is_empty() {
                err("path", "thiếu điểm neo")
            }
            for (j, &[t, x, y]) in a.path.iter().enumerate() {
                if t < a.start
                    || t > a.end
                    || (j > 0 && t <= a.path[j - 1][0])
                    || x.abs() > 1e6
                    || y.abs() > 1e6
                {
                    err(
                        &format!("path[{j}]"),
                        "thời gian phải tăng, tọa độ trong ±1000000",
                    )
                }
            }
            let mut last = a.start;
            for (j, k) in a.actions.iter().enumerate() {
                if k.start < last || k.end <= k.start || k.end > a.end {
                    err(
                        &format!("actions[{j}].start"),
                        "động tác chồng nhau hoặc ngoài khoảng",
                    )
                }
                last = k.end;
            }
            for (j, k) in a.expressions.iter().enumerate() {
                if k.t < a.start || k.t >= a.end || (j > 0 && k.t <= a.expressions[j - 1].t) {
                    err(
                        &format!("expressions[{j}].t"),
                        "mốc biểu cảm phải tăng trong khoảng",
                    )
                }
            }
            if let Some(l) = &a.lip_sync {
                if l.start < a.start
                    || l.end > a.end
                    || (l.end * 1e6).round() <= (l.start * 1e6).round()
                {
                    err(
                        "lip_sync",
                        "cần start < end và nằm trong thời gian nhân vật",
                    );
                }
            }
            if let Some(b) = &a.blink {
                if !matches!(b.mode.as_str(), "auto" | "manual" | "off")
                    || (b.mode == "off" && !b.at.is_empty())
                {
                    err("blink.mode", "cần auto, manual hoặc off không kèm mốc")
                }
                if b.at.iter().any(|&t| t < a.start || t >= a.end) {
                    err("blink.at", "ngoài khoảng nhân vật")
                }
            }
        }
        issues
    }
}
impl Rig {
    pub fn validate(&self, a: &Actor) -> Result<(), String> {
        if self.version != 1
            || self
                .size
                .iter()
                .any(|&n| n == 0 || n > 8192 || !(1.0..=8192.).contains(&(n as f64 * a.scale)))
        {
            return Err("version hoặc size × scale không hợp lệ (1..8192 px)".into());
        }
        if self
            .anchor
            .iter()
            .chain(&self.eyes.offset)
            .chain(&self.mouth.offset)
            .chain(self.poses.values().flat_map(|p| p.face.iter()))
            .any(|&x| x.unsigned_abs() > 32768)
        {
            return Err("điểm neo hoặc offset vượt giới hạn".into());
        }
        if a.lip_sync.is_some() && (self.mouth.open.is_none() || self.mouth.half.is_none()) {
            return Err("lip_sync cần cả mouth.closed, mouth.half và mouth.open".into());
        }
        if self.expressions.contains_key("default") {
            return Err("default là tên dành riêng để trở lại biểu cảm gốc".into());
        }
        if !self.actions.contains_key("idle") {
            return Err("thiếu actions.idle".into());
        }
        for (name, c) in &self.actions {
            let n = c.stride_px.iter().chain(c.cycle_s.iter()).count();
            if c.poses.is_empty()
                || n > 1
                || (c.poses.len() > 1 && n != 1)
                || c.stride_px
                    .iter()
                    .chain(c.cycle_s.iter())
                    .any(|&v| v < 1e-6)
            {
                return Err(format!(
                    "actions.{name}: kiểm tra poses, stride_px và cycle_s"
                ));
            }
            for p in &c.poses {
                if !self.poses.contains_key(p) {
                    return Err(format!("actions.{name}: thiếu poses.{p}"));
                }
            }
        }
        for k in &a.actions {
            if !self.actions.contains_key(&k.name)
                && !self.skeleton.as_ref().is_some_and(|s| s.plan.actions.contains_key(&k.name)) {
                return Err(format!("thiếu actions.{}", k.name));
            }
        }
        for k in &a.expressions {
            if k.name != "default" && !self.expressions.contains_key(&k.name) {
                return Err(format!("thiếu expressions.{}", k.name));
            }
        }
        Ok(())
    }
}
