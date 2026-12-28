//! Bộ vẽ chữ tiếng Việt dùng `cosmic-text` + `swash` (đúng OpenType GPOS),
//! hỗ trợ hộp nền bo góc, bóng đổ, viền chữ, và karaoke highlight theo từng từ.

use std::collections::HashMap;
use std::fs;
use std::path::Path;
use std::sync::Mutex;

use cosmic_text::{Align, Attrs, Buffer, Color, Family, FontSystem, Metrics, Shaping, Style, SwashCache, SwashContent, Weight};
use nz_core::{Anchor, Backdrop, Ctx, Error, Filter, Frame, Result, Rgba, Shadow, TextLayer, Time};
use nz_image::GaussianBlur;

#[inline]
fn to_ct_color(c: Rgba) -> Color {
    Color::rgba(c.r, c.g, c.b, c.a)
}

#[inline]
fn blend_pixel_straight(dst: &mut [u8], sr: u8, sg: u8, sb: u8, sa_u8: u8) {
    if sa_u8 == 0 {
        return;
    }
    if sa_u8 == 255 {
        dst[0] = sr;
        dst[1] = sg;
        dst[2] = sb;
        dst[3] = 255;
        return;
    }
    let sa = sa_u8 as f32 / 255.0;
    let da = dst[3] as f32 / 255.0;
    let out_a = sa + da * (1.0 - sa);
    if out_a <= 1e-6 {
        return;
    }
    let dw = da * (1.0 - sa);
    let inv = 1.0 / out_a;
    dst[0] = ((sr as f32 * sa + dst[0] as f32 * dw) * inv).round().clamp(0.0, 255.0) as u8;
    dst[1] = ((sg as f32 * sa + dst[1] as f32 * dw) * inv).round().clamp(0.0, 255.0) as u8;
    dst[2] = ((sb as f32 * sa + dst[2] as f32 * dw) * inv).round().clamp(0.0, 255.0) as u8;
    dst[3] = (out_a * 255.0).round().clamp(0.0, 255.0) as u8;
}

/// SDF hình chữ nhật bo góc (dương bên ngoài, âm bên trong).
#[inline]
fn rounded_rect_sdf(px: f32, py: f32, half_w: f32, half_h: f32, r: f32) -> f32 {
    let qx = px.abs() - (half_w - r);
    let qy = py.abs() - (half_h - r);
    let out_d = (qx.max(0.0).powi(2) + qy.max(0.0).powi(2)).sqrt();
    let in_d = qx.max(qy).min(0.0);
    out_d + in_d - r
}

fn draw_backdrop(frame: &mut Frame, x: f32, y: f32, w: f32, h: f32, bd: Backdrop) {
    if bd.color.a == 0 || w <= 0.0 || h <= 0.0 {
        return;
    }
    let bx0 = x - bd.padding_px;
    let by0 = y - bd.padding_px;
    let bw = w + bd.padding_px * 2.0;
    let bh = h + bd.padding_px * 2.0;
    let r = bd.radius_px.clamp(0.0, (bw * 0.5).min(bh * 0.5));
    let cx = bx0 + bw * 0.5;
    let cy = by0 + bh * 0.5;
    let half_w = bw * 0.5;
    let half_h = bh * 0.5;

    let ix0 = (bx0.floor() as i32 - 1).max(0);
    let iy0 = (by0.floor() as i32 - 1).max(0);
    let ix1 = ((bx0 + bw).ceil() as i32 + 1).min(frame.width() as i32);
    let iy1 = ((by0 + bh).ceil() as i32 + 1).min(frame.height() as i32);
    if ix0 >= ix1 || iy0 >= iy1 {
        return;
    }

    let stride = frame.stride();
    let data = frame.data_mut();
    for py in iy0..iy1 {
        let fy = py as f32 + 0.5 - cy;
        let row = &mut data[py as usize * stride..(py as usize + 1) * stride];
        for px in ix0..ix1 {
            let fx = px as f32 + 0.5 - cx;
            let d = rounded_rect_sdf(fx, fy, half_w, half_h, r);
            if d >= 0.5 {
                continue;
            }
            let cov = (0.5 - d).clamp(0.0, 1.0);
            let sa = (bd.color.a as f32 * cov).round().clamp(0.0, 255.0) as u8;
            let off = px as usize * 4;
            blend_pixel_straight(&mut row[off..off + 4], bd.color.r, bd.color.g, bd.color.b, sa);
        }
    }
}

/// Dãn nở mặt nạ alpha theo hình tròn bán kính `radius` (phục vụ viền chữ mượt, không vuông góc).
fn dilate_mask_circle(src: &[u8], w: usize, h: usize, radius: f32) -> Vec<u8> {
    let r = radius.ceil() as i32;
    if r <= 0 {
        return src.to_vec();
    }
    let mut offsets = Vec::new();
    let r2 = radius * radius;
    for dy in -r..=r {
        for dx in -r..=r {
            let dist2 = (dx * dx + dy * dy) as f32;
            if dist2 <= r2 + radius {
                let weight = if dist2 <= (radius - 0.5).max(0.0).powi(2) {
                    1.0f32
                } else {
                    (radius + 0.5 - dist2.sqrt()).clamp(0.0, 1.0)
                };
                if weight > 0.01 {
                    offsets.push((dx, dy, weight));
                }
            }
        }
    }

    let mut dst = vec![0u8; w * h];
    for y in 0..h {
        for x in 0..w {
            let val = src[y * w + x];
            if val == 0 {
                continue;
            }
            for &(dx, dy, weight) in &offsets {
                let nx = x as i32 + dx;
                let ny = y as i32 + dy;
                if nx < 0 || ny < 0 || nx >= w as i32 || ny >= h as i32 {
                    continue;
                }
                let contrib = (val as f32 * weight).round().min(255.0) as u8;
                let idx = ny as usize * w + nx as usize;
                if contrib > dst[idx] {
                    dst[idx] = contrib;
                }
            }
        }
    }
    dst
}

struct RasterizedGlyph {
    x: i32,
    y: i32,
    w: usize,
    h: usize,
    color: Rgba,
    content: SwashContent,
    data: Vec<u8>,
}

/// Tách `layer.text` thành các đoạn `(chuỗi, màu)` khớp với karaoke `words_reached(t)`.
fn build_karaoke_spans(layer: &TextLayer, t: Time) -> Vec<(String, Rgba)> {
    let Some(hi) = layer.highlight else {
        return vec![(layer.text.clone(), layer.color)];
    };
    if layer.words.is_empty() {
        return vec![(layer.text.clone(), layer.color)];
    }

    let reached = layer.words_reached(t);
    let mut spans: Vec<(String, Rgba)> = Vec::new();
    let mut word_idx = 0usize;
    let mut chars = layer.text.char_indices().peekable();

    while let Some(&(start, ch)) = chars.peek() {
        if ch.is_whitespace() {
            let mut end = start + ch.len_utf8();
            chars.next();
            while let Some(&(i, c)) = chars.peek() {
                if !c.is_whitespace() {
                    break;
                }
                end = i + c.len_utf8();
                chars.next();
            }
            let col = if word_idx > 0 && word_idx < reached {
                hi
            } else {
                layer.color
            };
            spans.push((layer.text[start..end].to_string(), col));
        } else {
            let mut end = start + ch.len_utf8();
            chars.next();
            while let Some(&(i, c)) = chars.peek() {
                if c.is_whitespace() {
                    break;
                }
                end = i + c.len_utf8();
                chars.next();
            }
            let col = if word_idx < reached { hi } else { layer.color };
            spans.push((layer.text[start..end].to_string(), col));
            word_idx += 1;
        }
    }

    if spans.is_empty() {
        spans.push((layer.text.clone(), layer.color));
    }
    spans
}

fn align_for_anchor(anchor: Anchor) -> Align {
    match anchor {
        Anchor::TopLeft | Anchor::MiddleLeft | Anchor::BottomLeft => Align::Left,
        Anchor::TopCenter | Anchor::Center | Anchor::BottomCenter => Align::Center,
        Anchor::TopRight | Anchor::MiddleRight | Anchor::BottomRight => Align::Right,
    }
}

/// Bộ máy render chữ dựa trên `cosmic-text` + `swash` (tái sử dụng cache glyph giữa các frame).
pub struct TextEngine {
    font_system: FontSystem,
    swash_cache: SwashCache,
    loaded_files: HashMap<String, (String, Weight, Style)>,
}

impl Default for TextEngine {
    fn default() -> Self {
        Self::new()
    }
}

impl TextEngine {
    /// Tạo engine kèm sẵn danh sách font hệ thống Windows.
    pub fn new() -> Self {
        Self {
            font_system: FontSystem::new(),
            swash_cache: SwashCache::new(),
            loaded_files: HashMap::new(),
        }
    }

    /// Nạp thêm một file `.ttf` hoặc `.otf` và trả về tên họ font (`family`) đã đăng ký.
    pub fn load_font_file(&mut self, path: impl AsRef<Path>) -> Result<String> {
        let (fam, _, _) = self.load_font_file_meta(path)?;
        Ok(fam)
    }

    fn load_font_file_meta(&mut self, path: impl AsRef<Path>) -> Result<(String, Weight, Style)> {
        let p = path.as_ref();
        let key = p.to_string_lossy().to_string();
        if let Some(meta) = self.loaded_files.get(&key) {
            return Ok(meta.clone());
        }
        let ext = p
            .extension()
            .and_then(|s| s.to_str())
            .map(|s| s.to_ascii_lowercase())
            .unwrap_or_default();
        if ext != "ttf" && ext != "otf" && ext != "ttc" {
            return Err(Error::unsupported(format!(
                "định dạng font `.{ext}` chưa hỗ trợ (chỉ .ttf, .otf)"
            )));
        }
        let bytes = fs::read(p)?;
        let meta = self.load_font_bytes_meta(bytes)?;
        self.loaded_files.insert(key, meta.clone());
        Ok(meta)
    }

    /// Nạp font từ bộ đệm byte `.ttf`/`.otf` và trả về tên họ font chính.
    pub fn load_font_bytes(&mut self, bytes: Vec<u8>) -> Result<String> {
        let (fam, _, _) = self.load_font_bytes_meta(bytes)?;
        Ok(fam)
    }

    fn load_font_bytes_meta(&mut self, bytes: Vec<u8>) -> Result<(String, Weight, Style)> {
        let ids = self.font_system.db_mut().load_font_source(cosmic_text::fontdb::Source::Binary(
            std::sync::Arc::new(bytes),
        ));
        let first_id = ids
            .first()
            .copied()
            .ok_or_else(|| Error::Decode("file font không chứa face nào hợp lệ".into()))?;
        let face = self
            .font_system
            .db()
            .face(first_id)
            .ok_or_else(|| Error::Decode("không đọc được thông tin font vừa nạp".into()))?;
        let family = face
            .families
            .first()
            .map(|(name, _)| name.clone())
            .ok_or_else(|| Error::Decode("font thiếu tên family".into()))?;
        Ok((family, face.weight, face.style))
    }

    fn resolve_font_meta(&mut self, font_spec: &str) -> Result<(String, Weight, Style)> {
        let p = Path::new(font_spec);
        let looks_like_file = font_spec.contains('\\')
            || font_spec.contains('/')
            || font_spec.to_ascii_lowercase().ends_with(".ttf")
            || font_spec.to_ascii_lowercase().ends_with(".otf");
        if looks_like_file {
            if !p.exists() {
                return Err(Error::invalid(
                    "text.font",
                    format!("không tìm thấy file font `{font_spec}`"),
                ));
            }
            return self.load_font_file_meta(p);
        }
        // Hỗ trợ hậu tố kiểu chữ trên tên font hệ thống: "Arial Bold", "Arial Italic", "Arial Bold Italic"
        // (giúp các app gọi nzm bật đậm/nghiêng trực tiếp qua trường `captions.font` chuẩn).
        let trimmed = font_spec.trim();
        let lower = trimmed.to_ascii_lowercase();
        if let Some(base) = lower.strip_suffix(" bold italic") {
            let fam = trimmed[..base.len()].trim();
            if !fam.is_empty() {
                return Ok((fam.to_string(), Weight::BOLD, Style::Italic));
            }
        }
        if let Some(base) = lower.strip_suffix(" italic bold") {
            let fam = trimmed[..base.len()].trim();
            if !fam.is_empty() {
                return Ok((fam.to_string(), Weight::BOLD, Style::Italic));
            }
        }
        if let Some(base) = lower.strip_suffix(" bold") {
            let fam = trimmed[..base.len()].trim();
            if !fam.is_empty() {
                return Ok((fam.to_string(), Weight::BOLD, Style::Normal));
            }
        }
        if let Some(base) = lower.strip_suffix(" italic") {
            let fam = trimmed[..base.len()].trim();
            if !fam.is_empty() {
                return Ok((fam.to_string(), Weight::NORMAL, Style::Italic));
            }
        }
        Ok((trimmed.to_string(), Weight::NORMAL, Style::Normal))
    }

    /// Vẽ một `TextLayer` lên `frame` tại thời điểm `ctx.time`.
    pub fn render_layer(&mut self, frame: &mut Frame, layer: &TextLayer, ctx: &Ctx) -> Result<()> {
        if !layer.is_active(ctx.time) || layer.text.trim().is_empty() {
            return Ok(());
        }
        if !layer.size_px.is_finite() || layer.size_px <= 0.0 || layer.size_px > 2048.0 {
            return Err(Error::invalid("text.size_px", "cỡ chữ phải trong (0, 2048]"));
        }

        let (family_name, weight, style) = self.resolve_font_meta(&layer.font)?;
        let line_height = (layer.size_px * 1.38).ceil();
        let metrics = Metrics::new(layer.size_px, line_height);
        let mut buffer = Buffer::new(&mut self.font_system, metrics);

        let max_w = layer
            .placement
            .max_width
            .map(|ratio| (ratio.clamp(0.05, 1.0) * frame.width() as f32).max(layer.size_px));
        buffer.set_size(&mut self.font_system, max_w, None);

        let base_attrs = Attrs::new()
            .family(Family::Name(&family_name))
            .weight(weight)
            .style(style)
            .color(to_ct_color(layer.color));
        let align = align_for_anchor(layer.placement.anchor);

        let owned_spans = build_karaoke_spans(layer, ctx.time);
        let rich: Vec<(&str, Attrs)> = owned_spans
            .iter()
            .map(|(s, col)| (s.as_str(), base_attrs.clone().color(to_ct_color(*col))))
            .collect();

        buffer.set_rich_text(
            &mut self.font_system,
            rich,
            &base_attrs,
            Shaping::Advanced,
            Some(align),
        );
        buffer.shape_until_scroll(&mut self.font_system, false);

        // Thu thập glyph đã rasterize và tính khung bao sát mực (bao gồm cả dấu ghép trên/dưới)
        let mut glyphs = Vec::new();
        let mut min_x = i32::MAX;
        let mut min_y = i32::MAX;
        let mut max_x = i32::MIN;
        let mut max_y = i32::MIN;

        for run in buffer.layout_runs() {
            let line_y = run.line_y.round() as i32;
            for glyph in run.glyphs {
                let physical = glyph.physical((0.0, 0.0), 1.0);
                let Some(img) = self.swash_cache.get_image(&mut self.font_system, physical.cache_key)
                else {
                    continue;
                };
                if img.placement.width == 0 || img.placement.height == 0 {
                    continue;
                }
                let gx = physical.x + img.placement.left;
                let gy = line_y + physical.y - img.placement.top;
                let gw = img.placement.width as usize;
                let gh = img.placement.height as usize;

                min_x = min_x.min(gx);
                min_y = min_y.min(gy);
                max_x = max_x.max(gx + gw as i32);
                max_y = max_y.max(gy + gh as i32);

                let color = glyph.color_opt.map_or(layer.color, |c| {
                    Rgba::new(c.r(), c.g(), c.b(), c.a())
                });
                glyphs.push(RasterizedGlyph {
                    x: gx,
                    y: gy,
                    w: gw,
                    h: gh,
                    color,
                    content: img.content,
                    data: img.data.clone(),
                });
            }
        }

        if glyphs.is_empty() || min_x >= max_x || min_y >= max_y {
            return Ok(());
        }

        let ink_w = (max_x - min_x) as usize;
        let ink_h = (max_y - min_y) as usize;

        // Tính tọa độ gốc trên Frame theo Placement + Anchor
        let anchor_x = layer.placement.x * frame.width() as f32;
        let anchor_y = layer.placement.y * frame.height() as f32;
        let (dx_anchor, dy_anchor) = match layer.placement.anchor {
            Anchor::TopLeft => (0.0, 0.0),
            Anchor::TopCenter => (-0.5, 0.0),
            Anchor::TopRight => (-1.0, 0.0),
            Anchor::MiddleLeft => (0.0, -0.5),
            Anchor::Center => (-0.5, -0.5),
            Anchor::MiddleRight => (-1.0, -0.5),
            Anchor::BottomLeft => (0.0, -1.0),
            Anchor::BottomCenter => (-0.5, -1.0),
            Anchor::BottomRight => (-1.0, -1.0),
        };
        let dst_x0 = (anchor_x + dx_anchor * ink_w as f32).round() as i32;
        let dst_y0 = (anchor_y + dy_anchor * ink_h as f32).round() as i32;

        // 1. Hộp nền bo góc (Backdrop)
        if let Some(bd) = layer.backdrop {
            let stroke_pad = layer.stroke.map_or(0.0, |s| s.width_px.max(0.0));
            draw_backdrop(
                frame,
                dst_x0 as f32 - stroke_pad,
                dst_y0 as f32 - stroke_pad,
                ink_w as f32 + stroke_pad * 2.0,
                ink_h as f32 + stroke_pad * 2.0,
                bd,
            );
        }

        // Tạo mặt nạ alpha dùng chung cho Stroke và Shadow (nếu cần)
        let stroke_r = layer.stroke.map_or(0.0, |s| s.width_px.max(0.0));
        let need_mask = layer.stroke.is_some() || layer.shadow.is_some();

        let (mask_pad, mask_w, mask_h, stroke_mask) = if need_mask {
            let pad = stroke_r.ceil() as usize;
            let mw = ink_w + pad * 2;
            let mh = ink_h + pad * 2;
            let mut base_mask = vec![0u8; mw * mh];
            for g in &glyphs {
                let ox = (g.x - min_x) as usize + pad;
                let oy = (g.y - min_y) as usize + pad;
                for gy in 0..g.h {
                    for gx in 0..g.w {
                        let a = match g.content {
                            SwashContent::Mask => g.data[gy * g.w + gx],
                            SwashContent::Color => g.data[(gy * g.w + gx) * 4 + 3],
                            SwashContent::SubpixelMask => {
                                let i = (gy * g.w + gx) * 3;
                                ((g.data[i] as u16 + g.data[i + 1] as u16 + g.data[i + 2] as u16) / 3) as u8
                            }
                        };
                        let idx = (oy + gy) * mw + (ox + gx);
                        if a > base_mask[idx] {
                            base_mask[idx] = a;
                        }
                    }
                }
            }
            let dilated = if stroke_r > 0.05 {
                dilate_mask_circle(&base_mask, mw, mh, stroke_r)
            } else {
                base_mask
            };
            (pad, mw, mh, Some(dilated))
        } else {
            (0, 0, 0, None)
        };

        // 2. Bóng đổ (Drop Shadow)
        if let (Some(sh), Some(ref smask)) = (layer.shadow, &stroke_mask) {
            if sh.color.a > 0 {
                render_shadow(
                    frame,
                    smask,
                    mask_w,
                    mask_h,
                    dst_x0 - mask_pad as i32,
                    dst_y0 - mask_pad as i32,
                    sh,
                    ctx,
                )?;
            }
        }

        // 3. Viền chữ (Stroke)
        if let (Some(st), Some(ref smask)) = (layer.stroke, &stroke_mask) {
            if st.width_px > 0.05 && st.color.a > 0 {
                blit_tinted_mask(
                    frame,
                    smask,
                    mask_w,
                    mask_h,
                    dst_x0 - mask_pad as i32,
                    dst_y0 - mask_pad as i32,
                    st.color,
                );
            }
        }

        // 4. Lớp chữ chính (có màu highlight từng từ nếu là karaoke)
        let fw = frame.width() as i32;
        let fh = frame.height() as i32;
        let stride = frame.stride();
        let data = frame.data_mut();

        for g in &glyphs {
            let gx0 = dst_x0 + (g.x - min_x);
            let gy0 = dst_y0 + (g.y - min_y);
            for ly in 0..g.h {
                let py = gy0 + ly as i32;
                if py < 0 || py >= fh {
                    continue;
                }
                let row = &mut data[py as usize * stride..(py as usize + 1) * stride];
                for lx in 0..g.w {
                    let px = gx0 + lx as i32;
                    if px < 0 || px >= fw {
                        continue;
                    }
                    let off = px as usize * 4;
                    match g.content {
                        SwashContent::Mask => {
                            let cov = g.data[ly * g.w + lx];
                            if cov == 0 {
                                continue;
                            }
                            let sa = ((cov as u16 * g.color.a as u16 + 127) / 255) as u8;
                            blend_pixel_straight(&mut row[off..off + 4], g.color.r, g.color.g, g.color.b, sa);
                        }
                        SwashContent::Color => {
                            let i = (ly * g.w + lx) * 4;
                            let sa = ((g.data[i + 3] as u16 * g.color.a as u16 + 127) / 255) as u8;
                            blend_pixel_straight(&mut row[off..off + 4], g.data[i], g.data[i + 1], g.data[i + 2], sa);
                        }
                        SwashContent::SubpixelMask => {
                            let i = (ly * g.w + lx) * 3;
                            let cov = ((g.data[i] as u16 + g.data[i + 1] as u16 + g.data[i + 2] as u16) / 3) as u8;
                            let sa = ((cov as u16 * g.color.a as u16 + 127) / 255) as u8;
                            blend_pixel_straight(&mut row[off..off + 4], g.color.r, g.color.g, g.color.b, sa);
                        }
                    }
                }
            }
        }

        Ok(())
    }
}

fn blit_tinted_mask(frame: &mut Frame, mask: &[u8], mw: usize, mh: usize, x0: i32, y0: i32, color: Rgba) {
    let fw = frame.width() as i32;
    let fh = frame.height() as i32;
    let stride = frame.stride();
    let data = frame.data_mut();

    for my in 0..mh {
        let py = y0 + my as i32;
        if py < 0 || py >= fh {
            continue;
        }
        let row = &mut data[py as usize * stride..(py as usize + 1) * stride];
        let mrow = &mask[my * mw..(my + 1) * mw];
        for (mx, &cov) in mrow.iter().enumerate() {
            if cov == 0 {
                continue;
            }
            let px = x0 + mx as i32;
            if px < 0 || px >= fw {
                continue;
            }
            let sa = ((cov as u16 * color.a as u16 + 127) / 255) as u8;
            let off = px as usize * 4;
            blend_pixel_straight(&mut row[off..off + 4], color.r, color.g, color.b, sa);
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn render_shadow(
    frame: &mut Frame,
    mask: &[u8],
    mw: usize,
    mh: usize,
    x0: i32,
    y0: i32,
    sh: Shadow,
    ctx: &Ctx,
) -> Result<()> {
    let ox = x0 + sh.dx_px.round() as i32;
    let oy = y0 + sh.dy_px.round() as i32;
    if sh.blur_px <= 0.4 {
        blit_tinted_mask(frame, mask, mw, mh, ox, oy, sh.color);
        return Ok(());
    }

    let pad = (sh.blur_px * 2.5).ceil() as usize;
    let sw = mw + pad * 2;
    let sh_h = mh + pad * 2;
    let mut shadow_frame = Frame::new(sw as u32, sh_h as u32)?;
    let s_stride = shadow_frame.stride();
    let s_data = shadow_frame.data_mut();
    for my in 0..mh {
        let dst_row = &mut s_data[(my + pad) * s_stride..(my + pad + 1) * s_stride];
        for mx in 0..mw {
            let cov = mask[my * mw + mx];
            if cov == 0 {
                continue;
            }
            let off = (mx + pad) * 4;
            dst_row[off] = sh.color.r;
            dst_row[off + 1] = sh.color.g;
            dst_row[off + 2] = sh.color.b;
            dst_row[off + 3] = ((cov as u16 * sh.color.a as u16 + 127) / 255) as u8;
        }
    }
    GaussianBlur::new(sh.blur_px)?.apply(&mut shadow_frame, ctx)?;
    nz_image::alpha_composite_over(frame, &shadow_frame, ox - pad as i32, oy - pad as i32);
    Ok(())
}

/// Bộ lọc `Filter` vẽ một hoặc nhiều `TextLayer` lên khung hình (an toàn `Send + Sync`).
pub struct TextOverlay {
    layers: Vec<TextLayer>,
    engine: Mutex<TextEngine>,
}

impl TextOverlay {
    pub fn new(layers: Vec<TextLayer>) -> Self {
        Self {
            layers,
            engine: Mutex::new(TextEngine::new()),
        }
    }

    pub fn single(layer: TextLayer) -> Self {
        Self::new(vec![layer])
    }

    pub fn layers(&self) -> &[TextLayer] {
        &self.layers
    }
}

impl Filter for TextOverlay {
    fn name(&self) -> &str {
        "text_overlay"
    }

    fn apply(&self, frame: &mut Frame, ctx: &Ctx) -> Result<()> {
        let mut engine = self
            .engine
            .lock()
            .map_err(|_| Error::Other("khóa TextEngine bị lỗi".into()))?;
        for layer in &self.layers {
            engine.render_layer(frame, layer, ctx)?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::srt::{parse_srt, srt_to_layers};
    use nz_core::{Placement, Rational, Stroke};

    fn ctx_at(sec: f64) -> Ctx {
        Ctx {
            time: Time::from_secs_f64(sec),
            frame_index: (sec * 30.0) as u64,
            fps: Rational::new(30, 1).unwrap(),
        }
    }

    #[test]
    fn renders_vietnamese_stacked_diacritics_on_three_fonts() {
        let fonts = [
            r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\calibri.ttf",
            r"C:\Windows\Fonts\consola.ttf",
        ];
        let mut engine = TextEngine::new();
        for font_path in fonts {
            assert!(Path::new(font_path).exists(), "thiếu font test {font_path}");
            let mut frame = Frame::filled(900, 180, Rgba::new(20, 24, 34, 255)).unwrap();
            let mut layer = TextLayer::new(
                "Tiếng Việt: ế ộ ử ữ ậ ệ ổ ừ — Đêm mưa",
                font_path,
                42.0,
            );
            layer.placement = Placement {
                x: 0.5,
                y: 0.5,
                anchor: Anchor::Center,
                max_width: Some(0.92),
            };
            layer.stroke = Some(Stroke { width_px: 2.5, color: Rgba::BLACK });
            layer.shadow = Some(Shadow {
                dx_px: 3.0,
                dy_px: 3.0,
                blur_px: 4.0,
                color: Rgba::new(0, 0, 0, 180),
            });
            layer.backdrop = Some(Backdrop {
                color: Rgba::new(0, 0, 0, 140),
                padding_px: 14.0,
                radius_px: 12.0,
            });
            engine.render_layer(&mut frame, &layer, &ctx_at(0.0)).unwrap();

            // Kiểm tra thực sự có pixel chữ trắng được vẽ lên khung
            let white_pixels = frame
                .data()
                .as_chunks::<4>()
                .0
                .iter()
                .filter(|p| p[0] > 220 && p[1] > 220 && p[2] > 220)
                .count();
            assert!(white_pixels > 500, "font {font_path} không vẽ đủ nét chữ ({white_pixels})");
        }
    }

    #[test]
    fn karaoke_highlights_reached_words_from_srt() {
        let srt = "1\n00:00:00,000 --> 00:00:02,000\nTiếng Việt rất đẹp\n";
        let cues = parse_srt(srt).unwrap();
        let mut tmpl = TextLayer::new("", r"C:\Windows\Fonts\arialbd.ttf", 48.0);
        tmpl.highlight = Some(Rgba::from_hex("#FFD700").unwrap());
        tmpl.placement = Placement { x: 0.5, y: 0.5, anchor: Anchor::Center, max_width: Some(0.9) };
        let layers = srt_to_layers(&cues, &tmpl);
        let overlay = TextOverlay::new(layers);

        let mut f_mid = Frame::filled(800, 160, Rgba::BLACK).unwrap();
        overlay.apply(&mut f_mid, &ctx_at(0.8)).unwrap();

        let gold_px = f_mid
            .data()
            .as_chunks::<4>()
            .0
            .iter()
            .filter(|p| p[0] > 220 && p[1] > 180 && p[2] < 40)
            .count();
        let white_px = f_mid
            .data()
            .as_chunks::<4>()
            .0
            .iter()
            .filter(|p| p[0] > 220 && p[1] > 220 && p[2] > 220)
            .count();
        assert!(gold_px > 200, "thiếu pixel vàng karaoke ({gold_px})");
        assert!(white_px > 200, "thiếu pixel trắng cho từ chưa đọc ({white_px})");
    }

    #[test]
    fn font_bold_suffix_renders_heavier_than_regular() {
        let mut engine = TextEngine::new();
        let count_ink = |engine: &mut TextEngine, font: &str| -> usize {
            let mut frame = Frame::filled(600, 120, Rgba::BLACK).unwrap();
            let mut layer = TextLayer::new("Phụ đề tiếng Việt đậm", font, 42.0);
            layer.placement = Placement {
                x: 0.5,
                y: 0.5,
                anchor: Anchor::Center,
                max_width: Some(0.95),
            };
            engine.render_layer(&mut frame, &layer, &ctx_at(0.0)).unwrap();
            frame
                .data()
                .as_chunks::<4>()
                .0
                .iter()
                .filter(|p| p[0] > 160)
                .count()
        };
        let regular_px = count_ink(&mut engine, "Arial");
        let bold_px = count_ink(&mut engine, "Arial Bold");
        assert!(
            bold_px > regular_px + (regular_px / 10),
            "Arial Bold ({bold_px} px) phải đậm hơn rõ rệt so với Arial ({regular_px} px)"
        );
    }
}
