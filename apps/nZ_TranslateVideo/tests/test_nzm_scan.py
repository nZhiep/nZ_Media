"""Test luồng quét chữ & dựng mặt nạ 3 tầng của nzm (`nztv.nzm_scan`).

Chạy (từ thư mục nZ_TranslateVideo):
    python -m unittest tests.test_nzm_scan -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nztv import covers, erase, media, nzm_render, nzm_scan  # noqa: E402
from nztv.project import Cover, Project  # noqa: E402

try:
    FF = media.find_ffmpeg()
except Exception:
    FF = None

HAVE_NZM_SCAN = nzm_scan.supports_scan()


def _make_clip_with_box(out_mp4: Path, *, duration: float = 3.0) -> None:
    """Tạo video 320x180 H.264 có dải chữ trắng viền đen xuất hiện từ 0.8s đến 2.2s."""
    assert FF is not None
    vf = (
        "drawbox=x=60:y=126:w=200:h=28:color=black@1.0:t=fill:enable='between(t,0.8,2.2)',"
        "drawbox=x=64:y=130:w=192:h=20:color=white@1.0:t=fill:enable='between(t,0.8,2.2)'"
    )
    r = subprocess.run(
        [
            FF, "-y", "-v", "error",
            "-f", "lavfi", "-i", f"color=c=#14461e:s=320x180:r=10:d={duration}",
            "-vf", vf,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            str(out_mp4),
        ],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stderr


class NzmScanFallbackTests(unittest.TestCase):
    def test_disabled_env_forces_fallback(self):
        p = Project(video="clip.mp4", duration=3.0, width=320, height=180, fps=10.0)
        with mock.patch.dict(os.environ, {nzm_scan.ENV_DISABLE: "1"}):
            self.assertFalse(nzm_scan.supports_scan())
            self.assertFalse(nzm_scan.winrt_zh_available())
            self.assertIsNone(nzm_scan.scan_zones(p, [{"id": 1, "x": 10, "y": 10, "w": 40, "h": 20, "start": 0.0, "end": 3.0}]))
            self.assertIsNone(nzm_scan.scan_strips(p))
            self.assertFalse(nzm_scan.build_erase_masks(p, "sig"))

    def test_ocr_engine_pref_reads_env_and_settings(self):
        with mock.patch.dict(os.environ, {nzm_scan.ENV_OCR_ENGINE: "winrt"}):
            self.assertEqual(nzm_scan.ocr_engine_pref({"ocr_engine": "rapidocr"}), "winrt")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(nzm_scan.ENV_OCR_ENGINE, None)
            self.assertEqual(nzm_scan.ocr_engine_pref({"ocr_engine": "rapidocr"}), "rapidocr")
            self.assertEqual(nzm_scan.ocr_engine_pref({"ocr_engine": "unknown"}), "auto")


@unittest.skipUnless(HAVE_NZM_SCAN and FF is not None, "cần nzm có scan/mask và ffmpeg")
class NzmScanIntegrationTests(unittest.TestCase):
    def test_ocr_info_reports_supported(self):
        info = nzm_scan.ocr_info(refresh=True)
        self.assertTrue(info["supported"])
        self.assertIsInstance(info["languages"], list)

    def test_zones_strips_mask_and_render_end_to_end(self):
        with tempfile.TemporaryDirectory(prefix="nztv_test_nzscan_") as td:
            root = Path(td)
            vid = root / "clip.mp4"
            _make_clip_with_box(vid, duration=3.0)

            p = Project(
                video=str(vid), duration=3.0, width=320, height=180, fps=10.0,
                has_audio=False,
            )
            p.dir.mkdir(parents=True, exist_ok=True)
            p.covers = [Cover(id=1, x=52, y=120, w=216, h=40, start=0.0, end=3.0, mode="erase")]

            # 1. Tầng 1: scan_zones
            z_res = nzm_scan.scan_zones(
                p, [{"id": 1, "x": 52, "y": 120, "w": 216, "h": 40, "start": 0.0, "end": 3.0, "ref_t": 1.5}],
                interval=0.2, expand_px=0,
            )
            self.assertIsNotNone(z_res)
            spans = z_res[1]["spans"]
            self.assertTrue(spans, f"expected spans, got {z_res}")
            s_t, e_t = spans[0]
            self.assertGreaterEqual(s_t, 0.4)
            self.assertLessEqual(e_t, 2.6)

            # 2. Tầng 1 + 3: scan_strips (none + crops_dir) và winrt
            crops_dir = root / "crops"
            st_none = nzm_scan.scan_strips(p, interval=0.2, top=0.45, ocr_mode="none", crops_dir=crops_dir)
            self.assertIsNotNone(st_none)
            self.assertGreater(st_none["frames_total"], 0)
            self.assertTrue(st_none["crops"])

            if nzm_scan.winrt_zh_available():
                st_winrt = nzm_scan.scan_strips(p, interval=0.2, top=0.45, ocr_mode="winrt")
                self.assertIsNotNone(st_winrt)
                self.assertEqual(st_winrt["ocr_used"], "winrt")

            # 3. Tầng 2: build_erase_masks + đọc qua erase.load_cached_regions + render bằng nzm
            sig = erase._project_signature(p)
            ok_mask = nzm_scan.build_erase_masks(p, sig, interval=0.2, refine=True)
            self.assertTrue(ok_mask)
            manifest = Path(p.dir) / "erase" / "manifest.json"
            self.assertTrue(manifest.is_file())
            mdata = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(mdata["sig"], sig)
            self.assertTrue(mdata["regions"])

            regions = erase.load_cached_regions(p)
            self.assertIsNotNone(regions)
            self.assertEqual(len(regions), len(mdata["regions"]))

            out_mp4 = root / "out.mp4"
            res = nzm_render.render(p, str(out_mp4))
            self.assertTrue(out_mp4.is_file(), f"render failed: {res}")
            self.assertGreater(out_mp4.stat().st_size, 1000)

    def test_nzm_mask_and_render_covers_top_half_when_expanded_beyond_ocr_det(self):
        """Hai thanh trắng xếp chồng; OCR chỉ thấy thanh dưới (y=124..144). Khi cover bao cả 2 thanh (y=92..148)
        dù fixed_box=True hay dự án cũ fixed_box=False, nzm mask & render đều phải xoá sạch cả thanh trên."""
        assert FF is not None
        with tempfile.TemporaryDirectory(prefix="nztv_test_nztop_") as td:
            root = Path(td)
            vid = root / "two_bars.mp4"
            vf = (
                "drawbox=x=60:y=96:w=200:h=20:color=white@1.0:t=fill:enable='between(t,0.5,2.5)',"
                "drawbox=x=60:y=124:w=200:h=20:color=white@1.0:t=fill:enable='between(t,0.5,2.5)'"
            )
            r = subprocess.run(
                [
                    FF, "-y", "-v", "error",
                    "-f", "lavfi", "-i", "color=c=#14461e:s=320x180:r=10:d=3.0",
                    "-vf", vf,
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                    str(vid),
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr)

            def sample_rgb(video_path: Path, t: float, x: int, y: int) -> tuple[int, int, int]:
                pr = subprocess.run(
                    [
                        FF, "-v", "error", "-ss", f"{t:.2f}", "-i", str(video_path),
                        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
                    ],
                    capture_output=True,
                )
                self.assertEqual(pr.returncode, 0)
                idx = (y * 320 + x) * 3
                return (pr.stdout[idx], pr.stdout[idx + 1], pr.stdout[idx + 2])

            dets = [
                {
                    "t": round(i * 0.5, 3),
                    "boxes": (
                        [{"x": 60, "y": 124, "w": 200, "h": 20, "text": "下排", "score": 0.99}]
                        if 0.5 <= i * 0.5 <= 2.5 else []
                    ),
                }
                for i in range(7)
            ]

            for label, fixed_box in (("fixed_true", True), ("legacy_fixed_false", False)):
                p = Project(
                    video=str(vid), duration=3.0, width=320, height=180, fps=10.0,
                    has_audio=False,
                )
                p.dir.mkdir(parents=True, exist_ok=True)
                (p.dir / "ocr_dets.json").write_text(
                    json.dumps({"interval": 0.5, "top": 0.0, "dets": dets}), encoding="utf-8",
                )
                p.covers = [
                    Cover(
                        id=1, x=52, y=92, w=216, h=56, start=0.4, end=2.6,
                        mode="solid" if not fixed_box else "erase", color="#000000",
                        note="tự phát hiện (OCR)", fixed_box=fixed_box,
                    )
                ]
                p.save()

                regs = erase.prepare_erase_regions(p, force=True, refine=False)
                self.assertEqual(len(regs), 1, f"{label}: phải giữ nguyên 1 vùng")
                self.assertLessEqual(regs[0].y, 92, f"{label}: vùng xoá bị cắt mất nửa trên")
                self.assertGreaterEqual(regs[0].y + regs[0].h, 148, f"{label}: vùng xoá bị cắt mất nửa dưới")

                out_mp4 = root / f"out_{label}.mp4"
                nzm_render.render(p, str(out_mp4))
                self.assertTrue(out_mp4.is_file())

                top_rgb = sample_rgb(out_mp4, 1.5, 160, 106)
                bot_rgb = sample_rgb(out_mp4, 1.5, 160, 134)
                # Thanh trắng gốc ~ (255,255,255); sau khi xoá phải gần nền xanh đậm (~20,70,30)
                self.assertLess(max(top_rgb), 130, f"{label}: thanh TRÊN chưa bị xoá, RGB={top_rgb}")
                self.assertLess(max(bot_rgb), 130, f"{label}: thanh DƯỚI chưa bị xoá, RGB={bot_rgb}")
                self.assertGreater(top_rgb[1] - top_rgb[0], 15, f"{label}: thanh TRÊN bị tô đen đặc thay vì xoá nền, RGB={top_rgb}")


if __name__ == "__main__":
    unittest.main()
