"""Gói dự án thống nhất `*.nzmproject/` cho hệ sinh thái nZ Media (Q0 + Q1).

Tính năng:
- Bố cục thư mục chuẩn `*.nzmproject/` (`project.json`, `script/`, `characters/`,
  `scenes/`, `assets/{images,audio,videos}/`, `subtitles/`, `voices/`, `timeline/`,
  `renders/`, `cache/`, `history/`).
- Ghi nguyên tử `project.json.tmp` → `os.replace(..., project.json)` (UTF-8), tùy chọn
  lưu bản chụp lịch sử trong `history/`.
- Khóa hợp tác `.project.lock` (context manager `lock(timeout_s=...)`), tự phát hiện
  PID đã chết trên Windows/POSIX và dọn khóa cũ an toàn.
- Đồ thị phụ thuộc bẩn (Dirty Dependency Graph) dựa trên SHA-256 chuẩn hóa:
  sửa text một câu chỉ làm bẩn voice/viseme của câu đó, cảnh chứa câu đó và `final_mp4`;
  đổi BGM chỉ làm bẩn `audio_mix` và `final_mp4`.
- Adapter tương thích ngược hai chiều cho `.nzcap.json`, `.nzcomic.json`, và `.nztv/`.
"""
from __future__ import annotations

import contextlib
import copy
import ctypes
import hashlib
import json
import os
import threading
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 1
PROJECT_FILENAME = "project.json"
LOCK_FILENAME = ".project.lock"

PROJECT_SUBDIRS: tuple[str, ...] = (
    "script",
    "characters",
    "scenes",
    "assets/images",
    "assets/audio",
    "assets/videos",
    "subtitles",
    "voices",
    "timeline",
    "renders",
    "cache",
    "history",
)

DEFAULT_SETTINGS: dict[str, Any] = {
    "fps": 30,
    "width": 1920,
    "height": 1080,
    "language_src": "auto",
    "language_dst": "vi",
    "ai_profile": "balanced",
}

DEFAULT_ARTIFACTS: dict[str, Any] = {
    "source_video": "",
    "vocals_wav": "",
    "music_wav": "",
    "bgm_wav": "",
    "final_mp4": "",
    "qa_report": "",
    "hashes": {},
}

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5

_ACTIVE_LOCK_TOKENS_LOCK = threading.Lock()
_ACTIVE_LOCK_TOKENS: set[str] = set()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _normalize_text(value: str) -> str:
    return unicodedata.normalize("NFC", value).strip()


def compute_hash(obj: Any) -> str:
    """Tính SHA-256 hex tất định từ chuỗi chuẩn hóa hoặc JSON canonical."""
    if obj is None:
        raw = b""
    elif isinstance(obj, bytes):
        raw = obj
    elif isinstance(obj, str):
        raw = _normalize_text(obj).encode("utf-8")
    else:
        canonical = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        raw = canonical.encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _is_pid_alive(pid: int) -> bool:
    """Kiểm tra tiến trình còn sống hay không (hỗ trợ Windows & POSIX)."""
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_int <= 0:
        return False

    if os.name == "nt":
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid_int)
        if not handle:
            err = ctypes.get_last_error()
            return err == _ERROR_ACCESS_DENIED
        try:
            exit_code = wintypes.DWORD(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == _STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)

    try:
        os.kill(pid_int, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _read_lock_info(lock_path: Path) -> dict[str, Any] | None:
    try:
        text = lock_path.read_text(encoding="utf-8")
        if not text.strip():
            return None
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except OSError:
        return None
    except json.JSONDecodeError:
        return None


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    data = json.dumps(payload, ensure_ascii=False, indent=2)
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    last_exc: PermissionError | None = None
    for attempt in range(20):
        try:
            os.replace(tmp, target)
            return
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.015 * (attempt + 1 if attempt < 4 else 2))
    try:
        tmp.unlink(missing_ok=True)
    except OSError:
        pass
    if last_exc is not None:
        raise last_exc


def _normalize_segment(seg: dict[str, Any]) -> dict[str, Any]:
    hashes = dict(seg.get("hashes") or {})
    return {
        "id": str(seg["id"]),
        "start": float(seg.get("start", 0.0)),
        "end": float(seg.get("end", 0.0)),
        "speaker": str(seg.get("speaker", "")),
        "src_text": str(seg.get("src_text", "")),
        "dst_text": str(seg.get("dst_text", "")),
        "voice_file": str(seg.get("voice_file", "")),
        "viseme_file": str(seg.get("viseme_file", "")),
        "scene_id": str(seg.get("scene_id", "")),
        "hashes": hashes,
    }


def _normalize_scene(scene: dict[str, Any]) -> dict[str, Any]:
    hashes = dict(scene.get("hashes") or {})
    return {
        "id": str(scene["id"]),
        "segment_ids": [str(s) for s in (scene.get("segment_ids") or [])],
        "part_timeline": copy.deepcopy(scene.get("part_timeline") or {}),
        "render_part_path": str(scene.get("render_part_path", "")),
        "hashes": hashes,
    }


def _normalize_artifacts(artifacts: dict[str, Any] | None) -> dict[str, Any]:
    out = copy.deepcopy(DEFAULT_ARTIFACTS)
    if artifacts:
        for k in ("source_video", "vocals_wav", "music_wav", "bgm_wav", "final_mp4", "qa_report"):
            if k in artifacts and artifacts[k] is not None:
                out[k] = str(artifacts[k])
        out["hashes"] = dict(artifacts.get("hashes") or {})
    return out


class NzmProject:
    """Đại diện một gói dự án `*.nzmproject/` của nZ Media."""

    def __init__(
        self,
        project_dir: str | Path,
        *,
        name: str = "",
        project_id: str | None = None,
        schema_version: int = SCHEMA_VERSION,
        created_at: str | None = None,
        updated_at: str | None = None,
        sql2_vault: str = "",
        settings: dict[str, Any] | None = None,
        glossary: dict[str, Any] | None = None,
        characters: dict[str, Any] | None = None,
        segments: list[dict[str, Any]] | None = None,
        scenes: list[dict[str, Any]] | None = None,
        artifacts: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.project_dir = Path(project_dir)
        self.schema_version = int(schema_version)
        self.project_id = project_id or uuid.uuid4().hex
        self.name = name or self.project_dir.stem or "Dự án nZ Media"
        now = _now_iso()
        self.created_at = created_at or now
        self.updated_at = updated_at or now
        self.sql2_vault = str(sql2_vault or "")
        merged_settings = dict(DEFAULT_SETTINGS)
        if settings:
            merged_settings.update(settings)
        self.settings: dict[str, Any] = merged_settings
        self.glossary: dict[str, Any] = dict(glossary or {})
        self.characters: dict[str, Any] = copy.deepcopy(characters or {})
        self.segments: list[dict[str, Any]] = [_normalize_segment(s) for s in (segments or [])]
        self.scenes: list[dict[str, Any]] = [_normalize_scene(sc) for sc in (scenes or [])]
        self.artifacts: dict[str, Any] = _normalize_artifacts(artifacts)
        self.metadata: dict[str, Any] = copy.deepcopy(metadata or {})
        self._lock_depth = 0

    @property
    def project_file(self) -> Path:
        return self.project_dir / PROJECT_FILENAME

    @property
    def lock_file(self) -> Path:
        return self.project_dir / LOCK_FILENAME

    def ensure_layout(self) -> None:
        """Tạo đầy đủ cấu trúc thư mục chuẩn của gói `.nzmproject/`."""
        self.project_dir.mkdir(parents=True, exist_ok=True)
        for rel in PROJECT_SUBDIRS:
            (self.project_dir / rel).mkdir(parents=True, exist_ok=True)

    # ── Vòng đời: tạo / mở / lưu ──────────────────────────────────────────────
    @classmethod
    def create(
        cls,
        project_dir: str | Path,
        *,
        name: str = "",
        settings: dict[str, Any] | None = None,
        sql2_vault: str = "",
    ) -> "NzmProject":
        proj = cls(project_dir, name=name, settings=settings, sql2_vault=sql2_vault)
        proj.ensure_layout()
        proj.save()
        return proj

    @classmethod
    def open(cls, project_dir: str | Path) -> "NzmProject":
        pdir = Path(project_dir)
        pfile = pdir / PROJECT_FILENAME
        if not pfile.is_file():
            raise FileNotFoundError(f"Không tìm thấy {PROJECT_FILENAME} trong {pdir}")
        raw = json.loads(pfile.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise ValueError(f"Nội dung {pfile} không phải JSON object.")
        return cls(
            pdir,
            name=str(raw.get("name", pdir.stem)),
            project_id=str(raw.get("project_id") or uuid.uuid4().hex),
            schema_version=int(raw.get("schema_version", SCHEMA_VERSION)),
            created_at=raw.get("created_at"),
            updated_at=raw.get("updated_at"),
            sql2_vault=str(raw.get("sql2_vault", "")),
            settings=raw.get("settings"),
            glossary=raw.get("glossary"),
            characters=raw.get("characters"),
            segments=raw.get("segments"),
            scenes=raw.get("scenes"),
            artifacts=raw.get("artifacts"),
            metadata=raw.get("metadata"),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "name": self.name,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "sql2_vault": self.sql2_vault,
            "settings": copy.deepcopy(self.settings),
            "glossary": copy.deepcopy(self.glossary),
            "characters": copy.deepcopy(self.characters),
            "segments": copy.deepcopy(self.segments),
            "scenes": copy.deepcopy(self.scenes),
            "artifacts": copy.deepcopy(self.artifacts),
        }
        if self.metadata:
            payload["metadata"] = copy.deepcopy(self.metadata)
        return payload

    def save(self, snapshot_history: bool = False) -> Path:
        """Ghi nguyên tử `project.json` (tmp → os.replace); tùy chọn chụp lịch sử."""
        self.ensure_layout()
        self.updated_at = _now_iso()
        payload = self.to_dict()
        _atomic_write_json(self.project_file, payload)
        legacy_tmp = self.project_dir / f"{PROJECT_FILENAME}.tmp"
        if legacy_tmp.is_file():
            try:
                legacy_tmp.unlink(missing_ok=True)
            except OSError:
                pass
        if snapshot_history:
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
            hist_path = self.project_dir / "history" / f"project_{ts}.json"
            _atomic_write_json(hist_path, payload)
        return self.project_file

    # ── Khóa hợp tác .project.lock ────────────────────────────────────────────
    @contextlib.contextmanager
    def lock(self, timeout_s: float = 5.0) -> Iterator[Path]:
        """Khóa hợp tác bằng `.project.lock`, tự dọn khóa mồ côi của PID đã chết."""
        self.project_dir.mkdir(parents=True, exist_ok=True)
        lock_path = self.lock_file
        if self._lock_depth > 0:
            self._lock_depth += 1
            try:
                yield lock_path
            finally:
                self._lock_depth -= 1
            return

        deadline = time.monotonic() + max(0.0, float(timeout_s))
        my_pid = os.getpid()
        token = uuid.uuid4().hex
        acquired = False
        while True:
            try:
                fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    info = {"pid": my_pid, "token": token, "created_at": _now_iso()}
                    os.write(fd, json.dumps(info, ensure_ascii=False).encode("utf-8"))
                finally:
                    os.close(fd)
                with _ACTIVE_LOCK_TOKENS_LOCK:
                    _ACTIVE_LOCK_TOKENS.add(token)
                acquired = True
                break
            except (FileExistsError, PermissionError):
                info = _read_lock_info(lock_path)
                stale = False
                holder_pid: int | None = None
                holder_token = ""
                if info is None:
                    # Khóa rỗng/hỏng: chờ ngắn tránh xóa nhầm khóa vừa tạo chưa kịp ghi xong.
                    try:
                        age_s = time.time() - lock_path.stat().st_mtime
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise TimeoutError(f"Không thể lấy khóa dự án {lock_path}")
                        time.sleep(0.02)
                        continue
                    if age_s >= 0.5:
                        stale = True
                else:
                    raw_pid = info.get("pid")
                    holder_token = str(info.get("token") or "").strip()
                    try:
                        holder_pid = int(raw_pid) if raw_pid is not None else None
                    except (TypeError, ValueError):
                        holder_pid = None
                    if holder_pid is None or not _is_pid_alive(holder_pid):
                        stale = True
                    elif holder_pid == my_pid and holder_token:
                        with _ACTIVE_LOCK_TOKENS_LOCK:
                            in_mem = holder_token in _ACTIVE_LOCK_TOKENS
                        if not in_mem:
                            try:
                                if time.time() - lock_path.stat().st_mtime >= 0.05:
                                    stale = True
                            except OSError:
                                pass

                if stale:
                    try:
                        lock_path.unlink()
                    except FileNotFoundError:
                        pass
                    except OSError:
                        pass
                    continue

                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"Không thể lấy khóa dự án {lock_path} (đang giữ bởi PID {holder_pid})"
                    )
                time.sleep(0.025)

        self._lock_depth = 1
        try:
            yield lock_path
        finally:
            self._lock_depth = 0
            if acquired:
                with _ACTIVE_LOCK_TOKENS_LOCK:
                    _ACTIVE_LOCK_TOKENS.discard(token)
                for _attempt in range(40):
                    try:
                        info = _read_lock_info(lock_path)
                        is_mine = (
                            info is None
                            or (info.get("token") and str(info.get("token")) == token)
                            or (not info.get("token") and int(info.get("pid", -1)) == my_pid)
                        )
                        if not is_mine:
                            break
                        lock_path.unlink(missing_ok=True)
                        break
                    except PermissionError:
                        time.sleep(0.015)
                    except OSError:
                        break

    # ── Tra cứu & đồ thị phụ thuộc bẩn (Dirty Dependency Graph) ───────────────
    def _find_segment(self, segment_id: str) -> dict[str, Any]:
        sid = str(segment_id)
        for seg in self.segments:
            if seg["id"] == sid:
                return seg
        raise KeyError(f"Không tìm thấy segment: {sid}")

    def _find_scene(self, scene_id: str) -> dict[str, Any]:
        scid = str(scene_id)
        for sc in self.scenes:
            if sc["id"] == scid:
                return sc
        raise KeyError(f"Không tìm thấy scene: {scid}")

    def _owning_scenes(self, seg: dict[str, Any]) -> list[dict[str, Any]]:
        sid = seg["id"]
        target_scene_id = seg.get("scene_id", "")
        matched: list[dict[str, Any]] = []
        for sc in self.scenes:
            if (target_scene_id and sc["id"] == target_scene_id) or (sid in sc.get("segment_ids", [])):
                matched.append(sc)
        return matched

    def _expected_segment_hash(self, seg: dict[str, Any], field: str) -> str:
        if field == "src_text":
            return compute_hash(seg.get("src_text", ""))
        if field == "dst_text":
            return compute_hash(seg.get("dst_text", ""))
        if field == "voice":
            return compute_hash(
                {
                    "dst_text": _normalize_text(seg.get("dst_text", "")),
                    "speaker": _normalize_text(seg.get("speaker", "")),
                    "voice_file": seg.get("voice_file", ""),
                }
            )
        if field == "viseme":
            return compute_hash(
                {
                    "voice_file": seg.get("voice_file", ""),
                    "voice_hash": seg.get("hashes", {}).get("voice", ""),
                }
            )
        raise ValueError(f"Trường hash segment không hợp lệ: {field}")

    def _expected_scene_render_hash(self, sc: dict[str, Any]) -> str:
        seg_map = {s["id"]: s for s in self.segments}
        seg_sig = []
        for sid in sc.get("segment_ids", []):
            seg = seg_map.get(sid)
            if seg is not None:
                h = seg.get("hashes") or {}
                seg_sig.append(
                    {
                        "id": sid,
                        "voice": h.get("voice", ""),
                        "viseme": h.get("viseme", ""),
                        "dst_text": h.get("dst_text", ""),
                    }
                )
        return compute_hash(
            {
                "id": sc["id"],
                "part_timeline": sc.get("part_timeline") or {},
                "render_part_path": sc.get("render_part_path", ""),
                "segments": seg_sig,
            }
        )

    def _expected_audio_mix_hash(self) -> str:
        return compute_hash(
            {
                "vocals_wav": self.artifacts.get("vocals_wav", ""),
                "music_wav": self.artifacts.get("music_wav", ""),
                "bgm_wav": self.artifacts.get("bgm_wav", ""),
            }
        )

    def _expected_final_mp4_hash(self) -> str:
        return compute_hash(
            {
                "scenes": [
                    {"id": sc["id"], "render_part": (sc.get("hashes") or {}).get("render_part", "")}
                    for sc in self.scenes
                ],
                "audio_mix": (self.artifacts.get("hashes") or {}).get("audio_mix", ""),
                "final_mp4": self.artifacts.get("final_mp4", ""),
            }
        )

    def update_segment_text(
        self,
        segment_id: str,
        *,
        src_text: str | None = None,
        dst_text: str | None = None,
    ) -> dict[str, Any]:
        """Cập nhật text của một segment và chỉ làm bẩn nhánh phụ thuộc của nó."""
        seg = self._find_segment(segment_id)
        hashes = seg.setdefault("hashes", {})
        changed_src = src_text is not None and src_text != seg.get("src_text", "")
        changed_dst = dst_text is not None and dst_text != seg.get("dst_text", "")

        if changed_src:
            seg["src_text"] = src_text
            hashes["src_text"] = compute_hash(src_text)
            if dst_text is None:
                hashes["dst_text"] = ""
            hashes["voice"] = ""
            hashes["viseme"] = ""

        if dst_text is not None:
            if changed_dst:
                seg["dst_text"] = dst_text
                hashes["voice"] = ""
                hashes["viseme"] = ""
            hashes["dst_text"] = compute_hash(dst_text)

        if changed_src or changed_dst:
            for sc in self._owning_scenes(seg):
                sc.setdefault("hashes", {})["render_part"] = ""
            self.artifacts.setdefault("hashes", {})["final_mp4"] = ""

        return seg

    def update_bgm(self, bgm_path: str) -> None:
        """Đổi nhạc nền: chỉ làm bẩn `audio_mix` và `final_mp4`, giữ nguyên toàn bộ voice/viseme/scene."""
        self.artifacts["bgm_wav"] = str(bgm_path)
        ah = self.artifacts.setdefault("hashes", {})
        ah["audio_mix"] = ""
        ah["final_mp4"] = ""

    def mark_step_clean(
        self,
        step: str,
        *,
        segment_id: str | None = None,
        scene_id: str | None = None,
    ) -> None:
        """Tính lại và lưu hash sạch cho một bước (`text|voice|viseme|render_part|audio_mix|final_mp4`)."""
        step_key = str(step).strip().lower()
        if step_key == "text":
            targets = [self._find_segment(segment_id)] if segment_id is not None else self.segments
            for seg in targets:
                h = seg.setdefault("hashes", {})
                h["src_text"] = self._expected_segment_hash(seg, "src_text")
                h["dst_text"] = self._expected_segment_hash(seg, "dst_text")
        elif step_key in ("voice", "viseme"):
            targets = [self._find_segment(segment_id)] if segment_id is not None else self.segments
            for seg in targets:
                h = seg.setdefault("hashes", {})
                h[step_key] = self._expected_segment_hash(seg, step_key)
        elif step_key == "render_part":
            targets = [self._find_scene(scene_id)] if scene_id is not None else self.scenes
            for sc in targets:
                sc.setdefault("hashes", {})["render_part"] = self._expected_scene_render_hash(sc)
        elif step_key == "audio_mix":
            self.artifacts.setdefault("hashes", {})["audio_mix"] = self._expected_audio_mix_hash()
        elif step_key == "final_mp4":
            self.artifacts.setdefault("hashes", {})["final_mp4"] = self._expected_final_mp4_hash()
        else:
            raise ValueError(f"Bước không hợp lệ: {step}")

    def dirty_report(self) -> dict[str, Any]:
        """Báo cáo các thành phần đang bẩn cần dựng lại."""
        dirty_segments: dict[str, list[str]] = {}
        for seg in self.segments:
            h = seg.get("hashes") or {}
            reasons: list[str] = []
            if not h.get("src_text") or h.get("src_text") != self._expected_segment_hash(seg, "src_text"):
                reasons.append("src_text")
            if not h.get("dst_text") or h.get("dst_text") != self._expected_segment_hash(seg, "dst_text"):
                reasons.append("dst_text")
            if not h.get("voice") or h.get("voice") != self._expected_segment_hash(seg, "voice"):
                reasons.append("voice")
            if not h.get("viseme") or h.get("viseme") != self._expected_segment_hash(seg, "viseme"):
                reasons.append("viseme")
            if reasons:
                dirty_segments[seg["id"]] = reasons

        dirty_scenes: list[str] = []
        for sc in self.scenes:
            h = sc.get("hashes") or {}
            if not h.get("render_part") or h.get("render_part") != self._expected_scene_render_hash(sc):
                dirty_scenes.append(sc["id"])

        ah = self.artifacts.get("hashes") or {}
        dirty_audio_mix = (
            not ah.get("audio_mix") or ah.get("audio_mix") != self._expected_audio_mix_hash()
        )
        dirty_final_mp4 = (
            not ah.get("final_mp4") or ah.get("final_mp4") != self._expected_final_mp4_hash()
        )

        is_clean = not (dirty_segments or dirty_scenes or dirty_audio_mix or dirty_final_mp4)
        return {
            "dirty_segments": dirty_segments,
            "dirty_scenes": dirty_scenes,
            "dirty_audio_mix": dirty_audio_mix,
            "dirty_final_mp4": dirty_final_mp4,
            "is_clean": is_clean,
        }

    # ── Adapter tương thích ngược: .nzcap.json ────────────────────────────────
    @classmethod
    def import_nzcap(
        cls,
        nzcap_json_path: str | Path,
        project_dir: str | Path | None = None,
    ) -> "NzmProject":
        src = Path(nzcap_json_path)
        raw = json.loads(src.read_text(encoding="utf-8-sig"))
        video = str(raw.get("video", ""))
        pdir = Path(project_dir) if project_dir is not None else src.with_name(src.stem + ".nzmproject")

        segments: list[dict[str, Any]] = []
        seg_extras: dict[str, Any] = {}
        for idx, s in enumerate(raw.get("segments") or []):
            sid = f"seg_{idx}"
            segments.append(
                {
                    "id": sid,
                    "start": float(s.get("start", 0.0)),
                    "end": float(s.get("end", 0.0)),
                    "speaker": "",
                    "src_text": str(s.get("text", "")),
                    "dst_text": str(s.get("text", "")),
                    "voice_file": "",
                    "viseme_file": "",
                    "scene_id": "scene_0",
                    "hashes": {},
                }
            )
            seg_extras[sid] = {
                "words": copy.deepcopy(s.get("words") or []),
                "kind": s.get("kind", "speech"),
                "avg_logprob": float(s.get("avg_logprob", 0.0)),
                "no_speech_prob": float(s.get("no_speech_prob", 0.0)),
                "compression_ratio": float(s.get("compression_ratio", 0.0)),
                "dropped": str(s.get("dropped", "")),
            }

        nzcap_meta = {
            "video": video,
            "video_size": int(raw.get("video_size", 0)),
            "video_mtime": float(raw.get("video_mtime", 0.0)),
            "duration": float(raw.get("duration", 0.0)),
            "language": str(raw.get("language", "auto")),
            "model": str(raw.get("model", "")),
            "device": str(raw.get("device", "")),
            "audio_index": int(raw.get("audio_index", 0)),
            "classified": bool(raw.get("classified", False)),
            "separated": bool(raw.get("separated", False)),
            "music_ratio": float(raw.get("music_ratio", -1.0)),
            "captions": copy.deepcopy(raw.get("captions")),
            "ui": copy.deepcopy(raw.get("ui") or {}),
            "version": int(raw.get("version", 1)),
            "segment_extras": seg_extras,
        }

        scenes = (
            [
                {
                    "id": "scene_0",
                    "segment_ids": [s["id"] for s in segments],
                    "part_timeline": {},
                    "render_part_path": "",
                    "hashes": {},
                }
            ]
            if segments
            else []
        )

        return cls(
            pdir,
            name=Path(video).stem if video else src.stem,
            settings={
                "language_src": str(raw.get("language", "auto")),
                "language_dst": str(raw.get("language", "vi")),
            },
            segments=segments,
            scenes=scenes,
            artifacts={"source_video": video},
            metadata={"nzcap": nzcap_meta},
        )

    def export_nzcap(self, out_path: str | Path) -> Path:
        out = Path(out_path)
        meta = self.metadata.get("nzcap") or {}
        seg_extras = meta.get("segment_extras") or {}
        segs_out = []
        for s in self.segments:
            ex = seg_extras.get(s["id"]) or {}
            segs_out.append(
                {
                    "start": float(s.get("start", 0.0)),
                    "end": float(s.get("end", 0.0)),
                    "text": s.get("src_text") or s.get("dst_text") or "",
                    "words": copy.deepcopy(ex.get("words") or []),
                    "kind": ex.get("kind", "speech"),
                    "avg_logprob": float(ex.get("avg_logprob", 0.0)),
                    "no_speech_prob": float(ex.get("no_speech_prob", 0.0)),
                    "compression_ratio": float(ex.get("compression_ratio", 0.0)),
                    "dropped": str(ex.get("dropped", "")),
                }
            )
        payload = {
            "video": self.artifacts.get("source_video") or meta.get("video", ""),
            "video_size": int(meta.get("video_size", 0)),
            "video_mtime": float(meta.get("video_mtime", 0.0)),
            "duration": float(meta.get("duration", 0.0)),
            "language": self.settings.get("language_src") or meta.get("language", "auto"),
            "model": str(meta.get("model", "")),
            "device": str(meta.get("device", "")),
            "audio_index": int(meta.get("audio_index", 0)),
            "segments": segs_out,
            "classified": bool(meta.get("classified", False)),
            "separated": bool(meta.get("separated", False)),
            "music_ratio": float(meta.get("music_ratio", -1.0)),
            "captions": copy.deepcopy(meta.get("captions")),
            "ui": copy.deepcopy(meta.get("ui") or {}),
            "version": int(meta.get("version", 1)),
        }
        _atomic_write_json(out, payload)
        return out

    # ── Adapter tương thích ngược: .nzcomic.json ──────────────────────────────
    @classmethod
    def import_nzcomic(
        cls,
        nzcomic_json_path: str | Path,
        project_dir: str | Path | None = None,
    ) -> "NzmProject":
        src = Path(nzcomic_json_path)
        raw = json.loads(src.read_text(encoding="utf-8-sig"))
        pdir = Path(project_dir) if project_dir is not None else src.with_name(src.stem + ".nzmproject")

        video_cfg = dict(raw.get("video") or {})
        clips = list(raw.get("clips") or [])
        segments: list[dict[str, Any]] = []
        scenes: list[dict[str, Any]] = []
        clip_extras: dict[str, Any] = {}

        for idx, c in enumerate(clips):
            clip_idx = int(c.get("index", idx))
            sid = f"seg_{clip_idx}"
            scid = f"scene_{clip_idx}"
            segments.append(
                {
                    "id": sid,
                    "start": float(c.get("start_sec", 0.0)),
                    "end": float(c.get("end_sec", 0.0)),
                    "speaker": "",
                    "src_text": str(c.get("ocr_text", "")),
                    "dst_text": str(c.get("matched_text", "")),
                    "voice_file": str(raw.get("audio_path", "")),
                    "viseme_file": "",
                    "scene_id": scid,
                    "hashes": {},
                }
            )
            scenes.append(
                {
                    "id": scid,
                    "segment_ids": [sid],
                    "part_timeline": {
                        "image_path": str(c.get("image_path", "")),
                        "transition": str(c.get("transition", "default")),
                    },
                    "render_part_path": "",
                    "hashes": {},
                }
            )
            clip_extras[sid] = {
                "index": clip_idx,
                "image_path": str(c.get("image_path", "")),
                "para_start": int(c.get("para_start", 0)),
                "para_end": int(c.get("para_end", 0)),
                "confidence": float(c.get("confidence", 0.0)),
                "is_new_chapter": bool(c.get("is_new_chapter", False)),
                "transition": str(c.get("transition", "default")),
                "locked": bool(c.get("locked", False)),
                "ai_reason": str(c.get("ai_reason", "")),
            }

        comic_meta = {
            "title": str(raw.get("title", "Dự án Truyện tranh mới")),
            "image_dir": str(raw.get("image_dir", "")),
            "audio_path": str(raw.get("audio_path", "")),
            "script_path": str(raw.get("script_path", "")),
            "audio_duration": float(raw.get("audio_duration", 0.0)),
            "output_dir": str(raw.get("output_dir", "")),
            "output_basename": str(raw.get("output_basename", "comic_video")),
            "video": copy.deepcopy(video_cfg),
            "transitions": copy.deepcopy(raw.get("transitions") or {}),
            "sync": copy.deepcopy(raw.get("sync") or {}),
            "outputs": copy.deepcopy(raw.get("outputs") or {}),
            "clip_extras": clip_extras,
        }

        return cls(
            pdir,
            name=comic_meta["title"],
            settings={
                "width": int(video_cfg.get("width", 1920)),
                "height": int(video_cfg.get("height", 1080)),
                "fps": int(video_cfg.get("fps", 30)),
                "language_src": "vi",
                "language_dst": "vi",
            },
            segments=segments,
            scenes=scenes,
            artifacts={"vocals_wav": str(raw.get("audio_path", ""))},
            metadata={"nzcomic": comic_meta},
        )

    def export_nzcomic(self, out_path: str | Path) -> Path:
        out = Path(out_path)
        meta = self.metadata.get("nzcomic") or {}
        clip_extras = meta.get("clip_extras") or {}
        scene_map = {sc["id"]: sc for sc in self.scenes}

        clips_out = []
        for idx, s in enumerate(self.segments):
            ex = clip_extras.get(s["id"]) or {}
            sc = scene_map.get(s.get("scene_id", "")) or {}
            pt = sc.get("part_timeline") or {}
            clips_out.append(
                {
                    "index": int(ex.get("index", idx)),
                    "image_path": str(ex.get("image_path") or pt.get("image_path", "")),
                    "start_sec": float(s.get("start", 0.0)),
                    "end_sec": float(s.get("end", 0.0)),
                    "ocr_text": str(s.get("src_text", "")),
                    "matched_text": str(s.get("dst_text", "")),
                    "para_start": int(ex.get("para_start", 0)),
                    "para_end": int(ex.get("para_end", 0)),
                    "confidence": float(ex.get("confidence", 0.0)),
                    "is_new_chapter": bool(ex.get("is_new_chapter", False)),
                    "transition": str(ex.get("transition") or pt.get("transition", "default")),
                    "locked": bool(ex.get("locked", False)),
                    "ai_reason": str(ex.get("ai_reason", "")),
                }
            )

        video_cfg = copy.deepcopy(meta.get("video") or {})
        video_cfg.setdefault("preset_id", "yt_1080p")
        video_cfg["width"] = int(self.settings.get("width", video_cfg.get("width", 1920)))
        video_cfg["height"] = int(self.settings.get("height", video_cfg.get("height", 1080)))
        video_cfg["fps"] = int(self.settings.get("fps", video_cfg.get("fps", 30)))

        payload = {
            "title": self.name or meta.get("title", "Dự án Truyện tranh mới"),
            "image_dir": str(meta.get("image_dir", "")),
            "audio_path": self.artifacts.get("vocals_wav") or str(meta.get("audio_path", "")),
            "script_path": str(meta.get("script_path", "")),
            "audio_duration": float(meta.get("audio_duration", 0.0)),
            "output_dir": str(meta.get("output_dir", "")),
            "output_basename": str(meta.get("output_basename", "comic_video")),
            "video": video_cfg,
            "transitions": copy.deepcopy(meta.get("transitions") or {}),
            "sync": copy.deepcopy(meta.get("sync") or {}),
            "outputs": copy.deepcopy(meta.get("outputs") or {}),
            "clips": clips_out,
        }
        _atomic_write_json(out, payload)
        return out

    # ── Adapter tương thích ngược: .nztv/ ─────────────────────────────────────
    @classmethod
    def import_nztv(
        cls,
        nztv_dir_or_json: str | Path,
        project_dir: str | Path | None = None,
    ) -> "NzmProject":
        src = Path(nztv_dir_or_json)
        json_path = src / PROJECT_FILENAME if src.is_dir() else src
        if not json_path.is_file():
            raise FileNotFoundError(f"Không tìm thấy dữ liệu .nztv tại {json_path}")
        raw = json.loads(json_path.read_text(encoding="utf-8-sig"))
        pdir = (
            Path(project_dir)
            if project_dir is not None
            else (src.with_name(src.stem + ".nzmproject") if src.is_dir() else src.parent.with_name(src.parent.stem + ".nzmproject"))
        )

        video = str(raw.get("video", ""))
        segments: list[dict[str, Any]] = []
        seg_extras: dict[str, Any] = {}
        for idx, s in enumerate(raw.get("segments") or []):
            raw_id = int(s.get("id", idx + 1))
            sid = str(raw_id)
            segments.append(
                {
                    "id": sid,
                    "start": float(s.get("start", 0.0)),
                    "end": float(s.get("end", 0.0)),
                    "speaker": "",
                    "src_text": str(s.get("zh", "")),
                    "dst_text": str(s.get("vi", "")),
                    "voice_file": str(s.get("audio", "")),
                    "viseme_file": "",
                    "scene_id": "scene_0",
                    "hashes": {},
                }
            )
            seg_extras[sid] = {
                "id": raw_id,
                "skip": bool(s.get("skip", False)),
                "locked": bool(s.get("locked", False)),
                "tts_dur": float(s.get("tts_dur", 0.0)),
                "rate": float(s.get("rate", 1.0)),
                "overflow": float(s.get("overflow", 0.0)),
            }

        nztv_meta = {
            "video": video,
            "duration": float(raw.get("duration", 0.0)),
            "has_audio": bool(raw.get("has_audio", True)),
            "covers": copy.deepcopy(raw.get("covers") or []),
            "settings": copy.deepcopy(raw.get("settings") or {}),
            "version": int(raw.get("version", 1)),
            "segment_extras": seg_extras,
        }

        scenes = (
            [
                {
                    "id": "scene_0",
                    "segment_ids": [s["id"] for s in segments],
                    "part_timeline": {},
                    "render_part_path": "",
                    "hashes": {},
                }
            ]
            if segments
            else []
        )

        return cls(
            pdir,
            name=Path(video).stem if video else pdir.stem,
            settings={
                "width": int(raw.get("width", 1920)) or 1920,
                "height": int(raw.get("height", 1080)) or 1080,
                "fps": float(raw.get("fps", 30.0)) or 30.0,
                "language_src": "zh",
                "language_dst": "vi",
            },
            segments=segments,
            scenes=scenes,
            artifacts={"source_video": video},
            metadata={"nztv": nztv_meta},
        )

    def export_nztv(self, out_dir: str | Path) -> Path:
        target_dir = Path(out_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        meta = self.metadata.get("nztv") or {}
        seg_extras = meta.get("segment_extras") or {}

        segs_out = []
        for idx, s in enumerate(self.segments, 1):
            ex = seg_extras.get(s["id"]) or {}
            try:
                num_id = int(ex.get("id", s["id"]))
            except (TypeError, ValueError):
                num_id = idx
            segs_out.append(
                {
                    "id": num_id,
                    "start": float(s.get("start", 0.0)),
                    "end": float(s.get("end", 0.0)),
                    "zh": str(s.get("src_text", "")),
                    "vi": str(s.get("dst_text", "")),
                    "skip": bool(ex.get("skip", False)),
                    "locked": bool(ex.get("locked", False)),
                    "audio": str(s.get("voice_file", "")),
                    "tts_dur": float(ex.get("tts_dur", 0.0)),
                    "rate": float(ex.get("rate", 1.0)),
                    "overflow": float(ex.get("overflow", 0.0)),
                }
            )

        payload = {
            "video": self.artifacts.get("source_video") or str(meta.get("video", "")),
            "duration": float(meta.get("duration", 0.0)),
            "width": int(self.settings.get("width", 0)),
            "height": int(self.settings.get("height", 0)),
            "fps": float(self.settings.get("fps", 0.0)),
            "has_audio": bool(meta.get("has_audio", True)),
            "segments": segs_out,
            "covers": copy.deepcopy(meta.get("covers") or []),
            "settings": copy.deepcopy(meta.get("settings") or {}),
            "version": int(meta.get("version", 1)),
        }
        out_file = target_dir / PROJECT_FILENAME
        _atomic_write_json(out_file, payload)
        return out_file
