//! Tầng 2: Dựng mặt nạ nét chữ (`Stroke Mask`) + mảnh nền sạch (`Clean Plate`) + đo ranh giới
//! chuyển câu trong 1 lượt đọc video (không cần lưu hàng trăm PNG `frames/f_*.png` ra ổ cứng).

use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::Path;
use std::time::Instant;

use nz_core::{Error, Frame, Result, Time};
use nz_gpu_d3d11::download_roi;
use rayon::prelude::*;
use serde::{Deserialize, Serialize};

use crate::{
    open_scan_reader, read_next_at_or_after, save_gray_png, save_rgb_png, try_gpu_context,
    FrameDet, ScannedFrame,
};

const MANIFEST_VERSION: u32 = 6;
const INNER_PAD: i32 = 12;
const STATIC_RING_RANGE: f32 = 14.0;
const TRANSITION_MARGIN: f64 = 0.10;
const ROW_GAP_FRAC: f64 = 0.15;
const ROW_MAX_GROW: f64 = 1.6;
const ROW_H_RATIO: f64 = 1.8;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CoverSpec {
    pub id: u32,
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
    pub start: f64,
    pub end: f64,
    pub mode: String,
    #[serde(default)]
    pub color: String,
    #[serde(default)]
    pub note: String,
    #[serde(default)]
    pub always: bool,
    #[serde(default)]
    pub nopad: bool,
    #[serde(default)]
    pub fixed_box: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MaskSpec {
    pub sig: String,
    pub width: u32,
    pub height: u32,
    pub duration: f64,
    #[serde(default = "default_fps")]
    pub fps: f64,
    #[serde(default = "default_iv")]
    pub interval: f64,
    #[serde(default = "default_pad")]
    pub pad_before: f64,
    #[serde(default = "default_pad")]
    pub pad_after: f64,
    #[serde(default = "default_box_pad")]
    pub box_pad: i32,
    #[serde(default)]
    pub refine: bool,
    #[serde(default)]
    pub allow_hevc: bool,
    #[serde(default)]
    pub covers: Vec<CoverSpec>,
    #[serde(default)]
    pub dets: Vec<FrameDet>,
}

fn default_fps() -> f64 {
    30.0
}
fn default_iv() -> f64 {
    0.2
}
fn default_pad() -> f64 {
    0.1
}
fn default_box_pad() -> i32 {
    6
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MaskRegionOut {
    pub start: f64,
    pub end: f64,
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
    pub mask: String,
    pub clean: String,
    pub thr_lo: f32,
    pub thr_hi: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MaskBuildOut {
    pub ok: bool,
    pub regions_count: usize,
    pub clean_count: usize,
    pub backend: String,
    pub seconds: f64,
    pub manifest_path: String,
}

fn even_down(v: i32) -> i32 {
    (v - (v % 2)).max(0)
}

fn even_up(v: i32, limit: i32) -> i32 {
    let u = (v + (v % 2)).min(limit);
    u - (u % 2)
}

pub fn padded_rect(x: i32, y: i32, w: i32, h: i32, vw: i32, vh: i32, pad: i32) -> (i32, i32, i32, i32) {
    let mut x0 = even_down((x - pad).max(0));
    let mut y0 = even_down((y - pad).max(0));
    let x1 = even_up((x + w + pad).min(vw), vw);
    let y1 = even_up((y + h + pad).min(vh), vh);
    let mut rw = (x1 - x0).max(4);
    let mut rh = (y1 - y0).max(4);
    if x0 + rw > vw {
        x0 = even_down(vw - rw).max(0);
        rw = even_down(vw - x0).max(2);
    }
    if y0 + rh > vh {
        y0 = even_down(vh - rh).max(0);
        rh = even_down(vh - y0).max(2);
    }
    (x0, y0, rw, rh)
}

fn boxes_overlap(a: (i32, i32, i32, i32), b: (i32, i32, i32, i32), pad: i32) -> bool {
    !(a.0 + a.2 + pad <= b.0
        || b.0 + b.2 + pad <= a.0
        || a.1 + a.3 + pad <= b.1
        || b.1 + b.3 + pad <= a.1)
}

fn parse_hex_rgb(hex: &str) -> [u8; 3] {
    let s = hex.trim().trim_start_matches('#');
    if s.len() == 3 {
        let b: Vec<u8> = s.bytes().collect();
        let hex2 = format!("{0}{0}{1}{1}{2}{2}", b[0] as char, b[1] as char, b[2] as char);
        if let (Ok(r), Ok(g), Ok(bl)) = (
            u8::from_str_radix(&hex2[0..2], 16),
            u8::from_str_radix(&hex2[2..4], 16),
            u8::from_str_radix(&hex2[4..6], 16),
        ) {
            return [r, g, bl];
        }
    } else if s.len() >= 6 {
        if let (Ok(r), Ok(g), Ok(b)) = (
            u8::from_str_radix(&s[0..2], 16),
            u8::from_str_radix(&s[2..4], 16),
            u8::from_str_radix(&s[4..6], 16),
        ) {
            return [r, g, b];
        }
    }
    [0, 0, 0]
}

fn norm_text(t: &str) -> String {
    t.chars()
        .filter(|c| c.is_alphanumeric())
        .collect::<String>()
        .to_lowercase()
}

fn text_similarity(a: &str, b: &str) -> f64 {
    let na: Vec<char> = norm_text(a).chars().collect();
    let nb: Vec<char> = norm_text(b).chars().collect();
    if na.is_empty() || nb.is_empty() {
        return 0.0;
    }
    if na == nb {
        return 1.0;
    }
    // LCS ratio
    let m = na.len();
    let n = nb.len();
    let mut prev = vec![0usize; n + 1];
    let mut cur = vec![0usize; n + 1];
    for i in 1..=m {
        for j in 1..=n {
            cur[j] = if na[i - 1] == nb[j - 1] {
                prev[j - 1] + 1
            } else {
                prev[j].max(cur[j - 1])
            };
        }
        std::mem::swap(&mut prev, &mut cur);
    }
    (2.0 * prev[n] as f64) / (m + n) as f64
}

fn vote_text(texts: &[String]) -> String {
    let mut cnt: HashMap<&str, usize> = HashMap::new();
    for t in texts {
        *cnt.entry(t.trim()).or_insert(0) += 1;
    }
    cnt.into_iter()
        .max_by(|(ta, ca), (tb, cb)| ca.cmp(cb).then_with(|| ta.len().cmp(&tb.len())))
        .map(|(t, _)| t.to_string())
        .unwrap_or_default()
}

#[derive(Clone)]
struct SpanJob {
    indices: Vec<usize>,
    start: f64,
    end: f64,
    box_rect: (i32, i32, i32, i32),
}

fn expand_span_box(b: (i32, i32, i32, i32), vw: i32, vh: i32, box_pad: i32) -> (i32, i32, i32, i32) {
    let (bx, by, bw, bh) = b;
    let px = box_pad.max(0);
    let py = if px > 0 { px.min((bh / 5).max(4)) } else { 0 };
    let x0 = (bx - px).max(0);
    let y0 = (by - py).max(0);
    let x1 = (bx + bw + px).min(vw);
    let y1 = (by + bh + py).min(vh);
    (x0, y0, (x1 - x0).max(2), (y1 - y0).max(2))
}

fn cover_exceeds_ocr(c: &CoverSpec, spans: &[SpanJob], box_pad: i32) -> bool {
    if spans.is_empty() {
        return true;
    }
    let ux0 = spans.iter().map(|s| s.box_rect.0).min().unwrap();
    let uy0 = spans.iter().map(|s| s.box_rect.1).min().unwrap();
    let ux1 = spans.iter().map(|s| s.box_rect.0 + s.box_rect.2).max().unwrap();
    let uy1 = spans.iter().map(|s| s.box_rect.1 + s.box_rect.3).max().unwrap();
    let v_lim = 14.max(box_pad + 8).max((0.22 * c.h as f64) as i32);
    let h_lim = 40.max(box_pad + 24).max((0.15 * c.w as f64) as i32);
    (uy0 - c.y) > v_lim
        || ((c.y + c.h) - uy1) > v_lim
        || (ux0 - c.x) > h_lim
        || ((c.x + c.w) - ux1) > h_lim
}

#[allow(clippy::too_many_arguments)]
fn sentence_spans_for_cover(
    c: &CoverSpec,
    dets: &[FrameDet],
    iv: f64,
    vw: i32,
    vh: i32,
    pad: (f64, f64),
    end_cap: f64,
    box_pad: i32,
) -> Vec<SpanJob> {
    let c_rect = (c.x, c.y, c.w, c.h);
    type HitEntry = (usize, f64, String, (i32, i32, i32, i32));
    type MatchedBox<'a> = ((i32, i32, i32, i32), &'a str);
    let mut hits: Vec<HitEntry> = Vec::new();
    for (idx, d) in dets.iter().enumerate() {
        let t = d.t;
        if t < c.start - iv * 0.6 || t > c.end + iv * 0.6 {
            continue;
        }
        let mut matched: Vec<MatchedBox<'_>> = Vec::new();
        for b in &d.boxes {
            if b.score < 0.25 || b.text.trim().is_empty() {
                continue;
            }
            let bx = (b.x, b.y, b.w, b.h);
            if boxes_overlap(c_rect, bx, 6) {
                matched.push((bx, b.text.trim()));
            }
        }
        if matched.is_empty() {
            continue;
        }
        matched.sort_by_key(|it| ((it.0 .1 as f64 / it.0 .3.max(1) as f64).round() as i32, it.0 .0));
        let joined: String = matched.iter().map(|it| it.1).collect();
        let x0 = matched.iter().map(|it| it.0 .0).min().unwrap().max(0);
        let y0 = matched.iter().map(|it| it.0 .1).min().unwrap().max(0);
        let x1 = matched.iter().map(|it| it.0 .0 + it.0 .2).max().unwrap().min(vw);
        let y1 = matched.iter().map(|it| it.0 .1 + it.0 .3).max().unwrap().min(vh);
        hits.push((idx, t, joined, (x0, y0, (x1 - x0).max(2), (y1 - y0).max(2))));
    }
    if hits.is_empty() {
        return Vec::new();
    }
    if c.always {
        let x0 = hits.iter().map(|h| h.3 .0).min().unwrap().max(0);
        let y0 = hits.iter().map(|h| h.3 .1).min().unwrap().max(0);
        let x1 = hits.iter().map(|h| h.3 .0 + h.3 .2).max().unwrap().min(vw);
        let y1 = hits.iter().map(|h| h.3 .1 + h.3 .3).max().unwrap().min(vh);
        return vec![SpanJob {
            indices: hits.iter().map(|h| h.0).collect(),
            start: (c.start.max(0.0) * 1000.0).round() / 1000.0,
            end: (c.end.min(end_cap) * 1000.0).round() / 1000.0,
            box_rect: expand_span_box((x0, y0, (x1 - x0).max(2), (y1 - y0).max(2)), vw, vh, box_pad),
        }];
    }

    struct Group {
        indices: Vec<usize>,
        first_t: f64,
        last_t: f64,
        votes: Vec<String>,
        box_rect: (i32, i32, i32, i32),
    }
    let mut groups: Vec<Group> = Vec::new();
    for (idx, t, txt, bx) in hits {
        let merge = if let Some(last) = groups.last() {
            (t - last.last_t <= iv * 1.6) && text_similarity(&vote_text(&last.votes), &txt) >= 0.72
        } else {
            false
        };
        if merge {
            let g = groups.last_mut().unwrap();
            g.indices.push(idx);
            g.last_t = t;
            g.votes.push(txt);
            let gx0 = g.box_rect.0.min(bx.0);
            let gy0 = g.box_rect.1.min(bx.1);
            let gx1 = (g.box_rect.0 + g.box_rect.2).max(bx.0 + bx.2);
            let gy1 = (g.box_rect.1 + g.box_rect.3).max(bx.1 + bx.3);
            g.box_rect = (gx0, gy0, gx1 - gx0, gy1 - gy0);
        } else {
            groups.push(Group {
                indices: vec![idx],
                first_t: t,
                last_t: t,
                votes: vec![txt],
                box_rect: bx,
            });
        }
    }

    let mut spans: Vec<SpanJob> = groups
        .into_iter()
        .map(|g| {
            let s_t = (c.start - iv * 0.5).max(0.0).max(((g.first_t - iv) * 1000.0).round() / 1000.0);
            let mut e_t = (c.end + iv * 0.5).min(((g.last_t + iv) * 1000.0).round() / 1000.0);
            if e_t <= s_t {
                e_t = s_t + (iv * 0.5).max(0.1);
            }
            SpanJob {
                indices: g.indices,
                start: s_t,
                end: e_t,
                box_rect: expand_span_box(g.box_rect, vw, vh, box_pad),
            }
        })
        .collect();

    for i in 0..spans.len().saturating_sub(1) {
        if spans[i].end > spans[i + 1].start || spans[i + 1].start - spans[i].end <= iv * 0.55 {
            let mid = (((spans[i].end + spans[i + 1].start) * 0.5) * 1000.0).round() / 1000.0;
            spans[i].end = mid;
            spans[i + 1].start = mid;
        }
    }
    if !spans.is_empty() && !c.nopad {
        spans[0].start = ((spans[0].start - pad.0).max(0.0) * 1000.0).round() / 1000.0;
        for i in 0..spans.len().saturating_sub(1) {
            if spans[i + 1].start - spans[i].end > 1e-6 {
                let orig_a = spans[i].end;
                let orig_b = spans[i + 1].start;
                let na = ((orig_a + pad.1) * 1000.0).round() / 1000.0;
                let nb = ((orig_b - pad.0) * 1000.0).round() / 1000.0;
                if na > nb {
                    let mid = (((na + nb) * 0.5).clamp(orig_a, orig_b) * 1000.0).round() / 1000.0;
                    spans[i].end = mid;
                    spans[i + 1].start = mid;
                } else {
                    spans[i].end = na;
                    spans[i + 1].start = nb;
                }
            }
        }
        let last = spans.last_mut().unwrap();
        last.end = ((last.end + pad.1).min(end_cap) * 1000.0).round() / 1000.0;
    }
    spans
}

pub fn cluster_rows(boxes: &[(i32, i32, i32, i32)], width: i32, times: &[(f64, f64)]) -> Vec<usize> {
    let n = boxes.len();
    let mut order: Vec<usize> = (0..n).collect();
    order.sort_by(|&a, &b| {
        let ca = boxes[a].1 as f64 + boxes[a].3 as f64 * 0.5;
        let cb = boxes[b].1 as f64 + boxes[b].3 as f64 * 0.5;
        ca.total_cmp(&cb)
    });

    struct Row {
        y0: i32,
        y1: i32,
        maxh: i32,
        minh: i32,
        members: Vec<usize>,
    }
    let mut rows: Vec<Row> = Vec::new();
    let mut out = vec![0usize; n];
    for i in order {
        let (x, y, w, h) = boxes[i];
        let mut best: Option<usize> = None;
        let mut best_ov = 0.0f64;
        for (ri, r) in rows.iter().enumerate() {
            let ov = ((y + h).min(r.y1) - y.max(r.y0)) as f64;
            if ov < 0.5 * h.min(r.y1 - r.y0) as f64 {
                continue;
            }
            let maxh = r.maxh.max(h);
            let minh = r.minh.min(h).max(1);
            if (maxh as f64) > ROW_H_RATIO * (minh as f64) {
                continue;
            }
            if ((y + h).max(r.y1) - y.min(r.y0)) as f64 > ROW_MAX_GROW * (maxh as f64) {
                continue;
            }
            let sim: Vec<usize> = r
                .members
                .iter()
                .copied()
                .filter(|&j| !(times[i].1 <= times[j].0 || times[j].1 <= times[i].0))
                .collect();
            if !sim.is_empty() {
                let ux0 = sim.iter().map(|&j| boxes[j].0).min().unwrap();
                let ux1 = sim.iter().map(|&j| boxes[j].0 + boxes[j].2).max().unwrap();
                if (ux0 - (x + w)).max(x - ux1) as f64 > ROW_GAP_FRAC * width as f64 {
                    continue;
                }
            }
            if ov > best_ov {
                best_ov = ov;
                best = Some(ri);
            }
        }
        let ri = if let Some(ri) = best {
            ri
        } else {
            rows.push(Row {
                y0: y,
                y1: y + h,
                maxh: h,
                minh: h,
                members: Vec::new(),
            });
            rows.len() - 1
        };
        let r = &mut rows[ri];
        r.y0 = r.y0.min(y);
        r.y1 = r.y1.max(y + h);
        r.maxh = r.maxh.max(h);
        r.minh = r.minh.min(h);
        r.members.push(i);
        out[i] = ri;
    }
    out
}

fn sample_indices(idxs: &[usize]) -> Vec<usize> {
    if idxs.len() > 7 {
        let step = (idxs.len() / 7).max(1);
        let mut out: Vec<usize> = idxs.iter().copied().step_by(step).take(6).collect();
        out.push(*idxs.last().unwrap());
        out
    } else {
        idxs.to_vec()
    }
}

fn morph_extreme_2d(src: &[f32], w: usize, h: usize, r: usize, is_max: bool) -> Vec<f32> {
    if r == 0 || w == 0 || h == 0 {
        return src.to_vec();
    }
    // Tách 2 chiều (ngang rồi dọc) — tương đương chính xác MaxFilter/MinFilter (2r+1)x(2r+1)
    let mut tmp = vec![0.0f32; w * h];
    for y in 0..h {
        let row = &src[y * w..(y + 1) * w];
        for x in 0..w {
            let x0 = x.saturating_sub(r);
            let x1 = (x + r).min(w - 1);
            let mut acc = row[x0];
            for &val in row.iter().take(x1 + 1).skip(x0 + 1) {
                acc = if is_max { acc.max(val) } else { acc.min(val) };
            }
            tmp[y * w + x] = acc;
        }
    }
    let mut out = vec![0.0f32; w * h];
    for y in 0..h {
        let y0 = y.saturating_sub(r);
        let y1 = (y + r).min(h - 1);
        for x in 0..w {
            let mut acc = tmp[y0 * w + x];
            for yy in (y0 + 1)..=y1 {
                let v = tmp[yy * w + x];
                acc = if is_max { acc.max(v) } else { acc.min(v) };
            }
            out[y * w + x] = acc;
        }
    }
    out
}

fn box_blur_f32(src: &[f32], w: usize, h: usize, radius: usize) -> Vec<f32> {
    if radius == 0 || w == 0 || h == 0 {
        return src.to_vec();
    }
    // 2 pass box blur xấp xỉ mịn Gaussian
    let mut cur = src.to_vec();
    for _ in 0..2 {
        let mut tmp = vec![0.0f32; w * h];
        for y in 0..h {
            for x in 0..w {
                let x0 = x.saturating_sub(radius);
                let x1 = (x + radius).min(w - 1);
                let mut sum = 0.0f32;
                for xx in x0..=x1 {
                    sum += cur[y * w + xx];
                }
                tmp[y * w + x] = sum / (x1 - x0 + 1) as f32;
            }
        }
        for y in 0..h {
            let y0 = y.saturating_sub(radius);
            let y1 = (y + radius).min(h - 1);
            let cnt = (y1 - y0 + 1) as f32;
            for x in 0..w {
                let mut sum = 0.0f32;
                for yy in y0..=y1 {
                    sum += tmp[yy * w + x];
                }
                cur[y * w + x] = sum / cnt;
            }
        }
    }
    cur
}

fn roi_rgb_bytes(frame: &Frame) -> Vec<u8> {
    let w = frame.width() as usize;
    let h = frame.height() as usize;
    let st = frame.stride();
    let d = frame.data();
    let mut out = Vec::with_capacity(w * h * 3);
    for y in 0..h {
        let row = &d[y * st..y * st + w * 4];
        for px in row.as_chunks::<4>().0 {
            out.extend_from_slice(&[px[0], px[1], px[2]]);
        }
    }
    out
}

fn median_f32(vals: &mut [f32]) -> f32 {
    if vals.is_empty() {
        return 0.0;
    }
    vals.sort_by(|a, b| a.total_cmp(b));
    let m = vals.len() / 2;
    if vals.len() % 2 == 1 {
        vals[m]
    } else {
        0.5 * (vals[m - 1] + vals[m])
    }
}

fn edge_map_rgb(rgb: &[u8], w: usize, h: usize) -> Vec<f32> {
    let mut ch = vec![0.0f32; w * h];
    let mut out = vec![0.0f32; w * h];
    for c in 0..3 {
        for i in 0..w * h {
            ch[i] = rgb[i * 3 + c] as f32;
        }
        let mx = morph_extreme_2d(&ch, w, h, 1, true);
        let mn = morph_extreme_2d(&ch, w, h, 1, false);
        for i in 0..w * h {
            out[i] = out[i].max(mx[i] - mn[i]);
        }
    }
    out
}

fn stable_edges(rois: &[&[u8]], grads: &[Vec<f32>], w: usize, h: usize) -> Option<Vec<bool>> {
    let k = rois.len();
    if k < 3 {
        return None;
    }
    let hw = w * h;
    let mut ux = vec![0.0f32; k * hw];
    let mut uy = vec![0.0f32; k * hw];
    let mut is_strong = vec![false; k * hw];
    for ki in 0..k {
        let rgb = rois[ki];
        let g = &grads[ki];
        for y in 0..h {
            for x in 0..w {
                let i = y * w + x;
                let gx = if x >= 1 && x + 1 < w {
                    let p1 = (i + 1) * 3;
                    let p0 = (i - 1) * 3;
                    ((rgb[p1] as f32 + rgb[p1 + 1] as f32 + rgb[p1 + 2] as f32)
                        - (rgb[p0] as f32 + rgb[p0 + 1] as f32 + rgb[p0 + 2] as f32))
                        / 3.0
                } else {
                    0.0
                };
                let gy = if y >= 1 && y + 1 < h {
                    let p1 = (i + w) * 3;
                    let p0 = (i - w) * 3;
                    ((rgb[p1] as f32 + rgb[p1 + 1] as f32 + rgb[p1 + 2] as f32)
                        - (rgb[p0] as f32 + rgb[p0 + 1] as f32 + rgb[p0 + 2] as f32))
                        / 3.0
                } else {
                    0.0
                };
                let mag = (gx * gx + gy * gy).sqrt() + 1e-6;
                ux[ki * hw + i] = gx / mag;
                uy[ki * hw + i] = gy / mag;
                is_strong[ki * hw + i] = g[i] >= 24.0 && mag >= 6.0;
            }
        }
    }

    let need = ((0.6 * k as f64).ceil() as usize).max(2);
    let mut out = vec![false; hw];
    for i in 0..hw {
        let mut n_str = 0usize;
        let mut sx = 0.0f32;
        let mut sy = 0.0f32;
        for ki in 0..k {
            if is_strong[ki * hw + i] {
                n_str += 1;
                sx += ux[ki * hw + i];
                sy += uy[ki * hw + i];
            }
        }
        if n_str < need {
            continue;
        }
        let norm = (sx * sx + sy * sy).sqrt() + 1e-6;
        let mx = sx / norm;
        let my = sy / norm;
        let mut ok = true;
        for ki in 0..k {
            if is_strong[ki * hw + i] {
                let dot = ux[ki * hw + i] * mx + uy[ki * hw + i] * my;
                if dot < 0.75 {
                    ok = false;
                    break;
                }
            }
        }
        out[i] = ok;
    }
    Some(out)
}

/// Tách mặt nạ nét chữ `u8` (0..255) từ danh sách ảnh ROI `RGB` của cùng 1 câu.
pub fn build_stroke_mask(
    rois: &[&[u8]],
    w: usize,
    h: usize,
    inner_box: (i32, i32, i32, i32),
    clean_roi: Option<&[u8]>,
) -> Vec<u8> {
    let hw = w * h;
    let k = rois.len();
    let ix0 = inner_box.0.clamp(1, (w as i32 - 2).max(1)) as usize;
    let iy0 = inner_box.1.clamp(1, (h as i32 - 2).max(1)) as usize;
    let ix1 = inner_box.2.clamp(ix0 as i32 + 1, (w as i32 - 1).max(ix0 as i32 + 1)) as usize;
    let iy1 = inner_box.3.clamp(iy0 as i32 + 1, (h as i32 - 1).max(iy0 as i32 + 1)) as usize;

    let grads: Vec<Vec<f32>> = rois.iter().map(|r| edge_map_rgb(r, w, h)).collect();
    let mut t_range = vec![0.0f32; hw];
    let mut t_spread = vec![0.0f32; hw];
    if k >= 2 {
        let mut ch_vals = vec![0.0f32; k];
        for i in 0..hw {
            let mut max_ch_range = 0.0f32;
            let mut max_ch_spread = 0.0f32;
            for c in 0..3 {
                for (ki, r) in rois.iter().enumerate() {
                    ch_vals[ki] = r[i * 3 + c] as f32;
                }
                ch_vals.sort_by(|a, b| a.total_cmp(b));
                let full_r = ch_vals[k - 1] - ch_vals[0];
                let sp = if k >= 5 {
                    ch_vals[k - 2] - ch_vals[1]
                } else if k == 4 {
                    (ch_vals[3] - ch_vals[1]).min(ch_vals[2] - ch_vals[0])
                } else {
                    full_r
                };
                max_ch_range = max_ch_range.max(full_r);
                max_ch_spread = max_ch_spread.max(sp);
            }
            t_range[i] = max_ch_range;
            t_spread[i] = max_ch_spread;
        }
    }

    let mut ring_vals = Vec::new();
    let mut ring = vec![true; hw];
    for y in iy0..iy1 {
        for x in ix0..ix1 {
            ring[y * w + x] = false;
        }
    }
    for i in 0..hw {
        if ring[i] {
            ring_vals.push(t_range[i]);
        }
    }
    let static_scene = if k >= 2 && !ring_vals.is_empty() {
        ring_vals.sort_by(|a, b| a.total_cmp(b));
        let p90 = ring_vals[(0.9 * (ring_vals.len() - 1) as f64) as usize];
        p90 <= STATIC_RING_RANGE
    } else {
        false
    };

    let mut g_use = vec![0.0f32; hw];
    let mut t_seed = vec![false; hw];
    let mut t_close = vec![false; hw];
    let mut t_core = vec![false; hw];
    let mut extra_seed: Option<Vec<bool>> = None;

    if static_scene {
        for i in 0..hw {
            let mut mx = 0.0f32;
            for g in &grads {
                mx = mx.max(g[i]);
            }
            g_use[i] = mx;
            t_seed[i] = true;
            t_close[i] = true;
            t_core[i] = true;
        }
    } else {
        let mut col = vec![0.0f32; k];
        for i in 0..hw {
            for ki in 0..k {
                col[ki] = grads[ki][i];
            }
            col.sort_by(|a, b| a.total_cmp(b));
            g_use[i] = if k >= 4 { col[1] } else { col[0] };
            t_seed[i] = t_spread[i] <= 48.0;
            t_close[i] = t_spread[i] <= 52.0;
            t_core[i] = t_spread[i] <= 42.0;
        }
        if let Some(st) = stable_edges(rois, &grads, w, h) {
            let st255: Vec<f32> = st.iter().map(|&b| if b { 255.0 } else { 0.0 }).collect();
            let d2 = morph_extreme_2d(&st255, w, h, 2, true);
            let d8 = morph_extreme_2d(&st255, w, h, 8, true);
            for i in 0..hw {
                if d2[i] > 127.0 {
                    t_close[i] = true;
                }
                if d8[i] > 127.0 {
                    t_core[i] = true;
                }
            }
            extra_seed = Some(st);
        }
    }

    let gx0 = ix0.saturating_sub(2).max(1);
    let gy0 = iy0.saturating_sub(2).max(1);
    let gx1 = (ix1 + 2).min(w - 1);
    let gy1 = (iy1 + 2).min(h - 1);
    let mut seed = vec![0.0f32; hw];
    for y in gy0..gy1 {
        for x in gx0..gx1 {
            let i = y * w + x;
            let ok = (g_use[i] >= 24.0 && t_seed[i]) || extra_seed.as_ref().is_some_and(|e| e[i]);
            if ok {
                seed[i] = 255.0;
            }
        }
    }
    let dilated3 = morph_extreme_2d(&seed, w, h, 3, true);
    let mut closed = morph_extreme_2d(&dilated3, w, h, 3, false);
    if k >= 2 {
        for i in 0..hw {
            if !t_close[i] {
                closed[i] = seed[i];
            }
        }
    }

    // Trung vị từng điểm ảnh theo thời gian
    let mut med = vec![0.0f32; hw * 3];
    let mut buf = vec![0.0f32; k];
    for i in 0..hw {
        for c in 0..3 {
            for ki in 0..k {
                buf[ki] = rois[ki][i * 3 + c] as f32;
            }
            med[i * 3 + c] = median_f32(&mut buf);
        }
    }

    // Nền theo cột trên và dưới
    let top_h = iy0.max(2).min(h);
    let bot_y = iy1.min(h.saturating_sub(2));
    let mut col_bg = vec![[0.0f32; 3]; w];
    let mut col_mad = vec![1.0f32; w];
    for x in 0..w {
        let mut ys: Vec<usize> = (0..top_h).collect();
        ys.extend(bot_y..h);
        for c in 0..3 {
            let mut vs: Vec<f32> = ys.iter().map(|&y| med[(y * w + x) * 3 + c]).collect();
            col_bg[x][c] = median_f32(&mut vs);
        }
        let mut devs: Vec<f32> = ys
            .iter()
            .map(|&y| {
                let p = (y * w + x) * 3;
                (med[p] - col_bg[x][0])
                    .abs()
                    .max((med[p + 1] - col_bg[x][1]).abs())
                    .max((med[p + 2] - col_bg[x][2]).abs())
            })
            .collect();
        col_mad[x] = median_f32(&mut devs) + 1.0;
    }

    let near_stroke = morph_extreme_2d(&closed, w, h, 8, true);
    let mut mask = closed.clone();
    for y in gy0..gy1 {
        for x in gx0..gx1 {
            let i = y * w + x;
            if near_stroke[i] <= 127.0 || !t_core[i] {
                continue;
            }
            let dev = if static_scene {
                let mut mx = 0.0f32;
                for r in rois {
                    let p = i * 3;
                    let d = (r[p] as f32 - col_bg[x][0])
                        .abs()
                        .max((r[p + 1] as f32 - col_bg[x][1]).abs())
                        .max((r[p + 2] as f32 - col_bg[x][2]).abs());
                    mx = mx.max(d);
                }
                mx
            } else {
                let p = i * 3;
                (med[p] - col_bg[x][0])
                    .abs()
                    .max((med[p + 1] - col_bg[x][1]).abs())
                    .max((med[p + 2] - col_bg[x][2]).abs())
            };
            if dev > 34.0f32.max(2.8 * col_mad[x]) {
                mask[i] = 255.0;
            }
        }
    }
    let m2 = morph_extreme_2d(&mask, w, h, 2, true);
    mask = morph_extreme_2d(&m2, w, h, 2, false);

    if let Some(clean) = clean_roi {
        let mut ring_diff_sum = 0.0f32;
        let mut ring_cnt = 0usize;
        for (i, &in_ring) in ring.iter().enumerate().take(hw) {
            if in_ring {
                let p = i * 3;
                ring_diff_sum += (med[p] - clean[p] as f32).abs()
                    + (med[p + 1] - clean[p + 1] as f32).abs()
                    + (med[p + 2] - clean[p + 2] as f32).abs();
                ring_cnt += 3;
            }
        }
        if ring_cnt > 0 && (ring_diff_sum / (ring_cnt as f32 * 255.0)) < 0.045 {
            let mut cdiff_bin = vec![0.0f32; hw];
            for y in gy0..gy1 {
                for x in gx0..gx1 {
                    let i = y * w + x;
                    let p = i * 3;
                    let mut mx = 0.0f32;
                    for r in rois {
                        let d = (r[p] as f32 - clean[p] as f32)
                            .abs()
                            .max((r[p + 1] as f32 - clean[p + 1] as f32).abs())
                            .max((r[p + 2] as f32 - clean[p + 2] as f32).abs());
                        mx = mx.max(d);
                    }
                    if mx >= 18.0 {
                        cdiff_bin[i] = 255.0;
                    }
                }
            }
            let cd = morph_extreme_2d(&cdiff_bin, w, h, 2, true);
            let clean_mask = morph_extreme_2d(&cd, w, h, 2, false);
            for i in 0..hw {
                mask[i] = if (mask[i] * 0.5).max(clean_mask[i]) >= 120.0 {
                    255.0
                } else {
                    0.0
                };
            }
        }
    }

    // 3b. Khôi phục đoạn ngang bị khuyết (nửa mask) khi nền động/chữ hiện dần/gõ từng chữ làm mất một phía dòng chữ.
    if ix1 - ix0 >= 24 && iy1 - iy0 >= 8 {
        let mut g_max = vec![0.0f32; hw];
        for g in &grads {
            for i in 0..hw {
                if g[i] > g_max[i] {
                    g_max[i] = g[i];
                }
            }
        }
        let chunk_w = (((iy1 - iy0) as f32 * 1.5) as usize).clamp(24, 64);
        let step = (chunk_w / 2).max(12);
        let mut starts = Vec::new();
        let mut sx = ix0;
        while sx < ix1 {
            starts.push(sx);
            sx += step;
        }
        let tail_s = ix1.saturating_sub(chunk_w).max(ix0);
        if starts.last().copied() != Some(tail_s) {
            starts.push(tail_s);
        }
        let mut recover_cols = vec![false; w];
        let mut any_recover = false;
        for cx0 in starts {
            let cx1 = (cx0 + chunk_w).min(ix1);
            if cx1 - cx0 < 12 {
                continue;
            }
            let mut m_cnt = 0usize;
            let mut e_cnt = 0usize;
            let mut tot = 0usize;
            for y in iy0..iy1 {
                for x in cx0..cx1 {
                    let i = y * w + x;
                    if mask[i] > 64.0 {
                        m_cnt += 1;
                    }
                    if g_max[i] >= 32.0 {
                        e_cnt += 1;
                    }
                    tot += 1;
                }
            }
            let mut r_e = 0usize;
            let mut r_tot = 0usize;
            for y in (0..iy0).chain(iy1..h) {
                for x in cx0..cx1 {
                    if g_max[y * w + x] >= 32.0 {
                        r_e += 1;
                    }
                    r_tot += 1;
                }
            }
            let strip_mask_cov = m_cnt as f64 / tot.max(1) as f64;
            let strip_edge_cov = e_cnt as f64 / tot.max(1) as f64;
            let ring_edge_cov = if r_tot > 0 { r_e as f64 / r_tot as f64 } else { 0.0 };
            if strip_mask_cov < 0.06
                && ((strip_edge_cov >= 0.08 && strip_edge_cov > ring_edge_cov * 1.25 + 0.03)
                    || strip_edge_cov >= 0.14)
            {
                let rx0 = cx0.saturating_sub(2).max(gx0);
                let rx1 = (cx1 + 2).min(gx1);
                for col in &mut recover_cols[rx0..rx1] {
                    *col = true;
                }
                any_recover = true;
            }
        }
        if any_recover {
            let mut dev_ok = vec![false; hw];
            for y in gy0..gy1 {
                for x in gx0..gx1 {
                    if !recover_cols[x] {
                        continue;
                    }
                    let i = y * w + x;
                    let p = i * 3;
                    let mut mx = 0.0f32;
                    for r in rois {
                        let d = (r[p] as f32 - col_bg[x][0])
                            .abs()
                            .max((r[p + 1] as f32 - col_bg[x][1]).abs())
                            .max((r[p + 2] as f32 - col_bg[x][2]).abs());
                        if d > mx {
                            mx = d;
                        }
                    }
                    dev_ok[i] = mx > 34.0f32.max(2.5 * col_mad[x]);
                }
            }
            let mut rec_seed = vec![0.0f32; hw];
            for y in gy0..gy1 {
                for x in gx0..gx1 {
                    if !recover_cols[x] {
                        continue;
                    }
                    let i = y * w + x;
                    if g_max[i] >= 26.0 || (g_max[i] >= 18.0 && dev_ok[i]) {
                        rec_seed[i] = 255.0;
                    }
                }
            }
            let rec_d3 = morph_extreme_2d(&rec_seed, w, h, 3, true);
            let rec_closed = morph_extreme_2d(&rec_d3, w, h, 3, false);
            let rec_near = morph_extreme_2d(&rec_closed, w, h, 6, true);
            let mut rec_fill = rec_closed;
            for y in gy0..gy1 {
                for x in gx0..gx1 {
                    if !recover_cols[x] {
                        continue;
                    }
                    let i = y * w + x;
                    if rec_near[i] > 127.0 && dev_ok[i] {
                        rec_fill[i] = 255.0;
                    }
                }
            }
            let rf_d2 = morph_extreme_2d(&rec_fill, w, h, 2, true);
            let rf_c2 = morph_extreme_2d(&rf_d2, w, h, 2, false);
            for i in 0..hw {
                if rf_c2[i] > mask[i] {
                    mask[i] = rf_c2[i];
                }
            }
        }
    }

    let inner_area = ((iy1 - iy0) * (ix1 - ix0)).max(1);
    let mut active = 0usize;
    for y in iy0..iy1 {
        for x in ix0..ix1 {
            if mask[y * w + x] > 64.0 {
                active += 1;
            }
        }
    }
    if (active as f64 / inner_area as f64) < 0.015 {
        let mut fb = vec![0.0f32; hw];
        for y in iy0..iy1 {
            for x in ix0..ix1 {
                fb[y * w + x] = 255.0;
            }
        }
        let bl = box_blur_f32(&fb, w, h, 3);
        return bl.into_iter().map(|v| v.clamp(0.0, 255.0) as u8).collect();
    }

    let dilated = morph_extreme_2d(&mask, w, h, 2, true);
    let blurred = box_blur_f32(&dilated, w, h, 1);
    blurred
        .into_iter()
        .map(|v| (v * 1.25).clamp(0.0, 255.0) as u8)
        .collect()
}

fn plate_has_text(plate: &[u8], med_f32: &[f32], mask_u8: &[u8], w: usize, h: usize, inner_box: (i32, i32, i32, i32)) -> bool {
    let mut diff_sum = 0.0f32;
    let mut sel_cnt = 0usize;
    for (i, &m) in mask_u8.iter().enumerate().take(w * h) {
        if m > 127 {
            let p = i * 3;
            diff_sum += (plate[p] as f32 - med_f32[p]).abs()
                + (plate[p + 1] as f32 - med_f32[p + 1]).abs()
                + (plate[p + 2] as f32 - med_f32[p + 2]).abs();
            sel_cnt += 3;
        }
    }
    if sel_cnt / 3 < 24 {
        return false;
    }
    if diff_sum / (sel_cnt as f32) < 10.0 {
        return true;
    }
    let g = edge_map_rgb(plate, w, h);
    let mut in_e = 0usize;
    let mut in_n = 0usize;
    let mut rg_e = 0usize;
    let mut rg_n = 0usize;
    for y in 0..h {
        for x in 0..w {
            let i = y * w + x;
            let inside = (x as i32) >= inner_box.0
                && (x as i32) < inner_box.2
                && (y as i32) >= inner_box.1
                && (y as i32) < inner_box.3;
            if inside {
                in_n += 1;
                if g[i] >= 24.0 {
                    in_e += 1;
                }
            } else {
                rg_n += 1;
                if g[i] >= 24.0 {
                    rg_e += 1;
                }
            }
        }
    }
    let ie = if in_n > 0 { in_e as f64 / in_n as f64 } else { 0.0 };
    let re = if rg_n > 0 { rg_e as f64 / rg_n as f64 } else { 0.0 };
    if ie > 3.0 * re + 0.08 {
        return true;
    }
    // Kiểm tra theo từng đoạn ngang để phát hiện nền sạch bị dính nửa dòng chữ cũ.
    let ix0 = inner_box.0.clamp(0, w as i32) as usize;
    let iy0 = inner_box.1.clamp(0, h as i32) as usize;
    let ix1 = inner_box.2.clamp(ix0 as i32, w as i32) as usize;
    let iy1 = inner_box.3.clamp(iy0 as i32, h as i32) as usize;
    if ix1.saturating_sub(ix0) >= 48 && iy1 > iy0 {
        let span_w = ix1 - ix0;
        let n_chunks = (span_w / 32).clamp(2, 4);
        for ci in 0..n_chunks {
            let cx0 = ix0 + (span_w * ci) / n_chunks;
            let cx1 = ix0 + (span_w * (ci + 1)) / n_chunks;
            if cx1 <= cx0 {
                continue;
            }
            let mut c_diff_sum = 0.0f32;
            let mut c_sel_px = 0usize;
            let mut c_in_e = 0usize;
            let mut c_in_n = 0usize;
            for y in iy0..iy1 {
                for x in cx0..cx1 {
                    let i = y * w + x;
                    c_in_n += 1;
                    if g[i] >= 24.0 {
                        c_in_e += 1;
                    }
                    if mask_u8[i] > 127 {
                        let p = i * 3;
                        c_diff_sum += (plate[p] as f32 - med_f32[p]).abs()
                            + (plate[p + 1] as f32 - med_f32[p + 1]).abs()
                            + (plate[p + 2] as f32 - med_f32[p + 2]).abs();
                        c_sel_px += 1;
                    }
                }
            }
            if c_sel_px >= 16 && (c_diff_sum / (c_sel_px * 3) as f32) < 12.0 {
                return true;
            }
            let mut c_rg_e = 0usize;
            let mut c_rg_n = 0usize;
            for y in (0..iy0).chain(iy1..h) {
                for x in cx0..cx1 {
                    c_rg_n += 1;
                    if g[y * w + x] >= 24.0 {
                        c_rg_e += 1;
                    }
                }
            }
            let c_ie = if c_in_n > 0 { c_in_e as f64 / c_in_n as f64 } else { 0.0 };
            let c_re = if c_rg_n > 0 { c_rg_e as f64 / c_rg_n as f64 } else { 0.0 };
            if c_ie > 3.0 * re.max(c_re) + 0.10 {
                return true;
            }
        }
    }
    false
}

fn refine_boundary(frames: &[Vec<u8>], fps: f64, t0: f64, med_a: &[u8], mask_a: &[u8], med_b: &[u8], mask_b: &[u8]) -> Option<f64> {
    let n = frames.len();
    if n < 6 {
        return None;
    }
    let hw = mask_a.len();
    let mut p_idx = Vec::new();
    for i in 0..hw {
        if mask_a[i] > 127 || mask_b[i] > 127 {
            let p = i * 3;
            let d = (med_a[p] as i16 - med_b[p] as i16)
                .abs()
                .max((med_a[p + 1] as i16 - med_b[p + 1] as i16).abs())
                .max((med_a[p + 2] as i16 - med_b[p + 2] as i16).abs());
            if d > 40 {
                p_idx.push(i);
            }
        }
    }
    if p_idx.len() < 30 {
        return None;
    }
    let mut d_vals = Vec::with_capacity(n);
    for fr in frames {
        let mut da = 0.0f64;
        let mut db = 0.0f64;
        for &i in &p_idx {
            let p = i * 3;
            for c in 0..3 {
                da += (fr[p + c] as f64 - med_a[p + c] as f64).abs();
                db += (fr[p + c] as f64 - med_b[p + c] as f64).abs();
            }
        }
        let denom = (p_idx.len() * 3) as f64;
        d_vals.push((da - db) / denom);
    }
    let mut best_k = None;
    let mut best_err = n + 1;
    for k in 2..n - 1 {
        let err = d_vals[..k].iter().filter(|&&v| v > 0.0).count()
            + d_vals[k..].iter().filter(|&&v| v <= 0.0).count();
        if err < best_err {
            best_err = err;
            best_k = Some(k);
        }
    }
    let bk = best_k?;
    if best_err as f64 > 0.2 * n as f64 {
        return None;
    }
    let mut left: Vec<f32> = d_vals[..bk].iter().map(|&v| v as f32).collect();
    let mut right: Vec<f32> = d_vals[bk..].iter().map(|&v| v as f32).collect();
    if !(median_f32(&mut left) < 0.0 && median_f32(&mut right) > 0.0) {
        return None;
    }
    Some(t0 + bk as f64 / fps)
}

#[derive(Clone)]
struct SentBuilt {
    row: usize,
    start: f64,
    end: f64,
    rect: (i32, i32, i32, i32),
    mask: Vec<u8>,
    med: Vec<u8>,
    clean: Option<Vec<u8>>,
}

#[derive(Clone)]
struct BuiltRegion {
    start: f64,
    end: f64,
    rect: (i32, i32, i32, i32),
    mask: Vec<u8>,
    clean: Option<Vec<u8>>,
    thr: (f32, f32),
}

pub fn build_erase_masks(
    video: &Path,
    spec: &MaskSpec,
    out_dir: &Path,
    gpu_idx: Option<usize>,
) -> Result<MaskBuildOut> {
    let t_wall = Instant::now();
    std::fs::create_dir_all(out_dir)?;
    if let Ok(entries) = std::fs::read_dir(out_dir) {
        for e in entries.flatten() {
            let p = e.path();
            if p.extension().and_then(|s| s.to_str()) == Some("png") {
                let _ = std::fs::remove_file(p);
            }
        }
    }

    let vw = spec.width as i32;
    let vh = spec.height as i32;
    let end_cap = (spec.duration + 1.0).max(1.0);
    let pad = (spec.pad_before, spec.pad_after);
    let box_pad = spec.box_pad.max(6);
    let iv = spec.interval.max(0.05);

    let mut items: Vec<BuiltRegion> = Vec::new();
    let mut jobs: Vec<SpanJob> = Vec::new();

    for c in &spec.covers {
        if c.mode == "logo" {
            continue;
        }
        let cx = c.x.clamp(0, (vw - 2).max(0));
        let cy = c.y.clamp(0, (vh - 2).max(0));
        let cw = c.w.max(2).min(vw - cx);
        let ch = c.h.max(2).min(vh - cy);
        let mut c_start = (c.start.max(0.0) * 1000.0).round() / 1000.0;
        let mut c_end = (c.end.min(end_cap) * 1000.0).round() / 1000.0;
        if c_end <= c_start {
            continue;
        }
        if !(c.nopad || c.always) {
            c_start = ((c_start - pad.0).max(0.0) * 1000.0).round() / 1000.0;
            if c.end < 1e8 {
                c_end = ((c_end + pad.1).min(end_cap) * 1000.0).round() / 1000.0;
            }
        }
        let is_auto = c.note.starts_with("tự phát hiện");
        if c.mode == "solid" && (!is_auto || c.fixed_box) {
            let rect = padded_rect(cx, cy, cw, ch, vw, vh, 0);
            let area = (rect.2 * rect.3) as usize;
            let rgb = parse_hex_rgb(&c.color);
            let mut clean = Vec::with_capacity(area * 3);
            for _ in 0..area {
                clean.extend_from_slice(&rgb);
            }
            items.push(BuiltRegion {
                start: c_start,
                end: c_end,
                rect,
                mask: vec![255u8; area],
                clean: Some(clean),
                thr: (2.0, 3.0),
            });
            continue;
        }

        if !c.fixed_box && c.note != "thủ công" && !spec.dets.is_empty() {
            let spans = sentence_spans_for_cover(c, &spec.dets, iv, vw, vh, pad, end_cap, box_pad);
            if !spans.is_empty() && !cover_exceeds_ocr(c, &spans, box_pad) {
                jobs.extend(spans);
                continue;
            }
        }

        // Dự phòng: mặt nạ hộp mềm
        let rect = padded_rect(cx, cy, cw, ch, vw, vh, INNER_PAD);
        let rw = rect.2 as usize;
        let rh = rect.3 as usize;
        let mut m = vec![0.0f32; rw * rh];
        let ix0 = (cx - rect.0).max(0) as usize;
        let iy0 = (cy - rect.1).max(0) as usize;
        let ix1 = (cx - rect.0 + cw).min(rect.2) as usize;
        let iy1 = (cy - rect.1 + ch).min(rect.3) as usize;
        for y in iy0..iy1 {
            for x in ix0..ix1 {
                m[y * rw + x] = 255.0;
            }
        }
        let bl = box_blur_f32(&m, rw, rh, 2);
        let m_u8: Vec<u8> = bl.into_iter().map(|v| (v * 1.2).clamp(0.0, 255.0) as u8).collect();
        items.push(BuiltRegion {
            start: c_start,
            end: c_end,
            rect,
            mask: m_u8,
            clean: None,
            thr: (0.020, 0.055),
        });
    }

    let mut backend = "none".to_string();
    if !jobs.is_empty() {
        let boxes: Vec<(i32, i32, i32, i32)> = jobs.iter().map(|j| j.box_rect).collect();
        let times: Vec<(f64, f64)> = jobs.iter().map(|j| (j.start, j.end)).collect();
        let row_of = cluster_rows(&boxes, vw, &times);

        let mut row_bounds: HashMap<usize, (i32, i32, i32, i32)> = HashMap::new();
        for (j, &r) in jobs.iter().zip(row_of.iter()) {
            let (bx, by, bw, bh) = j.box_rect;
            row_bounds
                .entry(r)
                .and_modify(|e| {
                    e.0 = e.0.min(bx);
                    e.1 = e.1.min(by);
                    e.2 = e.2.max(bx + bw);
                    e.3 = e.3.max(by + bh);
                })
                .or_insert((bx, by, bx + bw, by + bh));
        }
        let row_rects: HashMap<usize, (i32, i32, i32, i32)> = row_bounds
            .into_iter()
            .map(|(r, (x0, y0, x1, y1))| (r, padded_rect(x0, y0, x1 - x0, y1 - y0, vw, vh, INNER_PAD)))
            .collect();

        // Thu thập danh sách (frame_idx -> tập các row_rect cần cắt) để chỉ đọc video ĐÚNG 1 LƯỢT
        let mut needed: BTreeMap<usize, HashSet<usize>> = BTreeMap::new();
        let mut job_samples: Vec<Vec<usize>> = Vec::with_capacity(jobs.len());
        let mut job_cands: Vec<Vec<usize>> = Vec::with_capacity(jobs.len());
        let n_dets = spec.dets.len();

        for (ji, j) in jobs.iter().enumerate() {
            let r = row_of[ji];
            let samp = sample_indices(&j.indices);
            for &idx in &samp {
                needed.entry(idx).or_default().insert(r);
            }
            let i_first = *j.indices.first().unwrap_or(&0);
            let i_last = *j.indices.last().unwrap_or(&0);
            let mut cand = Vec::new();
            for d in 1..=6 {
                if let Some(p) = i_first.checked_sub(d) {
                    cand.push(p);
                }
            }
            for idx in (i_last + 1)..(i_last + 7).min(n_dets) {
                cand.push(idx);
            }
            let rect = row_rects[&r];
            let mut clean_cand = Vec::new();
            for idx in cand {
                let dirty = spec.dets[idx].boxes.iter().any(|b| {
                    b.score >= 0.2 && boxes_overlap(rect, (b.x, b.y, b.w, b.h), 2)
                });
                if !dirty {
                    needed.entry(idx).or_default().insert(r);
                    clean_cand.push(idx);
                }
            }
            job_samples.push(samp);
            job_cands.push(clean_cand);
        }

        let gpu = try_gpu_context(gpu_idx);
        let mut reader = open_scan_reader(video, gpu.clone(), spec.allow_hevc)?;
        backend = if reader.is_hardware() { "gpu" } else { "cpu" }.to_string();

        // Lưu chỉ các mảnh ROI nhỏ (frame_idx, row_id) -> RGB bytes
        let mut roi_cache: HashMap<(usize, usize), Vec<u8>> = HashMap::new();
        for (&idx, rows_set) in &needed {
            let t_target = spec.dets[idx].t;
            let target_us = ((t_target - iv * 0.25).max(0.0) * 1e6).round() as i64;
            let Some(sf) = read_next_at_or_after(&mut reader, target_us, gpu.as_ref())? else {
                break;
            };
            match sf {
                ScannedFrame::Gpu(img, _) => {
                    let ctx = gpu.as_ref().unwrap();
                    for &r in rows_set {
                        let (rx, ry, rw, rh) = row_rects[&r];
                        if let Ok(fr) = download_roi(ctx, &img, rx as u32, ry as u32, rw as u32, rh as u32) {
                            roi_cache.insert((idx, r), roi_rgb_bytes(&fr));
                        }
                    }
                }
                ScannedFrame::Cpu(fr, _) => {
                    for &r in rows_set {
                        let (rx, ry, rw, rh) = row_rects[&r];
                        if let Ok(cfr) = crate::crop_frame(&fr, rx as u32, ry as u32, rw as u32, rh as u32) {
                            roi_cache.insert((idx, r), roi_rgb_bytes(&cfr));
                        }
                    }
                }
            }
        }

        // Xử lý song song bằng rayon cho từng câu
        let built_sents: Vec<SentBuilt> = (0..jobs.len())
            .into_par_iter()
            .map(|ji| {
                let j = &jobs[ji];
                let r = row_of[ji];
                let rect = row_rects[&r];
                let (rx, ry, rw_i, rh_i) = rect;
                let rw = rw_i as usize;
                let rh = rh_i as usize;
                let rois: Vec<&[u8]> = job_samples[ji]
                    .iter()
                    .filter_map(|&idx| roi_cache.get(&(idx, r)).map(|v| v.as_slice()))
                    .collect();

                if rois.is_empty() {
                    return SentBuilt {
                        row: r,
                        start: j.start,
                        end: j.end,
                        rect,
                        mask: vec![255u8; rw * rh],
                        med: vec![0u8; rw * rh * 3],
                        clean: None,
                    };
                }

                let inner_box = (
                    j.box_rect.0 - rx,
                    j.box_rect.1 - ry,
                    j.box_rect.0 - rx + j.box_rect.2,
                    j.box_rect.1 - ry + j.box_rect.3,
                );
                let hw = rw * rh;
                let mut med_f32 = vec![0.0f32; hw * 3];
                let mut buf = vec![0.0f32; rois.len()];
                for i in 0..hw {
                    for c in 0..3 {
                        for (ki, rr) in rois.iter().enumerate() {
                            buf[ki] = rr[i * 3 + c] as f32;
                        }
                        med_f32[i * 3 + c] = median_f32(&mut buf);
                    }
                }
                let med_u8: Vec<u8> = med_f32.iter().map(|&v| v.clamp(0.0, 255.0) as u8).collect();

                // Xếp ứng viên clean_plate theo MAD vành đai ngoài
                let mut cands: Vec<(f32, usize, &[u8])> = Vec::new();
                for (order, &idx) in job_cands[ji].iter().enumerate() {
                    let Some(croi) = roi_cache.get(&(idx, r)) else { continue };
                    let mut sum = 0.0f32;
                    let mut cnt = 0usize;
                    for y in 0..rh {
                        for x in 0..rw {
                            let inside = (x as i32) >= inner_box.0
                                && (x as i32) < inner_box.2
                                && (y as i32) >= inner_box.1
                                && (y as i32) < inner_box.3;
                            if !inside {
                                let p = (y * rw + x) * 3;
                                sum += (med_f32[p] - croi[p] as f32).abs()
                                    + (med_f32[p + 1] - croi[p + 1] as f32).abs()
                                    + (med_f32[p + 2] - croi[p + 2] as f32).abs();
                                cnt += 3;
                            }
                        }
                    }
                    if cnt > 0 {
                        let mad = sum / (cnt as f32 * 255.0);
                        if mad < 0.070 {
                            cands.push((mad, order, croi.as_slice()));
                        }
                    }
                }
                cands.sort_by(|a, b| a.0.total_cmp(&b.0).then_with(|| a.1.cmp(&b.1)));

                let mut chosen_clean: Option<Vec<u8>> = None;
                let mut chosen_mask: Option<Vec<u8>> = None;
                for (_, _, croi) in cands.into_iter().take(3) {
                    let m_try = build_stroke_mask(&rois, rw, rh, inner_box, Some(croi));
                    if !plate_has_text(croi, &med_f32, &m_try, rw, rh, inner_box) {
                        chosen_clean = Some(croi.to_vec());
                        chosen_mask = Some(m_try);
                        break;
                    }
                }
                let final_mask = chosen_mask.unwrap_or_else(|| build_stroke_mask(&rois, rw, rh, inner_box, None));
                SentBuilt {
                    row: r,
                    start: j.start,
                    end: j.end,
                    rect,
                    mask: final_mask,
                    med: med_u8,
                    clean: chosen_clean,
                }
            })
            .collect();

        // Gom theo từng hàng & tinh chỉnh ranh giới chuyển câu nếu spec.refine == true
        let mut by_row: HashMap<usize, Vec<SentBuilt>> = HashMap::new();
        for sb in built_sents {
            by_row.entry(sb.row).or_default().push(sb);
        }
        let fps = spec.fps.clamp(10.0, 60.0);
        for (_r, sents_raw) in by_row {
            let sents_ov = merge_simultaneous_in_row(sents_raw, iv);
            let ns = sents_ov.len();
            let mut cuts: Vec<Option<(f64, f64)>> = vec![None; ns.saturating_sub(1)];
            for i in 0..ns.saturating_sub(1) {
                let (sa, ov_a) = &sents_ov[i];
                let (sb, ov_b) = &sents_ov[i + 1];
                if *ov_a || *ov_b {
                    continue;
                }
                if sb.start - sa.end > iv * 0.6 || sb.start < sa.end - iv * 0.6 {
                    continue;
                }
                let tb0 = (sa.end + sb.start) * 0.5;
                let mut cut = (tb0, iv * 0.65);
                if spec.refine {
                    let t0 = (tb0 - 0.6).max(0.0);
                    let t1 = (tb0 + 0.6).min(spec.duration);
                    if t1 - t0 >= 0.3 {
                        let (rx, ry, rw, rh) = sa.rect;
                        let _ = reader.seek(Time::from_micros((t0 * 1e6) as i64));
                        let mut seg_frames = Vec::new();
                        loop {
                            let target_us = ((t0 + seg_frames.len() as f64 / fps) * 1e6) as i64;
                            let Ok(Some(sf)) = read_next_at_or_after(&mut reader, target_us, gpu.as_ref()) else {
                                break;
                            };
                            let pts_s = match &sf {
                                ScannedFrame::Gpu(_, p) | ScannedFrame::Cpu(_, p) => p.micros() as f64 / 1e6,
                            };
                            if pts_s > t1 {
                                break;
                            }
                            let fr_opt = match sf {
                                ScannedFrame::Gpu(img, _) => download_roi(
                                    gpu.as_ref().unwrap(),
                                    &img,
                                    rx as u32,
                                    ry as u32,
                                    rw as u32,
                                    rh as u32,
                                )
                                .ok(),
                                ScannedFrame::Cpu(fr, _) => {
                                    crate::crop_frame(&fr, rx as u32, ry as u32, rw as u32, rh as u32).ok()
                                }
                            };
                            if let Some(fr) = fr_opt {
                                seg_frames.push(roi_rgb_bytes(&fr));
                            }
                            if seg_frames.len() >= 80 {
                                break;
                            }
                        }
                        if let Some(got) = refine_boundary(
                            &seg_frames,
                            fps,
                            t0,
                            &sa.med,
                            &sa.mask,
                            &sb.med,
                            &sb.mask,
                        ) {
                            if got > sa.start && got < sb.end {
                                cut = (got, TRANSITION_MARGIN);
                            }
                        }
                    }
                }
                cuts[i] = Some(cut);
            }

            for (i, (sa, _)) in sents_ov.iter().enumerate() {
                let mut lo = sa.start;
                let mut hi = sa.end;
                if i > 0 {
                    if let Some((tb, w)) = cuts[i - 1] {
                        lo = tb + w;
                    }
                }
                if i + 1 < ns {
                    if let Some((tb, w)) = cuts[i] {
                        hi = tb - w;
                    }
                }
                if hi - lo > 1.0 / 60.0 {
                    items.push(BuiltRegion {
                        start: (lo * 1000.0).round() / 1000.0,
                        end: (hi * 1000.0).round() / 1000.0,
                        rect: sa.rect,
                        mask: sa.mask.clone(),
                        clean: sa.clean.clone(),
                        thr: (0.020, 0.055),
                    });
                }
                if i + 1 < ns {
                    if let Some((tb, w)) = cuts[i] {
                        let u0 = tb - w;
                        let u1 = tb + w;
                        if u1 - u0 > 1.0 / 60.0 {
                            let sb = &sents_ov[i + 1].0;
                            let union_mask: Vec<u8> = sa
                                .mask
                                .iter()
                                .zip(sb.mask.iter())
                                .map(|(&a, &b)| a.max(b))
                                .collect();
                            let clean = sa.clean.clone().or_else(|| sb.clean.clone());
                            items.push(BuiltRegion {
                                start: (u0 * 1000.0).round() / 1000.0,
                                end: (u1 * 1000.0).round() / 1000.0,
                                rect: sa.rect,
                                mask: union_mask,
                                clean,
                                thr: (0.020, 0.055),
                            });
                        }
                    }
                }
            }
        }
    }

    let mut items = merge_overlapping_built_regions(items, vw, vh);
    items.sort_by(|a, b| a.start.total_cmp(&b.start).then_with(|| a.end.total_cmp(&b.end)));
    let mut regions: Vec<MaskRegionOut> = Vec::with_capacity(items.len());
    for (idx, it) in items.iter().enumerate() {
        let seq = idx + 1;
        let m_rel = format!("erase/m_{seq:04}.png");
        let m_path = out_dir.join(format!("m_{seq:04}.png"));
        save_gray_png(&m_path, it.rect.2 as u32, it.rect.3 as u32, &it.mask)?;
        let c_rel = if let Some(cl) = &it.clean {
            let rel = format!("erase/c_{seq:04}.png");
            let c_path = out_dir.join(format!("c_{seq:04}.png"));
            save_rgb_png(&c_path, it.rect.2 as u32, it.rect.3 as u32, cl)?;
            rel
        } else {
            String::new()
        };
        regions.push(MaskRegionOut {
            start: it.start,
            end: it.end,
            x: it.rect.0,
            y: it.rect.1,
            w: it.rect.2,
            h: it.rect.3,
            mask: m_rel,
            clean: c_rel,
            thr_lo: it.thr.0,
            thr_hi: it.thr.1,
        });
    }

    let clean_count = regions.iter().filter(|r| !r.clean.is_empty()).count();
    let manifest_path = out_dir.join("manifest.json");
    let manifest = serde_json::json!({
        "version": MANIFEST_VERSION,
        "sig": spec.sig,
        "regions": regions,
    });
    std::fs::write(&manifest_path, serde_json::to_string_pretty(&manifest).map_err(|e| Error::Encode(e.to_string()))?)?;

    Ok(MaskBuildOut {
        ok: true,
        regions_count: regions.len(),
        clean_count,
        backend,
        seconds: (t_wall.elapsed().as_secs_f64() * 1000.0).round() / 1000.0,
        manifest_path: manifest_path.to_string_lossy().to_string(),
    })
}

fn dedup_sorted_times(mut pts: Vec<f64>) -> Vec<f64> {
    pts.sort_by(|a, b| a.total_cmp(b));
    let mut out: Vec<f64> = Vec::with_capacity(pts.len());
    for p in pts {
        if out.last().is_none_or(|&prev| p - prev > 1e-3) {
            out.push(p);
        }
    }
    out
}

fn merge_simultaneous_in_row(mut sents: Vec<SentBuilt>, iv: f64) -> Vec<(SentBuilt, bool)> {
    if sents.len() <= 1 {
        return sents.into_iter().map(|s| (s, false)).collect();
    }
    sents.sort_by(|a, b| a.start.total_cmp(&b.start).then_with(|| a.end.total_cmp(&b.end)));
    let mut clusters: Vec<Vec<SentBuilt>> = Vec::new();
    let mut cur: Vec<SentBuilt> = Vec::new();
    let mut cur_end = 0.0f64;
    for s in sents {
        if cur.is_empty() {
            cur_end = s.end;
            cur.push(s);
        } else if s.start < cur_end - iv * 0.6 {
            cur_end = cur_end.max(s.end);
            cur.push(s);
        } else {
            clusters.push(cur);
            cur_end = s.end;
            cur = vec![s];
        }
    }
    if !cur.is_empty() {
        clusters.push(cur);
    }

    let mut out: Vec<(SentBuilt, bool)> = Vec::new();
    for cl in clusters {
        if cl.len() == 1 {
            out.push((cl.into_iter().next().unwrap(), false));
            continue;
        }
        let mut raw_pts = Vec::with_capacity(cl.len() * 2);
        for s in &cl {
            raw_pts.push(s.start);
            raw_pts.push(s.end);
        }
        let pts = dedup_sorted_times(raw_pts);
        for win in pts.windows(2) {
            let (t0, t1) = (win[0], win[1]);
            if t1 - t0 <= 1.0 / 60.0 {
                continue;
            }
            let act: Vec<&SentBuilt> = cl
                .iter()
                .filter(|s| s.start <= t0 + 1e-3 && s.end >= t1 - 1e-3)
                .collect();
            if act.is_empty() {
                continue;
            }
            if act.len() == 1 {
                let mut sb = act[0].clone();
                sb.start = (t0 * 1000.0).round() / 1000.0;
                sb.end = (t1 * 1000.0).round() / 1000.0;
                out.push((sb, true));
            } else {
                let mut u_mask = act[0].mask.clone();
                for a in &act[1..] {
                    for (dst, &src) in u_mask.iter_mut().zip(a.mask.iter()) {
                        if src > *dst {
                            *dst = src;
                        }
                    }
                }
                let mut sb = act[0].clone();
                sb.start = (t0 * 1000.0).round() / 1000.0;
                sb.end = (t1 * 1000.0).round() / 1000.0;
                sb.mask = u_mask;
                sb.clean = None;
                out.push((sb, true));
            }
        }
    }
    out
}

fn merge_overlapping_built_regions(items: Vec<BuiltRegion>, vw: i32, vh: i32) -> Vec<BuiltRegion> {
    let mut solid: Vec<BuiltRegion> = Vec::new();
    let mut erase_it: Vec<BuiltRegion> = Vec::new();
    for it in items {
        if it.thr.0 >= 1.0 {
            solid.push(it);
        } else {
            erase_it.push(it);
        }
    }
    let n = erase_it.len();
    if n <= 1 {
        solid.extend(erase_it);
        return solid;
    }

    let overlap_st = |a: &BuiltRegion, b: &BuiltRegion| -> bool {
        if a.start >= b.end - 1.0 / 60.0 || b.start >= a.end - 1.0 / 60.0 {
            return false;
        }
        let (ax, ay, aw, ah) = a.rect;
        let (bx, by, bw, bh) = b.rect;
        ax < bx + bw && bx < ax + aw && ay < by + bh && by < ay + ah
    };

    let mut seen = vec![false; n];
    for i in 0..n {
        if seen[i] {
            continue;
        }
        let mut comp_idx = Vec::new();
        let mut stack = vec![i];
        seen[i] = true;
        while let Some(u) = stack.pop() {
            comp_idx.push(u);
            for v in 0..n {
                if !seen[v] && overlap_st(&erase_it[u], &erase_it[v]) {
                    seen[v] = true;
                    stack.push(v);
                }
            }
        }
        if comp_idx.len() == 1 {
            solid.push(erase_it[comp_idx[0]].clone());
            continue;
        }
        let mut raw_pts = Vec::with_capacity(comp_idx.len() * 2);
        for &k in &comp_idx {
            raw_pts.push(erase_it[k].start);
            raw_pts.push(erase_it[k].end);
        }
        let pts = dedup_sorted_times(raw_pts);
        for win in pts.windows(2) {
            let (t0, t1) = (win[0], win[1]);
            if t1 - t0 <= 1.0 / 60.0 {
                continue;
            }
            let act: Vec<&BuiltRegion> = comp_idx
                .iter()
                .map(|&k| &erase_it[k])
                .filter(|it| it.start <= t0 + 1e-3 && it.end >= t1 - 1e-3)
                .collect();
            if act.is_empty() {
                continue;
            }
            if act.len() == 1 {
                let mut r = act[0].clone();
                r.start = (t0 * 1000.0).round() / 1000.0;
                r.end = (t1 * 1000.0).round() / 1000.0;
                solid.push(r);
                continue;
            }
            let ux0 = even_down(act.iter().map(|it| it.rect.0).min().unwrap().max(0));
            let uy0 = even_down(act.iter().map(|it| it.rect.1).min().unwrap().max(0));
            let ux1 = even_up(act.iter().map(|it| it.rect.0 + it.rect.2).max().unwrap(), vw);
            let uy1 = even_up(act.iter().map(|it| it.rect.1 + it.rect.3).max().unwrap(), vh);
            let uw = (ux1 - ux0).max(2);
            let uh = (uy1 - uy0).max(2);
            let mut u_mask = vec![0u8; (uw * uh) as usize];
            for it in &act {
                let (rx, ry, rw, rh) = it.rect;
                let dx = (rx - ux0) as usize;
                let dy = (ry - uy0) as usize;
                for yy in 0..rh as usize {
                    let dst_row = &mut u_mask[(dy + yy) * uw as usize + dx..(dy + yy) * uw as usize + dx + rw as usize];
                    let src_row = &it.mask[yy * rw as usize..(yy + 1) * rw as usize];
                    for (d, &s) in dst_row.iter_mut().zip(src_row.iter()) {
                        if s > *d {
                            *d = s;
                        }
                    }
                }
            }
            let clean = if act.iter().all(|it| it.rect == (ux0, uy0, uw, uh) && it.clean == act[0].clean) {
                act[0].clean.clone()
            } else {
                None
            };
            solid.push(BuiltRegion {
                start: (t0 * 1000.0).round() / 1000.0,
                end: (t1 * 1000.0).round() / 1000.0,
                rect: (ux0, uy0, uw, uh),
                mask: u_mask,
                clean,
                thr: act[0].thr,
            });
        }
    }
    solid
}
