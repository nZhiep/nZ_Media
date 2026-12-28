"""Exercise NZM film from the release folder. Only writes to a temporary directory."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import wave


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")


def checksum(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_native(exe):
    examples = Path(__file__).resolve().parents[1] / "examples/bong"
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        film = dict(version=1, output="result.mp4", shots=["a.json", "b.json"])
        spec = d / "film.json"
        cache = d / "cache"
        for tag, image in (("a", "meadow.png"), ("b", "a6/park.png")):
            shutil.copy2(examples / image, d / (tag + ".png"))
            save(d / (tag + ".json"), dict(video=dict(width=640, height=360, fps=30),
                                             scenes=[dict(image=tag + ".png", duration=2)]))

        def run(name, counts):
            save(spec, film)
            args = [exe, "film", spec, "--cache", cache, "--backend", "cpu", "--json"]
            p = subprocess.run(args, capture_output=True, timeout=60)
            result = json.loads(p.stdout)
            if counts is None:
                assert p.returncode == 1 and result["ok"] is False, result
                return
            assert p.returncode == 0, result
            rep = result["report"]
            assert (rep["hits"], rep["misses"]) == counts, result
            assert rep["frames"] == [60, 60], result
            results[name] = rep

        run("cold", (0, 2))
        run("warm", (2, 0))
        shutil.copy2(examples / "a6/park.png", d / "a.png")
        run("change_pixels", (1, 1))
        film["audio"] = "mix.wav"
        for length in [3, 4, 5]:
            with wave.open(str(d / "mix.wav"), "wb") as f:
                f.setparams((1, 2, 48000, 0, "NONE", ""))
                f.writeframes(bytes(length * 96000))
            if length < 5:
                run("audio_" + str(length), (2, 0))
            else:
                original = checksum(d / "result.mp4")
                run("too_long", None)
                assert checksum(d / "result.mp4") == original
        del film["audio"]
        for file in (cache / "shots-v1").glob("*.mp4"):
            file.write_bytes(b"bad")
        run("repair", (0, 2))
        original = checksum(d / "result.mp4")
        film["shots"] = ["result.mp4"]
        run("self", None)
        film["shots"] = []
        run("empty", None)
        film["shots"] = ["b.json", "absent.mp4"]
        run("missing", None)
        assert checksum(d / "result.mp4") == original
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--nzm", type=Path, default=Path("nzm.exe"))
    print(json.dumps(test_native(parser.parse_args().nzm.resolve()), indent=2))
