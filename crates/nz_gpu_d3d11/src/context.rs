//! `GpuContext`: quản lý thiết bị D3D11, `IMFDXGIDeviceManager`, pool texture, shader, upload/download và đo thời gian GPU.

use nz_core::Frame;

use crate::error::GpuResult;

#[cfg(windows)]
mod imp {
    use std::collections::HashMap;
    use std::ffi::c_void;
    use std::sync::{Arc, Mutex, MutexGuard, OnceLock};

    use nz_core::Frame;
    use windows::core::Interface;
    use windows::Win32::Foundation::{HMODULE, RPC_E_CHANGED_MODE};
    use windows::Win32::Graphics::Direct3D::{
        D3D_DRIVER_TYPE_UNKNOWN, D3D_FEATURE_LEVEL, D3D_FEATURE_LEVEL_11_0, D3D_FEATURE_LEVEL_11_1,
    };
    use windows::Win32::Graphics::Direct3D11::{
        D3D11CreateDevice, ID3D11Buffer, ID3D11Device, ID3D11DeviceContext, ID3D11Multithread,
        ID3D11Texture2D, ID3D11UnorderedAccessView, ID3D11VideoDevice, D3D11_BIND_CONSTANT_BUFFER,
        D3D11_BIND_SHADER_RESOURCE, D3D11_BIND_UNORDERED_ACCESS, D3D11_BUFFER_DESC,
        D3D11_CPU_ACCESS_READ, D3D11_CPU_ACCESS_WRITE, D3D11_CREATE_DEVICE_BGRA_SUPPORT,
        D3D11_CREATE_DEVICE_DEBUG, D3D11_CREATE_DEVICE_VIDEO_SUPPORT,
        D3D11_FORMAT_SUPPORT_TYPED_UNORDERED_ACCESS_VIEW, D3D11_MAPPED_SUBRESOURCE, D3D11_MAP_READ,
        D3D11_MAP_WRITE_DISCARD, D3D11_SDK_VERSION, D3D11_TEX2D_UAV, D3D11_TEXTURE2D_DESC,
        D3D11_UAV_DIMENSION_TEXTURE2D, D3D11_UNORDERED_ACCESS_VIEW_DESC,
        D3D11_UNORDERED_ACCESS_VIEW_DESC_0, D3D11_USAGE_DEFAULT, D3D11_USAGE_DYNAMIC,
        D3D11_USAGE_STAGING, D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE,
        D3D11_VIDEO_PROCESSOR_CONTENT_DESC, D3D11_VIDEO_PROCESSOR_FORMAT_SUPPORT_INPUT,
        D3D11_VIDEO_PROCESSOR_FORMAT_SUPPORT_OUTPUT, D3D11_VIDEO_USAGE_PLAYBACK_NORMAL,
    };
    use windows::Win32::Graphics::Dxgi::Common::{
        DXGI_FORMAT_NV12, DXGI_FORMAT_R8G8B8A8_UNORM, DXGI_FORMAT_R8G8_UNORM, DXGI_FORMAT_R8_UNORM,
        DXGI_RATIONAL, DXGI_SAMPLE_DESC,
    };
    use windows::Win32::Graphics::Dxgi::{
        CreateDXGIFactory1, IDXGIAdapter, IDXGIAdapter1, IDXGIFactory1, DXGI_ADAPTER_FLAG_SOFTWARE,
        DXGI_ERROR_NOT_FOUND,
    };
    use windows::Win32::Media::MediaFoundation::{
        IMFDXGIDeviceManager, MFCreateDXGIDeviceManager, MFStartup, MFSTARTUP_NOSOCKET, MF_VERSION,
    };
    use windows::Win32::System::Com::{CoInitializeEx, COINIT_MULTITHREADED};

    use crate::error::{map_d3d_err, GpuError, GpuResult};
    use crate::pool::{allocate_pooled_texture, GpuImage, PoolKey, TexturePoolInner};
    use crate::shader::Shaders;
    use crate::timer::{EventSync, TimestampQueries};
    use crate::types::{vendor_name_from_id, AdapterInfo, GpuFormat, GpuOptions, PoolStats};

    static MF_STARTED: OnceLock<std::result::Result<(), String>> = OnceLock::new();

    /// Giới hạn tổng bộ nhớ cho pool staging RGBA8 dùng đọc về CPU (64 MB).
    const MAX_STAGING_BYTES: usize = 64 * 1024 * 1024;
    /// Số lượng texture staging tối đa cho cùng một kích thước `(w, h)`.
    const MAX_STAGING_PER_SIZE: usize = 4;

    struct StagingPool {
        buckets: HashMap<(u32, u32), Vec<ID3D11Texture2D>>,
        cached_bytes: usize,
    }

    impl StagingPool {
        fn new() -> Self {
            Self {
                buckets: HashMap::new(),
                cached_bytes: 0,
            }
        }

        fn byte_size(w: u32, h: u32) -> usize {
            (w as usize).saturating_mul(h as usize).saturating_mul(4)
        }

        fn take(&mut self, w: u32, h: u32) -> Option<ID3D11Texture2D> {
            let bucket = self.buckets.get_mut(&(w, h))?;
            let tex = bucket.pop()?;
            self.cached_bytes = self.cached_bytes.saturating_sub(Self::byte_size(w, h));
            if bucket.is_empty() {
                self.buckets.remove(&(w, h));
            }
            Some(tex)
        }

        fn recycle(&mut self, w: u32, h: u32, tex: ID3D11Texture2D) {
            let sz = Self::byte_size(w, h);
            if sz > MAX_STAGING_BYTES {
                drop(tex);
                return;
            }
            while self.cached_bytes.saturating_add(sz) > MAX_STAGING_BYTES {
                let victim = self
                    .buckets
                    .iter()
                    .filter(|(_, v)| !v.is_empty())
                    .max_by_key(|(&(kw, kh), v)| (v.len(), Self::byte_size(kw, kh)))
                    .map(|(&k, _)| k);
                let Some(k) = victim else {
                    break;
                };
                if let Some(b) = self.buckets.get_mut(&k) {
                    if b.pop().is_some() {
                        self.cached_bytes = self
                            .cached_bytes
                            .saturating_sub(Self::byte_size(k.0, k.1));
                    }
                    if b.is_empty() {
                        self.buckets.remove(&k);
                    }
                }
            }
            let bucket = self.buckets.entry((w, h)).or_default();
            if bucket.len() >= MAX_STAGING_PER_SIZE {
                drop(tex);
                return;
            }
            bucket.push(tex);
            self.cached_bytes = self.cached_bytes.saturating_add(sz);
        }

        fn clear(&mut self) {
            self.buckets.clear();
            self.cached_bytes = 0;
        }
    }

    struct StagingGuard<'a> {
        pool: &'a Mutex<StagingPool>,
        w: u32,
        h: u32,
        tex: Option<ID3D11Texture2D>,
    }

    impl<'a> StagingGuard<'a> {
        fn texture(&self) -> &ID3D11Texture2D {
            self.tex.as_ref().expect("staging texture active")
        }
    }

    impl Drop for StagingGuard<'_> {
        fn drop(&mut self) {
            if let Some(tex) = self.tex.take() {
                if let Ok(mut p) = self.pool.lock() {
                    p.recycle(self.w, self.h, tex);
                }
            }
        }
    }

    fn ensure_com_mf() -> GpuResult<()> {
        unsafe {
            let hr = CoInitializeEx(None, COINIT_MULTITHREADED);
            if hr.is_err() && hr != RPC_E_CHANGED_MODE {
                return Err(GpuError::Backend(format!("CoInitializeEx thất bại: {hr:?}")));
            }
        }
        let res = MF_STARTED.get_or_init(|| unsafe {
            MFStartup(MF_VERSION, MFSTARTUP_NOSOCKET)
                .map_err(|e| format!("MFStartup thất bại: {e}"))
        });
        match res {
            Ok(()) => Ok(()),
            Err(msg) => Err(GpuError::Backend(msg.clone())),
        }
    }

    fn utf16z_to_string(buf: &[u16]) -> String {
        let len = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
        String::from_utf16_lossy(&buf[..len])
    }

    fn fl_to_string(fl: D3D_FEATURE_LEVEL) -> String {
        match fl {
            D3D_FEATURE_LEVEL_11_1 => "11_1".to_string(),
            D3D_FEATURE_LEVEL_11_0 => "11_0".to_string(),
            other => format!("0x{:x}", other.0),
        }
    }

    fn probe_nv12_uav(device: &ID3D11Device) -> bool {
        let flags = unsafe { device.CheckFormatSupport(DXGI_FORMAT_NV12) }.unwrap_or(0);
        if (flags & D3D11_FORMAT_SUPPORT_TYPED_UNORDERED_ACCESS_VIEW.0 as u32) == 0 {
            return false;
        }
        let desc = D3D11_TEXTURE2D_DESC {
            Width: 4,
            Height: 4,
            MipLevels: 1,
            ArraySize: 1,
            Format: DXGI_FORMAT_NV12,
            SampleDesc: DXGI_SAMPLE_DESC {
                Count: 1,
                Quality: 0,
            },
            Usage: D3D11_USAGE_DEFAULT,
            BindFlags: (D3D11_BIND_SHADER_RESOURCE.0 | D3D11_BIND_UNORDERED_ACCESS.0) as u32,
            CPUAccessFlags: 0,
            MiscFlags: 0,
        };
        let mut tex: Option<ID3D11Texture2D> = None;
        if unsafe { device.CreateTexture2D(&desc, None, Some(&mut tex)) }.is_err() {
            return false;
        }
        let Some(tex) = tex else {
            return false;
        };
        let check_plane = |fmt| -> bool {
            let d = D3D11_UNORDERED_ACCESS_VIEW_DESC {
                Format: fmt,
                ViewDimension: D3D11_UAV_DIMENSION_TEXTURE2D,
                Anonymous: D3D11_UNORDERED_ACCESS_VIEW_DESC_0 {
                    Texture2D: D3D11_TEX2D_UAV { MipSlice: 0 },
                },
            };
            let mut uav: Option<ID3D11UnorderedAccessView> = None;
            unsafe {
                device
                    .CreateUnorderedAccessView(&tex, Some(&d), Some(&mut uav))
                    .is_ok()
            }
        };
        check_plane(DXGI_FORMAT_R8_UNORM) && check_plane(DXGI_FORMAT_R8G8_UNORM)
    }

    fn probe_nv12_vp(device: &ID3D11Device) -> bool {
        let Ok(vdev) = device.cast::<ID3D11VideoDevice>() else {
            return false;
        };
        let content = D3D11_VIDEO_PROCESSOR_CONTENT_DESC {
            InputFrameFormat: D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE,
            InputFrameRate: DXGI_RATIONAL {
                Numerator: 60,
                Denominator: 1,
            },
            InputWidth: 1920,
            InputHeight: 1080,
            OutputFrameRate: DXGI_RATIONAL {
                Numerator: 60,
                Denominator: 1,
            },
            OutputWidth: 1920,
            OutputHeight: 1080,
            Usage: D3D11_VIDEO_USAGE_PLAYBACK_NORMAL,
        };
        let Ok(vp_enum) = (unsafe { vdev.CreateVideoProcessorEnumerator(&content) }) else {
            return false;
        };
        let nv12_out = unsafe { vp_enum.CheckVideoProcessorFormat(DXGI_FORMAT_NV12) }
            .map(|f| (f & D3D11_VIDEO_PROCESSOR_FORMAT_SUPPORT_OUTPUT.0 as u32) != 0)
            .unwrap_or(false);
        let rgba_in = unsafe { vp_enum.CheckVideoProcessorFormat(DXGI_FORMAT_R8G8B8A8_UNORM) }
            .map(|f| (f & D3D11_VIDEO_PROCESSOR_FORMAT_SUPPORT_INPUT.0 as u32) != 0)
            .unwrap_or(false);
        nv12_out && rgba_in
    }

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct CopyParams {
        width: u32,
        height: u32,
        pad0: u32,
        pad1: u32,
    }

    /// Ngữ cảnh GPU Direct3D 11 dùng chung cho mọi kernel và `nz_videoio_mf`.
    ///
    /// Thứ tự khóa cố định để tránh deadlock tuyệt đối:
    /// `ts_queries` (1) -> `event_sync` (2) -> `cmd_lock` (3) -> `{pool, staging_rgba, cbuffer, large_cbuffer}` (4).
    pub struct GpuContext {
        info: AdapterInfo,
        device: ID3D11Device,
        context: ID3D11DeviceContext,
        manager: IMFDXGIDeviceManager,
        _reset_token: u32,
        shaders: Shaders,
        pool: Arc<Mutex<TexturePoolInner>>,
        staging_rgba: Mutex<StagingPool>,
        cbuffer: Mutex<ID3D11Buffer>,
        large_cbuffer: Mutex<ID3D11Buffer>,
        cmd_lock: Mutex<()>,
        event_sync: Mutex<EventSync>,
        ts_queries: Mutex<TimestampQueries>,
    }

    // SAFETY:
    // - `GpuContext::new` bắt buộc bật và kiểm chứng `ID3D11Multithread::SetMultithreadProtected(true)`
    //   nên từng lời gọi D3D11 COM riêng lẻ (và lời gọi nội bộ từ Media Foundation) an toàn đa luồng.
    // - Mọi chuỗi lệnh đa bước trên immediate context (`write_cbuffer` + `CSSet*` + `Dispatch`,
    //   `UpdateSubresource`, `CopyResource` + `Map` + `Unmap`, `VideoProcessorBlt`, `Query`) đều
    //   được tuần tự hóa bởi `cmd_lock`.
    // - Mỗi lần `download` mượn độc quyền một staging texture từ `staging_rgba` (RAII `StagingGuard`),
    //   không bao giờ chia sẻ cùng staging texture giữa hai luồng.
    unsafe impl Send for GpuContext {}
    unsafe impl Sync for GpuContext {}

    /// Hàng rào sự kiện D3D11 gắn cho từng khung (`D3D11_QUERY_EVENT`), dùng để chờ xong
    /// tác vụ trên một slot mà không làm rỗng toàn bộ pipeline bằng `wait_idle()`.
    pub struct GpuFence {
        inner: EventSync,
    }

    // SAFETY: `ID3D11Query` được tạo trên device đã bật `SetMultithreadProtected(true)`
    // và mỗi `GpuFence` chỉ thuộc sở hữu của một khung đang chờ tại một thời điểm.
    unsafe impl Send for GpuFence {}
    unsafe impl Sync for GpuFence {}

    impl GpuContext {
        /// Khởi tạo `GpuContext` trên adapter được chỉ định hoặc adapter tốt nhất.
        pub fn new(options: GpuOptions) -> GpuResult<Self> {
            ensure_com_mf()?;

            let factory: IDXGIFactory1 = unsafe {
                CreateDXGIFactory1().map_err(|e| map_d3d_err(None, "CreateDXGIFactory1", e))?
            };

            let (chosen_idx, adapter) = select_dxgi_adapter(&factory, options.adapter)?;
            let desc = unsafe {
                adapter
                    .GetDesc1()
                    .map_err(|e| map_d3d_err(None, "IDXGIAdapter1::GetDesc1", e))?
            };

            let base_adapter: IDXGIAdapter = adapter
                .cast()
                .map_err(|e| map_d3d_err(None, "cast IDXGIAdapter", e))?;

            let mut flags = D3D11_CREATE_DEVICE_VIDEO_SUPPORT | D3D11_CREATE_DEVICE_BGRA_SUPPORT;
            if options.debug_layer {
                flags |= D3D11_CREATE_DEVICE_DEBUG;
            }

            let levels = [D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0];
            let mut device: Option<ID3D11Device> = None;
            let mut context: Option<ID3D11DeviceContext> = None;
            let mut actual_fl = D3D_FEATURE_LEVEL::default();

            unsafe {
                D3D11CreateDevice(
                    &base_adapter,
                    D3D_DRIVER_TYPE_UNKNOWN,
                    HMODULE::default(),
                    flags,
                    Some(&levels),
                    D3D11_SDK_VERSION,
                    Some(&mut device),
                    Some(&mut actual_fl),
                    Some(&mut context),
                )
                .map_err(|e| {
                    GpuError::Unsupported(format!(
                        "D3D11CreateDevice trên adapter #{chosen_idx} ({}) thất bại: {e}",
                        utf16z_to_string(&desc.Description)
                    ))
                })?;
            }

            let device =
                device.ok_or_else(|| GpuError::Backend("D3D11CreateDevice trả device null".into()))?;
            let context = context
                .ok_or_else(|| GpuError::Backend("D3D11CreateDevice trả context null".into()))?;

            // Bắt buộc bật bảo vệ đa luồng cho Media Foundation và luồng dựng∥mã hóa.
            let multithread: ID3D11Multithread = device
                .cast()
                .map_err(|e| map_d3d_err(Some(&device), "cast ID3D11Multithread", e))?;
            unsafe {
                // Lưu ý D3D11: SetMultithreadProtected trả về trạng thái *trước đó* (thường FALSE),
                // không phải kết quả lỗi — kiểm tra lại qua GetMultithreadProtected để chắc chắn đã bật.
                let _prev = multithread.SetMultithreadProtected(true);
                if !multithread.GetMultithreadProtected().as_bool() {
                    return Err(GpuError::Backend(
                        "không thể bật ID3D11Multithread::SetMultithreadProtected(true)".into(),
                    ));
                }
            }

            let mut reset_token = 0u32;
            let mut manager: Option<IMFDXGIDeviceManager> = None;
            unsafe {
                MFCreateDXGIDeviceManager(&mut reset_token, &mut manager).map_err(|e| {
                    map_d3d_err(Some(&device), "MFCreateDXGIDeviceManager", e)
                })?;
            }
            let manager = manager
                .ok_or_else(|| GpuError::Backend("MFCreateDXGIDeviceManager null".into()))?;
            unsafe {
                manager
                    .ResetDevice(&device, reset_token)
                    .map_err(|e| map_d3d_err(Some(&device), "ResetDevice", e))?;
            }

            let shaders = Shaders::load_all(&device)?;
            let event_sync = EventSync::new(&device)?;
            let ts_queries = TimestampQueries::new(&device)?;

            // Constant buffer động 256 byte dùng lại cho các kernel nhẹ (tránh cấp phát mỗi khung).
            let cb_desc = D3D11_BUFFER_DESC {
                ByteWidth: 256,
                Usage: D3D11_USAGE_DYNAMIC,
                BindFlags: D3D11_BIND_CONSTANT_BUFFER.0 as u32,
                CPUAccessFlags: D3D11_CPU_ACCESS_WRITE.0 as u32,
                ..Default::default()
            };
            let mut cbuffer: Option<ID3D11Buffer> = None;
            unsafe {
                device
                    .CreateBuffer(&cb_desc, None, Some(&mut cbuffer))
                    .map_err(|e| map_d3d_err(Some(&device), "CreateBuffer(cbuffer)", e))?;
            }
            let cbuffer = cbuffer.ok_or_else(|| GpuError::Backend("cbuffer null".into()))?;

            // Constant buffer động 2048 byte dùng lại cho bảng dữ liệu nhỏ (vd Glitch bands, trọng số blur).
            let lcb_desc = D3D11_BUFFER_DESC {
                ByteWidth: 2048,
                Usage: D3D11_USAGE_DYNAMIC,
                BindFlags: D3D11_BIND_CONSTANT_BUFFER.0 as u32,
                CPUAccessFlags: D3D11_CPU_ACCESS_WRITE.0 as u32,
                ..Default::default()
            };
            let mut large_cbuffer: Option<ID3D11Buffer> = None;
            unsafe {
                device
                    .CreateBuffer(&lcb_desc, None, Some(&mut large_cbuffer))
                    .map_err(|e| map_d3d_err(Some(&device), "CreateBuffer(large_cbuffer)", e))?;
            }
            let large_cbuffer =
                large_cbuffer.ok_or_else(|| GpuError::Backend("large_cbuffer null".into()))?;

            let nv12_uav_supported = probe_nv12_uav(&device);
            let nv12_vp_supported = probe_nv12_vp(&device);

            let luid =
                ((desc.AdapterLuid.HighPart as u64) << 32) | (desc.AdapterLuid.LowPart as u64);
            let info = AdapterInfo {
                index: chosen_idx,
                name: utf16z_to_string(&desc.Description),
                vendor_id: desc.VendorId,
                vendor_name: vendor_name_from_id(desc.VendorId).to_string(),
                device_id: desc.DeviceId,
                dedicated_vram_mb: (desc.DedicatedVideoMemory as u64) / (1024 * 1024),
                shared_memory_mb: (desc.SharedSystemMemory as u64) / (1024 * 1024),
                feature_level: fl_to_string(actual_fl),
                luid,
                luid_hex: format!("0x{luid:016X}"),
                nv12_uav_supported,
                nv12_vp_supported,
            };

            Ok(Self {
                info,
                device,
                context,
                manager,
                _reset_token: reset_token,
                shaders,
                pool: Arc::new(Mutex::new(TexturePoolInner::new())),
                staging_rgba: Mutex::new(StagingPool::new()),
                cbuffer: Mutex::new(cbuffer),
                large_cbuffer: Mutex::new(large_cbuffer),
                cmd_lock: Mutex::new(()),
                event_sync: Mutex::new(event_sync),
                ts_queries: Mutex::new(ts_queries),
            })
        }

        pub fn info(&self) -> &AdapterInfo {
            &self.info
        }

        pub fn device(&self) -> &ID3D11Device {
            &self.device
        }

        pub fn device_context(&self) -> &ID3D11DeviceContext {
            &self.context
        }

        pub fn device_manager(&self) -> &IMFDXGIDeviceManager {
            &self.manager
        }

        pub(crate) fn shaders(&self) -> &Shaders {
            &self.shaders
        }

        /// Khóa tuần tự hàng đợi lệnh của immediate context D3D11.
        ///
        /// Mọi chuỗi lệnh đa bước (`CSSet*` + `Dispatch`, `CopyResource` + `Map`, `CopySubresourceRegion`, ...)
        /// cần giữ khóa này trọn chuỗi để hai luồng không xen ngang trạng thái context hay ghi đè cbuffer.
        pub fn lock_command_queue(&self) -> GpuResult<MutexGuard<'_, ()>> {
            self.cmd_lock
                .lock()
                .map_err(|_| GpuError::Backend("mutex cmd_lock bị poison".into()))
        }

        pub(crate) fn lock_cmd(&self) -> GpuResult<MutexGuard<'_, ()>> {
            self.lock_command_queue()
        }

        /// Kiểm tra xem thiết bị GPU còn hoạt động hay đã bị TDR/reset (`DeviceLost`).
        pub fn check_device_status(&self) -> GpuResult<()> {
            if let Err(e) = unsafe { self.device.GetDeviceRemovedReason() } {
                return Err(map_d3d_err(Some(&self.device), "GetDeviceRemovedReason", e));
            }
            Ok(())
        }

        /// Lấy một `GpuImage` có kích thước `(width, height)` và định dạng `format` từ pool (hoặc cấp phát mới).
        pub fn image(&self, width: u32, height: u32, format: GpuFormat) -> GpuResult<GpuImage> {
            self.check_device_status()?;
            let key = PoolKey {
                width,
                height,
                format,
            };
            if let Ok(mut pool) = self.pool.lock() {
                if let Some(slot) = pool.take(key) {
                    return Ok(GpuImage::from_pooled(
                        width,
                        height,
                        format,
                        slot,
                        Arc::clone(&self.pool),
                    ));
                }
            }
            let slot = allocate_pooled_texture(
                &self.device,
                width,
                height,
                format,
                self.info.nv12_uav_supported,
            )?;
            if let Ok(mut pool) = self.pool.lock() {
                pool.record_created();
            }
            Ok(GpuImage::from_pooled(
                width,
                height,
                format,
                slot,
                Arc::clone(&self.pool),
            ))
        }

        /// Nạp một `nz_core::Frame` (RGBA8) từ RAM lên texture VRAM (lấy từ pool).
        pub fn upload(&self, frame: &Frame) -> GpuResult<GpuImage> {
            let img = self.image(frame.width(), frame.height(), GpuFormat::Rgba8)?;
            {
                let _cmd = self.lock_cmd()?;
                unsafe {
                    self.context.UpdateSubresource(
                        img.texture(),
                        0,
                        None,
                        frame.data().as_ptr().cast::<c_void>(),
                        frame.stride() as u32,
                        0,
                    );
                }
            }
            self.check_device_status()?;
            Ok(img)
        }

        /// Tải một `GpuImage` (RGBA8) từ VRAM về `nz_core::Frame` trên RAM (dùng cho test và fallback).
        pub fn download(&self, image: &GpuImage) -> GpuResult<Frame> {
            if image.format() != GpuFormat::Rgba8 {
                return Err(GpuError::InvalidInput(format!(
                    "download chỉ hỗ trợ GpuFormat::Rgba8, nhận {:?}",
                    image.format()
                )));
            }
            self.check_device_status()?;

            let w = image.width();
            let h = image.height();
            let staging_guard = self.checkout_staging_rgba(w, h)?;
            let staging = staging_guard.texture();
            let mut frame = Frame::new(w, h)?;
            let dst_stride = frame.stride();
            let hu = h as usize;

            // Giữ `cmd_lock` trọn chuỗi CopyResource -> Map -> memcpy -> Unmap, đồng thời mỗi luồng
            // sở hữu độc quyền `staging_guard` từ pool nên 2 luồng download cùng kích thước tuyệt đối không đè nhau.
            let _cmd = self.lock_cmd()?;
            unsafe {
                self.context.CopyResource(staging, image.texture());
            }

            let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
            unsafe {
                self.context
                    .Map(staging, 0, D3D11_MAP_READ, 0, Some(&mut mapped))
                    .map_err(|e| map_d3d_err(Some(&self.device), "Map(staging RGBA8)", e))?;
            }

            let src_pitch = mapped.RowPitch as usize;
            if src_pitch < dst_stride {
                unsafe {
                    self.context.Unmap(staging, 0);
                }
                return Err(GpuError::Backend(format!(
                    "RowPitch staging ({src_pitch}) nhỏ hơn stride ({dst_stride})"
                )));
            }

            unsafe {
                let src_bytes = std::slice::from_raw_parts(
                    mapped.pData.cast::<u8>(),
                    src_pitch.saturating_mul(hu),
                );
                let dst_bytes = frame.data_mut();
                if src_pitch == dst_stride {
                    dst_bytes.copy_from_slice(&src_bytes[..dst_bytes.len()]);
                } else {
                    for row in 0..hu {
                        let s0 = row * src_pitch;
                        let d0 = row * dst_stride;
                        dst_bytes[d0..d0 + dst_stride]
                            .copy_from_slice(&src_bytes[s0..s0 + dst_stride]);
                    }
                }
                self.context.Unmap(staging, 0);
            }

            Ok(frame)
        }

        /// Chạy kernel mẫu `copy.hlsl` sao chép `src` -> `dst` (RGBA8 cùng kích thước) trên GPU.
        pub fn copy(&self, src: &GpuImage, dst: &GpuImage) -> GpuResult<()> {
            if src.format() != GpuFormat::Rgba8 || dst.format() != GpuFormat::Rgba8 {
                return Err(GpuError::InvalidInput(
                    "copy chỉ hỗ trợ GpuFormat::Rgba8".into(),
                ));
            }
            if src.same_resource(dst) {
                return Err(GpuError::InvalidInput(
                    "copy không cho phép src và dst trỏ tới cùng một GpuImage".into(),
                ));
            }
            if src.width() != dst.width() || src.height() != dst.height() {
                return Err(GpuError::InvalidInput(format!(
                    "copy yêu cầu cùng kích thước: src {}x{}, dst {}x{}",
                    src.width(),
                    src.height(),
                    dst.width(),
                    dst.height()
                )));
            }
            self.check_device_status()?;

            let srv = src
                .srv()
                .ok_or_else(|| GpuError::InvalidInput("src thiếu SRV".into()))?;
            let uav = dst
                .uav()
                .ok_or_else(|| GpuError::InvalidInput("dst thiếu UAV".into()))?;

            let params = CopyParams {
                width: src.width(),
                height: src.height(),
                pad0: 0,
                pad1: 0,
            };

            let _cmd = self.lock_cmd()?;
            let cb = self.write_cbuffer(&params)?;
            let gx = src.width().div_ceil(16);
            let gy = src.height().div_ceil(16);

            unsafe {
                self.context.CSSetShader(&self.shaders.copy, None);
                self.context.CSSetConstantBuffers(0, Some(&[Some(cb)]));
                self.context
                    .CSSetShaderResources(0, Some(&[Some(srv.clone())]));
                self.context.CSSetUnorderedAccessViews(
                    0,
                    1,
                    Some([Some(uav.clone())].as_ptr()),
                    None,
                );
                self.context.Dispatch(gx, gy, 1);
                self.context
                    .CSSetUnorderedAccessViews(0, 1, Some([None].as_ptr()), None);
                self.context.CSSetShaderResources(0, Some(&[None]));
            }
            Ok(())
        }

        /// Ghi dữ liệu uniform (tối đa 256 byte) vào constant buffer dùng chung.
        pub(crate) fn write_cbuffer<T: Copy>(&self, data: &T) -> GpuResult<ID3D11Buffer> {
            let size = std::mem::size_of::<T>();
            if size > 256 {
                return Err(GpuError::InvalidInput(format!(
                    "constant buffer vượt quá 256 byte: {size}"
                )));
            }
            let cb_guard = self
                .cbuffer
                .lock()
                .map_err(|_| GpuError::Backend("mutex cbuffer bị poison".into()))?;
            let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
            unsafe {
                self.context
                    .Map(&*cb_guard, 0, D3D11_MAP_WRITE_DISCARD, 0, Some(&mut mapped))
                    .map_err(|e| map_d3d_err(Some(&self.device), "Map(cbuffer)", e))?;
                std::ptr::copy_nonoverlapping(
                    (data as *const T).cast::<u8>(),
                    mapped.pData.cast::<u8>(),
                    size,
                );
                self.context.Unmap(&*cb_guard, 0);
            }
            Ok(cb_guard.clone())
        }

        /// Ghi dữ liệu bảng (tối đa 2048 byte) vào constant buffer lớn dùng chung.
        pub(crate) fn write_large_cbuffer<T: Copy>(&self, data: &T) -> GpuResult<ID3D11Buffer> {
            let size = std::mem::size_of::<T>();
            if size > 2048 {
                return Err(GpuError::InvalidInput(format!(
                    "large constant buffer vượt quá 2048 byte: {size}"
                )));
            }
            let cb_guard = self
                .large_cbuffer
                .lock()
                .map_err(|_| GpuError::Backend("mutex large_cbuffer bị poison".into()))?;
            let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
            unsafe {
                self.context
                    .Map(&*cb_guard, 0, D3D11_MAP_WRITE_DISCARD, 0, Some(&mut mapped))
                    .map_err(|e| map_d3d_err(Some(&self.device), "Map(large_cbuffer)", e))?;
                std::ptr::copy_nonoverlapping(
                    (data as *const T).cast::<u8>(),
                    mapped.pData.cast::<u8>(),
                    size,
                );
                self.context.Unmap(&*cb_guard, 0);
            }
            Ok(cb_guard.clone())
        }

        /// Chờ GPU thực thi xong toàn bộ lệnh đã gửi.
        pub fn wait_idle(&self) -> GpuResult<()> {
            let ev = self
                .event_sync
                .lock()
                .map_err(|_| GpuError::Backend("mutex event_sync bị poison".into()))?;
            {
                let _cmd = self.lock_cmd()?;
                ev.issue(&self.context);
            }
            ev.poll(&self.device, &self.context)
        }

        /// Tạo một hàng rào sự kiện (`D3D11_QUERY_EVENT`) để theo dõi riêng từng khung hình.
        pub fn create_fence(&self) -> GpuResult<GpuFence> {
            Ok(GpuFence {
                inner: EventSync::new(&self.device)?,
            })
        }

        /// Đẩy mốc sự kiện vào hàng đợi GPU và `Flush()` ngay (giữ `cmd_lock` rất ngắn).
        pub fn issue_fence(&self, fence: &GpuFence) -> GpuResult<()> {
            let _cmd = self.lock_cmd()?;
            fence.inner.issue(&self.context);
            Ok(())
        }

        /// Chờ mốc sự kiện của riêng `fence` hoàn tất (không cần giữ `cmd_lock`).
        pub fn wait_fence(&self, fence: &GpuFence) -> GpuResult<()> {
            fence.inner.poll(&self.device, &self.context)
        }

        /// Đo thời gian GPU (ms) cho một khối lệnh bằng `ID3D11Query` (`TIMESTAMP`/`TIMESTAMP_DISJOINT`).
        ///
        /// Lưu ý: an toàn khi closure `f` gọi kernel hoặc `ctx.wait_idle()` bên trong (không deadlock).
        /// Không gọi lồng `measure_gpu_ms` bên trong chính `measure_gpu_ms`.
        pub fn measure_gpu_ms<F>(&self, mut f: F) -> GpuResult<f64>
        where
            F: FnMut(&GpuContext) -> GpuResult<()>,
        {
            let ts = self
                .ts_queries
                .lock()
                .map_err(|_| GpuError::Backend("mutex ts_queries bị poison".into()))?;
            for _attempt in 0..3 {
                self.wait_idle()?;
                {
                    let _cmd = self.lock_cmd()?;
                    ts.begin(&self.context);
                }
                let run_res = f(self);
                {
                    let _cmd = self.lock_cmd()?;
                    ts.end(&self.context);
                }
                run_res?;
                self.wait_idle()?;
                if let Some(ms) = ts.read_ms(&self.device, &self.context)? {
                    return Ok(ms);
                }
            }
            Err(GpuError::Backend(
                "TIMESTAMP_DISJOINT xảy ra liên tiếp 3 lần (xung nhịp GPU không ổn định)".into(),
            ))
        }

        pub fn pool_stats(&self) -> PoolStats {
            self.pool
                .lock()
                .map(|p| p.stats())
                .unwrap_or_default()
        }

        /// Xả toàn bộ texture đang nằm chờ trong pool và staging cache để thu hồi VRAM.
        pub fn clear_pool(&self) {
            if let Ok(mut p) = self.pool.lock() {
                p.clear();
            }
            if let Ok(mut s) = self.staging_rgba.lock() {
                s.clear();
            }
        }

        fn checkout_staging_rgba(&self, w: u32, h: u32) -> GpuResult<StagingGuard<'_>> {
            let cached = {
                let mut pool = self
                    .staging_rgba
                    .lock()
                    .map_err(|_| GpuError::Backend("mutex staging_rgba bị poison".into()))?;
                pool.take(w, h)
            };
            let tex = match cached {
                Some(t) => t,
                None => {
                    let desc = D3D11_TEXTURE2D_DESC {
                        Width: w,
                        Height: h,
                        MipLevels: 1,
                        ArraySize: 1,
                        Format: DXGI_FORMAT_R8G8B8A8_UNORM,
                        SampleDesc: DXGI_SAMPLE_DESC {
                            Count: 1,
                            Quality: 0,
                        },
                        Usage: D3D11_USAGE_STAGING,
                        BindFlags: 0,
                        CPUAccessFlags: D3D11_CPU_ACCESS_READ.0 as u32,
                        MiscFlags: 0,
                    };
                    let mut tex: Option<ID3D11Texture2D> = None;
                    unsafe {
                        self.device
                            .CreateTexture2D(&desc, None, Some(&mut tex))
                            .map_err(|e| {
                                map_d3d_err(Some(&self.device), "CreateTexture2D(staging)", e)
                            })?;
                    }
                    tex.ok_or_else(|| GpuError::Backend("staging texture null".into()))?
                }
            };
            Ok(StagingGuard {
                pool: &self.staging_rgba,
                w,
                h,
                tex: Some(tex),
            })
        }
    }

    fn select_dxgi_adapter(
        factory: &IDXGIFactory1,
        requested: Option<usize>,
    ) -> GpuResult<(usize, IDXGIAdapter1)> {
        if let Some(idx) = requested {
            let adapter = unsafe { factory.EnumAdapters1(idx as u32) }.map_err(|e| {
                if e.code() == DXGI_ERROR_NOT_FOUND {
                    GpuError::NoAdapter(format!("không tìm thấy adapter DXGI #{idx}"))
                } else {
                    map_d3d_err(None, &format!("EnumAdapters1({idx})"), e)
                }
            })?;
            let desc = unsafe {
                adapter
                    .GetDesc1()
                    .map_err(|e| map_d3d_err(None, "GetDesc1", e))?
            };
            if (desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE.0 as u32) != 0 {
                return Err(GpuError::NoAdapter(format!(
                    "adapter #{idx} ({}) là trình dựng phần mềm/WARP, không dùng cho GPU backend",
                    utf16z_to_string(&desc.Description)
                )));
            }
            return Ok((idx, adapter));
        }

        let mut best: Option<((u8, u64), usize, IDXGIAdapter1)> = None;
        let mut idx = 0u32;
        loop {
            match unsafe { factory.EnumAdapters1(idx) } {
                Ok(adapter) => {
                    if let Ok(desc) = unsafe { adapter.GetDesc1() } {
                        let is_sw = (desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE.0 as u32) != 0;
                        if !is_sw {
                            let vendor_rank: u8 = match desc.VendorId {
                                0x10DE => 3, // NVIDIA
                                0x1002 | 0x1022 => 2, // AMD
                                0x8086 => 1, // Intel
                                _ => 0,
                            };
                            let key = (vendor_rank, desc.DedicatedVideoMemory as u64);
                            if best.as_ref().is_none_or(|(bk, _, _)| key > *bk) {
                                best = Some((key, idx as usize, adapter));
                            }
                        }
                    }
                    idx += 1;
                }
                Err(e) if e.code() == DXGI_ERROR_NOT_FOUND => break,
                Err(e) => return Err(map_d3d_err(None, "EnumAdapters1", e)),
            }
        }

        best.map(|(_, i, a)| (i, a)).ok_or_else(|| {
            GpuError::NoAdapter("không tìm thấy adapter GPU phần cứng nào qua DXGI".into())
        })
    }
}

#[cfg(not(windows))]
mod imp {
    use nz_core::Frame;

    use crate::error::{GpuError, GpuResult};
    use crate::pool::GpuImage;
    use crate::types::{AdapterInfo, GpuFormat, GpuOptions, PoolStats};

    pub struct GpuFence;

    pub struct GpuContext {
        _private: (),
    }

    impl GpuContext {
        pub fn new(_options: GpuOptions) -> GpuResult<Self> {
            Err(GpuError::Unsupported(
                "nz_gpu_d3d11 chỉ hỗ trợ trên Windows (Direct3D 11)".into(),
            ))
        }

        pub fn info(&self) -> &AdapterInfo {
            unreachable!()
        }

        pub fn check_device_status(&self) -> GpuResult<()> {
            Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
        }

        pub fn image(&self, _width: u32, _height: u32, _format: GpuFormat) -> GpuResult<GpuImage> {
            Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
        }

        pub fn upload(&self, _frame: &Frame) -> GpuResult<GpuImage> {
            Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
        }

        pub fn download(&self, _image: &GpuImage) -> GpuResult<Frame> {
            Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
        }

        pub fn copy(&self, _src: &GpuImage, _dst: &GpuImage) -> GpuResult<()> {
            Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
        }

        pub fn wait_idle(&self) -> GpuResult<()> {
            Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
        }

        pub fn create_fence(&self) -> GpuResult<GpuFence> {
            Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
        }

        pub fn issue_fence(&self, _fence: &GpuFence) -> GpuResult<()> {
            Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
        }

        pub fn wait_fence(&self, _fence: &GpuFence) -> GpuResult<()> {
            Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
        }

        pub fn measure_gpu_ms<F>(&self, _f: F) -> GpuResult<f64>
        where
            F: FnMut(&GpuContext) -> GpuResult<()>,
        {
            Err(GpuError::Unsupported("chỉ hỗ trợ trên Windows".into()))
        }

        pub fn pool_stats(&self) -> PoolStats {
            PoolStats::default()
        }

        pub fn clear_pool(&self) {}
    }
}

pub use imp::{GpuContext, GpuFence};

/// Kiểm tra nhanh `GpuContext` có nhận được `Frame` hợp lệ hay không (tiện cho test).
pub fn upload_roundtrip(ctx: &GpuContext, frame: &Frame) -> GpuResult<Frame> {
    let gpu = ctx.upload(frame)?;
    ctx.download(&gpu)
}
