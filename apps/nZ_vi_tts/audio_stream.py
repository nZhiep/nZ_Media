"""Bo phat am thanh lien mach khong ngat nhip (Gapless Continuous PCM Stream) cho nZ VN Speker.

- Dung 1 luong QAudioSink (WASAPI 48kHz Int16 Mono) duy nhat mo lien tuc: 0ms khung giua cac cau/doan.
- Chinh toc do doc 0.5x - 2.5x giu nguyen cao do bang WSOLA thuan NumPy (~5ms cho 4s audio, trong vat).
- Theo doi vi tri phat chinh xac tu dong ho phan cung (processedUSecs) de highlight cau muot tuyet doi.
"""
from collections import deque
import miniaudio
import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices

STREAM_SR = 48000
BYTES_PER_SAMPLE = 2  # Int16 mono


def fade_edges(y: np.ndarray, sr: int = STREAM_SR, fade_in_ms: float = 8.0, fade_out_ms: float = 10.0) -> np.ndarray:
    """Lam mem 2 dau doan am thanh ve 0.0 de triet tieu 100% tieng tach/khung khi noi doan."""
    n = len(y)
    if n < 64:
        return y
    out = y.copy()
    fi = min(int(sr * fade_in_ms / 1000.0), n // 4)
    fo = min(int(sr * fade_out_ms / 1000.0), n // 4)
    if fi > 1:
        out[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)
    if fo > 1:
        out[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)
    return out


def wsola_stretch(x: np.ndarray, sr: int, rate: float) -> np.ndarray:
    """Doi toc do giong noi giu nguyen cao do bang WSOLA (chuan cho giong noi, ~5ms/4s audio)."""
    x = np.asarray(x, dtype=np.float32)
    if abs(rate - 1.0) < 0.01 or len(x) < sr // 15:
        return x
    rate = max(0.45, min(2.6, float(rate)))

    win_len = int(sr * 0.030)  # cua so 30ms hop tan so co ban giong nguoi (80-400Hz)
    if win_len % 2:
        win_len += 1
    hs = win_len // 2          # hop dau ra 15ms
    ha = max(1, int(round(hs * rate)))
    delta = int(sr * 0.008)    # tim khop pha trong +/- 8ms
    win = np.hanning(win_len).astype(np.float32)

    n_in = len(x)
    if n_in <= win_len + delta + 4:
        return x
    n_frames = max(1, (n_in - win_len - delta) // ha)
    out = np.zeros(n_frames * hs + win_len, dtype=np.float32)
    norm = np.zeros_like(out)

    out[:win_len] += x[:win_len] * win
    norm[:win_len] += win

    prev_in = 0
    step = 4 if sr >= 32000 else 2
    for k in range(1, n_frames):
        nat = prev_in + hs
        if nat + hs > n_in:
            nat = max(0, n_in - hs)
        ref = x[nat : nat + hs]
        center = k * ha
        lo = max(0, center - delta)
        hi = min(n_in - win_len, center + delta)
        if hi <= lo:
            best = lo
        else:
            offsets = np.arange(lo, hi + 1, step)
            ref_s = ref[::step]
            cand = np.lib.stride_tricks.sliding_window_view(x[lo : hi + hs], hs)[::step, ::step]
            m = min(len(offsets), cand.shape[0])
            if m > 0 and cand.shape[1] > 0:
                scores = cand[:m] @ ref_s[: cand.shape[1]]
                best = int(offsets[int(np.argmax(scores))])
            else:
                best = lo
        prev_in = best
        pos_out = k * hs
        out[pos_out : pos_out + win_len] += x[best : best + win_len] * win
        norm[pos_out : pos_out + win_len] += win

    mask = norm > 1e-5
    out[mask] /= norm[mask]
    return fade_edges(out[: n_frames * hs + hs], sr, fade_in_ms=6.0, fade_out_ms=8.0)


def decode_mp3_to_float32(mp3_bytes: bytes, sr: int = STREAM_SR) -> np.ndarray:
    """Giai ma MP3 sang float32 mono 48kHz (~5ms) va lam mem 2 dau."""
    if not mp3_bytes:
        return np.zeros(0, dtype=np.float32)
    dec = miniaudio.decode(
        mp3_bytes,
        output_format=miniaudio.SampleFormat.SIGNED16,
        nchannels=1,
        sample_rate=sr,
    )
    y = np.frombuffer(dec.samples, dtype=np.int16).astype(np.float32) / 32768.0
    return fade_edges(y, sr, fade_in_ms=8.0, fade_out_ms=10.0)


class GaplessPlayer(QObject):
    """Phat noi tiep cac doan PCM lien mach tren 1 QAudioSink duy nhat (0ms khung giua cac cau/doan)."""
    chunkChanged = Signal(int)             # phat khi tai nguoi nghe chuyen sang chunk moi
    positionUpdated = Signal(int, float)   # (chunk_idx, frac 0..1 trong chunk)
    bufferingChanged = Signal(bool, int)   # (is_buffering, waiting_chunk_idx)
    finishedAll = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._fmt = QAudioFormat()
        self._fmt.setSampleRate(STREAM_SR)
        self._fmt.setChannelCount(1)
        self._fmt.setSampleFormat(QAudioFormat.Int16)

        self._sink: QAudioSink | None = None
        self._io = None
        self._volume: float = 0.95
        self._rate: float = 1.0
        self._playing: bool = False
        self._paused: bool = False

        # Du lieu phien doc
        self._total_chunks: int = 0
        self._raw_pcms: dict[int, np.ndarray] = {}  # chunk_idx -> float32 PCM goc 1.0x
        self._next_enqueue_ci: int = 0
        self._pending_bytes = bytearray()
        self._timeline: deque[dict] = deque()       # [{"ci", "start_s", "end_s", "base_frac", "span_frac"}]
        self._written_samples: int = 0              # tong so mau PCM that da bom vao sink
        self._silence_samples: int = 0              # so mau im lang da bom luc buffering
        self._last_reported_ci: int = -1
        self._is_buffering: bool = False
        self._eos_queued: bool = False

        self._timer = QTimer(self)
        self._timer.setInterval(25)  # 25ms -> bom buffer deu dan va cap nhat highlight muot
        self._timer.timeout.connect(self._tick)

    def set_volume(self, vol: float):
        self._volume = max(0.0, min(1.0, float(vol)))
        if self._sink is not None:
            self._sink.setVolume(self._volume)

    def _open_sink(self):
        self._close_sink()
        dev = QMediaDevices.defaultAudioOutput()
        self._sink = QAudioSink(dev, self._fmt, self)
        self._sink.setBufferSize(STREAM_SR * BYTES_PER_SAMPLE // 2)  # 0.5s buffer WASAPI
        self._sink.setVolume(self._volume)
        self._io = self._sink.start()

    def _close_sink(self):
        if self._sink is not None:
            try:
                self._sink.stop()
            except Exception:
                pass
            self._sink.deleteLater()
            self._sink = None
            self._io = None

    def set_total_chunks(self, total: int):
        self._total_chunks = max(0, int(total))

    def register_chunk_pcm(self, ci: int, raw_pcm: np.ndarray):
        """Dang ky PCM goc (1.0x) cua doan ci ngay khi worker tao/giai ma xong."""
        self._raw_pcms[ci] = raw_pcm
        if self._playing and not self._paused:
            self._try_enqueue_ready()

    def start_from(self, ci: int, rate: float, start_frac: float = 0.0):
        """Bat dau phat lien mach tu doan ci (tai vi tri start_frac 0..1)."""
        self._rate = max(0.5, min(2.5, float(rate)))
        self._playing = True
        self._paused = False
        self._next_enqueue_ci = ci
        self._pending_bytes.clear()
        self._timeline.clear()
        self._written_samples = 0
        self._silence_samples = 0
        self._last_reported_ci = -1
        self._is_buffering = False
        self._eos_queued = False

        self._open_sink()
        if start_frac > 0.01 and ci in self._raw_pcms:
            self._enqueue_chunk(ci, start_frac=start_frac)
            self._next_enqueue_ci = ci + 1
        self._try_enqueue_ready()
        self._tick()
        self._timer.start()

    def set_rate_live(self, new_rate: float):
        """Doi toc do ngay lap tuc: neu dang phat thi re-stretch tu chinh vi tri hien tai (<5ms)."""
        new_rate = max(0.5, min(2.5, float(new_rate)))
        if abs(new_rate - self._rate) < 0.005:
            return
        if not self._playing:
            self._rate = new_rate
            return
        ci, frac = self.current_position()
        was_paused = self._paused
        self.start_from(ci, new_rate, start_frac=frac)
        if was_paused:
            self.pause()

    def pause(self):
        if self._playing and not self._paused and self._sink is not None:
            self._paused = True
            self._sink.suspend()
            self._timer.stop()

    def resume(self):
        if self._playing and self._paused and self._sink is not None:
            self._paused = False
            self._sink.resume()
            self._timer.start()

    def stop(self):
        self._timer.stop()
        self._playing = False
        self._paused = False
        self._pending_bytes.clear()
        self._timeline.clear()
        self._eos_queued = False
        self._close_sink()

    def clear_cache(self):
        self._raw_pcms.clear()

    def is_playing(self) -> bool:
        return self._playing and not self._paused

    def is_paused(self) -> bool:
        return self._playing and self._paused

    def _enqueue_chunk(self, ci: int, start_frac: float = 0.0):
        raw = self._raw_pcms.get(ci)
        if raw is None:
            return
        if start_frac > 0.0 and len(raw) > 0:
            off = min(len(raw) - 1, max(0, int(start_frac * len(raw))))
            seg = raw[off:]
            span_frac = max(0.01, 1.0 - start_frac)
        else:
            seg = raw
            start_frac = 0.0
            span_frac = 1.0

        if len(seg) == 0:
            # Doan rong (ky hieu): ghi nhan thoi gian 0 mau
            st = self._written_samples + len(self._pending_bytes) // BYTES_PER_SAMPLE
            self._timeline.append({"ci": ci, "start_s": st, "end_s": st, "base_frac": start_frac, "span_frac": span_frac})
            return

        stretched = wsola_stretch(seg, STREAM_SR, self._rate)
        # Them 1 quang nghi cuc nhe 40ms em ai giua cac doan khac nhau de ngat cau tu nhien, khong dinh chu
        gap = np.zeros(int(STREAM_SR * 0.040), dtype=np.float32)
        combined = np.concatenate([stretched, gap])
        pcm16 = (np.clip(combined, -1.0, 1.0) * 32767.0).astype(np.int16)
        raw_bytes = pcm16.tobytes()

        start_s = self._written_samples + len(self._pending_bytes) // BYTES_PER_SAMPLE
        end_s = start_s + len(pcm16)
        self._timeline.append({
            "ci": ci,
            "start_s": start_s,
            "end_s": end_s,
            "base_frac": start_frac,
            "span_frac": span_frac,
        })
        self._pending_bytes.extend(raw_bytes)

    def _try_enqueue_ready(self):
        # Giu san it nhat ~2 giay PCM trong pending_bytes (tranh stretch du thua qua xa)
        max_pending_bytes = STREAM_SR * BYTES_PER_SAMPLE * 3
        while self._next_enqueue_ci < self._total_chunks and len(self._pending_bytes) < max_pending_bytes:
            if self._next_enqueue_ci not in self._raw_pcms:
                break
            self._enqueue_chunk(self._next_enqueue_ci)
            self._next_enqueue_ci += 1
        if self._next_enqueue_ci >= self._total_chunks:
            self._eos_queued = True

    def _played_audio_samples(self) -> int:
        if self._sink is None:
            return 0
        hw_samples = int(self._sink.processedUSecs() * STREAM_SR // 1_000_000)
        return max(0, hw_samples - self._silence_samples)

    def current_position(self) -> tuple[int, float]:
        """Tra ve (chunk_idx, frac 0..1) chinh xac tai tai nguoi nghe."""
        if not self._timeline:
            return max(0, self._next_enqueue_ci), 0.0
        ps = self._played_audio_samples()
        cur_item = self._timeline[0]
        for item in self._timeline:
            if ps < item["end_s"]:
                cur_item = item
                break
            cur_item = item
        length = max(1, cur_item["end_s"] - cur_item["start_s"])
        local_f = max(0.0, min(1.0, (ps - cur_item["start_s"]) / length))
        frac = min(1.0, cur_item["base_frac"] + local_f * cur_item["span_frac"])
        return cur_item["ci"], frac

    def _tick(self):
        if not self._playing or self._paused or self._sink is None or self._io is None:
            return

        self._try_enqueue_ready()

        # Bom PCM lien tuc vao WASAPI buffer
        bf = self._sink.bytesFree()
        if bf > 0:
            if self._pending_bytes:
                if self._is_buffering:
                    self._is_buffering = False
                    self.bufferingChanged.emit(False, -1)
                n = min(bf, len(self._pending_bytes))
                n -= (n % BYTES_PER_SAMPLE)
                if n > 0:
                    w = self._io.write(bytes(self._pending_bytes[:n]))
                    if w > 0:
                        del self._pending_bytes[:w]
                        self._written_samples += w // BYTES_PER_SAMPLE
            elif not self._eos_queued:
                # Dang cho doan ke tiep tao xong -> bom im lang nhe giu thiet bi mo, khong tat/mo lai!
                if not self._is_buffering:
                    self._is_buffering = True
                    self.bufferingChanged.emit(True, self._next_enqueue_ci)
                pad = min(bf, STREAM_SR * BYTES_PER_SAMPLE // 20)  # 50ms im lang
                pad -= (pad % BYTES_PER_SAMPLE)
                if pad > 0:
                    w = self._io.write(b"\x00" * pad)
                    if w > 0:
                        self._silence_samples += w // BYTES_PER_SAMPLE

        # Cap nhat vi tri doc & kiem tra ket thuc toan bo van ban
        ps = self._played_audio_samples()
        if self._eos_queued and not self._pending_bytes and self._timeline and ps >= self._timeline[-1]["end_s"]:
            self.stop()
            self.finishedAll.emit()
            return

        if self._timeline:
            # Don bot muc cu da phat qua trong timeline (giu lai it nhat 1 muc)
            while len(self._timeline) > 1 and ps >= self._timeline[0]["end_s"]:
                self._timeline.popleft()
            ci, frac = self.current_position()
            if ci != self._last_reported_ci:
                self._last_reported_ci = ci
                self.chunkChanged.emit(ci)
            self.positionUpdated.emit(ci, frac)
