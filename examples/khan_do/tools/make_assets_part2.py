"""Generate Batch 2 assets for Khan Do (0:30 - 1:00):
- Extend motions.json with `point` gesture
- Build `soi` (Wolf) 2D skeleton rig sharing `motions.json` + 5 Vietnamese visemes
- Build `03_nga_re_rung.png` and `04_doi_hoa.png` (1920x1080)
- Build playful sneaky fairy-tale BGM `bgm_hoi_hop.wav`
"""
from __future__ import annotations

import json
import math
import wave
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from make_assets_part1 import (
    ASSETS,
    BGM_DIR,
    BGS,
    CREAM,
    GOLD,
    INK,
    RIGS,
    ROOT,
    S,
    SS,
    draw_cloud,
    draw_flower,
    draw_pine,
    ell,
    new_canvas,
    poly,
    rrect,
    save_ss,
    sky_gradient,
)


def ensure_dirs_p2() -> None:
    for p in (RIGS / "soi", ROOT / "audio" / "part2"):
        p.mkdir(parents=True, exist_ok=True)


# ───────────────────────── 1. Extend motions.json with `point` ─────────────────────────


def update_motions_p2() -> None:
    mpath = RIGS / "motions.json"
    lib = json.loads(mpath.read_text(encoding="utf-8"))

    dur = 1.8
    steps = 36
    ts = [round(i * dur / steps, 6) for i in range(steps + 1)]

    def smooth_env(t: float) -> float:
        # Rise 0..0.4s, hold 0.4..1.35s, return 1.35..1.8s
        if t < 0.4:
            u = t / 0.4
            return u * u * (3 - 2 * u)
        if t <= 1.35:
            return 1.0
        u = (1.8 - t) / 0.45
        u = max(0.0, min(1.0, u))
        return u * u * (3 - 2 * u)

    lib["actions"]["point"] = {
        "duration": dur,
        "repeat": False,
        "tracks": {
            "root": [[0.0, 0.0, 0.0, 0.0]],
            "chest": [[t, round(4.0 * smooth_env(t), 4), 0.0, round(-2.0 * smooth_env(t), 4)] for t in ts],
            "head": [[t, round(3.5 * smooth_env(t), 4), 0.0, 0.0] for t in ts],
            "armL": [[0.0, 14.0, 0.0, 0.0]],
            "handL": [[0.0, -6.0, 0.0, 0.0]],
            "armR": [[t, round(-17.0 - 68.0 * smooth_env(t), 4), 0.0, 0.0] for t in ts],
            "handR": [[t, round(5.0 - 18.0 * smooth_env(t), 4), 0.0, 0.0] for t in ts],
            "legL": [[0.0, -4.0, 0.0, 0.0]],
            "kneeL": [[0.0, 8.0, 0.0, 0.0]],
            "footL": [[0.0, -4.0, 0.0, 0.0]],
            "legR": [[0.0, 3.0, 0.0, 0.0]],
            "kneeR": [[0.0, 5.0, 0.0, 0.0]],
            "footR": [[0.0, -8.0, 0.0, 0.0]],
        },
        "contacts": [],
    }
    mpath.write_text(json.dumps(lib, indent=2), encoding="utf-8")


# ───────────────────────── 2. Wolf (`soi`) Skeleton Rig ─────────────────────────

FUR = (102, 108, 124, 255)
FUR_DARK = (70, 76, 90, 255)
FUR_LIGHT = (216, 220, 228, 255)
VEST = (116, 74, 48, 255)
VEST_DARK = (84, 52, 34, 255)
PANTS = (64, 82, 98, 255)


def make_wolf_face_parts(out_dir: Path) -> None:
    eye_w, eye_h = 176, 64
    AMBER = (232, 168, 38, 255)
    for mode in ("open", "shut", "happy", "scared"):
        img, d = new_canvas(eye_w, eye_h)
        for side, cx in ((-1, 48), (1, 130)):
            # Sly angled wolf eyebrows
            if mode == "happy":
                # Sly smug brow
                pts = [(cx - 20, 12 - 3 * side), (cx + 20, 8 + 3 * side)]
                d.line([(S(pts[0][0]), S(pts[0][1])), (S(pts[1][0]), S(pts[1][1]))], fill=INK, width=round(S(4.6)))
            elif mode == "scared":
                pts = [(cx - 18 * side, 5), (cx + 18 * side, 16)]
                d.line([(S(pts[0][0]), S(pts[0][1])), (S(pts[1][0]), S(pts[1][1]))], fill=INK, width=round(S(4.4)))
            else:
                pts = [(cx - 19 * side, 13), (cx + 19 * side, 7)]
                d.line([(S(pts[0][0]), S(pts[0][1])), (S(pts[1][0]), S(pts[1][1]))], fill=INK, width=round(S(4.4)))

            if mode in ("open", "scared"):
                ry = 16 if mode == "open" else 20
                ell(d, cx, 38, 17, ry, (255, 252, 235, 255), INK, 3.5)
                ir = 10.5 if mode == "open" else 8.0
                ell(d, cx + 2, 38, ir, ir + 1, AMBER)
                ell(d, cx + 2, 38, ir * 0.48, ir * 0.62, (24, 20, 24, 255))
                ell(d, cx - 2, 33, 3.6, 3.6, (255, 255, 255, 255))
            elif mode == "shut":
                d.arc([S(cx - 17), S(29), S(cx + 17), S(47)], 15, 165, fill=INK, width=round(S(4.2)))
            elif mode == "happy":
                # Sly squinting grin eyes
                d.arc([S(cx - 17), S(26), S(cx + 17), S(50)], 195, 345, fill=INK, width=round(S(4.6)))

        fname = {
            "open": "eyes.png",
            "shut": "shut.png",
            "happy": "happy.png",
            "scared": "scared.png",
        }[mode]
        save_ss(img, out_dir / fname, eye_w, eye_h)

    # 5 Wolf mouth visemes (with cute storybook fang detail)
    mw, mh = 76, 50
    for shape in ("closed", "half", "open", "round", "flat"):
        img, d = new_canvas(mw, mh)
        cx, cy = 38, 20
        if shape == "closed":
            d.arc([S(cx - 18), S(cy - 8), S(cx + 18), S(cy + 10)], 10, 170, fill=INK, width=round(S(3.8)))
            # Tiny cute tooth peeking
            poly(d, [(cx + 8, cy + 8), (cx + 14, cy + 8), (cx + 11, cy + 16)], (255, 255, 255, 255), INK, 2.2)
        elif shape == "half":
            ell(d, cx, cy + 4, 15, 8.5, (132, 38, 48, 255), INK, 3.2)
            poly(d, [(cx - 10, cy - 2), (cx - 4, cy - 2), (cx - 7, cy + 5)], (255, 255, 255, 255))
            poly(d, [(cx + 4, cy - 2), (cx + 10, cy - 2), (cx + 7, cy + 5)], (255, 255, 255, 255))
        elif shape == "open":
            ell(d, cx, cy + 6, 18, 14, (124, 30, 42, 255), INK, 3.4)
            ell(d, cx, cy + 13, 12, 6, (232, 112, 122, 255))
            poly(d, [(cx - 12, cy - 5), (cx - 5, cy - 5), (cx - 8.5, cy + 4)], (255, 255, 255, 255))
            poly(d, [(cx + 5, cy - 5), (cx + 12, cy - 5), (cx + 8.5, cy + 4)], (255, 255, 255, 255))
        elif shape == "round":
            ell(d, cx, cy + 5, 11, 12.5, (124, 30, 42, 255), INK, 3.4)
            ell(d, cx, cy + 10, 6.5, 4.5, (232, 112, 122, 255))
        elif shape == "flat":
            rrect(d, cx - 19, cy - 2, 38, 13, 6, (136, 36, 48, 255), INK, 3.2)
            poly(d, [(cx - 13, cy), (cx + 13, cy), (cx + 11, cy + 5), (cx - 11, cy + 5)], (255, 255, 255, 255))
        save_ss(img, out_dir / f"{shape}.png", mw, mh)


def build_soi() -> None:
    soi = RIGS / "soi"
    Image.new("RGBA", (640, 890), (0, 0, 0, 0)).save(soi / "blank.png", "PNG")

    # Shadow (294x36, pivot [147, 18])
    img, d = new_canvas(294, 36)
    ell(d, 147, 18, 124, 14, (32, 46, 34, 92))
    save_ss(img, soi / "shadow.png", 294, 36)

    # Torso + Bushy Tail on left-back + Forest Vest (260x230, pivot [137, 177])
    img, d = new_canvas(260, 230)
    # Bushy wolf tail curving behind back (left side in default right-facing rig)
    poly(
        d,
        [(82, 152), (34, 124), (10, 86), (26, 62), (62, 74), (96, 122)],
        FUR_DARK,
        INK,
        3.8,
    )
    poly(d, [(26, 62), (10, 86), (28, 96), (44, 72)], FUR_LIGHT, INK, 2.8)
    # Pants hip base
    rrect(d, 86, 132, 104, 74, 22, PANTS, INK, 3.8)
    # Grey fur torso + cream chest tuft
    rrect(d, 82, 34, 112, 124, 30, FUR, INK, 4.0)
    ell(d, 142, 86, 34, 46, FUR_LIGHT)
    # Rustic brown vest open in front
    poly(d, [(84, 38), (122, 42), (118, 144), (80, 138)], VEST, INK, 3.6)
    poly(d, [(192, 38), (158, 42), (162, 144), (196, 138)], VEST_DARK, INK, 3.6)
    ell(d, 114, 92, 4.5, 4.5, GOLD, INK, 2.0)
    ell(d, 114, 116, 4.5, 4.5, GOLD, INK, 2.0)
    save_ss(img, soi / "soi-body.png", 260, 230)

    # Wolf Head (320x340, pivot [160, 300], face center local [168, 210])
    img, d = new_canvas(320, 340)
    # Pointed Wolf Ears
    for ex, tip_x in ((96, 74), (226, 248)):
        poly(d, [(ex - 30, 142), (tip_x, 38), (ex + 30, 136)], FUR_DARK, INK, 4.2)
        poly(d, [(ex - 16, 134), (tip_x + (4 if tip_x < 160 else -4), 62), (ex + 16, 130)], (218, 168, 162, 255))
    # Fluffy cheek ruffs
    poly(d, [(68, 206), (38, 222), (62, 244), (46, 262), (88, 266)], FUR, INK, 3.6)
    poly(d, [(256, 206), (286, 222), (264, 244), (278, 262), (238, 266)], FUR, INK, 3.6)
    # Main wolf cranium
    ell(d, 164, 198, 102, 92, FUR, INK, 4.2)
    # Forehead tuft
    poly(d, [(142, 108), (158, 82), (172, 106), (186, 88), (192, 114)], FUR_DARK, INK, 3.2)
    # Lighter silver-cream muzzle/cheeks lower half
    ell(d, 168, 234, 82, 52, FUR_LIGHT, INK, 3.2)
    # Dark wolf nose tip (slightly right of center for 3/4 right orientation)
    ell(d, 174, 212, 14, 9.5, (38, 32, 36, 255), INK, 2.5)
    ell(d, 170, 209, 4.5, 2.8, (255, 255, 255, 210))
    save_ss(img, soi / "soi-head.png", 320, 340)

    # Upper arm (84x110, pivot [42, 35])
    img, d = new_canvas(84, 110)
    rrect(d, 22, 16, 40, 40, 16, VEST, INK, 3.5)
    rrect(d, 24, 42, 36, 52, 16, FUR, INK, 3.5)
    save_ss(img, soi / "soi-upper.png", 84, 110)

    # Forearm + wolf paw (84x98, pivot [42, 32])
    img, d = new_canvas(84, 98)
    rrect(d, 26, 16, 32, 54, 14, FUR, INK, 3.4)
    ell(d, 42, 72, 17, 15, FUR_LIGHT, INK, 3.4)
    for cx in (35, 42, 49):
        d.line([(S(cx), S(82)), (S(cx), S(88))], fill=INK, width=round(S(2.5)))
    save_ss(img, soi / "soi-paw.png", 84, 98)

    # Thigh (86x104, pivot [43, 37]) — trousers
    img, d = new_canvas(86, 104)
    rrect(d, 24, 18, 38, 70, 16, PANTS, INK, 3.5)
    save_ss(img, soi / "soi-thigh.png", 86, 104)

    # Shin (86x100, pivot [43, 36]) — grey fur lower leg
    img, d = new_canvas(86, 100)
    rrect(d, 27, 18, 32, 66, 14, FUR, INK, 3.4)
    save_ss(img, soi / "soi-shin.png", 86, 100)

    # Wolf feet L & R (96x64, pivot [40, 37])
    for name, col in (("soi-footL.png", FUR_DARK), ("soi-footR.png", FUR)):
        img, d = new_canvas(96, 64)
        rrect(d, 18, 22, 62, 30, 14, col, INK, 3.6)
        ell(d, 68, 39, 14, 12, FUR_LIGHT, INK, 3.0)
        save_ss(img, soi / name, 96, 64)

    make_wolf_face_parts(soi)

    rig = {
        "version": 1,
        "size": [640, 890],
        "anchor": [320, 825],
        "poses": {"rest": {"image": "blank.png", "face": [328, 490]}},
        "actions": {"idle": {"poses": ["rest"]}},
        "eyes": {"offset": [-88, -32], "open": "eyes.png", "closed": "shut.png"},
        "mouth": {
            "offset": [-38, 24],
            "closed": "closed.png",
            "half": "half.png",
            "open": "open.png",
            "round": "round.png",
            "flat": "flat.png",
        },
        "expressions": {
            "happy": {"eyes": {"open": "happy.png"}},
            "scared": {"eyes": {"open": "scared.png"}},
        },
        "skeleton": {
            "library": "../motions.json",
            "face_bone": "head",
            "bones": [
                {"id": "shadow", "at": [320, 827], "pivot": [147, 18], "image": "shadow.png", "z": -5},
                {"id": "root", "parent": None, "at": [320, 700], "pivot": [0, 0], "image": None, "z": 0, "limits": [-180, 180]},
                {"id": "legL", "parent": "root", "at": [-36, 0], "pivot": [43, 37], "image": "soi-thigh.png", "z": 1, "limits": [-180, 180]},
                {"id": "kneeL", "parent": "legL", "at": [0, 56], "pivot": [43, 36], "image": "soi-shin.png", "z": 2, "limits": [-180, 180]},
                {"id": "footL", "parent": "kneeL", "at": [0, 56], "pivot": [40, 37], "image": "soi-footL.png", "z": 3, "limits": [-180, 180]},
                {"id": "legR", "parent": "root", "at": [36, 0], "pivot": [43, 37], "image": "soi-thigh.png", "z": 4, "limits": [-180, 180]},
                {"id": "kneeR", "parent": "legR", "at": [0, 56], "pivot": [43, 36], "image": "soi-shin.png", "z": 5, "limits": [-180, 180]},
                {"id": "footR", "parent": "kneeR", "at": [0, 56], "pivot": [40, 37], "image": "soi-footR.png", "z": 6, "limits": [-180, 180]},
                {"id": "armL", "parent": "chest", "at": [-68, -86], "pivot": [42, 35], "image": "soi-upper.png", "z": 8, "limits": [-180, 180]},
                {"id": "handL", "parent": "armL", "at": [0, 62], "pivot": [42, 32], "image": "soi-paw.png", "z": 9, "limits": [-120, 120]},
                {"id": "chest", "parent": "root", "at": [0, 0], "pivot": [137, 177], "image": "soi-body.png", "z": 10, "limits": [-25, 25]},
                {"id": "head", "parent": "chest", "at": [0, -120], "pivot": [160, 300], "image": "soi-head.png", "z": 20, "limits": [-28, 28]},
                {"id": "armR", "parent": "chest", "at": [68, -86], "pivot": [42, 35], "image": "soi-upper.png", "z": 22, "limits": [-180, 180]},
                {"id": "handR", "parent": "armR", "at": [0, 62], "pivot": [42, 32], "image": "soi-paw.png", "z": 23, "limits": [-120, 120]},
            ],
        },
    }
    (soi / "rig.json").write_text(json.dumps(rig, indent=2), encoding="utf-8")


# ───────────────────────── 3. Backgrounds 03 & 04 ─────────────────────────


def build_bg_03_nga_re_rung() -> None:
    w, h = 1920, 1080
    img = sky_gradient(w, h, (84, 152, 148), (198, 224, 168))
    d = ImageDraw.Draw(img, "RGBA")

    # Dense distant pines
    for px in range(60, 1920, 155):
        draw_pine(d, px, 675, 1.15, (52, 104, 78, 220), (66, 122, 88, 220))

    # Sunlit opening toward left-center hinting the flower meadow side-trail
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow, "RGBA")
    gd.polygon([(780, 0), (1120, 0), (1290, 780), (680, 780)], fill=(255, 244, 172, 66))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=18))
    img = Image.alpha_composite(img, glow)
    d = ImageDraw.Draw(img, "RGBA")

    # Deep forest hills
    d.ellipse([-240, 540, 1280, 920], fill=(74, 138, 76, 255))
    d.ellipse([660, 530, 2180, 930], fill=(58, 118, 68, 255))

    # Side trail branching up toward sunlit flower hill (x ~ 940..1180)
    d.polygon([(870, 825), (1040, 620), (1165, 620), (1110, 825)], fill=(226, 190, 134, 255))
    for fx, fy in [(1010, 645), (1140, 655), (960, 705), (1150, 720)]:
        draw_flower(d, fx, fy, 10, (255, 214, 68, 255))

    # Rustic wooden signpost at the fork (x=930)
    d.rounded_rectangle([916, 565, 942, 795], radius=6, fill=(132, 82, 48, 255), outline=INK, width=4)
    d.polygon([(936, 590), (1085, 590), (1112, 616), (1085, 642), (936, 642)], fill=(214, 166, 106, 255), outline=INK, width=4)
    d.polygon([(922, 652), (795, 652), (770, 676), (795, 700), (922, 700)], fill=(228, 182, 118, 255), outline=INK, width=4)

    # Big ancient oak trunks framing left & right (Wolf steps out from behind right trunk x=1640)
    for tx, tw, tc, lc in [
        (150, 52, (98, 62, 42, 255), (54, 118, 66, 255)),
        (520, 38, (108, 68, 46, 255), (64, 132, 72, 255)),
        (1640, 64, (82, 50, 36, 255), (42, 96, 58, 255)),
    ]:
        d.polygon([(tx - tw * 1.35, 760), (tx - tw, 90), (tx + tw, 90), (tx + tw * 1.35, 760)], fill=tc, outline=INK, width=4)
        for dx, dy, rx, ry in [(-110, 100, 150, 105), (110, 110, 150, 105), (0, 55, 185, 120)]:
            d.ellipse([tx + dx - rx, dy - ry, tx + dx + rx, dy + ry], fill=lc, outline=INK, width=4)

    # Ground & main forest trail (y ~ 825..992, anchor y ~ 924)
    d.rectangle([0, 750, 1920, 1080], fill=(72, 138, 66, 255))
    d.polygon([(0, 825), (1920, 820), (1920, 992), (0, 990)], fill=(224, 186, 130, 255))
    d.line([(0, 825), (1920, 820)], fill=(182, 144, 92, 255), width=5)
    d.line([(0, 990), (1920, 992)], fill=(168, 130, 82, 255), width=6)

    # Mossy boulders & foreground shrubs
    d.ellipse([1420, 735, 1565, 815], fill=(124, 132, 126, 255), outline=INK, width=4)
    d.pieslice([1430, 735, 1555, 795], 180, 360, fill=(76, 142, 74, 255))
    for bx, by, rx, ry, col in [(90, 1048, 160, 76, (48, 112, 56, 255)), (1820, 1045, 180, 84, (34, 86, 50, 255))]:
        d.ellipse([bx - rx, by - ry, bx + rx, by + ry], fill=col, outline=INK, width=4)

    img.save(BGS / "03_nga_re_rung.png", "PNG")


def build_bg_04_doi_hoa() -> None:
    w, h = 1920, 1080
    img = sky_gradient(w, h, (124, 206, 244), (252, 246, 198))
    d = ImageDraw.Draw(img, "RGBA")

    # Bright cheerful sky + clouds
    d.ellipse([180, 55, 370, 245], fill=(255, 244, 154, 245))
    draw_cloud(d, 680, 140, 1.1)
    draw_cloud(d, 1320, 165, 1.0)

    # Distant hill ridge where Wolf takes the shortcut (upper path at y ~ 645!)
    d.polygon([(0, 585), (560, 520), (1340, 545), (1920, 505), (1920, 760), (0, 760)], fill=(126, 190, 116, 255))
    # Tiny distant silhouette of Grandma's cottage under a big oak on far right ridge (x=1770, y=495)
    d.ellipse([1730, 355, 1895, 485], fill=(78, 144, 86, 255), outline=INK, width=3)
    d.rectangle([1795, 450, 1815, 510], fill=(116, 76, 50, 255))
    d.rounded_rectangle([1715, 462, 1785, 512], radius=4, fill=(246, 228, 196, 255), outline=INK, width=3)
    d.polygon([(1705, 466), (1750, 434), (1795, 466)], fill=(196, 76, 64, 255), outline=INK, width=3)

    # Upper shortcut dirt ribbon along the distant hill (y ~ 628..665, Wolf foot anchor y = 652!)
    d.polygon([(0, 636), (640, 618), (1360, 634), (1920, 595), (1920, 658), (1360, 676), (640, 662), (0, 676)], fill=(228, 192, 136, 255))

    # Midground rolling flower hill separating upper ridge from foreground meadow (soft green rim)
    d.ellipse([-160, 690, 1320, 1040], fill=(112, 186, 86, 255), outline=(86, 154, 66, 255), width=3)
    d.ellipse([680, 685, 2120, 1050], fill=(102, 176, 80, 255), outline=(82, 148, 62, 255), width=3)

    # Foreground meadow trail (y ~ 845..995, Khăn Đỏ foot anchor y = 930)
    d.rectangle([0, 780, 1920, 1080], fill=(114, 186, 84, 255))
    d.polygon([(0, 855), (1920, 850), (1920, 995), (0, 992)], fill=(242, 208, 152, 255))

    # Rich field of golden daisies & wildflowers across the meadow!
    rng = np.random.default_rng(2026)
    palette = [
        (255, 212, 58, 255),
        (255, 226, 92, 255),
        (255, 248, 236, 255),
        (255, 136, 154, 255),
    ]
    for _ in range(52):
        fx = float(rng.uniform(55, 1865))
        fy = float(rng.choice([rng.uniform(735, 840), rng.uniform(998, 1055)]))
        col = palette[int(rng.integers(0, len(palette)))]
        draw_flower(d, fx, fy, float(rng.uniform(10.0, 14.5)), col)

    img.save(BGS / "04_doi_hoa.png", "PNG")


# ───────────────────────── 4. Playful Sneaky BGM ─────────────────────────


def build_bgm_p2() -> None:
    """16-second loopable 48kHz stereo pizzicato / woodwind sneaky cartoon motif."""
    sr = 48000
    beat = 0.5  # 120 BPM -> 32 steps = 16.0s
    # Playful A-minor tiptoe pizzicato melody
    notes = [
        440.00, 0.0, 523.25, 0.0,     # A4 . C5 .
        493.88, 0.0, 440.00, 0.0,     # B4 . A4 .
        587.33, 523.25, 493.88, 440.00, # D5 C5 B4 A4
        392.00, 0.0, 329.63, 0.0,     # G4 . E4 .
        440.00, 0.0, 523.25, 587.33,  # A4 . C5 D5
        659.25, 0.0, 587.33, 0.0,     # E5 . D5 .
        523.25, 493.88, 440.00, 392.00, # C5 B4 A4 G4
        440.00, 0.0, 0.0, 0.0,        # A4 . . .
    ]
    walking_bass = [
        110.00, 130.81, 146.83, 130.81,
        110.00, 123.47, 130.81, 98.00,
        110.00, 130.81, 164.81, 146.83,
        130.81, 123.47, 110.00, 82.41,
    ]
    total = int(len(notes) * beat * sr)
    left = np.zeros(total, dtype=np.float64)
    right = np.zeros(total, dtype=np.float64)

    for idx, freq in enumerate(notes):
        if freq <= 0:
            continue
        s0 = int(idx * beat * sr)
        dur = min(int(0.75 * beat * sr), total - s0)
        t = np.arange(dur, dtype=np.float64) / sr
        # Short plucky pizzicato envelope
        env = np.minimum(1.0, t / 0.008) * np.exp(-8.5 * t)
        sig = 0.68 * np.sin(2 * math.pi * freq * t) + 0.28 * np.sin(2 * math.pi * 2 * freq * t) * np.exp(-12.0 * t)
        left[s0 : s0 + dur] += sig * env * 0.15
        right[s0 : s0 + dur] += sig * env * 0.14

    for b_idx, bf in enumerate(walking_bass):
        s0 = int(b_idx * 2 * beat * sr)
        dur = min(int(1.6 * beat * sr), total - s0)
        t = np.arange(dur, dtype=np.float64) / sr
        env = np.minimum(1.0, t / 0.015) * np.exp(-4.5 * t)
        sig = 0.55 * np.sin(2 * math.pi * bf * t) + 0.35 * np.sin(2 * math.pi * 2 * bf * t)
        left[s0 : s0 + dur] += sig * env * 0.11
        right[s0 : s0 + dur] += sig * env * 0.11

    stereo = np.stack([left, right], axis=1)
    pcm = np.clip(np.rint(stereo * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(BGM_DIR / "bgm_hoi_hop.wav"), "wb") as wf:
        wf.setparams((2, 2, sr, total, "NONE", "not compressed"))
        wf.writeframes(pcm.tobytes())


if __name__ == "__main__":
    ensure_dirs_p2()
    update_motions_p2()
    build_soi()
    build_bg_03_nga_re_rung()
    build_bg_04_doi_hoa()
    build_bgm_p2()
    print("OK: Generated Wolf skeleton rig (soi), point motion, backgrounds (03, 04), and BGM p2.")
