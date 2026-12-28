//! Copy compatible independently encoded closed H.264 shots. Encode PCM only once.
use crate::{
    mf_init::{ensure_mf_started, unpack_u64},
    writer::{audio_stream, send_audio},
};
use nz_core::{AudioBuffer, Error, Result, SAMPLE_RATE};
use std::path::{Path, PathBuf};
use windows::{core::HSTRING, Win32::Media::MediaFoundation::*};

const VIDEO: u32 = MF_SOURCE_READER_FIRST_VIDEO_STREAM.0 as u32;

fn mf<T>(v: windows::core::Result<T>) -> Result<T> {
    v.map_err(|e| Error::Encode(format!("film: {e}")))
}
fn bad(s: &str) -> Error {
    Error::Encode(s.into())
}

fn open(path: &Path) -> Result<(IMFSourceReader, IMFMediaType)> {
    unsafe {
        let reader = mf(MFCreateSourceReaderFromURL(
            &HSTRING::from(path.as_os_str()),
            None,
        ))?;
        mf(reader.SetStreamSelection(MF_SOURCE_READER_ALL_STREAMS.0 as u32, false))?;
        mf(reader.SetStreamSelection(VIDEO, true))?;
        let ty = mf(reader.GetNativeMediaType(VIDEO, 0))?;
        if mf(ty.GetGUID(&MF_MT_SUBTYPE))? != MFVideoFormat_H264 {
            return Err(bad("film cần H.264"));
        }
        mf(reader.SetCurrentMediaType(VIDEO, None, &ty))?;
        Ok((reader, ty))
    }
}

fn signature(t: &IMFMediaType) -> Result<(u64, u64, Vec<u8>)> {
    unsafe {
        let len = mf(t.GetBlobSize(&MF_MT_MPEG_SEQUENCE_HEADER))?;
        if len == 0 || len > 1_048_576 {
            return Err(bad("thiếu SPS/PPS hợp lệ"));
        }
        let mut blob = vec![0; len as usize];
        mf(t.GetBlob(&MF_MT_MPEG_SEQUENCE_HEADER, &mut blob, None))?;
        Ok((
            mf(t.GetUINT64(&MF_MT_FRAME_SIZE))?,
            mf(t.GetUINT64(&MF_MT_FRAME_RATE))?,
            blob,
        ))
    }
}

pub fn join_h264(
    shots: &[PathBuf],
    audio: Option<&AudioBuffer>,
    output: &Path,
) -> Result<Vec<u64>> {
    ensure_mf_started()?;
    let (_, ty) = open(shots.first().ok_or_else(|| bad("thiếu cảnh"))?)?;
    let sig = signature(&ty)?;
    let (num, den) = unpack_u64(sig.1);
    if num == 0 || den == 0 {
        return Err(bad("fps không hợp lệ"));
    }
    let tick =
        |i: u64| ((i as u128 * 10_000_000 * den as u128 + num as u128 / 2) / num as u128) as i64;
    let mut frames = 0u64;
    let mut counts = Vec::new();
    let mut offset = 0;
    unsafe {
        let mut attrs = None;
        mf(MFCreateAttributes(&mut attrs, 1))?;
        if let Some(a) = &attrs {
            mf(a.SetUINT32(&MF_SINK_WRITER_DISABLE_THROTTLING, 1))?;
        }
        let writer = mf(MFCreateSinkWriterFromURL(
            &HSTRING::from(output.as_os_str()),
            None,
            attrs.as_ref(),
        ))?;
        let v = mf(writer.AddStream(&ty))?;
        mf(writer.SetInputMediaType(v, &ty, None))?;
        let stream = audio.map(|_| audio_stream(&writer, 192)).transpose()?;
        mf(writer.BeginWriting())?;
        for path in shots {
            let (reader, media) = open(path)?;
            if signature(&media)? != sig {
                return Err(bad("khác kích thước, fps hoặc SPS/PPS giữa các cảnh"));
            }
            let start = frames;
            let mut first = None;
            loop {
                let (mut flags, mut time, mut sample) = (0, 0, None);
                mf(reader.ReadSample(
                    VIDEO,
                    0,
                    None,
                    Some(&mut flags),
                    Some(&mut time),
                    Some(&mut sample),
                ))?;
                if flags
                    & (MF_SOURCE_READERF_ERROR.0 | MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED.0)
                        as u32
                    != 0
                {
                    return Err(bad("luồng H.264 thay đổi hoặc hỏng"));
                }
                if let Some(s) = sample {
                    if frames == start
                        && s.GetUINT32(&MFSampleExtension_CleanPoint).unwrap_or(0) == 0
                    {
                        return Err(bad("cảnh phải bắt đầu bằng khung độc lập"));
                    }
                    let origin = *first.get_or_insert(time);
                    if (time - origin - tick(frames - start)).abs() > 10_000 {
                        return Err(bad("cần khung đều, không dùng B-frame"));
                    }
                    let ts = tick(frames);
                    mf(s.SetSampleTime(ts))?;
                    mf(s.SetSampleDuration(tick(frames + 1) - ts))?;
                    mf(s.SetUINT64(&MFSampleExtension_DecodeTimestamp, ts as u64))?;
                    mf(writer.WriteSample(v, &s))?;
                    frames += 1;
                    if let (Some(a), Some(idx)) = (audio, stream) {
                        let end = ((tick(frames) as i128 * SAMPLE_RATE as i128 + 5_000_000)
                            / 10_000_000) as usize;
                        let mut part = a.slice(offset.min(a.frames()), end.min(a.frames()));
                        if part.frames() < end - offset {
                            part.append(&AudioBuffer::silence(end - offset - part.frames()))
                        }
                        send_audio(&writer, idx, &part, offset as u64)?;
                        offset = end;
                    }
                }
                if flags & MF_SOURCE_READERF_ENDOFSTREAM.0 as u32 != 0 {
                    break;
                }
            }
            if frames == start {
                return Err(bad("cảnh không có khung"));
            }
            counts.push(frames - start);
        }
        if audio.is_some_and(|a| a.frames() > offset + 1) {
            return Err(bad("giọng dài hơn phim"));
        }
        mf(writer.Finalize())?;
    }
    Ok(counts)
}
