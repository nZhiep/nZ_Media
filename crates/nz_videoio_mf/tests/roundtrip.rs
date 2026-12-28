//! Test tích hợp tự đủ cho `nz_videoio_mf` (không phụ thuộc file ngoài):
//! - Roundtrip H.264 + AAC: màu BT.709, số khung, pts đơn điệu, âm thanh 48kHz stereo, seek.
//! - Video VFR: giữ đúng pts biến thiên.
//! - Quên `finish()` (Drop): tự cứu file MP4 bằng best-effort Finalize(), mở lại đọc được đủ khung.
//! - Từ chối kích thước lẻ & định dạng ngoài MP4.

#![cfg(windows)]

use std::f32::consts::TAU;
use std::path::PathBuf;
use std::sync::Arc;

use nz_core::{
    AudioBuffer, Error, Frame, Rational, Rgba, Time, VideoOptions, VideoReader, VideoWriter,
    SAMPLE_RATE,
};
use nz_gpu_d3d11::{GpuContext, GpuOptions};
use nz_videoio_mf::{ColorMatrix, HardwareMode, MfVideoReader, MfVideoWriter};

struct TempFile(PathBuf);

impl TempFile {
    fn new(name: &str) -> Self {
        let p = std::env::temp_dir().join(format!("nz_videoio_mf_{}_{name}", std::process::id()));
        let _ = std::fs::remove_file(&p);
        Self(p)
    }
}

impl Drop for TempFile {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}

#[test]
fn roundtrip_h264_aac_color_pts_audio_and_seek() {
    let tmp = TempFile::new("roundtrip.mp4");
    let fps = Rational::new(30, 1).unwrap();
    let opts = VideoOptions {
        width: 1280,
        height: 720,
        fps,
        video_bitrate_kbps: 2500,
        audio_bitrate_kbps: 128,
    };

    let bars = [
        Rgba::new(220, 40, 40, 255),
        Rgba::new(40, 200, 80, 255),
        Rgba::new(255, 215, 0, 255),
    ];

    let mut writer: Box<dyn VideoWriter> =
        Box::new(MfVideoWriter::create(&tmp.0, opts, true).unwrap());
    let samples_per_frame = (SAMPLE_RATE / 30) as usize;
    let mut cursor = 0usize;

    for i in 0..45u64 {
        let mut frame = Frame::filled(1280, 720, bars[(i as usize / 15) % bars.len()]).unwrap();
        frame.pts = fps.frame_time(i);
        writer.write_frame(&frame).unwrap();

        let mut stereo = Vec::with_capacity(samples_per_frame * 2);
        for _ in 0..samples_per_frame {
            let s = (TAU * 440.0 * cursor as f32 / SAMPLE_RATE as f32).sin() * 0.25;
            stereo.push(s);
            stereo.push(s);
            cursor += 1;
        }
        writer
            .write_audio(&AudioBuffer::from_interleaved(stereo).unwrap())
            .unwrap();
    }
    writer.finish().unwrap();

    // Xác minh file MP4 xuất ra (kể cả CPU SW MFT) có gắn box `colr` (nclx BT.709 limited)
    let mp4_bytes = std::fs::read(&tmp.0).unwrap();
    let expected_colr: &[u8] = b"colrnclx\x00\x01\x00\x01\x00\x01\x00";
    assert!(
        mp4_bytes.windows(expected_colr.len()).any(|w| w == expected_colr),
        "MP4 CPU phải có box `colr` (nclx BT.709 limited) để FFmpeg/trình duyệt không đoán nhầm BT.601"
    );

    let mut reader = MfVideoReader::open(&tmp.0).unwrap();
    assert_eq!(reader.info().width, 1280);
    assert_eq!(reader.info().height, 720);
    assert!(reader.info().has_audio);
    assert!(reader.info().duration.as_secs_f64() > 1.3);
    assert_eq!(reader.color_matrix(), ColorMatrix::Bt709);

    let mut frame_count = 0usize;
    let mut prev_pts = Time::from_micros(-1);
    let mut first_px = None;
    while let Some(f) = reader.read_frame().unwrap() {
        assert_eq!((f.width(), f.height()), (1280, 720));
        assert!(f.pts > prev_pts, "PTS không tăng dần: {:?} <= {:?}", f.pts, prev_pts);
        prev_pts = f.pts;
        if first_px.is_none() {
            first_px = f.pixel(640, 360);
        }
        frame_count += 1;
    }
    assert_eq!(frame_count, 45);
    let p = first_px.unwrap();
    assert!(
        (p.r as i32 - 220).abs() <= 14
            && (p.g as i32 - 40).abs() <= 14
            && (p.b as i32 - 40).abs() <= 14,
        "màu BT.709 bị lệch: {p:?}"
    );

    let mut total_audio_frames = 0usize;
    let mut peak = 0.0f32;
    while let Some(a) = reader.read_audio(4096).unwrap() {
        total_audio_frames += a.frames();
        peak = peak.max(a.peak());
    }
    let aud_s = total_audio_frames as f64 / SAMPLE_RATE as f64;
    assert!((1.3..=1.7).contains(&aud_s), "độ dài âm thanh sai: {aud_s:.3}s");
    assert!(peak > 0.05, "âm thanh bị mất tín hiệu (peak={peak})");

    // Kiểm tra seek
    reader.seek(Time::from_secs_f64(0.8)).unwrap();
    let f_seek = reader.read_frame().unwrap().expect("seek(0.8s) phải đọc được khung");
    assert!(
        f_seek.pts.as_secs_f64() <= 1.0,
        "seek(0.8s) nhảy quá xa: {:.3}s",
        f_seek.pts.as_secs_f64()
    );
}

#[test]
fn roundtrip_vfr_preserves_variable_pts() {
    let tmp = TempFile::new("vfr.mp4");
    let opts = VideoOptions {
        width: 320,
        height: 240,
        fps: Rational::new(30, 1).unwrap(),
        video_bitrate_kbps: 1000,
        audio_bitrate_kbps: 128,
    };

    // Các khoảng cách VFR biến thiên (33ms, 80ms, 40ms, 120ms, ...)
    let expected_ms: [i64; 12] = [0, 33, 113, 153, 273, 310, 410, 460, 580, 620, 750, 820];
    let mut writer: Box<dyn VideoWriter> =
        Box::new(MfVideoWriter::create(&tmp.0, opts, false).unwrap());
    for (i, &ms) in expected_ms.iter().enumerate() {
        let c = Rgba::new(((i * 20) % 255) as u8, 120, 200, 255);
        let mut f = Frame::filled(320, 240, c).unwrap();
        f.pts = Time::from_micros(ms * 1000);
        writer.write_frame(&f).unwrap();
    }
    writer.finish().unwrap();

    // Xác minh file MP4 xuất ra (kể cả CPU SW MFT) có gắn box `colr` (nclx BT.709 limited)
    let mp4_bytes = std::fs::read(&tmp.0).unwrap();
    let expected_colr: &[u8] = b"colrnclx\x00\x01\x00\x01\x00\x01\x00";
    assert!(
        mp4_bytes.windows(expected_colr.len()).any(|w| w == expected_colr),
        "MP4 CPU phải có box `colr` (nclx BT.709 limited) để FFmpeg/trình duyệt không đoán nhầm BT.601"
    );

    let mut reader = MfVideoReader::open(&tmp.0).unwrap();
    let mut got_ms = Vec::new();
    while let Some(f) = reader.read_frame().unwrap() {
        got_ms.push(f.pts.micros() / 1000);
    }
    assert_eq!(got_ms.len(), expected_ms.len());
    for (&exp, &got) in expected_ms.iter().zip(&got_ms) {
        assert!((exp - got).abs() <= 5, "VFR pts lệch: kỳ vọng {exp}ms, nhận {got}ms");
    }
}

#[test]
fn drop_without_finish_auto_finalizes_readable_mp4() {
    let tmp = TempFile::new("drop_rescue.mp4");
    let fps = Rational::new(30, 1).unwrap();
    let opts = VideoOptions {
        width: 320,
        height: 240,
        fps,
        video_bitrate_kbps: 1000,
        audio_bitrate_kbps: 128,
    };

    {
        let mut writer = MfVideoWriter::create(&tmp.0, opts, false).unwrap();
        for i in 0..10u64 {
            let mut f = Frame::filled(320, 240, Rgba::new(50, 160, 240, 255)).unwrap();
            f.pts = fps.frame_time(i);
            writer.write_frame(&f).unwrap();
        }
        // Cố tình KHÔNG gọi finish() — kiểm tra Drop tự gọi Finalize() best-effort.
    }

    let mut reader = MfVideoReader::open(&tmp.0).expect("file sau Drop phải mở được không hỏng 0xC00D36C4");
    let mut count = 0usize;
    while reader.read_frame().unwrap().is_some() {
        count += 1;
    }
    assert_eq!(count, 10);
}

#[test]
fn rejects_odd_dimensions_and_unsupported_extensions() {
    let bad_ext = TempFile::new("bad.avi");
    let opts = VideoOptions {
        width: 320,
        height: 240,
        fps: Rational::new(30, 1).unwrap(),
        video_bitrate_kbps: 1000,
        audio_bitrate_kbps: 128,
    };
    assert!(matches!(
        MfVideoWriter::create(&bad_ext.0, opts.clone(), false),
        Err(Error::Unsupported(_))
    ));

    let odd_mp4 = TempFile::new("odd.mp4");
    let odd_opts = VideoOptions { width: 321, ..opts };
    assert!(matches!(
        MfVideoWriter::create(&odd_mp4.0, odd_opts, false),
        Err(Error::InvalidArg { .. })
    ));
}

#[test]
fn roundtrip_gpu_hw_encode_and_decode_zero_copy_av_sync() {
    let Ok(ctx) = GpuContext::new(GpuOptions::default()) else {
        eprintln!("[skip test GPU] không có GPU D3D11");
        return;
    };
    let gpu = Arc::new(ctx);
    let tmp = TempFile::new("gpu_roundtrip.mp4");
    let fps = Rational::new(30, 1).unwrap();
    let opts = VideoOptions {
        width: 1080,
        height: 1920,
        fps,
        video_bitrate_kbps: 8000,
        audio_bitrate_kbps: 128,
    };

    let bars = [
        Rgba::new(220, 40, 40, 255),
        Rgba::new(40, 200, 80, 255),
        Rgba::new(255, 215, 0, 255),
    ];

    let mut writer =
        MfVideoWriter::create_with_gpu(&tmp.0, opts, true, Some(Arc::clone(&gpu)), HardwareMode::Auto)
            .unwrap();
    eprintln!(
        "[roundtrip GPU] writer hw={}, mft=\"{}\", warnings={:?}",
        writer.is_hardware(),
        writer.encoder_mft_name(),
        writer.warnings()
    );

    let g_bars: Vec<_> = bars
        .iter()
        .map(|&c| gpu.upload(&Frame::filled(1080, 1920, c).unwrap()).unwrap())
        .collect();

    let samples_per_frame = (SAMPLE_RATE / 30) as usize;
    let mut cursor = 0usize;
    for i in 0..45u64 {
        let pts = fps.frame_time(i);
        writer
            .write_gpu_frame(&g_bars[(i as usize / 15) % g_bars.len()], pts)
            .unwrap();

        let mut stereo = Vec::with_capacity(samples_per_frame * 2);
        for _ in 0..samples_per_frame {
            let s = (TAU * 440.0 * cursor as f32 / SAMPLE_RATE as f32).sin() * 0.25;
            stereo.push(s);
            stereo.push(s);
            cursor += 1;
        }
        writer
            .write_audio(&AudioBuffer::from_interleaved(stereo).unwrap())
            .unwrap();
    }
    Box::new(writer).finish().unwrap();

    // Xác minh file MP4 phần cứng (NVENC) cũng có đầy đủ box `colr` (nclx BT.709 limited)
    let mp4_bytes = std::fs::read(&tmp.0).unwrap();
    let expected_colr: &[u8] = b"colrnclx\x00\x01\x00\x01\x00\x01\x00";
    assert!(
        mp4_bytes.windows(expected_colr.len()).any(|w| w == expected_colr),
        "MP4 GPU phải có box `colr` (nclx BT.709 limited)"
    );

    // Đọc lại bằng đường giải mã phần cứng zero-copy (read_frame_gpu)
    let mut reader =
        MfVideoReader::open_with_gpu(&tmp.0, Some(Arc::clone(&gpu)), HardwareMode::Auto).unwrap();
    assert_eq!(reader.info().width, 1080);
    assert_eq!(reader.info().height, 1920);
    assert!(reader.info().has_audio);

    let mut count = 0usize;
    let mut prev_pts = Time::from_micros(-1);
    let mut first_px = None;
    while let Some((g_img, pts)) = reader.read_frame_gpu().unwrap() {
        assert_eq!((g_img.width(), g_img.height()), (1080, 1920));
        assert!(pts > prev_pts, "PTS GPU không tăng dần: {pts:?} <= {prev_pts:?}");
        prev_pts = pts;
        if first_px.is_none() {
            let f0 = gpu.download(&g_img).unwrap();
            first_px = f0.pixel(540, 960);
        }
        count += 1;
    }
    assert_eq!(count, 45);
    let p = first_px.unwrap();
    assert!(
        (p.r as i32 - 220).abs() <= 14
            && (p.g as i32 - 40).abs() <= 14
            && (p.b as i32 - 40).abs() <= 14,
        "màu BT.709 qua GPU roundtrip bị lệch: {p:?}"
    );

    let mut total_audio_frames = 0usize;
    while let Some(a) = reader.read_audio(4096).unwrap() {
        total_audio_frames += a.frames();
    }
    let aud_s = total_audio_frames as f64 / SAMPLE_RATE as f64;
    assert!((1.3..=1.7).contains(&aud_s), "độ dài âm thanh sai: {aud_s:.3}s");

    // Kiểm tra seek vẫn hoạt động ở chế độ GPU
    reader.seek(Time::from_secs_f64(0.8)).unwrap();
    let (_, seek_pts) = reader
        .read_frame_gpu()
        .unwrap()
        .expect("seek(0.8s) GPU phải đọc được khung");
    assert!(seek_pts.as_secs_f64() <= 1.0);
}

#[test]
fn hw_writer_and_reader_auto_fallback_on_simulated_mft_error() {
    let Ok(ctx) = GpuContext::new(GpuOptions::default()) else {
        eprintln!("[skip test GPU] không có GPU D3D11");
        return;
    };
    let gpu = Arc::new(ctx);
    let tmp = TempFile::new("gpu_fallback.mp4");
    let fps = Rational::new(30, 1).unwrap();
    let opts = VideoOptions {
        width: 320,
        height: 240,
        fps,
        video_bitrate_kbps: 1000,
        audio_bitrate_kbps: 128,
    };

    // Giả lỗi MFT phần cứng ở Auto -> phải lùi về CPU, ghi 1 cảnh báo, vẫn xuất MP4 đọc được
    let mut writer = MfVideoWriter::create_with_gpu_fault_test(
        &tmp.0,
        opts.clone(),
        false,
        Some(Arc::clone(&gpu)),
        HardwareMode::Auto,
    )
    .unwrap();
    assert!(!writer.is_hardware());
    assert_eq!(writer.warnings().len(), 1);

    let g_img = gpu
        .upload(&Frame::filled(320, 240, Rgba::new(60, 180, 90, 255)).unwrap())
        .unwrap();
    for i in 0..12u64 {
        writer.write_gpu_frame(&g_img, fps.frame_time(i)).unwrap();
    }
    Box::new(writer).finish().unwrap();

    // Reader giả lỗi HW ở Auto -> lùi về CPU, ghi 1 cảnh báo, read_frame_gpu vẫn trả đủ 12 khung
    let mut reader = MfVideoReader::open_with_gpu_fault_test(
        &tmp.0,
        Some(Arc::clone(&gpu)),
        HardwareMode::Auto,
    )
    .unwrap();
    assert!(!reader.is_hardware());
    assert_eq!(reader.warnings().len(), 1);
    let mut n = 0usize;
    while reader.read_frame_gpu().unwrap().is_some() {
        n += 1;
    }
    assert_eq!(n, 12);

    // Chế độ HardwareMode::On mà không có GPU hoặc gặp lỗi MFT -> trả lỗi rõ ràng (không tự lùi)
    let on_no_gpu = MfVideoWriter::create_with_gpu(&tmp.0, opts.clone(), false, None, HardwareMode::On);
    assert!(on_no_gpu.is_err());

    let on_fault = MfVideoWriter::create_with_gpu_fault_test(
        &tmp.0,
        opts,
        false,
        Some(Arc::clone(&gpu)),
        HardwareMode::On,
    );
    assert!(on_fault.is_err());

    let r_on_fault = MfVideoReader::open_with_gpu_fault_test(&tmp.0, Some(gpu), HardwareMode::On);
    assert!(r_on_fault.is_err());
}

fn make_unique_video_frame(w: u32, h: u32, idx: usize) -> Frame {
    let mut f = Frame::new(w, h).unwrap();
    let stride = f.stride();
    let data = f.data_mut();
    // Nền màu biến đổi rõ rệt theo chỉ số khung + dải ngang/dọc di chuyển để bất kỳ lỗi đè khung nào
    // cũng làm PSNR tụt mạnh xuống < 15 dB ngay lập tức.
    let bg_r = ((idx * 37 + 40) % 200 + 28) as u8;
    let bg_g = ((idx * 73 + 90) % 200 + 28) as u8;
    let bg_b = ((idx * 113 + 150) % 200 + 28) as u8;
    let bar_x = ((idx * 12) % (w as usize - 64)) & !1;
    let bar_y = ((idx * 8) % (h as usize - 48)) & !1;

    for y in 0..h as usize {
        let row = &mut data[y * stride..(y + 1) * stride];
        for x in 0..w as usize {
            let in_vbar = x >= bar_x && x < bar_x + 64;
            let in_hbar = y >= bar_y && y < bar_y + 48;
            let (r, g, b) = if in_vbar && in_hbar {
                (235u8, 235u8, 30u8)
            } else if in_vbar {
                (235 - bg_r / 2, 30, 235 - bg_b / 2)
            } else if in_hbar {
                (30, 235 - bg_g / 2, 235)
            } else {
                (bg_r, bg_g, bg_b)
            };
            let off = x * 4;
            row[off] = r;
            row[off + 1] = g;
            row[off + 2] = b;
            row[off + 3] = 255;
        }
    }
    f
}

#[test]
fn write_gpu_frame_fast_unique_frames_never_corrupt_or_overwrite() {
    use nz_core::compare;
    use nz_gpu_d3d11::{rgba_to_nv12, GpuFormat};

    let Ok(ctx) = GpuContext::new(GpuOptions::default()) else {
        eprintln!("[skip test GPU] không có GPU D3D11");
        return;
    };
    let gpu = Arc::new(ctx);
    let fps = Rational::new(60, 1).unwrap();
    let w = 640u32;
    let h = 360u32;
    let opts = VideoOptions {
        width: w,
        height: h,
        fps,
        video_bitrate_kbps: 20_000,
        audio_bitrate_kbps: 128,
    };

    // --- Pha 1: 60 khung RGBA8 duy nhất nạp sẵn lên VRAM rồi bắn tốc độ tối đa vào write_gpu_frame ---
    let frame_count = 60usize;
    let expected: Vec<Frame> = (0..frame_count)
        .map(|i| make_unique_video_frame(w, h, i))
        .collect();
    let gpu_frames: Vec<_> = expected
        .iter()
        .map(|f| gpu.upload(f).unwrap())
        .collect();

    let tmp_rgba = TempFile::new("fast_gpu_rgba.mp4");
    let mut writer = MfVideoWriter::create_with_gpu(
        &tmp_rgba.0,
        opts.clone(),
        false,
        Some(Arc::clone(&gpu)),
        HardwareMode::Auto,
    )
    .unwrap();
    if !writer.is_hardware() {
        eprintln!("[skip test HW encode] máy không kích hoạt MFT phần cứng");
        return;
    }

    let t0 = std::time::Instant::now();
    for (i, g) in gpu_frames.iter().enumerate() {
        writer.write_gpu_frame(g, fps.frame_time(i as u64)).unwrap();
    }
    Box::new(writer).finish().unwrap();
    let encode_fps = frame_count as f64 / t0.elapsed().as_secs_f64();

    let mut reader = MfVideoReader::open(&tmp_rgba.0).unwrap();
    assert_eq!(reader.rotation_deg(), 0);
    assert_eq!(reader.pixel_aspect_ratio(), (1, 1));

    let mut decoded = Vec::new();
    while let Some(f) = reader.read_frame().unwrap() {
        decoded.push(f);
    }
    assert_eq!(decoded.len(), frame_count, "thiếu khung sau write_gpu_frame nhanh");

    let mut min_psnr = f64::INFINITY;
    for (i, (exp, got)) in expected.iter().zip(&decoded).enumerate() {
        let diff = compare(exp, got).unwrap();
        min_psnr = min_psnr.min(diff.psnr_db);
        assert!(
            diff.psnr_db >= 30.0,
            "khung RGBA8 #{i} bị hỏng/ghi đè ở tốc độ {encode_fps:.1} fps: PSNR={:.2} dB (max_diff={})",
            diff.psnr_db,
            diff.max_diff
        );
        if i > 0 {
            let prev_diff = compare(&expected[i - 1], got).unwrap();
            assert!(
                prev_diff.psnr_db < 18.0,
                "khung RGBA8 #{i} lại khớp nhầm với khung trước #{}: PSNR={:.2} dB",
                i - 1,
                prev_diff.psnr_db
            );
        }
    }
    eprintln!(
        "[fast write_gpu_frame RGBA8] {frame_count} khung @ {encode_fps:.1} fps, min_psnr={min_psnr:.2} dB"
    );

    // --- Pha 2: 30 khung đầu vào GpuFormat::Nv12, drop ngay sau mỗi lần write_gpu_frame để ép pool tái sử dụng ---
    let nv12_count = 30usize;
    let tmp_nv12 = TempFile::new("fast_gpu_nv12.mp4");
    let mut writer_nv12 = MfVideoWriter::create_with_gpu(
        &tmp_nv12.0,
        opts,
        false,
        Some(Arc::clone(&gpu)),
        HardwareMode::On,
    )
    .unwrap();
    for (i, g_rgba) in gpu_frames.iter().take(nv12_count).enumerate() {
        let g_nv12 = gpu.image(w, h, GpuFormat::Nv12).unwrap();
        rgba_to_nv12(&gpu, g_rgba, &g_nv12).unwrap();
        writer_nv12
            .write_gpu_frame(&g_nv12, fps.frame_time(i as u64))
            .unwrap();
        // `g_nv12` bị drop ngay cuối vòng lặp -> TexturePoolInner tái dùng ngay ở vòng i+1.
    }
    Box::new(writer_nv12).finish().unwrap();

    let mut reader_nv12 = MfVideoReader::open(&tmp_nv12.0).unwrap();
    let mut decoded_nv12 = Vec::new();
    while let Some(f) = reader_nv12.read_frame().unwrap() {
        decoded_nv12.push(f);
    }
    assert_eq!(decoded_nv12.len(), nv12_count);

    let mut min_psnr_nv12 = f64::INFINITY;
    for (i, (exp, got)) in expected.iter().take(nv12_count).zip(&decoded_nv12).enumerate() {
        let diff = compare(exp, got).unwrap();
        min_psnr_nv12 = min_psnr_nv12.min(diff.psnr_db);
        assert!(
            diff.psnr_db >= 28.0,
            "khung NV12 #{i} bị hỏng sau khi caller drop GpuImage: PSNR={:.2} dB",
            diff.psnr_db
        );
    }
    eprintln!(
        "[fast write_gpu_frame NV12] {nv12_count} khung (drop-ngay), min_psnr={min_psnr_nv12:.2} dB"
    );
}
