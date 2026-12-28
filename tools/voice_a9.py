"""A9 character voice processing. The timebase is fixed to the original dialogue."""
from pathlib import Path
import argparse
import hashlib
import io
import json
import math
import os
import sys
import tempfile
import wave
import warnings
import numpy as np

RATE = 48000
WORK = 24000
VERSION = "a9-1"
# Name, semitones, formant multiplier, pitch range, air.
VOICES = {
    "goc": ("Giọng gốc", 0, 1, 1, 1),
    "be-gai": ("Bé gái", 3.6, 1.135, 1.06, 1.03),
    "be-trai": ("Bé trai", 1.1, 1.07, 1.04, .94),
    "nu-tre": ("Nữ trẻ", 1.7, 1.065, 1.03, 1.02),
    "nu-am": ("Nữ ấm", -1.65, .965, .98, 1.04),
    "nam": ("Nam", -4.7, .86, 1, .96),
    "nam-tram": ("Nam trầm", -6.3, .81, .95, .98),
    "nguoi-gia": ("Người lớn tuổi", -2.7, .93, .91, 1.32),
    "ti-hon": ("Tí hon", 5.6, 1.21, 1.14, .94),
    "robot": ("Rô-bốt", -.5, .97, .22, .52),
}
# Additional shift, range, breath, loudness, pitch contour, level contour (dB).
EMOTIONS = {
    "goc": ("Tự nhiên", 0, 1, 1, 0, [0,0], [0,0]),
    "ngai-ngu": ("Ngái ngủ", -1.1, .85, 1.30, -1.7, [.5,.35,-.6,-1.2], [0,.5,-.4,-2]),
    "hot-hoang": ("Hốt hoảng", .85, 1.12, .98, .55, [1.1,1.5,-.7,.5,-1.1], [1.2,.9,-.4,.6,-1]),
    "voi": ("Vội vã", .45, 1.10, .96, .35, [.35,.95,-.4,.8,-.4], [0,1,-.4,.7,-.3]),
    "vui": ("Vui vẻ", .6, 1.12, 1, .15, [.2,.8,-.3,.8,.2], [0,.7,0,.6,-.4]),
    "ngac-nhien": ("Ngạc nhiên", .65, 1.14, 1, .25, [.35,1.2,-.65,.1,1.6], [1,.5,-.2,.2,.6]),
    "tho-phao": ("Thở phào", -.5, .94, 1.22, -.25, [.7,.6,-.2,-.6,-1.3], [.6,.9,-.2,-.8,-1.4]),
    "diu-dang": ("Dịu dàng", -.45, .96, 1.12, -.75, [0,.5,.2,-.5], [0,.35,0,-1]),
}
LIMITS = {"pitch":(-5,5,0), "formant":(.85,1.15,1), "range":(.65,1.4,1),
          "breath":(.65,1.5,1), "gain_db":(-12,6,0), "intensity":(0,1.5,1)}


def ensure(ok, msg):
    if not ok:
        raise ValueError(msg)


def number(value, low, high, label):
    ensure(type(value) in (float,int) and math.isfinite(value) and low <= value <= high,
           f"{label} phải từ {low} đến {high}")
    return float(value)


def keys(obj, allowed, label):
    ensure(isinstance(obj,dict), f"{label} cần là đối tượng JSON")
    extra = set(obj)-set(allowed)
    ensure(not extra, f"{label} có thuộc tính lạ {', '.join(sorted(extra))}")


def params(actor, line):
    opt = {**actor, **line}
    voice, emotion = opt.get("voice","goc"), opt.get("emotion","goc")
    ensure(voice in VOICES, f"Không có giọng {voice}")
    ensure(emotion in EMOTIONS, f"Không có cảm xúc {emotion}")
    p = dict(voice=voice, emotion=emotion)
    for k,(a,b,default) in LIMITS.items():
        p[k]=number(opt.get(k, default),a,b,k)
    marks = line.get("emphasis",[])
    ensure(isinstance(marks,list) and len(marks)<=100,"emphasis cần danh sách tối đa 100 điểm")
    p["emphasis"]=[]
    for m in marks:
        keys(m,["at","duration","pitch","gain_db"],"emphasis")
        p["emphasis"].append(dict(at=number(m["at"],0,300,"at"),
            duration=number(m.get("duration",.25),.04,5,"duration"),
            pitch=number(m.get("pitch",.85),-3,3,"pitch"),
            gain_db=number(m.get("gain_db",1.5),-4,5,"gain_db")))
    return p


def wav_bytes(y):
    data=io.BytesIO()
    with wave.open(data,"wb") as w:
        w.setparams((y.shape[1] if y.ndim==2 else 1,2,RATE,0,"NONE",""))
        w.writeframes(np.rint(np.clip(y,-1,1)*32767).astype('<i2').tobytes())
    return data.getvalue()


def atomic(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(dir=path.parent, prefix=".voice-", suffix=".tmp")
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(data)
        os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)


def read_clip(path, stereo=False):
    ensure(path.is_file(),f"Thiếu tệp {path}")
    if path.suffix.lower()==".wav":
        with wave.open(str(path),"rb") as w:
            rate=w.getframerate()
            ensure(w.getsampwidth()==2 and w.getnchannels() in (1,2),f"Cần WAV PCM16 mono hoặc stereo ở {path.name}")
            ensure(0<w.getnframes()<=rate*(1800 if stereo else 300),"Độ dài WAV không hợp lệ")
            n=w.getnframes()
            x=np.frombuffer(w.readframes(n),'<i2').reshape(-1,w.getnchannels()).astype(np.float32)/32768
            ensure(len(x)==n, "Dữ liệu WAV bị thiếu")
    else:
        ensure(path.suffix.lower()==".mp3", "Chỉ nhận WAV PCM16 hoặc MP3")
        import miniaudio
        decoded=miniaudio.decode(path.read_bytes(),output_format=miniaudio.SampleFormat.SIGNED16,
                                nchannels=2 if stereo else 1,sample_rate=RATE)
        rate=RATE
        x=np.asarray(decoded.samples,dtype=np.float32).reshape(-1,decoded.nchannels)/32768
    if not stereo:
        x=x.mean(axis=1,keepdims=True)
    if rate!=RATE:
        pos=np.arange(round(len(x)*RATE/rate))*rate/RATE
        x=np.stack([np.interp(pos,np.arange(len(x)),col) for col in x.T],axis=1).astype(np.float32)
    return x if stereo else x[:,0]


def curve(t, values):
    knots=np.linspace(0,1,len(values))
    return np.interp(t,knots,values)


def perform(x, p):
    """WORLD speech conversion. Do not shift music or change any sample boundaries."""
    _,pitch,formant,spread,air=VOICES[p["voice"]]
    _,add,scale,flow,gain,pitches,levels=EMOTIONS[p["emotion"]]
    w=p["intensity"]
    pitch+=p["pitch"]+add*w
    spread*=p["range"]*(1+(scale-1)*w)
    air*=p["breath"]*(1+(flow-1)*w)
    formant*=p["formant"]
    for m in p["emphasis"]:
        ensure(m["at"]<len(x)/RATE,"Điểm nhấn nằm ngoài câu")
    if np.max(np.abs(x))<1e-6:
        return np.zeros_like(x)
    if not (pitch or spread!=1 or air!=1 or formant!=1 or p["emphasis"] or (w and p["emotion"]!="goc")):
        return x*10**(p["gain_db"]/20)
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore",message="pkg_resources is deprecated.*")
        import pyworld as pw
    # A little zero padding keeps WORLD away from the clip boundaries.
    pad=1200
    samples=np.pad(x[::2].astype(np.float64),(pad,pad))
    f0,t=pw.harvest(samples,WORK,f0_floor=65,f0_ceil=550,frame_period=5.)
    f0=pw.stonemask(samples,f0,t,WORK)
    env=pw.cheaptrick(samples,f0,t,WORK)
    noise=pw.d4c(samples,f0,t,WORK)
    time=t-pad/WORK
    norm=time*RATE/len(x)
    semitones=pitch+w*curve(norm,pitches)
    level=p["gain_db"]+w*(gain+curve(norm,levels))
    for m in p["emphasis"]:
        bell=np.exp(-.5*((time-m["at"])/(.39*m["duration"]))**2)
        semitones+=m["pitch"]*bell
        level+=m["gain_db"]*bell
    voiced=f0>0
    if voiced.any():
        log=np.log(f0[voiced])
        mid=np.median(log)
        # Preserve the source syllable contour, adding smooth phrase-level changes.
        f0[voiced]=np.clip(np.exp(mid+(log-mid)*spread)*2**(semitones[voiced]/12),58,655)
    if formant!=1:
        bins=env.shape[1]
        indices=np.minimum(np.arange(bins)/formant,bins-1)
        lo=indices.astype(int)
        hi=np.minimum(lo+1,bins-1)
        env=np.ascontiguousarray(env[:,lo]+(env[:,hi]-env[:,lo])*(indices-lo))
    if air!=1:
        noise=np.clip(noise,1e-8,1.)**(1/air)
    z=pw.synthesize(f0,env,noise,WORK,frame_period=5.)
    z=np.interp(pad+np.arange(len(x))*.5,np.arange(len(z)),z)
    rms=lambda v: np.sqrt(np.mean(v*v))
    ensure(rms(z)>1e-9,"Bộ đổi giọng không tạo được tiếng")
    z*=rms(x)/rms(z)
    z*=10**(np.interp(np.arange(len(x))/RATE,time,level)/20)
    return z.astype(np.float32)


def hash_bytes(x):
    return hashlib.sha256(x).hexdigest()


def voice_clip(path, p, cache, target=None, tts=False):
    x=read_clip(path)
    if tts:
        x=adapt_take(x,target)
    ensure(0<len(x)<=RATE*300,"Câu trống hoặc quá 5 phút")
    settings=json.dumps([VERSION,p],sort_keys=True).encode()
    key=hash_bytes(settings+x.tobytes())
    file=cache/(key+".bin")
    try:
        data=file.read_bytes()
        if len(data)==64+4*len(x) and data[:64]==hash_bytes(key.encode()+data[64:]).encode():
            return np.frombuffer(data[64:],"<f4"),True,key
    except FileNotFoundError:
        pass
    y=perform(x,p)
    ensure(np.isfinite(y).all(),"Mẫu âm thanh không hợp lệ")
    raw=y.astype("<f4").tobytes()
    atomic(file,hash_bytes(key.encode()+raw).encode()+raw)
    return y,False,key


# The manifest never selects an executable. Only the installed local engine or
# paths explicitly configured in the user's environment are used.
HERE=Path(__file__).resolve().parent
DOC_VOICES=json.loads((HERE/"docviet_voices.json").read_text(encoding="utf8"))
TONES={"goc":"Gốc","tram":"Trầm","ratram":"Rất trầm","cao":"Cao",
       "ratcao":"Rất cao","am":"Ấm áp","mami":"Ma mị"}


def locate_docviet():
    media_root=HERE.parent
    src=Path(os.environ.get("NZ_DOCVIET_DIR") or (media_root/"apps"/"nZ_vi_tts"))
    for py in (os.environ.get("NZ_DOCVIET_PYTHON"),
               media_root/".venv/Scripts/python.exe",
               media_root/"shared/py312/Scripts/python.exe",
               src/".venv/Scripts/python.exe"):
        if py and Path(py).is_file() and (src/"tts_engine.py").is_file():
            return str(py),str(src)
    raise RuntimeError("Giọng này cần Đọc Việt. Chọn giọng đã có sẵn hoặc đặt NZ_DOCVIET_DIR và NZ_DOCVIET_PYTHON.")


def request(actor,line):
    opt={**actor,**line}
    voice=opt.get("tts_voice","")
    tone=opt.get("tone","goc")
    ensure(tone in TONES,f"Sắc thái Đọc Việt không tồn tại {tone}")
    if not voice:
        ensure(tone=="goc","Chọn giọng Đọc Việt trước khi đổi sắc thái TTS")
        return None
    ensure(voice in DOC_VOICES,f"Không có giọng Đọc Việt {voice}")
    text=line.get("text","").strip()
    ensure(0<len(text)<=400,"Mỗi câu TTS cần 1–400 ký tự")
    return dict(voice=voice,tone=tone,text=text,speed=number(opt.get("speed",1),.6,1.6,"speed"))


def take_name(job):
    return hash_bytes(json.dumps(["dv-v1",job],sort_keys=True).encode())+".mp3"


def synthesize(tasks):
    import subprocess
    if not tasks:
        return
    py,src=locate_docviet()
    with tempfile.TemporaryDirectory() as tmp:
        jobs=[dict(job,output=str(Path(tmp)/path.name)) for path,job in tasks.items()]
        env=dict(os.environ,PYTHONUTF8="1",HF_HUB_OFFLINE="1")
        # A frozen Python app may have set a DLL directory for its own packages.
        frozen=sys.platform=="win32" and getattr(sys,"frozen",False)
        if frozen:
            import ctypes
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        try:
            p=subprocess.run([py,"-I","-B",str(HERE/"docviet_a9.py"),src],
                input=json.dumps(jobs).encode(),env=env,capture_output=True,timeout=600,
                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        finally:
            if frozen:
                ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)
        ensure(p.returncode==0,"Đọc Việt không đọc được câu. "+p.stderr.decode("utf8","replace")[-420:])
        for path,job in zip(tasks,jobs):
            atomic(path,Path(job["output"]).read_bytes())


def reads(project,base,cache):
    missing={}
    resolved=[]
    for i,line in enumerate(project["lines"],1):
        a=line["actor"]
        ensure(a in project["actors"],f"Câu {i} không có nhân vật {a}")
        job=request(project["actors"][a],line)
        record=(base/line["file"]).resolve() if line.get("file") else None
        if record:
            ensure(record.is_file(),f"Thiếu bản thu câu {i} ở {record}")
        if job:
            path=base/"takes"/take_name(job)
            if not path.is_file():
                path=cache/"docviet"/take_name(job)
                if not path.is_file():
                    missing[path]=job
            count=len(read_clip(record)) if record and line.get("fit",True) else None
        else:
            ensure(record is not None,f"Câu {i} cần bản thu hoặc giọng Đọc Việt")
            path,count=record,None
        resolved.append((path,count,job))
    synthesize(missing)
    return resolved


def adapt_take(x,target):
    # Remove MP3 encoder padding; avoid clipping leading consonants.
    indices=np.flatnonzero(abs(x)>.008)
    ensure(len(indices)>0,"Tệp Đọc Việt không có tiếng")
    x=x[max(0,indices[0]-1200):indices[-1]+2160].astype(np.float32)
    x*=min(.143/max(1e-6,float(np.mean(x*x)**.5)),.88/np.max(abs(x)))
    if target is None or target==len(x):
        return x
    if len(x)<target:
        return np.pad(x,(0,target-len(x)))
    ensure(len(x)/target<=2.0,"Giọng TTS quá dài. Hãy tăng tốc độ hoặc tăng thời lượng câu.")
    # Overlap-add with waveform matching; pitch and vowel formants are preserved.
    size=1920
    if target<size*2:
        return x[:target]
    hop=960
    output=np.zeros(target,np.float32)
    output[:size]=x[:size]
    fade=np.linspace(0,1,hop,dtype=np.float32)
    for k in range(hop,target-hop,hop):
        pos=round(k*(len(x)-size)/(target-size))
        width=min(size,target-k)
        lo=max(0,pos-390)
        hi=min(len(x)-width,pos+390)
        options=np.lib.stride_tricks.sliding_window_view(x[lo:hi+hop],hop)[::4,::6]
        ref=output[k:k+hop:6]
        score=np.sum(options*ref,axis=1)/np.sqrt(np.sum(options**2,axis=1)+1e-6)
        idx=lo+4*int(np.argmax(score))
        output[k:k+hop]=output[k:k+hop]*(1-fade)+fade*x[idx:idx+hop]
        output[k+hop:k+width]=x[idx+hop:idx+width]
    return output


def plan(project, base, cache):
    keys(project,["version","duration","actors","lines","output","bed","bed_db","film","movie"],"Dự án")
    ensure(project.get("version")==1,"Chỉ hỗ trợ version 1")
    duration=number(project["duration"],.01,1800,"duration")
    total=round(duration*RATE)
    actors=project["actors"]
    ensure(isinstance(actors,dict) and actors, "Thiếu danh sách nhân vật")
    fields={"voice","emotion","tts_voice","tone","speed",*LIMITS}
    for a,obj in actors.items():
        keys(obj,fields|{"label"},a)
        params(obj,{})
    lines=project["lines"]
    ensure(isinstance(lines,list) and lines,"Thiếu lời thoại")
    jobs=[]
    resolved=reads(project,base,cache)
    for i,line in enumerate(lines,1):
        keys(line,fields|{"actor","start","text","file","emphasis","fit"},f"Câu {i}")
        a=line["actor"]
        ensure(a in actors,f"Câu {i} không có nhân vật {a}")
        path,count,job=resolved[i-1]
        pos=round(number(line["start"],0,duration,"start")*RATE)
        jobs.append((a,path,pos,params(actors[a],line),count,job))
    dst=(base/project["output"]).resolve()
    ensure(dst.suffix.lower()==".wav","Đích phải là WAV")
    bed=(base/project["bed"]).resolve() if "bed" in project else None
    ensure(dst!=bed and all(dst!=job[1] for job in jobs) and all(dst!=(base/l["file"]).resolve() for l in lines if l.get("file")),"Đích trùng bản thu hoặc nền")
    return total,jobs,dst,bed


def render(project, base, cache):
    total,jobs,dst,bed=plan(project,base,cache)
    mix=np.zeros((total,2),np.float32)
    if bed:
        x=read_clip(bed,True)
        ensure(len(x)<=total,"Tiếng nền dài hơn phim")
        mix[:len(x)]=x*10**(number(project.get("bed_db",0),-36,12,"bed_db")/20)
    reports=[]
    intervals={}
    for i,(actor,path,start,p,target,job) in enumerate(jobs,1):
        y,hit,key=voice_clip(path,p,cache,target,bool(job))
        end=start+len(y)
        ensure(end<=total,f"Câu {i} vượt thời lượng phim")
        for low,high in intervals.setdefault(actor,[]):
            ensure(end<=low or start>=high,f"Hai câu của {actor} chồng nhau")
        intervals[actor].append((start,end))
        mix[start:end]+=y[:,None]
        reports.append(dict(actor=actor,voice=p["voice"],emotion=p["emotion"],start_frame=start,
                            frames=len(y),hit=hit,key=key,tts_voice=job["voice"] if job else None))
    # Sample-local limiter keeps all other lines bit-identical on edits.
    hot=np.abs(mix)>.80
    mix[hot]=np.sign(mix[hot])*(.80+.17*np.tanh((np.abs(mix[hot])-.80)/.17))
    atomic(dst,wav_bytes(mix))
    hits=sum(r["hit"] for r in reports)
    return dict(ok=True,output=str(dst),frames=total,rate=RATE,hits=hits,misses=len(jobs)-hits,
                peak_dbfs=round(20*math.log10(max(1e-9,float(np.max(np.abs(mix))))),2),lines=reports)


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main():
    if len(sys.argv)==1 or sys.argv[1]=="studio":
        import studio_a9
        studio_a9.launch(sys.modules[__name__])
        return 0
    parser=argparse.ArgumentParser()
    parser.add_argument("cmd",choices=["list","render"])
    parser.add_argument("manifest",type=Path,nargs="?")
    parser.add_argument("--cache",type=Path)
    args=parser.parse_args()
    try:
        if args.cmd=="list":
            result={"ok":True,"docviet":DOC_VOICES,"tones":TONES,"voices":{k:v[0] for k,v in VOICES.items()},
                    "emotions":{k:v[0] for k,v in EMOTIONS.items()}}
        else:
            path=args.manifest.resolve()
            result=render(load(path),path.parent,(args.cache or path.parent/".nzm-cache")/VERSION)
    except Exception as e:
        result=dict(ok=False,error=str(e) or type(e).__name__)
    print(json.dumps(result,ensure_ascii=True))
    return 0 if result["ok"] else 1


if __name__=="__main__":
    sys.exit(main())
