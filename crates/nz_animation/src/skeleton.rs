//! Data-only 2D joint hierarchy. All samples are evaluated from absolute time.
use serde::Deserialize;
use std::collections::BTreeMap;
type Point = [f64; 2];

fn default_bend() -> i8 {
    1
}
fn default_true() -> bool {
    true
}
fn default_one() -> f64 {
    1.0
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Skeleton {
    pub library: String,
    pub bones: Vec<Bone>,
    pub face_bone: Option<String>,
    #[serde(default)]
    pub ik_chains: Vec<IkChain>,
    #[serde(default)]
    pub terrain: Option<Terrain>,
    #[serde(skip)]
    pub plan: Plan,
}

/// Khai báo chuỗi 2 xương (vai→khuỷu→tay hoặc hông→gối→chân) để giải IK giải tích.
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct IkChain {
    pub id: String,
    pub upper: String,
    pub lower: String,
    pub tip: Point,
    #[serde(default = "default_bend")]
    pub bend: i8,
}

/// Mặt đất gấp khúc theo trục X (tọa độ Y hướng xuống) để thích ứng chân khi đi trên dốc.
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Terrain {
    pub points: Vec<Point>,
    #[serde(default = "default_true")]
    pub clamp_feet: bool,
    #[serde(default)]
    pub snap_feet: bool,
}

impl Terrain {
    /// Nội suy tuyến tính cao độ mặt đất `y` tại vị trí ngang `x` (kẹp ở hai đầu).
    pub fn sample_y(&self, x: f64) -> f64 {
        let pts = &self.points;
        if pts.is_empty() {
            return 0.0;
        }
        if x.is_nan() || x <= pts[0][0] {
            return pts[0][1];
        }
        let last = pts.len() - 1;
        if x >= pts[last][0] {
            return pts[last][1];
        }
        let k = pts.partition_point(|p| p[0] <= x);
        let i = k.saturating_sub(1).min(last - 1);
        let (x0, y0) = (pts[i][0], pts[i][1]);
        let (x1, y1) = (pts[i + 1][0], pts[i + 1][1]);
        let u = if x1 > x0 { (x - x0) / (x1 - x0) } else { 0.0 };
        y0 + (y1 - y0) * u
    }
}

/// Mục tiêu IK theo thời gian `[t, tx, ty]` cho một chuỗi `IkChain`.
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct IkTarget {
    pub chain: String,
    pub keys: Vec<[f64; 3]>,
    #[serde(default = "default_one")]
    pub weight: f64,
    #[serde(default)]
    pub foot: bool,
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
    #[serde(default)]
    pub ik_targets: Vec<IkTarget>,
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
#[derive(Clone, Debug)]
struct CompiledIkChain {
    upper_idx: usize,
    lower_idx: usize,
    tip: Point,
    bend: i8,
    descendants: Vec<usize>,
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
    ik_chains: BTreeMap<String, CompiledIkChain>,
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
        // Kiểm tra địa hình (nếu có)
        if let Some(terrain) = &self.terrain {
            if terrain.points.len() < 2 {
                return Err("terrain.points cần ít nhất 2 điểm".into());
            }
            let mut prev_x = f64::NEG_INFINITY;
            for (ti, p) in terrain.points.iter().enumerate() {
                if !bounded(p) || p[0] <= prev_x {
                    return Err(format!(
                        "terrain.points[{ti}] cần x tăng nghiêm ngặt và tọa độ hữu hạn"
                    ));
                }
                prev_x = p[0];
            }
        }
        // Biên dịch và kiểm tra các chuỗi 2-bone IK
        for (ci, chain) in self.ik_chains.iter().enumerate() {
            if chain.id.trim().is_empty() || plan.ik_chains.contains_key(&chain.id) {
                return Err(format!("ik_chains[{ci}].id trống hoặc trùng"));
            }
            if chain.bend != 1 && chain.bend != -1 {
                return Err(format!("ik_chains[{ci}].bend chỉ nhận 1 hoặc -1"));
            }
            if !bounded(&chain.tip) || chain.tip[0].hypot(chain.tip[1]) <= 1e-6 {
                return Err(format!("ik_chains[{ci}].tip cần độ dài khác 0"));
            }
            let upper_idx = lookup(&chain.upper)?;
            let lower_idx = lookup(&chain.lower)?;
            if plan.parents[lower_idx] != Some(upper_idx) {
                return Err(format!(
                    "ik_chains[{}]: lower `{}` phải là con trực tiếp của upper `{}`",
                    chain.id, chain.lower, chain.upper
                ));
            }
            let lower_at = self.bones[lower_idx].at;
            if lower_at[0].hypot(lower_at[1]) <= 1e-6 {
                return Err(format!(
                    "ik_chains[{}]: khoảng cách xương upper→lower phải khác 0",
                    chain.id
                ));
            }
            // Thu thập toàn bộ xương con/cháu nằm dưới upper theo thứ tự topo (trừ upper và lower).
            let mut in_subtree = vec![false; self.bones.len()];
            in_subtree[upper_idx] = true;
            in_subtree[lower_idx] = true;
            let mut descendants = Vec::new();
            for &idx in &plan.order {
                if idx == upper_idx || idx == lower_idx {
                    continue;
                }
                if let Some(p) = plan.parents[idx] {
                    if in_subtree[p] {
                        in_subtree[idx] = true;
                        descendants.push(idx);
                    }
                }
            }
            plan.ik_chains.insert(
                chain.id.clone(),
                CompiledIkChain {
                    upper_idx,
                    lower_idx,
                    tip: chain.tip,
                    bend: chain.bend,
                    descendants,
                },
            );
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
            // Kiểm tra chồng lấn theo TỪNG xương để cho phép 2 chân cùng trụ (double support).
            let mut end_by_bone: BTreeMap<usize, f64> = BTreeMap::new();
            for pin in &clip.contacts {
                let bone_idx = lookup(&pin.bone)?;
                let prev_end = end_by_bone.get(&bone_idx).copied().unwrap_or(0.0);
                if !bounded(&pin.point)
                    || pin.start < prev_end - 1e-9
                    || pin.start < 0.
                    || pin.end <= pin.start
                    || pin.release < 0.
                    || pin.end + pin.release > clip.duration + 1e-9
                {
                    return Err(format!(
                        "{name}.contacts cần khoảng tiếp đất hợp lệ, không chồng nhau trên cùng xương"
                    ));
                }
                end_by_bone.insert(bone_idx, pin.end + pin.release);
            }
            for (ti, target) in clip.ik_targets.iter().enumerate() {
                if !plan.ik_chains.contains_key(&target.chain) {
                    return Err(format!(
                        "{name}.ik_targets[{ti}] không có chuỗi IK `{}`",
                        target.chain
                    ));
                }
                if !(0.0..=1.0).contains(&target.weight) || !target.weight.is_finite() {
                    return Err(format!("{name}.ik_targets[{ti}].weight phải nằm trong 0..1"));
                }
                if target.keys.is_empty() {
                    return Err(format!("{name}.ik_targets[{ti}].keys không được rỗng"));
                }
                let mut prev = -1.0;
                for k in &target.keys {
                    if !(0.0..=clip.duration).contains(&k[0]) || k[0] <= prev || !bounded(&k[1..]) {
                        return Err(format!(
                            "{name}.ik_targets[{ti}].keys sai thứ tự, thời gian hoặc tọa độ"
                        ));
                    }
                    prev = k[0];
                }
            }
        }
        plan.actions = lib.actions;
        self.plan = plan;
        self.plan.rest = self.joints(None, 0.);
        Ok(())
    }

    pub fn joints(&self, clip: Option<&Clip>, time: f64) -> Vec<Joint> {
        let mut joints = vec![Joint::default(); self.bones.len()];
        let mut locals = vec![[0.0; 3]; self.bones.len()];
        for &i in &self.plan.order {
            let bone = &self.bones[i];
            let parent = self.plan.parents[i].map(|p| joints[p]).unwrap_or_default();
            let [mut angle, dx, dy] = clip
                .and_then(|c| c.tracks.get(&bone.id))
                .map_or([0.; 3], |keys| interpolate(keys, time));
            if let Some([min, max]) = bone.limits {
                angle = angle.clamp(min, max);
            }
            locals[i] = [angle, dx, dy];
            let [x, y] = parent.map([bone.at[0] + dx, bone.at[1] + dy]);
            joints[i] = Joint {
                x,
                y,
                angle: parent.angle + angle,
            };
        }
        if let Some(c) = clip {
            for target in &c.ik_targets {
                if target.weight <= 0.0 {
                    continue;
                }
                if let Some(chain) = self.plan.ik_chains.get(&target.chain) {
                    let [tx, mut ty] = interpolate_point(&target.keys, time);
                    if target.foot {
                        if let Some(terrain) = &self.terrain {
                            let gy = terrain.sample_y(tx);
                            if terrain.snap_feet {
                                ty = gy;
                            } else if terrain.clamp_feet {
                                ty = ty.min(gy);
                            }
                        }
                    }
                    self.solve_two_bone_ik(chain, [tx, ty], target.weight, &mut locals, &mut joints);
                }
            }
        }
        joints
    }

    fn solve_two_bone_ik(
        &self,
        chain: &CompiledIkChain,
        target: Point,
        weight: f64,
        locals: &mut [[f64; 3]],
        joints: &mut [Joint],
    ) {
        let u = chain.upper_idx;
        let l = chain.lower_idx;
        let u_bone = &self.bones[u];
        let l_bone = &self.bones[l];
        let u_parent = self.plan.parents[u].map(|p| joints[p]).unwrap_or_default();

        let [_, u_dx, u_dy] = locals[u];
        let [ux, uy] = u_parent.map([u_bone.at[0] + u_dx, u_bone.at[1] + u_dy]);

        let [_, l_dx, l_dy] = locals[l];
        let l_off_x = l_bone.at[0] + l_dx;
        let l_off_y = l_bone.at[1] + l_dy;
        let l1 = l_off_x.hypot(l_off_y);
        let l2 = chain.tip[0].hypot(chain.tip[1]);
        if l1 <= 1e-6 || l2 <= 1e-6 {
            return;
        }
        let rest_upper_dir = l_off_y.atan2(l_off_x);
        let rest_lower_dir = chain.tip[1].atan2(chain.tip[0]);

        let vx = target[0] - ux;
        let vy = target[1] - uy;
        let raw_d = vx.hypot(vy);
        let base_angle = if raw_d < 1e-6 {
            u_parent.angle.to_radians() + rest_upper_dir
        } else {
            vy.atan2(vx)
        };
        let min_d = (l1 - l2).abs() + 1e-4;
        let max_d = (l1 + l2 - 1e-4).max(min_d);
        let d = raw_d.clamp(min_d, max_d);

        let cos_a = ((l1 * l1 + d * d - l2 * l2) / (2.0 * l1 * d)).clamp(-1.0, 1.0);
        let cos_b = ((l1 * l1 + l2 * l2 - d * d) / (2.0 * l1 * l2)).clamp(-1.0, 1.0);
        let a = cos_a.acos();
        let b = cos_b.acos();
        let sign = chain.bend as f64;

        let upper_seg_world = base_angle - sign * a;
        let upper_world = upper_seg_world - rest_upper_dir;
        let ik_u_local = (upper_world - u_parent.angle.to_radians()).to_degrees();

        let lower_seg_world = upper_seg_world + sign * (std::f64::consts::PI - b);
        let lower_world = lower_seg_world - rest_lower_dir;
        let ik_l_local = (lower_world - upper_world).to_degrees();

        let w = weight.clamp(0.0, 1.0);
        let mut final_u = locals[u][0] + shortest_angle_delta_deg(locals[u][0], ik_u_local) * w;
        let mut final_l = locals[l][0] + shortest_angle_delta_deg(locals[l][0], ik_l_local) * w;
        if let Some([min, max]) = u_bone.limits {
            final_u = final_u.clamp(min, max);
        }
        if let Some([min, max]) = l_bone.limits {
            final_l = final_l.clamp(min, max);
        }
        locals[u][0] = final_u;
        locals[l][0] = final_l;

        joints[u] = Joint {
            x: ux,
            y: uy,
            angle: u_parent.angle + final_u,
        };
        let [lx, ly] = joints[u].map([l_off_x, l_off_y]);
        joints[l] = Joint {
            x: lx,
            y: ly,
            angle: joints[u].angle + final_l,
        };
        for &d_idx in &chain.descendants {
            let db = &self.bones[d_idx];
            let dp = self.plan.parents[d_idx].map(|p| joints[p]).unwrap_or_default();
            let [da, ddx, ddy] = locals[d_idx];
            let [x, y] = dp.map([db.at[0] + ddx, db.at[1] + ddy]);
            joints[d_idx] = Joint {
                x,
                y,
                angle: dp.angle + da,
            };
        }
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
        let mut locks = Vec::new();
        if let Some(c) = clip {
            for p in &c.contacts {
                if time + 1e-9 >= p.start && time + 1e-9 < p.end + p.release {
                    let id = self.plan.ids[&p.bone];
                    let then = self.joints(Some(c), p.start)[id].map(p.point);
                    let now = joints[id].map(p.point);
                    let weight = if time <= p.end {
                        1.
                    } else if p.release > 0. {
                        (1. - (time - p.end) / p.release).clamp(0., 1.)
                    } else {
                        0.
                    };
                    locks.push(Lock {
                        then,
                        now,
                        age: (time - p.start).max(0.),
                        weight,
                    });
                }
            }
        }
        let lock = locks.first().copied();
        Pose { joints, lock, locks }
    }
}
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Lock {
    pub then: Point,
    pub now: Point,
    pub age: f64,
    pub weight: f64,
}
pub struct Pose {
    pub joints: Vec<Joint>,
    pub lock: Option<Lock>,
    pub locks: Vec<Lock>,
}
fn shortest_angle_delta_deg(from: f64, to: f64) -> f64 {
    ((to - from) + 180.0).rem_euclid(360.0) - 180.0
}
fn interpolate_point(keys: &[[f64; 3]], t: f64) -> Point {
    let n = keys.partition_point(|k| k[0] <= t);
    let a = keys[n.saturating_sub(1)];
    let b = keys[n.min(keys.len() - 1)];
    let u = if b[0] > a[0] {
        (t - a[0]) / (b[0] - a[0])
    } else {
        0.
    };
    [a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u]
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

    fn make_arm_skel(bend: i8, upper_limits: Option<Point>, lower_limits: Option<Point>, terrain: Option<Terrain>) -> Skeleton {
        Skeleton {
            library: "moves.json".into(),
            face_bone: None,
            terrain,
            ik_chains: vec![IkChain {
                id: "arm_ik".into(),
                upper: "upper".into(),
                lower: "lower".into(),
                tip: [40.0, 0.0],
                bend,
            }],
            bones: vec![
                Bone { id: "upper".into(), parent: None, at: [0.0, 0.0], pivot: [0.0, 0.0], image: None, limits: upper_limits, z: 0 },
                Bone { id: "lower".into(), parent: Some("upper".into()), at: [50.0, 0.0], pivot: [0.0, 0.0], image: None, limits: lower_limits, z: 1 },
                Bone { id: "tip_socket".into(), parent: Some("lower".into()), at: [40.0, 0.0], pivot: [0.0, 0.0], image: None, limits: None, z: 2 },
            ],
            plan: Plan::default(),
        }
    }

    #[test]
    fn clamp_endpoints_interpolate_all_channels() {
        let keys = [[0.2, 10., 0., -2.], [0.6, 90., 6., 8.]];
        assert_eq!(interpolate(&keys, 0.), [10., 0., -2.]);
        for (v, w) in interpolate(&keys, 0.4).into_iter().zip([50., 3., 3.]) {
            assert!((v - w).abs() < 1e-8);
        }
        assert_eq!(interpolate(&keys, 0.8), [90., 6., 8.]);
    }

    #[test]
    fn two_bone_ik_reaches_target_both_bends_and_propagates_descendant() {
        for bend in [1, -1] {
            let mut skel = make_arm_skel(bend, None, None, None);
            let target = [60.0, 30.0];
            let mut actions = BTreeMap::new();
            actions.insert("reach".into(), Clip {
                duration: 1.0,
                repeat: false,
                tracks: BTreeMap::new(),
                contacts: vec![],
                ik_targets: vec![IkTarget {
                    chain: "arm_ik".into(),
                    keys: vec![[0.0, target[0], target[1]]],
                    weight: 1.0,
                    foot: false,
                }],
            });
            skel.compile(Library { version: 1, actions }).unwrap();
            let pose = skel.pose("reach", 0.5);
            let lower_tip = pose.joints[1].map([40.0, 0.0]);
            let socket = [pose.joints[2].x, pose.joints[2].y];
            let err = (lower_tip[0] - target[0]).hypot(lower_tip[1] - target[1]);
            assert!(err < 1e-3, "bend={bend}: tip={lower_tip:?}, target={target:?}, err={err}");
            assert!((socket[0] - lower_tip[0]).hypot(socket[1] - lower_tip[1]) < 1e-6);
            // Xác nhận góc gập đúng dấu bend (+1 / -1)
            let knee_y = pose.joints[1].y;
            if bend == 1 {
                assert!(knee_y < 15.0, "bend=+1 phải gập về phía -Y trước khi chạm mục tiêu, got {knee_y}");
            } else {
                assert!(knee_y > 15.0, "bend=-1 phải gập về phía +Y, got {knee_y}");
            }
        }
    }

    #[test]
    fn two_bone_ik_handles_overextension_zero_distance_and_limits() {
        let mut skel = make_arm_skel(1, Some([-45.0, 45.0]), Some([-90.0, 90.0]), None);
        let mut actions = BTreeMap::new();
        actions.insert("edge".into(), Clip {
            duration: 2.0,
            repeat: false,
            tracks: BTreeMap::new(),
            contacts: vec![],
            ik_targets: vec![IkTarget {
                chain: "arm_ik".into(),
                keys: vec![[0.0, 500.0, 0.0], [1.0, 0.0, 0.0], [2.0, 0.0, 300.0]],
                weight: 1.0,
                foot: false,
            }],
        });
        skel.compile(Library { version: 1, actions }).unwrap();
        for t in [0.0, 0.5, 1.0, 2.0] {
            let pose = skel.pose("edge", t);
            for j in &pose.joints {
                assert!(j.x.is_finite() && j.y.is_finite() && j.angle.is_finite());
            }
            assert!((-45.0 - 1e-6..=45.0 + 1e-6).contains(&pose.joints[0].angle));
            let local_l = pose.joints[1].angle - pose.joints[0].angle;
            assert!((-90.0 - 1e-6..=90.0 + 1e-6).contains(&local_l));
        }
    }

    #[test]
    fn terrain_clamps_and_snaps_foot_ik_on_slope() {
        // Mặt đất dốc từ (0, 60) đến (100, 20) → tại x=50, y=40
        let terrain_clamp = Terrain { points: vec![[0.0, 60.0], [100.0, 20.0]], clamp_feet: true, snap_feet: false };
        assert!((terrain_clamp.sample_y(50.0) - 40.0).abs() < 1e-6);

        let mut skel = make_arm_skel(-1, None, None, Some(terrain_clamp));
        let mut actions = BTreeMap::new();
        actions.insert("step".into(), Clip {
            duration: 1.0,
            repeat: false,
            tracks: BTreeMap::new(),
            contacts: vec![],
            ik_targets: vec![IkTarget {
                chain: "arm_ik".into(),
                keys: vec![[0.0, 50.0, 80.0]], // Cố tình thấp hơn mặt đất (y=80 > 40)
                weight: 1.0,
                foot: true,
            }],
        });
        skel.compile(Library { version: 1, actions }).unwrap();
        let tip = skel.pose("step", 0.0).joints[1].map([40.0, 0.0]);
        assert!((tip[1] - 40.0).abs() < 1e-3, "clamp_feet phải chặn bàn chân tại y=40, got {tip:?}");

        // Chế độ snap_feet kéo bàn chân từ trên không xuống bám dốc y=40
        let terrain_snap = Terrain { points: vec![[0.0, 60.0], [100.0, 20.0]], clamp_feet: true, snap_feet: true };
        let mut skel2 = make_arm_skel(-1, None, None, Some(terrain_snap));
        let mut actions2 = BTreeMap::new();
        actions2.insert("slope".into(), Clip {
            duration: 1.0,
            repeat: false,
            tracks: BTreeMap::new(),
            contacts: vec![],
            ik_targets: vec![IkTarget {
                chain: "arm_ik".into(),
                keys: vec![[0.0, 50.0, 10.0]],
                weight: 1.0,
                foot: true,
            }],
        });
        skel2.compile(Library { version: 1, actions: actions2 }).unwrap();
        let tip2 = skel2.pose("slope", 0.0).joints[1].map([40.0, 0.0]);
        assert!((tip2[1] - 40.0).abs() < 1e-3, "snap_feet phải kéo bàn chân bám dốc y=40, got {tip2:?}");
    }

    #[test]
    fn dual_foot_contacts_overlap_across_different_bones_but_reject_same_bone() {
        let make_two_feet = |contacts: Vec<Contact>| {
            let mut skel = Skeleton {
                library: "moves.json".into(),
                face_bone: None,
                ik_chains: vec![],
                terrain: None,
                bones: vec![
                    Bone { id: "foot_l".into(), parent: None, at: [10.0, 50.0], pivot: [0.0, 0.0], image: None, limits: None, z: 0 },
                    Bone { id: "foot_r".into(), parent: None, at: [30.0, 50.0], pivot: [0.0, 0.0], image: None, limits: None, z: 1 },
                ],
                plan: Plan::default(),
            };
            let mut actions = BTreeMap::new();
            actions.insert("stand".into(), Clip {
                duration: 1.0,
                repeat: false,
                tracks: BTreeMap::new(),
                contacts,
                ik_targets: vec![],
            });
            skel.compile(Library { version: 1, actions }).map(|_| skel)
        };

        // Hai xương khác nhau cùng tiếp đất → hợp lệ và trả về đủ 2 lock
        let ok_skel = make_two_feet(vec![
            Contact { bone: "foot_l".into(), point: [0.0, 0.0], start: 0.0, end: 0.8, release: 0.1 },
            Contact { bone: "foot_r".into(), point: [0.0, 0.0], start: 0.2, end: 0.9, release: 0.0 },
        ]).expect("hai chân khác nhau phải cho phép chồng thời gian trụ");
        let p = ok_skel.pose("stand", 0.5);
        assert_eq!(p.locks.len(), 2);
        assert!(p.lock.is_some());

        // Cùng một xương chồng thời gian tiếp đất → vẫn phải từ chối
        let bad = make_two_feet(vec![
            Contact { bone: "foot_l".into(), point: [0.0, 0.0], start: 0.0, end: 0.6, release: 0.0 },
            Contact { bone: "foot_l".into(), point: [0.0, 0.0], start: 0.4, end: 0.9, release: 0.0 },
        ]);
        assert!(bad.is_err());
    }
}
