//! Cổng đọc/ghi video. Lõi chỉ biết trait này; backend (Media Foundation...) nằm ở crate riêng.
//! Chỉ cần hỗ trợ H.264 + AAC trong MP4. Định dạng khác: trả `Error::Unsupported`.

use crate::audio::AudioBuffer;
use crate::error::Result;
use crate::frame::Frame;
use crate::time::{Rational, Time};

#[derive(Clone, Debug, PartialEq)]
pub struct VideoInfo {
    pub width: u32,
    pub height: u32,
    /// Fps danh nghĩa. Video điện thoại có thể là VFR: backend phải đưa ra khung đúng `pts`
    /// (hoặc chuẩn hóa về CFR), không được để tiếng lệch hình.
    pub fps: Rational,
    pub duration: Time,
    pub has_audio: bool,
}

/// Nguồn video, đọc tuần tự (streaming).
pub trait VideoReader {
    fn info(&self) -> &VideoInfo;

    /// Khung kế tiếp theo thứ tự thời gian, đã là RGBA8 (đổi từ YUV BT.709/BT.601 đúng chuẩn).
    /// `Ok(None)` khi hết.
    fn read_frame(&mut self) -> Result<Option<Frame>>;

    /// Tối đa `max_frames` khung âm thanh (48 kHz stereo f32). `Ok(None)` khi hết hoặc không có tiếng.
    fn read_audio(&mut self, max_frames: usize) -> Result<Option<AudioBuffer>>;
}

#[derive(Clone, Debug, PartialEq)]
pub struct VideoOptions {
    pub width: u32,
    pub height: u32,
    pub fps: Rational,
    pub video_bitrate_kbps: u32,
    pub audio_bitrate_kbps: u32,
}

/// Đích ghi video, ghi tuần tự.
pub trait VideoWriter {
    fn write_frame(&mut self, frame: &Frame) -> Result<()>;
    fn write_audio(&mut self, audio: &AudioBuffer) -> Result<()>;
    /// Đóng file, ghi nốt dữ liệu còn lại. Bắt buộc gọi; bỏ qua có thể để lại file hỏng.
    fn finish(self: Box<Self>) -> Result<()>;

    /// Ghi một ảnh nằm sẵn trên GPU (kiểu do backend quy định, truyền qua `Any`) mà không tải về RAM.
    /// `Ok(true)` = đã ghi; `Ok(false)` = writer này không nhận ảnh GPU → gọi `write_frame` với bản tải về.
    fn write_gpu_image(&mut self, _image: &dyn std::any::Any, _pts: Time) -> Result<bool> {
        Ok(false)
    }

    /// Tên bộ mã hóa thực sự đang dùng (vd `NVIDIA H.264 Encoder MFT`), nếu biết.
    fn encoder_name(&self) -> Option<String> {
        None
    }

    /// Cảnh báo phát sinh khi mở/ghi (vd phải lùi từ mã hóa phần cứng về CPU); gọi xong thì xóa.
    fn drain_warnings(&mut self) -> Vec<String> {
        Vec::new()
    }
}
