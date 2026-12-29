//! `nz_ai` — quản lý kho model và điều phối sidecar AI không-CUDA cho `nZ_Media`.
//!
//! Các module hiện có:
//! - `models`: danh mục, tải nguyên tử (`.part` + resume), kiểm chứng SHA-256 ghim sẵn, giải nén an toàn chống Zip Slip, xóa.
//! - `audio_prep`: chuẩn hóa streaming WAV/MP3/MP4/M4V/MOV về WAV 16 kHz mono PCM16 (không cần FFmpeg).
//! - `transcribe`: nhận dạng lời nói qua `whisper.cpp` (`NZM-AI/whisper/`), Vulkan/CPU, VAD, word timestamps, zlib compression ratio, cache BLAKE3.
//! - `separate`: tách giọng / nhạc nền qua `tools/separate_dml.py` (MDX-Net ONNX DirectML/CPU).
//! - `classify`: phân loại speech / sing / music qua `tools/classify_dml.py` (YAMNet ONNX DirectML/CPU).
//! - `tts`: tổng hợp giọng đọc tiếng Việt qua `tools/tts_dml.py` (VieNeu-TTS ONNX DirectML/CPU).

pub mod audio_prep;
pub mod classify;
pub mod models;
pub mod separate;
pub mod sha256;
pub mod transcribe;
pub mod tts;

pub use audio_prep::{prepare_wav_16k, PreparedAudio};
pub use classify::{find_classify_script, run_classify, ClassifyReport, ClassifyRequest, ClassifyScore};
pub use models::{
    download_model, find_spec, list_models, remove_model, resolve_ai_dir, resolve_models_dir,
    verify_models, ModelKind, ModelSpec, ModelStatus, VerifyResult, CATALOG,
};
pub use separate::{find_python, find_separate_script, run_separate, SeparateReport, SeparateRequest};
pub use transcribe::{
    parse_whisper_json, run_transcribe, Segment, TranscribeReport, TranscribeRequest, Word,
    DEFAULT_ASR_MODEL,
};
pub use tts::{find_tts_script, run_tts, run_tts_list_voices, TtsRequest, VALID_TTS_MODES};
