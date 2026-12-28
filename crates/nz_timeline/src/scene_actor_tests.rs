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

const YELLOW: Rgba = Rgba {
    r: 255,
    g: 230,
    b: 0,
    a: 255,
};
const MAGENTA: Rgba = Rgba {
    r: 240,
    g: 30,
    b: 220,
    a: 255,
};
const CYAN: Rgba = Rgba {
    r: 0,
    g: 230,
    b: 240,
    a: 255,
};
const GREEN: Rgba = Rgba {
    r: 30,
    g: 230,
    b: 30,
    a: 255,
};

/// Kiểm tra GPU trên timeline nền thuần để chỉ bỏ qua nhánh GPU khi máy thực sự không mở được GPU;
/// mọi lỗi triển khai trên timeline có nhân vật A4 đều phải làm fail test.
fn has_gpu_for_a4() -> bool {
    let plain = parse(
        r#"{"video":{"width":64,"height":48,"fps":10},"scenes":[{"image":"bg.png","duration":1}]}"#,
        &reg(),
    )
    .unwrap()
    .0;
    match resolve_gpu(&plain, &GPU_OPTS) {
        Ok(Some(_)) => true,
        Ok(None) => {
            eprintln!("[bỏ qua nhánh GPU A4] không có thiết bị GPU khả dụng");
            false
        }
        Err(e) => {
            eprintln!("[bỏ qua nhánh GPU A4] không mở được GPU: {e}");
            false
        }
    }
}

fn save_bg(d: &TempDir, name: &str, w: u32, h: u32, color: Rgba) {
    nz_image::save_png(&Frame::filled(w, h, color).unwrap(), d.0.join(name)).unwrap();
}

/// Rig hình vuông đặc `size x size` neo tại tâm `[size/2, size/2]`.
fn write_block_rig(d: &TempDir, prefix: &str, size: u32, color: Rgba) -> String {
    let dir = d.0.join(prefix);
    std::fs::create_dir_all(&dir).unwrap();
    nz_image::save_png(
        &Frame::filled(size, size, color).unwrap(),
        dir.join("body.png"),
    )
    .unwrap();
    nz_image::save_png(&Frame::new(2, 2).unwrap(), dir.join("empty.png")).unwrap();
    let half = (size / 2) as i32;
    let rig = json!({
        "version": 1,
        "size": [size, size],
        "anchor": [half, half],
        "poses": { "rest": { "image": "body.png", "face": [half, half] } },
        "actions": { "idle": { "poses": ["rest"] } },
        "eyes": { "offset": [0, 0], "open": "empty.png", "closed": "empty.png" },
        "mouth": { "offset": [0, 0], "closed": "empty.png" }
    });
    std::fs::write(dir.join("rig.json"), rig.to_string()).unwrap();
    format!("{prefix}/rig.json")
}

/// Rig bất đối xứng 20x20 neo chân `[10, 18]`: nửa trái ĐỎ, nửa phải XANH LÁ (mũi hướng phải).
/// Khi lật sang trái, xanh lá nhảy sang nửa trái và đỏ sang nửa phải.
fn write_directional_rig(d: &TempDir, prefix: &str) -> String {
    let dir = d.0.join(prefix);
    std::fs::create_dir_all(&dir).unwrap();
    let mut body = Frame::filled(20, 20, Rgba::new(0, 0, 0, 0)).unwrap();
    for y in 2..16u32 {
        for x in 2..10u32 {
            body.set_pixel(x, y, Rgba::new(230, 30, 30, 255));
        }
        for x in 10..18u32 {
            body.set_pixel(x, y, GREEN);
        }
    }
    nz_image::save_png(&body, dir.join("body.png")).unwrap();
    nz_image::save_png(&Frame::new(2, 2).unwrap(), dir.join("empty.png")).unwrap();
    let rig = json!({
        "version": 1,
        "size": [20, 20],
        "anchor": [10, 18],
        "poses": { "rest": { "image": "body.png", "face": [10, 8] } },
        "actions": { "idle": { "poses": ["rest"] } },
        "eyes": { "offset": [0, 0], "open": "empty.png", "closed": "empty.png" },
        "mouth": { "offset": [0, 0], "closed": "empty.png" }
    });
    std::fs::write(dir.join("rig.json"), rig.to_string()).unwrap();
    format!("{prefix}/rig.json")
}

fn assert_frames_match(cpu: &Frame, gpu: &Frame, label: &str) {
    assert_eq!(cpu.pts, gpu.pts, "{label}: PTS lệch");
    let diff = nz_core::compare(cpu, gpu).unwrap();
    assert!(
        diff.within(6) && diff.psnr_db >= 38.0,
        "{label}: CPU và GPU lệch quá dung sai: {diff:?}"
    );
}

/// Dựng các chỉ số khung trên CPU (và GPU nếu có), trả về các khung CPU sau khi đối chiếu.
fn render_indices_cpu_and_gpu(
    tl: &Timeline,
    base: &Path,
    indices: &[u64],
    tag: &str,
) -> Vec<Frame> {
    let mut cpu = open_source(tl, base, &CPU_OPTS).unwrap();
    let mut cpu_frames = Vec::with_capacity(indices.len());
    for &i in indices {
        cpu_frames.push(cpu.render_at(tl.video.fps.frame_time(i), i).unwrap());
    }

    if has_gpu_for_a4() {
        let mut gpu = open_source(tl, base, &GPU_OPTS).unwrap();
        assert_eq!(gpu.backend_name(), "gpu", "{tag}: phải chạy GPU");
        for (pos, &i) in indices.iter().enumerate() {
            let fg = gpu.render_at(tl.video.fps.frame_time(i), i).unwrap();
            assert_frames_match(&cpu_frames[pos], &fg, &format!("{tag} frame={i}"));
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

fn assert_facing(f: &Frame, ax: u32, ay: u32, expect_right: bool, label: &str) {
    let left_px = f.pixel(ax - 5, ay - 10).unwrap();
    let right_px = f.pixel(ax + 4, ay - 10).unwrap();
    if expect_right {
        assert!(
            left_px.r > 190 && left_px.g < 70 && right_px.g > 190 && right_px.r < 70,
            "{label}: kỳ vọng quay PHẢI (trái đỏ, phải xanh), nhận left={left_px:?}, right={right_px:?}"
        );
    } else {
        assert!(
            left_px.g > 190 && left_px.r < 70 && right_px.r > 190 && right_px.g < 70,
            "{label}: kỳ vọng quay TRÁI (trái xanh, phải đỏ), nhận left={left_px:?}, right={right_px:?}"
        );
    }
}

#[test]
fn scene_actor_fade_in_slide_left_va_lop_toan_cuc() {
    let d = TempDir::new("scene_actor_slide");
    save_bg(&d, "bg0.png", 128, 96, Rgba::new(20, 30, 80, 255));
    save_bg(&d, "bg1.png", 128, 96, Rgba::new(20, 80, 30, 255));
    let yellow_rig = write_block_rig(&d, "yellow", 20, YELLOW);
    let magenta_rig = write_block_rig(&d, "magenta", 20, MAGENTA);
    let cyan_rig = write_block_rig(&d, "cyan", 16, CYAN);
    let red_rig = write_block_rig(&d, "red", 20, RED);

    // Slot 0 = [0.0, 1.2], Slot 1 = [0.8, 2.0]; chuyển cảnh slide_left trên [0.8, 1.2], giữa tại t = 1.0 (dịch 64 px).
    let spec = json!({
        "video": { "width": 128, "height": 96, "fps": 10 },
        "scenes": [
            {
                "image": "bg0.png",
                "duration": 1.2,
                "effects": [{ "op": "fade_in", "duration": 0.4 }]
            },
            {
                "image": "bg1.png",
                "duration": 1.2,
                "transition_in": { "type": "slide_left", "duration": 0.4 }
            }
        ],
        "animation": {
            "version": 1,
            "actors": [
                {
                    "id": "s0_yellow",
                    "rig": yellow_rig,
                    "scene": 0,
                    "z": 100,
                    "start": 0.0,
                    "end": 1.2,
                    "path": [[0.0, 96.0, 48.0]]
                },
                {
                    "id": "s0_behind_global",
                    "rig": red_rig,
                    "scene": 0,
                    "z": 100,
                    "start": 0.0,
                    "end": 1.2,
                    "path": [[0.0, 64.0, 20.0]]
                },
                {
                    "id": "s1_magenta",
                    "rig": magenta_rig,
                    "scene": 1,
                    "z": 100,
                    "start": 0.8,
                    "end": 2.0,
                    "path": [[0.8, 32.0, 48.0]]
                },
                {
                    "id": "global_cyan",
                    "rig": cyan_rig,
                    "z": -100,
                    "start": 0.0,
                    "end": 2.0,
                    "path": [[0.0, 64.0, 20.0]]
                }
            ]
        }
    });

    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    let frames = render_indices_cpu_and_gpu(&tl, &d.0, &[0, 2, 5, 10, 15], "scene_slide");

    // t = 0.0s: fade_in từ đen tác động lên nhân vật cảnh 0; nhân vật toàn cục vẫn sáng nguyên.
    let s0_t0 = frames[0].pixel(96, 48).unwrap();
    let g_t0 = frames[0].pixel(64, 20).unwrap();
    assert!(
        s0_t0.r < 15 && s0_t0.g < 15 && s0_t0.b < 15,
        "t=0 cảnh 0 phải đen: {s0_t0:?}"
    );
    assert!(
        g_t0.r < 20 && g_t0.g > 215 && g_t0.b > 225,
        "t=0 toàn cục phải giữ màu cyan: {g_t0:?}"
    );

    // t = 0.2s: giữa fade_in, nhân vật cảnh 0 mờ theo nền (~50%); toàn cục không bị mờ.
    let s0_t2 = frames[1].pixel(96, 48).unwrap();
    let g_t2 = frames[1].pixel(64, 20).unwrap();
    assert!(
        (60..=205).contains(&s0_t2.r) && (50..=190).contains(&s0_t2.g) && s0_t2.b < 25,
        "t=0.2 nhân vật cảnh 0 phải mờ theo fade_in: {s0_t2:?}"
    );
    assert!(
        g_t2.r < 20 && g_t2.g > 215 && g_t2.b > 225,
        "t=0.2 toàn cục không mờ theo cảnh: {g_t2:?}"
    );

    // t = 0.5s: cảnh 0 hết fade_in -> s0 vàng đậm; toàn cục z=-100 vẫn nằm trên s0_behind_global z=100.
    let s0_t5 = frames[2].pixel(96, 48).unwrap();
    let g_t5 = frames[2].pixel(64, 20).unwrap();
    assert!(
        s0_t5.r > 235 && s0_t5.g > 210 && s0_t5.b < 25,
        "t=0.5 s0 phải vàng rõ: {s0_t5:?}"
    );
    assert!(
        g_t5.r < 20 && g_t5.g > 215 && g_t5.b > 225,
        "t=0.5 toàn cục phải đè lên nhóm cảnh: {g_t5:?}"
    );

    // t = 1.0s: giữa slide_left (shift=64 px): s0 trượt từ x=96 sang x=32; s1 trượt vào từ x=32 tới x=96; toàn cục đứng yên.
    let slid_s0 = frames[3].pixel(32, 48).unwrap();
    let slid_s1 = frames[3].pixel(96, 48).unwrap();
    let g_t10 = frames[3].pixel(64, 20).unwrap();
    assert!(
        slid_s0.r > 230 && slid_s0.g > 205 && slid_s0.b < 30,
        "t=1.0 s0 phải trượt sang x=32: {slid_s0:?}"
    );
    assert!(
        slid_s1.r > 215 && slid_s1.g < 50 && slid_s1.b > 195,
        "t=1.0 s1 phải trượt vào x=96: {slid_s1:?}"
    );
    assert!(
        g_t10.r < 20 && g_t10.g > 215 && g_t10.b > 225,
        "t=1.0 toàn cục phải đứng yên tại (64,20): {g_t10:?}"
    );

    // t = 1.5s: cảnh 1 hoàn tất -> s1 ở (32,48), (96,48) là nền xanh đậm, toàn cục vẫn ở (64,20).
    let s1_t15 = frames[4].pixel(32, 48).unwrap();
    let bg1_t15 = frames[4].pixel(96, 48).unwrap();
    let g_t15 = frames[4].pixel(64, 20).unwrap();
    assert!(
        s1_t15.r > 215 && s1_t15.g < 50 && s1_t15.b > 195,
        "t=1.5 s1 ở (32,48): {s1_t15:?}"
    );
    assert!(
        bg1_t15.r < 40 && bg1_t15.g > 60 && bg1_t15.b < 50,
        "t=1.5 không được nhân đôi s0 ở (96,48): {bg1_t15:?}"
    );
    assert!(
        g_t15.r < 20 && g_t15.g > 215 && g_t15.b > 225,
        "t=1.5 toàn cục vẫn đứng yên: {g_t15:?}"
    );
}

#[test]
fn scene_actor_ken_burns_zoom_va_fade_theo_slot_tuyet_doi() {
    let d = TempDir::new("scene_actor_zoom");
    save_bg(&d, "bg0.png", 128, 96, Rgba::new(20, 20, 30, 255));
    save_bg(&d, "bg1.png", 128, 96, Rgba::new(20, 40, 20, 255));
    let yellow_rig = write_block_rig(&d, "yellow", 20, YELLOW);
    let magenta_rig = write_block_rig(&d, "magenta", 20, MAGENTA);
    let cyan_rig = write_block_rig(&d, "cyan", 12, CYAN);

    // Slot 0 = [0.0, 1.2] có ken_burns phóng 1x -> 2x tại tâm;
    // Slot 1 = [0.8, 2.0] chuyển cảnh fade 0.4s, nhân vật cảnh 1 di chuyển theo thời gian tuyệt đối [0.8, 2.0].
    let spec = json!({
        "video": { "width": 128, "height": 96, "fps": 10 },
        "scenes": [
            {
                "image": "bg0.png",
                "duration": 1.2,
                "effects": [{
                    "op": "ken_burns",
                    "start_scale": 1.0,
                    "end_scale": 2.0,
                    "from_x": 0.5,
                    "to_x": 0.5,
                    "from_y": 0.5,
                    "to_y": 0.5
                }]
            },
            {
                "image": "bg1.png",
                "duration": 1.2,
                "transition_in": { "type": "fade", "duration": 0.4 }
            }
        ],
        "animation": {
            "version": 1,
            "actors": [
                {
                    "id": "zoomed_s0",
                    "rig": yellow_rig,
                    "scene": 0,
                    "start": 0.0,
                    "end": 1.2,
                    "path": [[0.0, 64.0, 48.0]]
                },
                {
                    "id": "mover_s1",
                    "rig": magenta_rig,
                    "scene": 1,
                    "start": 0.8,
                    "end": 2.0,
                    "path": [[0.8, 24.0, 48.0], [2.0, 104.0, 48.0]]
                },
                {
                    "id": "global_corner",
                    "rig": cyan_rig,
                    "start": 0.0,
                    "end": 2.0,
                    "path": [[0.0, 16.0, 16.0]]
                }
            ]
        }
    });

    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    let frames = render_indices_cpu_and_gpu(&tl, &d.0, &[0, 7, 10, 14], "scene_zoom");

    let count_px = |f: &Frame, pred: fn(Rgba) -> bool| -> usize {
        (0..f.height())
            .flat_map(|y| (0..f.width()).map(move |x| f.pixel(x, y).unwrap()))
            .filter(|&p| pred(p))
            .count()
    };
    let is_yellow = |p: Rgba| p.r > 200 && p.g > 180 && p.b < 80;
    let is_cyan = |p: Rgba| p.r < 60 && p.g > 180 && p.b > 190;

    // t = 0.0s (scale 1.0) so với t = 0.7s (scale ~1.62): nhân vật cảnh 0 phóng lớn cùng camera, toàn cục giữ nguyên.
    let y0 = count_px(&frames[0], is_yellow);
    let y7 = count_px(&frames[1], is_yellow);
    let c0 = count_px(&frames[0], is_cyan);
    let c7 = count_px(&frames[1], is_cyan);
    assert!(
        (360..=440).contains(&y0),
        "t=0 diện tích vàng ~400 px, nhận {y0}"
    );
    assert!(
        y7 > y0 * 2,
        "t=0.7 ken_burns phải phóng nhân vật cảnh 0 lên hơn 2 lần ({y0} -> {y7})"
    );
    assert!(
        frames[0].pixel(76, 48).unwrap().r < 40,
        "t=0 (76,48) là nền"
    );
    assert!(
        is_yellow(frames[1].pixel(76, 48).unwrap()),
        "t=0.7 (76,48) phải bị phủ bởi nhân vật đã zoom"
    );
    assert!(
        (130..=160).contains(&c0) && (130..=160).contains(&c7),
        "toàn cục không bị zoom ({c0} -> {c7})"
    );

    // t = 1.0s: giữa chuyển cảnh fade [0.8, 1.2], cả hai nhóm cảnh hòa trộn 50%, toàn cục vẫn đậm nguyên.
    let mix_center = frames[2].pixel(64, 48).unwrap();
    let mix_s1 = frames[2].pixel(35, 48).unwrap();
    let g_t10 = frames[2].pixel(16, 16).unwrap();
    assert!(
        (100..=175).contains(&mix_center.r)
            && (100..=170).contains(&mix_center.g)
            && mix_center.b < 45,
        "t=1.0 nhân vật cảnh 0 phải hòa trộn 50% trong fade: {mix_center:?}"
    );
    assert!(
        (95..=165).contains(&mix_s1.r) && mix_s1.g < 55 && (90..=160).contains(&mix_s1.b),
        "t=1.0 nhân vật cảnh 1 phải hòa trộn 50% tại x≈35: {mix_s1:?}"
    );
    assert!(is_cyan(g_t10), "t=1.0 toàn cục vẫn sáng nguyên: {g_t10:?}");

    // t = 1.4s: giữa Slot 1 [0.8, 2.0] theo thời gian tuyệt đối -> mover_s1 đi đúng tới x = 64.
    let s1_mid = frames[3].pixel(64, 48).unwrap();
    let old_pos = frames[3].pixel(35, 48).unwrap();
    assert!(
        s1_mid.r > 220 && s1_mid.g < 50 && s1_mid.b > 200,
        "t=1.4 mover_s1 phải ở (64,48): {s1_mid:?}"
    );
    assert!(
        old_pos.r < 40 && old_pos.b < 40,
        "t=1.4 mover_s1 đã rời (35,48): {old_pos:?}"
    );
    assert!(is_cyan(frames[3].pixel(16, 16).unwrap()));
}

#[test]
fn look_at_uu_tien_lat_ngang_va_nhin_nhau() {
    let d = TempDir::new("scene_actor_look");
    save_bg(&d, "bg.png", 128, 96, Rgba::new(20, 20, 30, 255));
    let dir_rig = write_directional_rig(&d, "dir");

    // `a` đứng cố định ở x=56 với facing="left", look_at="b".
    // `b` hiện diện [0.6, 1.8) với facing="auto", look_at="a": đứng ở x=92 (phải của a), rồi đi sang x=20 (trái của a).
    let spec = json!({
        "video": { "width": 128, "height": 96, "fps": 10 },
        "scenes": [{ "image": "bg.png", "duration": 2.4 }],
        "animation": {
            "version": 1,
            "actors": [
                {
                    "id": "a",
                    "rig": dir_rig,
                    "facing": "left",
                    "look_at": "b",
                    "start": 0.0,
                    "end": 2.4,
                    "path": [[0.0, 56.0, 70.0]]
                },
                {
                    "id": "b",
                    "rig": dir_rig,
                    "facing": "auto",
                    "look_at": "a",
                    "start": 0.6,
                    "end": 1.8,
                    "path": [[0.6, 92.0, 70.0], [1.0, 92.0, 70.0], [1.4, 20.0, 70.0], [1.8, 20.0, 70.0]]
                }
            ]
        }
    });

    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    // Gồm cả tua ngược ở cuối (16 -> 8 -> 2) để bảo đảm hướng lật look_at không phụ thuộc thứ tự phát.
    let indices = [2u64, 8, 16, 20, 16, 8, 2];
    let frames = render_indices_cpu_and_gpu(&tl, &d.0, &indices, "look_at");

    // t = 0.2s: b chưa xuất hiện -> a giữ facing gốc "left".
    assert_facing(&frames[0], 56, 70, false, "t=0.2 a (b chưa hiện)");
    // t = 0.8s: b ở x=92 > 56 -> cả hai nhìn nhau: a lật PHẢI, b lật TRÁI.
    assert_facing(&frames[1], 56, 70, true, "t=0.8 a nhìn b bên phải");
    assert_facing(&frames[1], 92, 70, false, "t=0.8 b nhìn a bên trái");
    // t = 1.6s: b sang x=20 < 56 -> cả hai đảo hướng nhìn nhau: a lật TRÁI, b lật PHẢI (đè hướng đi trái của auto).
    assert_facing(&frames[2], 56, 70, false, "t=1.6 a nhìn b bên trái");
    assert_facing(&frames[2], 20, 70, true, "t=1.6 b nhìn a bên phải");
    // t = 2.0s: b đã kết thúc -> a quay lại facing gốc "left".
    assert_facing(&frames[3], 56, 70, false, "t=2.0 a (b đã hết)");
    // Tua ngược cho kết quả khớp từng khung.
    assert_eq!(frames[4].data(), frames[2].data(), "tua ngược t=1.6");
    assert_eq!(frames[5].data(), frames[1].data(), "tua ngược t=0.8");
    assert_eq!(frames[6].data(), frames[0].data(), "tua ngược t=0.2");
}

#[test]
fn scene_va_look_at_bao_loi_xac_thuc() {
    // Slot 0 = [0.0, 1.2], Slot 1 = [0.8, 2.0] (trừ chuyển cảnh chồng 0.4s).
    let base = json!({
        "video": { "width": 64, "height": 48, "fps": 10 },
        "scenes": [
            { "image": "bg0.png", "duration": 1.2 },
            { "image": "bg1.png", "duration": 1.2, "transition_in": { "type": "fade", "duration": 0.4 } }
        ],
        "animation": {
            "version": 1,
            "actors": [
                {
                    "id": "a",
                    "rig": "rig.json",
                    "scene": 0,
                    "look_at": "b",
                    "start": 0.0,
                    "end": 1.2,
                    "path": [[0.0, 20.0, 24.0]]
                },
                {
                    "id": "b",
                    "rig": "rig.json",
                    "scene": 0,
                    "look_at": "a",
                    "start": 0.0,
                    "end": 1.2,
                    "path": [[0.0, 44.0, 24.0]]
                },
                {
                    "id": "c",
                    "rig": "rig.json",
                    "scene": 1,
                    "start": 0.8,
                    "end": 2.0,
                    "path": [[0.8, 32.0, 24.0]]
                }
            ]
        }
    });

    // Mẫu hợp lệ (đúng biên Slot đã trừ overlap + hai nhân vật look_at nhau) phải vượt qua parse.
    assert!(
        parse(&base.to_string(), &reg()).is_ok(),
        "mẫu A4 hợp lệ phải parse thành công"
    );

    let cases: &[(&str, fn(&mut serde_json::Value))] = &[
        ("scene vượt số cảnh", |v| {
            v["animation"]["actors"][0]["scene"] = json!(2);
        }),
        ("scene âm", |v| {
            v["animation"]["actors"][0]["scene"] = json!(-1);
        }),
        ("scene sai kiểu", |v| {
            v["animation"]["actors"][0]["scene"] = json!("0");
        }),
        ("actor cảnh 0 vượt cuối Slot 0 (1.2s)", |v| {
            v["animation"]["actors"][0]["end"] = json!(1.4);
        }),
        (
            "actor cảnh 1 bắt đầu trước đầu Slot 1 (0.8s)",
            |v| {
                v["animation"]["actors"][2]["start"] = json!(0.5);
                v["animation"]["actors"][2]["path"] = json!([[0.5, 32.0, 24.0]]);
            },
        ),
        (
            "actor cảnh 1 vượt cuối Slot 1 sau trừ overlap (2.0s)",
            |v| {
                v["animation"]["actors"][2]["end"] = json!(2.2);
            },
        ),
        ("look_at id không tồn tại", |v| {
            v["animation"]["actors"][0]["look_at"] = json!("khong_ton_tai");
        }),
        ("look_at rỗng", |v| {
            v["animation"]["actors"][0]["look_at"] = json!("");
        }),
        ("look_at tự trỏ chính mình", |v| {
            v["animation"]["actors"][0]["look_at"] = json!("a");
        }),
    ];

    for (name, mutate) in cases {
        let mut bad = base.clone();
        mutate(&mut bad);
        let errs = parse(&bad.to_string(), &reg())
            .err()
            .unwrap_or_else(|| panic!("trường hợp `{name}` phải bị từ chối khi xác thực"));
        assert!(
            errs.iter()
                .any(|i| i.is_error() && i.path.contains("animation")),
            "trường hợp `{name}` phải báo lỗi thuộc `animation`: {errs:#?}"
        );
    }
}

#[test]
fn scene_static_blur_affects_bound_sprite_but_not_global() {
    let d = TempDir::new("a4_group_blur");
    save_bg(&d, "bg.png", 128, 96, Rgba::new(0, 0, 0, 255));
    let rig = write_block_rig(&d, "square", 20, Rgba::WHITE);
    let spec = json!({
        "video":{"width":128,"height":96,"fps":10},
        "scenes":[{"image":"bg.png","duration":1,"effects":[{"op":"blur","radius":4}]}],
        "animation":{"version":1, "actors":[
            {"id":"local","scene":0,"rig":rig,"start":0,"end":1,"path":[[0,30,50]]},
            {"id":"global","rig":rig,"start":0,"end":1,"path":[[0,90,50]]}
        ]}
    });
    let (tl, _) = load(&spec.to_string(), &d.0, &reg()).unwrap();
    let frames = render_indices_cpu_and_gpu(&tl, &d.0, &[4], "group blur");
    let at = |x| frames[0].pixel(x, 50).unwrap().r;
    assert!(at(19) > 0 && at(20) < 255);
    assert_eq!((at(79), at(80)), (0, 255));
}
