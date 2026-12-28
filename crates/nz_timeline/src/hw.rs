//! Bộ ghi MP4 dùng mã hóa phần cứng (NVENC / AMF / Quick Sync) trên CÙNG thiết bị D3D11 với bộ dựng khung GPU,
//! nên khung dựng xong nằm trên VRAM đi thẳng sang bộ mã hóa, không qua RAM.
//!
//! Giao `GpuImage` trực tiếp cho `MfVideoWriter::prepare_gpu_frame` + `submit_prepared_gpu_frame` để
//! chỉ chuyển `RGBA -> NV12` đúng một lần và dùng `GpuFence` riêng cho từng khung (không `wait_idle()`).

use nz_core::{AudioBuffer, Error, Frame, Result, Time, VideoOptions, VideoWriter};
use nz_gpu_d3d11::{GpuContext, GpuImage};
use nz_videoio_mf::{HardwareMode, MfVideoWriter};
use std::path::Path;
use std::sync::Arc;

pub struct HwWriter {
    inner: MfVideoWriter,
    warned: usize,
}

impl HwWriter {
    pub fn create(path: &Path, opts: VideoOptions, with_audio: bool, gpu: Arc<GpuContext>) -> Result<Self> {
        let inner = MfVideoWriter::create_with_gpu(path, opts, with_audio, Some(gpu), HardwareMode::Auto)?;
        Ok(HwWriter { inner, warned: 0 })
    }
}

fn writer_error(e: Error) -> Error {
    Error::Other(format!("ghi MP4 trên đường GPU thất bại ({e}). Nếu thiết bị mất kết nối, hãy dựng lại từ đầu với --backend cpu."))
}

impl VideoWriter for HwWriter {
    fn write_frame(&mut self, frame: &Frame) -> Result<()> {
        self.inner.write_frame(frame).map_err(writer_error)
    }

    fn write_audio(&mut self, audio: &AudioBuffer) -> Result<()> {
        self.inner.write_audio(audio).map_err(writer_error)
    }

    fn finish(self: Box<Self>) -> Result<()> {
        Box::new(self.inner).finish().map_err(writer_error)
    }

    fn write_gpu_image(&mut self, image: &dyn std::any::Any, pts: Time) -> Result<bool> {
        let Some(img) = image.downcast_ref::<GpuImage>() else {
            return Err(Error::Other("write_gpu_image: không phải GpuImage".into()));
        };
        // Bộ mã hóa đã lùi về phần mềm: để bên gọi tải khung về RAM rồi ghi như thường.
        if !self.inner.is_hardware() {
            return Ok(false);
        }
        // Pha 1 giữ khóa GPU rất ngắn để đổi `RGBA -> NV12` và đẩy `GpuFence`;
        // Pha 2 nhả khóa GPU để chờ fence và gọi `WriteSample` song song với luồng dựng khung kế tiếp.
        let prep = {
            let _gpu = crate::gpu::lock();
            self.inner.prepare_gpu_frame(img, pts).map_err(writer_error)?
        };
        self.inner.submit_prepared_gpu_frame(prep).map_err(writer_error)?;
        Ok(true)
    }

    fn encoder_name(&self) -> Option<String> {
        Some(self.inner.encoder_mft_name().to_string())
    }

    fn drain_warnings(&mut self) -> Vec<String> {
        let all = self.inner.warnings();
        let new = all[self.warned.min(all.len())..].to_vec();
        self.warned = all.len();
        new
    }
}

#[test]
fn gpu_writer_reports_cpu_restart_and_original_error() {
    let simulated = Error::Other("DXGI_ERROR_DEVICE_REMOVED".into());
    let message = writer_error(simulated).to_string();
    assert!(message.contains("DXGI_ERROR_DEVICE_REMOVED"));
    assert!(message.contains("--backend cpu"));
}
