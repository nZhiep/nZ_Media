"""Cong cu xu ly van ban cho nZ VN Speker (PySide6):
- Quan ly lich su van ban / file text da doc (data/history.json)
- Sua nhanh van ban: xoa hang trong, xoa ky tu lap, doi ky tu lap
- Tach cau, nhan dien tien to nhan vat (nam)/(nu)/(ten) & chia doan doc
"""
import hashlib
import json
import re
import time
import unicodedata
from pathlib import Path

MAX_HISTORY = 30

# Tien to nhan vat: (ten) hoac [ten], co the kem dau : hoac -
PFXG = re.compile(r"[\(\[（]\s*([^\)\]）]{1,30}?)\s*[\)\]）]\s*(?:[:：]|[\-–](?=\s))?")
SENT_RE = re.compile(r"[^.!?…]+(?:[.!?…]+[\"”')\]]*|$)")


def norm_speaker_key(name: str) -> str:
    k = re.sub(r"\s+", " ", unicodedata.normalize("NFC", name).strip().lower())
    return "nữ" if k == "nu" else k


def split_sentences(text: str) -> list[str]:
    out = []
    for para in re.split(r"\n+", text):
        buf = ""
        for s in SENT_RE.findall(para):
            buf += s
            if len(buf.strip()) >= 12:
                out.append(buf.strip())
                buf = ""
        if buf.strip():
            if out and len(buf.strip()) < 12:
                out[-1] += " " + buf.strip()
            else:
                out.append(buf.strip())
    return out


def parse_text_with_speakers(text: str, enabled: bool, speaker_keys: set[str]) -> dict:
    """Tach van ban thanh cau kem nguoi noi (spk), co danh dau dau tien to (hdr), dau dong (lin)."""
    sents, spk, hdr, lin = [], [], [], []
    norm_txt = unicodedata.normalize("NFC", text)
    for raw in re.split(r"\n+", norm_txt):
        parts = []
        sp = "chung"
        pos = 0
        for m in PFXG.finditer(raw):
            k = norm_speaker_key(m.group(1))
            if not (k == "chung" or k in speaker_keys):
                continue
            parts.append((sp, raw[pos:m.start()]))
            pos = m.end()
            sp = k if (enabled and k != "chung") else "chung"
        parts.append((sp, raw[pos:]))
        first_in_line = True
        for p, t in parts:
            for idx, x in enumerate(split_sentences(t)):
                sents.append(x)
                spk.append(p)
                hdr.append(bool(enabled and idx == 0 and p != "chung"))
                lin.append(first_in_line)
                first_in_line = False
    # Tu noi ngan kep giua 2 doan cung nguoi noi -> doc cung giong
    for i in range(1, len(sents) - 1):
        if len(sents[i]) < 10 and not lin[i] and not lin[i + 1] and spk[i - 1] == spk[i + 1] and spk[i] != spk[i - 1]:
            spk[i] = spk[i - 1]
            hdr[i] = False
    return {"S": sents, "K": spk, "H": hdr, "L": lin}


def build_chunks(sents: list[str], spk: list[str], sk: list[bool], maxc: int = 220, short_limit: int = 260) -> tuple[list[dict], list[int], int]:
    """Gop cau thanh doan TTS; doan dau 1 cau de ra tieng som, doi nguoi noi luon tach doan."""
    chunks, pre = [], []
    n = 0
    for i, s in enumerate(sents):
        pre.append(n)
        if not sk[i]:
            n += len(s) + 1
    total = n
    if not sents:
        return [], pre, 0
    is_short = total <= short_limit
    a, length, csp = 0, 0, None
    for i, s in enumerate(sents):
        if sk[i]:
            continue
        limit = 10**9 if is_short else (1 if len(chunks) == 0 else maxc)
        if length > 0 and (spk[i] != csp or length + len(s) > limit):
            chunks.append({"a": a, "b": i - 1, "sp": csp})
            a, length, csp = i, 0, None
        if csp is None:
            csp = spk[i]
        length += len(s) + 1
    chunks.append({"a": a, "b": len(sents) - 1, "sp": csp or "chung"})
    for c in chunks:
        c["text"] = " ".join(sents[j] for j in range(c["a"], c["b"] + 1) if not sk[j])
        c["n"] = len(c["text"]) + 1
    return chunks, pre, total


# ---- Cong cu sua nhanh van ban ----
def remove_blank_lines(text: str) -> tuple[str, int]:
    """Xoa toan bo dong trong (chi co khoang trang). Tra ve (text_moi, so_dong_da_xoa)."""
    lines = text.splitlines()
    kept = [ln for ln in lines if ln.strip()]
    removed = len(lines) - len(kept)
    return "\n".join(kept), removed


def remove_repeated_chars(text: str, mode: str = "symbols", min_count: int = 3) -> tuple[str, int]:
    """Xoa nhieu ky tu giong nhau dung lien tiep.
    mode:
      - 'symbols': xoa chuoi ky tu dac biet lap >= min_count (---, ===, ***, ..., ~~~, ###, +++, |||)
      - 'spaces':  gop nhieu khoang trang/tab lien tiep thanh 1 dau cach
      - 'any':     xoa moi chuoi ky tu giong nhau lap >= min_count (khong tinh xuong dong)
    """
    min_count = max(2, int(min_count))
    if mode == "spaces":
        new_t, n = re.subn(r"[ \t]{2,}", " ", text)
        return new_t, n
    if mode == "any":
        pat = re.compile(r"([^\r\n])\1{" + str(min_count - 1) + r",}")
        new_t, n = pat.subn("", text)
        return new_t, n
    # mac dinh: ky tu dac biet / dau cau lap >= min_count
    pat = re.compile(r"([^\w\s])\1{" + str(min_count - 1) + r",}")
    new_t, n = pat.subn("", text)
    return new_t, n


def replace_repeated_chars(text: str, target_char: str = "", replacement: str = "", min_count: int = 2) -> tuple[str, int]:
    """Doi nhieu ky tu giong nhau dung lien tiep thanh chuoi moi.
    - Neu target_char co gia tri (vd: '-', '*', '.', ' '): doi chuoi lap >= min_count cua ky tu/chuoi do thanh replacement.
    - Neu target_char rong: doi moi chuoi ky tu giong nhau (tru xuong dong) lap >= min_count thanh replacement.
    """
    min_count = max(2, int(min_count))
    if target_char:
        pat = re.compile(r"(?:" + re.escape(target_char) + r"){" + str(min_count) + r",}")
    else:
        pat = re.compile(r"([^\r\n])\1{" + str(min_count - 1) + r",}")
    new_t, n = pat.subn(lambda _m: replacement, text)
    return new_t, n


# ---- Quan ly bo nho lich su file text da doc (data/history.json) ----
class TextHistory:
    def __init__(self, history_file: Path, max_items: int = MAX_HISTORY):
        self.path = Path(history_file)
        self.max_items = max_items

    def load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [x for x in data if isinstance(x, dict) and x.get("text")]
        except Exception:
            pass
        return []

    def _save(self, items: list[dict]):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items[: self.max_items], ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def add(self, text: str, title: str = "", file_path: str = "") -> dict | None:
        clean = text.strip()
        if len(clean) < 3:
            return None
        digest = hashlib.sha1(clean.encode("utf-8")).hexdigest()[:12]
        if not title:
            first_line = next((ln.strip() for ln in clean.splitlines() if ln.strip()), "")
            title = (first_line[:48] + "…") if len(first_line) > 48 else first_line
        entry = {
            "id": digest,
            "title": title or "Văn bản không tiêu đề",
            "file_path": file_path,
            "chars": len(clean),
            "ts": time.strftime("%d/%m %H:%M"),
            "text": clean[:250_000],  # gioi han 250k ky tu/muc de file history gon nhe
        }
        items = [x for x in self.load() if x.get("id") != digest]
        items.insert(0, entry)
        self._save(items)
        return entry

    def delete(self, entry_id: str):
        items = [x for x in self.load() if x.get("id") != entry_id]
        self._save(items)

    def clear(self):
        self._save([])
