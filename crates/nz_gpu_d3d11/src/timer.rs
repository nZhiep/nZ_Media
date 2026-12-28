//! Đồng bộ GPU (`D3D11_QUERY_EVENT`) và đo thời gian GPU (`TIMESTAMP` / `TIMESTAMP_DISJOINT`).
//!
//! Mọi vòng chờ `GetData` đều có kiểm tra `GetDeviceRemovedReason`, lùi CPU (tránh đốt 100% nhân),
//! và giới hạn thời gian tối đa để không bao giờ treo vô hạn khi driver gặp sự cố.

#[cfg(windows)]
use std::ffi::c_void;
#[cfg(windows)]
use std::time::{Duration, Instant};

#[cfg(windows)]
use windows::Win32::Graphics::Direct3D11::{
    ID3D11Device, ID3D11DeviceContext, ID3D11Query, D3D11_QUERY_DATA_TIMESTAMP_DISJOINT,
    D3D11_QUERY_DESC, D3D11_QUERY_EVENT, D3D11_QUERY_TIMESTAMP, D3D11_QUERY_TIMESTAMP_DISJOINT,
};

#[cfg(windows)]
use crate::error::{map_d3d_err, GpuError, GpuResult};

/// Giới hạn tối đa chờ 1 truy vấn GPU trước khi báo lỗi timeout (tránh treo vô hạn nếu driver kẹt).
#[cfg(windows)]
const GPU_QUERY_TIMEOUT: Duration = Duration::from_secs(10);

#[cfg(windows)]
fn backoff_and_check(
    device: &ID3D11Device,
    ctx_label: &str,
    spins: &mut u32,
    start: Instant,
) -> GpuResult<()> {
    *spins += 1;
    if (*spins).is_multiple_of(256) {
        if let Err(reason) = unsafe { device.GetDeviceRemovedReason() } {
            return Err(map_d3d_err(Some(device), ctx_label, reason));
        }
        if start.elapsed() > GPU_QUERY_TIMEOUT {
            return Err(GpuError::Backend(format!(
                "{ctx_label}: quá thời gian chờ GPU ({}s)",
                GPU_QUERY_TIMEOUT.as_secs()
            )));
        }
    }
    if *spins < 64 {
        std::thread::yield_now();
    } else {
        // Lùi nhẹ để không đốt 100% một nhân CPU khi chờ GPU dài (ví dụ 4K nặng).
        std::thread::sleep(Duration::from_micros(50));
    }
    Ok(())
}

/// Truy vấn sự kiện dùng riêng cho `wait_idle` (tách khỏi `TimestampQueries` để `measure_gpu_ms`
/// không bao giờ tự deadlock khi closure bên trong gọi `ctx.wait_idle()`).
#[cfg(windows)]
pub(crate) struct EventSync {
    event: ID3D11Query,
}

#[cfg(windows)]
impl EventSync {
    pub fn new(device: &ID3D11Device) -> GpuResult<Self> {
        let desc = D3D11_QUERY_DESC {
            Query: D3D11_QUERY_EVENT,
            MiscFlags: 0,
        };
        let mut q: Option<ID3D11Query> = None;
        unsafe {
            device
                .CreateQuery(&desc, Some(&mut q))
                .map_err(|e| map_d3d_err(Some(device), "CreateQuery(EVENT)", e))?;
        }
        let event = q.ok_or_else(|| GpuError::Backend("CreateQuery(EVENT) trả về null".into()))?;
        Ok(Self { event })
    }

    /// Đẩy mốc sự kiện vào hàng đợi lệnh GPU (cần gọi dưới `cmd_lock`).
    pub fn issue(&self, ctx: &ID3D11DeviceContext) {
        unsafe {
            ctx.End(&self.event);
            ctx.Flush();
        }
    }

    /// Chờ mốc sự kiện vừa đẩy hoàn tất (có thể gọi ngoài `cmd_lock` miễn vẫn giữ khóa `event_sync`).
    pub fn poll(&self, device: &ID3D11Device, ctx: &ID3D11DeviceContext) -> GpuResult<()> {
        let mut done = 0u32;
        let mut spins = 0u32;
        let start = Instant::now();
        while done == 0 {
            if let Err(e) = unsafe {
                ctx.GetData(
                    &self.event,
                    Some((&mut done as *mut u32).cast::<c_void>()),
                    4,
                    0,
                )
            } {
                return Err(map_d3d_err(Some(device), "GetData(EVENT)", e));
            }
            if done == 0 {
                backoff_and_check(device, "wait_idle", &mut spins, start)?;
            }
        }
        Ok(())
    }
}

#[cfg(windows)]
pub(crate) struct TimestampQueries {
    disjoint: ID3D11Query,
    ts_start: ID3D11Query,
    ts_end: ID3D11Query,
}

#[cfg(windows)]
impl TimestampQueries {
    pub fn new(device: &ID3D11Device) -> GpuResult<Self> {
        let mk = |qtype| -> GpuResult<ID3D11Query> {
            let desc = D3D11_QUERY_DESC {
                Query: qtype,
                MiscFlags: 0,
            };
            let mut q: Option<ID3D11Query> = None;
            unsafe {
                device
                    .CreateQuery(&desc, Some(&mut q))
                    .map_err(|e| map_d3d_err(Some(device), "CreateQuery(TS)", e))?;
            }
            q.ok_or_else(|| GpuError::Backend("CreateQuery(TS) trả về null".into()))
        };
        Ok(Self {
            disjoint: mk(D3D11_QUERY_TIMESTAMP_DISJOINT)?,
            ts_start: mk(D3D11_QUERY_TIMESTAMP)?,
            ts_end: mk(D3D11_QUERY_TIMESTAMP)?,
        })
    }

    pub fn begin(&self, ctx: &ID3D11DeviceContext) {
        unsafe {
            ctx.Begin(&self.disjoint);
            ctx.End(&self.ts_start);
        }
    }

    pub fn end(&self, ctx: &ID3D11DeviceContext) {
        unsafe {
            ctx.End(&self.ts_end);
            ctx.End(&self.disjoint);
        }
    }

    /// Đọc kết quả (ms) sau khi `wait_idle` đã hoàn tất. Trả `Ok(None)` nếu bị disjoint (cần đo lại).
    pub fn read_ms(
        &self,
        device: &ID3D11Device,
        ctx: &ID3D11DeviceContext,
    ) -> GpuResult<Option<f64>> {
        let start = Instant::now();

        let mut dj = D3D11_QUERY_DATA_TIMESTAMP_DISJOINT::default();
        let mut spins = 0u32;
        while dj.Frequency == 0 {
            if let Err(e) = unsafe {
                ctx.GetData(
                    &self.disjoint,
                    Some((&mut dj as *mut D3D11_QUERY_DATA_TIMESTAMP_DISJOINT).cast::<c_void>()),
                    std::mem::size_of::<D3D11_QUERY_DATA_TIMESTAMP_DISJOINT>() as u32,
                    0,
                )
            } {
                return Err(map_d3d_err(Some(device), "GetData(DISJOINT)", e));
            }
            if dj.Frequency == 0 {
                backoff_and_check(device, "measure_ms(disjoint)", &mut spins, start)?;
            }
        }

        let mut t0 = 0u64;
        spins = 0;
        while t0 == 0 {
            if let Err(e) = unsafe {
                ctx.GetData(
                    &self.ts_start,
                    Some((&mut t0 as *mut u64).cast::<c_void>()),
                    8,
                    0,
                )
            } {
                return Err(map_d3d_err(Some(device), "GetData(ts_start)", e));
            }
            if t0 == 0 {
                backoff_and_check(device, "measure_ms(ts_start)", &mut spins, start)?;
            }
        }

        let mut t1 = 0u64;
        spins = 0;
        while t1 == 0 {
            if let Err(e) = unsafe {
                ctx.GetData(
                    &self.ts_end,
                    Some((&mut t1 as *mut u64).cast::<c_void>()),
                    8,
                    0,
                )
            } {
                return Err(map_d3d_err(Some(device), "GetData(ts_end)", e));
            }
            if t1 == 0 {
                backoff_and_check(device, "measure_ms(ts_end)", &mut spins, start)?;
            }
        }

        if !dj.Disjoint.as_bool() && dj.Frequency > 0 {
            Ok(Some(
                ((t1.saturating_sub(t0)) as f64 / dj.Frequency as f64) * 1000.0,
            ))
        } else {
            Ok(None)
        }
    }
}
