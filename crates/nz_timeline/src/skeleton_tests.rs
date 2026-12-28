use super::*;
use serde_json::json;

const CPU_OPTS: RenderOptions = RenderOptions {
    backend: Backend::Cpu,
    gpu: None,
};
const GPU_OPTS: RenderOptions = RenderOptions {
    backend: Backend::Gpu,
    gpu: None,
};

const BG_DARK: Rgba = Rgba {
    r: 20,
    g: 20,
    b: 30,
    a: 255,
};
const ARM_RED: Rgba = Rgba {
    r: 230,
    g: 40,
    b: 40,
    a: 255,
};
const FOREARM_GREEN: Rgba = Rgba {
    r: 30,
    g: 220,
    b: 40,
    a: 255,
};

/// Kiểm tra GPU trên timeline nền thuần để chỉ bỏ qua nhánh GPU khi máy không mở được GPU;
/// mọi lỗi triển khai xương A6 trên GPU đều phải làm fail test.
fn has_gpu_for_a6() -> bool {
    let plain = parse(
        r#"{"video":{"width":64,"height":48,"fps":10},"scenes":[{"image":"bg.png","duration":1}]}"#,
        &reg(),
    )
    .unwrap()
    .0;
    match resolve_gpu(&plain, &GPU_OPTS) {
        Ok(Some(_)) => true,
        Ok(None) => {
            eprintln!("[bỏ qua nhánh GPU A6] không có thiết bị GPU khả dụng");
            false
        }
        Err(e) => {
            eprintln!("[bỏ qua nhánh GPU A6] không mở được GPU: {e}");
            false
        }
    }
}

fn save_png(path: PathBuf, f: &Frame) {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).unwrap();
    }
    nz_image::save_png(f, path).unwrap();
}

fn write_json(path: PathBuf, v: &serde_json::Value) {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).unwrap();
    }
    std::fs::write(path, v.to_string()).unwrap();
}

/// Tạo bộ ảnh và rig xương 2 khớp (`arm` -> `forearm`) có nền pose trong suốt.
/// Cố ý khai báo xương con `forearm` TRƯỚC xương cha `arm` để kiểm tra thứ tự topo.
fn write_arm_rig(
    d: &TempDir,
    dir_name: &str,
    arm_limits: [i32; 2],
    forearm_limits: [i32; 2],
    with_helper_bone: bool,
    library_json: &serde_json::Value,
) -> String {
    let dir = d.0.join(dir_name);
    std::fs::create_dir_all(&dir).unwrap();

    save_png(dir.join("base.png"), &Frame::new(128, 128).unwrap());
    save_png(dir.join("empty.png"), &Frame::new(2, 2).unwrap());
    save_png(
        dir.join("arm.png"),
        &Frame::filled(24, 10, ARM_RED).unwrap(),
    );
    save_png(
        dir.join("forearm.png"),
        &Frame::filled(24, 10, FOREARM_GREEN).unwrap(),
    );
    write_json(dir.join("moves.json"), library_json);

    let mut bones = vec![
        json!({
            "id": "forearm",
            "parent": "arm",
            "at": [18, 0],
            "pivot": [5, 5],
            "image": "forearm.png",
            "limits": forearm_limits,
            "z": 2
        }),
        json!({
            "id": "arm",
            "parent": null,
            "at": [40, 40],
            "pivot": [5, 5],
            "image": "arm.png",
            "limits": arm_limits,
            "z": 1
        }),
    ];
    if with_helper_bone {
        // Xương phụ không khai báo `image` (tùy chọn).
        bones.push(json!({
            "id": "tip_socket",
            "parent": "forearm",
            "at": [18, 0],
            "pivot": [0, 0],
            "limits": [-10, 10],
            "z": 3
        }));
    }

    let rig = json!({
        "version": 1,
        "size": [128, 128],
        "anchor": [0, 0],
        "poses": { "rest": { "image": "base.png", "face": [64, 32] } },
        "actions": { "idle": { "poses": ["rest"] } },
        "eyes": { "offset": [0, 0], "open": "empty.png", "closed": "empty.png" },
        "mouth": { "offset": [0, 0], "closed": "empty.png" },
        "skeleton": {
            "library": "moves.json",
            "bones": bones
        }
    });
    write_json(dir.join("rig.json"), &rig);
    format!("{dir_name}/rig.json")
}

fn render_cpu_and_gpu(
    tl: &Timeline,
    base: &Path,
    indices: &[u64],
    max_tol: u8,
    min_psnr: f64,
    tag: &str,
) -> Vec<Frame> {
    let mut cpu = open_source(tl, base, &CPU_OPTS).unwrap();
    let mut cpu_frames = Vec::with_capacity(indices.len());
    for &i in indices {
        cpu_frames.push(cpu.render_at(tl.video.fps.frame_time(i), i).unwrap());
    }

    if has_gpu_for_a6() {
        let mut gpu = open_source(tl, base, &GPU_OPTS).unwrap();
        assert_eq!(gpu.backend_name(), "gpu", "{tag}: phải chạy GPU");
        for (pos, &i) in indices.iter().enumerate() {
            let fg = gpu.render_at(tl.video.fps.frame_time(i), i).unwrap();
            let diff = nz_core::compare(&cpu_frames[pos], &fg).unwrap();
            assert!(
                diff.within(max_tol) && diff.psnr_db >= min_psnr,
                "{tag} frame={i}: CPU và GPU lệch quá dung sai: {diff:?}"
            );
        }
        assert_eq!(
            gpu.backend_name(),
            "gpu",
            "{tag}: GPU không được lùi về CPU"
        );
        let warns = gpu.drain_runtime_warnings();
        assert!(warns.is_empty(), "{tag}: cảnh báo runtime GPU: {warns:?}");
    }

    cpu_frames
}

fn assert_px(f: &Frame, x: u32, y: u32, want: Rgba, label: &str) {
    let got = f.pixel(x, y).unwrap();
    assert!(
        got.r.abs_diff(want.r) <= 12
            && got.g.abs_diff(want.g) <= 12
            && got.b.abs_diff(want.b) <= 12,
        "{label} tại ({x},{y}): kỳ vọng {want:?}, nhận {got:?}"
    );
}

fn assert_rejected(spec: &serde_json::Value, base: &Path, label: &str) {
    match load(&spec.to_string(), base, &reg()) {
        Err(_) => {}
        Ok((tl, _)) => {
            assert!(
                dry_run(&tl, base, &reg()).is_err(),
                "trường hợp `{label}` phải bị từ chối nhưng lại vượt qua cả load và dry_run"
            );
        }
    }
}

#[test]
fn skeleton_child_before_parent_shoulder_elbow_midpoint_and_scrub() {
    let d = TempDir::new("skel_hierarchy");
    save_png(
        d.0.join("bg.png"),
        &Frame::filled(128, 128, BG_DARK).unwrap(),
    );

    // `wave` chỉ khai báo trong thư viện `moves.json`, không khai báo trong `rig.actions`.
    let library = json!({
        "version": 1,
        "actions": {
            "wave": {
                "duration": 1.0,
                "repeat": false,
                "tracks": {
                    "arm": [[0.0, 0.0, 0.0, 0.0], [1.0, 90.0, 0.0, 0.0]],
                    "forearm": [[0.0, 0.0, 0.0, 0.0], [1.0, 90.0, 0.0, 0.0]]
                }
            }
        }
    });
    let rig = write_arm_rig(&d, "hero", [-90, 90], [-90, 90], false, &library);

    let spec = json!({
        "video": { "width": 128, "height": 128, "fps": 10 },
        "scenes": [{ "image": "bg.png", "duration": 1.4 }],
        "animation": {
            "version": 1,
            "actors": [{
                "id": "a",
                "rig": rig,
                "start": 0.0,
                "end": 1.4,
                "path": [[0.0, 0.0, 0.0]],
                "actions": [{ "name": "wave", "start": 0.0, "end": 1.2 }]
            }]
        }
    });

    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    // Xuôi: 0 (0.0s), 5 (0.5s mốc giữa), 10 (1.0s cuối), 11 (1.1s giữ cuối repeat=false), 13 (1.3s về idle);
    // sau đó tua ngược để kiểm tra không phụ thuộc thứ tự phát.
    let indices = [0u64, 5, 10, 11, 13, 11, 10, 5, 0];
    let frames = render_cpu_and_gpu(&tl, &d.0, &indices, 8, 36.0, "skel_hierarchy");

    // t = 0.0s: arm=0°, forearm=0° -> arm nằm ngang (49,40), khuỷu tại (58,40), đầu cẳng tay (71,40).
    assert_px(&frames[0], 49, 40, ARM_RED, "t=0.0 vai");
    assert_px(&frames[0], 58, 40, FOREARM_GREEN, "t=0.0 khuỷu z=2 đè z=1");
    assert_px(&frames[0], 71, 40, FOREARM_GREEN, "t=0.0 đầu cẳng tay");
    assert_px(&frames[0], 40, 49, BG_DARK, "t=0.0 chưa quay xuống");

    // t = 0.5s (mốc giữa): arm=45°, forearm=45° -> góc tổng cẳng tay = 90° (chĩa thẳng xuống từ khuỷu ~(53,53)).
    assert_px(&frames[1], 46, 46, ARM_RED, "t=0.5 vai nghiêng 45°");
    assert_px(
        &frames[1],
        53,
        66,
        FOREARM_GREEN,
        "t=0.5 cẳng tay tổng 90° chĩa xuống",
    );
    assert_px(&frames[1], 71, 40, BG_DARK, "t=0.5 vị trí cũ trống");

    // t = 1.0s: arm=90° (chĩa xuống), khuỷu quay tới (40,58), cẳng tay tổng 180° (chĩa trái tới x~27).
    assert_px(&frames[2], 40, 49, ARM_RED, "t=1.0 vai quay 90° xuống");
    assert_px(
        &frames[2],
        40,
        58,
        FOREARM_GREEN,
        "t=1.0 khớp khuỷu gắn liền",
    );
    assert_px(
        &frames[2],
        27,
        58,
        FOREARM_GREEN,
        "t=1.0 cẳng tay tổng 180° sang trái",
    );
    assert_px(
        &frames[2],
        49,
        40,
        BG_DARK,
        "t=1.0 vị trí ban đầu của vai trống",
    );

    // t = 1.1s: repeat=false quá duration 1.0s phải giữ tư thế cuối.
    assert_eq!(
        frames[3].data(),
        frames[2].data(),
        "t=1.1 repeat=false phải giữ khung cuối"
    );

    // t = 1.3s: hết action.end=1.2s -> trở về tư thế idle ban đầu.
    assert_px(&frames[4], 49, 40, ARM_RED, "t=1.3 về idle vai");
    assert_px(&frames[4], 71, 40, FOREARM_GREEN, "t=1.3 về idle cẳng tay");

    // Tua ngược khớp tuyệt đối từng khung dựng xuôi.
    assert_eq!(frames[5].data(), frames[3].data(), "tua ngược t=1.1");
    assert_eq!(frames[6].data(), frames[2].data(), "tua ngược t=1.0");
    assert_eq!(frames[7].data(), frames[1].data(), "tua ngược t=0.5");
    assert_eq!(frames[8].data(), frames[0].data(), "tua ngược t=0.0");
}

#[test]
fn skeleton_angle_limits_translation_and_repeat() {
    let d = TempDir::new("skel_limits");
    save_png(
        d.0.join("bg.png"),
        &Frame::filled(128, 128, BG_DARK).unwrap(),
    );

    // arm limits [-90, 90], forearm limits [-45, 45]; kèm xương phụ không có `image`.
    let library = json!({
        "version": 1,
        "actions": {
            "clamp_pos": {
                "duration": 0.5,
                "repeat": false,
                "tracks": {
                    "arm": [[0.0, 160.0, 0.0, 0.0], [0.5, 160.0, 0.0, 0.0]],
                    "forearm": [[0.0, 120.0, 0.0, 0.0], [0.5, 120.0, 0.0, 0.0]]
                }
            },
            "clamp_neg": {
                "duration": 0.5,
                "repeat": false,
                "tracks": {
                    "arm": [[0.0, -160.0, 20.0, 10.0], [0.5, -160.0, 20.0, 10.0]],
                    "forearm": [[0.0, -120.0, 0.0, 0.0], [0.5, -120.0, 0.0, 0.0]]
                }
            },
            "loop_wave": {
                "duration": 0.4,
                "repeat": true,
                "tracks": {
                    "arm": [[0.0, 0.0, 0.0, 0.0], [0.2, 90.0, 0.0, 0.0], [0.4, 0.0, 0.0, 0.0]]
                }
            }
        }
    });
    let rig = write_arm_rig(&d, "hero", [-90, 90], [-45, 45], true, &library);

    let spec = json!({
        "video": { "width": 128, "height": 128, "fps": 10 },
        "scenes": [{ "image": "bg.png", "duration": 2.0 }],
        "animation": {
            "version": 1,
            "actors": [{
                "id": "a",
                "rig": rig,
                "start": 0.0,
                "end": 2.0,
                "path": [[0.0, 0.0, 0.0]],
                "actions": [
                    { "name": "clamp_pos", "start": 0.0, "end": 0.5 },
                    { "name": "clamp_neg", "start": 0.5, "end": 1.0 },
                    { "name": "loop_wave", "start": 1.0, "end": 2.0 }
                ]
            }]
        }
    });

    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    let frames = render_cpu_and_gpu(&tl, &d.0, &[2, 7, 12, 14, 16], 8, 36.0, "skel_limits");

    // t = 0.2s: arm kẹp tại +90° (xuống), forearm kẹp tại +45° -> tổng +135° (xuống-trái từ khuỷu (40,58)).
    assert_px(&frames[0], 40, 49, ARM_RED, "clamp_pos arm kẹp +90°");
    assert_px(
        &frames[0],
        29,
        44,
        BG_DARK,
        "clamp_pos không được vượt sang 160°",
    );
    assert_px(
        &frames[0],
        32,
        66,
        FOREARM_GREEN,
        "clamp_pos forearm kẹp +45° (tổng 135°)",
    );
    assert_px(
        &frames[0],
        30,
        52,
        BG_DARK,
        "clamp_pos forearm không được vượt sang 210°",
    );

    // t = 0.7s: arm dịch (dx=20, dy=10) tới (60,50) và kẹp tại -90° (lên), forearm kẹp -45° -> tổng -135° (lên-trái).
    assert_px(&frames[1], 60, 41, ARM_RED, "clamp_neg arm dịch + kẹp -90°");
    assert_px(&frames[1], 40, 31, BG_DARK, "clamp_neg đã dịch khỏi x=40");
    assert_px(
        &frames[1],
        52,
        24,
        FOREARM_GREEN,
        "clamp_neg forearm kẹp -45° (tổng -135°)",
    );
    assert_px(
        &frames[1],
        50,
        38,
        BG_DARK,
        "clamp_neg forearm không vượt sang -210°",
    );

    // t = 1.2s và 1.6s: repeat=true chu kỳ 0.4s -> cùng đỉnh 90°; t = 1.4s về 0°.
    assert_px(
        &frames[2],
        40,
        49,
        ARM_RED,
        "loop_wave t=1.2 chu kỳ 1 đỉnh 90°",
    );
    assert_px(
        &frames[3],
        49,
        40,
        ARM_RED,
        "loop_wave t=1.4 chu kỳ mới về 0°",
    );
    assert_eq!(
        frames[4].data(),
        frames[2].data(),
        "loop_wave t=1.6 lặp đúng khung t=1.2"
    );
}

#[test]
fn skeleton_rotated_alpha_border_cpu_and_gpu() {
    let backgrounds = [
        ("white", Rgba::new(255, 255, 255, 255)),
        ("black", Rgba::new(0, 0, 0, 255)),
    ];

    for (tag, bg) in backgrounds {
        let d = TempDir::new(&format!("skel_alpha_{tag}"));
        save_png(d.0.join("bg.png"), &Frame::filled(96, 96, bg).unwrap());
        let dir = d.0.join("part");
        std::fs::create_dir_all(&dir).unwrap();
        save_png(dir.join("base.png"), &Frame::new(96, 96).unwrap());
        save_png(dir.join("empty.png"), &Frame::new(2, 2).unwrap());

        // Thanh vàng 32x16 có viền trong suốt 3px mang RGB=(0,0,0,0) và viền bán trong suốt 2px alpha=128
        // để bắt lỗi quên nhân alpha trước khi xoay (gây viền đen trên nền trắng).
        let mut bar = Frame::filled(32, 16, Rgba::new(0, 0, 0, 0)).unwrap();
        for y in 3..13u32 {
            for x in 3..29u32 {
                let rim = x < 5 || x >= 27 || y < 5 || y >= 11;
                bar.set_pixel(x, y, Rgba::new(255, 255, 0, if rim { 128 } else { 255 }));
            }
        }
        save_png(dir.join("bar.png"), &bar);

        write_json(
            dir.join("moves.json"),
            &json!({
                "version": 1,
                "actions": {
                    "tilt": {
                        "duration": 1.0,
                        "repeat": false,
                        "tracks": { "bar": [[0.0, 0.0, 0.0, 0.0], [1.0, 70.0, 0.0, 0.0]] }
                    }
                }
            }),
        );
        write_json(
            dir.join("rig.json"),
            &json!({
                "version": 1,
                "size": [96, 96],
                "anchor": [0, 0],
                "poses": { "rest": { "image": "base.png", "face": [48, 48] } },
                "actions": { "idle": { "poses": ["rest"] } },
                "eyes": { "offset": [0, 0], "open": "empty.png", "closed": "empty.png" },
                "mouth": { "offset": [0, 0], "closed": "empty.png" },
                "skeleton": {
                    "library": "moves.json",
                    "bones": [{
                        "id": "bar",
                        "parent": null,
                        "at": [36, 36],
                        "pivot": [8, 8],
                        "image": "bar.png",
                        "limits": [-90, 90],
                        "z": 1
                    }]
                }
            }),
        );

        let spec = json!({
            "video": { "width": 96, "height": 96, "fps": 10 },
            "scenes": [{ "image": "bg.png", "duration": 1.0 }],
            "animation": {
                "version": 1,
                "actors": [{
                    "id": "a",
                    "rig": "part/rig.json",
                    "opacity": 0.7,
                    "start": 0.0,
                    "end": 1.0,
                    "path": [[0.0, 0.0, 0.0]],
                    "actions": [{ "name": "tilt", "start": 0.0, "end": 1.0 }]
                }]
            }
        });
        let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
        // Frame 5 = góc 35°, Frame 8 = góc 56° (cạnh chéo xoay kiểm tra nội suy alpha).
        let frames = render_cpu_and_gpu(&tl, &d.0, &[5, 8], 8, 36.0, &format!("skel_alpha_{tag}"));

        // Tâm lõi thanh vàng sau xoay 35° (43,41) và 56° (40,43) phải thực sự có màu vàng.
        for (f, (cx, cy)) in [(&frames[0], (43u32, 41u32)), (&frames[1], (40, 43))] {
            let c = f.pixel(cx, cy).unwrap();
            if tag == "white" {
                assert!(
                    c.b < 110 && c.r >= 245 && c.g >= 245,
                    "nền trắng phải thấy thanh vàng tại ({cx},{cy}): {c:?}"
                );
                // Không được có bất kỳ điểm nào tối hơn nền trắng & vàng trên kênh R/G -> không viền đen.
                let min_g = (0..f.height())
                    .flat_map(|y| (0..f.width()).map(move |x| f.pixel(x, y).unwrap().g))
                    .min()
                    .unwrap();
                assert!(
                    min_g >= 240,
                    "phát hiện viền tối khi xoay ảnh bán trong suốt (min_g={min_g})"
                );
            } else {
                assert!(
                    c.r > 150 && c.g > 150 && c.b < 20,
                    "nền đen phải thấy thanh vàng mờ tại ({cx},{cy}): {c:?}"
                );
            }
        }
    }
}

#[test]
fn skeleton_validation_rejects_cycles_missing_parent_bad_keys_and_files() {
    let d = TempDir::new("skel_validate");
    save_png(d.0.join("bg.png"), &Frame::filled(64, 64, BG_DARK).unwrap());

    let valid_lib = json!({
        "version": 1,
        "actions": {
            "wave": {
                "duration": 1.0,
                "repeat": false,
                "tracks": { "arm": [[0.0, 0.0, 0.0, 0.0], [1.0, 45.0, 0.0, 0.0]] }
            }
        }
    });
    let base_rig = write_arm_rig(&d, "ok", [-90, 90], [-90, 90], false, &valid_lib);
    let make_spec = |rig_path: &str, action: &str| {
        json!({
            "video": { "width": 64, "height": 64, "fps": 10 },
            "scenes": [{ "image": "bg.png", "duration": 1.0 }],
            "animation": {
                "version": 1,
                "actors": [{
                    "id": "a",
                    "rig": rig_path,
                    "start": 0.0,
                    "end": 1.0,
                    "path": [[0.0, 0.0, 0.0]],
                    "actions": [{ "name": action, "start": 0.0, "end": 1.0 }]
                }]
            }
        })
    };

    // Mẫu hợp lệ vượt qua cả load và dry_run.
    let ok_spec = make_spec(&base_rig, "wave");
    let (ok_tl, _) = load(&ok_spec.to_string(), &d.0, &reg()).unwrap();
    dry_run(&ok_tl, &d.0, &reg()).unwrap();

    // 1. Tên hành động không có trong cả rig.actions lẫn library.actions.
    assert_rejected(
        &make_spec(&base_rig, "khong_co"),
        &d.0,
        "action không tồn tại",
    );

    // 2. Các lỗi trong rig.json (chu trình tự trỏ, chu trình 2 xương, thiếu cha, limits ngược, thiếu file).
    let rig_cases: Vec<(&str, Box<dyn Fn(&mut serde_json::Value)>)> = vec![
        (
            "tự tạo chu trình",
            Box::new(|r| {
                r["skeleton"]["bones"][1]["parent"] = json!("arm");
            }),
        ),
        (
            "chu trình 2 xương arm <-> forearm",
            Box::new(|r| {
                r["skeleton"]["bones"][1]["parent"] = json!("forearm");
            }),
        ),
        (
            "parent không tồn tại",
            Box::new(|r| {
                r["skeleton"]["bones"][0]["parent"] = json!("missing_parent");
            }),
        ),
        (
            "limits ngược min > max",
            Box::new(|r| {
                r["skeleton"]["bones"][1]["limits"] = json!([90, -90]);
            }),
        ),
        (
            "thiếu tệp thư viện moves.json",
            Box::new(|r| {
                r["skeleton"]["library"] = json!("missing_moves.json");
            }),
        ),
        (
            "thiếu tệp ảnh PNG của xương",
            Box::new(|r| {
                r["skeleton"]["bones"][1]["image"] = json!("missing_arm.png");
            }),
        ),
    ];
    for (idx, (label, mutate)) in rig_cases.into_iter().enumerate() {
        let sub = format!("bad_rig_{idx}");
        let rig_rel = write_arm_rig(&d, &sub, [-90, 90], [-90, 90], false, &valid_lib);
        let rig_path = d.0.join(&rig_rel);
        let mut rig_v: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&rig_path).unwrap()).unwrap();
        mutate(&mut rig_v);
        write_json(rig_path, &rig_v);
        assert_rejected(&make_spec(&rig_rel, "wave"), &d.0, label);
    }

    // 3. Các lỗi mốc trong thư viện moves.json.
    let lib_cases = [
        (
            "sai version thư viện",
            json!({ "version": 2, "actions": valid_lib["actions"] }),
        ),
        (
            "duration <= 0",
            json!({ "version": 1, "actions": { "wave": { "duration": 0.0, "repeat": false, "tracks": { "arm": [[0.0, 0.0, 0.0, 0.0]] } } } }),
        ),
        (
            "mốc trùng thời gian",
            json!({ "version": 1, "actions": { "wave": { "duration": 1.0, "repeat": false, "tracks": { "arm": [[0.5, 0.0, 0.0, 0.0], [0.5, 45.0, 0.0, 0.0]] } } } }),
        ),
        (
            "mốc giảm thời gian",
            json!({ "version": 1, "actions": { "wave": { "duration": 1.0, "repeat": false, "tracks": { "arm": [[0.6, 0.0, 0.0, 0.0], [0.2, 45.0, 0.0, 0.0]] } } } }),
        ),
        (
            "mốc thời gian âm",
            json!({ "version": 1, "actions": { "wave": { "duration": 1.0, "repeat": false, "tracks": { "arm": [[-0.1, 0.0, 0.0, 0.0], [0.5, 45.0, 0.0, 0.0]] } } } }),
        ),
        (
            "mốc vượt duration",
            json!({ "version": 1, "actions": { "wave": { "duration": 1.0, "repeat": false, "tracks": { "arm": [[0.0, 0.0, 0.0, 0.0], [1.5, 45.0, 0.0, 0.0]] } } } }),
        ),
    ];
    for (idx, (label, bad_lib)) in lib_cases.into_iter().enumerate() {
        let sub = format!("bad_lib_{idx}");
        let rig_rel = write_arm_rig(&d, &sub, [-90, 90], [-90, 90], false, &bad_lib);
        assert_rejected(&make_spec(&rig_rel, "wave"), &d.0, label);
    }
}

#[test]
fn skeleton_face_pivots_with_head_during_dialogue() {
    let d = TempDir::new("face_turn");
    d.png("bg.png", BG_DARK);
    d.wav("voice.wav", 1.);
    let rig = write_arm_rig(
        &d,
        "turn",
        [-90, 90],
        [-90, 90],
        false,
        &json!({
            "version":1,"actions":{"turn":{"duration":1,
            "tracks":{"head":[[0,0,0,0],[0.5,90,2,0]]}}}
        }),
    );
    let p = d.0.join(&rig);
    let mut r: Value = serde_json::from_slice(&std::fs::read(&p).unwrap()).unwrap();
    r["skeleton"]["bones"] = json!([{"id":"head","at":[64,64]}]);
    r["skeleton"]["face_bone"] = json!("head");
    r["eyes"] = json!({"offset":[-4,-4],"open":"arm.png","closed":"arm.png"});
    r["mouth"] =
        json!({"offset":[-4,12],"closed":"empty.png","half":"forearm.png","open":"forearm.png"});
    write_json(p, &r);
    let scene = json!({"video":{"width":128,"height":128,"fps":10},
       "scenes":[{"image":"bg.png","duration":1}],
       "audio":{"voice":"voice.wav"},
       "animation":{"version":1,"actors":[{"id":"a","rig":rig,"start":0,"end":1,"path":[[0,0,0]],
          "actions":[{"name":"turn","start":0,"end":1}],
          "lip_sync":{"start":0,"end":1,"mode":"energy"}}]}});
    let (tl, _) = load(&scene.to_string(), &d.0, &reg()).unwrap();
    let frames = render_cpu_and_gpu(&tl, &d.0, &[5, 0, 5], 2, 42., "face");
    assert_px(&frames[0], 98, 64, ARM_RED, "eyes pivot");
    assert_px(&frames[0], 82, 64, FOREARM_GREEN, "mouth pivot");
    assert_px(&frames[1], 64, 32, ARM_RED, "eyes rest");
    assert_eq!(frames[0].data(), frames[2].data());
}

#[test]
fn skeleton_contacts_pin_mirrored_scaled_feet_and_release_on_seek() {
    let d = TempDir::new("pin_rewind");
    d.png("bg.png", BG_DARK);
    let lib = json!({"version":1,"actions":{"hold":{"duration":1,"repeat":true,
        "tracks":{"foot":[[0,0,0,0],[1,0,20,10]]},
        "contacts":[{"bone":"foot","point":[0,0],"start":0.2,"end":0.7,"release":0.1}]}}});
    let rig = write_arm_rig(&d, "leg", [-90, 90], [-90, 90], false, &lib);
    let p = d.0.join(&rig);
    let mut r: Value = serde_json::from_slice(&std::fs::read(&p).unwrap()).unwrap();
    r["skeleton"]["bones"] = json!([{"id":"foot","image":"arm.png","at":[40,60],"pivot":[10,5]}]);
    write_json(p, &r);
    let scene = json!({"video":{"width":240,"height":160,"fps":10},
       "scenes":[{"image":"bg.png","duration":2}],
       "animation":{"version":1,"actors":[{"id":"a","rig":rig,"start":0,"end":2,
          "path":[[0,100,0],[2,220,0]],"facing":"left","scale":1.5,
          "actions":[{"name":"hold","start":0,"end":2}]}]}});
    let (tl, _) = load(&scene.to_string(), &d.0, &reg()).unwrap();
    let frames = render_cpu_and_gpu(&tl, &d.0, &[2, 6, 8, 12, 16, 3], 2, 42., "pin");
    for (i, x) in [46, 46, 64, 106, 106, 46].iter().enumerate() {
        let y = if i == 2 { 102 } else { 93 };
        assert_px(&frames[i], *x, y, ARM_RED, "locked");
    }
    // A half-pixel movement at 1.5x is snapped to the nearest output pixel.
    // Check the actual planted foot, including its antialiased edges.
    let centroid = |f: &Frame| {
        let (mut x, mut y, mut w) = (0., 0., 0.);
        for j in 0..f.height() {
            for i in 0..f.width() {
                let v = f.pixel(i, j).unwrap().r.saturating_sub(BG_DARK.r) as f64;
                w += v;
                x += i as f64 * v;
                y += j as f64 * v;
            }
        }
        (x / w, y / w)
    };
    for (u, v) in [(0, 1), (3, 4), (0, 5)] {
        let (x, y) = centroid(&frames[u]);
        let (a, b) = centroid(&frames[v]);
        let error = (a - x).hypot(b - y);
        eprintln!("locked foot at 1.5x: {u} -> {v} = {error:.4}px");
        assert!(error <= 0.75, "foot drift {error}px");
    }
    // The old position must be empty once the release has finished.
    assert_px(&frames[2], 30, 93, BG_DARK, "released");
    for broken in [
        json!([{"bone":"missing","point":[0,0],"start":0,"end":0.6}]),
        json!([{"bone":"foot","point":[0,0],"start":0.4,"end":0.4}]),
        json!([{"bone":"foot","point":[0,0],"start":0.4,"end":0.9,"release":0.3}]),
        json!([{"bone":"foot","point":[0,0],"start":0,"end":0.5},{"bone":"foot","point":[0,0],"start":0.4,"end":0.8}]),
    ] {
        let mut bad = lib.clone();
        bad["actions"]["hold"]["contacts"] = broken;
        write_json(d.0.join("leg/moves.json"), &bad);
        assert!(load(&scene.to_string(), &d.0, &reg()).is_err());
    }
}

#[test]
fn skeleton_two_bone_ik_terrain_and_dual_foot_lock_render_deterministically() {
    let d = TempDir::new("ik_dual_foot");
    d.png("bg.png", BG_DARK);
    let lib = json!({
        "version": 1,
        "actions": {
            "reach_and_stand": {
                "duration": 1.0,
                "repeat": false,
                "tracks": {
                    "arm": [[0.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]],
                    "forearm": [[0.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]]
                },
                "ik_targets": [
                    {
                        "chain": "arm_ik",
                        "keys": [[0.0, 62.0, 52.0], [1.0, 68.0, 44.0]],
                        "weight": 1.0,
                        "foot": true
                    }
                ],
                "contacts": [
                    {"bone": "arm", "point": [0, 0], "start": 0.0, "end": 0.7, "release": 0.1},
                    {"bone": "forearm", "point": [0, 0], "start": 0.2, "end": 0.9, "release": 0.0}
                ]
            }
        }
    });
    let rig = write_arm_rig(&d, "ik_rig", [-120, 120], [-120, 120], true, &lib);
    let p = d.0.join(&rig);
    let mut r: Value = serde_json::from_slice(&std::fs::read(&p).unwrap()).unwrap();
    r["skeleton"]["ik_chains"] = json!([{
        "id": "arm_ik",
        "upper": "arm",
        "lower": "forearm",
        "tip": [18.0, 0.0],
        "bend": 1
    }]);
    r["skeleton"]["terrain"] = json!({
        "points": [[0.0, 55.0], [120.0, 35.0]],
        "clamp_feet": true,
        "snap_feet": false
    });
    write_json(p, &r);

    let scene = json!({
        "video": {"width": 160, "height": 120, "fps": 10},
        "scenes": [{"image": "bg.png", "duration": 1.0}],
        "animation": {
            "version": 1,
            "actors": [{
                "id": "a",
                "rig": rig,
                "start": 0.0,
                "end": 1.0,
                "path": [[0.0, 60.0, 60.0], [1.0, 80.0, 60.0]],
                "actions": [{"name": "reach_and_stand", "start": 0.0, "end": 1.0}]
            }]
        }
    });
    let (tl, _) = load(&scene.to_string(), &d.0, &reg()).unwrap();
    // Kiểm tra seek lùi/tới cho kết quả khung hình xác định 100%
    let frames = render_cpu_and_gpu(&tl, &d.0, &[0, 4, 8, 4, 0], 1, 42., "ik_dual");
    assert_eq!(frames[0].data(), frames[4].data());
    assert_eq!(frames[1].data(), frames[3].data());
    // Khung hình phải vẽ rõ xương tay (có pixel đỏ/xanh lá khác màu nền)
    let has_colored = frames[1].data().chunks_exact(4).any(|px| px[0] > 150 || px[1] > 150);
    assert!(has_colored, "rig 2-bone IK phải render pixel xương khác nền");
}
