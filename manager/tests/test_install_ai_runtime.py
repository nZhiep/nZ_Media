"""Unit tests offline cho tools/install_ai_runtime.py và cấu hình shared_ai_runtime."""
from __future__ import annotations

import hashlib
import importlib.util
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "install_ai_runtime.py"

_spec = importlib.util.spec_from_file_location("install_ai_runtime", SCRIPT)
assert _spec and _spec.loader
installer = importlib.util.module_from_spec(_spec)
sys.modules["install_ai_runtime"] = installer
_spec.loader.exec_module(installer)


def _make_zip(path: Path, files: dict[str, bytes]) -> str:
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestInstallAiRuntime(unittest.TestCase):
    def test_runtime_packs_has_five_pinned_wheels(self):
        spec = installer.load_runtime_spec(ROOT / "runtime_packs.json")
        self.assertIn("ort_dml", spec)
        self.assertIn("tts_deps", spec)
        wheels = list(spec["ort_dml"]["wheels"]) + list(spec["tts_deps"]["wheels"])
        self.assertEqual(len(wheels), 5)
        for w in wheels:
            self.assertRegex(w["sha256"], r"^[0-9a-f]{64}$")
            self.assertTrue(w["url"].startswith("https://files.pythonhosted.org/"))
            self.assertTrue(w["extract_prefixes"])
            self.assertTrue(w["verify_markers"])

    def test_sha256_mismatch_rejects_extraction_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            whl = Path(td) / "fake.whl"
            dest = Path(td) / "out"
            _make_zip(whl, {"sea_g2p/__init__.py": b"ok"})
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                installer.extract_wheel_prefixes(
                    whl,
                    dest,
                    ["sea_g2p/"],
                    expected_sha256="0" * 64,
                )
            self.assertFalse((dest / "sea_g2p" / "__init__.py").exists())

    def test_zip_slip_member_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            whl = Path(td) / "slip.whl"
            dest = Path(td) / "out"
            sha = _make_zip(whl, {"vieneu_utils/../evil.txt": b"pwned"})
            with self.assertRaisesRegex(ValueError, "Zip Slip"):
                installer.extract_wheel_prefixes(
                    whl,
                    dest,
                    ["vieneu_utils/"],
                    expected_sha256=sha,
                )
            self.assertFalse((Path(td) / "evil.txt").exists())

    def test_prefix_filter_and_component_ready_check(self):
        with tempfile.TemporaryDirectory() as td:
            whl = Path(td) / "vieneu.whl"
            dest = Path(td) / "tts_deps"
            sha = _make_zip(
                whl,
                {
                    "vieneu/__init__.py": b"import torch\n",
                    "torch/__init__.py": b"bad\n",
                    "vieneu_utils/core_utils.py": b"X = 1\n",
                    "vieneu_utils/__pycache__/core_utils.cpython-312.pyc": b"pyc",
                    "vieneu/assets/voices_v3_turbo.json": b"{}",
                    "vieneu/assets/voices_v3_nano.json": b"{}",
                },
            )
            comp_spec = {
                "wheels": [
                    {
                        "verify_markers": [
                            "vieneu_utils/core_utils.py",
                            "vieneu/assets/voices_v3_turbo.json",
                            "vieneu/assets/voices_v3_nano.json",
                        ]
                    }
                ]
            }
            ok_before, missing_before = installer.component_ready(comp_spec, dest)
            self.assertFalse(ok_before)
            self.assertEqual(len(missing_before), 3)

            res = installer.extract_wheel_prefixes(
                whl,
                dest,
                ["vieneu_utils/", "vieneu/assets/"],
                expected_sha256=sha,
            )
            self.assertEqual(res["files"], 3)
            self.assertTrue((dest / "vieneu_utils" / "core_utils.py").is_file())
            self.assertFalse((dest / "vieneu" / "__init__.py").exists())
            self.assertFalse((dest / "torch").exists())
            self.assertFalse((dest / "vieneu_utils" / "__pycache__").exists())

            ok_after, missing_after = installer.component_ready(comp_spec, dest)
            self.assertTrue(ok_after)
            self.assertEqual(missing_after, [])


if __name__ == "__main__":
    unittest.main()
