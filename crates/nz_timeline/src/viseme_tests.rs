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

const BG: Rgba = Rgba {
    r: 20,
    g: 20,
    b: 30,
    a: 255,
};
const BODY: Rgba = Rgba {
    r: 40,
    g: 40,
    b: 40,
    a: 255,
};
const EYE_OPEN: Rgba = Rgba {
    r: 240,
    g: 240,
    b: 240,
    a: 255,
};
const EYE_CLOSED: Rgba = Rgba {
    r: 60,
    g: 60,
    b: 60,
    a: 255,
};
const EYE_HAPPY: Rgba = Rgba {
    r: 255,
    g: 190,
    b: 0,
    a: 255,
};
const M_CLOSED: Rgba = RED;
const M_HALF: Rgba = Rgba {
    r: 240,
    g: 240,
    b: 240,
    a: 255,
};
const M_OPEN: Rgba = BLUE;
const M_ROUND: Rgba = Rgba {
    r: 30,
    g: 210,
    b: 40,
    a: 255,
};
const M_FLAT: Rgba = Rgba {
    r: 230,
    g: 40,
    b: 220,
    a: 255,
};
const M_HAPPY_OPEN: Rgba = Rgba {
    r: 0,
    g: 220,
    b: 230,
    a: 255,
};

/// Kiểm tra GPU trên timeline nền thuần để chỉ bỏ qua nhánh GPU khi máy thực sự không mở được GPU;
/// mọi lỗi triển khai A5 trên GPU đều phải làm fail test.
fn has_gpu_for_a5() -> bool {
    let plain = parse(
        r#"{"video":{"width":64,"height":48,"fps":10},"scenes":[{"image":"bg.png","duration":1}]}"#,
        &reg(),
    )
    .unwrap()
    .0;
    match resolve_gpu(&plain, &GPU_OPTS) {
        Ok(Some(_)) => true,
        Ok(None) => {
            eprintln!("[bỏ qua nhánh GPU A5] không có thiết bị GPU khả dụng");
            false
        }
        Err(e) => {
            eprintln!("[bỏ qua nhánh GPU A5] không mở được GPU: {e}");
            false
        }
    }
}

fn save_solid(path: PathBuf, w: u32, h: u32, c: Rgba) {
    nz_image::save_png(&Frame::filled(w, h, c).unwrap(), path).unwrap();
}

/// Tạo rig nhỏ 32x32: mắt tại `(4..20, 2..14)` (lấy mẫu `x+12, y+8`),
/// miệng tại `(4..20, 18..30)` (lấy mẫu `x+12, y+24`). Mỗi trạng thái là một màu tách biệt hẳn.
fn write_viseme_rig(d: &TempDir, prefix: &str, with_round_flat: bool) -> String {
    let dir = d.0.join(prefix);
    std::fs::create_dir_all(&dir).unwrap();
    save_solid(dir.join("body.png"), 32, 32, BODY);
    save_solid(dir.join("eye_open.png"), 16, 12, EYE_OPEN);
    save_solid(dir.join("eye_closed.png"), 16, 12, EYE_CLOSED);
    save_solid(dir.join("eye_happy.png"), 16, 12, EYE_HAPPY);
    save_solid(dir.join("m_closed.png"), 16, 12, M_CLOSED);
    save_solid(dir.join("m_half.png"), 16, 12, M_HALF);
    save_solid(dir.join("m_open.png"), 16, 12, M_OPEN);
    save_solid(dir.join("m_happy_open.png"), 16, 12, M_HAPPY_OPEN);

    let mut mouth = json!({
        "offset": [4, 18],
        "closed": "m_closed.png",
        "half": "m_half.png",
        "open": "m_open.png"
    });
    if with_round_flat {
        save_solid(dir.join("m_round.png"), 16, 12, M_ROUND);
        save_solid(dir.join("m_flat.png"), 16, 12, M_FLAT);
        mouth["round"] = json!("m_round.png");
        mouth["flat"] = json!("m_flat.png");
    }

    let rig = json!({
        "version": 1,
        "size": [32, 32],
        "anchor": [0, 0],
        "poses": { "rest": { "image": "body.png", "face": [0, 0] } },
        "actions": { "idle": { "poses": ["rest"] } },
        "eyes": { "offset": [4, 2], "open": "eye_open.png", "closed": "eye_closed.png" },
        "mouth": mouth,
        "expressions": {
            "happy": {
                "eyes": { "open": "eye_happy.png" },
                "mouth": { "open": "m_happy_open.png" }
            }
        }
    });
    std::fs::write(dir.join("rig.json"), rig.to_string()).unwrap();
    format!("{prefix}/rig.json")
}

fn write_json(path: PathBuf, value: &serde_json::Value) {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).unwrap();
    }
    std::fs::write(path, value.to_string()).unwrap();
}

fn assert_px(f: &Frame, x: u32, y: u32, want: Rgba, label: &str) {
    let got = f.pixel(x, y).unwrap();
    assert!(
        got.r.abs_diff(want.r) <= 3 && got.g.abs_diff(want.g) <= 3 && got.b.abs_diff(want.b) <= 3,
        "{label} tại ({x},{y}): kỳ vọng {want:?}, nhận {got:?}"
    );
}

fn render_and_check_cpu_gpu(tl: &Timeline, base: &Path, indices: &[u64], tag: &str) -> Vec<Frame> {
    let mut cpu = open_source(tl, base, &CPU_OPTS).unwrap();
    let mut cpu_frames = Vec::with_capacity(indices.len());
    for &i in indices {
        cpu_frames.push(cpu.render_at(tl.video.fps.frame_time(i), i).unwrap());
    }

    if has_gpu_for_a5() {
        let mut gpu = open_source(tl, base, &GPU_OPTS).unwrap();
        assert_eq!(gpu.backend_name(), "gpu", "{tag}: phải dùng GPU");
        for (pos, &i) in indices.iter().enumerate() {
            let fg = gpu.render_at(tl.video.fps.frame_time(i), i).unwrap();
            let diff = nz_core::compare(&cpu_frames[pos], &fg).unwrap();
            assert!(diff.within(3), "{tag} frame={i}: CPU và GPU lệch {diff:?}");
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

/// Kiểm tra một cấu hình lỗi phải bị từ chối ở khâu kiểm tra (`load`) hoặc chuẩn bị (`dry_run`).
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
fn viseme_single_voice_priority_offset_expressions_and_scrub() {
    let d = TempDir::new("viseme_voice");
    d.png("bg.png", BG);
    // 0..1s có tiếng (ngoài lip_sync), 1..3s có tiếng (74% trong [1.0, 3.7]), 3..4s im (26% trong [1.0, 3.7]).
    d.wav_pattern("voice.wav", &[(1.0, true), (2.0, true), (1.0, false)]);
    let rig = write_viseme_rig(&d, "hero", true);

    // Mốc tương đối từ lip_sync.start = 1.0s:
    // aligned: [0.3, 0.9) flat, [1.4, 1.7) half
    // manual : [0.5, 0.7) round (đè giữa aligned flat), [1.1, 1.4) closed (đè giọng lớn)
    write_json(
        d.0.join("marks/say.json"),
        &json!({
            "version": 1,
            "manual": [
                { "start": 0.5, "end": 0.7, "shape": "round" },
                { "start": 1.1, "end": 1.4, "shape": "closed" }
            ],
            "aligned": [
                { "start": 0.3, "end": 0.9, "shape": "flat" },
                { "start": 1.4, "end": 1.7, "shape": "half" }
            ]
        }),
    );

    let spec = json!({
        "video": { "width": 64, "height": 48, "fps": 10 },
        "scenes": [{ "image": "bg.png", "duration": 4.0 }],
        "audio": { "voice": "voice.wav" },
        "animation": {
            "version": 1,
            "actors": [{
                "id": "bong",
                "rig": rig,
                "start": 0.0,
                "end": 4.0,
                "path": [[0.0, 0.0, 0.0]],
                "expressions": [
                    { "t": 1.6, "name": "happy" },
                    { "t": 2.8, "name": "default" }
                ],
                "lip_sync": {
                    "mode": "adaptive",
                    "start": 1.0,
                    "end": 3.7,
                    "visemes": "marks/say.json"
                }
            }]
        }
    });

    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    let expected: &[(u64, Rgba, Rgba, &str)] = &[
        (5, EYE_OPEN, M_CLOSED, "t=0.5 trước lip_sync.start"),
        (11, EYE_OPEN, M_OPEN, "t=1.1 (rel 0.1) fallback giọng"),
        (
            13,
            EYE_OPEN,
            M_FLAT,
            "t=1.3 (rel 0.3) biên đầu aligned flat",
        ),
        (
            15,
            EYE_OPEN,
            M_ROUND,
            "t=1.5 (rel 0.5) manual round ưu tiên hơn aligned",
        ),
        (
            16,
            EYE_HAPPY,
            M_ROUND,
            "t=1.6 (rel 0.6) biểu cảm happy vẫn giữ viseme round",
        ),
        (
            17,
            EYE_HAPPY,
            M_FLAT,
            "t=1.7 (rel 0.7) hết manual [0.5,0.7) quay về aligned flat",
        ),
        (
            20,
            EYE_HAPPY,
            M_HAPPY_OPEN,
            "t=2.0 (rel 1.0) khoảng trống fallback sang happy open",
        ),
        (
            22,
            EYE_HAPPY,
            M_CLOSED,
            "t=2.2 (rel 1.2) manual closed đè tiếng lớn",
        ),
        (
            25,
            EYE_HAPPY,
            M_HALF,
            "t=2.5 (rel 1.5) aligned half đè tiếng lớn",
        ),
        (
            28,
            EYE_OPEN,
            M_OPEN,
            "t=2.8 (rel 1.8) biểu cảm default + fallback open",
        ),
        (
            33,
            EYE_OPEN,
            M_CLOSED,
            "t=3.3 (rel 2.3) đoạn im lặng fallback closed",
        ),
        (38, EYE_OPEN, M_CLOSED, "t=3.8 sau lip_sync.end"),
    ];

    // Gồm lượt xuôi + tua ngược / nhảy ngẫu nhiên để kiểm tra bất biến thứ tự phát trên cả CPU và GPU.
    let mut seq: Vec<u64> = expected.iter().map(|&(i, _, _, _)| i).collect();
    let rev_checks = [38u64, 28, 25, 22, 20, 17, 16, 15, 13, 11, 5, 16, 20];
    seq.extend_from_slice(&rev_checks);

    let frames = render_and_check_cpu_gpu(&tl, &d.0, &seq, "viseme_voice");
    for (idx, &(_, eye, mouth, label)) in expected.iter().enumerate() {
        assert_px(&frames[idx], 12, 8, eye, &format!("{label} (mắt)"));
        assert_px(&frames[idx], 12, 24, mouth, &format!("{label} (miệng)"));
    }
    for (k, &frame_idx) in rev_checks.iter().enumerate() {
        let orig_pos = expected
            .iter()
            .position(|&(i, _, _, _)| i == frame_idx)
            .unwrap();
        assert_eq!(
            frames[expected.len() + k].data(),
            frames[orig_pos].data(),
            "tua ngược tại khung {frame_idx} phải khớp hệt dựng xuôi"
        );
    }
}

#[test]
fn viseme_audio_clips_offset_two_actors_and_scrub() {
    let d = TempDir::new("viseme_clips");
    d.png("bg.png", BG);
    d.wav("clip_a.wav", 1.2);
    d.wav("clip_b.wav", 1.2);
    let rig = write_viseme_rig(&d, "cast", true);

    // Hai tệp mốc chỉ khai báo một mảng tùy chọn: `manual`-only cho a, `aligned`-only cho b.
    write_json(
        d.0.join("a_marks.json"),
        &json!({
            "version": 1,
            "manual": [{ "start": 0.2, "end": 0.5, "shape": "round" }]
        }),
    );
    write_json(
        d.0.join("b_marks.json"),
        &json!({
            "version": 1,
            "aligned": [{ "start": 0.3, "end": 0.7, "shape": "flat" }]
        }),
    );

    let spec = json!({
        "video": { "width": 64, "height": 48, "fps": 10 },
        "scenes": [{ "image": "bg.png", "duration": 4.0 }],
        "audio": {
            "clips": [
                { "actor_id": "a", "file": "clip_a.wav", "start": 0.5, "visemes": "a_marks.json" },
                { "actor_id": "b", "file": "clip_b.wav", "start": 2.0, "visemes": "b_marks.json" }
            ]
        },
        "animation": {
            "version": 1,
            "actors": [
                { "id": "a", "rig": rig, "start": 0.0, "end": 4.0, "path": [[0.0, 0.0, 0.0]] },
                { "id": "b", "rig": rig, "start": 0.0, "end": 4.0, "path": [[0.0, 32.0, 0.0]] }
            ]
        }
    });

    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    // Clip a: [0.5, 1.7) -> round [0.7, 1.0); Clip b: [2.0, 3.2) -> flat [2.3, 2.7).
    let expected: &[(u64, Rgba, Rgba, &str)] = &[
        (2, M_CLOSED, M_CLOSED, "t=0.2 trước hai clip"),
        (6, M_OPEN, M_CLOSED, "t=0.6 (a +0.1) a fallback open, b im"),
        (
            8,
            M_ROUND,
            M_CLOSED,
            "t=0.8 (a +0.3) a manual round lệch gốc 0.5s",
        ),
        (
            12,
            M_OPEN,
            M_CLOSED,
            "t=1.2 (a +0.7) a hết manual quay về fallback open",
        ),
        (19, M_CLOSED, M_CLOSED, "t=1.9 khoảng nghỉ giữa hai clip"),
        (21, M_CLOSED, M_OPEN, "t=2.1 (b +0.1) b fallback open, a im"),
        (
            25,
            M_CLOSED,
            M_FLAT,
            "t=2.5 (b +0.5) b aligned flat lệch gốc 2.0s",
        ),
        (
            29,
            M_CLOSED,
            M_OPEN,
            "t=2.9 (b +0.9) b hết aligned quay về fallback open",
        ),
        (35, M_CLOSED, M_CLOSED, "t=3.5 sau khi cả hai clip kết thúc"),
    ];

    let mut seq: Vec<u64> = expected.iter().map(|&(i, _, _, _)| i).collect();
    let rev = [35u64, 29, 25, 21, 19, 12, 8, 6, 2];
    seq.extend_from_slice(&rev);

    let frames = render_and_check_cpu_gpu(&tl, &d.0, &seq, "viseme_clips");
    for (idx, &(_, ma, mb, label)) in expected.iter().enumerate() {
        assert_px(&frames[idx], 12, 24, ma, &format!("{label} (a)"));
        assert_px(&frames[idx], 44, 24, mb, &format!("{label} (b)"));
    }
    for (k, &frame_idx) in rev.iter().enumerate() {
        let orig_pos = expected
            .iter()
            .position(|&(i, _, _, _)| i == frame_idx)
            .unwrap();
        assert_eq!(frames[expected.len() + k].data(), frames[orig_pos].data());
    }

    // Đối chiếu đường ống đầy đủ `render_with` trên CPU (và GPU nếu có).
    let (rep_cpu, sink_cpu) = render_with(&tl, &d.0, &CPU_OPTS).unwrap();
    let cpu_all = sink_cpu.borrow();
    assert_px(
        &cpu_all.frames[8],
        12,
        24,
        M_ROUND,
        "render_with t=0.8 a round",
    );
    assert_px(
        &cpu_all.frames[25],
        44,
        24,
        M_FLAT,
        "render_with t=2.5 b flat",
    );

    if has_gpu_for_a5() {
        let (rep_gpu, sink_gpu) = render_with(&tl, &d.0, &GPU_OPTS).unwrap();
        assert_eq!(rep_gpu.backend, "gpu");
        assert_eq!(rep_gpu.frames, rep_cpu.frames);
        let gpu_all = sink_gpu.borrow();
        for i in [6usize, 8, 25, 29] {
            let diff = nz_core::compare(&cpu_all.frames[i], &gpu_all.frames[i]).unwrap();
            assert!(diff.within(3), "render_with frame={i}: {diff:?}");
        }
    }
}

#[test]
fn viseme_optional_round_flat_and_touching_intervals() {
    let d = TempDir::new("viseme_optional");
    d.png("bg.png", BG);
    d.wav("voice.wav", 1.2);
    // Rig chỉ có closed/half/open (không khai báo round/flat).
    let rig = write_viseme_rig(&d, "basic", false);

    // 1. Hai khoảng kề nhau [0.1, 0.4) và [0.4, 0.8) không chồng nhau, chỉ dùng shape có sẵn -> hợp lệ.
    write_json(
        d.0.join("ok.json"),
        &json!({
            "version": 1,
            "manual": [
                { "start": 0.1, "end": 0.4, "shape": "closed" },
                { "start": 0.4, "end": 0.8, "shape": "half" }
            ]
        }),
    );
    // 2. Tệp mốc rỗng hai mảng tùy chọn -> hợp lệ, rơi về fallback âm lượng.
    write_json(d.0.join("empty.json"), &json!({ "version": 1 }));

    for marks in ["ok.json", "empty.json"] {
        let spec = json!({
            "video": { "width": 64, "height": 48, "fps": 10 },
            "scenes": [{ "image": "bg.png", "duration": 1.2 }],
            "audio": { "voice": "voice.wav" },
            "animation": {
                "version": 1,
                "actors": [{
                    "id": "a",
                    "rig": rig,
                    "start": 0.0,
                    "end": 1.2,
                    "path": [[0.0, 0.0, 0.0]],
                    "lip_sync": { "mode": "energy", "start": 0.0, "end": 1.2, "visemes": marks }
                }]
            }
        });
        let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
        let frames = render_and_check_cpu_gpu(&tl, &d.0, &[2, 6, 10], &format!("opt_{marks}"));
        if marks == "ok.json" {
            assert_px(&frames[0], 12, 24, M_CLOSED, "t=0.2 manual closed");
            assert_px(&frames[1], 12, 24, M_HALF, "t=0.6 manual half kề sát");
            assert_px(&frames[2], 12, 24, M_OPEN, "t=1.0 fallback open");
        } else {
            assert_px(&frames[0], 12, 24, M_OPEN, "empty marks fallback open");
        }
    }
}

#[test]
fn viseme_validation_rejects_bad_files_shapes_ranges_and_missing_png() {
    let d = TempDir::new("viseme_invalid");
    d.png("bg.png", BG);
    d.wav("voice.wav", 2.0);
    d.wav("short_clip.wav", 0.8);
    let full_rig = write_viseme_rig(&d, "full", true);
    let basic_rig = write_viseme_rig(&d, "basic", false);

    // Mẫu cơ sở hợp lệ cho giọng đơn (lip_sync dài 1.0s: [0.5, 1.5]).
    write_json(
        d.0.join("valid.json"),
        &json!({ "version": 1, "manual": [{ "start": 0.1, "end": 0.4, "shape": "round" }] }),
    );
    let base_voice = json!({
        "video": { "width": 64, "height": 48, "fps": 10 },
        "scenes": [{ "image": "bg.png", "duration": 2.0 }],
        "audio": { "voice": "voice.wav" },
        "animation": {
            "version": 1,
            "actors": [{
                "id": "a",
                "rig": full_rig,
                "start": 0.0,
                "end": 2.0,
                "path": [[0.0, 0.0, 0.0]],
                "lip_sync": { "mode": "energy", "start": 0.5, "end": 1.5, "visemes": "valid.json" }
            }]
        }
    });
    let (ok_tl, _) = load(&base_voice.to_string(), &d.0, &reg()).unwrap();
    dry_run(&ok_tl, &d.0, &reg()).unwrap();

    // 1. Tệp visemes không tồn tại.
    let mut missing = base_voice.clone();
    missing["animation"]["actors"][0]["lip_sync"]["visemes"] = json!("khong_ton_tai.json");
    assert_rejected(&missing, &d.0, "file visemes thiếu");

    // 2. Các tệp visemes sai nội dung trên giọng đơn (thời lượng lip_sync = 1.0s).
    let bad_marks = [
        ("sai version", json!({ "version": 2, "manual": [] })),
        (
            "sai tên shape",
            json!({ "version": 1, "manual": [{ "start": 0.1, "end": 0.3, "shape": "smile" }] }),
        ),
        (
            "start == end",
            json!({ "version": 1, "manual": [{ "start": 0.3, "end": 0.3, "shape": "open" }] }),
        ),
        (
            "start > end",
            json!({ "version": 1, "aligned": [{ "start": 0.5, "end": 0.2, "shape": "flat" }] }),
        ),
        (
            "start âm",
            json!({ "version": 1, "manual": [{ "start": -0.1, "end": 0.2, "shape": "open" }] }),
        ),
        (
            "chồng nhau trong manual",
            json!({
                "version": 1,
                "manual": [
                    { "start": 0.1, "end": 0.4, "shape": "round" },
                    { "start": 0.3, "end": 0.6, "shape": "flat" }
                ]
            }),
        ),
        (
            "chồng nhau trong aligned",
            json!({
                "version": 1,
                "aligned": [
                    { "start": 0.1, "end": 0.5, "shape": "half" },
                    { "start": 0.4, "end": 0.7, "shape": "open" }
                ]
            }),
        ),
        (
            "mốc vượt thời lượng lip_sync (1.0s)",
            json!({ "version": 1, "manual": [{ "start": 0.8, "end": 1.2, "shape": "round" }] }),
        ),
    ];
    for (idx, (label, content)) in bad_marks.into_iter().enumerate() {
        let name = format!("bad_{idx}.json");
        write_json(d.0.join(&name), &content);
        let mut s = base_voice.clone();
        s["animation"]["actors"][0]["lip_sync"]["visemes"] = json!(name);
        assert_rejected(&s, &d.0, label);
    }

    // 3. Lỗi trên `audio.clips`: file visemes thiếu, mốc vượt thời lượng clip (0.8s), thiếu PNG cho shape.
    write_json(
        d.0.join("clip_overflow.json"),
        &json!({ "version": 1, "aligned": [{ "start": 0.5, "end": 1.0, "shape": "flat" }] }),
    );
    let make_clip_spec = |rig_path: &str, visemes: &str| {
        json!({
            "video": { "width": 64, "height": 48, "fps": 10 },
            "scenes": [{ "image": "bg.png", "duration": 2.0 }],
            "audio": {
                "clips": [{ "actor_id": "a", "file": "short_clip.wav", "start": 0.2, "visemes": visemes }]
            },
            "animation": {
                "version": 1,
                "actors": [{ "id": "a", "rig": rig_path, "start": 0.0, "end": 2.0, "path": [[0.0, 0.0, 0.0]] }]
            }
        })
    };
    assert_rejected(
        &make_clip_spec(&full_rig, "khong_ton_tai.json"),
        &d.0,
        "clip file visemes thiếu",
    );
    assert_rejected(
        &make_clip_spec(&full_rig, "clip_overflow.json"),
        &d.0,
        "mốc vượt độ dài clip 0.8s",
    );
    assert_rejected(
        &make_clip_spec(&basic_rig, "valid.json"),
        &d.0,
        "clip thiếu rig.mouth.round",
    );

    // 4. Rig không khai báo PNG cho `round` / `flat` trong khi tệp mốc yêu cầu shape đó.
    for (shape, file) in [("round", "need_round.json"), ("flat", "need_flat.json")] {
        write_json(
            d.0.join(file),
            &json!({ "version": 1, "manual": [{ "start": 0.1, "end": 0.3, "shape": shape }] }),
        );
        let mut s = base_voice.clone();
        s["animation"]["actors"][0]["rig"] = json!(basic_rig);
        s["animation"]["actors"][0]["lip_sync"]["visemes"] = json!(file);
        assert_rejected(&s, &d.0, &format!("thiếu rig.mouth.{shape}"));
    }

    // 5. Rig khai báo `mouth.round` nhưng file PNG không tồn tại trên đĩa.
    let broken_rig = write_viseme_rig(&d, "broken", true);
    std::fs::remove_file(d.0.join("broken/m_round.png")).unwrap();
    let mut s = base_voice.clone();
    s["animation"]["actors"][0]["rig"] = json!(broken_rig);
    assert_rejected(&s, &d.0, "file PNG mouth.round bị thiếu trên đĩa");
}

#[test]
fn visemes_follow_original_clock_after_silence_cut() {
    let d = TempDir::new("viseme_shared_jump");
    d.png("bg.png", BG);
    d.wav("line.wav", 0.8);
    let rig = write_viseme_rig(&d, "mouths", true);
    write_json(
        d.0.join("cues.json"),
        &json!({
            "version":1,
            "manual":[{"start":0.2,"end":0.4,"shape":"round"}],
            "aligned":[{"start":0.1,"end":0.6,"shape":"flat"}]
        }),
    );
    let spec = json!({
        "video":{"width":64,"height":48,"fps":30},
        "scenes":[{"image":"bg.png","duration":5.5}],
        "audio":{"jump_cut":true,"clips":[
            {"actor_id":"voice","file":"line.wav","start":0.3},
            {"actor_id":"voice","file":"line.wav","start":4.6,"visemes":"cues.json"}
        ]},
        "animation":{"version":1,"actors":[{"id":"voice","rig":rig,"start":0,"end":5.5,"path":[[0,0,0]]}]}
    });
    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    let input = read_voice(&tl, &d.0, false).unwrap();
    let map = input.jump.unwrap();
    let (_, sink) = render(&tl, &d.0);
    for (us, color) in [
        (600000, M_OPEN),
        (4750000, M_FLAT),
        (4900000, M_ROUND),
        (5100000, M_FLAT),
        (5300000, M_OPEN),
    ] {
        let out = map.to_new(us) as f64 / 1e6;
        let f = &sink.borrow().frames[(out * 30.).round() as usize];
        assert_px(f, 12, 24, color, "shared jump");
        let png = d.0.join("seek.png");
        preview(&tl, &d.0, out, &png).unwrap();
        assert_px(
            &nz_image::load_image(&png).unwrap(),
            12,
            24,
            color,
            "shared preview",
        );
    }
}
