"""Kiểm tra toàn bộ bản ghi mục tiêu & việc trong kho_nZ_SQL tuân thủ chặt chẽ luat.json."""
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
    def test_all_muc_tieu_and_viec_comply_with_luat_json(self):
        luat = json.loads((SQL_DIR / "luat.json").read_text(encoding="utf-8"))
        allowed_mt = set(luat["loai"]["muc_tieu"]["truong"]["trang_thai"]["gia_tri"])
        allowed_viec = set(luat["loai"]["viec"]["truong"]["trang_thai"]["gia_tri"])
        self.assertEqual(allowed_mt, {"mới", "đang làm", "xong", "hủy"})
        self.assertEqual(allowed_viec, {"cần làm", "đang làm", "chờ", "xong", "hủy"})

        mt_files = sorted((SQL_DIR / "du-lieu" / "muc_tieu").glob("*.md"))
        self.assertEqual(len(mt_files), 8, f"Mong đợi 8 mục tiêu, thấy {len(mt_files)}")
        mt_slugs = {fp.stem for fp in mt_files}
        for fp in mt_files:
            fm = _parse_frontmatter(fp)
            self.assertTrue(fm.get("ten"), f"Thiếu trường 'ten' trong {fp.name}")
            status = fm.get("trang_thai", "")
            self.assertIn(
                status,
                allowed_mt,
                f"Giá trị trang_thai không hợp lệ ở {fp.name}: {status!r} (cho phép: {sorted(allowed_mt)})",
            )

        viec_files = sorted((SQL_DIR / "du-lieu" / "viec").glob("*.md"))
        self.assertEqual(len(viec_files), 43, f"Mong đợi 43 việc, thấy {len(viec_files)}")
        for fp in viec_files:
            fm = _parse_frontmatter(fp)
            self.assertTrue(fm.get("ten"), f"Thiếu trường 'ten' trong {fp.name}")
            status = fm.get("trang_thai", "")
            self.assertIn(
                status,
                allowed_viec,
                f"Giá trị trang_thai không hợp lệ ở {fp.name}: {status!r} (cho phép: {sorted(allowed_viec)})",
            )
            if "uu_tien" in fm and fm["uu_tien"]:
                pr = int(fm["uu_tien"])
                self.assertGreaterEqual(pr, 1, f"uu_tien < 1 ở {fp.name}")
                self.assertLessEqual(pr, 5, f"uu_tien > 5 ở {fp.name}")
            thuoc = fm.get("thuoc", "")
            if thuoc.startswith("@muc_tieu/"):
                slug = thuoc.split("/", 1)[1].strip()
                self.assertIn(slug, mt_slugs, f"Tham chiếu thuoc không tồn tại ở {fp.name}: {thuoc}")


if __name__ == "__main__":
    unittest.main()
