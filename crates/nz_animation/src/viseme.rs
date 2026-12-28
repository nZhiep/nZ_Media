//! Overlay half-open intervals on a sparse, immutable energy track.
use crate::lip::Shape;
use crate::Rig;
use serde::Deserialize;

#[derive(Clone, Copy, Debug, Deserialize, serde::Serialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Viseme {
    Closed,
    Half,
    Open,
    Round,
    Flat,
}

impl From<Shape> for Viseme {
    fn from(s: Shape) -> Self {
        match s {
            Shape::Closed => Self::Closed,
            Shape::Half => Self::Half,
            Shape::Open => Self::Open,
        }
    }
}

pub type Track = Vec<(i64, Viseme)>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Marks {
    version: u32,
    #[serde(default)]
    manual: Vec<Mark>,
    #[serde(default)]
    aligned: Vec<Mark>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Mark {
    start: f64,
    end: f64,
    shape: Viseme,
}

#[derive(Clone, Copy)]
struct Span {
    start: i64,
    end: i64,
    shape: Viseme,
}

fn spans(name: &str, marks: &[Mark], duration: i64, rig: &Rig) -> Result<Vec<Span>, String> {
    let mut result = Vec::with_capacity(marks.len());
    let mut last = 0;
    for (i, m) in marks.iter().enumerate() {
        let start = (m.start * 1e6).round() as i64;
        let end = (m.end * 1e6).round() as i64;
        if !m.start.is_finite()
            || !m.end.is_finite()
            || m.start < 0.
            || start >= end
            || end > duration
        {
            return Err(format!(
                "{name}[{i}] cần 0 ≤ start < end ≤ {:.6} giây",
                duration as f64 / 1e6
            ));
        }
        if start < last {
            return Err(format!("{name}[{i}] chồng mốc trước hoặc sai thứ tự"));
        }
        let missing = match m.shape {
            Viseme::Round => rig.mouth.round.is_none(),
            Viseme::Flat => rig.mouth.flat.is_none(),
            Viseme::Open => rig.mouth.open.is_none(),
            Viseme::Half => rig.mouth.half.is_none(),
            Viseme::Closed => false,
        };
        if missing {
            return Err(format!(
                "{name}[{i}] thiếu ảnh mouth.{}",
                format!("{:?}", m.shape).to_lowercase()
            ));
        }
        last = end;
        result.push(Span {
            start,
            end,
            shape: m.shape,
        });
    }
    Ok(result)
}

impl Marks {
    pub fn apply(
        &self,
        rig: &Rig,
        origin: i64,
        duration: i64,
        energy: Track,
    ) -> Result<Track, String> {
        if self.version != 1 {
            return Err("chỉ hỗ trợ visemes version 1".into());
        }
        let manual = spans("manual", &self.manual, duration, rig)?;
        let aligned = spans("aligned", &self.aligned, duration, rig)?;
        Ok(merge(&manual, &aligned, origin, energy))
    }
}

fn merge(manual: &[Span], aligned: &[Span], origin: i64, energy: Track) -> Track {
    if manual.is_empty() && aligned.is_empty() {
        return energy;
    }
    let mut times: Vec<_> = energy.iter().map(|e| e.0).collect();
    times.extend(
        manual
            .iter()
            .chain(aligned)
            .flat_map(|s| [origin + s.start, origin + s.end]),
    );
    times.sort_unstable();
    times.dedup();
    let mut result = Vec::new();
    let mut prev = Viseme::Closed;
    let (mut a, mut b, mut c) = (0, 0, 0);
    for t in times {
        let local = t - origin;
        while a < manual.len() && manual[a].end <= local {
            a += 1;
        }
        while b < aligned.len() && aligned[b].end <= local {
            b += 1;
        }
        while c < energy.len() && energy[c].0 <= t {
            c += 1;
        }
        let next = manual
            .get(a)
            .filter(|s| s.start <= local)
            .or_else(|| aligned.get(b).filter(|s| s.start <= local))
            .map(|s| s.shape)
            .unwrap_or_else(|| {
                if c > 0 {
                    energy[c - 1].1
                } else {
                    Viseme::Closed
                }
            });
        if next != prev {
            result.push((t, next));
            prev = next;
        }
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use Viseme::*;
    #[test]
    fn hand_correction_resumes_current_lower_priority_state() {
        let manual = [Span {
            start: 3,
            end: 8,
            shape: Closed,
        }];
        let aligned = [
            Span {
                start: 2,
                end: 5,
                shape: Round,
            },
            Span {
                start: 5,
                end: 9,
                shape: Flat,
            },
        ];
        let energy = vec![(101, Open), (104, Half), (110, Closed)];
        assert_eq!(
            merge(&manual, &aligned, 100, energy),
            vec![
                (101, Open),
                (102, Round),
                (103, Closed),
                (108, Flat),
                (109, Half),
                (110, Closed)
            ]
        );
    }

    #[test]
    fn abutting_marks_close_at_the_end_even_over_silence() {
        let manual = [
            Span {
                start: 0,
                end: 1,
                shape: Round,
            },
            Span {
                start: 1,
                end: 2,
                shape: Flat,
            },
        ];
        assert_eq!(
            merge(&manual, &[], 40, vec![]),
            vec![(40, Round), (41, Flat), (42, Closed)]
        );
    }
}
