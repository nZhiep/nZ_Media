//! Benchmark 1080p cho các bộ lọc của `nz_image` (in ra ms/frame).
//! Chạy: `cargo run --release -p nz_image --example bench_image`

use std::time::Instant;

use nz_core::{Ctx, Filter, Frame, FrameTransform, Rational, Rgba, Time};
use nz_image::{
    decode_image, encode_jpeg, encode_png, BackgroundMode, BorderFrame, ColorAdjust, ColorPreset,
    CropFocus, CropRatio, FitCanvas, GaussianBlur, Lut3D, ResizeLanczos, RoundedCorners, Sharpen,
    Vignette,
};

fn make_gradient_1080p() -> Frame {
    let mut f = Frame::new(1920, 1080).unwrap();
    for y in 0..1080u32 {
        let row = f.row_mut(y);
        for x in 0..1920u32 {
            let i = x as usize * 4;
            row[i] = ((x * 255) / 1920) as u8;
            row[i + 1] = ((y * 255) / 1080) as u8;
            row[i + 2] = (((x + y) * 255) / 3000) as u8;
            row[i + 3] = 255;
        }
    }
    f
}

fn bench(name: &str, iters: usize, mut f: impl FnMut()) {
    f(); // warmup
    let t0 = Instant::now();
    for _ in 0..iters {
        f();
    }
    let ms = t0.elapsed().as_secs_f64() * 1000.0 / iters as f64;
    println!("{name:<28} {ms:8.2} ms/frame");
}

fn main() {
    let base = make_gradient_1080p();
    let ctx = Ctx {
        time: Time::ZERO,
        frame_index: 0,
        fps: Rational::new(30, 1).unwrap(),
    };

    println!("=== nz_image benchmark 1920x1080 (CPU rayon) ===");

    let png_bytes = encode_png(&base).unwrap();
    let jpg_bytes = encode_jpeg(&base, 90).unwrap();
    bench("encode_png", 3, || {
        let _ = encode_png(&base).unwrap();
    });
    bench("decode_png", 3, || {
        let _ = decode_image(&png_bytes).unwrap();
    });
    bench("encode_jpeg (q90)", 5, || {
        let _ = encode_jpeg(&base, 90).unwrap();
    });
    bench("decode_jpeg", 5, || {
        let _ = decode_image(&jpg_bytes).unwrap();
    });

    let crop = CropRatio::vertical_9_16(CropFocus::Center);
    bench("crop_ratio 9:16", 10, || {
        let _ = crop.apply(&base, &ctx).unwrap();
    });

    let resize = ResizeLanczos::new(1080, 1920).unwrap();
    let cropped = crop.apply(&base, &ctx).unwrap();
    bench("resize_lanczos -> 1080x1920", 5, || {
        let _ = resize.apply(&cropped, &ctx).unwrap();
    });

    let color = ColorAdjust {
        brightness: 0.05,
        contrast: 0.15,
        saturation: 1.25,
        gamma: 0.95,
        temperature: 0.1,
    };
    bench("color_adjust", 10, || {
        let mut tmp = base.clone();
        color.apply(&mut tmp, &ctx).unwrap();
    });

    let lut = Lut3D::identity(33).unwrap();
    bench("lut_3d (33^3)", 5, || {
        let mut tmp = base.clone();
        lut.apply(&mut tmp, &ctx).unwrap();
    });

    let sharpen = Sharpen::new(0.5, 1.2, 4).unwrap();
    bench("sharpen (unsharp)", 5, || {
        let mut tmp = base.clone();
        sharpen.apply(&mut tmp, &ctx).unwrap();
    });

    bench("preset comic_vibrant", 5, || {
        let mut tmp = base.clone();
        ColorPreset::ComicVibrant.apply(&mut tmp, &ctx).unwrap();
    });

    let vig = Vignette::new(0.6, 0.5).unwrap();
    bench("vignette", 10, || {
        let mut tmp = base.clone();
        vig.apply(&mut tmp, &ctx).unwrap();
    });

    let rc = RoundedCorners::new(48.0).unwrap();
    bench("rounded_corners", 10, || {
        let mut tmp = base.clone();
        rc.apply(&mut tmp, &ctx).unwrap();
    });

    let border = BorderFrame::new(12.0, Rgba::WHITE, 32.0).unwrap();
    bench("border_frame", 10, || {
        let mut tmp = base.clone();
        border.apply(&mut tmp, &ctx).unwrap();
    });

    let blur = GaussianBlur::new(16.0).unwrap();
    bench("gaussian_blur (r=16)", 5, || {
        let mut tmp = base.clone();
        blur.apply(&mut tmp, &ctx).unwrap();
    });

    let fit = FitCanvas::new(
        1080,
        1920,
        BackgroundMode::BlurredBackdrop { blur_radius: 24.0, dim: 0.35 },
    )
    .unwrap();
    bench("fit_canvas blurred 9:16", 3, || {
        let _ = fit.apply(&base, &ctx).unwrap();
    });
}
