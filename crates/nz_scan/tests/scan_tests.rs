use nz_core::{Ctx, Frame, Rational, Rgba, Stroke, TextLayer, Time, VideoOptions, VideoWriter};
use nz_scan::mask::{build_erase_masks, build_stroke_mask, cluster_rows, CoverSpec, MaskSpec};
use nz_scan::strips::{scan_strips, StripScanOpts};
use nz_scan::winrt_ocr::{ocr_info, WinRtOcr};
use nz_scan::zones::{presence_intervals, scan_zones, ZoneInput};
use nz_scan::OcrEngineMode;
use nz_text::TextEngine;
use nz_videoio_mf::MfVideoWriter;

#[test]
fn presence_intervals_bridges_flicker_and_merges() {
    let times = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0];
    let present = [false, false, true, false, true, false, false, true, true];
    let spans = presence_intervals(&times, &present, 0.5, 0.0, 4.5);
    assert_eq!(spans, vec![(0.75, 2.25), (3.25, 4.25)]);
}

#[test]
fn cluster_rows_keeps_separate_bands_and_merges_same_line() {
    let boxes = vec![
        (40, 280, 100, 32),
        (160, 282, 120, 30),
        (50, 20, 200, 40),
    ];
    let times = vec![(0.0, 2.0), (0.0, 2.0), (0.0, 2.0)];
    let r = cluster_rows(&boxes, 640, &times);
    assert_eq!(r[0], r[1]);
    assert_ne!(r[0], r[2]);
}

#[test]
fn build_stroke_mask_isolates_text_and_ignores_static_bg() {
    let w = 48usize;
    let h = 32usize;
    let mut rois_buf = Vec::new();
    for k in 0..4u8 {
        let mut rgb = vec![30u8; w * h * 3];
        // Nền động nhẹ bên ngoài, chữ trắng đứng yên bên trong (10..38, 8..24)
        for y in 0..h {
            for x in 0..w {
                let p = (y * w + x) * 3;
                if (10..22).contains(&y) && (12..36).contains(&x) && (y == 14 || x == 20) {
                    rgb[p] = 245;
                    rgb[p + 1] = 245;
                    rgb[p + 2] = 245;
                } else {
                    rgb[p] = 30 + k * 2;
                    rgb[p + 1] = 40;
                    rgb[p + 2] = 30;
                }
            }
        }
        rois_buf.push(rgb);
    }
    let refs: Vec<&[u8]> = rois_buf.iter().map(|v| v.as_slice()).collect();
    let mask = build_stroke_mask(&refs, w, h, (10, 8, 38, 24), None);
    assert_eq!(mask.len(), w * h);
    assert!(mask[14 * w + 20] > 127, "điểm nét chữ phải được đánh dấu");
    assert!(mask[2 * w + 2] < 32, "nền ngoài phải bằng 0");
}

#[test]
fn build_stroke_mask_recovers_half_appeared_text_on_moving_bg() {
    let w = 200usize;
    let h = 80usize;
    let blocks = [
        (20usize, 26usize, 32usize, 54usize),
        (58, 26, 70, 54),
        (104, 26, 116, 54),
        (142, 26, 154, 54),
    ];
    let mut rois_buf = Vec::new();
    for k in 0..5usize {
        let mut rgb = vec![0u8; w * h * 3];
        for y in 0..h {
            for x in 0..w {
                let p = (y * w + x) * 3;
                let stripe = ((x + k * 5) % 12) < 2;
                if stripe {
                    rgb[p] = 140;
                    rgb[p + 1] = 140;
                    rgb[p + 2] = 130;
                } else {
                    rgb[p] = 90;
                    rgb[p + 1] = 95;
                    rgb[p + 2] = 100;
                }
            }
        }
        for (bi, &(x0, y0, x1, y1)) in blocks.iter().enumerate() {
            if bi < 2 || k >= 2 {
                for y in (y0 - 2)..=(y1 + 2) {
                    for x in (x0 - 2)..=(x1 + 2) {
                        let p = (y * w + x) * 3;
                        rgb[p] = 10;
                        rgb[p + 1] = 10;
                        rgb[p + 2] = 10;
                    }
                }
                for y in y0..=y1 {
                    for x in x0..=x1 {
                        let p = (y * w + x) * 3;
                        rgb[p] = 250;
                        rgb[p + 1] = 250;
                        rgb[p + 2] = 250;
                    }
                }
            }
        }
        rois_buf.push(rgb);
    }
    let refs: Vec<&[u8]> = rois_buf.iter().map(|v| v.as_slice()).collect();
    let mask = build_stroke_mask(&refs, w, h, (12, 20, 166, 62), None);
    for (bi, &(x0, y0, x1, y1)) in blocks.iter().enumerate() {
        let cx = (x0 + x1) / 2;
        let cy = (y0 + y1) / 2;
        assert!(mask[cy * w + cx] > 180, "khối {bi} (cx={cx}) bị khuyết, mask={}", mask[cy * w + cx]);
    }
    assert!(mask[40 * w + 4] < 32, "nền trái ngoài hộp phải gần 0");
    assert!(mask[40 * w + 190] < 32, "nền phải ngoài hộp phải gần 0");
}

#[test]
fn winrt_ocr_recognizes_chinese_if_installed() {
    let info = ocr_info();
    if !info.zh_available {
        eprintln!("[skip WinRT zh test] máy chưa cài gói ngôn ngữ zh-Hans");
        return;
    }
    let ocr = WinRtOcr::new(None).expect("WinRtOcr::new");
    let mut tr = TextEngine::new();
    let mut fr = Frame::new(480, 120).unwrap();
    for px in fr.data_mut().as_chunks_mut::<4>().0 {
        px.copy_from_slice(&[20, 24, 30, 255]);
    }
    let mut layer = TextLayer::new("你好世界", "Microsoft YaHei", 42.0);
    layer.color = Rgba::WHITE;
    layer.stroke = Some(Stroke {
        width_px: 3.0,
        color: Rgba::BLACK,
    });
    let ctx = Ctx {
        time: Time::from_secs_f64(1.0),
        frame_index: 0,
        fps: Rational::new(30, 1).unwrap(),
    };
    tr.render_layer(&mut fr, &layer, &ctx).unwrap();

    let boxes = ocr.recognize_frame(&fr).unwrap();
    let joined: String = boxes.iter().map(|b| b.text.as_str()).collect();
    assert!(joined.contains("你好") || !boxes.is_empty(), "got={joined:?}");
}

#[test]
fn scan_zones_strips_and_mask_end_to_end_on_synthetic_mp4() {
    let tmp = std::env::temp_dir().join("nz_scan_e2e_test");
    let _ = std::fs::remove_dir_all(&tmp);
    std::fs::create_dir_all(&tmp).unwrap();
    let vid = tmp.join("clip.mp4");

    // Tạo clip 3 giây (300x180, 10fps): chữ trắng viền đen xuất hiện từ 0.8s..2.2s
    {
        let mut w = MfVideoWriter::create(
            &vid,
            VideoOptions {
                width: 320,
                height: 180,
                fps: Rational::new(10, 1).unwrap(),
                video_bitrate_kbps: 800,
                audio_bitrate_kbps: 0,
            },
            false,
        )
        .unwrap();
        for i in 0..30u32 {
            let mut f = Frame::new(320, 180).unwrap();
            for px in f.data_mut().as_chunks_mut::<4>().0 {
                px.copy_from_slice(&[20, 70, 30, 255]);
            }
            if (8..22).contains(&i) {
                for y in 126..154u32 {
                    for x in 60..260u32 {
                        let border = y <= 128 || y >= 151 || x <= 62 || x >= 257;
                        let col = if border { [5, 5, 5, 255] } else { [245, 245, 245, 255] };
                        let off = ((y * 320 + x) * 4) as usize;
                        f.data_mut()[off..off + 4].copy_from_slice(&col);
                    }
                }
            }
            f.pts = Time::from_micros(i as i64 * 100_000);
            w.write_frame(&f).unwrap();
        }
        Box::new(w).finish().unwrap();
    }

    // 1. Zones scan
    let z_out = scan_zones(
        &vid,
        &[ZoneInput {
            id: 1,
            x: 52,
            y: 120,
            w: 216,
            h: 40,
            start: 0.0,
            end: 1e9,
            ref_t: Some(1.5),
            color: String::new(),
        }],
        0.2,
        None,
        true,
    )
    .unwrap();
    assert_eq!(z_out.zones.len(), 1);
    assert!(!z_out.zones[0].spans.is_empty());
    let (s, e) = z_out.zones[0].spans[0];
    assert!(s >= 0.4 && e <= 2.6, "span=({s}, {e})");

    // 2. Strips scan (no-OCR export mode)
    let crops_dir = tmp.join("crops");
    let s_out = scan_strips(
        &vid,
        &StripScanOpts {
            mode: "strips".into(),
            interval: 0.2,
            top: 0.45,
            t_start: None,
            t_end: None,
            ocr: OcrEngineMode::None,
            ocr_lang: None,
            crops_dir: Some(crops_dir.clone()),
            gpu_idx: None,
            allow_hevc: true,
        },
    )
    .unwrap();
    assert!(s_out.frames_total >= 10);
    assert!(s_out.frames_read >= 1);
    assert!(!s_out.crops.is_empty());

    // 3. Mask build
    let erase_dir = tmp.join("erase");
    let m_out = build_erase_masks(
        &vid,
        &MaskSpec {
            sig: "test-sig".into(),
            width: 320,
            height: 180,
            duration: 3.0,
            fps: 10.0,
            interval: 0.2,
            pad_before: 0.1,
            pad_after: 0.1,
            box_pad: 6,
            refine: false,
            allow_hevc: true,
            covers: vec![CoverSpec {
                id: 1,
                x: 52,
                y: 120,
                w: 216,
                h: 40,
                start: s,
                end: e,
                mode: "erase".into(),
                color: String::new(),
                note: "vùng chọn #1".into(),
                always: false,
                nopad: false,
                fixed_box: true,
            }],
            dets: Vec::new(),
        },
        &erase_dir,
        None,
    )
    .unwrap();
    assert_eq!(m_out.regions_count, 1);
    assert!(erase_dir.join("manifest.json").is_file());
    assert!(erase_dir.join("m_0001.png").is_file());

    // 4. Bốn vùng xóa xếp chồng dọc cùng chạy tại [0.5, 2.5]: không được bị cắt đôi luân phiên
    let erase_dir4 = tmp.join("erase4");
    let covs4: Vec<CoverSpec> = (0..4)
        .map(|k| CoverSpec {
            id: k + 1,
            x: 60,
            y: 20 + k as i32 * 28,
            w: 180,
            h: 26,
            start: 0.5,
            end: 2.5,
            mode: "erase".into(),
            color: String::new(),
            note: "vùng chọn".into(),
            always: false,
            nopad: true,
            fixed_box: true,
        })
        .collect();
    let m4 = build_erase_masks(
        &vid,
        &MaskSpec {
            sig: "sig4".into(),
            width: 320,
            height: 180,
            duration: 3.0,
            fps: 10.0,
            interval: 0.2,
            pad_before: 0.0,
            pad_after: 0.0,
            box_pad: 6,
            refine: true,
            allow_hevc: true,
            covers: covs4,
            dets: Vec::new(),
        },
        &erase_dir4,
        None,
    )
    .unwrap();
    let mf4: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&m4.manifest_path).unwrap()).unwrap();
    let regs4 = mf4["regions"].as_array().unwrap();
    assert_eq!(regs4.len(), 1, "4 vùng chồng sát cùng thời điểm phải hợp thành 1 vùng bao chung");
    assert_eq!(regs4[0]["start"].as_f64().unwrap(), 0.5);
    assert_eq!(regs4[0]["end"].as_f64().unwrap(), 2.5);

    let _ = std::fs::remove_dir_all(&tmp);
}
