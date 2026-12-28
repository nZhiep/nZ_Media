"""Optional re-alignment of the original Mai visemes to the new dry takes."""
import sys
from pathlib import Path
import json
import numpy as np
import voice_a9 as voice
from viseme_piper import match

def align(base):
    p=voice.load(base/"voices.json")
    lines=voice.load(base.parent/"lines.json")
    cache=base/".nzm-cache"/voice.VERSION
    _,jobs,_,_=voice.plan(p,base,cache)
    for line,(actor,path,start,params,target,job),info in zip(lines,jobs,p["lines"],strict=True):
        if info["text"]!=line["line"]:
            raise ValueError("Cần dùng đúng văn bản đã căn âm vị")
        ref=voice.read_clip(base.parent/line["file"])
        y,_,_=voice.voice_clip(path,params,cache,target,bool(job))
        warp=match(ref,voice.RATE,y,voice.RATE)
        marks=[]
        for m in line["marks"]:
            a,b=warp(m['start']),warp(m['end'])
            if b-a>=.025:
                marks.append(dict(start=a,end=b,shape=m["shape"]))
        # Fill gaps between known phones with energy-based mouth shapes.
        rms=np.array([np.sqrt(np.mean(buf**2)) for buf in np.array_split(y,max(1,round(len(y)/voice.RATE*40)))])
        threshold=max(.012,np.percentile(rms,90)*.14)
        events=[]
        for j,r in enumerate(rms):
            a,b=line["duration"]*j/len(rms),line["duration"]*(j+1)/len(rms)
            shape=next((m["shape"] for m in marks if m["start"]<=(a+b)/2<m["end"]),None)
            if r<threshold: shape="closed"
            if not shape:shape="open" if r>threshold*5 else "half"
            if events and events[-1]["shape"]==shape:events[-1]["end"]=b
            else:events.append(dict(start=a,end=b,shape=shape))
        line["marks"]=events
    voice.atomic(base/"lines.json",json.dumps(lines,ensure_ascii=False,indent=2).encode())

if __name__=="__main__":
    align(Path(sys.argv[1]).resolve())
