//! Benchmark V2.1 (`viec/b-gpu-encode`): so sánh tốc độ & chất lượng PSNR
//! của `MfVideoWriter` / `MfVideoReader` phần cứng (NVENC/DXVA zero-copy) vs CPU ở 1080x1920@30 và 3840x2160@60.

#[cfg(not(windows))]
fn main() {
    eprintln!("chỉ chạy trên Windows");
}

#[cfg(windows)]
fn main() {
    use std::sync::Arc;
    use std::time::Instant;

    use nz_core::{compare, Frame, Rational, VideoOptions, VideoReader, VideoWriter};
    use nz_gpu_d3d11::{GpuContext, GpuOptions};
    use nz_videoio_mf::{HardwareMode, MfVideoReader, MfVideoWriter};

    fn make_frame(w: u32, h: u32, seed: u32) -> Frame {
        let mut f = Frame::new(w, h).unwrap();
        let stride = f.stride();
        let data = f.data_mut();
        for y in 0..h as usize {
            let row = &mut data[y * stride..(y + 1) * stride];
            let g_base = ((y * 255) / h.max(1) as usize) as u8;
            for x in 0..w as usize {
                let off = x * 4;
                row[off] = (((x + seed as usize * 7) * 255) / w.max(1) as usize) as u8;
                row[off + 1] = g_base;
                row[off + 2] = (((x ^ y) + seed as usize * 11) & 0xFF) as u8;
                row[off + 3] = 255;
            }
        }
        f
    }

    let gpu = Arc::new(GpuContext::new(GpuOptions::default()).expect("cần GPU D3D11"));
    println!("Adapter: {} (FL {})", gpu.info().name, gpu.info().feature_level);

    let tmp_dir = std::env::temp_dir().join("nz_v21_bench");
    let _ = std::fs::create_dir_all(&tmp_dir);

    for &(w, h, fps_num, total_frames, bitrate_kbps) in &[
        (1080u32, 1920u32, 30u32, 300u32, 10_000u32),
        (3840u32, 2160u32, 60u32, 600u32, 30_000u32),
    ] {
        println!("\n=== {w}x{h}@{fps_num} ({total_frames} khung, {bitrate_kbps} kbps) ===");
        let fps = Rational::new(fps_num, 1).unwrap();
        let opts = VideoOptions {
            width: w,
            height: h,
            fps,
            video_bitrate_kbps: bitrate_kbps,
            audio_bitrate_kbps: 128,
        };

        // Tạo vòng 8 khung động dùng chung cho cả CPU và HW
        let cpu_ring: Vec<Frame> = (0..8).map(|i| make_frame(w, h, i * 5)).collect();
        let gpu_ring: Vec<_> = cpu_ring.iter().map(|f| gpu.upload(f).unwrap()).collect();

        let hw_path = tmp_dir.join(format!("hw_{w}x{h}.mp4"));
        let cpu_path = tmp_dir.join(format!("cpu_{w}x{h}.mp4"));

        // 1. HW Encode (write_gpu_frame từ GpuImage Rgba8 -> CS NV12 -> NVENC)
        let t_hw = Instant::now();
        let mut w_hw = MfVideoWriter::create_with_gpu(
            &hw_path,
            opts.clone(),
            false,
            Some(Arc::clone(&gpu)),
            HardwareMode::On,
        )
        .unwrap();
        let hw_mft = w_hw.encoder_mft_name().to_string();
        for i in 0..total_frames {
            w_hw.write_gpu_frame(&gpu_ring[(i as usize) % gpu_ring.len()], fps.frame_time(i as u64))
                .unwrap();
        }
        Box::new(w_hw).finish().unwrap();
        let hw_ms = t_hw.elapsed().as_secs_f64() * 1000.0;
        let hw_fps = total_frames as f64 / (hw_ms / 1000.0);
        let hw_mb = std::fs::metadata(&hw_path).unwrap().len() as f64 / (1024.0 * 1024.0);

        // 2. CPU Encode (MfVideoWriter V1)
        let t_cpu = Instant::now();
        let mut w_cpu = MfVideoWriter::create(&cpu_path, opts, false).unwrap();
        let cpu_mft = w_cpu.encoder_mft_name().to_string();
        for i in 0..total_frames {
            let mut f = cpu_ring[(i as usize) % cpu_ring.len()].clone();
            f.pts = fps.frame_time(i as u64);
            w_cpu.write_frame(&f).unwrap();
        }
        Box::new(w_cpu).finish().unwrap();
        let cpu_ms = t_cpu.elapsed().as_secs_f64() * 1000.0;
        let cpu_fps = total_frames as f64 / (cpu_ms / 1000.0);
        let cpu_mb = std::fs::metadata(&cpu_path).unwrap().len() as f64 / (1024.0 * 1024.0);

        println!(
            "  Encode HW  [{hw_mft}]: {hw_fps:.1} fps ({:.2} ms/khung, {hw_mb:.2} MB)",
            hw_ms / total_frames as f64
        );
        println!(
            "  Encode CPU [{cpu_mft}]: {cpu_fps:.1} fps ({:.2} ms/khung, {cpu_mb:.2} MB) | HW/CPU = {:.2}x",
            cpu_ms / total_frames as f64,
            hw_fps / cpu_fps
        );

        // 3. So chất lượng PSNR khung 0 (HW vs gốc, CPU vs gốc) ở cùng bitrate
        let hw_dec0 = MfVideoReader::open(&hw_path).unwrap().read_frame().unwrap().unwrap();
        let cpu_dec0 = MfVideoReader::open(&cpu_path).unwrap().read_frame().unwrap().unwrap();
        let psnr_hw = compare(&cpu_ring[0], &hw_dec0).unwrap().psnr_db;
        let psnr_cpu = compare(&cpu_ring[0], &cpu_dec0).unwrap().psnr_db;
        println!("  Chất lượng khung 0 (cùng bitrate {bitrate_kbps} kbps): PSNR HW={psnr_hw:.2} dB vs CPU={psnr_cpu:.2} dB");

        // 4. Decode HW (read_frame_gpu zero-copy) vs CPU (read_frame) trên 120 khung đầu
        let dec_limit = 120usize;
        let t_dhw = Instant::now();
        let mut r_hw =
            MfVideoReader::open_with_gpu(&hw_path, Some(Arc::clone(&gpu)), HardwareMode::On).unwrap();
        let mut n_hw = 0usize;
        while n_hw < dec_limit && r_hw.read_frame_gpu().unwrap().is_some() {
            n_hw += 1;
        }
        gpu.wait_idle().unwrap();
        let dhw_ms = t_dhw.elapsed().as_secs_f64() * 1000.0;

        let t_dcpu = Instant::now();
        let mut r_cpu = MfVideoReader::open(&hw_path).unwrap();
        let mut n_cpu = 0usize;
        while n_cpu < dec_limit && r_cpu.read_frame().unwrap().is_some() {
            n_cpu += 1;
        }
        let dcpu_ms = t_dcpu.elapsed().as_secs_f64() * 1000.0;

        println!(
            "  Decode ({n_hw} khung): HW(zero-copy->RGBA VRAM)={:.1} fps ({:.2} ms/khung) vs CPU={:.1} fps ({:.2} ms/khung) | HW/CPU = {:.2}x",
            n_hw as f64 / (dhw_ms / 1000.0),
            dhw_ms / n_hw as f64,
            n_cpu as f64 / (dcpu_ms / 1000.0),
            dcpu_ms / n_cpu as f64,
            dcpu_ms / dhw_ms
        );

        let _ = std::fs::remove_file(&hw_path);
        let _ = std::fs::remove_file(&cpu_path);
    }
}
