//! Data-only 2D joint hierarchy. All samples are evaluated from absolute time.
use serde::Deserialize;
use std::collections::BTreeMap;
type Point = [f64; 2];

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Skeleton {
    pub library: String,
    pub bones: Vec<Bone>,
    pub face_bone: Option<String>,
    #[serde(skip)]
    pub plan: Plan,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Bone {
    pub id: String,
    pub parent: Option<String>,
    pub at: Point,
    #[serde(default)]
    pub pivot: Point,
    pub image: Option<String>,
    pub limits: Option<Point>,
    #[serde(default)]
    pub z: i32,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Library {
    pub version: u32,
    pub actions: BTreeMap<String, Clip>,
}
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Clip {
    pub duration: f64,
    #[serde(default)]
    pub repeat: bool,
    pub tracks: BTreeMap<String, Vec<[f64; 4]>>,
    #[serde(default)]
    pub contacts: Vec<Contact>,
}
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Contact {
    pub bone: String,
    pub point: Point,
    pub start: f64,
    pub end: f64,
    #[serde(default)]
    pub release: f64,
}
#[derive(Debug, Default)]
pub struct Plan {
    pub actions: BTreeMap<String, Clip>,
    pub paint: Vec<usize>,
    pub face: Option<usize>,
    pub rest: Vec<Joint>,
    pub parents: Vec<Option<usize>>,
    order: Vec<usize>,
    ids: BTreeMap<String, usize>,
}

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Joint {
    pub x: f64,
    pub y: f64,
    pub angle: f64,
}
impl Joint {
    pub fn map(self, [dx, dy]: Point) -> Point {
        let (s, c) = self.angle.to_radians().sin_cos();
        [self.x + c * dx - s * dy, self.y + s * dx + c * dy]
    }
}

fn bounded(v: &[f64]) -> bool {
    v.iter().all(|x| x.is_finite() && x.abs() <= 32768.)
}

impl Skeleton {
    pub fn compile(&mut self, lib: Library) -> Result<(), String> {
        if lib.version != 1 || self.bones.is_empty() || self.bones.len() > 256 {
            return Err("cần library version 1 và 1..256 xương".into());
        }
        let mut plan = Plan::default();
        for (i, b) in self.bones.iter().enumerate() {
            if b.id.trim().is_empty() || plan.ids.insert(b.id.clone(), i).is_some() {
                return Err(format!("bones[{i}].id trống hoặc trùng"));
            }
            if !bounded(&b.at)
                || !bounded(&b.pivot)
                || b.limits.is_some_and(|r| !bounded(&r) || r[0] > r[1])
            {
                return Err(format!("bones[{i}] sai at, pivot hoặc limits"));
            }
            plan.paint.push(i);
        }
        plan.paint.sort_by_key(|&i| self.bones[i].z);
        let lookup = |id: &str| {
            plan.ids
                .get(id)
                .copied()
                .ok_or_else(|| format!("không có xương {id}"))
        };
        plan.face = self.face_bone.as_deref().map(lookup).transpose()?;
        for b in &self.bones {
            plan.parents
                .push(b.parent.as_deref().map(lookup).transpose()?);
        }
        let mut done = vec![false; self.bones.len()];
        while plan.order.len() < self.bones.len() {
            let n = plan.order.len();
            for (i, parent) in plan.parents.iter().enumerate() {
                if !done[i] && parent.is_none_or(|p| done[p]) {
                    plan.order.push(i);
                    done[i] = true;
                }
            }
            if n == plan.order.len() {
                return Err("vòng lặp cha–con trong skeleton.bones".into());
            }
        }
        for (name, clip) in &lib.actions {
            if name.trim().is_empty() || !(1e-6..=36000.).contains(&clip.duration) {
                return Err(format!("actions.{name} sai tên hoặc duration"));
            }
            for (id, keys) in &clip.tracks {
                lookup(id)?;
                let mut prev = -1.;
                if keys.is_empty() {
                    return Err(format!("{name}.{id} thiếu mốc"));
                }
                for k in keys {
                    if !(0.0..=clip.duration).contains(&k[0]) || k[0] <= prev || !bounded(&k[1..]) {
                        return Err(format!(
                            "{name}.{id} sai thứ tự, thời gian hoặc giá trị mốc"
                        ));
                    }
                    prev = k[0];
                }
            }
            let mut end = 0.;
            for pin in &clip.contacts {
                lookup(&pin.bone)?;
                if !bounded(&pin.point)
                    || pin.start < end - 1e-9
                    || pin.start < 0.
                    || pin.end <= pin.start
                    || pin.release < 0.
                    || pin.end + pin.release > clip.duration + 1e-9
                {
                    return Err(format!(
                        "{name}.contacts cần khoảng tiếp đất hợp lệ, không chồng nhau"
                    ));
                }
                end = pin.end + pin.release;
            }
        }
        plan.actions = lib.actions;
        self.plan = plan;
        self.plan.rest = self.joints(None, 0.);
        Ok(())
    }

    pub fn joints(&self, clip: Option<&Clip>, time: f64) -> Vec<Joint> {
        let mut joints = vec![Joint::default(); self.bones.len()];
        for &i in &self.plan.order {
            let bone = &self.bones[i];
            let parent = self.plan.parents[i].map(|p| joints[p]).unwrap_or_default();
            let [mut angle, dx, dy] = clip
                .and_then(|c| c.tracks.get(&bone.id))
                .map_or([0.; 3], |keys| interpolate(keys, time));
            if let Some([min, max]) = bone.limits {
                angle = angle.clamp(min, max);
            }
            let [x, y] = parent.map([bone.at[0] + dx, bone.at[1] + dy]);
            joints[i] = Joint {
                x,
                y,
                angle: parent.angle + angle,
            };
        }
        joints
    }

    pub fn pose(&self, name: &str, elapsed: f64) -> Pose {
        let clip = self.plan.actions.get(name);
        let time = clip.map_or(0., |c| {
            if c.repeat {
                let phase = elapsed.rem_euclid(c.duration);
                if phase < 1e-9 || c.duration - phase < 1e-9 {
                    0.
                } else {
                    phase
                }
            } else {
                elapsed.min(c.duration)
            }
        });
        let joints = self.joints(clip, time);
        let lock = clip.and_then(|c| {
            let hit = c
                .contacts
                .iter()
                .find(|p| time + 1e-9 >= p.start && time + 1e-9 < p.end + p.release)?;
            let id = self.plan.ids[&hit.bone];
            let then = self.joints(clip, hit.start)[id].map(hit.point);
            let now = joints[id].map(hit.point);
            let weight = if time <= hit.end {
                1.
            } else {
                1. - (time - hit.end) / hit.release
            };
            Some(Lock {
                then,
                now,
                age: (time - hit.start).max(0.),
                weight,
            })
        });
        Pose { joints, lock }
    }
}
pub struct Lock {
    pub then: Point,
    pub now: Point,
    pub age: f64,
    pub weight: f64,
}
pub struct Pose {
    pub joints: Vec<Joint>,
    pub lock: Option<Lock>,
}
fn interpolate(keys: &[[f64; 4]], t: f64) -> [f64; 3] {
    let n = keys.partition_point(|k| k[0] <= t);
    let a = keys[n.saturating_sub(1)];
    let b = keys[n.min(keys.len() - 1)];
    let u = if b[0] > a[0] {
        (t - a[0]) / (b[0] - a[0])
    } else {
        0.
    };
    std::array::from_fn(|i| a[i + 1] + (b[i + 1] - a[i + 1]) * u)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn clamp_endpoints_interpolate_all_channels() {
        let keys = [[0.2, 10., 0., -2.], [0.6, 90., 6., 8.]];
        assert_eq!(interpolate(&keys, 0.), [10., 0., -2.]);
        for (v, w) in interpolate(&keys, 0.4).into_iter().zip([50., 3., 3.]) {
            assert!((v - w).abs() < 1e-8);
        }
        assert_eq!(interpolate(&keys, 0.8), [90., 6., 8.]);
    }
}
