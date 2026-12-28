"""Offline Windows editor for A9 manifests. No server or external UI automation."""
from pathlib import Path
import copy
import json
import os
import subprocess
import sys
import tempfile
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from concurrent.futures import ThreadPoolExecutor


def location():
    if getattr(sys,"frozen",False):
        return Path(sys.executable).resolve().parents[1]
    return Path(__file__).resolve().parents[1]


def film(api,project,base,cache,nzm):
    manifest=(base/project["film"]).resolve()
    spec=api.load(manifest)
    movie=(base/project["movie"]).resolve()
    api.ensure(movie.suffix.lower()==".mp4","Đích phim phải là MP4")
    shots=[(manifest.parent/name).resolve() for name in spec["shots"]]
    api.ensure(movie not in shots,"Đích phim trùng cảnh nguồn")
    result=api.render(project,base,cache)
    spec.update(audio=result["output"],shots=[str(p) for p in shots],output=str(movie))
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"film.json"
        path.write_text(json.dumps(spec),encoding="utf8")
        p=subprocess.run([str(nzm),"film",str(path),"--json"],capture_output=True,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        report=json.loads(p.stdout)
        api.ensure(p.returncode==0,report.get("error",str(report)))
    return str(movie)


class Studio:
    def __init__(self,window,api):
        self.window=window
        self.api=api
        self.root=location()
        self.nzm=self.root/"nzm.exe" if getattr(sys,"frozen",False) else self.root/"target/release/nzm.exe"
        self.pool=ThreadPoolExecutor(max_workers=1)
        self.dirty=False
        self.busy=False
        self.updating=False
        self.path=None
        self.index=0
        self.settings={}
        self.labels={}
        self.status=tk.StringVar()
        window.title("NZM   •   Giọng nhân vật   /   A9")
        window.geometry("998x665")
        window.minsize(900,610)
        window.configure(bg="#eff3f9")
        window.protocol("WM_DELETE_WINDOW", self.close)
        style=ttk.Style()
        style.theme_use("clam")
        style.configure(".",font=("Segoe UI",10))
        style.configure("TButton",padding=(12,8),background="#e0e9f6",foreground="#172e49",borderwidth=0)
        style.configure("Play.TButton",background="#087669",foreground="white")
        style.map("Play.TButton",background=[("active","#096559")])
        style.configure("Treeview",background="white",rowheight=36,borderwidth=0,font=("Segoe UI",10))
        style.map("Treeview",background=[("selected","#d5f1eb")],foreground=[("selected","#07473d")])
        style.configure("Treeview.Heading",background="#e5edf7",foreground="#334866",font=("Segoe UI Semibold",10))
        style.configure("TCombobox",padding=6)
        bar=tk.Frame(window,bg="#17344d",padx=20,pady=15)
        bar.pack(fill="x")
        tk.Label(bar,text="NZM    /    Giọng nhân vật",bg="#17344d",fg="white",
                 font=("Segoe UI Semibold",16)).pack(side="left")
        for title,cmd in [("Mở dự án…",self.choose),("Bông và Gấu",lambda:self.open(self.root/"examples/bong/voices-a9.json")),
                          ("Mai",lambda:self.open(self.root/"examples/mai/a9/voices.json"))]:
            ttk.Button(bar,text=title,command=cmd).pack(side="right",padx=4)
        foot=tk.Frame(window,bg="#eff3f9",padx=20,pady=12)
        foot.pack(side="bottom",fill="x")
        tk.Label(foot,textvariable=self.status,bg="#eff3f9",fg="#17344d",anchor="w",wraplength=905,
                 font=("Segoe UI",10)).pack(fill="x",pady=(0,10))
        self.buttons=[]
        for title,action in [("Nghe câu",self.listen),("Nghe gốc",lambda:self.listen(True)),
                             ("Lưu thiết lập",self.save),("Xuất WAV",self.wav),("Xuất phim",self.export)]:
            b=ttk.Button(foot,text=title,command=action,style="Play.TButton" if title in ("Nghe câu","Xuất phim") else "TButton")
            b.pack(side="left" if title.startswith("Nghe") else "right",padx=(0,8))
            self.buttons.append(b)
        self.left=tk.Frame(window,bg="white",padx=13,pady=10)
        self.left.pack(side="left",fill="both",expand=True,padx=(18,8),pady=(16,0))
        self.right=tk.Frame(window,bg="white",padx=17,pady=10,width=375)
        self.right.pack(side="right",fill="y",padx=(6,18),pady=(16,0))
        self.right.pack_propagate(False)
        self.heading=self.title(self.left,"Lời thoại")
        self.table=ttk.Treeview(self.left,columns=("time","actor","text"),show="headings",selectmode="browse")
        for col,caption,width in [("time","Giây",60),("actor","Vai",96),("text","Câu thoại",310)]:
            self.table.heading(col,text=caption,anchor="w")
            self.table.column(col,width=width,stretch=col=="text",anchor="w")
        self.table.pack(fill="both",expand=True,pady=8)
        self.table.bind("<<TreeviewSelect>>",self.select)
        self.table.bind("<Double-1>",lambda e:self.listen())
        self.actor=self.title(self.right,"Nhân vật")
        voices={"":"Bản thu sẵn"}
        for key in ["truc_ly","ngoc_linh","thien_minh",*api.DOC_VOICES]:
            voices[key]=api.DOC_VOICES[key].replace("★ ","")
        self.combo("tts_voice","Giọng đọc  ·  Đọc Việt",voices)
        self.combo("voice","Chất giọng của vai",{k:s[0] for k,s in api.VOICES.items()})
        self.combo("emotion","Cảm xúc của câu",{k:s[0] for k,s in api.EMOTIONS.items()})
        for key,title,low,high,step in [("pitch","Cao độ",-5,5,.05),("intensity","Nhấn nhá",0,1.5,.05),
                                        ("gain_db","Âm lượng",-12,6,.5)]:
            row=tk.Frame(self.right,bg="white")
            row.pack(fill="x",pady=3)
            tk.Label(row,text=title,bg="white",fg="#31465d",width=10,anchor="w",font=("Segoe UI",10)).pack(side="left")
            var=tk.DoubleVar()
            self.settings[key]=var
            scale=tk.Scale(row,from_=low,to=high,resolution=step,variable=var,orient="horizontal",
                           bg="white",fg="#17344d",highlightthickness=0,troughcolor="#d5f1eb",sliderlength=18,
                           length=165,borderwidth=1)
            scale.pack(side="right",fill="x",expand=True)
            var.trace_add("write",self.changed)
        self.help=tk.Label(self.right,text="",bg="white",fg="#496379",justify="left",wraplength=335,
                           anchor="nw",font=("Segoe UI",9))
        self.help.pack(fill="x",pady=6)
        self.open(self.root/"examples/mai/a9/voices.json")

    def title(self,parent,text):
        lab=tk.Label(parent,text=text,anchor="w",font=("Segoe UI Semibold",14),fg="#17344d",bg="white")
        lab.pack(fill="x",pady=(0,6))
        return lab

    def combo(self,key,title,items):
        tk.Label(self.right,text=title,anchor="w",bg="white",fg="#40556d",font=("Segoe UI",10)).pack(fill="x")
        self.labels[key]=items
        var=tk.StringVar()
        self.settings[key]=var
        ttk.Combobox(self.right,textvariable=var,values=list(items.values()),state="readonly",width=31).pack(fill="x",pady=(3,8))
        var.trace_add("write",self.changed)

    def choose(self):
        file=filedialog.askopenfilename(title="Mở danh sách thoại",filetypes=[("JSON","*.json")])
        if file:self.open(Path(file))

    def clear(self):
        return not self.busy and (not self.dirty or messagebox.askyesno("Chưa lưu","Bỏ các thay đổi chưa lưu?"))

    def close(self):
        if self.clear():
            self.pool.shutdown(wait=False)
            self.window.destroy()

    def open(self,path):
        if not self.clear():return
        try:
            proj=self.api.load(path)
            if not proj["lines"]:raise ValueError("Không có lời thoại")
            for line in proj["lines"]:
                actor=proj["actors"][line["actor"]]
                self.api.params(actor,line)
                self.api.request(actor,line)
        except Exception as e:
            messagebox.showerror("Không mở được dự án",str(e));return
        self.path=path
        self.proj=proj
        self.index=0
        self.dirty=False
        self.table.delete(*self.table.get_children())
        for i,l in enumerate(proj["lines"]):
            a=l["actor"]
            self.table.insert("","end",iid=str(i),values=(f"{l['start']:.2f}",proj["actors"][a].get("label",a),l.get("text",l.get("file",""))))
        self.heading.configure(text=f"Lời thoại    /    {len(proj['lines'])} câu")
        self.table.selection_set("0")
        self.select()
        self.status.set("Chọn một câu để nghe thử. Đổi giọng áp dụng cho cả vai. Cảm xúc và nhấn nhá áp dụng riêng từng câu.")

    def select(self,event=None):
        sel=self.table.selection()
        if not sel:return
        self.index=int(sel[0])
        line=self.proj["lines"][self.index]
        actor=self.proj["actors"][line["actor"]]
        self.actor.configure(text=actor.get("label",line["actor"])+f"    /    Câu {self.index+1}")
        self.updating=True
        try:
            for key,var in self.settings.items():
                source=line if key in ("emotion","intensity") else actor
                if key in self.labels:
                    value=source.get(key,actor.get(key,"" if key=="tts_voice" else "goc"))
                    var.set(self.labels[key][value])
                else:
                    var.set(source.get(key,actor.get(key,self.api.LIMITS[key][2])))
        finally:self.updating=False
        self.help.configure(text="Có sẵn Trúc Ly, Ngọc Linh và Thiện Minh. Giọng khác cần Đọc Việt trên máy." if self.path.name=="voices.json" else "Bản thu sẵn hoạt động ngoại tuyến. Để đọc lại từ chữ, chọn giọng Đọc Việt trên máy.")

    def changed(self,*_):
        if self.updating or self.path is None:return
        line=self.proj["lines"][self.index]
        actor=self.proj["actors"][line["actor"]]
        for key,var in self.settings.items():
            target=line if key in ("emotion","intensity") else actor
            val=var.get()
            if key in self.labels:
                val=next(k for k,label in self.labels[key].items() if label==val)
            target[key]=val
        self.dirty=True
        self.status.set("Có thay đổi chưa lưu. Nghe thử trước khi xuất.")

    def save(self):
        if self.busy:return
        self.api.atomic(self.path,json.dumps(self.proj,ensure_ascii=False,indent=2).encode())
        self.dirty=False
        self.status.set("Đã lưu "+str(self.path))

    def task(self,fn):
        if self.busy:return
        self.busy=True
        for b in self.buttons:b.state(["disabled"])
        self.status.set("Đang xử lý giọng…")
        base=self.path.parent
        job=self.pool.submit(fn,copy.deepcopy(self.proj),base,base/".nzm-cache"/self.api.VERSION)
        def poll():
            if not job.done():
                self.window.after(80,poll);return
            self.busy=False
            for b in self.buttons:b.state(["!disabled"])
            try:self.status.set(job.result())
            except Exception as e:
                self.status.set("Chưa xuất tệp. "+str(e)[:180])
                messagebox.showerror("NZM Voice",str(e))
        self.window.after(80,poll)

    def listen(self,original=False):
        i=self.index
        def play(project,base,cache):
            import winsound
            line=project["lines"][i]
            if original:
                x=self.api.read_clip(base/line["file"])
            else:
                project["lines"]=[line]
                _,jobs,_,_=self.api.plan(project,base,cache)
                _,src,_,p,target,job=jobs[0]
                x,_,_=self.api.voice_clip(src,p,cache,target,bool(job))
            winsound.PlaySound(self.api.wav_bytes(x),winsound.SND_MEMORY)
            return f"Đã phát câu {i+1}."
        self.task(play)

    def wav(self):
        filename=filedialog.asksaveasfilename(title="Xuất bản phối",defaultextension=".wav",filetypes=[("WAV","*.wav")])
        if not filename:return
        def build(project,base,cache):
            project["output"]=filename
            result=self.api.render(project,base,cache)
            return f"Đã xuất {filename} · Dùng lại {result['hits']} câu."
        self.task(build)

    def export(self):
        if "film" not in self.proj or "movie" not in self.proj:
            messagebox.showinfo("Xuất phim","Dự án này chưa liên kết với phim.");return
        name=filedialog.asksaveasfilename(title="Xuất phim",initialfile=Path(self.proj["movie"]).name,
             defaultextension=".mp4",filetypes=[("Phim MP4","*.mp4")])
        if not name:return
        def build(project,base,cache):
            project["movie"]=name
            with tempfile.TemporaryDirectory() as tmp:
                project["output"]=str(Path(tmp)/"mix.wav")
                return "Đã xuất "+film(self.api,project,base,cache,self.nzm)
        self.task(build)


def launch(api):
    root=tk.Tk()
    Studio(root,api)
    root.mainloop()
