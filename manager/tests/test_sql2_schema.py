"""Kiểm tra toàn bộ bản ghi mục tiêu trong kho_nZ_SQL tuân thủ chặt chẽ luat.json."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SQL_DIR = ROOT / "kho_nZ_SQL"


def _parse_frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8-sig")
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        raise AssertionError(f"Thiếu frontmatter YAML trong {path}")
    data: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return data
        if ":" in line:
            k, v = line.split(":", 1)
            data[k.strip()] = v.strip()
    raise AssertionError(f"Frontmatter YAML chưa đóng trong {path}")


class TestSql2MucTieuSchema(unittest.TestCase):
    def test_all_five_muc_tieu_have_valid_trang_thai_enum(self):
        luat = json.loads((SQL_DIR / "luat.json").read_text(encoding="utf-8"))
        allowed = set(luat["loai"]["muc_tieu"]["truong"]["trang_thai"]["gia_tri"])
        self.assertEqual(allowed, {"mới", "đang làm", "xong", "hủy"})

        md_files = sorted((SQL_DIR / "du-lieu" / "muc_tieu").glob("*.md"))
        self.assertEqual(len(md_files), 5, f"Mong đợi 5 mục tiêu, thấy {len(md_files)}")
        for fp in md_files:
            fm = _parse_frontmatter(fp)
            self.assertTrue(fm.get("ten"), f"Thiếu trường 'ten' trong {fp.name}")
            status = fm.get("trang_thai", "")
            self.assertIn(
                status,
                allowed,
                f"Giá trị trang_thai không hợp lệ ở {fp.name}: {status!r} (cho phép: {sorted(allowed)})",
            )


if __name__ == "__main__":
    unittest.main()
