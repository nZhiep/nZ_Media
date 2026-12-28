//! Kiểm thử thực tế `nz_videoio_mf`:
//! 1. Tạo MP4 H.264 + AAC tổng hợp (720p, 60 khung + 2s âm thanh 440Hz), mở lại kiểm tra màu BT.709, âm thanh và seek.
//! 2. Đọc file MP4 thật (nếu tồn tại) -> ghi lại 3 giây đầu -> mở lại kiểm tra A/V sync và đo tốc độ.
//!
//! Chạy: `cargo run --release -p nz_videoio_mf --example test_videoio`

use std::f32::consts::TAU;
use std::path::Path;
use std::time::Instant;

use nz_core::{AudioBuffer, Frame, Rational, Rgba, Time, VideoOptions, VideoReader, VideoWriter, SAMPLE_RATE};
use nz_videoio_mf::{MfVideoReader, MfVideoWriter};

fn main() {
    let out_dir = Path::new("target/samples");
    std::fs::create_dir_all(out_dir).unwrap();

    // --- Test 1: Roundtrip tổng hợp H.264 + AAC ---
    let synth_path = out_dir.join("mf_synth_720p.mp4");
    let fps = Rational::new(30, 1).unwrap();
    let opts = VideoOptions {
        width: 1280,
        height: 720,
        fps,
        video_bitrate_kbps: 4000,
        audio_bitrate_kbps: 128,
    };

    let t0 = Instant::now();
    let mut writer: Box<dyn VideoWriter> = Box::new(MfVideoWriter::create(&synth_path, opts, true).unwrap());
    let bars = [
        Rgba::new(220, 40, 40, 255),
        Rgba::new(40, 200, 80, 255),
        Rgba::new(40, 110, 230, 255),
        Rgba::new(255, 215, 0, 255),
    ];

    // Xen kẽ video + âm thanh (1 khung hình + 1600 mẫu = 1/30s) để tránh kẹt bộ đệm muxer MP4
    let samples_per_video_frame = (SAMPLE_RATE / 30) as usize;
    let mut sample_cursor = 0usize;
    for i in 0..60u64 {
        let mut f = Frame::filled(1280, 720, bars[(i as usize / 15) % bars.len()]).unwrap();
        f.pts = fps.frame_time(i);
        writer.write_frame(&f).unwrap();

        let mut stereo = Vec::with_capacity(samples_per_video_frame * 2);
        for _ in 0..samples_per_video_frame {
            let s = (TAU * 440.0 * sample_cursor as f32 / SAMPLE_RATE as f32).sin() * 0.25;
            stereo.push(s);
            stereo.push(s);
            sample_cursor += 1;
        }
        let chunk = AudioBuffer::from_interleaved(stereo).unwrap();
        writer.write_audio(&chunk).unwrap();
    }
    writer.finish().unwrap();
    let enc_ms = t0.elapsed().as_secs_f64() * 1000.0;
    println!(
        "[Test 1 - Synth 720p] Ghi 60 khung + 2s AAC xong trong {enc_ms:.1} ms ({:.1} fps), kích thước {} KB",
        60_000.0 / enc_ms,
        std::fs::metadata(&synth_path).unwrap().len() / 1024
    );

    // Đọc lại, kiểm tra màu BT.709, âm thanh & seek
    let mut reader = MfVideoReader::open(&synth_path).unwrap();
    println!(
        "[Test 1 - Readback] info={:?}, matrix={:?}, range={:?}",
        reader.info(),
        reader.color_matrix(),
        reader.nominal_range()
    );
    let mut count = 0usize;
    let mut last_pts = Time::ZERO;
    let mut first_pixel = None;
    while let Some(f) = reader.read_frame().unwrap() {
        if first_pixel.is_none() {
            first_pixel = f.pixel(640, 360);
        }
        assert!(f.pts >= last_pts, "PTS không đơn điệu");
        last_pts = f.pts;
        count += 1;
    }
    let p0 = first_pixel.unwrap();
    println!(
        "[Test 1 - Color check] khung 0 gốc (220,40,40) -> đọc lại ({},{},{}), tổng {} khung, last_pts={:.3}s",
        p0.r,
        p0.g,
        p0.b,
        count,
        last_pts.as_secs_f64()
    );
    assert!((p0.r as i32 - 220).abs() <= 12 && (p0.g as i32 - 40).abs() <= 12 && (p0.b as i32 - 40).abs() <= 12);

    let mut total_aud = 0usize;
    while let Some(a) = reader.read_audio(8192).unwrap() {
        total_aud += a.frames();
    }
    let aud_sec = total_aud as f64 / SAMPLE_RATE as f64;
    println!("[Test 1 - Audio check] đọc lại {total_aud} khung âm thanh ({aud_sec:.3}s)");
    assert!(aud_sec > 1.8 && aud_sec < 2.2);

    // Test Seek tới 1.0s
    reader.seek(Time::from_secs_f64(1.0)).unwrap();
    let f_seek = reader.read_frame().unwrap().expect("seek 1.0s phải đọc được khung");
    println!("[Test 1 - Seek check] seek(1.0s) -> pts={:.3}s", f_seek.pts.as_secs_f64());

    // --- Test 2: File MP4 thật từ thư mục video của người dùng ---
    let real_path = Path::new(r"C:\nZ\MươnXac\Video\muonXac_ComicVideo.mp4");
    if real_path.exists() {
        let mut r = MfVideoReader::open(real_path).unwrap();
        let info = r.info().clone();
        println!(
            "[Test 2 - Real MP4] {}x{} @ {}/{} fps, dur={:.2}s, has_audio={}, matrix={:?}, range={:?}",
            info.width,
            info.height,
            info.fps.num,
            info.fps.den,
            info.duration.as_secs_f64(),
            info.has_audio,
            r.color_matrix(),
            r.nominal_range()
        );

        let reenc_path = out_dir.join("mf_real_3s_reencode.mp4");
        let w_opts = VideoOptions {
            width: info.width,
            height: info.height,
            fps: info.fps,
            video_bitrate_kbps: 6000,
            audio_bitrate_kbps: 128,
        };
        let t_real = Instant::now();
        let mut w: Box<dyn VideoWriter> = Box::new(MfVideoWriter::create(&reenc_path, w_opts, info.has_audio).unwrap());

        let mut v_cnt = 0usize;
        let mut a_written = 0usize;
        while v_cnt < 90 {
            match r.read_frame().unwrap() {
                Some(f) => {
                    let v_pts = f.pts;
                    w.write_frame(&f).unwrap();
                    v_cnt += 1;
                    if info.has_audio {
                        let target = AudioBuffer::frame_at(v_pts);
                        while a_written < target {
                            let want = (target - a_written).min(4800);
                            match r.read_audio(want).unwrap() {
                                Some(a) => {
                                    a_written += a.frames();
                                    w.write_audio(&a).unwrap();
                                }
                                None => break,
                            }
                        }
                    }
                }
                None => break,
            }
        }
        w.finish().unwrap();
        let elapsed_ms = t_real.elapsed().as_secs_f64() * 1000.0;

        // Mở lại kiểm tra đồng bộ A/V
        let mut verify = MfVideoReader::open(&reenc_path).unwrap();
        let mut v2 = 0usize;
        let mut last2 = Time::ZERO;
        while let Some(f) = verify.read_frame().unwrap() {
            last2 = f.pts;
            v2 += 1;
        }
        let mut a2 = 0usize;
        while let Some(a) = verify.read_audio(8192).unwrap() {
            a2 += a.frames();
        }
        let drift_ms = ((last2.as_secs_f64() - (a2 as f64 / SAMPLE_RATE as f64)) * 1000.0).abs();
        println!(
            "[Test 2 - Real MP4 OK] decode+encode {v_cnt} khung ({}x{}) trong {elapsed_ms:.1} ms ({:.1} fps). Verify: {v2} khung ({:.3}s) vs audio {:.3}s (chênh A/V: {drift_ms:.1} ms). File: {}",
            info.width,
            info.height,
            v_cnt as f64 * 1000.0 / elapsed_ms,
            last2.as_secs_f64(),
            a2 as f64 / SAMPLE_RATE as f64,
            reenc_path.display()
        );
    }
}
