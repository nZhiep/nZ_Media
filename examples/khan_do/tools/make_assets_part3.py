"""Generate Batch 3 assets for Khan Do (1:00 - 1:30):
- `soi_gia_ba` Pose Rig (Wolf in Grandma's frilly nightcap & round spectacles under patchwork quilt,
  with `rest`, `inhale`, and `lunge` poses + `fierce` expression + 5 visemes)
- `05_ngoai_nha_ba.png` (Grandma's timber cottage under giant oak tree, door ajar)
- `06_phong_ba.png` (Grandma's cozy bedroom with wooden bed on right, reusable in Batch 4)
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

from make_assets_part1 import (
    BGS,
    CREAM,
    GOLD,
    INK,
    RIGS,
    ROOT,
    S,
    draw_flower,
    draw_pine,
    ell,
    new_canvas,
    poly,
    rrect,
    save_ss,
    sky_gradient,
)
from make_assets_part2 import FUR, FUR_DARK, FUR_LIGHT


def ensure_dirs_p3() -> None:
    for p in (RIGS / "soi_gia_ba", ROOT / "audio" / "part3"):
        p.mkdir(parents=True, exist_ok=True)


# ───────────────────────── 1. Wolf Disguised as Grandma (`soi_gia_ba`) ─────────────────────────


def build_soi_gia_ba() -> None:
    sg = RIGS / "soi_gia_ba"
    w, h = 640, 560
    CAP_PINK = (252, 214, 224, 255)
    CAP_TRIM = (255, 246, 248, 255)
    QUILT_A = (232, 116, 108, 255)
    QUILT_B = (248, 214, 132, 255)
    QUILT_C = (126, 184, 154, 255)

    # Note: Default unflipped orientation in NZM is `facing: "right"`.
    # We draw `soi_gia_ba` in default right-facing orientation (pillow on left, quilt extending right,
    # looking right); then in `part3.json` we set `"facing": "left"` so he lies on the right-hand bed
    # facing LEFT toward Khăn Đỏ!
    poses = [
        ("rest", 0, 0, False),
        ("inhale", 0, -5, False),
        ("lunge", 26, -24, True),
    ]
    for pname, dx, dy, is_lunge in poses:
        img, d = new_canvas(w, h)

        # Fluffy white pillow behind Wolf's head (left side in default right-facing coords)
        rrect(d, 56, 195, 210, 145, 42, (255, 252, 245, 255), INK, 4.0)

        # Wolf upper back / nightgown shawl
        rrect(d, 155 + dx * 0.5, 238 + dy, 180, 150, 38, CAP_PINK, INK, 4.0)

        # Pointed Wolf Ears STILL poking hilariously out through Grandma's frilly nightcap!
        hx, hy = 240 + dx, 182 + dy
        for ex, tip_x in ((hx - 58, hx - 82), (hx + 56, hx + 82)):
            poly(d, [(ex - 26, hy - 48), (tip_x, hy - 148), (ex + 26, hy - 52)], FUR_DARK, INK, 4.2)
            poly(d, [(ex - 13, hy - 54), (tip_x + (4 if tip_x < hx else -4), hy - 124), (ex + 13, hy - 58)], (218, 168, 162, 255))

        # Grandma's puffy pink nightcap dome sitting between/around the wolf ears
        ell(d, hx - 8, hy - 42, 112, 76, CAP_PINK, INK, 4.2)
        # Frilly white lace brim around forehead
        for k in range(-4, 5):
            ell(d, hx + k * 21, hy - 12 + abs(k) * 1.5, 16, 12, CAP_TRIM, INK, 2.8)

        # Wolf furry cheeks & head
        poly(d, [(hx - 94, hy + 8), (hx - 124, hy + 26), (hx - 98, hy + 46), (hx - 110, hy + 64), (hx - 70, hy + 66)], FUR, INK, 3.6)
        poly(d, [(hx + 94, hy + 8), (hx + 124, hy + 26), (hx + 98, hy + 46), (hx + 110, hy + 64), (hx + 70, hy + 66)], FUR, INK, 3.6)
        ell(d, hx, hy + 10, 98, 86, FUR, INK, 4.2)
        ell(d, hx + 6, hy + 44, 80, 50, FUR_LIGHT, INK, 3.2)
        # Dark wolf nose
        ell(d, hx + 12, hy + 22, 14, 9.5, (38, 32, 36, 255), INK, 2.5)
        ell(d, hx + 8, hy + 19, 4.5, 2.8, (255, 255, 255, 210))

        # Patchwork Quilt pulled up over Wolf's body on the bed
        qx0 = 135
        qy0 = 305 if not is_lunge else 322
        poly(d, [(qx0, qy0), (575, qy0 + 18), (590, 495), (115, 495)], QUILT_A, INK, 4.4)
        # Decorative patchwork squares on quilt
        rrect(d, 215, qy0 + 26, 110, 74, 10, QUILT_B, INK, 3.0)
        rrect(d, 355, qy0 + 32, 115, 74, 10, QUILT_C, INK, 3.0)
        rrect(d, 285, qy0 + 112, 120, 66, 10, QUILT_B, INK, 3.0)
        # Folded cream top sheet edge
        rrect(d, qx0 - 6, qy0 - 12, 448, 28, 12, CREAM, INK, 3.6)

        # Wolf furry paws clutching the blanket edge (or raised slightly when lunging!)
        if is_lunge:
            ell(d, hx + 118, hy + 68, 28, 22, FUR, INK, 3.8)
            for cy in (hy + 58, hy + 68, hy + 78):
                poly(d, [(hx + 142, cy - 3), (hx + 158, cy), (hx + 142, cy + 3)], CREAM, INK, 2.0)
            ell(d, hx + 84, hy + 104, 26, 20, FUR, INK, 3.8)
        else:
            for px in (255, 345):
                ell(d, px, qy0 - 4, 24, 17, FUR, INK, 3.5)
                for cx in (px - 8, px, px + 8):
                    d.line([(S(cx), S(qy0 + 4)), (S(cx), S(qy0 + 12))], fill=INK, width=round(S(2.4)))

        save_ss(img, sg / f"{pname}.png", w, h)

    # Eyes WITH Grandma's Golden Round Spectacles! (184x72)
    ew, eh = 184, 72
    AMBER = (232, 168, 38, 255)
    for mode in ("open", "shut", "happy", "fierce"):
        img, d = new_canvas(ew, eh)
        for side, cx in ((-1, 50), (1, 134)):
            # Brows
            if mode == "fierce":
                pts = [(cx - 21, 8 + 6 * side), (cx + 21, 8 - 6 * side)]
                d.line([(S(pts[0][0]), S(pts[0][1])), (S(pts[1][0]), S(pts[1][1]))], fill=INK, width=round(S(5.0)))
            elif mode == "happy":
                d.arc([S(cx - 20), S(4), S(cx + 20), S(22)], 195, 345, fill=INK, width=round(S(4.0)))
            else:
                d.arc([S(cx - 19), S(5), S(cx + 19), S(21)], 200, 340, fill=INK, width=round(S(3.8)))

            # Eyes
            if mode in ("open", "fierce"):
                ry = 16 if mode == "open" else 19
                ell(d, cx, 40, 17, ry, (255, 252, 235, 255), INK, 3.4)
                ir = 10.5 if mode == "open" else 12.0
                col = AMBER if mode == "open" else (246, 142, 28, 255)
                ell(d, cx + 2, 40, ir, ir + 1, col)
                ell(d, cx + 2, 40, ir * 0.45, ir * 0.6, (20, 16, 20, 255))
                ell(d, cx - 3, 35, 3.8, 3.8, (255, 255, 255, 255))
            elif mode == "shut":
                d.arc([S(cx - 16), S(32), S(cx + 16), S(48)], 15, 165, fill=INK, width=round(S(4.0)))
            elif mode == "happy":
                d.arc([S(cx - 16), S(28), S(cx + 16), S(50)], 195, 345, fill=INK, width=round(S(4.4)))

            # Grandma's round golden spectacle frames around each eye!
            spec_y = 42 if mode != "fierce" else 46
            d.ellipse([S(cx - 24), S(spec_y - 22), S(cx + 24), S(spec_y + 22)], outline=GOLD, width=round(S(4.2)))
            d.ellipse([S(cx - 24), S(spec_y - 22), S(cx + 24), S(spec_y + 22)], outline=INK, width=round(S(1.6)))

        # Spectacle bridge between left & right lenses
        by = 40 if mode != "fierce" else 44
        d.arc([S(74), S(by - 8), S(110), S(by + 10)], 190, 350, fill=GOLD, width=round(S(4.0)))

        fname = {"open": "eyes.png", "shut": "shut.png", "happy": "happy.png", "fierce": "fierce.png"}[mode]
        save_ss(img, sg / fname, ew, eh)

    # Copy the 5 Wolf mouth visemes from `soi` so mouth shapes match consistently
    for mname in ("closed.png", "half.png", "open.png", "round.png", "flat.png"):
        (sg / mname).write_bytes((RIGS / "soi" / mname).read_bytes())

    rig = {
        "version": 1,
        "size": [w, h],
        "anchor": [320, 495],
        "poses": {
            "rest": {"image": "rest.png", "face": [246, 192]},
            "inhale": {"image": "inhale.png", "face": [246, 187]},
            "lunge": {"image": "lunge.png", "face": [272, 168]},
        },
        "actions": {
            "idle": {"poses": ["rest", "inhale"], "cycle_s": 2.2},
            "lunge": {"poses": ["lunge"]},
        },
        "eyes": {"offset": [-92, -36], "open": "eyes.png", "closed": "shut.png"},
        "mouth": {
            "offset": [-38, 22],
            "closed": "closed.png",
            "half": "half.png",
            "open": "open.png",
            "round": "round.png",
            "flat": "flat.png",
        },
        "expressions": {
            "happy": {"eyes": {"open": "happy.png"}},
            "fierce": {"eyes": {"open": "fierce.png"}},
        },
    }
    (sg / "rig.json").write_text(json.dumps(rig, indent=2), encoding="utf-8")


# ───────────────────────── 2. Backgrounds 05 & 06 ─────────────────────────


def build_bg_05_ngoai_nha_ba() -> None:
    w, h = 1920, 1080
    # Warm golden late-afternoon forest sky
    img = sky_gradient(w, h, (94, 158, 168), (244, 214, 158))
    d = ImageDraw.Draw(img, "RGBA")

    for px in range(70, 1250, 165):
        draw_pine(d, px, 690, 1.12, (52, 102, 74, 225), (68, 122, 86, 225))

    d.ellipse([-200, 560, 1360, 930], fill=(82, 146, 76, 255))
    d.ellipse([620, 535, 2140, 940], fill=(66, 126, 70, 255))

    # Giant Ancient Oak Tree behind & above Grandma's cottage (x ~ 1540)
    d.polygon([(1435, 760), (1475, 110), (1645, 110), (1710, 760)], fill=(102, 64, 42, 255), outline=INK, width=5)
    for cx, cy, rx, ry, col in [
        (1340, 130, 260, 145, (56, 122, 68, 255)),
        (1690, 145, 275, 155, (46, 108, 62, 255)),
        (1510, 70, 310, 160, (68, 138, 74, 255)),
    ]:
        d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=col, outline=INK, width=5)

    # Grandma's Cozy Wood Cottage on the right (x: 1040..1760)
    d.rectangle([1560, 185, 1630, 345], fill=(172, 96, 78, 255), outline=INK, width=4)
    d.rounded_rectangle([1055, 340, 1735, 785], radius=14, fill=(246, 224, 188, 255), outline=INK, width=5)
    # Horizontal log-cabin wood lines
    for ly in range(395, 760, 55):
        d.line([(1060, ly), (1730, ly)], fill=(212, 182, 142, 255), width=3)
    # Steep fairy-tale mossy shingle roof
    d.polygon([(995, 365), (1395, 150), (1795, 365)], fill=(168, 74, 62, 255), outline=INK, width=5)
    d.polygon([(1030, 365), (1395, 174), (1760, 365)], fill=(188, 88, 74, 255))

    # Front Door AJAR! (Dark doorway opening + slightly swung wooden door leaf)
    d.rounded_rectangle([1175, 475, 1335, 780], radius=58, fill=(28, 22, 28, 255), outline=INK, width=5)
    # Swung door panel leaving a mysterious 36px dark gap on the left!
    d.polygon([(1214, 482), (1330, 494), (1330, 772), (1214, 778)], fill=(142, 86, 50, 255), outline=INK, width=4)
    d.ellipse([1226, 626, 1242, 642], fill=GOLD, outline=INK, width=3)

    # Grandma's glowing curtained window
    d.rounded_rectangle([1445, 465, 1625, 610], radius=16, fill=(255, 226, 148, 255), outline=INK, width=5)
    d.line([(1535, 468), (1535, 607)], fill=(136, 84, 52, 255), width=6)
    d.line([(1448, 538), (1622, 538)], fill=(136, 84, 52, 255), width=6)

    # Stone porch & garden path (anchor y ~ 900)
    d.rounded_rectangle([1115, 772, 1755, 812], radius=10, fill=(198, 186, 172, 255), outline=INK, width=4)
    d.rectangle([0, 765, 1920, 1080], fill=(82, 148, 72, 255))
    d.polygon([(0, 830), (1920, 822), (1920, 985), (0, 988)], fill=(228, 192, 138, 255))
    d.line([(0, 830), (1920, 822)], fill=(186, 148, 96, 255), width=5)
    d.line([(0, 988), (1920, 985)], fill=(172, 134, 86, 255), width=6)

    # Lantern post & flowers by Grandma's porch
    d.rectangle([1018, 575, 1034, 815], fill=(92, 62, 44, 255), outline=INK, width=3)
    d.rounded_rectangle([1002, 535, 1050, 582], radius=8, fill=(255, 232, 138, 255), outline=INK, width=4)
    for fx, fy in [(310, 795), (640, 800), (880, 792)]:
        draw_flower(d, fx, fy, 12, (255, 212, 68, 255))

    img.save(BGS / "05_ngoai_nha_ba.png", "PNG")


def build_bg_06_phong_ba() -> None:
    w, h = 1920, 1080
    img = Image.new("RGBA", (w, h), (224, 188, 146, 255))
    d = ImageDraw.Draw(img, "RGBA")

    # Warm timber cottage wall planks
    for wy in range(0, 760, 68):
        shade = (218, 182, 140, 255) if (wy // 68) % 2 == 0 else (210, 174, 132, 255)
        d.rectangle([0, wy, w, wy + 68], fill=shade)
        d.line([(0, wy), (w, wy)], fill=(178, 140, 98, 255), width=3)

    # Wainscoting lower wall panel
    d.rectangle([0, 560, w, 770], fill=(168, 118, 78, 255), outline=INK, width=4)
    for wx in range(60, w, 120):
        d.line([(wx, 565), (wx, 765)], fill=(144, 98, 62, 255), width=3)

    # Wooden cottage floor (y: 770..1080, characters stand around y = 900)
    d.rectangle([0, 770, w, h], fill=(154, 102, 64, 255), outline=INK, width=5)
    for fy in (825, 885, 955, 1030):
        d.line([(0, fy), (w, fy)], fill=(126, 80, 48, 255), width=3)

    # Cozy braided oval rug in middle of room
    d.ellipse([280, 835, 1260, 975], fill=(192, 92, 84, 255), outline=INK, width=4)
    d.ellipse([340, 855, 1200, 955], fill=(238, 198, 136, 255), outline=(156, 72, 66, 255), width=3)

    # Left wooden door (leading out / where Ranger enters in Batch 4!)
    d.rounded_rectangle([75, 250, 285, 770], radius=14, fill=(134, 82, 48, 255), outline=INK, width=5)
    d.rounded_rectangle([102, 285, 258, 505], radius=8, fill=(148, 94, 56, 255), outline=INK, width=3)
    d.rounded_rectangle([102, 535, 258, 735], radius=8, fill=(148, 94, 56, 255), outline=INK, width=3)
    d.ellipse([248, 515, 268, 535], fill=GOLD, outline=INK, width=3)

    # Bedroom window showing twilight forest outside + curtains
    d.rounded_rectangle([435, 155, 735, 435], radius=16, fill=(116, 174, 184, 255), outline=INK, width=5)
    draw_pine(d, 520, 430, 0.72, (46, 92, 68, 255), (62, 114, 82, 255))
    draw_pine(d, 645, 430, 0.82, (42, 84, 62, 255), (56, 106, 76, 255))
    d.line([(585, 158), (585, 432)], fill=CREAM, width=8)
    d.line([(438, 295), (732, 295)], fill=CREAM, width=8)
    # Soft fabric curtains (1x coordinates on 1920x1080 background)
    d.polygon([(410, 140), (485, 140), (465, 455), (395, 455)], fill=(232, 128, 118, 255), outline=INK, width=4)
    d.polygon([(685, 140), (760, 140), (775, 455), (705, 455)], fill=(232, 128, 118, 255), outline=INK, width=4)
    d.rounded_rectangle([390, 128, 780, 150], radius=8, fill=(122, 74, 44, 255), outline=INK, width=4)

    # Framed floral picture & bedside nightstand with warm glowing lamp
    d.rounded_rectangle([855, 210, 1015, 355], radius=10, fill=(252, 242, 218, 255), outline=(122, 74, 44, 255), width=8)
    draw_flower(d, 935, 275, 18, (238, 96, 108, 255))
    d.rounded_rectangle([910, 585, 1070, 785], radius=10, fill=(138, 84, 50, 255), outline=INK, width=4)
    d.rounded_rectangle([930, 615, 1050, 675], radius=6, fill=(158, 100, 60, 255), outline=INK, width=3)
    d.ellipse([984, 640, 996, 652], fill=GOLD)
    # Nightstand lamp (1x coordinates)
    d.rectangle([982, 520, 998, 585], fill=(214, 174, 96, 255), outline=INK, width=3)
    d.polygon([(945, 525), (1035, 525), (1015, 455), (965, 455)], fill=(255, 232, 152, 255), outline=INK, width=4)

    # Grandma's Carved Wooden Bed on the right (x: 1120..1835)
    # Mattress base & clean sheet (ready both for `soi_gia_ba` overlay AND empty bed in Batch 4!)
    d.rounded_rectangle([1145, 625, 1805, 815], radius=18, fill=(252, 244, 228, 255), outline=INK, width=4)
    d.rounded_rectangle([1145, 695, 1805, 825], radius=14, fill=(138, 84, 50, 255), outline=INK, width=5)
    # Tall carved headboard on far right (x: 1775..1835)
    d.rounded_rectangle([1775, 385, 1835, 865], radius=22, fill=(122, 72, 42, 255), outline=INK, width=5)
    d.ellipse([1780, 355, 1830, 405], fill=(144, 88, 52, 255), outline=INK, width=4)
    # Footboard post on left of bed (x: 1115..1165)
    d.rounded_rectangle([1115, 545, 1165, 865], radius=16, fill=(122, 72, 42, 255), outline=INK, width=5)
    d.ellipse([1116, 520, 1164, 565], fill=(144, 88, 52, 255), outline=INK, width=4)

    img.save(BGS / "06_phong_ba.png", "PNG")


if __name__ == "__main__":
    ensure_dirs_p3()
    build_soi_gia_ba()
    build_bg_05_ngoai_nha_ba()
    build_bg_06_phong_ba()
    print("OK: Generated soi_gia_ba rig and backgrounds (05, 06) for Batch 3.")
