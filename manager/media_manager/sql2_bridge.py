"""Cầu nối hai chiều giữa kho `nZ SQL 2` (file-based) và `NzmProject` (`*.nzmproject/`) (C3).

Hỗ trợ:
- `inspect_vault(vault_dir)`: kiểm tra `luat.json`, liệt kê các loại bản ghi và số lượng.
- `import_vault_to_project(vault_dir, project_dir, ...)`: nhập nhân vật, từ điển/quy tắc
  và kịch bản tập (`episode_slug`) từ kho `nZ SQL 2` vào `*.nzmproject/`.
- `sync_project_status_to_vault(project_dir, vault_dir, ...)`: xác thực chặt `luat.json`,
  ghi nối nhật ký `du-lieu/nhat_ky/nzm_sync.jsonl`, và (tùy chọn) cập nhật `trang_thai`
  cho một bản ghi `viec/<work_slug>.md` một cách nguyên tử.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SHARED_CODE = Path(__file__).resolve().parents[2] / "shared_code"
if str(_SHARED_CODE) not in sys.path:
    sys.path.insert(0, str(_SHARED_CODE))

from nz_media_sdk.project import NzmProject  # noqa: E402

_INVALID_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_DIALOGUE_LINE_RE = re.compile(r"^\s*([^:\n]{1,48})\s*:\s*(.+?)\s*$")
_TERM_PAIR_RE = re.compile(r"^\s*[-*]\s*([^:=\n]{1,64})\s*(?::|=|→|->)\s*(.+?)\s*$")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _safe_slug(raw: str) -> str:
    s = _INVALID_NAME_RE.sub("_", str(raw or "").strip()).strip(" .")
    return s or "item"


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, target)


def _parse_md_record(path: Path) -> tuple[dict[str, str], str]:
    """Đọc file Markdown có frontmatter YAML đơn giản (`key: value`)."""
    raw = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    lines = raw.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, raw.strip()
    fm: dict[str, str] = {}
    end_idx = -1
    for idx in range(1, len(lines)):
        line = lines[idx]
        if line.strip() == "---":
            end_idx = idx
            break
        if ":" in line:
            k, v = line.split(":", 1)
            key = k.strip()
            val = v.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if key:
                fm[key] = val
    if end_idx == -1:
        return {}, raw.strip()
    body = "\n".join(lines[end_idx + 1 :]).strip()
    return fm, body


def _update_md_frontmatter_fields(path: Path, updates: dict[str, str]) -> dict[str, str]:
    """Cập nhật nguyên tử chỉ các khóa chỉ định trong frontmatter Markdown, giữ nguyên phần thân và khóa khác."""
    raw = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    lines = raw.split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"File {path} không có frontmatter YAML hợp lệ.")
    end_idx = -1
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx == -1:
        raise ValueError(f"Frontmatter YAML chưa đóng trong {path}.")

    remaining = dict(updates)
    new_fm_lines: list[str] = []
    for line in lines[1:end_idx]:
        if ":" in line:
            k = line.split(":", 1)[0].strip()
            if k in remaining:
                new_fm_lines.append(f"{k}: {remaining.pop(k)}")
                continue
        new_fm_lines.append(line)
    for k, v in remaining.items():
        new_fm_lines.append(f"{k}: {v}")

    body_lines = lines[end_idx + 1 :]
    out = "\n".join(["---", *new_fm_lines, "---", *body_lines])
    if raw.endswith("\n") and not out.endswith("\n"):
        out += "\n"
    _atomic_write_text(path, out)
    fm_after, _ = _parse_md_record(path)
    return fm_after


def _load_luat(vault_path: Path) -> dict[str, Any]:
    luat_file = vault_path / "luat.json"
    if not luat_file.is_file():
        raise FileNotFoundError(f"Không tìm thấy luat.json trong kho nZ SQL 2: {vault_path}")
    data = json.loads(luat_file.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or not isinstance(data.get("loai"), dict):
        raise ValueError(f"luat.json không hợp lệ trong {vault_path}")
    return data


def _iter_records_in_type(vault_path: Path, loai_name: str) -> list[tuple[str, dict[str, Any], str]]:
    """Trả về list `(slug, fields_dict, body_text)` cho một loại bản ghi trong `du-lieu/<loai>/`."""
    d = vault_path / "du-lieu" / loai_name
    if not d.is_dir():
        return []
    out: list[tuple[str, dict[str, Any], str]] = []
    for fp in sorted(d.iterdir()):
        if not fp.is_file():
            continue
        if fp.suffix.lower() == ".md":
            fm, body = _parse_md_record(fp)
            out.append((fp.stem, fm, body))
        elif fp.suffix.lower() == ".json":
            try:
                obj = json.loads(fp.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(obj, dict):
                body = str(obj.get("noi_dung") or obj.get("mo_ta") or obj.get("body") or "")
                out.append((fp.stem, obj, body))
    return out


def _parse_script_to_segments(body: str, default_duration_s: float = 3.0) -> list[dict[str, Any]]:
    """Tách nội dung kịch bản thành các segment thoại có mốc thời gian ước lượng ban đầu."""
    segs: list[dict[str, Any]] = []
    t = 0.0
    for raw_line in body.replace("\r\n", "\n").split("\n"):
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(">") or line == "---":
            continue
        if line.startswith(("- ", "* ")):
            line = line[2:].strip()
        if not line:
            continue
        m = _DIALOGUE_LINE_RE.match(line)
        if m and len(m.group(1).split()) <= 5 and not m.group(1).lower().startswith(("http", "ghi chú", "lưu ý")):
            speaker = m.group(1).strip()
            text = m.group(2).strip()
        else:
            speaker = ""
            text = line
        if not text:
            continue
        word_cnt = max(1, len(text.split()))
        dur = max(1.5, min(8.0, round(max(default_duration_s * 0.5, word_cnt * 0.42), 2)))
        sid = f"seg_{len(segs)}"
        segs.append({
            "id": sid,
            "start": round(t, 2),
            "end": round(t + dur, 2),
            "speaker": speaker,
            "src_text": text,
            "dst_text": text,
            "voice_file": "",
            "viseme_file": "",
            "scene_id": "scene_0",
            "hashes": {},
        })
        t = round(t + dur + 0.15, 2)
    return segs


def _extract_glossary_from_text(text: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for raw in text.replace("\r\n", "\n").split("\n"):
        m = _TERM_PAIR_RE.match(raw)
        if m:
            k = m.group(1).strip()
            v = m.group(2).strip()
            if k and v:
                pairs[k] = v
    return pairs


def inspect_vault(vault_dir: str | Path) -> dict[str, Any]:
    """Kiểm tra kho `nZ SQL 2` và đếm số bản ghi theo từng loại."""
    vp = Path(vault_dir).resolve()
    luat = _load_luat(vp)
    kho_name = vp.name
    kho_file = vp / "kho.json"
    if kho_file.is_file():
        try:
            kho_meta = json.loads(kho_file.read_text(encoding="utf-8-sig"))
            if isinstance(kho_meta, dict) and kho_meta.get("ten"):
                kho_name = str(kho_meta["ten"])
        except (OSError, json.JSONDecodeError):
            pass

    counts: dict[str, int] = {}
    for loai_name in sorted(luat["loai"].keys()):
        d = vp / "du-lieu" / loai_name
        if not d.is_dir():
            counts[loai_name] = 0
            continue
        counts[loai_name] = sum(
            1 for fp in d.iterdir()
            if fp.is_file() and fp.suffix.lower() in (".md", ".json", ".jsonl")
        )
    return {
        "ok": True,
        "vault_dir": str(vp),
        "name": kho_name,
        "schema_version": int(luat.get("phien_ban", 1)),
        "types": sorted(luat["loai"].keys()),
        "counts": counts,
    }


def import_vault_to_project(
    vault_dir: str | Path,
    project_dir: str | Path,
    *,
    episode_slug: str | None = None,
    project_name: str = "",
) -> dict[str, Any]:
    """Nhập nhân vật, quy tắc/từ điển và kịch bản tập từ kho `nZ SQL 2` vào `*.nzmproject/`."""
    vp = Path(vault_dir).resolve()
    luat = _load_luat(vp)
    loai_map: dict[str, Any] = luat["loai"]

    pdir = Path(project_dir).resolve()
    if (pdir / "project.json").is_file():
        proj = NzmProject.open(pdir)
        proj.sql2_vault = str(vp)
        if project_name:
            proj.name = project_name
    else:
        proj = NzmProject.create(
            pdir,
            name=project_name or (episode_slug or pdir.stem or vp.name),
            sql2_vault=str(vp),
        )

    imported_characters = 0
    imported_glossary = 0
    imported_segments = 0
    script_file = ""
    rules_collected: list[dict[str, Any]] = []

    with proj.lock():
        # 1. Nhân vật / người
        for loai_name in ("nhan_vat", "nguoi", "characters"):
            if loai_name not in loai_map:
                continue
            for slug, fields, body in _iter_records_in_type(vp, loai_name):
                display_name = str(fields.get("ten") or fields.get("name") or slug).strip()
                voice_id = str(fields.get("giong") or fields.get("voice_id") or "mai_anh").strip()
                tone = str(fields.get("sac_thai") or fields.get("tone") or "goc").strip()
                notes = str(fields.get("vai_tro") or fields.get("notes") or body or "").strip()
                existing = proj.characters.get(slug)
                if not isinstance(existing, dict):
                    existing = {}
                proj.characters[slug] = {
                    "id": slug,
                    "name": display_name,
                    "voice_id": existing.get("voice_id") or voice_id,
                    "tone": existing.get("tone") or tone,
                    "speed": float(existing.get("speed", 1.0)),
                    "ref_audio": str(existing.get("ref_audio") or fields.get("ref_audio") or ""),
                    "default_emotion": str(existing.get("default_emotion") or fields.get("cam_xuc") or "neutral"),
                    "notes": notes,
                    "sql2_type": loai_name,
                }
                imported_characters += 1

        # 2. Quy tắc / từ điển tên riêng
        for loai_name in ("tu_dien", "glossary", "quy_tac", "thu_vien"):
            if loai_name not in loai_map:
                continue
            for slug, fields, body in _iter_records_in_type(vp, loai_name):
                if loai_name in ("tu_dien", "glossary"):
                    src = str(fields.get("tu") or fields.get("term") or fields.get("ten") or slug).strip()
                    dst = str(fields.get("phat_am") or fields.get("dich") or fields.get("reading") or fields.get("gia_tri") or "").strip()
                    if src and dst:
                        proj.glossary[src] = dst
                        imported_glossary += 1
                    for k, v in _extract_glossary_from_text(body).items():
                        proj.glossary[k] = v
                        imported_glossary += 1
                else:
                    rules_collected.append({
                        "slug": slug,
                        "type": loai_name,
                        "title": str(fields.get("ten") or slug),
                        "level": str(fields.get("muc_do") or ""),
                        "body": body,
                    })
                    for k, v in _extract_glossary_from_text(body).items():
                        proj.glossary.setdefault(k, v)
                        imported_glossary += 1

        if rules_collected:
            proj.metadata["sql2_rules"] = rules_collected

        # 3. Kịch bản / tập / công việc theo episode_slug
        if episode_slug:
            target_slug = episode_slug.strip()
            found_record: tuple[str, str, dict[str, Any], str] | None = None
            for loai_name in ("kich_ban", "tap", "viec", "muc_tieu"):
                if loai_name not in loai_map:
                    continue
                for slug, fields, body in _iter_records_in_type(vp, loai_name):
                    if slug == target_slug:
                        found_record = (loai_name, slug, fields, body)
                        break
                if found_record is not None:
                    break
            if found_record is None:
                raise FileNotFoundError(
                    f"Không tìm thấy bản ghi '{target_slug}' trong các loại kịch_ban/tap/viec/muc_tieu của {vp}"
                )
            _, slug, fields, body = found_record
            proj.ensure_layout()
            sf = proj.project_dir / "script" / f"{_safe_slug(slug)}.md"
            _atomic_write_text(sf, (body or str(fields.get("ten") or slug)) + "\n")
            script_file = f"script/{sf.name}"
            proj.metadata["episode_slug"] = slug
            if not proj.segments:
                parsed_segs = _parse_script_to_segments(body or str(fields.get("ten") or ""))
                if parsed_segs:
                    proj.segments = parsed_segs
                    proj.scenes = [{
                        "id": "scene_0",
                        "segment_ids": [s["id"] for s in parsed_segs],
                        "part_timeline": {},
                        "render_part_path": "",
                        "hashes": {},
                    }]
                    imported_segments = len(parsed_segs)

        proj.save(snapshot_history=True)

    return {
        "ok": True,
        "vault_dir": str(vp),
        "project_dir": str(proj.project_dir),
        "project_name": proj.name,
        "imported_characters": imported_characters,
        "imported_glossary": imported_glossary,
        "imported_segments": imported_segments,
        "script_file": script_file,
    }


def sync_project_status_to_vault(
    project_dir: str | Path,
    vault_dir: str | Path,
    *,
    work_slug: str | None = None,
    status: str | None = None,
    summary_note: str = "",
) -> dict[str, Any]:
    """Đồng bộ ngược trạng thái sản xuất & thành phẩm từ `*.nzmproject/` về kho `nZ SQL 2`."""
    vp = Path(vault_dir).resolve()
    luat = _load_luat(vp)
    loai_map: dict[str, Any] = luat["loai"]

    proj = NzmProject.open(project_dir)
    final_mp4 = str(proj.artifacts.get("final_mp4") or "")
    qa_report = str(proj.artifacts.get("qa_report") or "")

    # Xác thực enum trước khi ghi bất cứ file nào
    work_path: Path | None = None
    if work_slug and status:
        viec_spec = loai_map.get("viec") or {}
        allowed = (
            (viec_spec.get("truong") or {})
            .get("trang_thai", {})
            .get("gia_tri")
        )
        if allowed and status not in allowed:
            raise ValueError(
                f"Trạng thái '{status}' không hợp lệ theo luat.json (cho phép: {allowed})."
            )
        cand = vp / "du-lieu" / "viec" / f"{_safe_slug(work_slug)}.md"
        if not cand.is_file():
            raise FileNotFoundError(f"Không tìm thấy bản ghi việc: {cand}")
        work_path = cand

    updated_work = ""
    if work_path is not None and status is not None:
        _update_md_frontmatter_fields(work_path, {"trang_thai": status})
        updated_work = f"du-lieu/viec/{work_path.name}"

    log_file_rel = ""
    if "nhat_ky" in loai_map:
        log_dir = vp / "du-lieu" / "nhat_ky"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "nzm_sync.jsonl"
        note = summary_note.strip() or (
            f"Đồng bộ từ dự án {proj.name}"
            + (f" · trạng thái={status}" if status else "")
            + (f" · final={final_mp4}" if final_mp4 else "")
        )
        entry: dict[str, Any] = {
            "luc": _now_iso(),
            "noi_dung_ngan": note,
        }
        if work_slug:
            entry["viec"] = f"@viec/{_safe_slug(work_slug)}"
        if final_mp4:
            entry["final_mp4"] = final_mp4
        if qa_report:
            entry["qa_report"] = qa_report
        with open(log_path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        log_file_rel = "du-lieu/nhat_ky/nzm_sync.jsonl"

    return {
        "ok": True,
        "vault_dir": str(vp),
        "project_dir": str(proj.project_dir),
        "updated_work": updated_work,
        "status": status or "",
        "log_file": log_file_rel,
        "final_mp4": final_mp4,
        "qa_report": qa_report,
    }
