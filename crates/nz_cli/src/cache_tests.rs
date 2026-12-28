use super::*;
use nz_core::{Frame, Rgba};

fn run_json(args: &[&str]) -> (i32, Value) {
    let (code, out, err) = cli(args);
    assert!(
        err.is_empty(),
        "stderr phải trống khi có --json ({args:?}): {err}"
    );
    let v: Value = serde_json::from_str(&out)
        .unwrap_or_else(|e| panic!("stdout không phải JSON ({args:?}): {e}\n{out}"));
    (code, v)
}

fn save_solid(path: impl AsRef<std::path::Path>, w: u32, h: u32, c: Rgba) {
    let p = path.as_ref();
    if let Some(parent) = p.parent() {
        std::fs::create_dir_all(parent).unwrap();
    }
    nz_image::save_png(&Frame::filled(w, h, c).unwrap(), p).unwrap();
}

fn write_tone_wav(path: impl AsRef<std::path::Path>, secs: f32, freq_hz: f32, amp: f32) {
    let n = (SAMPLE_RATE as f32 * secs).round() as usize;
    let mono: Vec<f32> = (0..n)
        .map(|i| amp * (2.0 * std::f32::consts::PI * freq_hz * i as f32 / SAMPLE_RATE as f32).sin())
        .collect();
    write_wav(path, &AudioBuffer::from_mono(&mono), WavFormat::Float32).unwrap();
}

fn write_json(path: impl AsRef<std::path::Path>, v: &Value) {
    let p = path.as_ref();
    if let Some(parent) = p.parent() {
        std::fs::create_dir_all(parent).unwrap();
    }
    std::fs::write(p, v.to_string()).unwrap();
}

/// Tạo rig nhỏ 32x32 đủ 5 khẩu hình (closed, half, open, round, flat) trong `dir_name/`.
fn write_rig(base: &std::path::Path, dir_name: &str) -> String {
    let dir = base.join(dir_name);
    save_solid(dir.join("body.png"), 32, 32, Rgba::new(40, 40, 40, 255));
    save_solid(dir.join("eye.png"), 8, 6, Rgba::new(240, 240, 240, 255));
    save_solid(dir.join("m_closed.png"), 12, 8, Rgba::new(200, 30, 30, 255));
    save_solid(dir.join("m_half.png"), 12, 8, Rgba::new(235, 235, 235, 255));
    save_solid(dir.join("m_open.png"), 12, 8, Rgba::new(30, 30, 200, 255));
    save_solid(dir.join("m_round.png"), 12, 8, Rgba::new(30, 210, 40, 255));
    save_solid(dir.join("m_flat.png"), 12, 8, Rgba::new(230, 40, 220, 255));

    write_json(
        dir.join("rig.json"),
        &json!({
            "version": 1,
            "size": [32, 32],
            "anchor": [0, 0],
            "poses": { "rest": { "image": "body.png", "face": [0, 0] } },
            "actions": { "idle": { "poses": ["rest"] } },
            "eyes": { "offset": [4, 4], "open": "eye.png", "closed": "eye.png" },
            "mouth": {
                "offset": [4, 18],
                "closed": "m_closed.png",
                "half": "m_half.png",
                "open": "m_open.png",
                "round": "m_round.png",
                "flat": "m_flat.png"
            }
        }),
    );
    format!("{dir_name}/rig.json")
}

#[test]
fn cache_dry_run_and_preview_counts_and_omitted_without_flag() {
    let d = TempDir::new("a7_dry_preview");
    save_solid(d.0.join("bg.png"), 64, 48, Rgba::new(20, 25, 35, 255));
    write_tone_wav(d.0.join("say.wav"), 0.8, 360.0, 0.25);
    let rig = write_rig(&d.0, "rig");

    let tl = d.path("ep.json");
    write_json(
        &tl,
        &json!({
            "video": { "width": 64, "height": 48, "fps": 10 },
            "scenes": [{ "image": "bg.png", "duration": 1.2 }],
            "audio": { "clips": [{ "actor_id": "bong", "file": "say.wav", "start": 0.1 }] },
            "animation": {
                "version": 1,
                "actors": [{ "id": "bong", "rig": rig, "start": 0.0, "end": 1.2, "path": [[0.0, 8.0, 8.0]] }]
            }
        }),
    );

    // 1. Không truyền --cache: không có trường `cache` trong report lẫn preview.
    let (code, v) = run_json(&["dry-run", &tl, "--backend", "cpu", "--json"]);
    assert_eq!(code, 0, "{v}");
    assert_eq!(v["ok"], json!(true));
    assert!(
        v["report"].get("cache").is_none(),
        "thiếu --cache không được có report.cache: {v}"
    );

    let png_nocache = d.path("no_cache.png");
    let (code, v) = run_json(&[
        "preview",
        &tl,
        "--at",
        "0.4",
        "--out",
        &png_nocache,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(code, 0, "{v}");
    assert_eq!(v["ok"], json!(true));
    assert!(
        v["preview"].get("cache").is_none(),
        "thiếu --cache không được có preview.cache: {v}"
    );

    // 2. Có --cache: dry-run lần đầu miss=1, lần hai hit=1; preview dùng chung cache phải hit=1 và ra ảnh giống hệt.
    let cache_dir = d.path("cache1");
    let (code, v1) = run_json(&[
        "dry-run",
        &tl,
        "--cache",
        &cache_dir,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(code, 0, "{v1}");
    assert_eq!(v1["report"]["cache"]["hits"], json!(0), "{v1}");
    assert_eq!(v1["report"]["cache"]["misses"], json!(1), "{v1}");

    let (code, v2) = run_json(&[
        "dry-run",
        &tl,
        "--cache",
        &cache_dir,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(code, 0, "{v2}");
    assert_eq!(v2["report"]["cache"]["hits"], json!(1), "{v2}");
    assert_eq!(v2["report"]["cache"]["misses"], json!(0), "{v2}");

    let png_warm = d.path("warm_cache.png");
    let (code, vp) = run_json(&[
        "preview",
        &tl,
        "--at",
        "0.4",
        "--out",
        &png_warm,
        "--cache",
        &cache_dir,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(code, 0, "{vp}");
    assert_eq!(vp["preview"]["cache"]["hits"], json!(1), "{vp}");
    assert_eq!(vp["preview"]["cache"]["misses"], json!(0), "{vp}");
    assert_eq!(
        nz_image::load_image(&png_nocache).unwrap().data(),
        nz_image::load_image(&png_warm).unwrap().data(),
        "preview dùng cache phải ra đúng từng điểm ảnh"
    );

    // 3. Preview với thư mục cache mới: lần đầu miss=1, lần hai hit=1.
    let cache_dir2 = d.path("cache2");
    let png_cold = d.path("cold_cache.png");
    let (code, vc) = run_json(&[
        "preview",
        &tl,
        "--at",
        "0.4",
        "--out",
        &png_cold,
        "--cache",
        &cache_dir2,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(code, 0, "{vc}");
    assert_eq!(vc["preview"]["cache"]["hits"], json!(0), "{vc}");
    assert_eq!(vc["preview"]["cache"]["misses"], json!(1), "{vc}");

    let (code, vc2) = run_json(&[
        "preview",
        &tl,
        "--at",
        "0.4",
        "--out",
        &png_cold,
        "--cache",
        &cache_dir2,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(code, 0, "{vc2}");
    assert_eq!(vc2["preview"]["cache"]["hits"], json!(1), "{vc2}");
    assert_eq!(vc2["preview"]["cache"]["misses"], json!(0), "{vc2}");

    // 4. --cache thiếu đường dẫn là lỗi dùng sai lệnh (mã 2).
    let (code, vbad) = run_json(&["dry-run", &tl, "--json", "--cache"]);
    assert_eq!(code, 2, "{vbad}");
    assert_eq!(vbad["ok"], json!(false));
}

#[test]
fn cache_clips_hit_on_rename_actor_shift_and_miss_on_pcm_or_viseme_change() {
    let d = TempDir::new("a7_rename_content");
    save_solid(d.0.join("bg.png"), 64, 48, Rgba::new(20, 25, 35, 255));
    write_tone_wav(d.0.join("line1.wav"), 0.6, 300.0, 0.25);
    write_tone_wav(d.0.join("line2.wav"), 0.6, 650.0, 0.25);
    std::fs::copy(d.0.join("line1.wav"), d.0.join("renamed_line1.wav")).unwrap();
    write_tone_wav(d.0.join("line2_new.wav"), 0.6, 900.0, 0.30);
    let rig = write_rig(&d.0, "rig");
    let cache = d.path("cache");

    // Tập 1: 2 câu thoại -> miss 2.
    let ep1 = d.path("ep1.json");
    write_json(
        &ep1,
        &json!({
            "video": { "width": 64, "height": 48, "fps": 10 },
            "scenes": [{ "image": "bg.png", "duration": 2.2 }],
            "audio": {
                "clips": [
                    { "actor_id": "bong", "file": "line1.wav", "start": 0.2 },
                    { "actor_id": "bong", "file": "line2.wav", "start": 1.0 }
                ]
            },
            "animation": {
                "version": 1,
                "actors": [{ "id": "bong", "rig": rig, "start": 0.0, "end": 2.2, "path": [[0.0, 0.0, 0.0]] }]
            }
        }),
    );
    let (code, v) = run_json(&[
        "dry-run",
        &ep1,
        "--cache",
        &cache,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(code, 0, "{v}");
    assert_eq!(
        (
            v["report"]["cache"]["hits"].as_u64(),
            v["report"]["cache"]["misses"].as_u64()
        ),
        (Some(0), Some(2)),
        "{v}"
    );

    // Tập 2: câu 1 đổi tên file, đổi actor_id và dời thời gian start (cùng PCM) -> HIT;
    // câu 2 đổi nội dung PCM -> MISS.
    let ep2 = d.path("ep2.json");
    write_json(
        &ep2,
        &json!({
            "video": { "width": 64, "height": 48, "fps": 10 },
            "scenes": [{ "image": "bg.png", "duration": 2.2 }],
            "audio": {
                "clips": [
                    { "actor_id": "gau", "file": "renamed_line1.wav", "start": 0.5 },
                    { "actor_id": "gau", "file": "line2_new.wav", "start": 1.3 }
                ]
            },
            "animation": {
                "version": 1,
                "actors": [{ "id": "gau", "rig": rig, "start": 0.0, "end": 2.2, "path": [[0.0, 0.0, 0.0]] }]
            }
        }),
    );
    let (code, v) = run_json(&[
        "dry-run",
        &ep2,
        "--cache",
        &cache,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(code, 0, "{v}");
    assert_eq!(
        (
            v["report"]["cache"]["hits"].as_u64(),
            v["report"]["cache"]["misses"].as_u64()
        ),
        (Some(1), Some(1)),
        "{v}"
    );

    // Chạy lại tập 2 -> cả 2 câu đều hit.
    let (code, v) = run_json(&[
        "dry-run",
        &ep2,
        "--cache",
        &cache,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(code, 0, "{v}");
    assert_eq!(
        (
            v["report"]["cache"]["hits"].as_u64(),
            v["report"]["cache"]["misses"].as_u64()
        ),
        (Some(2), Some(0)),
        "{v}"
    );

    // Thêm visemes -> miss; đổi tên file visemes giữ nguyên nội dung -> hit; đổi nội dung visemes -> miss.
    write_json(
        d.0.join("m1.json"),
        &json!({ "version": 1, "manual": [{ "start": 0.1, "end": 0.3, "shape": "round" }] }),
    );
    std::fs::copy(d.0.join("m1.json"), d.0.join("m1_copy.json")).unwrap();
    write_json(
        d.0.join("m2.json"),
        &json!({ "version": 1, "manual": [{ "start": 0.1, "end": 0.3, "shape": "flat" }] }),
    );

    let make_ep_vis = |name: &str, vis: &str| {
        let p = d.path(name);
        write_json(
            &p,
            &json!({
                "video": { "width": 64, "height": 48, "fps": 10 },
                "scenes": [{ "image": "bg.png", "duration": 1.2 }],
                "audio": { "clips": [{ "actor_id": "gau", "file": "renamed_line1.wav", "start": 0.2, "visemes": vis }] },
                "animation": {
                    "version": 1,
                    "actors": [{ "id": "gau", "rig": rig, "start": 0.0, "end": 1.2, "path": [[0.0, 0.0, 0.0]] }]
                }
            }),
        );
        p
    };
    let ep_v1 = make_ep_vis("ep_v1.json", "m1.json");
    let ep_v1_copy = make_ep_vis("ep_v1_copy.json", "m1_copy.json");
    let ep_v2 = make_ep_vis("ep_v2.json", "m2.json");

    let (c, v) = run_json(&[
        "dry-run",
        &ep_v1,
        "--cache",
        &cache,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(
        (
            c,
            v["report"]["cache"]["hits"].as_u64(),
            v["report"]["cache"]["misses"].as_u64()
        ),
        (0, Some(0), Some(1)),
        "{v}"
    );
    let (c, v) = run_json(&[
        "dry-run",
        &ep_v1_copy,
        "--cache",
        &cache,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(
        (
            c,
            v["report"]["cache"]["hits"].as_u64(),
            v["report"]["cache"]["misses"].as_u64()
        ),
        (0, Some(1), Some(0)),
        "{v}"
    );
    let (c, v) = run_json(&[
        "dry-run",
        &ep_v2,
        "--cache",
        &cache,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(
        (
            c,
            v["report"]["cache"]["hits"].as_u64(),
            v["report"]["cache"]["misses"].as_u64()
        ),
        (0, Some(0), Some(1)),
        "{v}"
    );
}

#[test]
fn cache_voice_lip_sync_misses_on_mode_and_pcm_change() {
    let d = TempDir::new("a7_voice_mode");
    save_solid(d.0.join("bg.png"), 64, 48, Rgba::new(20, 25, 35, 255));
    write_tone_wav(d.0.join("v.wav"), 1.0, 350.0, 0.25);
    let rig = write_rig(&d.0, "rig");
    let cache = d.path("cache");

    let write_tl = |name: &str, mode: &str| {
        let p = d.path(name);
        write_json(
            &p,
            &json!({
                "video": { "width": 64, "height": 48, "fps": 10 },
                "scenes": [{ "image": "bg.png", "duration": 1.0 }],
                "audio": { "voice": "v.wav" },
                "animation": {
                    "version": 1,
                    "actors": [{
                        "id": "bong",
                        "rig": rig,
                        "start": 0.0,
                        "end": 1.0,
                        "path": [[0.0, 0.0, 0.0]],
                        "lip_sync": { "mode": mode, "start": 0.0, "end": 1.0 }
                    }]
                }
            }),
        );
        p
    };

    let tl_adapt = write_tl("adapt.json", "adaptive");
    let tl_energy = write_tl("energy.json", "energy");

    let (c, v) = run_json(&[
        "dry-run",
        &tl_adapt,
        "--cache",
        &cache,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(
        (
            c,
            v["report"]["cache"]["hits"].as_u64(),
            v["report"]["cache"]["misses"].as_u64()
        ),
        (0, Some(0), Some(1)),
        "{v}"
    );
    let (c, v) = run_json(&[
        "dry-run",
        &tl_adapt,
        "--cache",
        &cache,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(
        (
            c,
            v["report"]["cache"]["hits"].as_u64(),
            v["report"]["cache"]["misses"].as_u64()
        ),
        (0, Some(1), Some(0)),
        "{v}"
    );

    // Đổi mode lip_sync -> miss, chạy lại -> hit.
    let (c, v) = run_json(&[
        "dry-run",
        &tl_energy,
        "--cache",
        &cache,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(
        (
            c,
            v["report"]["cache"]["hits"].as_u64(),
            v["report"]["cache"]["misses"].as_u64()
        ),
        (0, Some(0), Some(1)),
        "{v}"
    );
    let (c, v) = run_json(&[
        "dry-run",
        &tl_energy,
        "--cache",
        &cache,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(
        (
            c,
            v["report"]["cache"]["hits"].as_u64(),
            v["report"]["cache"]["misses"].as_u64()
        ),
        (0, Some(1), Some(0)),
        "{v}"
    );

    // Thay nội dung PCM trong v.wav (giữ nguyên tên file) -> miss.
    write_tone_wav(d.0.join("v.wav"), 1.0, 750.0, 0.30);
    let (c, v) = run_json(&[
        "dry-run",
        &tl_energy,
        "--cache",
        &cache,
        "--backend",
        "cpu",
        "--json",
    ]);
    assert_eq!(
        (
            c,
            v["report"]["cache"]["hits"].as_u64(),
            v["report"]["cache"]["misses"].as_u64()
        ),
        (0, Some(0), Some(1)),
        "{v}"
    );
}

#[test]
fn batch_rejects_invalid_manifests_and_duplicate_outputs_before_writing() {
    let d = TempDir::new("a7_batch_err");
    let proj = d.0.join("proj");
    save_solid(proj.join("bg.png"), 64, 48, Rgba::new(20, 25, 35, 255));
    let cache = d.path("cache");

    let write_ep = |file: &str, out: Option<&str>| {
        let mut v = json!({
            "video": { "width": 64, "height": 48, "fps": 10 },
            "scenes": [{ "image": "bg.png", "duration": 0.4 }]
        });
        if let Some(o) = out {
            v["output"] = json!(o);
        }
        write_json(proj.join(file), &v);
    };
    write_ep("ep1.json", Some("out/ep1.mp4"));
    write_ep("dup_a.json", Some("out/dup.mp4"));
    write_ep("dup_b.json", Some("out/dup.mp4"));
    write_ep("no_out.json", None);

    // 1. Thiếu tham số manifest -> lỗi dùng sai lệnh (mã 2).
    let (code, v) = run_json(&["batch", "--json"]);
    assert_eq!(code, 2, "{v}");
    assert_eq!(v["ok"], json!(false));

    // 2. File manifest không tồn tại -> lỗi mã 1.
    let missing_manifest = d.path("khong_ton_tai.json");
    let (code, v) = run_json(&["batch", &missing_manifest, "--backend", "cpu", "--json"]);
    assert_eq!(code, 1, "{v}");
    assert_eq!(v["ok"], json!(false));

    // 3. Danh sách rỗng, version lạ, trùng output, thiếu file tập và thiếu output:
    // đều phải bị từ chối TRƯỚC khi ghi bất kỳ MP4 nào (kể cả ep1.mp4 hợp lệ đứng trước).
    let cases = [
        ("empty", json!({ "version": 1, "episodes": [] })),
        ("bad_ver", json!({ "version": 2, "episodes": ["ep1.json"] })),
        (
            "dup_out",
            json!({ "version": 1, "episodes": ["ep1.json", "dup_a.json", "dup_b.json"] }),
        ),
        (
            "missing_ep",
            json!({ "version": 1, "episodes": ["ep1.json", "khong_co.json"] }),
        ),
        (
            "no_out",
            json!({ "version": 1, "episodes": ["ep1.json", "no_out.json"] }),
        ),
    ];
    for (tag, manifest) in cases {
        let mpath = proj.join(format!("m_{tag}.json"));
        write_json(&mpath, &manifest);
        let mstr = mpath.to_string_lossy().into_owned();
        let (code, v) = run_json(&[
            "batch",
            &mstr,
            "--cache",
            &cache,
            "--backend",
            "cpu",
            "--json",
        ]);
        assert_eq!(code, 1, "{tag}: phải báo lỗi: {v}");
        assert_eq!(v["ok"], json!(false), "{tag}: {v}");
        assert!(
            !proj.join("out/ep1.mp4").exists() && !proj.join("out/dup.mp4").exists(),
            "{tag}: không được ghi bất kỳ MP4 nào khi manifest/batch lỗi"
        );
    }
}
