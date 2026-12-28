//! Khởi tạo COM + Windows Media Foundation an toàn một lần cho tiến trình và các hàm tiện ích.

use std::sync::OnceLock;

use nz_core::{Error, Result};
use windows::Win32::Foundation::RPC_E_CHANGED_MODE;
use windows::Win32::Media::MediaFoundation::{MFStartup, MFSTARTUP_NOSOCKET, MF_VERSION};
use windows::Win32::System::Com::{CoInitializeEx, COINIT_MULTITHREADED};

static MF_STARTED: OnceLock<std::result::Result<(), String>> = OnceLock::new();

/// Đảm bảo COM trên luồng hiện tại và Media Foundation của tiến trình đã khởi tạo.
pub fn ensure_mf_started() -> Result<()> {
    // Khởi tạo COM trên luồng gọi (chấp nhận nếu luồng đã khởi tạo ở chế độ STA).
    unsafe {
        let hr = CoInitializeEx(None, COINIT_MULTITHREADED);
        if hr.is_err() && hr != RPC_E_CHANGED_MODE {
            return Err(Error::Other(format!("CoInitializeEx thất bại: {hr:?}")));
        }
    }

    let res = MF_STARTED.get_or_init(|| unsafe {
        MFStartup(MF_VERSION, MFSTARTUP_NOSOCKET)
            .map_err(|e| format!("MFStartup thất bại: {e}"))
    });

    match res {
        Ok(()) => Ok(()),
        Err(msg) => Err(Error::Other(msg.clone())),
    }
}

#[inline]
pub fn pack_u64(hi: u32, lo: u32) -> u64 {
    ((hi as u64) << 32) | (lo as u64)
}

#[inline]
pub fn unpack_u64(v: u64) -> (u32, u32) {
    ((v >> 32) as u32, (v & 0xFFFF_FFFF) as u32)
}

pub fn mf_err(ctx: &str, e: windows::core::Error) -> Error {
    Error::Other(format!("{ctx}: {e}"))
}
