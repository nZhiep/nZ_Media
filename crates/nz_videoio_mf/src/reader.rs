//! Đọc video MP4 (H.264 + AAC) bằng Windows Media Foundation (`IMFSourceReader`).

use std::collections::VecDeque;
use std::path::Path;
use std::sync::Arc;

use nz_core::{AudioBuffer, Error, Frame, Rational, Result, Time, VideoInfo, VideoReader, CHANNELS, SAMPLE_RATE};
use nz_gpu_d3d11::{
    copy_nv12_subresource, nv12_to_rgba_with, GpuContext, GpuFormat, GpuImage, YuvColorSpace,
};
use windows::core::{Interface, GUID, HSTRING};
use windows::Win32::Graphics::Direct3D11::ID3D11Texture2D;
use windows::Win32::Media::MediaFoundation::{
    IMF2DBuffer, IMFAttributes, IMFDXGIBuffer, IMFMediaType, IMFSourceReader, MFCreateAttributes,
    MFCreateMediaType, MFCreateSourceReaderFromURL, MFAudioFormat_AAC, MFAudioFormat_Float,
    MFMediaType_Audio, MFMediaType_Video, MFNominalRange_0_255, MFVideoArea,
    MFVideoFormat_H264, MFVideoFormat_HEVC, MFVideoFormat_NV12, MFVideoTransferMatrix_BT601,
    MFVideoTransferMatrix_BT709, MF_MT_AUDIO_AVG_BYTES_PER_SECOND, MF_MT_AUDIO_BITS_PER_SAMPLE,
    MF_MT_AUDIO_BLOCK_ALIGNMENT, MF_MT_AUDIO_NUM_CHANNELS, MF_MT_AUDIO_SAMPLES_PER_SECOND,
    MF_MT_DEFAULT_STRIDE, MF_MT_FRAME_RATE, MF_MT_FRAME_SIZE, MF_MT_MAJOR_TYPE,
    MF_MT_MINIMUM_DISPLAY_APERTURE, MF_MT_PIXEL_ASPECT_RATIO, MF_MT_SUBTYPE,
    MF_MT_VIDEO_NOMINAL_RANGE, MF_MT_VIDEO_ROTATION, MF_MT_YUV_MATRIX,
    MF_PD_DURATION, MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS,
    MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED, MF_SOURCE_READERF_ENDOFSTREAM,
    MF_SOURCE_READER_D3D_MANAGER, MF_SOURCE_READER_FIRST_AUDIO_STREAM,
    MF_SOURCE_READER_FIRST_VIDEO_STREAM, MF_SOURCE_READER_MEDIASOURCE,
};
use windows::Win32::System::Com::StructuredStorage::{PropVariantClear, PROPVARIANT};
use windows::Win32::System::Variant::{VT_I8, VT_UI8};

use crate::mf_init::{ensure_mf_started, mf_err, unpack_u64};
use crate::yuv::{nv12_to_rgba, ColorMatrix, NominalRange};
use crate::HardwareMode;

const VIDEO_STREAM: u32 = MF_SOURCE_READER_FIRST_VIDEO_STREAM.0 as u32;
const AUDIO_STREAM: u32 = MF_SOURCE_READER_FIRST_AUDIO_STREAM.0 as u32;
const MEDIA_SOURCE: u32 = MF_SOURCE_READER_MEDIASOURCE.0 as u32;

pub struct MfVideoReader {
    reader: IMFSourceReader,
    info: VideoInfo,
    coded_height: u32,
    default_stride: usize,
    matrix: ColorMatrix,
    range: NominalRange,
    rotation_deg: u32,
    pixel_aspect_ratio: (u32, u32),
    video_eof: bool,
    audio_eof: bool,
    /// Hàng đợi mẫu âm thanh f32 stereo 48 kHz đã giải mã sẵn.
    audio_fifo: VecDeque<f32>,
    // Trạng thái V2.1 (giải mã phần cứng DXVA/D3D11 + fallback)
    gpu: Option<Arc<GpuContext>>,
    hardware: bool,
    warnings: Vec<String>,
}

fn read_color_info(mt: &IMFMediaType, height: u32) -> (ColorMatrix, NominalRange) {
    let matrix = unsafe {
        match mt.GetUINT32(&MF_MT_YUV_MATRIX) {
            Ok(v) if v == MFVideoTransferMatrix_BT601.0 as u32 => ColorMatrix::Bt601,
            Ok(v) if v == MFVideoTransferMatrix_BT709.0 as u32 => ColorMatrix::Bt709,
            _ => {
                if height >= 720 {
                    ColorMatrix::Bt709
                } else {
                    ColorMatrix::Bt601
                }
            }
        }
    };
    let range = unsafe {
        match mt.GetUINT32(&MF_MT_VIDEO_NOMINAL_RANGE) {
            Ok(v) if v == MFNominalRange_0_255.0 as u32 => NominalRange::Full,
            _ => NominalRange::Limited,
        }
    };
    (matrix, range)
}

fn read_display_size(mt: &IMFMediaType, fallback_w: u32, fallback_h: u32) -> (u32, u32) {
    let mut blob = [0u8; std::mem::size_of::<MFVideoArea>()];
    let ok = unsafe { mt.GetBlob(&MF_MT_MINIMUM_DISPLAY_APERTURE, &mut blob, None).is_ok() };
    if ok {
        let area: MFVideoArea = unsafe { std::ptr::read_unaligned(blob.as_ptr().cast()) };
        if area.Area.cx > 0 && area.Area.cy > 0 {
            return (area.Area.cx as u32, area.Area.cy as u32);
        }
    }
    (fallback_w, fallback_h)
}

fn read_stride(mt: &IMFMediaType, width: u32) -> usize {
    unsafe {
        match mt.GetUINT32(&MF_MT_DEFAULT_STRIDE) {
            Ok(raw) => (raw as i32).unsigned_abs() as usize,
            Err(_) => width as usize,
        }
    }
}

fn read_rotation_deg(mt: &IMFMediaType) -> u32 {
    unsafe {
        match mt.GetUINT32(&MF_MT_VIDEO_ROTATION) {
            Ok(deg) => match deg % 360 {
                90 => 90,
                180 => 180,
                270 => 270,
                _ => 0,
            },
            Err(_) => 0,
        }
    }
}

fn read_pixel_aspect_ratio(mt: &IMFMediaType) -> (u32, u32) {
    unsafe {
        match mt.GetUINT64(&MF_MT_PIXEL_ASPECT_RATIO) {
            Ok(packed) => {
                let (num, den) = unpack_u64(packed);
                if num > 0 && den > 0 {
                    (num, den)
                } else {
                    (1, 1)
                }
            }
            Err(_) => (1, 1),
        }
    }
}

fn read_duration(reader: &IMFSourceReader) -> Time {
    unsafe {
        match reader.GetPresentationAttribute(MEDIA_SOURCE, &MF_PD_DURATION) {
            Ok(mut pv) => {
                let inner = &*pv.Anonymous.Anonymous;
                let ticks_100ns = if inner.vt == VT_I8 {
                    inner.Anonymous.hVal
                } else if inner.vt == VT_UI8 {
                    inner.Anonymous.uhVal as i64
                } else {
                    0
                };
                let _ = PropVariantClear(&mut pv);
                Time::from_micros(ticks_100ns / 10)
            }
            Err(_) => Time::ZERO,
        }
    }
}

impl MfVideoReader {
    /// Mở file MP4 ở chế độ CPU V1 (giữ nguyên hợp đồng).
    pub fn open(path: impl AsRef<Path>) -> Result<Self> {
        Self::open_with_gpu(path, None, HardwareMode::Off)
    }

    /// Mở file MP4 với tùy chọn giải mã phần cứng DXVA D3D11 (`HardwareMode::Auto | Off | On`)
    /// chia sẻ `IMFDXGIDeviceManager` từ `GpuContext`.
    pub fn open_with_gpu(
        path: impl AsRef<Path>,
        gpu: Option<Arc<GpuContext>>,
        hw_mode: HardwareMode,
    ) -> Result<Self> {
        Self::open_internal(path.as_ref(), gpu, hw_mode, false)
    }

    /// Mở file MP4 ở chế độ chỉ đọc luồng hình (bỏ qua âm thanh) với tùy chọn giải mã phần cứng & HEVC.
    pub fn open_video_only_with_gpu(
        path: impl AsRef<Path>,
        gpu: Option<Arc<GpuContext>>,
        hw_mode: HardwareMode,
        allow_hevc: bool,
    ) -> Result<Self> {
        Self::open_internal_ex(path.as_ref(), gpu, hw_mode, false, true, allow_hevc)
    }

    /// Hỗ trợ kiểm thử fallback: giả lập lỗi khởi tạo giải mã phần cứng để kiểm tra tự lùi về CPU.
    #[doc(hidden)]
    pub fn open_with_gpu_fault_test(
        path: impl AsRef<Path>,
        gpu: Option<Arc<GpuContext>>,
        hw_mode: HardwareMode,
    ) -> Result<Self> {
        Self::open_internal_ex(path.as_ref(), gpu, hw_mode, true, false, false)
    }

    fn open_internal(
        path: &Path,
        gpu: Option<Arc<GpuContext>>,
        hw_mode: HardwareMode,
        simulate_hw_init_error: bool,
    ) -> Result<Self> {
        Self::open_internal_ex(path, gpu, hw_mode, simulate_hw_init_error, false, false)
    }

    fn open_internal_ex(
        path: &Path,
        gpu: Option<Arc<GpuContext>>,
        hw_mode: HardwareMode,
        simulate_hw_init_error: bool,
        video_only: bool,
        allow_hevc: bool,
    ) -> Result<Self> {
        if !path.exists() {
            return Err(Error::Io(std::io::Error::new(
                std::io::ErrorKind::NotFound,
                format!("không tìm thấy file video: {}", path.display()),
            )));
        }
        let ext = path
            .extension()
            .and_then(|s| s.to_str())
            .map(|s| s.to_ascii_lowercase())
            .unwrap_or_default();
        if ext != "mp4" && ext != "m4v" && ext != "mov" {
            return Err(Error::unsupported(format!(
                "container `.{ext}` chưa hỗ trợ (chỉ MP4 chứa H.264 + AAC)"
            )));
        }

        ensure_mf_started()?;

        let mut warnings = Vec::new();
        let want_hw = match hw_mode {
            HardwareMode::Off => false,
            HardwareMode::Auto => gpu.is_some(),
            HardwareMode::On => {
                if gpu.is_none() {
                    return Err(Error::Decode(
                        "chế độ giải mã phần cứng (HardwareMode::On) yêu cầu truyền GpuContext"
                            .into(),
                    ));
                }
                true
            }
        };

        if want_hw {
            let gpu_ref = gpu.as_ref().unwrap();
            let hw_res = if simulate_hw_init_error {
                Err(Error::Decode("giả lập lỗi khởi tạo giải mã phần cứng".into()))
            } else {
                Self::open_source_reader(path, Some(gpu_ref), video_only, allow_hevc)
            };
            match hw_res {
                Ok(mut r) => {
                    r.gpu = gpu;
                    r.hardware = true;
                    r.warnings = warnings;
                    return Ok(r);
                }
                Err(e) => {
                    if hw_mode == HardwareMode::On {
                        return Err(e);
                    }
                    warnings.push(format!(
                        "giải mã H.264 phần cứng thất bại ({e}), tự động chuyển sang CPU"
                    ));
                }
            }
        }

        let mut r = Self::open_source_reader(path, None, video_only, allow_hevc)?;
        r.gpu = gpu;
        r.hardware = false;
        r.warnings = warnings;
        Ok(r)
    }

    fn open_source_reader(
        path: &Path,
        gpu: Option<&GpuContext>,
        video_only: bool,
        allow_hevc: bool,
    ) -> Result<Self> {
        let reader = unsafe {
            let mut attrs: Option<IMFAttributes> = None;
            MFCreateAttributes(&mut attrs, 2).map_err(|e| mf_err("MFCreateAttributes", e))?;
            if let Some(ref a) = attrs {
                if let Some(g) = gpu {
                    a.SetUnknown(&MF_SOURCE_READER_D3D_MANAGER, g.device_manager())
                        .map_err(|e| mf_err("SetUnknown(MF_SOURCE_READER_D3D_MANAGER)", e))?;
                    let _ = a.SetUINT32(&MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS, 1);
                } else {
                    let _ = a.SetUINT32(&MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS, 0);
                }
            }
            let url = HSTRING::from(path.as_os_str());
            MFCreateSourceReaderFromURL(&url, attrs.as_ref())
                .map_err(|e| Error::Decode(format!("không mở được file bằng Media Foundation: {e}")))?
        };

        // 1. Kiểm tra chặt luồng video gốc phải là H.264
        let native_vid = unsafe {
            reader
                .GetNativeMediaType(VIDEO_STREAM, 0)
                .map_err(|e| Error::Decode(format!("file không có luồng video hợp lệ: {e}")))?
        };
        let vid_subtype = unsafe {
            native_vid
                .GetGUID(&MF_MT_SUBTYPE)
                .map_err(|e| mf_err("GetGUID(video subtype)", e))?
        };
        let codec_ok = vid_subtype == MFVideoFormat_H264 || (allow_hevc && vid_subtype == MFVideoFormat_HEVC);
        if !codec_ok {
            return Err(Error::unsupported(format!(
                "chỉ hỗ trợ codec video H.264{} (phát hiện subtype {vid_subtype:?})",
                if allow_hevc { "/HEVC" } else { "" }
            )));
        }

        let (native_w, native_h) = unsafe {
            let packed = native_vid
                .GetUINT64(&MF_MT_FRAME_SIZE)
                .map_err(|e| mf_err("GetUINT64(MF_MT_FRAME_SIZE)", e))?;
            unpack_u64(packed)
        };
        let (disp_w, disp_h) = read_display_size(&native_vid, native_w, native_h);
        let (fps_num, fps_den) = unsafe {
            match native_vid.GetUINT64(&MF_MT_FRAME_RATE) {
                Ok(packed) => {
                    let (n, d) = unpack_u64(packed);
                    if n > 0 && d > 0 { (n, d) } else { (30, 1) }
                }
                Err(_) => (30, 1),
            }
        };
        let fps = Rational::new(fps_num, fps_den)?;
        let (matrix, range) = read_color_info(&native_vid, disp_h);
        let rotation_deg = read_rotation_deg(&native_vid);
        let pixel_aspect_ratio = read_pixel_aspect_ratio(&native_vid);

        // Yêu cầu Media Foundation giải mã video ra NV12 để ta đổi màu chuẩn BT.709/BT.601
        unsafe {
            let out_vid = MFCreateMediaType().map_err(|e| mf_err("MFCreateMediaType(video)", e))?;
            out_vid
                .SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Video)
                .map_err(|e| mf_err("SetGUID(major video)", e))?;
            out_vid
                .SetGUID(&MF_MT_SUBTYPE, &MFVideoFormat_NV12)
                .map_err(|e| mf_err("SetGUID(NV12)", e))?;
            reader
                .SetCurrentMediaType(VIDEO_STREAM, None, &out_vid)
                .map_err(|e| Error::Decode(format!("không thiết lập được giải mã NV12: {e}")))?;
        }

        let cur_vid = unsafe {
            reader
                .GetCurrentMediaType(VIDEO_STREAM)
                .map_err(|e| mf_err("GetCurrentMediaType(video)", e))?
        };
        let (coded_w, coded_h) = unsafe {
            cur_vid
                .GetUINT64(&MF_MT_FRAME_SIZE)
                .map(unpack_u64)
                .unwrap_or((native_w, native_h))
        };
        let default_stride = read_stride(&cur_vid, coded_w);

        // 2. Kiểm tra luồng âm thanh (nếu cần và có thì phải là AAC), yêu cầu xuất f32 stereo 48 kHz
        let has_audio = if video_only {
            unsafe {
                let _ = reader.SetStreamSelection(AUDIO_STREAM, false);
            }
            false
        } else {
            match unsafe { reader.GetNativeMediaType(AUDIO_STREAM, 0) } {
            Ok(native_aud) => {
                let aud_subtype = unsafe {
                    native_aud
                        .GetGUID(&MF_MT_SUBTYPE)
                        .map_err(|e| mf_err("GetGUID(audio subtype)", e))?
                };
                if aud_subtype != MFAudioFormat_AAC {
                    return Err(Error::unsupported(format!(
                        "chỉ hỗ trợ codec âm thanh AAC (phát hiện subtype {aud_subtype:?})"
                    )));
                }
                unsafe {
                    let out_aud =
                        MFCreateMediaType().map_err(|e| mf_err("MFCreateMediaType(audio)", e))?;
                    let block_align = (CHANNELS * 4) as u32;
                    out_aud
                        .SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Audio)
                        .map_err(|e| mf_err("SetGUID(major audio)", e))?;
                    out_aud
                        .SetGUID(&MF_MT_SUBTYPE, &MFAudioFormat_Float)
                        .map_err(|e| mf_err("SetGUID(Float)", e))?;
                    out_aud
                        .SetUINT32(&MF_MT_AUDIO_SAMPLES_PER_SECOND, SAMPLE_RATE)
                        .map_err(|e| mf_err("SetUINT32(sample_rate)", e))?;
                    out_aud
                        .SetUINT32(&MF_MT_AUDIO_NUM_CHANNELS, CHANNELS as u32)
                        .map_err(|e| mf_err("SetUINT32(channels)", e))?;
                    out_aud
                        .SetUINT32(&MF_MT_AUDIO_BITS_PER_SAMPLE, 32)
                        .map_err(|e| mf_err("SetUINT32(bits)", e))?;
                    out_aud
                        .SetUINT32(&MF_MT_AUDIO_BLOCK_ALIGNMENT, block_align)
                        .map_err(|e| mf_err("SetUINT32(block_align)", e))?;
                    out_aud
                        .SetUINT32(&MF_MT_AUDIO_AVG_BYTES_PER_SECOND, SAMPLE_RATE * block_align)
                        .map_err(|e| mf_err("SetUINT32(avg_bytes)", e))?;
                    reader
                        .SetCurrentMediaType(AUDIO_STREAM, None, &out_aud)
                        .map_err(|e| Error::Decode(format!("không thiết lập được giải mã âm thanh 48kHz f32: {e}")))?;
                }
                true
            }
            Err(_) => false,
            }
        };

        let duration = read_duration(&reader);
        let info = VideoInfo {
            width: disp_w,
            height: disp_h,
            fps,
            duration,
            has_audio,
        };

        Ok(Self {
            reader,
            info,
            coded_height: coded_h.max(disp_h),
            default_stride,
            matrix,
            range,
            rotation_deg,
            pixel_aspect_ratio,
            video_eof: false,
            audio_eof: !has_audio,
            audio_fifo: VecDeque::new(),
            gpu: None,
            hardware: false,
            warnings: Vec::new(),
        })
    }

    /// `true` nếu reader đang gắn `IMFDXGIDeviceManager` để giải mã H.264 phần cứng (DXVA D3D11).
    pub fn is_hardware(&self) -> bool {
        self.hardware
    }

    /// Các cảnh báo phát sinh khi khởi tạo/fallback.
    pub fn warnings(&self) -> &[String] {
        &self.warnings
    }

    fn yuv_color_space(&self) -> YuvColorSpace {
        match (self.matrix, self.range) {
            (ColorMatrix::Bt709, NominalRange::Limited) => YuvColorSpace::Bt709Limited,
            (ColorMatrix::Bt601, NominalRange::Limited) => YuvColorSpace::Bt601Limited,
            (ColorMatrix::Bt709, NominalRange::Full) => YuvColorSpace::Bt709Full,
            (ColorMatrix::Bt601, NominalRange::Full) => YuvColorSpace::Bt601Full,
        }
    }

    /// Đọc khung tiếp theo ở dạng `GpuImage(Nv12)` có sẵn SRV trên VRAM (zero-copy `IMFDXGIBuffer`
    /// -> `GetSubresourceIndex` -> `copy_nv12_subresource` cắt đúng kích thước hiển thị).
    ///
    /// Nếu luồng không trả `IMFDXGIBuffer` (ví dụ đã lùi về CPU), tự nạp sang `GpuImage(Nv12)` hoặc trả lỗi nếu thiếu `GpuContext`.
    pub fn read_frame_gpu_nv12(&mut self) -> Result<Option<(GpuImage, Time)>> {
        let gpu = self
            .gpu
            .clone()
            .ok_or_else(|| Error::Decode("read_frame_gpu yêu cầu mở bằng open_with_gpu kèm GpuContext".into()))?;

        if !self.hardware {
            let Some(frame) = self.read_frame()? else {
                return Ok(None);
            };
            let pts = frame.pts;
            let g_rgba = gpu.upload(&frame).map_err(|e| e.into_core_error())?;
            let g_nv12 = gpu
                .image(frame.width(), frame.height(), GpuFormat::Nv12)
                .map_err(|e| e.into_core_error())?;
            nz_gpu_d3d11::rgba_to_nv12(&gpu, &g_rgba, &g_nv12)
                .map_err(|e| e.into_core_error())?;
            return Ok(Some((g_nv12, pts)));
        }

        if self.video_eof {
            return Ok(None);
        }

        loop {
            let mut flags: u32 = 0;
            let mut ts_100ns: i64 = 0;
            let mut sample = None;
            unsafe {
                self.reader
                    .ReadSample(
                        VIDEO_STREAM,
                        0,
                        None,
                        Some(&mut flags),
                        Some(&mut ts_100ns),
                        Some(&mut sample),
                    )
                    .map_err(|e| Error::Decode(format!("ReadSample(video GPU) lỗi: {e}")))?;
            }

            if (flags & MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED.0 as u32) != 0 {
                self.refresh_current_video_layout();
            }
            if (flags & MF_SOURCE_READERF_ENDOFSTREAM.0 as u32) != 0 {
                self.video_eof = true;
                return Ok(None);
            }

            let Some(sample) = sample else {
                continue;
            };

            let pts = Time::from_micros(ts_100ns / 10);
            let buf = unsafe {
                sample
                    .GetBufferByIndex(0)
                    .map_err(|e| Error::Decode(format!("GetBufferByIndex(0) lỗi: {e}")))?
            };

            if let Ok(dxgi_buf) = buf.cast::<IMFDXGIBuffer>() {
                let mut tex_opt: Option<ID3D11Texture2D> = None;
                unsafe {
                    dxgi_buf
                        .GetResource(
                            &ID3D11Texture2D::IID,
                            (&mut tex_opt as *mut Option<ID3D11Texture2D>).cast(),
                        )
                        .map_err(|e| Error::Decode(format!("IMFDXGIBuffer::GetResource lỗi: {e}")))?;
                }
                let src_tex = tex_opt.ok_or_else(|| Error::Decode("texture giải mã null".into()))?;
                let sub_idx = unsafe {
                    dxgi_buf
                        .GetSubresourceIndex()
                        .map_err(|e| Error::Decode(format!("GetSubresourceIndex lỗi: {e}")))?
                };

                let dst_nv12 = gpu
                    .image(self.info.width, self.info.height, GpuFormat::Nv12)
                    .map_err(|e| e.into_core_error())?;
                copy_nv12_subresource(&gpu, &src_tex, sub_idx, &dst_nv12)
                    .map_err(|e| e.into_core_error())?;
                return Ok(Some((dst_nv12, pts)));
            }

            // Dự phòng hiếm gặp: MF trả buffer RAM thay vì IMFDXGIBuffer
            let contig = unsafe {
                sample
                    .ConvertToContiguousBuffer()
                    .map_err(|e| Error::Decode(format!("ConvertToContiguousBuffer lỗi: {e}")))?
            };
            let frame = self.decode_cpu_buffer_to_frame(&contig)?;
            let g_rgba = gpu.upload(&frame).map_err(|e| e.into_core_error())?;
            let dst_nv12 = gpu
                .image(self.info.width, self.info.height, GpuFormat::Nv12)
                .map_err(|e| e.into_core_error())?;
            nz_gpu_d3d11::rgba_to_nv12(&gpu, &g_rgba, &dst_nv12)
                .map_err(|e| e.into_core_error())?;
            return Ok(Some((dst_nv12, pts)));
        }
    }

    /// Đọc khung tiếp theo ở dạng `GpuImage(Rgba8)` nằm sẵn trên VRAM (zero-copy giải mã HW + CS NV12->RGBA8
    /// theo đúng chuẩn màu `BT.709/BT.601`, `Limited/Full` của file gốc).
    pub fn read_frame_gpu(&mut self) -> Result<Option<(GpuImage, Time)>> {
        let gpu = self
            .gpu
            .clone()
            .ok_or_else(|| Error::Decode("read_frame_gpu yêu cầu mở bằng open_with_gpu kèm GpuContext".into()))?;

        if !self.hardware {
            let Some(frame) = self.read_frame()? else {
                return Ok(None);
            };
            let pts = frame.pts;
            let g_rgba = gpu.upload(&frame).map_err(|e| e.into_core_error())?;
            return Ok(Some((g_rgba, pts)));
        }

        let Some((g_nv12, pts)) = self.read_frame_gpu_nv12()? else {
            return Ok(None);
        };
        let g_rgba = gpu
            .image(self.info.width, self.info.height, GpuFormat::Rgba8)
            .map_err(|e| e.into_core_error())?;
        nv12_to_rgba_with(&gpu, &g_nv12, &g_rgba, self.yuv_color_space())
            .map_err(|e| e.into_core_error())?;
        Ok(Some((g_rgba, pts)))
    }

    /// Đọc khung hình kế tiếp có `pts_us >= target_us` ở dạng `GpuImage(Rgba8)` trên VRAM,
    /// bỏ qua nhanh các khung trung gian trước `target_us` mà không sao chép texture hay chạy `nv12_to_rgba`.
    pub fn read_frame_gpu_at_or_after(&mut self, target_us: i64) -> Result<Option<(GpuImage, Time)>> {
        let gpu = self
            .gpu
            .clone()
            .ok_or_else(|| Error::Decode("read_frame_gpu_at_or_after yêu cầu GpuContext".into()))?;

        if !self.hardware {
            let Some(frame) = self.read_frame_cpu_at_or_after(target_us)? else {
                return Ok(None);
            };
            let pts = frame.pts;
            let g_rgba = gpu.upload(&frame).map_err(|e| e.into_core_error())?;
            return Ok(Some((g_rgba, pts)));
        }

        if self.video_eof {
            return Ok(None);
        }

        loop {
            let mut flags: u32 = 0;
            let mut ts_100ns: i64 = 0;
            let mut sample = None;
            unsafe {
                self.reader
                    .ReadSample(
                        VIDEO_STREAM,
                        0,
                        None,
                        Some(&mut flags),
                        Some(&mut ts_100ns),
                        Some(&mut sample),
                    )
                    .map_err(|e| Error::Decode(format!("ReadSample(video skip GPU) lỗi: {e}")))?;
            }

            if (flags & MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED.0 as u32) != 0 {
                self.refresh_current_video_layout();
            }
            if (flags & MF_SOURCE_READERF_ENDOFSTREAM.0 as u32) != 0 {
                self.video_eof = true;
                return Ok(None);
            }

            let Some(sample) = sample else {
                continue;
            };

            let pts_us = ts_100ns / 10;
            if pts_us < target_us {
                continue;
            }
            let pts = Time::from_micros(pts_us);
            let buf = unsafe {
                sample
                    .GetBufferByIndex(0)
                    .map_err(|e| Error::Decode(format!("GetBufferByIndex(0) lỗi: {e}")))?
            };

            let g_nv12 = if let Ok(dxgi_buf) = buf.cast::<IMFDXGIBuffer>() {
                let mut tex_opt: Option<ID3D11Texture2D> = None;
                unsafe {
                    dxgi_buf
                        .GetResource(
                            &ID3D11Texture2D::IID,
                            (&mut tex_opt as *mut Option<ID3D11Texture2D>).cast(),
                        )
                        .map_err(|e| Error::Decode(format!("IMFDXGIBuffer::GetResource lỗi: {e}")))?;
                }
                let src_tex = tex_opt.ok_or_else(|| Error::Decode("texture giải mã null".into()))?;
                let sub_idx = unsafe {
                    dxgi_buf
                        .GetSubresourceIndex()
                        .map_err(|e| Error::Decode(format!("GetSubresourceIndex lỗi: {e}")))?
                };
                let dst_nv12 = gpu
                    .image(self.info.width, self.info.height, GpuFormat::Nv12)
                    .map_err(|e| e.into_core_error())?;
                copy_nv12_subresource(&gpu, &src_tex, sub_idx, &dst_nv12)
                    .map_err(|e| e.into_core_error())?;
                dst_nv12
            } else {
                let contig = unsafe {
                    sample
                        .ConvertToContiguousBuffer()
                        .map_err(|e| Error::Decode(format!("ConvertToContiguousBuffer lỗi: {e}")))?
                };
                let frame = self.decode_cpu_buffer_to_frame(&contig)?;
                let g_rgba = gpu.upload(&frame).map_err(|e| e.into_core_error())?;
                let dst_nv12 = gpu
                    .image(self.info.width, self.info.height, GpuFormat::Nv12)
                    .map_err(|e| e.into_core_error())?;
                nz_gpu_d3d11::rgba_to_nv12(&gpu, &g_rgba, &dst_nv12)
                    .map_err(|e| e.into_core_error())?;
                dst_nv12
            };

            let g_rgba = gpu
                .image(self.info.width, self.info.height, GpuFormat::Rgba8)
                .map_err(|e| e.into_core_error())?;
            nv12_to_rgba_with(&gpu, &g_nv12, &g_rgba, self.yuv_color_space())
                .map_err(|e| e.into_core_error())?;
            return Ok(Some((g_rgba, pts)));
        }
    }

    /// Đọc khung hình kế tiếp có `pts_us >= target_us` ở chế độ CPU, bỏ qua giải mã màu các khung trước `target_us`.
    pub fn read_frame_cpu_at_or_after(&mut self, target_us: i64) -> Result<Option<Frame>> {
        if self.video_eof {
            return Ok(None);
        }
        loop {
            let mut flags: u32 = 0;
            let mut ts_100ns: i64 = 0;
            let mut sample = None;
            unsafe {
                self.reader
                    .ReadSample(
                        VIDEO_STREAM,
                        0,
                        None,
                        Some(&mut flags),
                        Some(&mut ts_100ns),
                        Some(&mut sample),
                    )
                    .map_err(|e| Error::Decode(format!("ReadSample(video skip CPU) lỗi: {e}")))?;
            }

            if (flags & MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED.0 as u32) != 0 {
                self.refresh_current_video_layout();
            }
            if (flags & MF_SOURCE_READERF_ENDOFSTREAM.0 as u32) != 0 {
                self.video_eof = true;
                return Ok(None);
            }

            let Some(sample) = sample else {
                continue;
            };
            let pts_us = ts_100ns / 10;
            if pts_us < target_us {
                continue;
            }
            let buf = unsafe {
                sample
                    .ConvertToContiguousBuffer()
                    .map_err(|e| Error::Decode(format!("ConvertToContiguousBuffer(video) lỗi: {e}")))?
            };
            let mut frame = self.decode_cpu_buffer_to_frame(&buf)?;
            frame.pts = Time::from_micros(pts_us);
            return Ok(Some(frame));
        }
    }

    fn decode_cpu_buffer_to_frame(
        &self,
        buf: &windows::Win32::Media::MediaFoundation::IMFMediaBuffer,
    ) -> Result<Frame> {
        if let Ok(buf2d) = buf.cast::<IMF2DBuffer>() {
            unsafe {
                let mut scan0 = std::ptr::null_mut();
                let mut pitch = 0i32;
                buf2d
                    .Lock2D(&mut scan0, &mut pitch)
                    .map_err(|e| Error::Decode(format!("Lock2D lỗi: {e}")))?;
                let res = (|| {
                    let stride = pitch.unsigned_abs() as usize;
                    let total_len = buf.GetCurrentLength().unwrap_or(0) as usize;
                    let bytes = std::slice::from_raw_parts(scan0, total_len);
                    let coded_h = self.coded_height as usize;
                    let disp_h = self.info.height as usize;
                    let uv_off = if total_len >= stride * coded_h * 3 / 2 {
                        stride * coded_h
                    } else {
                        stride * disp_h
                    };
                    if uv_off > bytes.len() {
                        return Err(Error::Decode("bộ đệm NV12 2D bị cắt cụt".into()));
                    }
                    let (yp, uvp) = bytes.split_at(uv_off);
                    nv12_to_rgba(
                        yp,
                        uvp,
                        stride,
                        stride,
                        self.info.width,
                        self.info.height,
                        self.matrix,
                        self.range,
                    )
                })();
                let _ = buf2d.Unlock2D();
                res
            }
        } else {
            unsafe {
                let mut ptr = std::ptr::null_mut();
                let mut cur_len = 0u32;
                buf.Lock(&mut ptr, None, Some(&mut cur_len))
                    .map_err(|e| Error::Decode(format!("Buffer::Lock(video) lỗi: {e}")))?;
                let res = (|| {
                    let bytes = std::slice::from_raw_parts(ptr, cur_len as usize);
                    let stride = self.default_stride.max(self.info.width as usize);
                    let coded_h = self.coded_height as usize;
                    let disp_h = self.info.height as usize;
                    let uv_off = if bytes.len() >= stride * coded_h * 3 / 2 {
                        stride * coded_h
                    } else {
                        stride * disp_h
                    };
                    if uv_off > bytes.len() {
                        return Err(Error::Decode("bộ đệm NV12 bị cắt cụt".into()));
                    }
                    let (yp, uvp) = bytes.split_at(uv_off);
                    nv12_to_rgba(
                        yp,
                        uvp,
                        stride,
                        stride,
                        self.info.width,
                        self.info.height,
                        self.matrix,
                        self.range,
                    )
                })();
                let _ = buf.Unlock();
                res
            }
        }
    }

    /// Trả về không gian màu gốc đọc từ metadata luồng video (BT.709 hoặc BT.601).
    pub fn color_matrix(&self) -> ColorMatrix {
        self.matrix
    }

    pub fn nominal_range(&self) -> NominalRange {
        self.range
    }

    /// Góc xoay metadata (`MF_MT_VIDEO_ROTATION`: `0`, `90`, `180`, hoặc `270` độ theo chiều kim đồng hồ).
    /// Reader trả điểm ảnh gốc chưa xoay; lớp xử lý phía trên có thể xoay khi cần (ví dụ video điện thoại).
    pub fn rotation_deg(&self) -> u32 {
        self.rotation_deg
    }

    /// Tỉ lệ điểm ảnh (`MF_MT_PIXEL_ASPECT_RATIO`: `(num, den)`, mặc định `(1, 1)` với pixel vuông).
    pub fn pixel_aspect_ratio(&self) -> (u32, u32) {
        self.pixel_aspect_ratio
    }

    /// Nhảy tới thời điểm `time` bằng `IMFSourceReader::SetCurrentPosition`.
    ///
    /// Lưu ý hành vi Media Foundation: lệnh này nhảy tới **keyframe gần nhất ở trước hoặc bằng `time`**,
    /// nên khung đầu tiên đọc sau `seek(time)` có thể có `pts < time`. Caller cần seek chính xác từng khung
    /// hãy bỏ qua các khung có `pts < time`.
    pub fn seek(&mut self, time: Time) -> Result<()> {
        let pos_100ns = time.micros().max(0) * 10;
        let mut pv = PROPVARIANT::default();
        unsafe {
            (*pv.Anonymous.Anonymous).vt = VT_I8;
            (*pv.Anonymous.Anonymous).Anonymous.hVal = pos_100ns;
            let res = self
                .reader
                .SetCurrentPosition(&GUID::zeroed(), &pv)
                .map_err(|e| Error::Decode(format!("seek tới {}us thất bại: {e}", time.micros())));
            let _ = PropVariantClear(&mut pv);
            res?;
        }
        self.video_eof = false;
        self.audio_eof = !self.info.has_audio;
        self.audio_fifo.clear();
        Ok(())
    }

    fn refresh_current_video_layout(&mut self) {
        if let Ok(cur) = unsafe { self.reader.GetCurrentMediaType(VIDEO_STREAM) } {
            if let Ok(packed) = unsafe { cur.GetUINT64(&MF_MT_FRAME_SIZE) } {
                let (cw, ch) = unpack_u64(packed);
                let (dw, dh) = read_display_size(&cur, cw, ch);
                self.info.width = dw;
                self.info.height = dh;
                self.coded_height = ch.max(dh);
                self.default_stride = read_stride(&cur, cw);
                let (m, r) = read_color_info(&cur, dh);
                self.matrix = m;
                self.range = r;
            }
        }
    }
}

impl VideoReader for MfVideoReader {
    fn info(&self) -> &VideoInfo {
        &self.info
    }

    fn read_frame(&mut self) -> Result<Option<Frame>> {
        if self.video_eof {
            return Ok(None);
        }
        if self.hardware && self.gpu.is_some() {
            let Some((g_rgba, pts)) = self.read_frame_gpu()? else {
                return Ok(None);
            };
            let gpu = self.gpu.as_ref().unwrap();
            let mut frame = gpu.download(&g_rgba).map_err(|e| e.into_core_error())?;
            frame.pts = pts;
            return Ok(Some(frame));
        }

        loop {
            let mut flags: u32 = 0;
            let mut ts_100ns: i64 = 0;
            let mut sample = None;
            unsafe {
                self.reader
                    .ReadSample(
                        VIDEO_STREAM,
                        0,
                        None,
                        Some(&mut flags),
                        Some(&mut ts_100ns),
                        Some(&mut sample),
                    )
                    .map_err(|e| Error::Decode(format!("ReadSample(video) lỗi: {e}")))?;
            }

            if (flags & MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED.0 as u32) != 0 {
                self.refresh_current_video_layout();
            }
            if (flags & MF_SOURCE_READERF_ENDOFSTREAM.0 as u32) != 0 {
                self.video_eof = true;
                return Ok(None);
            }

            let Some(sample) = sample else {
                continue;
            };

            let buf = unsafe {
                sample
                    .ConvertToContiguousBuffer()
                    .map_err(|e| Error::Decode(format!("ConvertToContiguousBuffer(video) lỗi: {e}")))?
            };

            let mut frame = self.decode_cpu_buffer_to_frame(&buf)?;
            frame.pts = Time::from_micros(ts_100ns / 10);
            return Ok(Some(frame));
        }
    }

    fn read_audio(&mut self, max_frames: usize) -> Result<Option<AudioBuffer>> {
        if !self.info.has_audio || max_frames == 0 {
            return Ok(None);
        }
        let target_samples = max_frames * CHANNELS;

        while self.audio_fifo.len() < target_samples && !self.audio_eof {
            let mut flags: u32 = 0;
            let mut sample = None;
            unsafe {
                self.reader
                    .ReadSample(
                        AUDIO_STREAM,
                        0,
                        None,
                        Some(&mut flags),
                        None,
                        Some(&mut sample),
                    )
                    .map_err(|e| Error::Decode(format!("ReadSample(audio) lỗi: {e}")))?;
            }
            if (flags & MF_SOURCE_READERF_ENDOFSTREAM.0 as u32) != 0 {
                self.audio_eof = true;
                break;
            }
            let Some(sample) = sample else {
                continue;
            };
            let buf = unsafe {
                sample
                    .ConvertToContiguousBuffer()
                    .map_err(|e| Error::Decode(format!("ConvertToContiguousBuffer(audio) lỗi: {e}")))?
            };
            unsafe {
                let mut ptr = std::ptr::null_mut();
                let mut cur_len = 0u32;
                buf.Lock(&mut ptr, None, Some(&mut cur_len))
                    .map_err(|e| Error::Decode(format!("Buffer::Lock(audio) lỗi: {e}")))?;
                let bytes = std::slice::from_raw_parts(ptr, cur_len as usize);
                for chunk in bytes.as_chunks::<4>().0 {
                    self.audio_fifo.push_back(f32::from_le_bytes(*chunk));
                }
                let _ = buf.Unlock();
            }
        }

        if self.audio_fifo.is_empty() {
            return Ok(None);
        }

        let take = self.audio_fifo.len().min(target_samples);
        // Đảm bảo số mẫu luôn chẵn (stereo)
        let take = take - (take % CHANNELS);
        if take == 0 {
            return Ok(None);
        }
        let samples: Vec<f32> = self.audio_fifo.drain(..take).collect();
        Ok(Some(AudioBuffer::from_interleaved(samples)?))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_missing_file_and_unsupported_container() {
        let missing = MfVideoReader::open("khong_ton_tai_12345.mp4");
        assert!(matches!(missing, Err(Error::Io(_))));

        // Tạo file tạm .mkv để kiểm tra từ chối định dạng gọn
        let tmp = std::env::temp_dir().join("nz_videoio_mf_unsupported_test.mkv");
        std::fs::write(&tmp, b"dummy").unwrap();
        let res = MfVideoReader::open(&tmp);
        let _ = std::fs::remove_file(&tmp);
        assert!(matches!(res, Err(Error::Unsupported(_))));
    }

    #[test]
    fn video_only_and_skip_interval_reading() {
        use crate::writer::MfVideoWriter;
        use nz_core::{VideoOptions, VideoWriter};

        let tmp = std::env::temp_dir().join("nz_videoio_mf_skip_test.mp4");
        let _ = std::fs::remove_file(&tmp);
        {
            let mut w = MfVideoWriter::create(
                &tmp,
                VideoOptions {
                    width: 160,
                    height: 120,
                    fps: Rational::new(10, 1).unwrap(),
                    video_bitrate_kbps: 500,
                    audio_bitrate_kbps: 0,
                },
                false,
            )
            .unwrap();
            for i in 0..10u8 {
                let mut f = Frame::new(160, 120).unwrap();
                for px in f.data_mut().as_chunks_mut::<4>().0 {
                    px[0] = i * 20;
                    px[1] = 40;
                    px[2] = 80;
                    px[3] = 255;
                }
                f.pts = Time::from_micros(i as i64 * 100_000);
                w.write_frame(&f).unwrap();
            }
            Box::new(w).finish().unwrap();
        }
        let mut r = MfVideoReader::open_video_only_with_gpu(&tmp, None, HardwareMode::Off, true).unwrap();
        assert!(!r.info().has_audio);
        let f1 = r.read_frame_cpu_at_or_after(450_000).unwrap().unwrap();
        assert!(f1.pts.micros() >= 450_000);
        let f2 = r.read_frame_cpu_at_or_after(850_000).unwrap().unwrap();
        assert!(f2.pts.micros() >= 850_000);
        drop(r);
        let _ = std::fs::remove_file(&tmp);
    }
}
