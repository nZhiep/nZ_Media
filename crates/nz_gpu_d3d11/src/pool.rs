//! Pool texture trên VRAM theo `(width, height, format)` và kiểu `GpuImage` tự trả về pool khi drop.

#[cfg(windows)]
use std::collections::HashMap;
#[cfg(windows)]
use std::sync::{Arc, Mutex};

use crate::types::{GpuFormat, PoolStats};
#[cfg(windows)]
use crate::error::{map_d3d_err, GpuError, GpuResult};

/// Giới hạn số texture giữ lại trong pool cho mỗi khóa `(w, h, fmt)`.
#[cfg(windows)]
const MAX_CACHED_PER_KEY: usize = 12;

/// Giới hạn tổng VRAM của các texture nằm chờ trong pool (384 MB — dưới ngưỡng 400 MB theo hợp đồng).
#[cfg(windows)]
const MAX_CACHED_BYTES: usize = 384 * 1024 * 1024;

#[cfg(windows)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub(crate) struct PoolKey {
    pub width: u32,
    pub height: u32,
    pub format: GpuFormat,
}

#[cfg(windows)]
pub(crate) struct PooledTexture {
    pub texture: windows::Win32::Graphics::Direct3D11::ID3D11Texture2D,
    pub srv: Option<windows::Win32::Graphics::Direct3D11::ID3D11ShaderResourceView>,
    pub uav: Option<windows::Win32::Graphics::Direct3D11::ID3D11UnorderedAccessView>,
    pub nv12_srvs: Option<(
        windows::Win32::Graphics::Direct3D11::ID3D11ShaderResourceView,
        windows::Win32::Graphics::Direct3D11::ID3D11ShaderResourceView,
    )>,
    pub nv12_uavs: Option<(
        windows::Win32::Graphics::Direct3D11::ID3D11UnorderedAccessView,
        windows::Win32::Graphics::Direct3D11::ID3D11UnorderedAccessView,
    )>,
}

#[cfg(windows)]
pub(crate) struct TexturePoolInner {
    buckets: HashMap<PoolKey, Vec<PooledTexture>>,
    stats: PoolStats,
}

#[cfg(windows)]
impl TexturePoolInner {
    pub fn new() -> Self {
        Self {
            buckets: HashMap::new(),
            stats: PoolStats::default(),
        }
    }

    pub fn take(&mut self, key: PoolKey) -> Option<PooledTexture> {
        let bucket = self.buckets.get_mut(&key)?;
        let item = bucket.pop()?;
        let sz = key.format.byte_size(key.width, key.height);
        self.stats.reused += 1;
        self.stats.cached_count = self.stats.cached_count.saturating_sub(1);
        self.stats.cached_bytes = self.stats.cached_bytes.saturating_sub(sz);
        Some(item)
    }

    pub fn record_created(&mut self) {
        self.stats.created += 1;
    }

    pub fn recycle(&mut self, key: PoolKey, tex: PooledTexture) {
        let sz = key.format.byte_size(key.width, key.height);
        // Nếu quá giới hạn tổng VRAM của pool, thả bớt phần tử từ các bucket khác trước.
        if sz > MAX_CACHED_BYTES {
            drop(tex);
            return;
        }
        while self.stats.cached_bytes + sz > MAX_CACHED_BYTES {
            if !self.evict_one() {
                break;
            }
        }

        let bucket = self.buckets.entry(key).or_default();
        if bucket.len() >= MAX_CACHED_PER_KEY {
            drop(tex);
            return;
        }
        bucket.push(tex);
        self.stats.cached_count += 1;
        self.stats.cached_bytes += sz;
    }

    fn evict_one(&mut self) -> bool {
        let victim_key = self
            .buckets
            .iter()
            .filter(|(_, v)| !v.is_empty())
            .max_by_key(|(k, v)| (v.len(), k.format.byte_size(k.width, k.height)))
            .map(|(k, _)| *k);

        let Some(k) = victim_key else {
            return false;
        };
        if let Some(bucket) = self.buckets.get_mut(&k) {
            if bucket.pop().is_some() {
                let sz = k.format.byte_size(k.width, k.height);
                self.stats.cached_count = self.stats.cached_count.saturating_sub(1);
                self.stats.cached_bytes = self.stats.cached_bytes.saturating_sub(sz);
                return true;
            }
        }
        false
    }

    pub fn stats(&self) -> PoolStats {
        self.stats
    }

    pub fn clear(&mut self) {
        self.buckets.clear();
        self.stats.cached_count = 0;
        self.stats.cached_bytes = 0;
    }
}

/// Ảnh nằm trên VRAM của D3D11. Khi drop sẽ tự trả texture về pool của `GpuContext`.
pub struct GpuImage {
    width: u32,
    height: u32,
    format: GpuFormat,
    #[cfg(windows)]
    slot: Option<PooledTexture>,
    #[cfg(windows)]
    pool: Arc<Mutex<TexturePoolInner>>,
}

// SAFETY: `ID3D11Texture2D` / SRV / UAV là các đối tượng COM free-threaded của D3D11 (bật MultithreadProtected),
// còn `pool` được bảo vệ bằng `Arc<Mutex<TexturePoolInner>>`. Cho phép gửi `GpuImage` qua kênh render∥encode.
#[cfg(windows)]
unsafe impl Send for GpuImage {}
#[cfg(windows)]
unsafe impl Sync for GpuImage {}

impl std::fmt::Debug for GpuImage {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("GpuImage")
            .field("width", &self.width)
            .field("height", &self.height)
            .field("format", &self.format)
            .finish()
    }
}

impl GpuImage {
    #[cfg(windows)]
    pub(crate) fn from_pooled(
        width: u32,
        height: u32,
        format: GpuFormat,
        slot: PooledTexture,
        pool: Arc<Mutex<TexturePoolInner>>,
    ) -> Self {
        Self {
            width,
            height,
            format,
            slot: Some(slot),
            pool,
        }
    }

    pub fn width(&self) -> u32 {
        self.width
    }

    pub fn height(&self) -> u32 {
        self.height
    }

    pub fn format(&self) -> GpuFormat {
        self.format
    }

    /// Kiểm tra hai `GpuImage` có trỏ tới cùng một texture D3D11 gốc hay không (dùng chặn aliasing `src == dst`).
    pub(crate) fn same_resource(&self, other: &GpuImage) -> bool {
        #[cfg(windows)]
        {
            use windows::core::Interface;
            self.texture().as_raw() == other.texture().as_raw()
        }
        #[cfg(not(windows))]
        {
            std::ptr::eq(self, other)
        }
    }

    /// Texture D3D11 gốc (dùng cho các kernel và `nz_videoio_mf`).
    #[cfg(windows)]
    pub fn texture(&self) -> &windows::Win32::Graphics::Direct3D11::ID3D11Texture2D {
        &self.slot.as_ref().expect("GpuImage đã bị drop").texture
    }

    /// SRV cho ảnh `GpuFormat::Rgba8`.
    #[cfg(windows)]
    pub fn srv(&self) -> Option<&windows::Win32::Graphics::Direct3D11::ID3D11ShaderResourceView> {
        self.slot.as_ref().and_then(|s| s.srv.as_ref())
    }

    /// UAV cho ảnh `GpuFormat::Rgba8`.
    #[cfg(windows)]
    pub fn uav(
        &self,
    ) -> Option<&windows::Win32::Graphics::Direct3D11::ID3D11UnorderedAccessView> {
        self.slot.as_ref().and_then(|s| s.uav.as_ref())
    }

    /// Cặp SRV `(Y: R8_UNORM, UV: R8G8_UNORM)` cho ảnh `GpuFormat::Nv12`.
    #[cfg(windows)]
    pub fn nv12_srvs(
        &self,
    ) -> Option<(
        &windows::Win32::Graphics::Direct3D11::ID3D11ShaderResourceView,
        &windows::Win32::Graphics::Direct3D11::ID3D11ShaderResourceView,
    )> {
        self.slot
            .as_ref()
            .and_then(|s| s.nv12_srvs.as_ref())
            .map(|(y, uv)| (y, uv))
    }

    /// Cặp UAV `(Y: R8_UNORM, UV: R8G8_UNORM)` cho ảnh `GpuFormat::Nv12` (khi GPU hỗ trợ phương án 1B).
    #[cfg(windows)]
    pub fn nv12_uavs(
        &self,
    ) -> Option<(
        &windows::Win32::Graphics::Direct3D11::ID3D11UnorderedAccessView,
        &windows::Win32::Graphics::Direct3D11::ID3D11UnorderedAccessView,
    )> {
        self.slot
            .as_ref()
            .and_then(|s| s.nv12_uavs.as_ref())
            .map(|(y, uv)| (y, uv))
    }
}

#[cfg(windows)]
impl Drop for GpuImage {
    fn drop(&mut self) {
        if let Some(slot) = self.slot.take() {
            if let Ok(mut pool) = self.pool.lock() {
                pool.recycle(
                    PoolKey {
                        width: self.width,
                        height: self.height,
                        format: self.format,
                    },
                    slot,
                );
            }
        }
    }
}

#[cfg(windows)]
pub(crate) fn allocate_pooled_texture(
    device: &windows::Win32::Graphics::Direct3D11::ID3D11Device,
    width: u32,
    height: u32,
    format: GpuFormat,
    nv12_uav_supported: bool,
) -> GpuResult<PooledTexture> {
    use windows::Win32::Graphics::Direct3D::D3D_SRV_DIMENSION_TEXTURE2D;
    use windows::Win32::Graphics::Direct3D11::{
        ID3D11ShaderResourceView, ID3D11Texture2D, ID3D11UnorderedAccessView,
        D3D11_BIND_RENDER_TARGET, D3D11_BIND_SHADER_RESOURCE, D3D11_BIND_UNORDERED_ACCESS,
        D3D11_SHADER_RESOURCE_VIEW_DESC, D3D11_SHADER_RESOURCE_VIEW_DESC_0, D3D11_TEX2D_SRV,
        D3D11_TEX2D_UAV, D3D11_TEXTURE2D_DESC, D3D11_UAV_DIMENSION_TEXTURE2D,
        D3D11_UNORDERED_ACCESS_VIEW_DESC, D3D11_UNORDERED_ACCESS_VIEW_DESC_0,
        D3D11_USAGE_DEFAULT,
    };
    use windows::Win32::Graphics::Dxgi::Common::{
        DXGI_FORMAT, DXGI_FORMAT_NV12, DXGI_FORMAT_R8G8B8A8_UNORM, DXGI_FORMAT_R8G8_UNORM,
        DXGI_FORMAT_R8_UNORM, DXGI_SAMPLE_DESC,
    };

    if width == 0 || height == 0 {
        return Err(GpuError::InvalidInput(format!(
            "kích thước texture phải > 0, nhận {width}x{height}"
        )));
    }

    match format {
        GpuFormat::Rgba8 => {
            let desc = D3D11_TEXTURE2D_DESC {
                Width: width,
                Height: height,
                MipLevels: 1,
                ArraySize: 1,
                Format: DXGI_FORMAT_R8G8B8A8_UNORM,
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
            unsafe {
                device
                    .CreateTexture2D(&desc, None, Some(&mut tex))
                    .map_err(|e| map_d3d_err(Some(device), "CreateTexture2D(RGBA8)", e))?;
            }
            let texture = tex.ok_or_else(|| GpuError::Backend("RGBA8 texture null".into()))?;

            let mut srv: Option<ID3D11ShaderResourceView> = None;
            unsafe {
                device
                    .CreateShaderResourceView(&texture, None, Some(&mut srv))
                    .map_err(|e| map_d3d_err(Some(device), "CreateSRV(RGBA8)", e))?;
            }
            let mut uav: Option<ID3D11UnorderedAccessView> = None;
            unsafe {
                device
                    .CreateUnorderedAccessView(&texture, None, Some(&mut uav))
                    .map_err(|e| map_d3d_err(Some(device), "CreateUAV(RGBA8)", e))?;
            }

            Ok(PooledTexture {
                texture,
                srv,
                uav,
                nv12_srvs: None,
                nv12_uavs: None,
            })
        }
        GpuFormat::Nv12 => {
            if !width.is_multiple_of(2) || !height.is_multiple_of(2) {
                return Err(GpuError::InvalidInput(format!(
                    "NV12 yêu cầu kích thước chẵn, nhận {width}x{height}"
                )));
            }

            let try_create = |bind: u32| -> GpuResult<ID3D11Texture2D> {
                let desc = D3D11_TEXTURE2D_DESC {
                    Width: width,
                    Height: height,
                    MipLevels: 1,
                    ArraySize: 1,
                    Format: DXGI_FORMAT_NV12,
                    SampleDesc: DXGI_SAMPLE_DESC {
                        Count: 1,
                        Quality: 0,
                    },
                    Usage: D3D11_USAGE_DEFAULT,
                    BindFlags: bind,
                    CPUAccessFlags: 0,
                    MiscFlags: 0,
                };
                let mut tex: Option<ID3D11Texture2D> = None;
                unsafe {
                    device
                        .CreateTexture2D(&desc, None, Some(&mut tex))
                        .map_err(|e| map_d3d_err(Some(device), "CreateTexture2D(NV12)", e))?;
                }
                tex.ok_or_else(|| GpuError::Backend("NV12 texture null".into()))
            };

            let (texture, has_uav) = if nv12_uav_supported {
                match try_create(
                    (D3D11_BIND_SHADER_RESOURCE.0 | D3D11_BIND_UNORDERED_ACCESS.0) as u32,
                ) {
                    Ok(t) => (t, true),
                    Err(e) if e.is_device_lost() => return Err(e),
                    Err(_) => (
                        try_create(
                            (D3D11_BIND_SHADER_RESOURCE.0 | D3D11_BIND_RENDER_TARGET.0) as u32,
                        )?,
                        false,
                    ),
                }
            } else {
                (
                    try_create(
                        (D3D11_BIND_SHADER_RESOURCE.0 | D3D11_BIND_RENDER_TARGET.0) as u32,
                    )?,
                    false,
                )
            };

            let mk_srv = |fmt: DXGI_FORMAT| -> GpuResult<ID3D11ShaderResourceView> {
                let d = D3D11_SHADER_RESOURCE_VIEW_DESC {
                    Format: fmt,
                    ViewDimension: D3D_SRV_DIMENSION_TEXTURE2D,
                    Anonymous: D3D11_SHADER_RESOURCE_VIEW_DESC_0 {
                        Texture2D: D3D11_TEX2D_SRV {
                            MostDetailedMip: 0,
                            MipLevels: 1,
                        },
                    },
                };
                let mut v = None;
                unsafe {
                    device
                        .CreateShaderResourceView(&texture, Some(&d), Some(&mut v))
                        .map_err(|e| map_d3d_err(Some(device), "CreateSRV(NV12 plane)", e))?;
                }
                v.ok_or_else(|| GpuError::Backend("NV12 SRV null".into()))
            };

            let srv_y = mk_srv(DXGI_FORMAT_R8_UNORM)?;
            let srv_uv = mk_srv(DXGI_FORMAT_R8G8_UNORM)?;

            let nv12_uavs = if has_uav {
                let mk_uav = |fmt: DXGI_FORMAT| -> GpuResult<ID3D11UnorderedAccessView> {
                    let d = D3D11_UNORDERED_ACCESS_VIEW_DESC {
                        Format: fmt,
                        ViewDimension: D3D11_UAV_DIMENSION_TEXTURE2D,
                        Anonymous: D3D11_UNORDERED_ACCESS_VIEW_DESC_0 {
                            Texture2D: D3D11_TEX2D_UAV { MipSlice: 0 },
                        },
                    };
                    let mut v = None;
                    unsafe {
                        device
                            .CreateUnorderedAccessView(&texture, Some(&d), Some(&mut v))
                            .map_err(|e| map_d3d_err(Some(device), "CreateUAV(NV12 plane)", e))?;
                    }
                    v.ok_or_else(|| GpuError::Backend("NV12 UAV null".into()))
                };
                match (mk_uav(DXGI_FORMAT_R8_UNORM), mk_uav(DXGI_FORMAT_R8G8_UNORM)) {
                    (Ok(uy), Ok(uuv)) => Some((uy, uuv)),
                    (Err(e), _) | (_, Err(e)) if e.is_device_lost() => return Err(e),
                    _ => None,
                }
            } else {
                None
            };

            Ok(PooledTexture {
                texture,
                srv: None,
                uav: None,
                nv12_srvs: Some((srv_y, srv_uv)),
                nv12_uavs,
            })
        }
    }
}
