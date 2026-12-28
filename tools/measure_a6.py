"""Measure A6 demo contacts and shoulder/elbow coverage on decoded 1080p frames.
Run with Python, av, numpy and Pillow from the unzipped directory.
"""
import json
import math
import sys
from pathlib import Path

import av
import numpy as np
from PIL import Image

root = Path(__file__).resolve().parents[1]
folder = root / "examples/bong"
spec = json.loads((folder / "story-a6.json").read_text(encoding="utf8"))

video = Path(sys.argv[1]) if len(sys.argv)>1 else root / "preview/Bong-A6.mp4"
intervals = []
waves = []
for actor in spec["animation"]["actors"]:
    file = folder / actor["rig"]
    rig = json.loads(file.read_text(encoding="utf8"))
    sk = rig["skeleton"]
    bones = {b["id"]: b for b in sk["bones"]}
    library = json.loads((file.parent / sk["library"]).read_text(encoding="utf8"))["actions"]
    # Confirm a solid disk around each attachment on BOTH source layers.
    for joint in ("armR","armL","handR","handL"):
        bone=bones[joint]
        parent=bones[bone["parent"]]
        for layer,delta in [(bone,[0,0]),(parent,bone["at"])]:
            alpha=np.asarray(Image.open(file.parent / layer["image"]).convert("RGBA"))[:,:,3]
            x,y=np.add(layer["pivot"],delta)
            yy,xx=np.ogrid[:alpha.shape[0],:alpha.shape[1]]
            assert np.all(alpha[(xx-x)**2+(yy-y)**2<=6**2]==255), (joint,layer["id"])
    for action in actor["actions"]:
        clip = library[action["name"]]
        start = action["start"]
        if action["name"] == "wave":
            waves.append((actor, rig, bones, action, clip))
        while start < action["end"] - 1e-6:
            for pin in clip.get("contacts",[]):
                t = start+pin["start"]
                x = np.interp(t,*zip(*[(k[0],k[1]) for k in actor["path"]]))
                side = pin["bone"][-1]
                # In this exercise the hips are symmetric. Running feet land 36 px ahead.
                offset = bones["leg"+side]["at"][0] + (36 if action["name"]=="run" else 0)
                center = x + offset * (-1 if actor["facing"]=="left" else 1)
                intervals.append(dict(actor=actor["id"],action=action["name"],side=side,
                    start=round(t,5),end=round(start+pin["end"],5),x=round(center),points=[]))
            if not clip.get("repeat"): break
            start += clip["duration"]

def joints(t,actor,rig,bones,action,clip):
    # Independent forward calculation in rest-space for both arm chains.
    pose={}
    for name in ["root","chest","armL","handL","armR","handR"]:
        b=bones[name]
        keys=clip["tracks"][name]
        a,dx,dy=[np.interp(t-action["start"],[r[0] for r in keys],[r[j] for r in keys]) for j in (1,2,3)]
        ox,oy,angle=pose.get(b.get("parent"),(0,0,0))
        dx+=b["at"][0]; dy+=b["at"][1]
        x=ox+math.cos(angle)*dx-math.sin(angle)*dy
        y=oy+math.sin(angle)*dx+math.cos(angle)*dy
        pose[name]=(x,y,angle+math.radians(a))
        if name.startswith(("hand","arm")):
            ax=np.interp(t,*zip(*[(k[0],k[1]) for k in actor["path"]]))
            yield name,round(ax+(x-rig["anchor"][0])*(-1 if actor["facing"]=="left" else 1)),round(900+y-rig["anchor"][1])

coverage = []
with av.open(str(video)) as movie:
    assert movie.streams.video[0].average_rate == 30
    for index,frame in enumerate(movie.decode(video=0)):
        t=index/30
        assert abs(frame.time-t)<.001
        img=frame.to_ndarray(format="rgb24")
        for actor,rig,bones,action,clip in waves:
            if action["start"]<=t<action["end"]:
                for name,x,y in joints(t,actor,rig,bones,action,clip):
                    region=np.s_[y-6:y+7,x-6:x+7]
                    # Compare the joint's center to the actual RGBA sprite, not to the park.
                    # A white paw and white flowers have almost identical colors.
                    b=bones[name]
                    px,py=b["pivot"]
                    with Image.open(folder/"a6"/b["image"]) as layer:
                        expected=np.array(layer.convert("RGB").getpixel((px,py)),dtype=np.int16)
                    diff=np.abs(img[region]-expected).max(axis=2)
                    coverage.append(float((diff<35).mean()))
        for entry in intervals:
            if not entry["start"]<=t<entry["end"]: continue
            center=entry["x"]
            # Colored sole patch, 9 px above the floor.
            r,g,b=img[864:910,center-19:center+19].transpose(2,0,1)
            mask=(b>177)&(g<115)&(r<189)&(r>78 if entry["side"]=="R" else r<70)
            ys,xs=np.where(mask)
            assert len(xs)>50, (index,entry["side"],len(xs))
            entry["points"].append([round(float(xs.mean()+center-19),3),round(float(ys.mean()+864),3)])
    assert index+1 == 492
for e in intervals:
    p=np.array(e["points"])
    assert len(p)>=7
    e["drift_px"]=round(float(np.linalg.norm(p-p[0],axis=1).max()),3)
    print(e["actor"],e["action"],e["side"],e["start"],len(p),e["drift_px"])
worst=max(e["drift_px"] for e in intervals)
print("Max drift (px)",worst,"joint samples",len(coverage),"minimum joint color match",min(coverage))
assert worst<=3 and min(coverage)>.9
if len(sys.argv)>2:
    Path(sys.argv[2]).write_text(json.dumps(dict(intervals=intervals,joint_samples=len(coverage),min_coverage=min(coverage)),indent=2),encoding="utf8")

