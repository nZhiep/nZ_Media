"""Kiểm thử NZM 0.6 Animation Studio (`animation_studio.py` + `incremental.build_full_timeline`)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHARED = str(ROOT / "shared_code")
if SHARED not in sys.path:
    sys.path.insert(0, SHARED)

from nz_media_sdk.animation_studio import (  # noqa: E402
    AnimationLibrary,
    apply_camera_direction_to_project,
    check_continuity,
    direct_scene_camera,
    generate_a5_blind_review_sheet,
    run_incremental_render_plan,
    score_a5_blind_review,
)
from nz_media_sdk.incremental import (  # noqa: E402
    _atomic_write_bytes,
    _encode_solid_png,
    build_full_timeline,
    write_part_timelines,
)
from nz_media_sdk.project import NzmProject, _atomic_write_json  # noqa: E402

NZM_EXE = ROOT / "dist" / "nzm.exe"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _make_three_scene_project(project_dir: Path, *, width: int = 1280, height: int = 720) -> NzmProject:
    proj = NzmProject.create(
        project_dir,
        name="Tập 01 — Xưởng hoạt hình",
        settings={"fps": 30, "width": width, "height": height, "language_src": "vi", "language_dst": "vi"},
    )
    proj.segments = [
        {
            "id": "seg_0",
            "start": 0.0,
            "end": 4.0,
            "speaker": "bong_tho",
            "src_text": "Xin chào.",
            "dst_text": "Xin chào.",
            "voice_file": "voices/seg_0.wav",
            "viseme_file": "cache/seg_0.viseme.json",
            "scene_id": "scene_0",
            "hashes": {},
        },
        {
            "id": "seg_1",
            "start": 4.0,
            "end": 7.0,
            "speaker": "bong_tho",
            "src_text": "Cẩn thận phía trước!",
            "dst_text": "Cẩn thận phía trước!",
            "voice_file": "voices/seg_1.wav",
            "viseme_file": "cache/seg_1.viseme.json",
            "scene_id": "scene_1",
            "hashes": {},
        },
        {
            "id": "seg_2",
            "start": 7.0,
            "end": 12.0,
            "speaker": "bong_tho",
            "src_text": "Chúng ta đi thôi?",
            "dst_text": "Chúng ta đi thôi?",
            "voice_file": "voices/seg_2.wav",
            "viseme_file": "cache/seg_2.viseme.json",
            "scene_id": "scene_2",
            "hashes": {},
        },
        {
            "id": "seg_3",
            "start": 12.0,
            "end": 15.0,
            "speaker": "gau_nau",
            "src_text": "Được rồi, đi cùng nhau nhé.",
            "dst_text": "Được rồi, đi cùng nhau nhé.",
            "voice_file": "voices/seg_3.wav",
            "viseme_file": "cache/seg_3.viseme.json",
            "scene_id": "scene_2",
            "hashes": {},
        },
    ]
    proj.scenes = [
        {
            "id": "scene_0",
            "segment_ids": ["seg_0"],
            "part_timeline": {},
            "render_part_path": "renders/part_scene_0.mp4",
            "hashes": {},
        },
        {
            "id": "scene_1",
            "segment_ids": ["seg_1"],
            "part_timeline": {},
            "render_part_path": "renders/part_scene_1.mp4",
            "hashes": {},
        },
        {
            "id": "scene_2",
            "segment_ids": ["seg_2", "seg_3"],
            "part_timeline": {},
            "render_part_path": "renders/part_scene_2.mp4",
            "hashes": {},
        },
    ]
    proj.mark_step_clean("text")
    proj.mark_step_clean("voice")
    proj.mark_step_clean("viseme")
    proj.mark_step_clean("render_part")
    proj.mark_step_clean("audio_mix")
    proj.mark_step_clean("final_mp4")
    proj.save()
    return proj


def _run_nzm_check(timeline_json: Path) -> subprocess.CompletedProcess[str]:
    proc = subprocess.Popen(
        [str(NZM_EXE), "check", str(timeline_json)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )
    try:
        stdout, stderr = proc.communicate(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.stderr is not None:
            proc.stderr.close()
    return subprocess.CompletedProcess(proc.args, proc.returncode, stdout, stderr)


class TestAnimationLibrary(unittest.TestCase):
    def test_discovers_starter_system_manifests(self):
        lib = AnimationLibrary()
        bong = lib.get("character", "bong_tho")
        self.assertIsNotNone(bong)
        assert bong is not None
        self.assertEqual(bong["scope"], "system")
        self.assertEqual(bong["schema_version"], 1)
        self.assertIn("examples/bong/", bong["rig_path"])

        motion = lib.get("motion", "walk_idle_wave")
        self.assertIsNotNone(motion)
        assert motion is not None
        self.assertEqual(motion["action_name"], "wave")

        scene = lib.get("scene", "vuon_tao_1080p")
        self.assertIsNotNone(scene)
        assert scene is not None
        self.assertEqual(scene["location"], "vuon_tao")
        self.assertEqual(scene["lighting"], "daylight")

    def test_project_override_search_and_instantiate(self):
        with tempfile.TemporaryDirectory(prefix="nzm_lib_") as td:
            pdir = Path(td) / "du_an.nzmproject"
            proj = NzmProject.create(pdir, name="Dự án thư viện")
            lib = AnimationLibrary(pdir)

            # Đăng ký ghi đè nhân vật bong_tho ở cấp dự án
            lib.register_character(
                "bong_tho",
                name="Bông Thỏ (Áo mưa)",
                rig_path="characters/bong_rain.json",
                voice_id="ngoc_huyen",
                tags=["rain", "starter"],
                scope="project",
            )
            lib.register_motion(
                "chao_nhanh",
                name="Chào nhanh",
                library_path="assets/motions/custom.json",
                action_name="wave_fast",
                duration_s=1.2,
                ik_enabled=True,
                tags=["greeting", "fast"],
                scope="project",
            )

            # scope="all" ưu tiên bản project
            resolved = lib.get("character", "bong_tho", scope="all")
            self.assertIsNotNone(resolved)
            assert resolved is not None
            self.assertEqual(resolved["scope"], "project")
            self.assertEqual(resolved["name"], "Bông Thỏ (Áo mưa)")

            # scope="system" vẫn thấy bản gốc
            sys_orig = lib.get("character", "bong_tho", scope="system")
            self.assertIsNotNone(sys_orig)
            assert sys_orig is not None
            self.assertEqual(sys_orig["scope"], "system")
            self.assertEqual(sys_orig["name"], "Bông Thỏ")

            # Tìm theo query & tags
            found_q = lib.search("motion", query="chào", tags=["greeting"])
            self.assertEqual([x["id"] for x in found_q], ["chao_nhanh"])
            found_sys_tag = lib.search("scene", tags=["outdoor", "1080p"])
            self.assertEqual([x["id"] for x in found_sys_tag], ["vuon_tao_1080p"])

            # Instantiate mẫu cảnh vào project
            res = lib.instantiate_scene_from_template(
                proj,
                "vuon_tao_1080p",
                "scene_intro",
                segment_ids=["seg_a"],
                duration_s=4.5,
            )
            self.assertTrue(res["ok"])
            reopened = NzmProject.open(pdir)
            d = reopened.metadata["scene_directives"]["scene_intro"]
            self.assertEqual(d["location"], "vuon_tao")
            self.assertEqual(d["lighting"], "daylight")
            self.assertEqual(d["camera_preset"], "medium")
            self.assertEqual(reopened.scenes[0]["segment_ids"], ["seg_a"])
            self.assertEqual(reopened.scenes[0]["part_timeline"]["duration"], 4.5)


class TestCameraDirector(unittest.TestCase):
    def test_camera_direction_and_nzm_check_part_and_full(self):
        with tempfile.TemporaryDirectory(prefix="nzm_cam_") as td:
            pdir = Path(td) / "cam.nzmproject"
            proj = _make_three_scene_project(pdir)
            proj.metadata.setdefault("scene_directives", {})["scene_0"] = {
                "location": "vuon_tao",
                "lighting": "daylight",
            }
            proj.save()

            d0 = direct_scene_camera(proj, "scene_0", scene_index=0)
            self.assertIsNone(d0["transition_in"])
            ops0 = [e["op"] for e in d0["effects"]]
            self.assertIn("fade_in", ops0)
            self.assertIn("ken_burns", ops0)
            kb0 = next(e for e in d0["effects"] if e["op"] == "ken_burns")
            for k in ("from_x", "from_y", "to_x", "to_y", "start_scale", "end_scale", "start", "duration"):
                self.assertIn(k, kb0)
            self.assertNotIn("from", kb0)
            self.assertNotIn("to", kb0)

            d1 = direct_scene_camera(
                proj,
                "scene_1",
                actors=[{"id": "bong_tho", "x_norm": 0.42, "y_norm": 0.5, "scale": 1.0}],
                scene_index=1,
            )
            self.assertEqual(d1["shot_type"], "reaction")
            self.assertIsNotNone(d1["transition_in"])
            self.assertIn("camera_shake", [e["op"] for e in d1["effects"]])

            d2 = direct_scene_camera(proj, "scene_2", scene_index=2)
            self.assertEqual(d2["shot_type"], "two_shot")
            self.assertIsNotNone(d2["transition_in"])

            applied = apply_camera_direction_to_project(
                proj,
                actors_by_scene={
                    "scene_1": [{"id": "bong_tho", "x_norm": 0.42, "y_norm": 0.5, "scale": 1.0}],
                    "scene_2": [
                        {"id": "bong_tho", "x_norm": 0.3, "y_norm": 0.5, "scale": 1.0},
                        {"id": "gau_nau", "x_norm": 0.7, "y_norm": 0.5, "scale": 1.0},
                    ],
                },
            )
            self.assertTrue(applied["ok"])
            self.assertEqual(applied["updated_scenes"], ["scene_0", "scene_1", "scene_2"])

            reopened = NzmProject.open(pdir)
            # Metadata template cũ được giữ nguyên
            self.assertEqual(reopened.metadata["scene_directives"]["scene_0"]["location"], "vuon_tao")
            self.assertIsNone(reopened.metadata["scene_directives"]["scene_0"]["transition_in"])

            # Ghi part timelines: effects có mặt, transition_in KHÔNG có mặt ở part đơn lẻ
            written = write_part_timelines(reopened)
            self.assertEqual(len(written), 3)
            for p_path in written:
                payload = json.loads(p_path.read_text(encoding="utf-8"))
                self.assertIn("effects", payload["scenes"][0])
                self.assertNotIn("transition_in", payload["scenes"][0])

            # Build full timeline: scenes[0] không có transition_in, scenes[1] & scenes[2] có
            full_tl = build_full_timeline(reopened)
            self.assertEqual(len(full_tl["scenes"]), 3)
            self.assertNotIn("transition_in", full_tl["scenes"][0])
            self.assertIn("transition_in", full_tl["scenes"][1])
            self.assertIn("transition_in", full_tl["scenes"][2])
            full_path = pdir / "timeline" / "full.json"
            _atomic_write_json(full_path, full_tl)

            # Kiểm chứng thực tế bằng dist\nzm.exe check nếu có
            if NZM_EXE.is_file():
                for p_path in written:
                    chk = _run_nzm_check(p_path)
                    self.assertEqual(
                        chk.returncode,
                        0,
                        f"nzm check thất bại cho {p_path}:\n{chk.stdout}\n{chk.stderr}",
                    )
                chk_full = _run_nzm_check(full_path)
                self.assertEqual(
                    chk_full.returncode,
                    0,
                    f"nzm check thất bại cho full.json:\n{chk_full.stdout}\n{chk_full.stderr}",
                )

    def test_full_timeline_skips_too_long_or_overlapping_transition(self):
        with tempfile.TemporaryDirectory(prefix="nzm_tr_") as td:
            pdir = Path(td) / "tr.nzmproject"
            proj = NzmProject.create(pdir, name="Test transition bounds")
            proj.scenes = [
                {"id": "s0", "segment_ids": [], "part_timeline": {"duration": 1.0}, "render_part_path": "", "hashes": {}},
                {"id": "s1", "segment_ids": [], "part_timeline": {"duration": 1.0}, "render_part_path": "", "hashes": {}},
                {"id": "s2", "segment_ids": [], "part_timeline": {"duration": 1.0}, "render_part_path": "", "hashes": {}},
            ]
            proj.metadata["scene_directives"] = {
                "s0": {"transition_in": {"type": "fade", "duration": 0.4}},
                "s1": {"transition_in": {"type": "fade", "duration": 0.7}},
                "s2": {"transition_in": {"type": "zoom_in", "duration": 0.5}},
            }
            full_tl = build_full_timeline(proj)
            self.assertNotIn("transition_in", full_tl["scenes"][0])
            self.assertIn("transition_in", full_tl["scenes"][1])
            # 0.7 + 0.5 > 1.0 nên s2 bị bỏ transition_in để không vi phạm spec.rs
            self.assertNotIn("transition_in", full_tl["scenes"][2])

            # Nếu s1 transition >= duration (1.0), bị bỏ qua
            proj.metadata["scene_directives"]["s1"]["transition_in"]["duration"] = 1.0
            full_tl2 = build_full_timeline(proj)
            self.assertNotIn("transition_in", full_tl2["scenes"][1])
            self.assertIn("transition_in", full_tl2["scenes"][2])


class TestContinuityChecker(unittest.TestCase):
    def test_clean_sequence_and_all_five_violations(self):
        with tempfile.TemporaryDirectory(prefix="nzm_cont_") as td:
            proj = NzmProject.create(Path(td) / "cont.nzmproject", name="Continuity")

            clean_states = [
                {
                    "scene_id": "s0",
                    "location": "vuon_tao",
                    "lighting": "daylight",
                    "actors": [
                        {
                            "id": "bong",
                            "facing": "right",
                            "x": 0.3,
                            "y": 0.5,
                            "expression": "neutral",
                            "rig": "bong_v1.json",
                            "variant": "casual",
                        }
                    ],
                },
                {
                    "scene_id": "s1",
                    "location": "vuon_tao",
                    "lighting": "daylight",
                    "actors": [
                        {
                            "id": "bong",
                            "facing": "right",
                            "x": 0.45,
                            "y": 0.5,
                            "expression": "happy",
                            "rig": "bong_v1.json",
                            "variant": "casual",
                        }
                    ],
                },
            ]
            clean_res = check_continuity(proj, scene_states=clean_states)
            self.assertTrue(clean_res["ok"])
            self.assertEqual(clean_res["issue_count"], 0)
            self.assertEqual(clean_res["scenes_checked"], 2)

            bad_states = [
                clean_states[0],
                {
                    "scene_id": "s1",
                    "location": "vuon_tao",
                    "lighting": "night",  # lighting_mismatch
                    "transition_cut": False,
                    "actors": [
                        {
                            "id": "bong",
                            "facing": "left",  # facing_flip_without_turn
                            "x": 0.85,  # position_teleport (0.55 > 0.35)
                            "y": 0.5,
                            "expression": "happy",
                            "rig": "bong_v2.json",  # rig_or_costume_drift
                            "variant": "winter",
                        }
                    ],
                },
                {
                    "scene_id": "s2",
                    "location": "vuon_tao",
                    "lighting": "night",
                    "actors": [
                        {
                            "id": "bong",
                            "facing": "left",
                            "x": 0.85,
                            "y": 0.5,
                            "expression": "sad",  # expression_whiplash (happy -> sad)
                            "rig": "bong_v2.json",
                            "variant": "winter",
                        }
                    ],
                },
            ]
            bad_res = check_continuity(proj, scene_states=bad_states)
            self.assertFalse(bad_res["ok"])
            codes = {i["code"] for i in bad_res["issues"]}
            self.assertEqual(
                codes,
                {
                    "facing_flip_without_turn",
                    "position_teleport",
                    "expression_whiplash",
                    "lighting_mismatch",
                    "rig_or_costume_drift",
                },
            )
            self.assertEqual(bad_res["errors"], 2)
            self.assertEqual(bad_res["warnings"], 3)

            # transition_cut=True cho phép đổi địa điểm/ánh sáng/vị trí/biểu cảm/trang phục
            cut_states = [
                clean_states[0],
                {**bad_states[1], "transition_cut": True},
            ]
            cut_res = check_continuity(proj, scene_states=cut_states)
            self.assertTrue(cut_res["ok"])

            # Tọa độ pixel (>1.5) tự dùng ngưỡng 0.35 * width
            px_res = check_continuity(
                proj,
                scene_states=[
                    {"scene_id": "s0", "location": "park", "lighting": "day", "actors": [{"id": "a", "x": 100, "y": 200}]},
                    {"scene_id": "s1", "location": "park", "lighting": "day", "actors": [{"id": "a", "x": 900, "y": 200}]},
                ],
            )
            self.assertEqual([i["code"] for i in px_res["issues"]], ["position_teleport"])


class TestIncrementalRenderAndA5Review(unittest.TestCase):
    def test_incremental_render_only_dirty_scene_and_rejects_bad_backend(self):
        with tempfile.TemporaryDirectory(prefix="nzm_ren_") as td:
            pdir = Path(td) / "ren.nzmproject"
            proj = _make_three_scene_project(pdir)

            with self.assertRaises(ValueError):
                run_incremental_render_plan(proj, backend="quantum")

            # Làm bẩn riêng scene_1 qua sửa lời thoại seg_1
            proj.update_segment_text("seg_1", dst_text="Cẩn thận tảng đá phía trước!")
            proj.save()

            calls: list[tuple[Path, Path, str]] = []

            def _fake_render(tl_path: Path, out_mp4: Path, backend: str) -> dict:
                calls.append((tl_path, out_mp4, backend))
                out_mp4.parent.mkdir(parents=True, exist_ok=True)
                _atomic_write_bytes(out_mp4, b"fake-mp4")
                return {"ok": True}

            res1 = run_incremental_render_plan(
                proj,
                render_fn=_fake_render,
                backend="gpu",
                write_timelines=True,
            )
            self.assertTrue(res1["ok"])
            self.assertEqual(res1["backend"], "gpu")
            self.assertEqual(res1["rendered_scenes"], ["scene_1"])
            self.assertEqual(res1["reused_scenes"], ["scene_0", "scene_2"])
            self.assertAlmostEqual(res1["saved_scenes_ratio"], 2 / 3)
            self.assertEqual(len(calls), 1)
            self.assertTrue(calls[0][0].is_file())
            self.assertTrue(calls[0][1].is_file())
            self.assertEqual(calls[0][2], "gpu")

            # Lần chạy 2: mọi cảnh đã sạch → không render lại cảnh nào
            res2 = run_incremental_render_plan(
                NzmProject.open(pdir),
                render_fn=_fake_render,
                backend="gpu",
                write_timelines=True,
            )
            self.assertEqual(res2["rendered_scenes"], [])
            self.assertEqual(res2["reused_scenes"], ["scene_0", "scene_1", "scene_2"])
            self.assertAlmostEqual(res2["saved_scenes_ratio"], 1.0)
            self.assertEqual(len(calls), 1)
            self.assertGreaterEqual(res2["estimated_saved_ms"], 0.0)

    def test_a5_blind_review_sheet_and_scoring(self):
        with tempfile.TemporaryDirectory(prefix="nzm_a5_") as td:
            pairs = [
                {
                    "id": f"pair_{i:02d}",
                    "label": f"Câu thoại số {i}",
                    "a5_src": f"a5/clip_{i:02d}.mp4",
                    "a2_src": f"a2/clip_{i:02d}.mp4",
                }
                for i in range(1, 21)
            ]
            out_html = Path(td) / "a5_blind_review.html"
            sheet1 = generate_a5_blind_review_sheet(pairs, out_html=out_html, seed=42)
            sheet2 = generate_a5_blind_review_sheet(pairs, out_html=out_html, seed=42)
            self.assertTrue(sheet1["ok"])
            self.assertEqual(sheet1["pair_count"], 20)
            self.assertEqual(sheet1["key_map"], sheet2["key_map"])
            self.assertTrue(out_html.is_file())

            html_text = out_html.read_text(encoding="utf-8")
            self.assertIn("Câu thoại số 1", html_text)
            self.assertIn("Clip Trái (Left)", html_text)
            self.assertIn("Clip Phải (Right)", html_text)

            km = sheet1["key_map"]
            # Tạo 15/20 phiếu chọn A5 -> PASS
            votes_pass: dict[str, str] = {}
            for idx, (pid, mapping) in enumerate(km.items(), 1):
                a5_side = "left" if mapping["left"] == "A5" else "right"
                a2_side = "right" if a5_side == "left" else "left"
                votes_pass[pid] = a5_side if idx <= 15 else a2_side

            sc_pass = score_a5_blind_review(votes_pass, km, target_passes=15)
            self.assertTrue(sc_pass["passed"])
            self.assertEqual(sc_pass["a5_wins"], 15)
            self.assertEqual(sc_pass["a2_wins"], 5)
            self.assertEqual(sc_pass["ties"], 0)
            self.assertAlmostEqual(sc_pass["pass_rate"], 0.75)

            # 14/20 -> FAIL
            votes_fail = dict(votes_pass)
            first_pid = next(iter(km.keys()))
            votes_fail[first_pid] = "tie"
            sc_fail = score_a5_blind_review(votes_fail, km, target_passes=15)
            self.assertFalse(sc_fail["passed"])
            self.assertEqual(sc_fail["a5_wins"], 14)
            self.assertEqual(sc_fail["ties"], 1)


if __name__ == "__main__":
    unittest.main()
