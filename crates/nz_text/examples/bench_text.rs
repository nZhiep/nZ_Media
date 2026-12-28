//! Benchmark 1080p và xuất ảnh mẫu kiểm tra dấu tiếng Việt trên 3 font.
//! Chạy: `cargo run --release -p nz_text --example bench_text`

use std::fs;
use std::path::PathBuf;
use std::time::Instant;

use nz_core::{Anchor, Backdrop, Ctx, Filter, Frame, Placement, Rational, Rgba, Shadow, Stroke, TextLayer, Time};
use nz_image::save_png;
use nz_text::{parse_srt, srt_to_layers, TextOverlay};

fn bench(name: &str, iters: usize, mut f: impl FnMut()) {
    f();
    let t0 = Instant::now();
    for _ in 0..iters {
        f();
    }
    let ms = t0.elapsed().as_secs_f64() * 1000.0 / iters as f64;
    println!("{name:<32} {ms:8.2} ms/frame");
}

fn main() {
    let out_dir = PathBuf::from("target/samples");
    fs::create_dir_all(&out_dir).unwrap();

    // 1. Xuất ảnh kiểm chứng dấu ghép tiếng Việt (ế, ộ, ử, ữ, ậ, ệ, ổ, ừ) trên 3 font
    let fonts = [
        ("Arial Bold", r"C:\Windows\Fonts\arialbd.ttf", 0.20),
        ("Calibri Bold", r"C:\Windows\Fonts\calibrib.ttf", 0.50),
        ("Consolas Bold", r"C:\Windows\Fonts\consolab.ttf", 0.80),
    ];

    let mut sample = Frame::filled(1920, 1080, Rgba::new(22, 26, 38, 255)).unwrap();
    let ctx0 = Ctx {
        time: Time::ZERO,
        frame_index: 0,
        fps: Rational::new(30, 1).unwrap(),
    };

    let mut sample_layers = Vec::new();
    for (label, path, y) in fonts {
        let mut l = TextLayer::new(
            format!("{label}: Tiếng Việt chuẩn dấu — ế ộ ử ữ ậ ệ ổ ừ — Đêm mưa quán ức"),
            path,
            44.0,
        );
        l.placement = Placement {
            x: 0.5,
            y,
            anchor: Anchor::Center,
            max_width: Some(0.92),
        };
        l.stroke = Some(Stroke { width_px: 3.0, color: Rgba::BLACK });
        l.shadow = Some(Shadow {
            dx_px: 4.0,
            dy_px: 4.0,
            blur_px: 5.0,
            color: Rgba::new(0, 0, 0, 190),
        });
        l.backdrop = Some(Backdrop {
            color: Rgba::new(10, 12, 20, 165),
            padding_px: 18.0,
            radius_px: 16.0,
        });
        sample_layers.push(l);
    }

    let overlay_fonts = TextOverlay::new(sample_layers);
    overlay_fonts.apply(&mut sample, &ctx0).unwrap();
    let sample_path = out_dir.join("vietnamese_3fonts_1080p.png");
    save_png(&sample, &sample_path).unwrap();
    println!("Đã xuất ảnh mẫu 3 font: {}", sample_path.display());

    // 2. Xuất ảnh mẫu karaoke SRT
    let srt = "1\n00:00:00,000 --> 00:00:04,000\nNếu chỉ sau một đêm mưa,\ncả gia đình bị thiêu trụi trong oan ức.\n";
    let cues = parse_srt(srt).unwrap();
    let mut tmpl = TextLayer::new("", r"C:\Windows\Fonts\arialbd.ttf", 56.0);
    tmpl.highlight = Some(Rgba::from_hex("#FFD700").unwrap());
    tmpl.placement = Placement {
        x: 0.5,
        y: 0.86,
        anchor: Anchor::BottomCenter,
        max_width: Some(0.85),
    };
    tmpl.stroke = Some(Stroke { width_px: 4.0, color: Rgba::BLACK });
    tmpl.shadow = Some(Shadow {
        dx_px: 3.0,
        dy_px: 4.0,
        blur_px: 4.0,
        color: Rgba::new(0, 0, 0, 200),
    });
    tmpl.backdrop = Some(Backdrop {
        color: Rgba::new(0, 0, 0, 150),
        padding_px: 18.0,
        radius_px: 16.0,
    });
    let karaoke_layers = srt_to_layers(&cues, &tmpl);
    let overlay_karaoke = TextOverlay::new(karaoke_layers);

    let ctx_mid = Ctx {
        time: Time::from_secs_f64(1.8),
        frame_index: 54,
        fps: Rational::new(30, 1).unwrap(),
    };
    let mut k_frame = Frame::filled(1920, 1080, Rgba::new(30, 42, 60, 255)).unwrap();
    overlay_karaoke.apply(&mut k_frame, &ctx_mid).unwrap();
    let k_path = out_dir.join("vietnamese_karaoke_1080p.png");
    save_png(&k_frame, &k_path).unwrap();
    println!("Đã xuất ảnh mẫu karaoke: {}", k_path.display());

    // 3. Benchmark 1080p
    println!("=== nz_text benchmark 1920x1080 (CPU) ===");
    let base = Frame::filled(1920, 1080, Rgba::new(24, 24, 28, 255)).unwrap();

    let mut plain_layer = TextLayer::new(
        "Nếu chỉ sau một đêm mưa, cả gia đình bị thiêu trụi trong oan ức.",
        r"C:\Windows\Fonts\arialbd.ttf",
        54.0,
    );
    plain_layer.placement = Placement {
        x: 0.5,
        y: 0.86,
        anchor: Anchor::BottomCenter,
        max_width: Some(0.85),
    };
    let plain_overlay = TextOverlay::single(plain_layer);

    bench("plain text 1080p", 20, || {
        let mut f = base.clone();
        plain_overlay.apply(&mut f, &ctx0).unwrap();
    });

    bench("karaoke+stroke+shadow+box 1080p", 10, || {
        let mut f = base.clone();
        overlay_karaoke.apply(&mut f, &ctx_mid).unwrap();
    });

    bench("3 fonts full effects 1080p", 5, || {
        let mut f = base.clone();
        overlay_fonts.apply(&mut f, &ctx0).unwrap();
    });
}
