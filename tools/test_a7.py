"""Integration check on the portable A7 examples. Python 3.10+, no packages."""
import json
import shutil
import sys
import tempfile
import wave
from pathlib import Path

from impact_a7 import assess


def test_edits(exe, root):
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        src = root / "examples/bong"
        shutil.copytree(src / "a6", d / "a6")
        shutil.copy2(src / "meadow.png", d)
        path = d / "story.json"
        story = json.loads((src / "story-a7-1.json").read_text(encoding="utf-8"))
        # No text changes in this probe. Editing captions also invalidates the picture.
        del story["captions"]
        story["video"].update(width=640, height=360)
        audio = story["audio"]
        audio["jump_cut"] = True
        history = {}

        def check(label, misses):
            path.write_text(json.dumps(story), encoding="utf-8")
            prev = list(history.values())[-1]["snapshot"] if history else None
            r = assess(exe, path, d / "cache", prev)
            history[label] = r
            assert (r["hits"], r["misses"]) == (7 - misses, misses), r
            print(label, r["hits"], r["misses"], r["dirty_source_s"], r["snapshot"]["removed"])
            return r

        first = check("initial", 7)
        assert check("unchanged", 0)["dirty_source_s"] == []
        clip = audio["clips"][3]
        # Replace the fourth line with another recording padded to exactly 13,056 samples.
        with wave.open(str(d / "a6/say1.wav"), "rb") as f, wave.open(str(d / "same.wav"), "wb") as w:
            w.setparams(f.getparams())
            w.writeframes(f.readframes(f.getnframes()) + bytes(2 * (13056 - f.getnframes())))
        clip.update(file="same.wav", visemes="a6/say1.json")
        same = check("same_length", 1)
        assert same["snapshot"]["lines"][3][:2] == first["snapshot"]["lines"][3][:2]
        clip.update(file="a6/say7.wav", visemes="a6/say7.json")
        audio["clips"][4]["start"] += 0.39
        longer = check("longer", 1)
        assert longer["snapshot"]["removed"] != same["snapshot"]["removed"]
        assert longer["dirty_source_s"] == [[0, 10.4]]
        audio["jump_cut"] = False
        check("uncut", 0)
        audio["clips"][4]["start"] = 5.2
        moved = check("moved", 0)
        assert moved["dirty_source_s"] == [[5.2, longer["snapshot"]["lines"][4][1]]]
        story["scenes"][1]["transition_in"]["duration"] = 0.3
        assert check("overlap", 0)["dirty_source_s"] == [[4.8, 10.7]]
        story["animation"]["actors"][0]["path"][0][1] += 10
        assert check("path", 0)["dirty_source_s"] == [[0, 10.7]]
        return history


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    test_edits(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else root / "nzm.exe", root)
