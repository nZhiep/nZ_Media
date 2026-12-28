"""Generate Batch 4 assets for Khan Do (1:30 - 2:00):
- `bac_kiem_lam` (Forest Ranger) 2D Skeleton Rig sharing `../motions.json` + 5 visemes
- `ba` (Grandma) Pose Rig (`rest`, `inhale`, `wave1`, `wave2`) + golden spectacles + 5 visemes
- `07_ban_tra.png` (1920x1080 warm sunlit cottage tea-party room with apple pie & daisies)
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from PIL import Image, ImageDraw

from make_assets_part1 import (
    BGS,
    CHEEK,
    CREAM,
    GOLD,
    INK,
    RIGS,
    ROOT,
    S,
    SKIN,
    draw_flower,
    draw_pine,
    ell,
    make_face_parts,
    new_canvas,
    poly,
    rrect,
    save_ss,
)


def ensure_dirs_p4() -> None:
    for p in (RIGS / "bac_kiem_lam", RIGS / "ba", ROOT / "audio" / "part4"):
        p.mkdir(parents=True, exist_ok=True)


# ───────────────────────── 1. Forest Ranger (`bac_kiem_lam`) Skeleton Rig ─────────────────────────


def build_bac_kiem_lam() -> None:
    kl = RIGS / "bac_kiem_lam"
    Image.new("RGBA", (640, 890), (0, 0, 0, 0)).save(kl / "blank.png", "PNG")

    RANGER_GREEN = (58, 118, 76, 255)
    RANGER_DARK = (40, 86, 54, 255)
    KHAKI = (196, 162, 112, 255)
    LEATHER = (108, 64, 38, 255)
    HAIR = (78, 52, 38, 255)

    # Shadow (294x36, pivot [147, 18])
    img, d = new_canvas(294, 36)
    ell(d, 147, 18, 126, 14, (32, 46, 34, 92))
    save_ss(img, kl / "shadow.png", 294, 36)

    # Chest: Sturdy Ranger Uniform Jacket + Belt + Brass Buckle (244x234, pivot [122, 177])
    img, d = new_canvas(244, 234)
    rrect(d, 64, 134, 116, 74, 20, (74, 96, 78, 255), INK, 3.8)
    rrect(d, 58, 30, 128, 132, 28, RANGER_GREEN, INK, 4.2)
    # Shirt collar & tie
    poly(d, [(98, 32), (122, 74), (146, 32)], KHAKI, INK, 3.2)
    poly(d, [(117, 48), (127, 48), (125, 96), (119, 96)], (168, 54, 48, 255), INK, 2.4)
    # Ranger chest pockets & gold badge star
    rrect(d, 74, 72, 34, 32, 6, RANGER_DARK, INK, 2.8)
    rrect(d, 138, 72, 34, 32, 6, RANGER_DARK, INK, 2.8)
    ell(d, 155, 62, 9, 9, GOLD, INK, 2.4)
    # Leather belt
    rrect(d, 56, 126, 132, 20, 5, LEATHER, INK, 3.4)
    rrect(d, 110, 124, 26, 24, 4, GOLD, INK, 2.8)
    save_ss(img, kl / "kl-body.png", 244, 234)

    # Head: Wide-Brimmed Ranger Hat + Friendly Mustache (320x340, pivot [160, 300], face [168, 210])
    img, d = new_canvas(320, 340)
    # Back hair
    ell(d, 162, 194, 96, 88, HAIR, INK, 4.0)
    # Ears
    ell(d, 72, 208, 16, 20, SKIN, INK, 3.4)
    ell(d, 256, 208, 16, 20, SKIN, INK, 3.4)
    # Face skin
    ell(d, 166, 204, 92, 86, SKIN, INK, 4.2)
    ell(d, 110, 232, 15, 9, CHEEK)
    ell(d, 224, 232, 15, 9, CHEEK)
    # Nose & hearty brown mustache (positioned above mouth viseme area y=224..255)
    d.arc([S(162), S(200), S(173), S(212)], 250, 110, fill=INK, width=round(S(3.2)))
    poly(
        d,
        [(136, 223), (154, 216), (168, 220), (182, 216), (200, 223), (186, 229), (168, 225), (150, 229)],
        HAIR,
        INK,
        2.8,
    )
    # Ranger Hat Crown + Wide Brim + Gold Leaf Emblem
    poly(d, [(92, 134), (114, 62), (164, 72), (214, 62), (236, 134)], KHAKI, INK, 4.2)
    rrect(d, 92, 116, 144, 18, 5, LEATHER, INK, 3.2)
    ell(d, 168, 124, 10, 10, GOLD, INK, 2.5)
    ell(d, 164, 136, 134, 22, (182, 148, 98, 255), INK, 4.2)
    save_ss(img, kl / "kl-head.png", 320, 340)

    # Upper arm (86x112, pivot [43, 35])
    img, d = new_canvas(86, 112)
    rrect(d, 21, 16, 44, 76, 18, RANGER_GREEN, INK, 3.6)
    rrect(d, 23, 76, 40, 16, 6, RANGER_DARK, INK, 2.8)
    save_ss(img, kl / "kl-upper.png", 86, 112)

    # Right forearm + hand (84x98, pivot [42, 32])
    img, d = new_canvas(84, 98)
    rrect(d, 26, 16, 32, 52, 14, SKIN, INK, 3.4)
    ell(d, 42, 70, 17, 16, SKIN, INK, 3.4)
    save_ss(img, kl / "kl-hand.png", 84, 98)

    # Left forearm + hand holding wooden ranger patrol staff (130x190, pivot [65, 62])
    img, d = new_canvas(130, 190)
    # Sturdy wooden staff
    rrect(d, 58, 6, 15, 178, 7, (134, 82, 46, 255), INK, 3.4)
    # Forearm & gripping hand
    rrect(d, 49, 46, 32, 52, 14, SKIN, INK, 3.4)
    ell(d, 65, 100, 17, 16, SKIN, INK, 3.4)
    save_ss(img, kl / "kl-hand-staff.png", 130, 190)

    # Thigh & Shin (sturdy forest trousers)
    img, d = new_canvas(88, 106)
    rrect(d, 24, 18, 40, 72, 16, (74, 96, 78, 255), INK, 3.5)
    save_ss(img, kl / "kl-thigh.png", 88, 106)

    img, d = new_canvas(86, 102)
    rrect(d, 26, 18, 34, 68, 14, (74, 96, 78, 255), INK, 3.5)
    save_ss(img, kl / "kl-shin.png", 86, 102)

    for name, shade in (("kl-bootL.png", (88, 52, 34, 255)), ("kl-bootR.png", LEATHER)):
        img, d = new_canvas(96, 66)
        rrect(d, 18, 18, 62, 34, 13, shade, INK, 3.6)
        rrect(d, 16, 45, 66, 10, 4, (54, 34, 26, 255), INK, 3.0)
        save_ss(img, kl / name, 96, 66)

    make_face_parts(kl, eye_color=(72, 56, 44, 255))

    rig = {
        "version": 1,
        "size": [640, 890],
        "anchor": [320, 825],
        "poses": {"rest": {"image": "blank.png", "face": [328, 490]}},
        "actions": {"idle": {"poses": ["rest"]}},
        "eyes": {"offset": [-88, -32], "open": "eyes.png", "closed": "shut.png"},
        "mouth": {
            "offset": [-32, 27],
            "closed": "closed.png",
            "half": "half.png",
            "open": "open.png",
            "round": "round.png",
            "flat": "flat.png",
        },
        "expressions": {
            "happy": {"eyes": {"open": "happy.png"}},
            "surprised": {"eyes": {"open": "surprised.png"}},
        },
        "skeleton": {
            "library": "../motions.json",
            "face_bone": "head",
            "bones": [
                {"id": "shadow", "at": [320, 827], "pivot": [147, 18], "image": "shadow.png", "z": -5},
                {"id": "root", "parent": None, "at": [320, 700], "pivot": [0, 0], "image": None, "z": 0, "limits": [-180, 180]},
                {"id": "legL", "parent": "root", "at": [-36, 0], "pivot": [44, 37], "image": "kl-thigh.png", "z": 1, "limits": [-180, 180]},
                {"id": "kneeL", "parent": "legL", "at": [0, 56], "pivot": [43, 36], "image": "kl-shin.png", "z": 2, "limits": [-180, 180]},
                {"id": "footL", "parent": "kneeL", "at": [0, 56], "pivot": [40, 37], "image": "kl-bootL.png", "z": 3, "limits": [-180, 180]},
                {"id": "legR", "parent": "root", "at": [36, 0], "pivot": [44, 37], "image": "kl-thigh.png", "z": 4, "limits": [-180, 180]},
                {"id": "kneeR", "parent": "legR", "at": [0, 56], "pivot": [43, 36], "image": "kl-shin.png", "z": 5, "limits": [-180, 180]},
                {"id": "footR", "parent": "kneeR", "at": [0, 56], "pivot": [40, 37], "image": "kl-bootR.png", "z": 6, "limits": [-180, 180]},
                {"id": "chest", "parent": "root", "at": [0, 0], "pivot": [122, 177], "image": "kl-body.png", "z": 10, "limits": [-25, 25]},
                {"id": "armL", "parent": "chest", "at": [-68, -86], "pivot": [43, 35], "image": "kl-upper.png", "z": 14, "limits": [-180, 180]},
                {"id": "handL", "parent": "armL", "at": [0, 62], "pivot": [65, 62], "image": "kl-hand-staff.png", "z": 15, "limits": [-120, 120]},
                {"id": "head", "parent": "chest", "at": [0, -120], "pivot": [160, 300], "image": "kl-head.png", "z": 20, "limits": [-28, 28]},
                {"id": "armR", "parent": "chest", "at": [68, -86], "pivot": [43, 35], "image": "kl-upper.png", "z": 22, "limits": [-180, 180]},
                {"id": "handR", "parent": "armR", "at": [0, 62], "pivot": [42, 32], "image": "kl-hand.png", "z": 23, "limits": [-120, 120]},
            ],
        },
    }
    (kl / "rig.json").write_text(json.dumps(rig, indent=2), encoding="utf-8")


# ───────────────────────── 2. Grandma (`ba`) Pose Rig ─────────────────────────


def build_ba() -> None:
    ba = RIGS / "ba"
    w, h = 520, 880
    PLUM = (154, 102, 138, 255)
    PLUM_DARK = (118, 74, 104, 255)
    SHAWL = (248, 224, 198, 255)
    SILVER = (228, 230, 236, 255)

    poses_cfg = [
        ("rest", 0, 0.0),
        ("inhale", -4, 0.0),
        ("wave1", -2, -24.0),
        ("wave2", -2, 16.0),
    ]
    for pname, dy, wave_deg in poses_cfg:
        img, d = new_canvas(w, h)
        ell(d, 260, 835, 112, 15, (36, 52, 34, 82))
        ell(d, 225, 825, 25, 13, (96, 58, 42, 255), INK, 3.2)
        ell(d, 295, 825, 25, 13, (96, 58, 42, 255), INK, 3.2)

        # Warm plum skirt + white apron
        poly(d, [(188, 540 + dy), (332, 540 + dy), (370, 818), (150, 818)], PLUM_DARK, INK, 4.0)
        poly(d, [(206, 540 + dy), (314, 540 + dy), (334, 802), (186, 802)], CREAM, INK, 3.4)

        # Left arm resting gently
        poly(d, [(196, 418 + dy), (156, 496 + dy), (188, 552 + dy), (212, 538 + dy), (188, 488 + dy), (216, 434 + dy)], PLUM, INK, 3.6)
        ell(d, 198, 550 + dy, 16, 14, SKIN, INK, 3.2)

        # Torso + cozy knitted cream shawl around shoulders
        rrect(d, 194, 398 + dy, 132, 156, 34, PLUM, INK, 4.0)
        poly(d, [(186, 412 + dy), (260, 482 + dy), (334, 412 + dy), (314, 392 + dy), (206, 392 + dy)], SHAWL, INK, 3.6)
        ell(d, 260, 444 + dy, 10, 10, GOLD, INK, 2.6)

        if "wave" in pname:
            ang = math.radians(-58 + wave_deg)
            sx, sy = 322, 424 + dy
            ex, ey = sx + 52, sy - 40
            hx = ex + 58 * math.cos(ang)
            hy = ey + 58 * math.sin(ang)
            d.line([(S(sx), S(sy)), (S(ex), S(ey))], fill=INK, width=round(S(36)))
            d.line([(S(sx), S(sy)), (S(ex), S(ey))], fill=PLUM, width=round(S(28)))
            d.line([(S(ex), S(ey)), (S(hx), S(hy))], fill=INK, width=round(S(28)))
            d.line([(S(ex), S(ey)), (S(hx), S(hy))], fill=SKIN, width=round(S(20)))
            ell(d, hx, hy, 16, 15, SKIN, INK, 3.2)
        else:
            poly(d, [(324, 418 + dy), (362, 496 + dy), (330, 552 + dy), (306, 538 + dy), (330, 488 + dy), (304, 434 + dy)], PLUM, INK, 3.6)
            ell(d, 320, 550 + dy, 16, 14, SKIN, INK, 3.2)

        # Neck & Grandma's Head with silver hair bun
        rrect(d, 242, 360 + dy, 36, 46, 12, SKIN, INK, 3.2)
        ell(d, 206, 212 + dy, 38, 38, SILVER, INK, 3.8)
        ell(d, 260, 274 + dy, 96, 100, SILVER, INK, 4.0)
        ell(d, 266, 286 + dy, 84, 82, SKIN, INK, 4.0)
        ell(d, 212, 320 + dy, 16, 9, CHEEK)
        ell(d, 320, 320 + dy, 16, 9, CHEEK)
        d.arc([S(262), S(288 + dy), S(272), S(298 + dy)], 250, 110, fill=INK, width=round(S(3.0)))
        # Silver wavy hair bangs
        poly(
            d,
            [(182, 264 + dy), (204, 198 + dy), (268, 188 + dy), (332, 208 + dy), (348, 264 + dy), (312, 236 + dy), (264, 226 + dy), (214, 240 + dy)],
            SILVER,
            INK,
            3.8,
        )
        save_ss(img, ba / f"{pname}.png", w, h)

    make_face_parts(ba, eye_color=(96, 74, 58, 255))
    # Overlay Grandma's signature golden round spectacles onto her open/shut/happy eyes!
    for ef in ("eyes.png", "shut.png", "happy.png"):
        base_img = Image.open(ba / ef).convert("RGBA")
        spec_img, sd = new_canvas(176, 64)
        for cx in (46, 130):
            sd.ellipse([S(cx - 23), S(16), S(cx + 23), S(60)], outline=GOLD, width=round(S(3.8)))
            sd.ellipse([S(cx - 23), S(16), S(cx + 23), S(60)], outline=INK, width=round(S(1.3)))
        sd.arc([S(69), S(30), S(107), S(46)], 190, 350, fill=GOLD, width=round(S(3.6)))
        save_ss(spec_img, ba / "_spec_tmp.png", 176, 64)
        spec_1x = Image.open(ba / "_spec_tmp.png").convert("RGBA")
        Image.alpha_composite(base_img, spec_1x).save(ba / ef, "PNG")
    (ba / "_spec_tmp.png").unlink(missing_ok=True)

    rig = {
        "version": 1,
        "size": [w, h],
        "anchor": [260, 835],
        "poses": {
            "rest": {"image": "rest.png", "face": [266, 290]},
            "inhale": {"image": "inhale.png", "face": [266, 286]},
            "wave1": {"image": "wave1.png", "face": [266, 288]},
            "wave2": {"image": "wave2.png", "face": [266, 288]},
        },
        "actions": {
            "idle": {"poses": ["rest", "inhale"], "cycle_s": 2.3},
            "wave": {"poses": ["wave1", "wave2"], "cycle_s": 0.70},
        },
        "eyes": {"offset": [-88, -28], "open": "eyes.png", "closed": "shut.png"},
        "mouth": {
            "offset": [-32, 22],
            "closed": "closed.png",
            "half": "half.png",
            "open": "open.png",
            "round": "round.png",
            "flat": "flat.png",
        },
        "expressions": {
            "happy": {"eyes": {"open": "happy.png"}},
        },
    }
    (ba / "rig.json").write_text(json.dumps(rig, indent=2), encoding="utf-8")


# ───────────────────────── 3. Background 07: Warm Tea-Party Room ─────────────────────────


def build_bg_07_ban_tra() -> None:
    w, h = 1920, 1080
    img = Image.new("RGBA", (w, h), (252, 228, 186, 255))
    d = ImageDraw.Draw(img, "RGBA")

    # Sunny cream-timber cottage dining room planks
    for wy in range(0, 760, 68):
        shade = (248, 222, 180, 255) if (wy // 68) % 2 == 0 else (242, 214, 172, 255)
        d.rectangle([0, wy, w, wy + 68], fill=shade)
        d.line([(0, wy), (w, wy)], fill=(216, 182, 136, 255), width=3)

    d.rectangle([0, 565, w, 770], fill=(188, 136, 90, 255), outline=INK, width=4)
    d.rectangle([0, 770, w, h], fill=(172, 118, 74, 255), outline=INK, width=5)
    for fy in (825, 885, 955, 1030):
        d.line([(0, fy), (w, fy)], fill=(146, 96, 58, 255), width=3)

    # Large sunny double window in center-back pouring warm daylight into the room
    d.rounded_rectangle([670, 115, 1250, 445], radius=20, fill=(154, 224, 246, 255), outline=INK, width=5)
    d.ellipse([1115, 150, 1205, 240], fill=(255, 246, 162, 255))
    d.ellipse([675, 345, 1050, 465], fill=(122, 192, 112, 255))
    d.ellipse([920, 335, 1245, 465], fill=(106, 178, 98, 255))
    d.line([(960, 118), (960, 442)], fill=CREAM, width=9)
    d.line([(674, 280), (1246, 280)], fill=CREAM, width=9)
    # Cheerful yellow gingham curtains
    d.polygon([(640, 102), (730, 102), (705, 462), (625, 462)], fill=(252, 196, 96, 255), outline=INK, width=4)
    d.polygon([(1190, 102), (1280, 102), (1295, 462), (1215, 462)], fill=(252, 196, 96, 255), outline=INK, width=4)
    d.rounded_rectangle([620, 90, 1300, 112], radius=8, fill=(134, 82, 48, 255), outline=INK, width=4)

    # Wooden kitchen cupboard on left & garland bunting overhead
    d.rounded_rectangle([95, 225, 355, 770], radius=14, fill=(156, 100, 62, 255), outline=INK, width=5)
    d.rounded_rectangle([120, 255, 330, 495], radius=8, fill=(246, 232, 206, 255), outline=INK, width=3)
    for sy in (335, 415):
        d.line([(122, sy), (328, sy)], fill=(156, 100, 62, 255), width=6)
    # Festive triangular pennants celebrating Wolf chased away
    for idx, px in enumerate(range(430, 1490, 88)):
        py = 42 + int(24 * math.sin(idx * 0.45))
        col = [(242, 104, 104, 255), (252, 204, 78, 255), (114, 196, 152, 255)][idx % 3]
        d.polygon([(px, py), (px + 68, py), (px + 34, py + 44)], fill=col, outline=INK, width=3)

    # Large warm woven carpet across center floor
    d.ellipse([210, 835, 1710, 980], fill=(216, 114, 98, 255), outline=INK, width=4)
    d.ellipse([280, 855, 1640, 960], fill=(252, 224, 166, 255), outline=(176, 86, 74, 255), width=3)

    # Cozy Tea Table placed cleanly between Khăn Đỏ (x=630) and Bà Ngoại (x=1400) -> x: 855..1195!
    # Table legs
    d.rounded_rectangle([905, 725, 932, 898], radius=6, fill=(132, 80, 46, 255), outline=INK, width=4)
    d.rounded_rectangle([1118, 725, 1145, 898], radius=6, fill=(132, 80, 46, 255), outline=INK, width=4)
    # Tabletop + lace cloth
    d.ellipse([835, 675, 1215, 755], fill=(154, 96, 56, 255), outline=INK, width=5)
    d.ellipse([865, 684, 1185, 742], fill=CREAM, outline=(218, 186, 148, 255), width=3)
    # Vase with the yellow daisies Khăn Đỏ picked!
    d.rounded_rectangle([905, 632, 945, 702], radius=10, fill=(116, 182, 206, 255), outline=INK, width=3)
    for fx, fy in [(912, 610), (928, 598), (942, 612)]:
        draw_flower(d, fx, fy, 11, (255, 212, 58, 255))
    # Golden Apple Pie on plate!
    d.ellipse([975, 696, 1075, 726], fill=(255, 255, 255, 255), outline=INK, width=3)
    d.pieslice([985, 674, 1065, 720], 180, 360, fill=(238, 174, 68, 255), outline=INK, width=3)
    # Porcelain Teapot + gentle steam wisps
    d.ellipse([1095, 656, 1158, 712], fill=(244, 134, 134, 255), outline=INK, width=3)
    d.ellipse([1116, 646, 1136, 660], fill=GOLD, outline=INK, width=2)
    for sx in (1025, 1126):
        d.arc([sx - 8, 612, sx + 12, 644], 120, 300, fill=(255, 255, 255, 165), width=3)

    img.save(BGS / "07_ban_tra.png", "PNG")


if __name__ == "__main__":
    ensure_dirs_p4()
    build_bac_kiem_lam()
    build_ba()
    build_bg_07_ban_tra()
    print("OK: Generated bac_kiem_lam skeleton rig, ba pose rig, and 07_ban_tra.png.")
