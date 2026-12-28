use super::*;
use serde_json::json;

const GPU_OPTS: RenderOptions = RenderOptions {
    backend: Backend::Gpu,
    gpu: None,
};
const CPU_OPTS: RenderOptions = RenderOptions {
    backend: Backend::Cpu,
    gpu: None,
};

/// Kiểm tra khả năng mở GPU trên một timeline nền thuần (không có `animation`) để chỉ bỏ qua khi
/// máy thực sự không có GPU D3D11; mọi lỗi triển khai trên timeline có nhân vật đều phải làm fail test.
fn has_gpu_for_tests() -> bool {
    let plain = parse(
        r#"{"video":{"width":64,"height":48,"fps":10},"scenes":[{"image":"bg.png","duration":1}]}"#,
        &reg(),
    )
    .unwrap()
    .0;
    match resolve_gpu(&plain, &GPU_OPTS) {
        Ok(Some(_)) => true,
        Ok(None) => {
            eprintln!("[bỏ qua test GPU nhân vật] không có thiết bị GPU khả dụng");
            false
        }
        Err(e) => {
            eprintln!("[bỏ qua test GPU nhân vật] không mở được GPU: {e}");
            false
        }
    }
}

fn assert_frames_close(cpu: &Frame, gpu: &Frame, max_tol: u8, min_psnr: f64, label: &str) {
    assert_eq!(cpu.pts, gpu.pts, "{label}: PTS lệch");
    assert_eq!(
        (cpu.width(), cpu.height()),
        (gpu.width(), gpu.height()),
        "{label}: kích thước khung lệch"
    );
    let diff = nz_core::compare(cpu, gpu).unwrap();
    if !diff.within(max_tol) || diff.psnr_db < min_psnr {
        let mut worst = (
            0u32,
            0u32,
            0u8,
            Rgba::new(0, 0, 0, 0),
            Rgba::new(0, 0, 0, 0),
        );
        for y in 0..cpu.height() {
            for x in 0..cpu.width() {
                let a = cpu.pixel(x, y).unwrap();
                let b = gpu.pixel(x, y).unwrap();
                let d = [
                    a.r.abs_diff(b.r),
                    a.g.abs_diff(b.g),
                    a.b.abs_diff(b.b),
                    a.a.abs_diff(b.a),
                ]
                .into_iter()
                .max()
                .unwrap();
                if d > worst.2 {
                    worst = (x, y, d, a, b);
                }
            }
        }
        panic!(
            "{label}: CPU và GPU lệch quá dung sai (tol={max_tol}, min_psnr={min_psnr}): {diff:?}; \
             điểm xấu nhất ({},{}) lệch {}: cpu={:?}, gpu={:?}",
            worst.0, worst.1, worst.2, worst.3, worst.4
        );
    }
}

fn assert_gpu_stayed_on_gpu(gpu: &mut BoxSource<'_>, label: &str) {
    assert_eq!(
        gpu.backend_name(),
        "gpu",
        "{label}: nguồn GPU không được âm thầm lùi về CPU"
    );
    let warns = gpu.drain_runtime_warnings();
    assert!(
        warns.is_empty(),
        "{label}: phát sinh cảnh báo runtime trên GPU: {warns:?}"
    );
}

fn save_bg(d: &TempDir, name: &str, w: u32, h: u32, color: Rgba) {
    nz_image::save_png(&Frame::filled(w, h, color).unwrap(), d.0.join(name)).unwrap();
}

/// Tạo bộ ảnh nhân vật bất đối xứng (32x40, neo chân [12, 38]) có viền bán trong suốt quanh nền
/// trong suốt RGB=(0,0,0,0) để bắt lỗi premultiply, lật, scale, mắt và 3 khẩu hình miệng.
fn write_hero_rig(d: &TempDir, prefix: &str) -> String {
    let dir = d.0.join(prefix);
    std::fs::create_dir_all(&dir).unwrap();

    let make_body = |step: bool| {
        let mut f = Frame::filled(32, 40, Rgba::new(0, 0, 0, 0)).unwrap();
        // Tai bất đối xứng nghiêng về bên phải có viền bán trong suốt.
        for y in 2..11u32 {
            for x in 19..29u32 {
                let edge = y == 2 || x == 19 || x == 28;
                let mid = y == 3 || x == 20 || x == 27;
                let px = if edge {
                    Rgba::new(255, 255, 0, 72)
                } else if mid {
                    Rgba::new(255, 255, 0, 168)
                } else {
                    Rgba::new(255, 220, 40, 255)
                };
                f.set_pixel(x, y, px);
            }
        }
        // Thân nhân vật có viền bán trong suốt 2 lớp + sọc bất đối xứng bên trái.
        let y_shift = if step { 1 } else { 0 };
        for y in (9 - y_shift)..36u32 {
            for x in 4..26u32 {
                let outer = x == 4 || x == 25 || y == 9 - y_shift || y == 35;
                let inner = x == 5 || x == 24 || y == 10 - y_shift || y == 34;
                let px = if outer {
                    Rgba::new(255, 255, 0, 64)
                } else if inner {
                    Rgba::new(255, 255, 0, 160)
                } else if x < 10 {
                    Rgba::new(240, 150, 25, 255)
                } else {
                    Rgba::new(255, 220, 40, 255)
                };
                f.set_pixel(x, y, px);
            }
        }
        // Chân bước lệch nhau giữa hai tư thế.
        let (lx, rx) = if step {
            (7..12, 18..23)
        } else {
            (9..14, 16..21)
        };
        for y in 35..39u32 {
            for x in lx.clone() {
                f.set_pixel(x, y, Rgba::new(210, 120, 30, 255));
            }
            for x in rx.clone() {
                f.set_pixel(x, y, Rgba::new(235, 160, 40, 220));
            }
        }
        f
    };

    nz_image::save_png(&make_body(false), dir.join("rest.png")).unwrap();
    nz_image::save_png(&make_body(true), dir.join("step.png")).unwrap();

    // Mắt mở (bất đối xứng: đốm sáng bên phải) + viền bán trong suốt.
    let mut eyes_open = Frame::filled(10, 6, Rgba::new(0, 0, 0, 0)).unwrap();
    for y in 0..6u32 {
        for x in 1..9u32 {
            let edge = y == 0 || y == 5 || x == 1 || x == 8;
            let px = if edge {
                Rgba::new(20, 40, 240, 128)
            } else if x >= 6 && y <= 2 {
                Rgba::new(255, 255, 255, 255)
            } else {
                Rgba::new(20, 40, 240, 255)
            };
            eyes_open.set_pixel(x, y, px);
        }
    }
    nz_image::save_png(&eyes_open, dir.join("eyes_open.png")).unwrap();

    // Mắt nhắm: vạch ngang đậm có chống răng cưa bán trong suốt.
    let mut eyes_closed = Frame::filled(10, 6, Rgba::new(0, 0, 0, 0)).unwrap();
    for x in 1..9u32 {
        eyes_closed.set_pixel(x, 2, Rgba::new(30, 20, 20, 110));
        eyes_closed.set_pixel(x, 3, Rgba::new(30, 20, 20, 255));
        eyes_closed.set_pixel(x, 4, Rgba::new(30, 20, 20, 110));
    }
    nz_image::save_png(&eyes_closed, dir.join("eyes_closed.png")).unwrap();

    // Miệng khép.
    let mut m_closed = Frame::filled(10, 6, Rgba::new(0, 0, 0, 0)).unwrap();
    for x in 2..8u32 {
        m_closed.set_pixel(x, 3, Rgba::new(80, 20, 40, 255));
    }
    nz_image::save_png(&m_closed, dir.join("m_closed.png")).unwrap();

    // Miệng hé (bán trong suốt để kiểm tra ghép nhóm với thân).
    let mut m_half = Frame::filled(10, 6, Rgba::new(0, 0, 0, 0)).unwrap();
    for y in 2..5u32 {
        for x in 2..8u32 {
            m_half.set_pixel(x, y, Rgba::new(40, 220, 220, 200));
        }
    }
    nz_image::save_png(&m_half, dir.join("m_half.png")).unwrap();

    // Miệng mở rộng có viền bán trong suốt.
    let mut m_open = Frame::filled(10, 6, Rgba::new(0, 0, 0, 0)).unwrap();
    for y in 0..6u32 {
        for x in 1..9u32 {
            let edge = y == 0 || y == 5 || x == 1 || x == 8;
            let px = if edge {
                Rgba::new(230, 30, 120, 130)
            } else {
                Rgba::new(230, 30, 120, 255)
            };
            m_open.set_pixel(x, y, px);
        }
    }
    nz_image::save_png(&m_open, dir.join("m_open.png")).unwrap();

    let rig = json!({
        "version": 1,
        "size": [32, 40],
        "anchor": [12, 38],
        "poses": {
            "rest": { "image": "rest.png", "face": [14, 16] },
            "step": { "image": "step.png", "face": [14, 14] }
        },
        "actions": {
            "idle": { "poses": ["rest"] },
            "walk": { "poses": ["rest", "step"], "stride_px": 24 }
        },
        "eyes": { "offset": [-4, -5], "open": "eyes_open.png", "closed": "eyes_closed.png" },
        "mouth": {
            "offset": [-4, 4],
            "closed": "m_closed.png",
            "half": "m_half.png",
            "open": "m_open.png"
        }
    });
    std::fs::write(dir.join("rig.json"), rig.to_string()).unwrap();
    format!("{prefix}/rig.json")
}

/// Rig đơn giản màu tương phản bán trong suốt để kiểm tra thứ tự lớp `z` và viền premultiply.
fn write_badge_rig(d: &TempDir, prefix: &str, core: Rgba, rim: Rgba) -> String {
    let dir = d.0.join(prefix);
    std::fs::create_dir_all(&dir).unwrap();

    let mut body = Frame::filled(24, 24, Rgba::new(0, 0, 0, 0)).unwrap();
    for y in 4..20u32 {
        for x in 4..20u32 {
            let edge = x < 6 || x >= 18 || y < 6 || y >= 18;
            body.set_pixel(x, y, if edge { rim } else { core });
        }
    }
    nz_image::save_png(&body, dir.join("body.png")).unwrap();
    nz_image::save_png(&Frame::new(4, 4).unwrap(), dir.join("empty.png")).unwrap();

    let rig = json!({
        "version": 1,
        "size": [24, 24],
        "anchor": [12, 12],
        "poses": { "rest": { "image": "body.png", "face": [12, 12] } },
        "actions": { "idle": { "poses": ["rest"] } },
        "eyes": { "offset": [0, 0], "open": "empty.png", "closed": "empty.png" },
        "mouth": { "offset": [0, 0], "closed": "empty.png" }
    });
    std::fs::write(dir.join("rig.json"), rig.to_string()).unwrap();
    format!("{prefix}/rig.json")
}

/// Ghi WAV stereo 48 kHz gồm các đoạn `(giây, biên độ)` hình sin 700 Hz để kích đủ Closed / Half / Open.
fn write_multilevel_wav(d: &TempDir, name: &str, segs: &[(f64, f32)]) {
    let mut mono = Vec::new();
    for &(secs, amp) in segs {
        let n = (SAMPLE_RATE as f64 * secs).round() as usize;
        for i in 0..n {
            let s = if amp > 0.0 {
                amp * (2.0 * std::f32::consts::PI * 700.0 * i as f32 / SAMPLE_RATE as f32).sin()
            } else {
                0.0
            };
            mono.push(s);
        }
    }
    write_wav(
        d.0.join(name),
        &AudioBuffer::from_mono(&mono),
        WavFormat::Float32,
    )
    .unwrap();
}

#[test]
fn gpu_actor_alpha_ban_trong_suot_tren_nen_trang_den_va_bao_hoa() {
    if !has_gpu_for_tests() {
        return;
    }

    let backgrounds = [
        ("white", Rgba::new(255, 255, 255, 255)),
        ("black", Rgba::new(0, 0, 0, 255)),
        ("saturated", Rgba::new(0, 225, 255, 255)),
    ];

    for (tag, bg) in backgrounds {
        let d = TempDir::new(&format!("gpu_actor_alpha_{tag}"));
        save_bg(&d, "bg.png", 128, 96, bg);
        let hero_rig = write_hero_rig(&d, "hero");
        // Vàng thuần + viền vàng bán trong suốt trên nền trong suốt RGB=(0,0,0,0) để kiểm tra viền đen.
        let halo_rig = write_badge_rig(
            &d,
            "halo",
            Rgba::new(255, 255, 0, 255),
            Rgba::new(255, 255, 0, 120),
        );

        let spec = json!({
            "video": { "width": 128, "height": 96, "fps": 10 },
            "scenes": [{ "image": "bg.png", "duration": 1.2 }],
            "animation": {
                "version": 1,
                "seed": 7,
                "actors": [
                    {
                        "id": "small",
                        "rig": hero_rig,
                        "z": 0,
                        "facing": "right",
                        "scale": 0.5,
                        "opacity": 0.65,
                        "start": 0.0,
                        "end": 1.2,
                        "path": [[0.0, 22.0, 52.0]]
                    },
                    {
                        "id": "big",
                        "rig": hero_rig,
                        "z": 1,
                        "facing": "left",
                        "scale": 2.0,
                        "opacity": 0.55,
                        "start": 0.0,
                        "end": 1.2,
                        "path": [[0.0, 82.0, 88.0]]
                    },
                    {
                        "id": "halo",
                        "rig": halo_rig,
                        "z": 2,
                        "scale": 1.5,
                        "opacity": 0.6,
                        "start": 0.0,
                        "end": 1.2,
                        "path": [[0.0, 24.0, 74.0]]
                    }
                ]
            }
        });
        let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
        let mut cpu = open_source(&tl, &d.0, &CPU_OPTS).unwrap();
        let mut gpu = open_source(&tl, &d.0, &GPU_OPTS).unwrap();
        assert_eq!(gpu.backend_name(), "gpu");

        for i in [0u64, 5, 10] {
            let t = tl.video.fps.frame_time(i);
            let fc = cpu.render_at(t, i).unwrap();
            let fg = gpu.render_at(t, i).unwrap();
            assert_frames_close(&fc, &fg, 6, 38.0, &format!("alpha bg={tag} frame={i}"));

            // Trên nền trắng, vùng quanh huy hiệu vàng không được xuất hiện viền tối do nhân alpha sai.
            if tag == "white" {
                let mut min_g = 255u8;
                for y in 54..94u32 {
                    for x in 4..44u32 {
                        min_g = min_g.min(fg.pixel(x, y).unwrap().g);
                    }
                }
                assert!(
                    min_g >= 245,
                    "nền trắng frame={i}: phát hiện viền tối quanh ảnh vàng bán trong suốt (min_g={min_g})"
                );
            }
        }
        assert_gpu_stayed_on_gpu(&mut gpu, &format!("alpha bg={tag}"));
    }
}

#[test]
fn gpu_actor_bien_am_lat_hai_scale_opacity_clip_fade_va_z() {
    if !has_gpu_for_tests() {
        return;
    }

    let d = TempDir::new("gpu_actor_geom");
    save_bg(&d, "bg1.png", 128, 96, Rgba::new(25, 50, 90, 255));
    save_bg(&d, "bg2.png", 128, 96, Rgba::new(170, 55, 45, 255));
    let hero_rig = write_hero_rig(&d, "hero");
    let back_rig = write_badge_rig(
        &d,
        "back",
        Rgba::new(30, 200, 160, 255),
        Rgba::new(30, 200, 160, 128),
    );
    let front_rig = write_badge_rig(
        &d,
        "front",
        Rgba::new(220, 40, 210, 255),
        Rgba::new(220, 40, 210, 128),
    );

    // Phủ cùng lúc:
    // - clip fade_in/fade_out và chuyển cảnh fade giữa 2 cảnh nhỏ;
    // - biên âm (trái/trên cắt góc và ngoài khung hoàn toàn);
    // - lật trái/phải và `auto` đổi chiều giữa đường;
    // - 2 mức scale (0.5 và 2.0);
    // - opacity + fade_in/fade_out của nhân vật;
    // - thứ tự z (khai báo ngược thứ tự z: 5, -2, 0).
    let spec = json!({
        "video": { "width": 128, "height": 96, "fps": 10 },
        "scenes": [
            {
                "image": "bg1.png",
                "duration": 1.3,
                "effects": [{ "op": "fade_in", "duration": 0.4 }]
            },
            {
                "image": "bg2.png",
                "duration": 1.3,
                "transition_in": { "type": "fade", "duration": 0.4 },
                "effects": [{ "op": "fade_out", "duration": 0.4 }]
            }
        ],
        "animation": {
            "version": 1,
            "seed": 19,
            "actors": [
                {
                    "id": "front_z5",
                    "rig": front_rig,
                    "z": 5,
                    "opacity": 0.75,
                    "fade_in": 0.3,
                    "fade_out": 0.3,
                    "start": 0.2,
                    "end": 2.0,
                    "path": [[0.2, 66.0, 50.0]]
                },
                {
                    "id": "back_z_neg",
                    "rig": back_rig,
                    "z": -2,
                    "scale": 1.5,
                    "opacity": 0.9,
                    "start": 0.0,
                    "end": 2.2,
                    "path": [[0.0, 60.0, 48.0]]
                },
                {
                    "id": "walker_auto_z0",
                    "rig": hero_rig,
                    "z": 0,
                    "facing": "auto",
                    "scale": 1.0,
                    "opacity": 0.85,
                    "fade_in": 0.4,
                    "fade_out": 0.4,
                    "start": 0.0,
                    "end": 2.2,
                    "path": [[0.0, 24.0, 70.0], [1.0, 88.0, 70.0], [1.2, 88.0, 70.0], [2.2, 34.0, 70.0]],
                    "actions": [
                        { "name": "walk", "start": 0.0, "end": 1.0 },
                        { "name": "idle", "start": 1.0, "end": 1.2 },
                        { "name": "walk", "start": 1.2, "end": 2.2 }
                    ],
                    "blink": { "mode": "manual", "at": [0.8] }
                },
                {
                    "id": "neg_corner_clip",
                    "rig": hero_rig,
                    "z": 1,
                    "facing": "left",
                    "scale": 2.0,
                    "opacity": 0.7,
                    "start": 0.0,
                    "end": 2.2,
                    "path": [[0.0, 4.0, 18.0], [2.2, 126.0, 106.0]]
                },
                {
                    "id": "fully_offscreen_neg",
                    "rig": hero_rig,
                    "z": 2,
                    "scale": 0.5,
                    "start": 0.0,
                    "end": 2.2,
                    "path": [[0.0, -90.0, -70.0]]
                }
            ]
        }
    });

    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    let mut cpu = open_source(&tl, &d.0, &CPU_OPTS).unwrap();
    let mut gpu = open_source(&tl, &d.0, &GPU_OPTS).unwrap();
    assert_eq!(gpu.backend_name(), "gpu");

    // Kiểm tra mọi khung xuôi, gồm biên âm ở t=0, fade-in, chuyển cảnh, đổi hướng auto và fade-out.
    for i in 0..22u64 {
        let t = tl.video.fps.frame_time(i);
        let fc = cpu.render_at(t, i).unwrap();
        let fg = gpu.render_at(t, i).unwrap();
        assert_frames_close(&fc, &fg, 6, 38.0, &format!("geom frame={i}"));
    }

    // Kiểm tra thứ tự z tại vùng chồng giữa `front_z5` (hồng, z=5) và `back_z_neg` (ngọc, z=-2) lúc t=1.0s.
    let f_mid = gpu.render_at(tl.video.fps.frame_time(10), 10).unwrap();
    let overlap = f_mid.pixel(66, 50).unwrap();
    assert!(
        overlap.r > 130 && overlap.b > 130,
        "z=5 màu hồng phải đè lên z=-2 màu ngọc tại vùng chồng, nhận {overlap:?}"
    );
    assert_gpu_stayed_on_gpu(&mut gpu, "geom");
}

#[test]
fn gpu_actor_mat_mieng_lip_sync_va_tua_nguoc() {
    if !has_gpu_for_tests() {
        return;
    }

    let d = TempDir::new("gpu_actor_lip");
    save_bg(&d, "bg.png", 128, 96, Rgba::new(20, 30, 45, 255));
    let hero_rig = write_hero_rig(&d, "hero");
    // 0.0..0.4 im (Closed) | 0.4..1.0 vừa (Half) | 1.0..1.3 im (Closed) | 1.3..2.0 lớn (Open) | 2.0..2.4 im (Closed)
    write_multilevel_wav(
        &d,
        "voice.wav",
        &[
            (0.4, 0.0),
            (0.6, 0.055),
            (0.3, 0.0),
            (0.7, 0.35),
            (0.4, 0.0),
        ],
    );

    let spec = json!({
        "video": { "width": 128, "height": 96, "fps": 10 },
        "scenes": [{ "image": "bg.png", "duration": 2.4 }],
        "audio": { "voice": "voice.wav" },
        "animation": {
            "version": 1,
            "seed": 17,
            "actors": [{
                "id": "speaker",
                "rig": hero_rig,
                "z": 0,
                "facing": "right",
                "scale": 1.0,
                "opacity": 1.0,
                "start": 0.0,
                "end": 2.4,
                "path": [[0.0, 48.0, 72.0]],
                "blink": { "mode": "manual", "at": [0.2] },
                "lip_sync": { "mode": "energy", "start": 0.0, "end": 2.4 }
            }]
        }
    });

    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    let mut cpu = open_source(&tl, &d.0, &CPU_OPTS).unwrap();
    let mut gpu = open_source(&tl, &d.0, &GPU_OPTS).unwrap();
    assert_eq!(gpu.backend_name(), "gpu");

    // 1. Dựng xuôi toàn bộ 24 khung, đối chiếu từng khung CPU vs GPU.
    let mut gpu_fwd = Vec::with_capacity(24);
    for i in 0..24u64 {
        let t = tl.video.fps.frame_time(i);
        let fc = cpu.render_at(t, i).unwrap();
        let fg = gpu.render_at(t, i).unwrap();
        assert_frames_close(&fc, &fg, 4, 42.0, &format!("lip fwd frame={i}"));
        gpu_fwd.push(fg);
    }

    // 2. Xác nhận mắt nhắm/mở và cả 3 khẩu hình Closed / Half / Open thực sự hiển thị trên GPU.
    // anchor=[12,38], path=[48,72] -> x0=36, y0=34; face=(50,50); mắt=(46..56,45..51), miệng=(46..56,54..60).
    let eye_shut = gpu_fwd[2].pixel(51, 48).unwrap(); // t=0.2s: chớp mắt
    let eye_open = gpu_fwd[7].pixel(51, 48).unwrap(); // t=0.7s: mắt mở (xanh dương)
    assert!(eye_shut.b < 70, "t=0.2s mắt phải nhắm, nhận {eye_shut:?}");
    assert!(
        eye_open.b > 190 && eye_open.r < 70,
        "t=0.7s mắt phải mở, nhận {eye_open:?}"
    );

    let m_closed = gpu_fwd[2].pixel(51, 57).unwrap(); // t=0.2s: Closed
    let m_half = gpu_fwd[7].pixel(51, 57).unwrap(); // t=0.7s: Half (lục lam bán trong suốt trên nền vàng)
    let m_closed2 = gpu_fwd[12].pixel(51, 57).unwrap(); // t=1.2s: Closed giữa hai đoạn
    let m_open = gpu_fwd[16].pixel(51, 57).unwrap(); // t=1.6s: Open (đỏ hồng)
    let m_end = gpu_fwd[22].pixel(51, 57).unwrap(); // t=2.2s: Closed sau câu nói
    assert!(
        m_closed.r < 110 && m_closed.g < 60,
        "t=0.2s miệng phải khép, nhận {m_closed:?}"
    );
    assert!(
        m_half.g > 190 && m_half.b > 140,
        "t=0.7s miệng phải hé (Half), nhận {m_half:?}"
    );
    assert!(
        m_closed2.r < 110 && m_closed2.g < 60,
        "t=1.2s miệng phải khép lại, nhận {m_closed2:?}"
    );
    assert!(
        m_open.r > 190 && m_open.g < 70 && m_open.b > 90,
        "t=1.6s miệng phải mở (Open), nhận {m_open:?}"
    );
    assert!(
        m_end.r < 110 && m_end.g < 60,
        "t=2.2s miệng phải khép cuối câu, nhận {m_end:?}"
    );

    // 3. Tua ngược và nhảy ngẫu nhiên trên cả CPU và GPU: phải khớp nhau và khớp bản dựng xuôi.
    let scrub_order = [23u64, 16, 12, 7, 2, 0, 16, 2, 22, 7];
    for i in scrub_order {
        let t = tl.video.fps.frame_time(i);
        let fc = cpu.render_at(t, i).unwrap();
        let fg = gpu.render_at(t, i).unwrap();
        assert_frames_close(&fc, &fg, 4, 42.0, &format!("lip scrub frame={i}"));
        assert_eq!(
            fg.data(),
            gpu_fwd[i as usize].data(),
            "GPU tua ngược tại khung {i} phải cho cùng kết quả như dựng xuôi"
        );
    }
    assert_gpu_stayed_on_gpu(&mut gpu, "lip open_source");

    // 4. Đối chiếu qua đường đầy đủ `render_video_with` (kèm luồng chuẩn bị giọng một lần).
    let (rep_cpu, sink_cpu) = render_with(&tl, &d.0, &CPU_OPTS).unwrap();
    let (rep_gpu, sink_gpu) = render_with(&tl, &d.0, &GPU_OPTS).unwrap();
    assert_eq!(rep_gpu.backend, "gpu");
    assert_eq!(rep_gpu.frames, rep_cpu.frames);
    let (a, b) = (sink_cpu.borrow(), sink_gpu.borrow());
    assert_eq!(a.frames.len(), b.frames.len());
    for (i, (fc, fg)) in a.frames.iter().zip(&b.frames).enumerate() {
        assert_frames_close(fc, fg, 4, 42.0, &format!("lip render_with frame={i}"));
    }
}

#[test]
fn gpu_actor_chinh_sach_resolve_gpu_cho_a3() {
    let d = TempDir::new("gpu_actor_backend");
    save_bg(&d, "bg.png", 64, 48, RED);
    let rig = write_badge_rig(&d, "badge", BLUE, Rgba::new(30, 30, 200, 120));

    let make_tl = |w: u32, h: u32, with_anim: bool| {
        let mut v = json!({
            "video": { "width": w, "height": h, "fps": 10 },
            "scenes": [{ "image": "bg.png", "duration": 1.0 }]
        });
        if with_anim {
            v["animation"] = json!({
                "version": 1,
                "actors": [{
                    "id": "a",
                    "rig": rig,
                    "start": 0.0,
                    "end": 1.0,
                    "path": [[0.0, 20.0, 20.0]]
                }]
            });
        }
        load(&v.to_string(), &d.0, &reg()).unwrap().0
    };

    let small_anim = make_tl(64, 48, true);
    let big_plain = make_tl(1080, 1920, false);
    let big_anim = make_tl(1080, 1920, true);

    // CPU luôn trả None; adapter không tồn tại luôn báo lỗi.
    assert!(resolve_gpu(&small_anim, &CPU_OPTS).unwrap().is_none());
    assert!(resolve_gpu(
        &small_anim,
        &RenderOptions {
            backend: Backend::Gpu,
            gpu: Some(99)
        }
    )
    .is_err());

    // Khung nhỏ dưới ngưỡng 1 MP: `auto` vẫn chọn CPU.
    assert!(resolve_gpu(&small_anim, &RenderOptions::default())
        .unwrap()
        .is_none());

    // Khung >= 1 MP: `auto` trên timeline có nhân vật phải thống nhất với timeline thường ở A3.
    let plain_auto = resolve_gpu(&big_plain, &RenderOptions::default())
        .unwrap()
        .is_some();
    let anim_auto = resolve_gpu(&big_anim, &RenderOptions::default())
        .unwrap()
        .is_some();
    assert_eq!(
        anim_auto, plain_auto,
        "A3: auto trên timeline lớn có nhân vật phải dùng cùng chính sách GPU như timeline thường"
    );

    if !has_gpu_for_tests() {
        return;
    }
    assert!(
        resolve_gpu(&small_anim, &GPU_OPTS).unwrap().is_some(),
        "A3: --backend gpu phải mở được GPU cho timeline có nhân vật"
    );
}
