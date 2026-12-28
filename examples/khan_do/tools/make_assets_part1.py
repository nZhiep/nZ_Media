"""Generate shared rigs, motions.json, 2x-supersampled PNG sprites, 1080p backgrounds,
and gentle fairy-tale BGM for Khan Do - Batch 1 (0:00 - 0:30).
"""
from __future__ import annotations

import json
import math
import wave
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MEDIA_ROOT = ROOT.parents[1]
ASSETS = ROOT / "assets"
RIGS = ASSETS / "rigs"
BGS = ASSETS / "backgrounds"
BGM_DIR = ASSETS / "bgm"

SS = 2  # 2x supersampling for crisp anti-aliased edges


def ensure_dirs() -> None:
    for p in (
        BGS,
        BGM_DIR,
        RIGS / "khan_do",
        RIGS / "me",
        RIGS / "props" / "buom",
        ROOT / "audio" / "part1",
    ):
        p.mkdir(parents=True, exist_ok=True)


def new_canvas(w: int, h: int, bg=(0, 0, 0, 0)) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGBA", (w * SS, h * SS), bg)
    return img, ImageDraw.Draw(img)


def save_ss(img: Image.Image, path: Path, w: int, h: int) -> None:
    """Downsample 2x canvas using premultiplied alpha so transparent edges have zero dark halo."""
    arr = np.asarray(img, dtype=np.float32)
    alpha = arr[..., 3:4] / 255.0
    premul = np.concatenate([arr[..., :3] * alpha, arr[..., 3:4]], axis=-1)
    premul_img = Image.fromarray(np.clip(np.rint(premul), 0, 255).astype(np.uint8), "RGBA")
    small = premul_img.resize((w, h), Image.Resampling.LANCZOS)
    s_arr = np.asarray(small, dtype=np.float32)
    sa = s_arr[..., 3:4]
    rgb = np.where(sa > 0.5, s_arr[..., :3] * 255.0 / np.maximum(sa, 1e-5), 0.0)
    out = np.concatenate([np.clip(np.rint(rgb), 0, 255), np.clip(np.rint(sa), 0, 255)], axis=-1).astype(np.uint8)
    Image.fromarray(out, "RGBA").save(path, "PNG")


def S(v: float) -> float:
    return v * SS


def poly(d: ImageDraw.ImageDraw, pts: list[tuple[float, float]], fill, outline=None, width: float = 3.5) -> None:
    spts = [(S(x), S(y)) for x, y in pts]
    d.polygon(spts, fill=fill)
    if outline and width > 0:
        d.line(spts + [spts[0]], fill=outline, width=max(1, round(S(width))), joint="curve")


def ell(d: ImageDraw.ImageDraw, cx: float, cy: float, rx: float, ry: float, fill, outline=None, width: float = 3.5) -> None:
    box = [S(cx - rx), S(cy - ry), S(cx + rx), S(cy + ry)]
    d.ellipse(box, fill=fill, outline=outline, width=max(1, round(S(width))) if outline else 0)


def rrect(
    d: ImageDraw.ImageDraw,
    x: float,
    y: float,
    w: float,
    h: float,
    r: float,
    fill,
    outline=None,
    width: float = 3.5,
) -> None:
    box = [S(x), S(y), S(x + w), S(y + h)]
    d.rounded_rectangle(
        box,
        radius=S(r),
        fill=fill,
        outline=outline,
        width=max(1, round(S(width))) if outline else 0,
    )


# ───────────────────────── 1. Shared motions.json ─────────────────────────


def build_motions() -> None:
    base_motions_path = MEDIA_ROOT / "examples" / "bong" / "a6" / "motions.json"
    lib = json.loads(base_motions_path.read_text(encoding="utf-8"))

    # Add a smooth, natural 1.2s `walk` cycle (repeat=True) for cottage & forest strolling.
    steps = 24
    dur = 1.2
    ts = [round(i * dur / steps, 6) for i in range(steps + 1)]

    def track(fn):
        return [[t, round(fn(t)[0], 5), round(fn(t)[1], 5), round(fn(t)[2], 5)] for t in ts]

    def walk_root(t):
        ph = 2 * math.pi * t / dur
        # Gentle double-bounce per stride
        return (0.0, 0.0, -5.5 * abs(math.sin(ph)))

    def walk_chest(t):
        ph = 2 * math.pi * t / dur
        return (2.5 + 1.5 * math.sin(ph), 0.0, -1.5 * math.cos(2 * ph))

    def walk_head(t):
        ph = 2 * math.pi * t / dur
        return (-1.5 + 2.2 * math.sin(ph - 0.3), 0.0, 0.0)

    def walk_armL(t):
        # Left arm holds basket slightly forward with gentle swing
        ph = 2 * math.pi * t / dur
        return (-18.0 + 10.0 * math.sin(ph), 0.0, 0.0)

    def walk_handL(t):
        ph = 2 * math.pi * t / dur
        return (-12.0 + 5.0 * math.sin(ph - 0.2), 0.0, 0.0)

    def walk_armR(t):
        ph = 2 * math.pi * t / dur
        return (-8.0 - 22.0 * math.sin(ph), 0.0, 0.0)

    def walk_handR(t):
        ph = 2 * math.pi * t / dur
        return (-8.0 - 12.0 * math.sin(ph - 0.25), 0.0, 0.0)

    def walk_leg(phase_shift: float):
        def f(t):
            ph = 2 * math.pi * (t / dur + phase_shift)
            return (-12.0 - 24.0 * math.sin(ph), 0.0, 0.0)
        return f

    def walk_knee(phase_shift: float):
        def f(t):
            ph = 2 * math.pi * (t / dur + phase_shift)
            bend = max(0.0, math.cos(ph)) * 34.0 + 14.0
            return (bend, 0.0, 0.0)
        return f

    def walk_foot(phase_shift: float):
        def f(t):
            ph = 2 * math.pi * (t / dur + phase_shift)
            return (-10.0 + 14.0 * math.sin(ph), 0.0, 0.0)
        return f

    lib["actions"]["walk"] = {
        "duration": dur,
        "repeat": True,
        "tracks": {
            "root": track(walk_root),
            "chest": track(walk_chest),
            "head": track(walk_head),
            "armL": track(walk_armL),
            "handL": track(walk_handL),
            "armR": track(walk_armR),
            "handR": track(walk_handR),
            "legL": track(walk_leg(0.0)),
            "kneeL": track(walk_knee(0.0)),
            "footL": track(walk_foot(0.0)),
            "legR": track(walk_leg(0.5)),
            "kneeR": track(walk_knee(0.5)),
            "footR": track(walk_foot(0.5)),
        },
        "contacts": [],
    }

    # Add `scared` action (reusable in Batch 3 & 4 when meeting Wolf)
    s_dur = 1.0
    s_ts = [round(i * s_dur / 20, 6) for i in range(21)]
    lib["actions"]["scared"] = {
        "duration": s_dur,
        "repeat": True,
        "tracks": {
            "root": [[t, 0.0, 0.0, 4.0 + 2.0 * math.sin(2 * math.pi * t * 4)] for t in s_ts],
            "chest": [[t, -6.0 + 1.8 * math.sin(2 * math.pi * t * 5), 0.0, 0.0] for t in s_ts],
            "head": [[t, -4.0 + 2.5 * math.sin(2 * math.pi * t * 5), 0.0, 0.0] for t in s_ts],
            "armL": [[t, -48.0, 0.0, 0.0] for t in s_ts],
            "handL": [[t, -35.0, 0.0, 0.0] for t in s_ts],
            "armR": [[t, -56.0 + 4.0 * math.sin(2 * math.pi * t * 5), 0.0, 0.0] for t in s_ts],
            "handR": [[t, -42.0, 0.0, 0.0] for t in s_ts],
            "legL": [[0.0, -30.0, 0.0, 0.0]],
            "kneeL": [[0.0, 58.0, 0.0, 0.0]],
            "footL": [[0.0, -28.0, 0.0, 0.0]],
            "legR": [[0.0, -22.0, 0.0, 0.0]],
            "kneeR": [[0.0, 46.0, 0.0, 0.0]],
            "footR": [[0.0, -24.0, 0.0, 0.0]],
        },
        "contacts": [],
    }

    # Straighten human standing legs for idle, wave, and nod (base motions.json had rabbit crouch)
    for act_name in ("idle", "wave", "nod"):
        if act_name in lib["actions"]:
            tr = lib["actions"][act_name]["tracks"]
            tr["legL"] = [[0.0, -4.0, 0.0, 0.0]]
            tr["kneeL"] = [[0.0, 8.0, 0.0, 0.0]]
            tr["footL"] = [[0.0, -4.0, 0.0, 0.0]]
            tr["legR"] = [[0.0, 3.0, 0.0, 0.0]]
            tr["kneeR"] = [[0.0, 5.0, 0.0, 0.0]]
            tr["footR"] = [[0.0, -8.0, 0.0, 0.0]]

    (RIGS / "motions.json").write_text(json.dumps(lib, indent=2), encoding="utf-8")


# ───────────────────────── 2. Facial Sprites Helper ─────────────────────────


INK = (58, 36, 38, 255)
SKIN = (255, 228, 198, 255)
SKIN_SHADE = (244, 198, 162, 255)
CHEEK = (255, 152, 152, 165)
RED_HOOD = (214, 46, 56, 255)
RED_DARK = (162, 28, 38, 255)
RED_LIGHT = (238, 82, 88, 255)
CREAM = (255, 248, 232, 255)
BROWN_HAIR = (108, 62, 42, 255)
GOLD = (246, 196, 68, 255)


def make_face_parts(out_dir: Path, eye_w: int = 176, eye_h: int = 64, eye_color=(62, 92, 68, 255)) -> None:
    """Create open/shut/happy/surprised/scared eyes and 5 Vietnamese viseme mouths."""
    # Eyes canvas: width 176, height 64; left eye at x=46, right eye at x=130, y=34
    for mode in ("open", "shut", "happy", "surprised", "scared"):
        img, d = new_canvas(eye_w, eye_h)
        for side, cx in ((-1, 46), (1, 130)):
            # Eyebrows
            by = 11
            if mode == "surprised":
                d.arc([S(cx - 20), S(2), S(cx + 20), S(20)], 200, 340, fill=INK, width=round(S(4.0)))
            elif mode == "scared":
                pts = [(cx - 18 * side, 6), (cx + 18 * side, 15)]
                d.line([(S(pts[0][0]), S(pts[0][1])), (S(pts[1][0]), S(pts[1][1]))], fill=INK, width=round(S(4.0)))
            elif mode == "happy":
                d.arc([S(cx - 20), S(4), S(cx + 20), S(22)], 200, 340, fill=INK, width=round(S(3.8)))
            else:
                d.arc([S(cx - 19), S(6), S(cx + 19), S(22)], 205, 335, fill=INK, width=round(S(3.6)))

            # Eyes
            if mode in ("open", "surprised", "scared"):
                rx = 16 if mode != "surprised" else 18
                ry = 18 if mode == "open" else (21 if mode == "surprised" else 19)
                ell(d, cx, 38, rx + 2, ry + 1, (255, 255, 255, 255), INK, 3.5)
                ir = 11 if mode != "scared" else 9
                ell(d, cx + 2, 39, ir, ir + 1, eye_color)
                ell(d, cx + 2, 39, ir * 0.55, ir * 0.6, (32, 24, 28, 255))
                ell(d, cx - 3, 33, 4.2, 4.2, (255, 255, 255, 255))
                ell(d, cx + 5, 44, 2.2, 2.2, (255, 255, 255, 230))
            elif mode == "shut":
                d.arc([S(cx - 17), S(28), S(cx + 17), S(48)], 15, 165, fill=INK, width=round(S(4.2)))
            elif mode == "happy":
                d.arc([S(cx - 17), S(26), S(cx + 17), S(50)], 195, 345, fill=INK, width=round(S(4.5)))

        fname = {
            "open": "eyes.png",
            "shut": "shut.png",
            "happy": "happy.png",
            "surprised": "surprised.png",
            "scared": "scared.png",
        }[mode]
        save_ss(img, out_dir / fname, eye_w, eye_h)

    # 5 Mouth visemes: canvas 64x46
    mw, mh = 64, 46
    for shape in ("closed", "half", "open", "round", "flat"):
        img, d = new_canvas(mw, mh)
        cx, cy = 32, 20
        if shape == "closed":
            d.arc([S(cx - 14), S(cy - 8), S(cx + 14), S(cy + 10)], 15, 165, fill=INK, width=round(S(3.8)))
        elif shape == "half":
            ell(d, cx, cy + 2, 12, 7.5, (152, 46, 58, 255), INK, 3.2)
            ell(d, cx, cy + 6, 8, 3.5, (238, 118, 126, 255))
        elif shape == "open":
            ell(d, cx, cy + 4, 15, 13, (136, 34, 48, 255), INK, 3.4)
            ell(d, cx, cy + 10, 10.5, 6, (242, 124, 132, 255))
            rrect(d, cx - 9, cy - 8, 18, 5, 2, (255, 255, 255, 255))
        elif shape == "round":
            ell(d, cx, cy + 3, 9.5, 11.5, (136, 34, 48, 255), INK, 3.4)
            ell(d, cx, cy + 8, 6, 4.5, (238, 118, 126, 255))
        elif shape == "flat":
            rrect(d, cx - 16, cy - 3, 32, 12, 6, (148, 42, 54, 255), INK, 3.2)
            rrect(d, cx - 12, cy - 1, 24, 4, 2, (255, 255, 255, 255))
            ell(d, cx, cy + 6, 9, 3, (238, 118, 126, 255))
        save_ss(img, out_dir / f"{shape}.png", mw, mh)


# ───────────────────────── 3. Khan Do Skeleton Rig ─────────────────────────


def build_khan_do() -> None:
    kd = RIGS / "khan_do"
    # Blank 640x890 base pose (all visuals come from skeleton bones + face)
    blank = Image.new("RGBA", (640, 890), (0, 0, 0, 0))
    blank.save(kd / "blank.png", "PNG")

    # Shadow (294x36, pivot [147, 18])
    img, d = new_canvas(294, 36)
    ell(d, 147, 18, 118, 14, (36, 52, 34, 88))
    save_ss(img, kd / "shadow.png", 294, 36)

    # Chest / Dress + Red Cape Torso (234x230, pivot [117, 177])
    img, d = new_canvas(234, 230)
    # Red cape back
    poly(d, [(58, 24), (176, 24), (214, 188), (20, 188)], RED_DARK, INK, 4.0)
    # Brown skirt + cream apron
    poly(d, [(56, 112), (178, 112), (198, 206), (36, 206)], (152, 88, 56, 255), INK, 4.0)
    poly(d, [(78, 114), (156, 114), (168, 202), (66, 202)], CREAM, INK, 3.2)
    # Cream blouse + red bodice
    rrect(d, 68, 36, 98, 86, 24, (192, 46, 56, 255), INK, 3.8)
    rrect(d, 86, 38, 62, 76, 14, CREAM, INK, 3.0)
    # Red cape shoulders draping over chest + golden clasp
    poly(d, [(64, 22), (117, 56), (72, 108), (38, 84)], RED_HOOD, INK, 3.8)
    poly(d, [(170, 22), (117, 56), (162, 108), (196, 84)], RED_HOOD, INK, 3.8)
    ell(d, 117, 54, 12, 10, GOLD, INK, 3.0)
    save_ss(img, kd / "kd-body.png", 234, 230)

    # Head with Red Riding Hood & Braids (320x340, pivot [160, 300])
    # Notice face center in rest pose: chest at (320,700), head at (320,580) with pivot (160,300)
    # -> head top-left is (160, 280). Face center (328, 490) -> local (168, 210) on head image!
    img, d = new_canvas(320, 340)
    # Outer red hood dome
    ell(d, 160, 178, 126, 128, RED_HOOD, INK, 4.5)
    # Hood cute pointed tip curving left-back
    poly(d, [(72, 102), (135, 52), (96, 142)], RED_HOOD, INK, 4.0)
    # Inner hood shadow
    ell(d, 164, 190, 106, 104, RED_DARK, INK, 3.5)
    # Cute side braids
    for bx in (78, 246):
        ell(d, bx, 252, 20, 28, BROWN_HAIR, INK, 3.5)
        ell(d, bx, 284, 16, 22, BROWN_HAIR, INK, 3.5)
        ell(d, bx, 298, 10, 7, RED_LIGHT, INK, 2.5)
    # Face skin
    ell(d, 166, 202, 94, 88, SKIN, INK, 4.2)
    # Rosy cheeks positioned cleanly beside mouth/nose below eyes
    ell(d, 106, 238, 17, 10, CHEEK)
    ell(d, 226, 238, 17, 10, CHEEK)
    # Little nose
    d.arc([S(162), S(204), S(172), S(214)], 250, 110, fill=INK, width=round(S(3.0)))
    # Brown hair bangs under hood
    poly(
        d,
        [(76, 176), (96, 126), (164, 112), (234, 128), (254, 178), (222, 152), (190, 166), (164, 144), (132, 166), (102, 150)],
        BROWN_HAIR,
        INK,
        3.8,
    )
    # Red hood front brim framing forehead
    d.arc([S(62), S(82), S(266), S(262)], 195, 345, fill=RED_LIGHT, width=round(S(14)))
    d.arc([S(62), S(82), S(266), S(262)], 195, 345, fill=INK, width=round(S(4.0)))
    save_ss(img, kd / "kd-head.png", 320, 340)

    # Upper arm (84x110, pivot [42, 35])
    img, d = new_canvas(84, 110)
    rrect(d, 22, 18, 40, 74, 18, RED_HOOD, INK, 3.6)
    rrect(d, 24, 72, 36, 18, 8, CREAM, INK, 3.0)
    save_ss(img, kd / "kd-upper.png", 84, 110)

    # Right forearm + hand (84x96, pivot [42, 32])
    img, d = new_canvas(84, 96)
    rrect(d, 27, 16, 30, 52, 14, SKIN, INK, 3.4)
    ell(d, 42, 70, 16, 15, SKIN, INK, 3.4)
    save_ss(img, kd / "kd-hand.png", 84, 96)

    # Left forearm + hand holding woven apple basket! (150x140, pivot [75, 32])
    img, d = new_canvas(150, 140)
    # Basket handle behind hand
    d.arc([S(42), S(42), S(108), S(102)], 180, 360, fill=(138, 86, 44, 255), width=round(S(7.0)))
    d.arc([S(42), S(42), S(108), S(102)], 180, 360, fill=INK, width=round(S(2.5)))
    # Forearm & hand
    rrect(d, 60, 16, 30, 50, 14, SKIN, INK, 3.4)
    ell(d, 75, 66, 16, 14, SKIN, INK, 3.4)
    # Red apples peeking out + checkered cloth
    ell(d, 60, 86, 13, 12, (224, 48, 52, 255), INK, 2.8)
    ell(d, 88, 86, 13, 12, (235, 64, 58, 255), INK, 2.8)
    ell(d, 74, 83, 14, 13, (245, 192, 78, 255), INK, 2.8)  # golden pie crust
    poly(d, [(36, 88), (114, 88), (104, 128), (46, 128)], (178, 116, 62, 255), INK, 3.5)
    # Woven stripes
    for wy in (98, 110, 120):
        d.line([(S(42), S(wy)), (S(108), S(wy))], fill=(128, 76, 36, 255), width=round(S(2.6)))
    rrect(d, 34, 84, 82, 11, 5, (255, 240, 224, 255), INK, 3.0)
    save_ss(img, kd / "kd-hand-basket.png", 150, 140)

    # Thigh (86x104, pivot [43, 37]) — white stockings
    img, d = new_canvas(86, 104)
    rrect(d, 26, 20, 34, 68, 16, SKIN, INK, 3.4)
    save_ss(img, kd / "kd-thigh.png", 86, 104)

    # Shin (86x100, pivot [43, 36]) — white socks
    img, d = new_canvas(86, 100)
    rrect(d, 27, 18, 32, 66, 14, (252, 250, 245, 255), INK, 3.4)
    save_ss(img, kd / "kd-shin.png", 86, 100)

    # Shoes L & R (92x64, pivot [40, 37]) — cute red/brown boots facing right
    for name, shade in (("kd-shoeL.png", (165, 36, 44, 255)), ("kd-shoeR.png", (196, 44, 52, 255))):
        img, d = new_canvas(92, 64)
        rrect(d, 18, 20, 58, 32, 14, shade, INK, 3.6)
        rrect(d, 16, 44, 62, 9, 4, (86, 52, 38, 255), INK, 3.0)
        ell(d, 48, 30, 5, 4, GOLD, INK, 2.0)
        save_ss(img, kd / name, 92, 64)

    make_face_parts(kd, eye_color=(68, 104, 72, 255))

    rig = {
        "version": 1,
        "size": [640, 890],
        "anchor": [320, 825],
        "poses": {"rest": {"image": "blank.png", "face": [328, 490]}},
        "actions": {"idle": {"poses": ["rest"]}},
        "eyes": {"offset": [-88, -28], "open": "eyes.png", "closed": "shut.png"},
        "mouth": {
            "offset": [-32, 24],
            "closed": "closed.png",
            "half": "half.png",
            "open": "open.png",
            "round": "round.png",
            "flat": "flat.png",
        },
        "expressions": {
            "happy": {"eyes": {"open": "happy.png"}},
            "surprised": {"eyes": {"open": "surprised.png"}},
            "scared": {"eyes": {"open": "scared.png"}},
        },
        "skeleton": {
            "library": "../motions.json",
            "face_bone": "head",
            "bones": [
                {"id": "shadow", "at": [320, 827], "pivot": [147, 18], "image": "shadow.png", "z": -5},
                {"id": "root", "parent": None, "at": [320, 700], "pivot": [0, 0], "image": None, "z": 0, "limits": [-180, 180]},
                {"id": "legL", "parent": "root", "at": [-34, 0], "pivot": [43, 37], "image": "kd-thigh.png", "z": 1, "limits": [-180, 180]},
                {"id": "kneeL", "parent": "legL", "at": [0, 56], "pivot": [43, 36], "image": "kd-shin.png", "z": 2, "limits": [-180, 180]},
                {"id": "footL", "parent": "kneeL", "at": [0, 56], "pivot": [40, 37], "image": "kd-shoeL.png", "z": 3, "limits": [-180, 180]},
                {"id": "legR", "parent": "root", "at": [34, 0], "pivot": [43, 37], "image": "kd-thigh.png", "z": 4, "limits": [-180, 180]},
                {"id": "kneeR", "parent": "legR", "at": [0, 56], "pivot": [43, 36], "image": "kd-shin.png", "z": 5, "limits": [-180, 180]},
                {"id": "footR", "parent": "kneeR", "at": [0, 56], "pivot": [40, 37], "image": "kd-shoeR.png", "z": 6, "limits": [-180, 180]},
                {"id": "chest", "parent": "root", "at": [0, 0], "pivot": [117, 177], "image": "kd-body.png", "z": 10, "limits": [-25, 25]},
                {"id": "armL", "parent": "chest", "at": [-64, -86], "pivot": [42, 35], "image": "kd-upper.png", "z": 14, "limits": [-180, 180]},
                {"id": "handL", "parent": "armL", "at": [0, 62], "pivot": [75, 32], "image": "kd-hand-basket.png", "z": 15, "limits": [-120, 120]},
                {"id": "head", "parent": "chest", "at": [0, -120], "pivot": [160, 300], "image": "kd-head.png", "z": 20, "limits": [-28, 28]},
                {"id": "armR", "parent": "chest", "at": [66, -86], "pivot": [42, 35], "image": "kd-upper.png", "z": 22, "limits": [-180, 180]},
                {"id": "handR", "parent": "armR", "at": [0, 62], "pivot": [42, 32], "image": "kd-hand.png", "z": 23, "limits": [-120, 120]},
            ],
        },
    }
    (kd / "rig.json").write_text(json.dumps(rig, indent=2), encoding="utf-8")


# ───────────────────────── 4. Mother Pose Rig ─────────────────────────


def build_me() -> None:
    me = RIGS / "me"
    w, h = 520, 900
    SAGE = (108, 162, 128, 255)
    SAGE_DARK = (76, 124, 96, 255)
    HAIR = (92, 54, 38, 255)

    poses_cfg = [
        ("rest", 0, 0.0),
        ("inhale", -4, 0.0),
        ("wave1", -2, -28.0),
        ("wave2", -2, 18.0),
    ]
    for pname, dy, wave_deg in poses_cfg:
        img, d = new_canvas(w, h)
        # Ground shadow
        ell(d, 260, 845, 115, 15, (36, 52, 34, 82))
        # Shoes
        ell(d, 224, 835, 26, 13, (96, 58, 42, 255), INK, 3.2)
        ell(d, 296, 835, 26, 13, (96, 58, 42, 255), INK, 3.2)
        # Long cottage skirt + white apron
        poly(d, [(188, 535 + dy), (332, 535 + dy), (372, 828), (148, 828)], SAGE_DARK, INK, 4.0)
        poly(d, [(206, 535 + dy), (314, 535 + dy), (336, 812), (184, 812)], CREAM, INK, 3.4)
        # Left arm resting gently near waist
        poly(d, [(196, 404 + dy), (154, 488 + dy), (186, 548 + dy), (212, 534 + dy), (188, 482 + dy), (216, 422 + dy)], SAGE, INK, 3.6)
        ell(d, 198, 545 + dy, 16, 14, SKIN, INK, 3.2)
        # Torso bodice + shawl collar
        rrect(d, 194, 386 + dy, 132, 162, 34, SAGE, INK, 4.0)
        poly(d, [(212, 388 + dy), (260, 444 + dy), (308, 388 + dy)], CREAM, INK, 3.2)
        ell(d, 260, 428 + dy, 10, 10, (232, 122, 112, 255), INK, 2.6)

        # Right arm: either resting or raised waving goodbye
        if "wave" in pname:
            ang = math.radians(-62 + wave_deg)
            sx, sy = 322, 412 + dy
            ex, ey = sx + 56, sy - 44
            hx = ex + 62 * math.cos(ang)
            hy = ey + 62 * math.sin(ang)
            d.line([(S(sx), S(sy)), (S(ex), S(ey))], fill=INK, width=round(S(36)))
            d.line([(S(sx), S(sy)), (S(ex), S(ey))], fill=SAGE, width=round(S(28)))
            d.line([(S(ex), S(ey)), (S(hx), S(hy))], fill=INK, width=round(S(28)))
            d.line([(S(ex), S(ey)), (S(hx), S(hy))], fill=SKIN, width=round(S(20)))
            ell(d, hx, hy, 16, 15, SKIN, INK, 3.2)
        else:
            poly(d, [(324, 404 + dy), (364, 488 + dy), (332, 548 + dy), (306, 534 + dy), (332, 482 + dy), (304, 422 + dy)], SAGE, INK, 3.6)
            ell(d, 320, 545 + dy, 16, 14, SKIN, INK, 3.2)

        # Neck & Head + warm hair bun
        rrect(d, 242, 348 + dy, 36, 48, 12, SKIN, INK, 3.2)
        ell(d, 206, 204 + dy, 36, 36, HAIR, INK, 3.8)  # cozy back bun
        ell(d, 260, 260 + dy, 96, 102, HAIR, INK, 4.0)
        ell(d, 266, 272 + dy, 84, 84, SKIN, INK, 4.0)
        ell(d, 212, 308 + dy, 16, 9, CHEEK)
        ell(d, 320, 308 + dy, 16, 9, CHEEK)
        d.arc([S(262), S(274 + dy), S(272), S(284 + dy)], 250, 110, fill=INK, width=round(S(3.0)))
        # Soft swept hair bangs
        poly(
            d,
            [(182, 250 + dy), (204, 184 + dy), (268, 174 + dy), (332, 194 + dy), (350, 252 + dy), (314, 222 + dy), (264, 212 + dy), (214, 226 + dy)],
            HAIR,
            INK,
            3.8,
        )
        save_ss(img, me / f"{pname}.png", w, h)

    make_face_parts(me, eye_color=(96, 66, 48, 255))

    rig = {
        "version": 1,
        "size": [w, h],
        "anchor": [260, 845],
        "poses": {
            "rest": {"image": "rest.png", "face": [266, 276]},
            "inhale": {"image": "inhale.png", "face": [266, 272]},
            "wave1": {"image": "wave1.png", "face": [266, 274]},
            "wave2": {"image": "wave2.png", "face": [266, 274]},
        },
        "actions": {
            "idle": {"poses": ["rest", "inhale"], "cycle_s": 2.4},
            "wave": {"poses": ["wave1", "wave2"], "cycle_s": 0.65},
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
    (me / "rig.json").write_text(json.dumps(rig, indent=2), encoding="utf-8")


# ───────────────────────── 5. Golden Butterfly Prop Rig ─────────────────────────


def build_butterfly() -> None:
    bm = RIGS / "props" / "buom"
    w, h = 120, 100
    for pname, wy, spread in (("up", -14, 1.0), ("mid", 0, 0.72), ("down", 14, 0.92)):
        img, d = new_canvas(w, h)
        cx, cy = 60, 54
        ell(d, cx - 18 * spread, cy + wy * 0.6, 24 * spread, 18, (255, 206, 68, 245), INK, 2.8)
        ell(d, cx + 16 * spread, cy + wy * 0.5, 22 * spread, 16, (255, 224, 102, 245), INK, 2.8)
        ell(d, cx - 16 * spread, cy + wy * 0.6, 9 * spread, 7, (242, 122, 68, 235))
        rrect(d, cx - 4, cy - 12, 8, 26, 4, (78, 54, 44, 255), INK, 2.2)
        save_ss(img, bm / f"{pname}.png", w, h)
    # Minimal 1x1 transparent eyes/mouth placeholders to satisfy Rig v1 schema
    tiny = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
    tiny.save(bm / "empty.png", "PNG")
    rig = {
        "version": 1,
        "size": [w, h],
        "anchor": [60, 54],
        "poses": {
            "up": {"image": "up.png", "face": [60, 54]},
            "mid": {"image": "mid.png", "face": [60, 54]},
            "down": {"image": "down.png", "face": [60, 54]},
        },
        "actions": {
            "idle": {"poses": ["up", "mid", "down", "mid"], "cycle_s": 0.36},
        },
        "eyes": {"offset": [0, 0], "open": "empty.png", "closed": "empty.png"},
        "mouth": {"offset": [0, 0], "closed": "empty.png"},
    }
    (bm / "rig.json").write_text(json.dumps(rig, indent=2), encoding="utf-8")


# ───────────────────────── 6. Storybook 1920x1080 Backgrounds ─────────────────────────


def sky_gradient(w: int, h: int, top_rgb, bot_rgb) -> Image.Image:
    y = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
    top = np.array(top_rgb, dtype=np.float32)[None, None, :]
    bot = np.array(bot_rgb, dtype=np.float32)[None, None, :]
    rgb = np.clip(np.rint(top * (1.0 - y) + bot * y), 0, 255).astype(np.uint8)
    rgb = np.broadcast_to(rgb, (h, w, 3)).copy()
    alpha = np.full((h, w, 1), 255, dtype=np.uint8)
    return Image.fromarray(np.concatenate([rgb, alpha], axis=-1), "RGBA")


def draw_cloud(d: ImageDraw.ImageDraw, cx: float, cy: float, scale: float = 1.0) -> None:
    c = (255, 252, 242, 235)
    for dx, dy, rx, ry in [(-48, 8, 46, 26), (0, -6, 58, 36), (52, 8, 44, 25), (12, 14, 72, 24)]:
        d.ellipse([cx + dx * scale - rx * scale, cy + dy * scale - ry * scale, cx + dx * scale + rx * scale, cy + dy * scale + ry * scale], fill=c)


def draw_pine(d: ImageDraw.ImageDraw, x: float, base_y: float, scale: float, col_dark, col_light) -> None:
    d.rectangle([x - 14 * scale, base_y - 70 * scale, x + 14 * scale, base_y], fill=(112, 72, 48, 255))
    for i, (w, y0, y1) in enumerate([(105, 55, 175), (86, 125, 245), (64, 195, 310)]):
        col = col_dark if i % 2 == 0 else col_light
        d.polygon([(x - w * scale, base_y - y0 * scale), (x + w * scale, base_y - y0 * scale), (x, base_y - y1 * scale)], fill=col)


def draw_flower(d: ImageDraw.ImageDraw, x: float, y: float, r: float, petal_col) -> None:
    d.line([(x, y), (x, y + r * 2.2)], fill=(76, 146, 72, 255), width=3)
    for k in range(5):
        a = k * 2 * math.pi / 5
        px, py = x + math.cos(a) * r, y + math.sin(a) * r
        d.ellipse([px - r * 0.65, py - r * 0.65, px + r * 0.65, py + r * 0.65], fill=petal_col)
    d.ellipse([x - r * 0.55, y - r * 0.55, x + r * 0.55, y + r * 0.55], fill=(255, 214, 74, 255))


def build_bg_01_hien_nha() -> None:
    w, h = 1920, 1080
    img = sky_gradient(w, h, (132, 206, 242), (255, 244, 204))
    d = ImageDraw.Draw(img, "RGBA")

    # Morning sun & soft glow on upper right
    d.ellipse([1480, 50, 1720, 290], fill=(255, 246, 180, 110))
    d.ellipse([1525, 95, 1675, 245], fill=(255, 242, 146, 255))
    draw_cloud(d, 560, 145, 1.15)
    draw_cloud(d, 1120, 190, 0.95)
    draw_cloud(d, 1420, 125, 0.75)

    # Distant rolling hills
    d.ellipse([-220, 470, 1240, 920], fill=(144, 198, 142, 255))
    d.ellipse([680, 440, 2180, 920], fill=(122, 182, 126, 255))

    # Distant pines on right signaling forest ahead
    for px, ps in [(1360, 0.85), (1510, 1.05), (1665, 1.22), (1815, 1.35)]:
        draw_pine(d, px, 690, ps, (64, 124, 84, 255), (82, 146, 96, 255))

    # Wooden picket fence across middle ground
    for fx in range(620, 1920, 68):
        d.rounded_rectangle([fx, 595, fx + 24, 720], radius=8, fill=(238, 212, 172, 255), outline=(142, 98, 64, 255), width=3)
    d.rectangle([610, 628, 1920, 644], fill=(226, 196, 154, 255), outline=(142, 98, 64, 255), width=2)
    d.rectangle([610, 682, 1920, 698], fill=(226, 196, 154, 255), outline=(142, 98, 64, 255), width=2)

    # Green meadow ground
    d.rectangle([0, 690, 1920, 1080], fill=(134, 198, 104, 255))
    d.ellipse([-120, 790, 1980, 1220], fill=(116, 184, 88, 255))

    # Cozy Storybook Cottage on the left (x: 40..660)
    # Chimney
    d.rectangle([485, 155, 555, 315], fill=(184, 106, 86, 255), outline=INK, width=4)
    d.rounded_rectangle([475, 142, 565, 166], radius=6, fill=(154, 82, 66, 255), outline=INK, width=4)
    # Cottage walls
    d.rounded_rectangle([55, 310, 615, 760], radius=14, fill=(255, 240, 212, 255), outline=INK, width=5)
    # Decorative timber beams
    for bx in (65, 325, 595):
        d.rectangle([bx, 315, bx + 16, 755], fill=(136, 84, 54, 255))
    d.rectangle([60, 515, 610, 531], fill=(136, 84, 54, 255))
    # Warm red-tile gable roof
    d.polygon([(15, 335), (335, 138), (655, 335)], fill=(202, 74, 62, 255), outline=INK, width=5)
    d.polygon([(45, 335), (335, 162), (625, 335)], fill=(222, 92, 76, 255))
    # Cottage arched wooden door
    d.rounded_rectangle([185, 465, 325, 755], radius=62, fill=(158, 96, 56, 255), outline=INK, width=5)
    d.ellipse([292, 612, 310, 630], fill=GOLD, outline=INK, width=3)
    # Sunny cottage window with flower box
    d.rounded_rectangle([395, 435, 545, 575], radius=16, fill=(156, 224, 246, 255), outline=INK, width=5)
    d.line([(470, 438), (470, 572)], fill=(255, 246, 226, 255), width=7)
    d.line([(398, 505), (542, 505)], fill=(255, 246, 226, 255), width=7)
    d.rounded_rectangle([382, 570, 558, 604], radius=8, fill=(172, 102, 64, 255), outline=INK, width=4)
    for fx in (410, 448, 488, 528):
        draw_flower(d, fx, 562, 10, (244, 96, 108, 255))
    # Stone porch steps
    d.rounded_rectangle([130, 748, 635, 784], radius=10, fill=(214, 198, 178, 255), outline=INK, width=4)

    # Golden winding dirt footpath where characters stand & walk (y ~ 830..985, foot anchor y ~ 905)
    d.polygon(
        [(120, 825), (1920, 815), (1920, 995), (90, 985)],
        fill=(242, 208, 152, 255),
    )
    d.line([(90, 825), (1920, 815)], fill=(208, 168, 112, 255), width=5)
    d.line([(90, 985), (1920, 995)], fill=(196, 156, 102, 255), width=6)
    for px, py, pr in [(460, 885, 18), (820, 935, 22), (1180, 870, 16), (1540, 925, 24)]:
        d.ellipse([px - pr, py - 5, px + pr, py + 5], fill=(224, 186, 128, 255))

    # Foreground bushes & flowers framing bottom corners
    for bx, by, rx, ry in [(80, 1045, 140, 68), (220, 1065, 110, 52), (1760, 1045, 165, 74), (1600, 1068, 120, 52)]:
        d.ellipse([bx - rx, by - ry, bx + rx, by + ry], fill=(74, 148, 72, 255), outline=INK, width=4)
    for fx, fy, col in [(740, 775, (255, 122, 134, 255)), (960, 790, (255, 248, 240, 255)), (1280, 780, (255, 186, 76, 255)), (1680, 1015, (255, 122, 134, 255))]:
        draw_flower(d, fx, fy, 12, col)

    img.save(BGS / "01_hien_nha.png", "PNG")


def build_bg_02_bia_rung() -> None:
    w, h = 1920, 1080
    img = sky_gradient(w, h, (118, 198, 196), (236, 244, 192))
    d = ImageDraw.Draw(img, "RGBA")

    # Background misty trees
    for tx in range(80, 1900, 165):
        d.rectangle([tx - 16, 220, tx + 16, 720], fill=(134, 168, 142, 190))
        d.ellipse([tx - 115, 60, tx + 115, 340], fill=(116, 174, 134, 210))

    # Warm diagonal sunbeams filtering through canopy
    beam_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(beam_layer, "RGBA")
    for x0, bw in [(280, 150), (740, 190), (1240, 140)]:
        bd.polygon([(x0, 0), (x0 + bw, 0), (x0 + bw + 260, 860), (x0 + 210, 860)], fill=(255, 248, 186, 52))
    beam_layer = beam_layer.filter(ImageFilter.GaussianBlur(radius=14))
    img = Image.alpha_composite(img, beam_layer)
    d = ImageDraw.Draw(img, "RGBA")

    # Midground forest floor & lush hills
    d.ellipse([-200, 560, 1400, 940], fill=(104, 174, 92, 255))
    d.ellipse([680, 545, 2150, 940], fill=(82, 154, 84, 255))

    # Large storybook oak trunks & leafy canopy (darker on far right to hint deep woods)
    trees = [
        (140, 740, 44, (124, 78, 50, 255), (72, 148, 78, 255)),
        (560, 720, 36, (132, 84, 54, 255), (84, 162, 84, 255)),
        (1140, 725, 38, (118, 74, 48, 255), (68, 142, 76, 255)),
        (1580, 735, 46, (94, 58, 42, 255), (48, 112, 66, 255)),
        (1830, 755, 56, (76, 46, 36, 255), (36, 90, 56, 255)),
    ]
    for tx, ty, tw, trunk_c, leaf_c in trees:
        d.polygon([(tx - tw * 1.35, ty), (tx - tw, 120), (tx + tw, 120), (tx + tw * 1.35, ty)], fill=trunk_c, outline=INK, width=4)
        for dx, dy, rx, ry in [(-95, 115, 130, 95), (95, 125, 130, 95), (0, 65, 165, 115)]:
            d.ellipse([tx + dx - rx, dy - ry, tx + dx + rx, dy + ry], fill=leaf_c, outline=INK, width=4)

    # Meadow & golden forest trail (foot anchor y ~ 905)
    d.rectangle([0, 735, 1920, 1080], fill=(96, 168, 78, 255))
    d.polygon([(0, 825), (1920, 818), (1920, 992), (0, 988)], fill=(236, 198, 140, 255))
    d.line([(0, 825), (1920, 818)], fill=(196, 156, 102, 255), width=5)
    d.line([(0, 988), (1920, 992)], fill=(182, 142, 92, 255), width=6)

    # Cute red-cap fairy-tale mushrooms & wildflowers along trail
    for mx, my in [(340, 795), (1390, 800)]:
        d.rounded_rectangle([mx - 8, my - 22, mx + 8, my + 4], radius=5, fill=CREAM, outline=INK, width=3)
        d.pieslice([mx - 24, my - 42, mx + 24, my - 6], 180, 360, fill=(224, 58, 58, 255), outline=INK, width=3)
        d.ellipse([mx - 11, my - 34, mx - 3, my - 26], fill=CREAM)
        d.ellipse([mx + 4, my - 31, mx + 11, my - 24], fill=CREAM)

    for fx, fy, col in [
        (240, 785, (255, 214, 76, 255)),
        (690, 792, (255, 134, 152, 255)),
        (980, 782, (255, 248, 236, 255)),
        (1260, 790, (255, 204, 72, 255)),
        (460, 1020, (255, 214, 76, 255)),
        (1490, 1025, (255, 134, 152, 255)),
    ]:
        draw_flower(d, fx, fy, 12, col)

    # Foreground bushes
    for bx, by, rx, ry, col in [
        (95, 1050, 155, 72, (58, 132, 64, 255)),
        (1810, 1045, 175, 82, (38, 96, 54, 255)),
    ]:
        d.ellipse([bx - rx, by - ry, bx + rx, by + ry], fill=col, outline=INK, width=4)

    img.save(BGS / "02_bia_rung.png", "PNG")


# ───────────────────────── 7. Gentle Fairy-Tale BGM ─────────────────────────


def build_bgm() -> None:
    """Synthesize a clean 16-second loopable 48kHz stereo music-box / harp melody."""
    sr = 48000
    beat = 0.5  # 120 BPM gentle eighth/quarter pulse -> 32 notes = 16.0s loop
    # Warm C-major / A-minor pentatonic fairy-tale motif (Hz)
    notes = [
        523.25, 659.25, 783.99, 659.25,  # C5 E5 G5 E5
        587.33, 698.46, 880.00, 783.99,  # D5 F5 A5 G5
        659.25, 523.25, 587.33, 493.88,  # E5 C5 D5 B4
        523.25, 392.00, 440.00, 392.00,  # C5 G4 A4 G4
        523.25, 659.25, 783.99, 1046.50, # C5 E5 G5 C6
        880.00, 783.99, 698.46, 659.25,  # A5 G5 F5 E5
        587.33, 659.25, 523.25, 493.88,  # D5 E5 C5 B4
        523.25, 392.00, 523.25, 0.0,     # C5 G4 C5 rest
    ]
    bass_roots = [130.81, 146.83, 164.81, 196.00, 130.81, 174.61, 146.83, 130.81]  # per 2s bar

    total = int(len(notes) * beat * sr)
    left = np.zeros(total, dtype=np.float64)
    right = np.zeros(total, dtype=np.float64)

    for idx, freq in enumerate(notes):
        if freq <= 0:
            continue
        s0 = int(idx * beat * sr)
        dur = min(int(1.35 * beat * sr), total - s0)
        t = np.arange(dur, dtype=np.float64) / sr
        env = np.minimum(1.0, t / 0.012) * np.exp(-3.4 * t)
        # Music-box / harp harmonics
        sig = 0.72 * np.sin(2 * math.pi * freq * t) + 0.22 * np.sin(2 * math.pi * 2 * freq * t) * np.exp(-5.0 * t)
        pan = 0.5 + 0.16 * math.sin(idx * 0.9)
        left[s0 : s0 + dur] += sig * env * (1.0 - pan * 0.35) * 0.16
        right[s0 : s0 + dur] += sig * env * (0.65 + pan * 0.35) * 0.16

    for b_idx, bf in enumerate(bass_roots):
        s0 = int(b_idx * 4 * beat * sr)
        dur = min(int(4 * beat * sr), total - s0)
        t = np.arange(dur, dtype=np.float64) / sr
        env = np.sin(math.pi * t / (4 * beat)) ** 0.7
        pad = 0.075 * np.sin(2 * math.pi * bf * t) + 0.04 * np.sin(2 * math.pi * bf * 1.5 * t)
        left[s0 : s0 + dur] += pad * env
        right[s0 : s0 + dur] += pad * env

    stereo = np.stack([left, right], axis=1)
    pcm = np.clip(np.rint(stereo * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(BGM_DIR / "bgm_vui_tuoi.wav"), "wb") as wf:
        wf.setparams((2, 2, sr, total, "NONE", "not compressed"))
        wf.writeframes(pcm.tobytes())


if __name__ == "__main__":
    ensure_dirs()
    build_motions()
    build_khan_do()
    build_me()
    build_butterfly()
    build_bg_01_hien_nha()
    build_bg_02_bia_rung()
    build_bgm()
    print("OK: Generated motions.json, rigs (khan_do, me, buom), backgrounds (01, 02), and BGM.")
