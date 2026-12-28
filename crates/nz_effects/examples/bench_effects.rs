//! Benchmark 1080p và xuất ảnh mẫu cho từng hiệu ứng của `nz_effects`.
//! Chạy: `cargo run --release -p nz_effects --example bench_effects`

use std::fs;
use std::path::PathBuf;
use std::time::Instant;

use nz_core::{Ctx, Filter, Frame, Rational, Rgba, Time};
use nz_effects::{
    CameraShake, CrossFade, Easing, FadeToColor, GlitchTransition, KenBurns, SlideDirection,
    SlideTransition, Transition, ZoomDirection, ZoomTransition,
};
use nz_image::save_png;

fn make_scene_a(w: u32, h: u32) -> Frame {
    let mut f = Frame::new(w, h).unwrap();
    for y in 0..h {
        let row = f.row_mut(y);
        for x in 0..w {
            let i = x as usize * 4;
            let checker = ((x / 60) + (y / 60)).is_multiple_of(2);
            row[i] = if checker { 230 } else { 40 };
            row[i + 1] = ((y * 180) / h) as u8;
            row[i + 2] = 60;
            row[i + 3] = 255;
        }
    }
    f
}

fn make_scene_b(w: u32, h: u32) -> Frame {
    let mut f = Frame::new(w, h).unwrap();
    for y in 0..h {
        let row = f.row_mut(y);
        for x in 0..w {
            let i = x as usize * 4;
            let stripes = (x / 40).is_multiple_of(2);
            row[i] = 30;
            row[i + 1] = if stripes { 190 } else { 70 };
            row[i + 2] = 240;
            row[i + 3] = 255;
        }
    }
    f
}

fn bench(name: &str, iters: usize, mut f: impl FnMut()) {
    f();
    let t0 = Instant::now();
    for _ in 0..iters {
        f();
    }
    let ms = t0.elapsed().as_secs_f64() * 1000.0 / iters as f64;
    println!("{name:<28} {ms:8.2} ms/frame");
}

fn main() {
    let out_dir = PathBuf::from("target/samples");
    fs::create_dir_all(&out_dir).unwrap();

    let a = make_scene_a(1080, 1920);
    let b = make_scene_b(1080, 1920);
    let ctx_mid = Ctx {
        time: Time::from_secs_f64(0.5),
        frame_index: 15,
        fps: Rational::new(30, 1).unwrap(),
    };

    let fade = CrossFade { easing: Easing::EaseInOut };
    let slide = SlideTransition::new(SlideDirection::Left);
    let zoom = ZoomTransition::new(ZoomDirection::In, 1.8).unwrap();
    let glitch = GlitchTransition::new(0.85, 24, 777).unwrap();
    let kb = KenBurns::zoom_in(Time::ZERO, Time::from_secs_f64(1.0), 1.35).unwrap();
    let shake = CameraShake::impact(Time::ZERO, Time::from_secs_f64(1.0), 22.0).unwrap();
    let fade_out = FadeToColor::fade_out(Time::ZERO, Time::from_secs_f64(1.0), Rgba::BLACK).unwrap();

    // Xuất ảnh mẫu 640x360 cho mỗi hiệu ứng
    let sa = make_scene_a(640, 360);
    let sb = make_scene_b(640, 360);
    save_png(&fade.blend(&sa, &sb, 0.5).unwrap(), out_dir.join("fx_fade.png")).unwrap();
    save_png(&slide.blend(&sa, &sb, 0.5).unwrap(), out_dir.join("fx_slide.png")).unwrap();
    save_png(&zoom.blend(&sa, &sb, 0.5).unwrap(), out_dir.join("fx_zoom.png")).unwrap();
    save_png(&glitch.blend(&sa, &sb, 0.5).unwrap(), out_dir.join("fx_glitch.png")).unwrap();
    let mut kb_s = sa.clone();
    kb.apply(&mut kb_s, &ctx_mid).unwrap();
    save_png(&kb_s, out_dir.join("fx_ken_burns.png")).unwrap();
    let mut sh_s = sa.clone();
    shake.apply(&mut sh_s, &ctx_mid).unwrap();
    save_png(&sh_s, out_dir.join("fx_camera_shake.png")).unwrap();
    println!("Đã xuất 6 ảnh mẫu hiệu ứng vào target/samples/fx_*.png");

    println!("=== nz_effects benchmark 1080x1920 (CPU rayon) ===");
    bench("transition fade", 10, || {
        let _ = fade.blend(&a, &b, 0.5).unwrap();
    });
    bench("transition slide", 10, || {
        let _ = slide.blend(&a, &b, 0.5).unwrap();
    });
    bench("transition zoom", 5, || {
        let _ = zoom.blend(&a, &b, 0.5).unwrap();
    });
    bench("transition glitch", 10, || {
        let _ = glitch.blend(&a, &b, 0.5).unwrap();
    });
    bench("ken_burns", 10, || {
        let mut f = a.clone();
        kb.apply(&mut f, &ctx_mid).unwrap();
    });
    bench("camera_shake", 10, || {
        let mut f = a.clone();
        shake.apply(&mut f, &ctx_mid).unwrap();
    });
    bench("fade_to_color", 10, || {
        let mut f = a.clone();
        fade_out.apply(&mut f, &ctx_mid).unwrap();
    });
}
