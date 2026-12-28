//! Quét nhanh dải chữ chồng trên GPU (`text_mask` + lọc khung trùng `IoU >= 0.80`)
//! và chế độ full-frame WinRT OCR (cho `ocr-source` & `verify`).

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::time::Instant;

use nz_core::{Error, Frame, Result, VideoReader};
use nz_gpu_d3d11::{
    download_roi, text_mask, transform, GpuFormat, GpuImage, Sampler,
};
use serde::{Deserialize, Serialize};

use crate::winrt_ocr::WinRtOcr;
use crate::{
    open_scan_reader, read_next_at_or_after, save_frame_png, try_gpu_context, FrameDet, OcrBox,
    OcrEngineMode, ScannedFrame,
};

const WORK_W: u32 = 540;
const SAME_IOU: f64 = 0.80;
const MERGE_GAP: i32 = 12;
const MIN_STRIP: i32 = 48;
const SNAP: i32 = 32;
const PAD_FRAC: f64 = 0.5;
const JOIN_W: usize = 21;
const MIN_H: i32 = 8;
const MAX_H: i32 = 260;
const MIN_FILL: f64 = 0.06;

#[derive(Debug, Clone)]
pub struct StripScanOpts {
    pub mode: String, // "strips" | "full"
    pub interval: f64,
    pub top: f64,
    pub t_start: Option<f64>,
    pub t_end: Option<f64>,
    pub ocr: OcrEngineMode,
    pub ocr_lang: Option<String>,
    pub crops_dir: Option<PathBuf>,
    pub gpu_idx: Option<usize>,
    pub allow_hevc: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CropEntry {
    pub frame_idx: usize,
    pub y0: i32,
    pub path: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StripScanOut {
    pub ok: bool,
    pub mode: String,
    pub ocr_used: String,
    pub frames_total: usize,
    pub frames_read: usize,
    pub frames_reused: usize,
    pub strips_count: usize,
    pub backend: String,
    pub seconds: f64,
    pub dets: Vec<FrameDet>,
    #[serde(default)]
    pub crops: Vec<CropEntry>,
    #[serde(default)]
    pub reuse_of: HashMap<usize, usize>,
    #[serde(default)]
    pub times: Vec<f64>,
}

/// CPU `text_mask` trên ảnh nhỏ (dự phòng khi không có GPU).
fn cpu_text_mask(f: &Frame) -> Vec<u8> {
    let w = f.width() as usize;
    let h = f.height() as usize;
    let st = f.stride();
    let d = f.data();
    let mut body = vec![0u8; w * h];
    let mut dark = vec![0u8; w * h];
    for y in 0..h {
        let row = &d[y * st..];
        for x in 0..w {
            let off = x * 4;
            let r = row[off] as i16;
            let g = row[off + 1] as i16;
            let b = row[off + 2] as i16;
            let v = r.max(g).max(b);
            let mn = r.min(g).min(b);
            let is_body = mn >= 190
                || (r >= 200 && g >= 170 && b <= 120)
                || (v >= 200 && (v - mn) >= 110);
            if is_body {
                body[y * w + x] = 1;
            }
            if v <= 70 {
                dark[y * w + x] = 1;
            }
        }
    }
    let mut out = vec![0u8; w * h];
    for y in 0..h {
        for x in 0..w {
            if body[y * w + x] == 0 {
                continue;
            }
            let y0 = y.saturating_sub(2);
            let y1 = (y + 2).min(h - 1);
            let x0 = x.saturating_sub(2);
            let x1 = (x + 2).min(w - 1);
            'outer: for yy in y0..=y1 {
                let dy = yy as i32 - y as i32;
                for xx in x0..=x1 {
                    let dx = xx as i32 - x as i32;
                    if dx * dx + dy * dy <= 4 && dark[yy * w + xx] != 0 {
                        out[y * w + x] = 1;
                        break 'outer;
                    }
                }
            }
        }
    }
    out
}

fn gpu_mask_to_u8(m: &Frame) -> Vec<u8> {
    let w = m.width() as usize;
    let h = m.height() as usize;
    let st = m.stride();
    let d = m.data();
    let mut out = Vec::with_capacity(w * h);
    for y in 0..h {
        let row = &d[y * st..];
        for x in 0..w {
            out.push(if row[x * 4] > 127 { 1 } else { 0 });
        }
    }
    out
}

/// Giữ các điểm chữ đứng yên ở khung trước hoặc sau (bán kính 2px) rồi tìm hộp dòng ngang.
fn line_boxes_from_pair(cur: &[u8], prev: Option<&[u8]>, next: Option<&[u8]>, w: usize, h: usize) -> Vec<(i32, i32, i32, i32)> {
    let mut keep = vec![0u8; w * h];
    let has_nb = prev.is_some() || next.is_some();
    for y in 0..h {
        for x in 0..w {
            if cur[y * w + x] == 0 {
                continue;
            }
            if !has_nb {
                keep[y * w + x] = 1;
                continue;
            }
            let y0 = y.saturating_sub(2);
            let y1 = (y + 2).min(h - 1);
            let x0 = x.saturating_sub(2);
            let x1 = (x + 2).min(w - 1);
            let mut ok = false;
            'nb: for yy in y0..=y1 {
                for xx in x0..=x1 {
                    let idx = yy * w + xx;
                    if prev.is_some_and(|p| p[idx] != 0) || next.is_some_and(|n| n[idx] != 0) {
                        ok = true;
                        break 'nb;
                    }
                }
            }
            if ok {
                keep[y * w + x] = 1;
            }
        }
    }

    // Nở ngang JOIN_W (10px mỗi bên), dọc 5px (2px mỗi bên)
    let rx = JOIN_W / 2;
    let ry = 2usize;
    let mut horiz = vec![0u8; w * h];
    for y in 0..h {
        let mut cnt = 0usize;
        for x in 0..w {
            if keep[y * w + x] != 0 {
                let a = x.saturating_sub(rx);
                let b = (x + rx).min(w - 1);
                for xx in a..=b {
                    horiz[y * w + xx] = 1;
                }
                cnt += 1;
            }
        }
        let _ = cnt;
    }
    let mut joined = vec![0u8; w * h];
    for y in 0..h {
        for x in 0..w {
            if horiz[y * w + x] == 0 {
                continue;
            }
            let a = y.saturating_sub(ry);
            let b = (y + ry).min(h - 1);
            for yy in a..=b {
                joined[yy * w + x] = 1;
            }
        }
    }

    // Connected components 8-connectivity
    let mut vis = vec![0u8; w * h];
    let mut queue = Vec::new();
    let mut boxes = Vec::new();
    for sy in 0..h {
        for sx in 0..w {
            let sidx = sy * w + sx;
            if joined[sidx] == 0 || vis[sidx] != 0 {
                continue;
            }
            vis[sidx] = 1;
            queue.clear();
            queue.push((sx, sy));
            let mut minx = sx;
            let mut maxx = sx;
            let mut miny = sy;
            let mut maxy = sy;
            let mut qi = 0;
            while qi < queue.len() {
                let (cx, cy) = queue[qi];
                qi += 1;
                minx = minx.min(cx);
                maxx = maxx.max(cx);
                miny = miny.min(cy);
                maxy = maxy.max(cy);
                let ny0 = cy.saturating_sub(1);
                let ny1 = (cy + 1).min(h - 1);
                let nx0 = cx.saturating_sub(1);
                let nx1 = (cx + 1).min(w - 1);
                for yy in ny0..=ny1 {
                    for xx in nx0..=nx1 {
                        let ni = yy * w + xx;
                        if joined[ni] != 0 && vis[ni] == 0 {
                            vis[ni] = 1;
                            queue.push((xx, yy));
                        }
                    }
                }
            }
            let bw = (maxx - minx + 1) as i32;
            let bh = (maxy - miny + 1) as i32;
            if !(MIN_H..=MAX_H).contains(&bh) || bw < bh {
                continue;
            }
            let mut sum = 0usize;
            for yy in miny..=maxy {
                for xx in minx..=maxx {
                    sum += keep[yy * w + xx] as usize;
                }
            }
            let fill = sum as f64 / (bw * bh) as f64;
            if fill >= MIN_FILL {
                boxes.push((minx as i32, miny as i32, bw, bh));
            }
        }
    }
    boxes
}

fn build_strips(cands: &[(i32, i32, i32, i32)], k: f64, height: i32, min_y: i32) -> Vec<(i32, i32)> {
    let mut rs: Vec<(i32, i32)> = Vec::new();
    for &(_x, y, _w, h) in cands {
        let pad = PAD_FRAC * h as f64;
        let mut y0 = (y as f64 - pad) * k;
        let mut y1 = (y as f64 + h as f64 + pad) * k;
        if y1 - y0 < MIN_STRIP as f64 {
            let mid = (y0 + y1) * 0.5;
            y0 = mid - MIN_STRIP as f64 * 0.5;
            y1 = mid + MIN_STRIP as f64 * 0.5;
        }
        let a = (y0 as i32).max(min_y);
        let b = (y1 as i32 + 1).min(height);
        if b > a {
            rs.push((a, b));
        }
    }
    rs.sort_unstable();
    let mut merged: Vec<(i32, i32)> = Vec::new();
    for (a, b) in rs {
        if let Some(last) = merged.last_mut() {
            if a - last.1 <= MERGE_GAP {
                last.1 = last.1.max(b);
                continue;
            }
        }
        merged.push((a, b));
    }
    let mut res = Vec::new();
    for (a, b) in merged {
        if b - a < 8 {
            continue;
        }
        let h = ((b - a + SNAP - 1) / SNAP) * SNAP;
        let a2 = a.min(height - h).max(min_y);
        let b2 = (a2 + h).min(height);
        if b2 - a2 >= 8 {
            res.push((a2, b2));
        }
    }
    res
}

fn same_text(
    m_prev: &[u8],
    m_cur: &[u8],
    sp: &[(i32, i32)],
    sc: &[(i32, i32)],
    k: f64,
    sw: usize,
    sh: usize,
) -> bool {
    if sp.len() != sc.len() || sp.is_empty() {
        return false;
    }
    let mut inter = 0usize;
    let mut union = 0usize;
    for (&(a0, a1), &(b0, b1)) in sp.iter().zip(sc.iter()) {
        if (a0 - b0).abs() > 8 || (a1 - b1).abs() > 8 {
            return false;
        }
        let y0 = ((a0.min(b0) as f64 / k) as usize).min(sh);
        let y1 = ((a1.max(b1) as f64 / k) as usize + 1).min(sh);
        for y in y0..y1 {
            let off = y * sw;
            for x in 0..sw {
                let p = m_prev[off + x] != 0;
                let c = m_cur[off + x] != 0;
                if p && c {
                    inter += 1;
                }
                if p || c {
                    union += 1;
                }
            }
        }
    }
    union > 0 && (inter as f64 / union as f64) >= SAME_IOU
}

pub fn scan_strips(video: &Path, opts: &StripScanOpts) -> Result<StripScanOut> {
    let t_wall = Instant::now();
    let iv = opts.interval.clamp(0.05, 5.0);
    let gpu = try_gpu_context(opts.gpu_idx);
    let mut reader = open_scan_reader(video, gpu.clone(), opts.allow_hevc)?;
    let info = reader.info().clone();
    let vw = info.width;
    let vh = info.height;
    let dur = (info.duration.micros() as f64 / 1e6).max(iv);
    let t0 = opts.t_start.unwrap_or(0.0).max(0.0);
    let t1 = opts.t_end.unwrap_or(dur).min(dur);

    let winrt = match opts.ocr {
        OcrEngineMode::WinRt => Some(WinRtOcr::new(opts.ocr_lang.as_deref())?),
        OcrEngineMode::Auto => WinRtOcr::new(opts.ocr_lang.as_deref()).ok(),
        OcrEngineMode::None => None,
    };
    let ocr_used = if winrt.is_some() { "winrt" } else { "none" }.to_string();

    if t0 > 0.5 {
        let _ = reader.seek(nz_core::Time::from_micros(((t0 - 0.5).max(0.0) * 1e6) as i64));
    }

    // Chế độ full-frame (dùng cho verify hoặc quét đầy đủ với WinRT OCR)
    if opts.mode == "full" {
        let ocr_eng = winrt.as_ref().ok_or_else(|| {
            Error::unsupported("chế độ `--mode full` yêu cầu WinRT OCR khả dụng")
        })?;
        let mut dets = Vec::new();
        let mut times = Vec::new();
        let mut next_t = t0;
        let min_y = ((vh as f64 * opts.top.clamp(0.0, 0.9)) as u32 / 2 * 2).min(vh.saturating_sub(2));
        while next_t <= t1 + 1e-6 {
            let target_us = (next_t * 1e6).round() as i64;
            let Some(sf) = read_next_at_or_after(&mut reader, target_us, gpu.as_ref())? else {
                break;
            };
            let pts_s = match &sf {
                ScannedFrame::Gpu(_, p) | ScannedFrame::Cpu(_, p) => (p.micros() as f64 / 1e6 * 1000.0).round() / 1000.0,
            };
            let fr = match sf {
                ScannedFrame::Gpu(img, _) => {
                    let ctx = gpu.as_ref().unwrap();
                    download_roi(ctx, &img, 0, min_y, vw, vh - min_y).map_err(|e| e.into_core_error())?
                }
                ScannedFrame::Cpu(f, _) => {
                    if min_y > 0 {
                        crate::crop_frame(&f, 0, min_y, vw, vh - min_y)?
                    } else {
                        f
                    }
                }
            };
            let mut boxes = ocr_eng.recognize_frame(&fr)?;
            for b in &mut boxes {
                b.y += min_y as i32;
            }
            dets.push(FrameDet { t: pts_s, boxes });
            times.push(pts_s);
            while next_t <= pts_s + 1e-6 {
                next_t += iv;
            }
        }
        return Ok(StripScanOut {
            ok: true,
            mode: opts.mode.clone(),
            ocr_used,
            frames_total: dets.len(),
            frames_read: dets.len(),
            frames_reused: 0,
            strips_count: dets.len(),
            backend: if reader.is_hardware() { "gpu" } else { "cpu" }.to_string(),
            seconds: (t_wall.elapsed().as_secs_f64() * 1000.0).round() / 1000.0,
            dets,
            crops: Vec::new(),
            reuse_of: HashMap::new(),
            times,
        });
    }

    // Chế độ `strips` (FastScan):
    // Pha A: 1 lượt video -> tính text_mask thu nhỏ (540px) trên GPU, lưu mặt nạ nhỏ trong RAM + đọc thời điểm thật.
    let sw = WORK_W.min(vw).max(64);
    let k = vw as f64 / sw as f64;
    let sh = ((vh as f64 / k).round() as u32).max(16);
    let min_y = ((vh as f64 * opts.top.clamp(0.0, 0.9)) as i32 / 2 * 2).min(vh as i32 - 2);

    let mut times: Vec<f64> = Vec::new();
    let mut masks: Vec<Vec<u8>> = Vec::new();
    let mut next_t = t0;
    let mut g_small_opt: Option<GpuImage> = None;
    let mut g_mask_opt: Option<GpuImage> = None;

    while next_t <= t1 + 1e-6 {
        let target_us = (next_t * 1e6).round() as i64;
        let Some(sf) = read_next_at_or_after(&mut reader, target_us, gpu.as_ref())? else {
            break;
        };
        let pts_s = match &sf {
            ScannedFrame::Gpu(_, p) | ScannedFrame::Cpu(_, p) => (p.micros() as f64 / 1e6 * 1000.0).round() / 1000.0,
        };
        let mask_vec = match sf {
            ScannedFrame::Gpu(img, _) => {
                let ctx = gpu.as_ref().unwrap();
                if g_small_opt.is_none() {
                    g_small_opt = Some(ctx.image(sw, sh, GpuFormat::Rgba8).map_err(|e| e.into_core_error())?);
                    g_mask_opt = Some(ctx.image(sw, sh, GpuFormat::Rgba8).map_err(|e| e.into_core_error())?);
                }
                let gs = g_small_opt.as_ref().unwrap();
                let gm = g_mask_opt.as_ref().unwrap();
                let aff = nz_gpu_d3d11::Affine2D::scale_rect(
                    0.0, 0.0, vw as f32, vh as f32,
                    0.0, 0.0, sw as f32, sh as f32,
                );
                transform(ctx, &img, gs, &aff, Sampler::Bilinear).map_err(|e| e.into_core_error())?;
                text_mask(ctx, gs, gm).map_err(|e| e.into_core_error())?;
                let mf = ctx.download(gm).map_err(|e| e.into_core_error())?;
                gpu_mask_to_u8(&mf)
            }
            ScannedFrame::Cpu(fr, _) => {
                let small = crate::resize_bilinear(&fr, sw, sh)?;
                cpu_text_mask(&small)
            }
        };
        times.push(pts_s);
        masks.push(mask_vec);
        while next_t <= pts_s + 1e-6 {
            next_t += iv;
        }
    }

    let n = masks.len();
    let mut raw_boxes: Vec<Vec<(i32, i32, i32, i32)>> = Vec::with_capacity(n);
    for i in 0..n {
        let prev = if i > 0 { Some(masks[i - 1].as_slice()) } else { None };
        let next = if i + 1 < n { Some(masks[i + 1].as_slice()) } else { None };
        raw_boxes.push(line_boxes_from_pair(&masks[i], prev, next, sw as usize, sh as usize));
    }
    let mut strs: Vec<Vec<(i32, i32)>> = Vec::with_capacity(n);
    for i in 0..n {
        let mut cands = Vec::new();
        for rb in raw_boxes.iter().take((i + 1).min(n.saturating_sub(1)) + 1).skip(i.saturating_sub(1)) {
            cands.extend_from_slice(rb);
        }
        strs.push(build_strips(&cands, k, vh as i32, min_y));
    }

    // Xác định khung nào phải đọc OCR và khung nào dùng lại kết quả khung trước
    let mut reuse_of: HashMap<usize, usize> = HashMap::new();
    let mut src_of: HashMap<usize, usize> = HashMap::new();
    let mut need_read: Vec<usize> = Vec::new();
    for i in 0..n {
        if strs[i].is_empty() {
            continue;
        }
        if let Some(&prev_src) = i.checked_sub(1).and_then(|p| src_of.get(&p)) {
            if same_text(&masks[prev_src], &masks[i], &strs[prev_src], &strs[i], k, sw as usize, sh as usize) {
                reuse_of.insert(i, prev_src);
                src_of.insert(i, prev_src);
                continue;
            }
        }
        src_of.insert(i, i);
        need_read.push(i);
    }

    // Pha B: nếu có khung cần đọc, duyệt video cắt đúng các dải thay đổi (download_roi)
    let mut frame_boxes: HashMap<usize, Vec<OcrBox>> = HashMap::new();
    let mut crops_out: Vec<CropEntry> = Vec::new();
    let mut strips_count = 0usize;
    if !need_read.is_empty() {
        if let Some(dir) = &opts.crops_dir {
            std::fs::create_dir_all(dir)?;
        }
        reader.seek(nz_core::Time::from_micros(((t0 - 0.5).max(0.0) * 1e6) as i64))?;
        for &idx in &need_read {
            let target_us = (times[idx] * 1e6).round() as i64 - 5_000;
            let Some(sf) = read_next_at_or_after(&mut reader, target_us.max(0), gpu.as_ref())? else {
                break;
            };
            let mut boxes_i = Vec::new();
            match sf {
                ScannedFrame::Gpu(img, _) => {
                    let ctx = gpu.as_ref().unwrap();
                    for &(y0, y1) in &strs[idx] {
                        let sh_strip = (y1 - y0).max(2) as u32;
                        let strip_fr = download_roi(ctx, &img, 0, y0 as u32, vw, sh_strip)
                            .map_err(|e| e.into_core_error())?;
                        strips_count += 1;
                        if let Some(eng) = &winrt {
                            for mut b in eng.recognize_frame(&strip_fr)? {
                                b.y += y0;
                                boxes_i.push(b);
                            }
                        } else if let Some(dir) = &opts.crops_dir {
                            let p = dir.join(format!("c_{idx:05}_{y0}.png"));
                            save_frame_png(&p, &strip_fr)?;
                            crops_out.push(CropEntry {
                                frame_idx: idx,
                                y0,
                                path: p.to_string_lossy().to_string(),
                            });
                        }
                    }
                }
                ScannedFrame::Cpu(fr, _) => {
                    for &(y0, y1) in &strs[idx] {
                        let sh_strip = (y1 - y0).max(2) as u32;
                        let strip_fr = crate::crop_frame(&fr, 0, y0 as u32, vw, sh_strip)?;
                        strips_count += 1;
                        if let Some(eng) = &winrt {
                            for mut b in eng.recognize_frame(&strip_fr)? {
                                b.y += y0;
                                boxes_i.push(b);
                            }
                        } else if let Some(dir) = &opts.crops_dir {
                            let p = dir.join(format!("c_{idx:05}_{y0}.png"));
                            save_frame_png(&p, &strip_fr)?;
                            crops_out.push(CropEntry {
                                frame_idx: idx,
                                y0,
                                path: p.to_string_lossy().to_string(),
                            });
                        }
                    }
                }
            }
            if winrt.is_some() {
                frame_boxes.insert(idx, boxes_i);
            }
        }
    }

    let mut dets = Vec::with_capacity(n);
    for (i, &t) in times.iter().enumerate().take(n) {
        let src = reuse_of.get(&i).copied().unwrap_or(i);
        let boxes = frame_boxes.get(&src).cloned().unwrap_or_default();
        dets.push(FrameDet { t, boxes });
    }

    Ok(StripScanOut {
        ok: true,
        mode: opts.mode.clone(),
        ocr_used,
        frames_total: n,
        frames_read: need_read.len(),
        frames_reused: reuse_of.len(),
        strips_count,
        backend: if reader.is_hardware() { "gpu" } else { "cpu" }.to_string(),
        seconds: (t_wall.elapsed().as_secs_f64() * 1000.0).round() / 1000.0,
        dets,
        crops: crops_out,
        reuse_of,
        times,
    })
}
