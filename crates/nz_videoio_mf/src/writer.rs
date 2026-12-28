//! Ghi video MP4 (H.264 + AAC) bằng Windows Media Foundation (`IMFSinkWriter`).
//!
//! Hỗ trợ cả đường CPU mặc định (V1) lẫn đường mã hóa phần cứng NVENC / QuickSync / AMF (V2.1)
//! chia sẻ `IMFDXGIDeviceManager` từ `nz_gpu_d3d11::GpuContext`, có `write_gpu_frame` zero-copy
//! và tự động fallback về CPU khi MFT phần cứng lỗi.

use std::path::Path;
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

use nz_core::{AudioBuffer, Error, Frame, Result, Time, VideoOptions, VideoWriter, CHANNELS, SAMPLE_RATE};
use nz_gpu_d3d11::{rgba_to_nv12, GpuContext, GpuFence, GpuFormat, GpuImage};
use windows::core::{implement, Interface, Ref, GUID, HSTRING};
use windows::Win32::Graphics::Direct3D11::ID3D11Texture2D;
use windows::Win32::Media::MediaFoundation::{
    eAVEncH264VProfile_High, IMF2DBuffer, IMFAsyncCallback, IMFAsyncCallback_Impl, IMFAsyncResult,
    IMFAttributes, IMFSinkWriter, IMFSinkWriterEx, IMFTrackedSample, IMFTransform,
    MFCreateAttributes, MFCreateDXGISurfaceBuffer, MFCreateMediaType, MFCreateMemoryBuffer,
    MFCreateSample, MFCreateSinkWriterFromURL, MFCreateVideoSampleFromSurface, MFAudioFormat_AAC,
    MFAudioFormat_PCM, MFMediaType_Audio, MFMediaType_Video, MFNominalRange_16_235,
    MFVideoFormat_H264, MFVideoFormat_NV12, MFVideoInterlace_Progressive,
    MFVideoPrimaries_BT709, MFVideoTransFunc_709, MFVideoTransferMatrix_BT709,
    MFT_ENUM_FLAG_HARDWARE, MFT_ENUM_HARDWARE_URL_Attribute,
    MFT_ENUM_HARDWARE_VENDOR_ID_Attribute, MFT_FRIENDLY_NAME_Attribute,
    MFASYNC_CALLBACK_QUEUE_MULTITHREADED, MF_MT_AAC_PAYLOAD_TYPE, MF_MT_AUDIO_AVG_BYTES_PER_SECOND,
    MF_MT_AUDIO_BITS_PER_SAMPLE, MF_MT_AUDIO_BLOCK_ALIGNMENT, MF_MT_AUDIO_NUM_CHANNELS,
    MF_MT_AUDIO_SAMPLES_PER_SECOND, MF_MT_AVG_BITRATE, MF_MT_FRAME_RATE, MF_MT_FRAME_SIZE,
    MF_MT_INTERLACE_MODE, MF_MT_MAJOR_TYPE, MF_MT_MPEG2_PROFILE, MF_MT_SUBTYPE,
    MF_MT_TRANSFER_FUNCTION, MF_MT_VIDEO_NOMINAL_RANGE, MF_MT_VIDEO_PRIMARIES, MF_MT_YUV_MATRIX,
    MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS, MF_SINK_WRITER_D3D_MANAGER,
    MF_SINK_WRITER_DISABLE_THROTTLING, MF_TRANSFORM_FLAGS_Attribute,
};

use crate::mf_init::{ensure_mf_started, mf_err, pack_u64};
use crate::yuv::rgba_to_nv12_bt709;
use crate::HardwareMode;

/// Số slot NV12 độc quyền trong bể tracked-sample gửi cho bộ mã hóa phần cứng (NVENC/AMF/QSV).
/// Mỗi slot chỉ quay lại bể khi MF/NVENC giải phóng hoàn toàn `IMFTrackedSample` qua callback.
const NV12_POOL_SLOTS: usize = 8;
/// Thời gian tối đa chờ bộ mã hóa phần cứng trả lại một slot NV12 (tránh treo vô hạn khi driver kẹt).
const NV12_ACQUIRE_TIMEOUT: Duration = Duration::from_secs(10);

struct TrackedNv12Pool {
    free: Mutex<Vec<GpuImage>>,
    ready: Condvar,
}

impl TrackedNv12Pool {
    fn new(gpu: &GpuContext, width: u32, height: u32, slots: usize) -> Result<Arc<Self>> {
        let mut free = Vec::with_capacity(slots);
        for _ in 0..slots {
            let img = gpu
                .image(width, height, GpuFormat::Nv12)
                .map_err(|e| e.into_core_error())?;
            free.push(img);
        }
        Ok(Arc::new(Self {
            free: Mutex::new(free),
            ready: Condvar::new(),
        }))
    }

    fn acquire(&self) -> Result<GpuImage> {
        let deadline = Instant::now() + NV12_ACQUIRE_TIMEOUT;
        let mut guard = self
            .free
            .lock()
            .map_err(|_| Error::Encode("mutex TrackedNv12Pool bị poison".into()))?;
        loop {
            if let Some(img) = guard.pop() {
                return Ok(img);
            }
            let now = Instant::now();
            if now >= deadline {
                return Err(Error::Encode(format!(
                    "quá thời gian chờ bộ mã hóa phần cứng giải phóng bề mặt NV12 ({}s)",
                    NV12_ACQUIRE_TIMEOUT.as_secs()
                )));
            }
            let (g, wait_res) = self
                .ready
                .wait_timeout(guard, deadline - now)
                .map_err(|_| Error::Encode("condvar TrackedNv12Pool bị poison".into()))?;
            guard = g;
            if wait_res.timed_out() && guard.is_empty() {
                return Err(Error::Encode(format!(
                    "quá thời gian chờ bộ mã hóa phần cứng giải phóng bề mặt NV12 ({}s)",
                    NV12_ACQUIRE_TIMEOUT.as_secs()
                )));
            }
        }
    }

    fn release(&self, img: GpuImage) {
        if let Ok(mut guard) = self.free.lock() {
            guard.push(img);
            self.ready.notify_one();
        }
    }
}

/// Callback `IMFAsyncCallback` gắn vào `IMFTrackedSample::SetAllocator`:
/// chỉ khi NVENC/SinkWriter thả hết tham chiếu đến mẫu video thì `GpuImage` mới trả lại bể.
#[implement(IMFAsyncCallback)]
struct SampleReleaseCallback {
    pool: Arc<TrackedNv12Pool>,
    image: Mutex<Option<GpuImage>>,
}

impl SampleReleaseCallback {
    fn new(pool: Arc<TrackedNv12Pool>, image: GpuImage) -> Self {
        Self {
            pool,
            image: Mutex::new(Some(image)),
        }
    }

    fn release_image(&self) {
        if let Ok(mut slot) = self.image.lock() {
            if let Some(img) = slot.take() {
                self.pool.release(img);
            }
        }
    }
}

impl IMFAsyncCallback_Impl for SampleReleaseCallback_Impl {
    fn GetParameters(&self, pdwflags: *mut u32, pdwqueue: *mut u32) -> windows::core::Result<()> {
        unsafe {
            if !pdwflags.is_null() {
                *pdwflags = 0;
            }
            if !pdwqueue.is_null() {
                *pdwqueue = MFASYNC_CALLBACK_QUEUE_MULTITHREADED;
            }
        }
        Ok(())
    }

    fn Invoke(&self, _pasyncresult: Ref<'_, IMFAsyncResult>) -> windows::core::Result<()> {
        self.release_image();
        Ok(())
    }
}

impl Drop for SampleReleaseCallback {
    fn drop(&mut self) {
        // Phòng hộ: đảm bảo không bao giờ rò rỉ slot ngay cả khi MF hủy allocator mà không gọi Invoke.
        self.release_image();
    }
}

pub(crate) fn audio_stream(writer: &IMFSinkWriter, kbps: u32) -> Result<u32> {
    let stream_idx = unsafe {
        let out_aud = MFCreateMediaType().map_err(|e| mf_err("MFCreateMediaType(out aud)", e))?;
        out_aud
            .SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Audio)
            .map_err(|e| mf_err("SetGUID", e))?;
        out_aud
            .SetGUID(&MF_MT_SUBTYPE, &MFAudioFormat_AAC)
            .map_err(|e| mf_err("SetGUID(AAC)", e))?;
        out_aud
            .SetUINT32(&MF_MT_AUDIO_SAMPLES_PER_SECOND, SAMPLE_RATE)
            .map_err(|e| mf_err("SetUINT32(sr)", e))?;
        out_aud
            .SetUINT32(&MF_MT_AUDIO_NUM_CHANNELS, CHANNELS as u32)
            .map_err(|e| mf_err("SetUINT32(ch)", e))?;
        out_aud
            .SetUINT32(&MF_MT_AUDIO_BITS_PER_SAMPLE, 16)
            .map_err(|e| mf_err("SetUINT32(bits)", e))?;
        out_aud
            .SetUINT32(
                &MF_MT_AUDIO_AVG_BYTES_PER_SECOND,
                snap_aac_bytes_per_sec(kbps),
            )
            .map_err(|e| mf_err("SetUINT32(aac_bps)", e))?;
        out_aud
            .SetUINT32(&MF_MT_AAC_PAYLOAD_TYPE, 0)
            .map_err(|e| mf_err("SetUINT32(aac_payload)", e))?;

        let idx = writer
            .AddStream(&out_aud)
            .map_err(|e| Error::Encode(format!("AddStream(AAC) lỗi: {e}")))?;

        let in_aud = MFCreateMediaType().map_err(|e| mf_err("MFCreateMediaType(in aud)", e))?;
        let block_align = (CHANNELS * 2) as u32;
        in_aud
            .SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Audio)
            .map_err(|e| mf_err("SetGUID", e))?;
        in_aud
            .SetGUID(&MF_MT_SUBTYPE, &MFAudioFormat_PCM)
            .map_err(|e| mf_err("SetGUID(PCM)", e))?;
        in_aud
            .SetUINT32(&MF_MT_AUDIO_SAMPLES_PER_SECOND, SAMPLE_RATE)
            .map_err(|e| mf_err("SetUINT32(sr)", e))?;
        in_aud
            .SetUINT32(&MF_MT_AUDIO_NUM_CHANNELS, CHANNELS as u32)
            .map_err(|e| mf_err("SetUINT32(ch)", e))?;
        in_aud
            .SetUINT32(&MF_MT_AUDIO_BITS_PER_SAMPLE, 16)
            .map_err(|e| mf_err("SetUINT32(bits)", e))?;
        in_aud
            .SetUINT32(&MF_MT_AUDIO_BLOCK_ALIGNMENT, block_align)
            .map_err(|e| mf_err("SetUINT32(block_align)", e))?;
        in_aud
            .SetUINT32(&MF_MT_AUDIO_AVG_BYTES_PER_SECOND, SAMPLE_RATE * block_align)
            .map_err(|e| mf_err("SetUINT32(pcm_bps)", e))?;

        writer
            .SetInputMediaType(idx, &in_aud, None)
            .map_err(|e| Error::Encode(format!("SetInputMediaType(PCM) lỗi: {e}")))?;
        idx
    };
    Ok(stream_idx)
}

pub(crate) fn send_audio(
    writer: &IMFSinkWriter,
    stream_idx: u32,
    audio: &AudioBuffer,
    offset: u64,
) -> Result<()> {
    if audio.is_empty() {
        return Ok(());
    }

    let frames = audio.frames() as u64;
    let byte_len = audio.samples().len() * 2;
    let ts_100ns = (offset as i128 * 10_000_000 / SAMPLE_RATE as i128) as i64;
    let dur_100ns = (frames as i128 * 10_000_000 / SAMPLE_RATE as i128) as i64;

    let mut pcm_bytes = Vec::with_capacity(byte_len);
    for &s in audio.samples() {
        let v = (s.clamp(-1.0, 1.0) * 32767.0).round() as i16;
        pcm_bytes.extend_from_slice(&v.to_le_bytes());
    }

    unsafe {
        let buf = MFCreateMemoryBuffer(pcm_bytes.len() as u32)
            .map_err(|e| mf_err("MFCreateMemoryBuffer(audio)", e))?;
        let mut ptr = std::ptr::null_mut();
        buf.Lock(&mut ptr, None, None)
            .map_err(|e| mf_err("Buffer::Lock(audio)", e))?;
        std::ptr::copy_nonoverlapping(pcm_bytes.as_ptr(), ptr, pcm_bytes.len());
        buf.Unlock()
            .map_err(|e| mf_err("Buffer::Unlock(audio)", e))?;
        buf.SetCurrentLength(pcm_bytes.len() as u32)
            .map_err(|e| mf_err("SetCurrentLength(audio)", e))?;

        let sample = MFCreateSample().map_err(|e| mf_err("MFCreateSample(audio)", e))?;
        sample
            .AddBuffer(&buf)
            .map_err(|e| mf_err("AddBuffer(audio)", e))?;
        sample
            .SetSampleTime(ts_100ns)
            .map_err(|e| mf_err("SetSampleTime(audio)", e))?;
        sample
            .SetSampleDuration(dur_100ns)
            .map_err(|e| mf_err("SetSampleDuration(audio)", e))?;

        writer
            .WriteSample(stream_idx, &sample)
            .map_err(|e| Error::Encode(format!("WriteSample(audio) lỗi: {e}")))?;
    }
    Ok(())
}

/// Windows MF AAC Encoder chỉ chấp nhận 4 mức bitrate: 96, 128, 160, 192 kbps.
fn snap_aac_bytes_per_sec(kbps: u32) -> u32 {
    let supported = [96u32, 128, 160, 192];
    let nearest = supported
        .into_iter()
        .min_by_key(|&b| b.abs_diff(kbps))
        .unwrap_or(128);
    nearest * 1000 / 8
}

fn get_attr_string(attrs: &IMFAttributes, key: &GUID) -> Option<String> {
    unsafe {
        let len = attrs.GetStringLength(key).ok()? as usize;
        let mut buf = vec![0u16; len + 1];
        let mut out_len = 0u32;
        attrs.GetString(key, &mut buf, Some(&mut out_len)).ok()?;
        let z = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
        Some(String::from_utf16_lossy(&buf[..z]))
    }
}

/// Kiểm tra MFT mã hóa thực tế mà `IMFSinkWriter` đã khởi tạo: trả `(tên MFT, có phải phần cứng không)`.
fn inspect_encoder_mft(writer: &IMFSinkWriter, stream_idx: u32) -> (String, bool) {
    let Ok(writer_ex) = writer.cast::<IMFSinkWriterEx>() else {
        return (String::from("H264 Encoder MFT"), false);
    };
    let mut ti = 0u32;
    let mut found_name = String::from("H264 Encoder MFT");
    let mut found_hw = false;
    loop {
        let mut cat = GUID::zeroed();
        let mut tf: Option<IMFTransform> = None;
        let ok = unsafe {
            writer_ex
                .GetTransformForStream(stream_idx, ti, Some(&mut cat), &mut tf)
                .is_ok()
        };
        if !ok {
            break;
        }
        if let Some(t) = tf {
            if let Ok(ta) = unsafe { t.GetAttributes() } {
                let name = get_attr_string(&ta, &MFT_FRIENDLY_NAME_Attribute);
                let hw_url = get_attr_string(&ta, &MFT_ENUM_HARDWARE_URL_Attribute);
                let hw_vendor = get_attr_string(&ta, &MFT_ENUM_HARDWARE_VENDOR_ID_Attribute);
                let tf_flags = unsafe { ta.GetUINT32(&MF_TRANSFORM_FLAGS_Attribute) }.unwrap_or(0);
                let has_hw_flag = (tf_flags & MFT_ENUM_FLAG_HARDWARE.0 as u32) != 0;
                if let Some(n) = name {
                    found_name = n;
                }
                if hw_url.is_some() || hw_vendor.is_some() || has_hw_flag {
                    found_hw = true;
                }
            }
        }
        ti += 1;
    }
    (found_name, found_hw)
}

pub struct MfVideoWriter {
    writer: IMFSinkWriter,
    path: std::path::PathBuf,
    opts: VideoOptions,
    video_stream: u32,
    audio_stream: Option<u32>,
    frame_duration_100ns: i64,
    video_frames_written: u64,
    last_video_pts_100ns: Option<i64>,
    audio_frames_written: u64,
    warned_interleave: bool,
    finalized: bool,
    // Trạng thái V2.1 (GPU phần cứng + fallback)
    gpu: Option<Arc<GpuContext>>,
    hardware: bool,
    encoder_mft_name: String,
    warnings: Vec<String>,
    nv12_pool: Option<Arc<TrackedNv12Pool>>,
    fence_pool: Arc<Mutex<Vec<GpuFence>>>,
}

/// Khung đã đổi màu/chuẩn bị xong trên GPU (kèm `GpuFence`) hoặc đã tải về CPU để nộp ở pha 2.
pub struct PreparedGpuFrame {
    inner: PreparedGpuFrameKind,
}

enum PreparedGpuFrameKind {
    Hardware {
        pool: Arc<TrackedNv12Pool>,
        nv12_img: GpuImage,
        gpu: Arc<GpuContext>,
        fence: GpuFence,
        pts: Time,
    },
    CpuFallback(Frame),
}

impl MfVideoWriter {
    /// Tạo file MP4 đầu ra (chế độ CPU V1 giữ nguyên hợp đồng).
    pub fn create(path: impl AsRef<Path>, opts: VideoOptions, with_audio: bool) -> Result<Self> {
        Self::create_with_gpu(path, opts, with_audio, None, HardwareMode::Off)
    }

    /// Tạo file MP4 đầu ra với tùy chọn tăng tốc phần cứng (`HardwareMode::Auto | Off | On`)
    /// chia sẻ `IMFDXGIDeviceManager` từ `GpuContext`.
    pub fn create_with_gpu(
        path: impl AsRef<Path>,
        opts: VideoOptions,
        with_audio: bool,
        gpu: Option<Arc<GpuContext>>,
        hw_mode: HardwareMode,
    ) -> Result<Self> {
        Self::create_internal(path.as_ref(), opts, with_audio, gpu, hw_mode, false)
    }

    /// Hỗ trợ kiểm thử fallback: giả lập MFT phần cứng thất bại lúc khởi tạo để test đường lùi về CPU.
    #[doc(hidden)]
    pub fn create_with_gpu_fault_test(
        path: impl AsRef<Path>,
        opts: VideoOptions,
        with_audio: bool,
        gpu: Option<Arc<GpuContext>>,
        hw_mode: HardwareMode,
    ) -> Result<Self> {
        Self::create_internal(path.as_ref(), opts, with_audio, gpu, hw_mode, true)
    }

    fn create_internal(
        path: &Path,
        opts: VideoOptions,
        with_audio: bool,
        gpu: Option<Arc<GpuContext>>,
        hw_mode: HardwareMode,
        simulate_hw_init_error: bool,
    ) -> Result<Self> {
        let ext = path
            .extension()
            .and_then(|s| s.to_str())
            .map(|s| s.to_ascii_lowercase())
            .unwrap_or_default();
        if ext != "mp4" {
            return Err(Error::unsupported(format!(
                "định dạng video đầu ra `.{ext}` chưa hỗ trợ (chỉ `.mp4`)"
            )));
        }
        if opts.width == 0
            || opts.height == 0
            || !opts.width.is_multiple_of(2)
            || !opts.height.is_multiple_of(2)
        {
            return Err(Error::invalid(
                "video.size",
                format!(
                    "H.264 yêu cầu kích thước chẵn > 0, nhận {}x{}",
                    opts.width, opts.height
                ),
            ));
        }
        if opts.video_bitrate_kbps == 0 {
            return Err(Error::invalid(
                "video.video_bitrate_kbps",
                "bitrate video phải > 0",
            ));
        }

        ensure_mf_started()?;

        if let Some(parent) = path.parent() {
            if !parent.as_os_str().is_empty() {
                std::fs::create_dir_all(parent)?;
            }
        }

        let mut warnings = Vec::new();
        let want_hw = match hw_mode {
            HardwareMode::Off => false,
            HardwareMode::Auto => gpu.is_some(),
            HardwareMode::On => {
                if gpu.is_none() {
                    return Err(Error::Encode(
                        "chế độ mã hóa phần cứng (HardwareMode::On) yêu cầu truyền GpuContext"
                            .into(),
                    ));
                }
                true
            }
        };

        if want_hw {
            let gpu_ref = gpu.as_ref().unwrap();
            let hw_attempt = if simulate_hw_init_error {
                Err(Error::Encode("giả lập lỗi khởi tạo MFT phần cứng".into()))
            } else {
                Self::open_sink_writer(path, &opts, with_audio, Some(gpu_ref))
            };

            match hw_attempt {
                Ok((writer, video_stream, audio_stream, mft_name, actually_hw)) => {
                    if !actually_hw && hw_mode == HardwareMode::On {
                        // Xóa file rỗng nếu vừa mở rồi mới phát hiện MF tự lùi sang MFT phần mềm
                        drop(writer);
                        let _ = std::fs::remove_file(path);
                        return Err(Error::Encode(format!(
                            "yêu cầu mã hóa phần cứng (HardwareMode::On) nhưng Media Foundation chọn MFT phần mềm `{mft_name}`"
                        )));
                    }
                    if !actually_hw {
                        warnings.push(format!(
                            "không kích hoạt được MFT H.264 phần cứng (MF chọn `{mft_name}`), tiếp tục bằng CPU"
                        ));
                    }
                    let frame_duration_100ns =
                        (10_000_000i128 * opts.fps.den as i128 / opts.fps.num as i128) as i64;
                    return Ok(Self {
                        writer,
                        path: path.to_path_buf(),
                        opts,
                        video_stream,
                        audio_stream,
                        frame_duration_100ns: frame_duration_100ns.max(1),
                        video_frames_written: 0,
                        last_video_pts_100ns: None,
                        audio_frames_written: 0,
                        warned_interleave: false,
                        finalized: false,
                        gpu,
                        hardware: actually_hw,
                        encoder_mft_name: mft_name,
                        warnings,
                        nv12_pool: None,
                        fence_pool: Arc::new(Mutex::new(Vec::new())),
                    });
                }
                Err(e) => {
                    if hw_mode == HardwareMode::On {
                        return Err(e);
                    }
                    let _ = std::fs::remove_file(path);
                    warnings.push(format!(
                        "mã hóa H.264 phần cứng thất bại ({e}), tự động chuyển sang CPU"
                    ));
                }
            }
        }

        // Đường CPU (mặc định hoặc sau khi Auto-fallback)
        let (writer, video_stream, audio_stream, mft_name, _) =
            Self::open_sink_writer(path, &opts, with_audio, None)?;
        let frame_duration_100ns =
            (10_000_000i128 * opts.fps.den as i128 / opts.fps.num as i128) as i64;

        Ok(Self {
            writer,
            path: path.to_path_buf(),
            opts,
            video_stream,
            audio_stream,
            frame_duration_100ns: frame_duration_100ns.max(1),
            video_frames_written: 0,
            last_video_pts_100ns: None,
            audio_frames_written: 0,
            warned_interleave: false,
            finalized: false,
            gpu,
            hardware: false,
            encoder_mft_name: mft_name,
            warnings,
            nv12_pool: None,
            fence_pool: Arc::new(Mutex::new(Vec::new())),
        })
    }

    fn open_sink_writer(
        path: &Path,
        opts: &VideoOptions,
        with_audio: bool,
        gpu: Option<&GpuContext>,
    ) -> Result<(IMFSinkWriter, u32, Option<u32>, String, bool)> {
        let writer = unsafe {
            let mut attrs: Option<IMFAttributes> = None;
            MFCreateAttributes(&mut attrs, 3).map_err(|e| mf_err("MFCreateAttributes", e))?;
            if let Some(ref a) = attrs {
                if let Some(g) = gpu {
                    a.SetUnknown(&MF_SINK_WRITER_D3D_MANAGER, g.device_manager())
                        .map_err(|e| mf_err("SetUnknown(MF_SINK_WRITER_D3D_MANAGER)", e))?;
                    let _ = a.SetUINT32(&MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS, 1);
                } else {
                    let _ = a.SetUINT32(&MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS, 0);
                }
                let _ = a.SetUINT32(&MF_SINK_WRITER_DISABLE_THROTTLING, 1);
            }
            let url = HSTRING::from(path.as_os_str());
            MFCreateSinkWriterFromURL(&url, None, attrs.as_ref())
                .map_err(|e| Error::Encode(format!("không tạo được SinkWriter MP4: {e}")))?
        };

        // 1. Luồng video H.264 (High Profile, BT.709 limited) & đầu vào NV12
        let video_stream = unsafe {
            let out_vid =
                MFCreateMediaType().map_err(|e| mf_err("MFCreateMediaType(out vid)", e))?;
            out_vid
                .SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Video)
                .map_err(|e| mf_err("SetGUID", e))?;
            out_vid
                .SetGUID(&MF_MT_SUBTYPE, &MFVideoFormat_H264)
                .map_err(|e| mf_err("SetGUID(H264)", e))?;
            out_vid
                .SetUINT32(
                    &MF_MT_AVG_BITRATE,
                    opts.video_bitrate_kbps.saturating_mul(1000),
                )
                .map_err(|e| mf_err("SetUINT32(bitrate)", e))?;
            out_vid
                .SetUINT32(&MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive.0 as u32)
                .map_err(|e| mf_err("SetUINT32(interlace)", e))?;
            out_vid
                .SetUINT64(&MF_MT_FRAME_SIZE, pack_u64(opts.width, opts.height))
                .map_err(|e| mf_err("SetUINT64(frame_size)", e))?;
            out_vid
                .SetUINT64(&MF_MT_FRAME_RATE, pack_u64(opts.fps.num, opts.fps.den))
                .map_err(|e| mf_err("SetUINT64(frame_rate)", e))?;
            out_vid
                .SetUINT32(&MF_MT_YUV_MATRIX, MFVideoTransferMatrix_BT709.0 as u32)
                .map_err(|e| mf_err("SetUINT32(BT709)", e))?;
            out_vid
                .SetUINT32(&MF_MT_VIDEO_PRIMARIES, MFVideoPrimaries_BT709.0 as u32)
                .map_err(|e| mf_err("SetUINT32(primaries BT709)", e))?;
            out_vid
                .SetUINT32(&MF_MT_TRANSFER_FUNCTION, MFVideoTransFunc_709.0 as u32)
                .map_err(|e| mf_err("SetUINT32(transfer 709)", e))?;
            out_vid
                .SetUINT32(&MF_MT_VIDEO_NOMINAL_RANGE, MFNominalRange_16_235.0 as u32)
                .map_err(|e| mf_err("SetUINT32(16_235)", e))?;
            // Với MFT phần cứng (NVENC/AMF/QSV): đặt High Profile để tăng chất lượng nén (giữ nguyên cấu hình V1 cho CPU để không đổi PTS VFR).
            if gpu.is_some() {
                let _ = out_vid.SetUINT32(&MF_MT_MPEG2_PROFILE, eAVEncH264VProfile_High.0 as u32);
            }

            let stream_idx = writer
                .AddStream(&out_vid)
                .map_err(|e| Error::Encode(format!("AddStream(H.264) lỗi: {e}")))?;

            let in_vid = MFCreateMediaType().map_err(|e| mf_err("MFCreateMediaType(in vid)", e))?;
            in_vid
                .SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Video)
                .map_err(|e| mf_err("SetGUID", e))?;
            in_vid
                .SetGUID(&MF_MT_SUBTYPE, &MFVideoFormat_NV12)
                .map_err(|e| mf_err("SetGUID(NV12)", e))?;
            in_vid
                .SetUINT32(&MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive.0 as u32)
                .map_err(|e| mf_err("SetUINT32(interlace)", e))?;
            in_vid
                .SetUINT64(&MF_MT_FRAME_SIZE, pack_u64(opts.width, opts.height))
                .map_err(|e| mf_err("SetUINT64(frame_size)", e))?;
            in_vid
                .SetUINT64(&MF_MT_FRAME_RATE, pack_u64(opts.fps.num, opts.fps.den))
                .map_err(|e| mf_err("SetUINT64(frame_rate)", e))?;
            in_vid
                .SetUINT32(&MF_MT_YUV_MATRIX, MFVideoTransferMatrix_BT709.0 as u32)
                .map_err(|e| mf_err("SetUINT32(BT709)", e))?;
            in_vid
                .SetUINT32(&MF_MT_VIDEO_PRIMARIES, MFVideoPrimaries_BT709.0 as u32)
                .map_err(|e| mf_err("SetUINT32(in primaries BT709)", e))?;
            in_vid
                .SetUINT32(&MF_MT_TRANSFER_FUNCTION, MFVideoTransFunc_709.0 as u32)
                .map_err(|e| mf_err("SetUINT32(in transfer 709)", e))?;
            in_vid
                .SetUINT32(&MF_MT_VIDEO_NOMINAL_RANGE, MFNominalRange_16_235.0 as u32)
                .map_err(|e| mf_err("SetUINT32(16_235)", e))?;

            writer
                .SetInputMediaType(stream_idx, &in_vid, None)
                .map_err(|e| Error::Encode(format!("SetInputMediaType(NV12) lỗi: {e}")))?;
            stream_idx
        };

        let audio_stream = with_audio.then(|| audio_stream(&writer, opts.audio_bitrate_kbps)).transpose()?;

        unsafe {
            writer
                .BeginWriting()
                .map_err(|e| Error::Encode(format!("BeginWriting lỗi: {e}")))?;
        }

        let (mft_name, actually_hw) = inspect_encoder_mft(&writer, video_stream);
        Ok((writer, video_stream, audio_stream, mft_name, actually_hw))
    }

    /// `true` nếu SinkWriter đang mã hóa H.264 bằng MFT phần cứng (NVENC / AMF / QuickSync).
    pub fn is_hardware(&self) -> bool {
        self.hardware
    }

    /// Tên MFT mã hóa thực tế đang chạy (vd `"NVIDIA H.264 Encoder MFT"` hoặc `"H264 Encoder MFT"`).
    pub fn encoder_mft_name(&self) -> &str {
        &self.encoder_mft_name
    }

    /// Các cảnh báo phát sinh (vd tự động lùi từ phần cứng về CPU).
    pub fn warnings(&self) -> &[String] {
        &self.warnings
    }

    fn next_video_ts_100ns(&mut self, pts: Time) -> i64 {
        let mut ts_100ns = pts.micros() * 10;
        if let Some(prev) = self.last_video_pts_100ns {
            if ts_100ns <= prev {
                ts_100ns = if pts.micros() == 0 {
                    self.opts.fps.frame_time(self.video_frames_written).micros() * 10
                } else {
                    prev + 10
                };
            }
        }
        self.last_video_pts_100ns = Some(ts_100ns);
        self.video_frames_written += 1;

        if self.audio_stream.is_some() && !self.warned_interleave {
            let audio_pts_100ns =
                (self.audio_frames_written as i128 * 10_000_000 / SAMPLE_RATE as i128) as i64;
            if ts_100ns - audio_pts_100ns > 20_000_000 {
                self.warned_interleave = true;
                self.warnings.push(
                    "luồng video đang đi trước audio > 2s — hãy ghi xen kẽ write_frame/write_audio để tránh kẹt bộ đệm MP4 muxer"
                        .into(),
                );
            }
        }
        ts_100ns
    }

    fn ensure_nv12_pool(&mut self) -> Result<Arc<TrackedNv12Pool>> {
        if let Some(ref pool) = self.nv12_pool {
            return Ok(Arc::clone(pool));
        }
        let gpu = self
            .gpu
            .as_ref()
            .ok_or_else(|| Error::Encode("thiếu GpuContext để tạo bể NV12".into()))?;
        let pool = TrackedNv12Pool::new(gpu, self.opts.width, self.opts.height, NV12_POOL_SLOTS)?;
        self.nv12_pool = Some(Arc::clone(&pool));
        Ok(pool)
    }

    fn submit_tracked_nv12(
        &mut self,
        pool: Arc<TrackedNv12Pool>,
        nv12_img: GpuImage,
        pts: Time,
    ) -> Result<()> {
        let ts_100ns = self.next_video_ts_100ns(pts);

        // Lưu ý MF + D3D11: gọi `MFCreateVideoSampleFromSurface(None)` để tạo tracked IMFSample rỗng,
        // rồi gắn `MFCreateDXGISurfaceBuffer(ID3D11Texture2D)` — không truyền trực tiếp D3D11 texture vào
        // `MFCreateVideoSampleFromSurface` vì hàm đó bọc bề mặt theo kiểu D3D9 khiến NVENC trả E_NOTIMPL.
        let sample = unsafe {
            MFCreateVideoSampleFromSurface(None)
                .map_err(|e| mf_err("MFCreateVideoSampleFromSurface(None)", e))?
        };
        unsafe {
            let buf = MFCreateDXGISurfaceBuffer(&ID3D11Texture2D::IID, nv12_img.texture(), 0, false)
                .map_err(|e| mf_err("MFCreateDXGISurfaceBuffer", e))?;
            let len = buf
                .cast::<IMF2DBuffer>()
                .and_then(|b2d| b2d.GetContiguousLength())
                .unwrap_or(self.opts.width * self.opts.height * 3 / 2);
            buf.SetCurrentLength(len)
                .map_err(|e| mf_err("SetCurrentLength(DXGI)", e))?;
            sample
                .AddBuffer(&buf)
                .map_err(|e| mf_err("AddBuffer(DXGI tracked)", e))?;
            sample
                .SetSampleTime(ts_100ns)
                .map_err(|e| mf_err("SetSampleTime(tracked)", e))?;
            sample
                .SetSampleDuration(self.frame_duration_100ns)
                .map_err(|e| mf_err("SetSampleDuration(tracked)", e))?;
        }

        // Gắn callback giải phóng vào IMFTrackedSample: `nv12_img` được chuyển quyền sở hữu
        // sang callback và chỉ quay lại `pool` khi NVENC/SinkWriter thực sự đọc xong.
        let tracked: IMFTrackedSample = sample
            .cast()
            .map_err(|e| mf_err("cast IMFTrackedSample", e))?;
        let cb: IMFAsyncCallback = SampleReleaseCallback::new(pool, nv12_img).into();
        unsafe {
            tracked
                .SetAllocator(&cb, None)
                .map_err(|e| mf_err("IMFTrackedSample::SetAllocator", e))?;
        }
        drop(tracked);

        unsafe {
            self.writer
                .WriteSample(self.video_stream, &sample)
                .map_err(|e| Error::Encode(format!("WriteSample(DXGI tracked) lỗi: {e}")))?;
        }
        Ok(())
    }

    /// Pha 1 của ghi khung GPU: đổi `RGBA -> NV12` (hoặc `CopyResource`) và đẩy `GpuFence`
    /// mà chưa chờ GPU hoàn tất (caller có thể nhả khóa GPU ngay trước khi gọi `submit_prepared_gpu_frame`).
    pub fn prepare_gpu_frame(&mut self, img: &GpuImage, pts: Time) -> Result<PreparedGpuFrame> {
        if self.finalized {
            return Err(Error::Encode("VideoWriter đã đóng (finish)".into()));
        }
        if img.width() != self.opts.width || img.height() != self.opts.height {
            return Err(Error::invalid(
                "video.frame",
                format!(
                    "kích thước GpuImage {}x{} khác cấu hình đầu ra {}x{}",
                    img.width(),
                    img.height(),
                    self.opts.width,
                    self.opts.height
                ),
            ));
        }

        if self.hardware {
            let pool = self.ensure_nv12_pool()?;
            let dst_nv12 = pool.acquire()?;
            let gpu = self
                .gpu
                .as_ref()
                .ok_or_else(|| Error::Encode("thiếu GpuContext".into()))?
                .clone();

            let prep_res: Result<()> = match img.format() {
                GpuFormat::Rgba8 => {
                    rgba_to_nv12(&gpu, img, &dst_nv12).map_err(|e| e.into_core_error())
                }
                GpuFormat::Nv12 => {
                    let _cmd = gpu.lock_command_queue().map_err(|e| e.into_core_error())?;
                    unsafe {
                        gpu.device_context()
                            .CopyResource(dst_nv12.texture(), img.texture());
                    }
                    gpu.check_device_status().map_err(|e| e.into_core_error())
                }
            };
            if let Err(e) = prep_res {
                pool.release(dst_nv12);
                return Err(e);
            }

            let fence = {
                let mut fp = self
                    .fence_pool
                    .lock()
                    .map_err(|_| Error::Other("fence_pool mutex bị poison".into()))?;
                fp.pop()
            };
            let fence = match fence {
                Some(f) => f,
                None => match gpu.create_fence() {
                    Ok(f) => f,
                    Err(e) => {
                        pool.release(dst_nv12);
                        return Err(e.into_core_error());
                    }
                },
            };
            if let Err(e) = gpu.issue_fence(&fence).map_err(|e| e.into_core_error()) {
                pool.release(dst_nv12);
                return Err(e);
            }

            return Ok(PreparedGpuFrame {
                inner: PreparedGpuFrameKind::Hardware {
                    pool,
                    nv12_img: dst_nv12,
                    gpu,
                    fence,
                    pts,
                },
            });
        }

        // Đã fallback CPU: tải khung về RAM rồi ghi bằng đường CPU
        let gpu = self
            .gpu
            .as_ref()
            .ok_or_else(|| Error::Encode("thiếu GpuContext để tải GpuImage về CPU".into()))?;
        let mut frame = match img.format() {
            GpuFormat::Rgba8 => gpu.download(img).map_err(|e| e.into_core_error())?,
            GpuFormat::Nv12 => {
                let tmp = gpu
                    .image(img.width(), img.height(), GpuFormat::Rgba8)
                    .map_err(|e| e.into_core_error())?;
                nz_gpu_d3d11::nv12_to_rgba(gpu, img, &tmp).map_err(|e| e.into_core_error())?;
                gpu.download(&tmp).map_err(|e| e.into_core_error())?
            }
        };
        frame.pts = pts;
        Ok(PreparedGpuFrame {
            inner: PreparedGpuFrameKind::CpuFallback(frame),
        })
    }

    /// Pha 2 của ghi khung GPU: chờ riêng `GpuFence` của khung này (không cần giữ khóa dựng GPU)
    /// rồi nộp `IMFSinkWriter::WriteSample`.
    pub fn submit_prepared_gpu_frame(&mut self, prep: PreparedGpuFrame) -> Result<()> {
        match prep.inner {
            PreparedGpuFrameKind::Hardware {
                pool,
                nv12_img,
                gpu,
                fence,
                pts,
            } => {
                if let Err(e) = gpu.wait_fence(&fence).map_err(|e| e.into_core_error()) {
                    pool.release(nv12_img);
                    return Err(e);
                }
                if let Ok(mut fp) = self.fence_pool.lock() {
                    if fp.len() < NV12_POOL_SLOTS * 2 {
                        fp.push(fence);
                    }
                }
                self.submit_tracked_nv12(pool, nv12_img, pts)
            }
            PreparedGpuFrameKind::CpuFallback(frame) => self.write_frame(&frame),
        }
    }

    /// Ghi khung nằm sẵn trên VRAM (`GpuImage` định dạng `Rgba8` hoặc `Nv12`) vào MP4 không copy RAM.
    ///
    /// - Luôn mượn một bề mặt NV12 độc quyền từ bể `TrackedNv12Pool` (điều áp ngược bằng `IMFTrackedSample`),
    ///   đổi màu `rgba_to_nv12` (hoặc `CopyResource` trên VRAM nếu đầu vào đã là `Nv12`), chờ hàng rào GPU của
    ///   riêng khung đó, rồi mới nộp vào `WriteSample`. Caller được phép drop/tái sử dụng `img` ngay sau khi hàm trả về.
    /// - Lưu ý về fallback giữa chừng: MP4 muxer của Media Foundation không cho phép đổi encoder phần cứng/phần mềm
    ///   ngay trên cùng một `IMFSinkWriter` đang mở; nếu xảy ra lỗi GPU (`DeviceLost`) giữa phiên, hàm trả lỗi rõ ràng
    ///   để lớp điều phối phía trên (ví dụ `FallbackSource`/pipeline) quyết định dựng lại bằng CPU.
    /// - Nếu writer đã lùi về CPU ngay lúc khởi tạo (`!is_hardware()`): tự tải về RAM và gọi đường CPU.
    pub fn write_gpu_frame(&mut self, img: &GpuImage, pts: Time) -> Result<()> {
        let prep = self.prepare_gpu_frame(img, pts)?;
        self.submit_prepared_gpu_frame(prep)
    }

    fn write_cpu_nv12_bytes(&mut self, nv12: &[u8], pts: Time) -> Result<()> {
        let ts_100ns = self.next_video_ts_100ns(pts);
        unsafe {
            let buf = MFCreateMemoryBuffer(nv12.len() as u32)
                .map_err(|e| mf_err("MFCreateMemoryBuffer(video)", e))?;
            let mut ptr = std::ptr::null_mut();
            buf.Lock(&mut ptr, None, None)
                .map_err(|e| mf_err("Buffer::Lock(video)", e))?;
            std::ptr::copy_nonoverlapping(nv12.as_ptr(), ptr, nv12.len());
            buf.Unlock()
                .map_err(|e| mf_err("Buffer::Unlock(video)", e))?;
            buf.SetCurrentLength(nv12.len() as u32)
                .map_err(|e| mf_err("SetCurrentLength(video)", e))?;

            let sample = MFCreateSample().map_err(|e| mf_err("MFCreateSample(video)", e))?;
            sample
                .AddBuffer(&buf)
                .map_err(|e| mf_err("AddBuffer(video)", e))?;
            sample
                .SetSampleTime(ts_100ns)
                .map_err(|e| mf_err("SetSampleTime(video)", e))?;
            sample
                .SetSampleDuration(self.frame_duration_100ns)
                .map_err(|e| mf_err("SetSampleDuration(video)", e))?;

            self.writer
                .WriteSample(self.video_stream, &sample)
                .map_err(|e| Error::Encode(format!("WriteSample(video) lỗi: {e}")))?;
        }
        Ok(())
    }
}

impl VideoWriter for MfVideoWriter {
    fn write_frame(&mut self, frame: &Frame) -> Result<()> {
        if self.finalized {
            return Err(Error::Encode("VideoWriter đã đóng (finish)".into()));
        }
        if frame.width() != self.opts.width || frame.height() != self.opts.height {
            return Err(Error::invalid(
                "video.frame",
                format!(
                    "kích thước khung {}x{} khác cấu hình đầu ra {}x{}",
                    frame.width(),
                    frame.height(),
                    self.opts.width,
                    self.opts.height
                ),
            ));
        }

        // Nếu đang ở chế độ phần cứng và có GpuContext, đẩy thẳng lên GPU để đổi NV12 + NVENC nhanh hơn
        if self.hardware {
            if let Some(gpu) = self.gpu.clone() {
                let g_img = gpu.upload(frame).map_err(|e| e.into_core_error())?;
                return self.write_gpu_frame(&g_img, frame.pts);
            }
        }

        let nv12 = rgba_to_nv12_bt709(frame)?;
        self.write_cpu_nv12_bytes(&nv12, frame.pts)
    }

    fn write_audio(&mut self, audio: &AudioBuffer) -> Result<()> {
        if self.finalized {
            return Err(Error::Encode("VideoWriter đã đóng (finish)".into()));
        }
        let Some(stream_idx) = self.audio_stream else {
            return Ok(());
        };
        send_audio(&self.writer, stream_idx, audio, self.audio_frames_written)?;
        self.audio_frames_written += audio.frames() as u64;
        Ok(())
    }

    fn finish(mut self: Box<Self>) -> Result<()> {
        if self.finalized {
            return Ok(());
        }
        self.finalized = true;
        unsafe {
            self.writer
                .Finalize()
                .map_err(|e| Error::Encode(format!("Finalize MP4 lỗi: {e}")))?;
        }
        let path = self.path.clone();
        // Thả SinkWriter trước để đóng handle file rồi mới kiểm/gắn box `colr` (nclx BT.709 limited)
        // phòng trường hợp MFT/muxer (đặc biệt CPU SW MFT) không tự ghi nhãn màu vào MP4.
        drop(self);
        let _ = ensure_mp4_bt709_colr(&path);
        Ok(())
    }
}

/// Box `colr` (`nclx`) chuẩn ISO/IEC 14496-12 cho BT.709 limited range:
/// primaries=1 (BT.709), transfer=1 (BT.709), matrix=1 (BT.709), full_range_flag=0 (tv/16-235).
const COLR_BT709_LIMITED: [u8; 19] = [
    0, 0, 0, 19, // size = 19
    b'c', b'o', b'l', b'r', // type = "colr"
    b'n', b'c', b'l', b'x', // colour_type = "nclx"
    0, 1, // colour_primaries = 1 (BT.709)
    0, 1, // transfer_characteristics = 1 (BT.709)
    0, 1, // matrix_coefficients = 1 (BT.709)
    0x00, // full_range_flag = 0 (limited / TV range)
];

/// Đọc kích thước (header_len, box_size) của 1 ISO BMFF box tại `off`.
fn read_box_header(buf: &[u8], off: usize) -> Option<(usize, usize, [u8; 4])> {
    if off + 8 > buf.len() {
        return None;
    }
    let sz32 = u32::from_be_bytes([buf[off], buf[off + 1], buf[off + 2], buf[off + 3]]) as usize;
    let ty = [buf[off + 4], buf[off + 5], buf[off + 6], buf[off + 7]];
    if sz32 == 1 {
        if off + 16 > buf.len() {
            return None;
        }
        let sz64 = u64::from_be_bytes(buf[off + 8..off + 16].try_into().ok()?) as usize;
        if sz64 < 16 || off + sz64 > buf.len() {
            return None;
        }
        Some((16, sz64, ty))
    } else if sz32 == 0 {
        Some((8, buf.len() - off, ty))
    } else {
        if sz32 < 8 || off + sz32 > buf.len() {
            return None;
        }
        Some((8, sz32, ty))
    }
}

fn find_child_box(buf: &[u8], start: usize, end: usize, target: &[u8; 4]) -> Option<(usize, usize, usize)> {
    let mut off = start;
    while off + 8 <= end {
        let (hdr, sz, ty) = read_box_header(buf, off)?;
        let box_end = off + sz;
        if box_end > end {
            return None;
        }
        if &ty == target {
            return Some((off, hdr, box_end));
        }
        off = box_end;
    }
    None
}

fn find_video_avc1_chain(buf: &[u8]) -> Option<(Vec<usize>, usize, usize, bool)> {
    let (moov_off, moov_hdr, moov_end) = find_child_box(buf, 0, buf.len(), b"moov")?;
    let mut mdat_off = None;
    let mut top = 0usize;
    while top + 8 <= buf.len() {
        let (_, sz, ty) = read_box_header(buf, top)?;
        if &ty == b"mdat" {
            mdat_off = Some(top);
            break;
        }
        top += sz;
    }
    let moov_before_mdat = mdat_off.is_some_and(|m| moov_off < m);

    let mut off = moov_off + moov_hdr;
    while off + 8 <= moov_end {
        let (trak_hdr, trak_sz, ty) = read_box_header(buf, off)?;
        let trak_end = off + trak_sz;
        if &ty == b"trak" {
            if let Some((mdia_off, mdia_hdr, mdia_end)) = find_child_box(buf, off + trak_hdr, trak_end, b"mdia") {
                if let Some((minf_off, minf_hdr, minf_end)) =
                    find_child_box(buf, mdia_off + mdia_hdr, mdia_end, b"minf")
                {
                    if let Some((stbl_off, stbl_hdr, stbl_end)) =
                        find_child_box(buf, minf_off + minf_hdr, minf_end, b"stbl")
                    {
                        if let Some((stsd_off, stsd_hdr, stsd_end)) =
                            find_child_box(buf, stbl_off + stbl_hdr, stbl_end, b"stsd")
                        {
                            // FullBox stsd: header + 4 (version/flags) + 4 (entry_count)
                            let entries_start = stsd_off + stsd_hdr + 8;
                            if entries_start + 8 <= stsd_end {
                                if let Some((avc1_off, avc1_hdr, avc1_end)) =
                                    find_child_box(buf, entries_start, stsd_end, b"avc1")
                                {
                                    // VisualSampleEntry cố định 78 byte sau header (6+2+16+4+4+4+4+2+32+2+2)
                                    let sub_start = avc1_off + avc1_hdr + 78;
                                    if sub_start <= avc1_end {
                                        let chain = vec![
                                            moov_off, off, mdia_off, minf_off, stbl_off, stsd_off, avc1_off,
                                        ];
                                        return Some((chain, sub_start, avc1_end, moov_before_mdat));
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        off = trak_end;
    }
    None
}

fn shift_chunk_offsets_in_moov(buf: &mut [u8], delta: u64) {
    let Some((moov_off, moov_hdr, moov_end)) = find_child_box(buf, 0, buf.len(), b"moov") else {
        return;
    };
    fn walk(buf: &mut [u8], start: usize, end: usize, delta: u64) {
        let mut off = start;
        while off + 8 <= end {
            let Some((hdr, sz, ty)) = read_box_header(buf, off) else {
                break;
            };
            let box_end = off + sz;
            if box_end > end {
                break;
            }
            if &ty == b"stco" {
                let cnt_off = off + hdr + 4;
                if cnt_off + 4 <= box_end {
                    let count = u32::from_be_bytes(buf[cnt_off..cnt_off + 4].try_into().unwrap()) as usize;
                    let mut p = cnt_off + 4;
                    for _ in 0..count {
                        if p + 4 > box_end {
                            break;
                        }
                        let v = u32::from_be_bytes(buf[p..p + 4].try_into().unwrap()) as u64 + delta;
                        buf[p..p + 4].copy_from_slice(&(v as u32).to_be_bytes());
                        p += 4;
                    }
                }
            } else if &ty == b"co64" {
                let cnt_off = off + hdr + 4;
                if cnt_off + 4 <= box_end {
                    let count = u32::from_be_bytes(buf[cnt_off..cnt_off + 4].try_into().unwrap()) as usize;
                    let mut p = cnt_off + 4;
                    for _ in 0..count {
                        if p + 8 > box_end {
                            break;
                        }
                        let v = u64::from_be_bytes(buf[p..p + 8].try_into().unwrap()) + delta;
                        buf[p..p + 8].copy_from_slice(&v.to_be_bytes());
                        p += 8;
                    }
                }
            } else if matches!(&ty, b"trak" | b"mdia" | b"minf" | b"stbl") {
                walk(buf, off + hdr, box_end, delta);
            }
            off = box_end;
        }
    }
    walk(buf, moov_off + moov_hdr, moov_end, delta);
}

/// Đảm bảo box `avc1` trong file MP4 có nhãn màu `colr` (`nclx` BT.709 limited) để FFmpeg/trình duyệt/YouTube
/// không đoán nhầm BT.601 khi giải mã (đặc biệt khi dùng MFT phần mềm Windows không ghi VUI/colr).
///
/// Đọc qua `Seek` để bỏ qua `mdat` (không nạp toàn bộ video nhiều GB vào RAM).
fn ensure_mp4_bt709_colr(path: &Path) -> std::io::Result<()> {
    use std::io::{Read, Seek, SeekFrom, Write};

    let mut f = std::fs::OpenOptions::new().read(true).write(true).open(path)?;
    let file_len = f.metadata()?.len();
    let mut pos = 0u64;
    let mut moov_span: Option<(u64, u64)> = None;
    let mut mdat_pos: Option<u64> = None;

    while pos + 8 <= file_len {
        f.seek(SeekFrom::Start(pos))?;
        let mut hdr = [0u8; 16];
        let to_read = (file_len - pos).min(16) as usize;
        f.read_exact(&mut hdr[..to_read])?;
        let sz32 = u32::from_be_bytes([hdr[0], hdr[1], hdr[2], hdr[3]]) as u64;
        let ty = [hdr[4], hdr[5], hdr[6], hdr[7]];
        let sz = if sz32 == 1 {
            if to_read < 16 {
                break;
            }
            u64::from_be_bytes(hdr[8..16].try_into().unwrap())
        } else if sz32 == 0 {
            file_len - pos
        } else {
            sz32
        };
        if sz < 8 || pos + sz > file_len {
            break;
        }
        if &ty == b"moov" {
            moov_span = Some((pos, sz));
        } else if &ty == b"mdat" && mdat_pos.is_none() {
            mdat_pos = Some(pos);
        }
        pos += sz;
    }

    let Some((moov_off, moov_sz)) = moov_span else {
        return Ok(());
    };
    let moov_before_mdat = mdat_pos.is_some_and(|m| moov_off < m);
    // Nếu `moov` ở cuối file (chuẩn MF MPEG4MediaSink): chỉ đọc đúng khối `moov` (~vài chục KB).
    if !moov_before_mdat && moov_off + moov_sz == file_len && moov_sz <= 64 * 1024 * 1024 {
        let mut moov = vec![0u8; moov_sz as usize];
        f.seek(SeekFrom::Start(moov_off))?;
        f.read_exact(&mut moov)?;
        let Some((chain, sub_start, avc1_end, _)) = find_video_avc1_chain(&moov) else {
            return Ok(());
        };
        if let Some((colr_off, colr_hdr, colr_end)) = find_child_box(&moov, sub_start, avc1_end, b"colr") {
            if colr_end - colr_off == COLR_BT709_LIMITED.len()
                && &moov[colr_off + colr_hdr..colr_off + colr_hdr + 4] == b"nclx"
                && &moov[colr_off..colr_end] != COLR_BT709_LIMITED.as_slice()
            {
                f.seek(SeekFrom::Start(moov_off + colr_off as u64))?;
                f.write_all(&COLR_BT709_LIMITED)?;
            }
            return Ok(());
        }
        let delta = COLR_BT709_LIMITED.len();
        for &box_off in &chain {
            let sz32 = u32::from_be_bytes(moov[box_off..box_off + 4].try_into().unwrap());
            if sz32 == 1 {
                let sz64 = u64::from_be_bytes(moov[box_off + 8..box_off + 16].try_into().unwrap());
                moov[box_off + 8..box_off + 16].copy_from_slice(&(sz64 + delta as u64).to_be_bytes());
            } else if sz32 >= 8 {
                moov[box_off..box_off + 4].copy_from_slice(&(sz32 + delta as u32).to_be_bytes());
            }
        }
        let mut patched = Vec::with_capacity(moov.len() + delta);
        patched.extend_from_slice(&moov[..avc1_end]);
        patched.extend_from_slice(&COLR_BT709_LIMITED);
        patched.extend_from_slice(&moov[avc1_end..]);
        f.seek(SeekFrom::Start(moov_off))?;
        f.write_all(&patched)?;
        return Ok(());
    }

    // Trường hợp hiếm (`moov` nằm trước `mdat` trên file nhỏ): ghi lại kèm dịch `stco`/`co64`.
    if file_len > 256 * 1024 * 1024 {
        return Ok(());
    }
    drop(f);
    let mut data = std::fs::read(path)?;
    let Some((chain, sub_start, avc1_end, _)) = find_video_avc1_chain(&data) else {
        return Ok(());
    };
    if let Some((colr_off, colr_hdr, colr_end)) = find_child_box(&data, sub_start, avc1_end, b"colr") {
        if colr_end - colr_off == COLR_BT709_LIMITED.len()
            && &data[colr_off + colr_hdr..colr_off + colr_hdr + 4] == b"nclx"
        {
            data[colr_off..colr_end].copy_from_slice(&COLR_BT709_LIMITED);
            std::fs::write(path, &data)?;
        }
        return Ok(());
    }
    let delta = COLR_BT709_LIMITED.len();
    for &box_off in &chain {
        let sz32 = u32::from_be_bytes(data[box_off..box_off + 4].try_into().unwrap());
        if sz32 == 1 {
            let sz64 = u64::from_be_bytes(data[box_off + 8..box_off + 16].try_into().unwrap());
            data[box_off + 8..box_off + 16].copy_from_slice(&(sz64 + delta as u64).to_be_bytes());
        } else if sz32 >= 8 {
            data[box_off..box_off + 4].copy_from_slice(&(sz32 + delta as u32).to_be_bytes());
        }
    }
    let mut out = Vec::with_capacity(data.len() + delta);
    out.extend_from_slice(&data[..avc1_end]);
    out.extend_from_slice(&COLR_BT709_LIMITED);
    out.extend_from_slice(&data[avc1_end..]);
    if moov_before_mdat {
        shift_chunk_offsets_in_moov(&mut out, delta as u64);
    }
    std::fs::write(path, &out)
}

impl Drop for MfVideoWriter {
    fn drop(&mut self) {
        if !self.finalized {
            self.finalized = true;
            match unsafe { self.writer.Finalize() } {
                Ok(()) => eprintln!(
                    "[nz_videoio_mf] cảnh báo: MfVideoWriter bị drop khi chưa gọi finish() — đã tự động Finalize() best-effort để cứu file MP4"
                ),
                Err(e) => eprintln!(
                    "[nz_videoio_mf] cảnh báo: MfVideoWriter bị drop khi chưa gọi finish() và Finalize() best-effort thất bại: {e}"
                ),
            }
        }
    }
}
