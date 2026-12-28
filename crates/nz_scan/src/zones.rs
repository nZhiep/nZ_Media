//! Quét vùng chọn cố định (`zones`) trên GPU: chỉ tính mật độ nét biên + khớp khung mẫu,
//! không cần OCR — video 1 phút chạy ~1–2 giây.

use std::path::Path;
use std::time::Instant;

use nz_core::{Error, Frame, Result, VideoReader};
use nz_gpu_d3d11::{download_roi, zone_edge, GpuImage};
use serde::{Deserialize, Serialize};

use crate::{
    open_scan_reader, read_next_at_or_after, sample_border_color_rgba, try_gpu_context,
    ScannedFrame,
};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ZoneInput {
    pub id: u32,
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
    #[serde(default)]
    pub start: f64,
    #[serde(default = "default_end")]
    pub end: f64,
    #[serde(default)]
    pub ref_t: Option<f64>,
    #[serde(default)]
    pub color: String,
}

fn default_end() -> f64 {
    1e9
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ZoneResult {
    pub id: u32,
    pub spans: Vec<(f64, f64)>,
    pub color: String,
    pub active_frames: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ZoneScanOut {
    pub ok: bool,
    pub zones: Vec<ZoneResult>,
    pub frames_scanned: usize,
    pub backend: String,
    pub seconds: f64,
}

/// Nối nháy 1 khung và gom các khung có chữ thành danh sách `(start, end)`.
pub fn presence_intervals(
    times: &[f64],
    present: &[bool],
    interval: f64,
    t_min: f64,
    t_max: f64,
) -> Vec<(f64, f64)> {
    let n = times.len().min(present.len());
    if n == 0 {
        return Vec::new();
    }
    let mut flags = present[..n].to_vec();
    for i in 1..n.saturating_sub(1) {
        if !flags[i] && flags[i - 1] && flags[i + 1] && (times[i + 1] - times[i - 1]) <= interval * 2.5
        {
            flags[i] = true;
        }
    }
    let mut raw: Vec<(f64, f64)> = Vec::new();
    let half = interval * 0.5;
    let mut i = 0;
    while i < n {
        if !flags[i] {
            i += 1;
            continue;
        }
        let mut j = i;
        while j + 1 < n && flags[j + 1] {
            j += 1;
        }
        let s = (times[i] - half).max(t_min);
        let e = (times[j] + half).min(t_max);
        if e > s {
            if let Some(last) = raw.last_mut() {
                if s - last.1 <= interval * 0.6 {
                    last.1 = last.1.max(e);
                } else {
                    raw.push((s, e));
                }
            } else {
                raw.push((s, e));
            }
        }
        i = j + 1;
    }
    raw.into_iter()
        .map(|(s, e)| ((s * 1000.0).round() / 1000.0, (e * 1000.0).round() / 1000.0))
        .collect()
}

fn percentile_sorted(vals: &[f32], pct: f32) -> f32 {
    if vals.is_empty() {
        return 0.0;
    }
    let mut s = vals.to_vec();
    s.sort_by(|a, b| a.total_cmp(b));
    let pos = (pct / 100.0) * (s.len() - 1) as f32;
    let lo = pos.floor() as usize;
    let hi = pos.ceil() as usize;
    if lo == hi {
        s[lo]
    } else {
        s[lo] + (s[hi] - s[lo]) * (pos - lo as f32)
    }
}

#[derive(Clone, Copy)]
struct SampleMetric {
    t: f64,
    edge_ratio: f32,
    ref_diff_255: f32,
    ref_keep_grad: f32,
    has_ref_strokes: bool,
}

fn cpu_zone_metric(cur: &Frame, ref_roi: Option<&Frame>, x0: u32, y0: u32, w: u32, h: u32) -> SampleMetric {
    let stride = cur.stride();
    let data = cur.data();
    let mut edge_cnt = 0usize;
    let mut ref_cnt = 0usize;
    let mut keep_cnt = 0usize;
    let mut sum_diff = 0.0f32;
    let total = (w * h).max(1) as usize;

    let grad_at = |f: &Frame, bx: u32, by: u32, x: u32, y: u32| -> f32 {
        let st = f.stride();
        let d = f.data();
        let mut mg = 0.0f32;
        if x >= 1 && x + 1 < w {
            let p1 = (by + y) as usize * st + (bx + x + 1) as usize * 4;
            let p0 = (by + y) as usize * st + (bx + x - 1) as usize * 4;
            for c in 0..3 {
                mg = mg.max((d[p1 + c] as f32 - d[p0 + c] as f32).abs());
            }
        }
        if y >= 1 && y + 1 < h {
            let p1 = (by + y + 1) as usize * st + (bx + x) as usize * 4;
            let p0 = (by + y - 1) as usize * st + (bx + x) as usize * 4;
            for c in 0..3 {
                mg = mg.max((d[p1 + c] as f32 - d[p0 + c] as f32).abs());
            }
        }
        mg
    };

    for y in 0..h {
        for x in 0..w {
            let cg = grad_at(cur, x0, y0, x, y);
            if cg >= 26.0 {
                edge_cnt += 1;
            }
            if let Some(rf) = ref_roi {
                let rg = grad_at(rf, 0, 0, x, y);
                if rg >= 26.0 {
                    ref_cnt += 1;
                    if cg >= 18.0 {
                        keep_cnt += 1;
                    }
                    let cp = (y0 + y) as usize * stride + (x0 + x) as usize * 4;
                    let rp = y as usize * rf.stride() + x as usize * 4;
                    for c in 0..3 {
                        sum_diff += (data[cp + c] as f32 - rf.data()[rp + c] as f32).abs();
                    }
                }
            }
        }
    }

    SampleMetric {
        t: cur.pts.micros() as f64 / 1e6,
        edge_ratio: edge_cnt as f32 / total as f32,
        ref_diff_255: if ref_cnt > 0 { sum_diff / (3.0 * ref_cnt as f32) } else { 0.0 },
        ref_keep_grad: if ref_cnt > 0 { keep_cnt as f32 / ref_cnt as f32 } else { 0.0 },
        has_ref_strokes: ref_roi.is_some() && ref_cnt >= 6,
    }
}

fn clamp_zone(z: &ZoneInput, vw: u32, vh: u32) -> (u32, u32, u32, u32) {
    let x0 = z.x.clamp(0, vw.saturating_sub(2) as i32) as u32;
    let y0 = z.y.clamp(0, vh.saturating_sub(2) as i32) as u32;
    let w = (z.w.max(2) as u32).min(vw - x0);
    let h = (z.h.max(2) as u32).min(vh - y0);
    (x0, y0, w, h)
}

pub fn scan_zones(
    video: &Path,
    zones: &[ZoneInput],
    interval: f64,
    gpu_idx: Option<usize>,
    allow_hevc: bool,
) -> Result<ZoneScanOut> {
    if zones.is_empty() {
        return Err(Error::invalid("zones", "danh sách vùng chọn trống"));
    }
    let iv = interval.clamp(0.05, 5.0);
    let t_wall = Instant::now();
    let gpu = try_gpu_context(gpu_idx);
    let mut reader = open_scan_reader(video, gpu.clone(), allow_hevc)?;
    let info = reader.info().clone();
    let vw = info.width;
    let vh = info.height;
    let dur = (info.duration.micros() as f64 / 1e6).max(iv);
    let rects: Vec<(u32, u32, u32, u32)> = zones.iter().map(|z| clamp_zone(z, vw, vh)).collect();

    // Pha 1: nếu có vùng đặt `ref_t`, lấy trước ảnh mẫu ROI tại thời điểm đó (tìm khung gần nhất).
    let mut ref_gpu: Vec<Option<GpuImage>> = (0..zones.len()).map(|_| None).collect();
    let mut ref_cpu: Vec<Option<Frame>> = (0..zones.len()).map(|_| None).collect();
    for (zi, z) in zones.iter().enumerate() {
        let Some(rt) = z.ref_t else { continue };
        let rt_us = ((rt.max(0.0) - iv * 0.25).max(0.0) * 1e6) as i64;
        let _ = reader.seek(nz_core::Time::from_micros((rt_us - 500_000).max(0)));
        if let Some(sf) = read_next_at_or_after(&mut reader, rt_us, gpu.as_ref())? {
            let (x0, y0, w, h) = rects[zi];
            match sf {
                ScannedFrame::Gpu(img, _) => {
                    if let Some(ctx) = gpu.as_ref() {
                        if let Ok(roi) = download_roi(ctx, &img, x0, y0, w, h) {
                            if let Ok(up) = ctx.upload(&roi) {
                                ref_gpu[zi] = Some(up);
                            }
                            ref_cpu[zi] = Some(roi);
                        }
                    }
                }
                ScannedFrame::Cpu(fr, _) => {
                    if let Ok(crop) = crate::crop_frame(&fr, x0, y0, w, h) {
                        ref_cpu[zi] = Some(crop);
                    }
                }
            }
        }
    }
    reader.seek(nz_core::Time::ZERO)?;

    // Pha 2: quét tuần tự một lượt
    let min_t = zones.iter().map(|z| z.start.max(0.0)).fold(f64::INFINITY, f64::min).max(0.0);
    let max_t = zones
        .iter()
        .map(|z| if z.end >= 1e8 { dur } else { z.end.min(dur) })
        .fold(0.0f64, f64::max)
        .min(dur);
    if min_t > 1.0 {
        let _ = reader.seek(nz_core::Time::from_micros(((min_t - 0.5).max(0.0) * 1e6) as i64));
    }

    let mut per_zone: Vec<Vec<SampleMetric>> = vec![Vec::new(); zones.len()];
    let mut mid_frames: Vec<Option<Frame>> = vec![None; zones.len()];
    let mut frames_scanned = 0usize;
    let mut next_t = min_t;
    let tol_half = iv * 0.5;

    while next_t <= max_t + 1e-6 {
        let target_us = (next_t * 1e6).round() as i64;
        let Some(sf) = read_next_at_or_after(&mut reader, target_us, gpu.as_ref())? else {
            break;
        };
        let pts_s = match &sf {
            ScannedFrame::Gpu(_, p) | ScannedFrame::Cpu(_, p) => p.micros() as f64 / 1e6,
        };
        frames_scanned += 1;

        for (zi, z) in zones.iter().enumerate() {
            let z_end = if z.end >= 1e8 { dur } else { z.end.min(dur) };
            if pts_s < z.start - tol_half || pts_s > z_end + tol_half {
                continue;
            }
            let (x0, y0, w, h) = rects[zi];
            let m = match &sf {
                ScannedFrame::Gpu(img, _) => {
                    let ctx = gpu.as_ref().unwrap();
                    let gm = zone_edge(ctx, img, ref_gpu[zi].as_ref(), x0, y0, w, h)
                        .map_err(|e| e.into_core_error())?;
                    if z.color.is_empty() && mid_frames[zi].is_none() && pts_s >= (z.start + z_end) * 0.45 {
                        // Chỉ tải 1 vùng nhỏ kèm 4px vành đai để lấy màu nền
                        let bx = x0.saturating_sub(4);
                        let by = y0.saturating_sub(4);
                        let bw = (x0 + w + 4).min(vw) - bx;
                        let bh = (y0 + h + 4).min(vh) - by;
                        if let Ok(fr) = download_roi(ctx, img, bx, by, bw, bh) {
                            mid_frames[zi] = Some(fr);
                        }
                    }
                    SampleMetric {
                        t: pts_s,
                        edge_ratio: gm.edge_ratio,
                        ref_diff_255: gm.ref_diff_255,
                        ref_keep_grad: gm.ref_keep_grad,
                        has_ref_strokes: gm.has_ref_strokes,
                    }
                }
                ScannedFrame::Cpu(fr, _) => {
                    if z.color.is_empty() && mid_frames[zi].is_none() && pts_s >= (z.start + z_end) * 0.45 {
                        let bx = x0.saturating_sub(4);
                        let by = y0.saturating_sub(4);
                        let bw = (x0 + w + 4).min(vw) - bx;
                        let bh = (y0 + h + 4).min(vh) - by;
                        if let Ok(cfr) = crate::crop_frame(fr, bx, by, bw, bh) {
                            mid_frames[zi] = Some(cfr);
                        }
                    }
                    cpu_zone_metric(fr, ref_cpu[zi].as_ref(), x0, y0, w, h)
                }
            };
            per_zone[zi].push(m);
        }
        while next_t <= pts_s + 1e-6 {
            next_t += iv;
        }
    }

    let mut results = Vec::with_capacity(zones.len());
    for (zi, z) in zones.iter().enumerate() {
        let ms = &per_zone[zi];
        let times: Vec<f64> = ms.iter().map(|m| m.t).collect();
        let edges: Vec<f32> = ms.iter().map(|m| m.edge_ratio).collect();
        let lo_edge = percentile_sorted(&edges, 15.0);
        let hi_edge = percentile_sorted(&edges, 95.0);
        let z_end = if z.end >= 1e8 { dur } else { z.end.min(dur) };

        let flags: Vec<bool> = if z.ref_t.is_some() && ms.iter().any(|m| m.has_ref_strokes) {
            let ref_idx = ms
                .iter()
                .enumerate()
                .min_by(|(_, a), (_, b)| {
                    (a.t - z.ref_t.unwrap_or(0.0))
                        .abs()
                        .total_cmp(&(b.t - z.ref_t.unwrap_or(0.0)).abs())
                })
                .map(|(idx, _)| idx)
                .unwrap_or(0);
            let ref_edge = edges.get(ref_idx).copied().unwrap_or(0.0);
            let edge_thr = if ref_edge - lo_edge >= 0.025 {
                Some(lo_edge + 0.45 * (ref_edge - lo_edge))
            } else {
                None
            };
            ms.iter()
                .map(|m| {
                    let matched_ref =
                        m.has_ref_strokes && m.ref_diff_255 <= 24.0 && m.ref_keep_grad >= 0.50;
                    let matched_edge = edge_thr.is_some_and(|thr| m.edge_ratio >= thr);
                    matched_ref || matched_edge
                })
                .collect()
        } else if hi_edge - lo_edge >= 0.035 {
            let thr = lo_edge + 0.45 * (hi_edge - lo_edge);
            edges.iter().map(|&e| e >= thr).collect()
        } else {
            vec![false; ms.len()]
        };

        let active_frames = flags.iter().filter(|&&f| f).count();
        let mut spans = presence_intervals(&times, &flags, iv, z.start.max(0.0), z_end);
        if spans.is_empty() {
            spans.push((
                (z.start.max(0.0) * 1000.0).round() / 1000.0,
                (z_end * 1000.0).round() / 1000.0,
            ));
        }

        let color = if !z.color.trim().is_empty() {
            z.color.clone()
        } else if let Some(mf) = &mid_frames[zi] {
            let (_, _, w, h) = rects[zi];
            let ox = rects[zi].0.saturating_sub(4);
            let oy = rects[zi].1.saturating_sub(4);
            sample_border_color_rgba(mf, (rects[zi].0 - ox) as i32, (rects[zi].1 - oy) as i32, w as i32, h as i32)
        } else {
            "#000000".to_string()
        };

        results.push(ZoneResult {
            id: z.id,
            spans,
            color,
            active_frames,
        });
    }

    let backend = if reader.is_hardware() { "gpu" } else { "cpu" }.to_string();
    Ok(ZoneScanOut {
        ok: true,
        zones: results,
        frames_scanned,
        backend,
        seconds: (t_wall.elapsed().as_secs_f64() * 1000.0).round() / 1000.0,
    })
}
