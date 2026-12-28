"""Estimate affected source-time ranges. Advisory only, never splices encoded frames."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def assets(tree, base, seen):
    """Follow local media and rig/motion JSON. Only use with trusted projects."""
    if isinstance(tree, dict):
        for value in tree.values():
            assets(value, base, seen)
    elif isinstance(tree, list):
        for value in tree:
            assets(value, base, seen)
    elif isinstance(tree, str) and tree.lower().endswith((
        ".jpg", ".jpeg", ".png", ".json", ".srt", ".mp4", ".mov", ".m4v", ".wav", ".mp3"
    )):
        path = (base / tree).resolve()
        if path.is_file() and str(path) not in seen:
            h = hashlib.sha256()
            with path.open("rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            seen[str(path)] = h.hexdigest()
            if path.suffix.lower() == ".json":
                assets(json.loads(path.read_text(encoding="utf-8-sig")), path.parent, seen)


def snapshot(path, report):
    project = json.loads(path.read_text(encoding="utf-8-sig"))
    project.pop("output", None)
    clips = project.get("audio", {}).pop("clips", [])
    for clip in clips:
        if set(clip) - {"file", "actor_id", "start", "visemes"}:
            project["extra_clip_options"] = clips
    # Keep every scene setting except timing and overlap in the global fingerprint.
    scenes = []
    for spec, slot in zip(project["scenes"], report["scenes"], strict=True):
        spec.pop("duration", None)
        transition = spec.pop("transition_in", None)
        scenes.append([slot["start_s"], slot["end_s"], digest(transition)])
    media = {}
    assets(project, path.parent, media)
    lines = [[r["start_us"] / 1e6, r["end_us"] / 1e6, r["actor"], r["key"]]
             for r in report["cache"]["records"]]
    jump = report.get("jump_cut") or {}
    return dict(config=digest([project, media]), scenes=scenes, lines=lines,
                removed=jump.get("removed", []),
                end=max(scenes[-1][1], report["duration_s"] + jump.get("removed_s", 0),
                        max((line[1] for line in lines), default=0)))


def changes(old, new):
    end = max((old or {}).get("end", 0), new["end"])
    if not old or old["config"] != new["config"] or old["removed"] != new["removed"]:
        return [[0, end]]
    ranges = []
    for field in ("scenes", "lines"):
        a, b = old[field], new[field]
        for i in range(max(len(a), len(b))):
            if i < min(len(a), len(b)) and a[i] == b[i]:
                continue
            # Each slot starts at the first frame of transition_in.
            for items in (a, b):
                if i < len(items):
                    start, stop = items[i][:2]
                    if field == "scenes" and i == len(items) - 1:
                        stop = end  # held last frame
                    ranges.append([start, stop])
    if old["end"] != new["end"]:
        ranges.append([min(old["end"], new["end"]), end])
    merged = []
    for start, stop in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], stop)
        else:
            merged.append([start, stop])
    return merged


def assess(exe, path, cache, previous=None):
    p = subprocess.run([str(exe), "dry-run", str(path), "--backend", "cpu",
                        "--cache", str(cache), "--json"], capture_output=True)
    data = json.loads(p.stdout)
    if not data["ok"]:
        raise ValueError(data)
    report = data["report"]
    current = snapshot(path, report)
    return dict(snapshot=current, dirty_source_s=changes(previous, current),
                hits=report["cache"]["hits"], misses=report["cache"]["misses"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("timeline", type=Path)
    parser.add_argument("--nzm", type=Path, default=Path("nzm.exe"))
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    prev = json.loads(args.previous.read_text(encoding="utf-8-sig"))["snapshot"] if args.previous else None
    print(json.dumps(assess(args.nzm.resolve(), args.timeline, args.cache, prev), indent=2))
