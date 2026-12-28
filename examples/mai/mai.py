"""Mai's morning. Independently animated vector layers in 1280x720 stage coordinates."""
from pathlib import Path
import os, hashlib, time, json
from math import sin, cos, pi
from functools import lru_cache
import numpy as np
import skia as sk
import av
import stride

ROOT=Path(__file__).resolve().parent
LINES=json.loads((ROOT/'lines.json').read_text(encoding='utf8'))
START=[0,4.5,7,10.5,14,17.5,22.5,26.5,32]
FPS=30
D='412944'; H='32243f'; skin='ffbf8c'; peach='ff976e'; red='f65045'; blue='19a6bb'; gold='ffbd32'; white='fffaf0'
@lru_cache(None)
def color(x):
    return int(('ff'+x) if len(x)==6 else x,16)
@lru_cache(2048)
def paint(c,w=0):
    p=sk.Paint(AntiAlias=True)
    if isinstance(c,tuple):
        a,b,y,h=c
        p.setShader(sk.GradientShader.MakeLinear([(0,y),(0,y+h)],[color(a),color(b)]))
    else:p.setColor(color(c))
    if w:
        p.setStyle(sk.Paint.kStroke_Style);p.setStrokeCap(sk.Paint.kRound_Cap);p.setStrokeJoin(sk.Paint.kRound_Join);p.setStrokeWidth(w)
    return p
def xy(x,y,k=1,a=0,sy=None):
    C.save();C.translate(x,y);C.rotate(a);C.scale(k,k if sy is None else sy)
def end():C.restore()
@lru_cache(128)
def ramp(c,y,h):
    top,bottom,start,height=c
    a=np.array(list(bytes.fromhex(top)))
    b=np.array(list(bytes.fromhex(bottom)))
    mix=np.clip(((y+np.arange(0,h,2)+1-start)/height)[:,None],0,1)
    return [sk.Paint(Color=sk.ColorSetRGB(*map(int,v))) for v in (a+mix*(b-a)).round()]
def box(x,y,w,h,r,c,o=None,b=4):
    rect=sk.Rect.MakeXYWH(x,y,w,h)
    if isinstance(c,tuple) and not r and w*h>110000:
        # Large opaque backgrounds use cached constant-colour scanline bands.
        for j,paint0 in enumerate(ramp(c,y,h)):
            C.drawRect(sk.Rect.MakeLTRB(x,y+j*2,x+w,min(y+h,y+2*j+2)),paint0)
        return
    C.drawRoundRect(rect,r,r,paint(c))
    if o:C.drawRoundRect(rect,r,r,paint(o,b))
def e(x,y,w,h,c,o=None,b=4):
    r=sk.Rect.MakeLTRB(x-w,y-h,x+w,y+h)
    C.drawOval(r,paint(c))
    if o:C.drawOval(r,paint(o,b))
def path(p,c=None,o=None,b=4,close=True):
    a=sk.Path();a.moveTo(*p[0])
    for pt in p[1:]:
        if len(pt)==2:a.lineTo(*pt)
        elif len(pt)==4:a.quadTo(*pt)
        else:a.cubicTo(*pt)
    if close:a.close()
    if c:C.drawPath(a,paint(c))
    if o:C.drawPath(a,paint(o,b))
def l(p,c=D,w=4):path(p,None,c,w,False)
def line(x,y,u,v,c=D,w=4):C.drawLine(x,y,u,v,paint(c,w))
def band(p,c,b=33,o=D):
    if o:l(p,o,b+8)
    l(p,c,b)
def text(s,x,y,n,c,o=None,b=5):
    f=sk.Font(FONT,n);f.setSubpixel(True)
    x-=f.measureText(s)/2
    if o:C.drawString(s,x,y,f,paint(o,b))
    C.drawString(s,x,y,f,paint(c))
FONT=sk.Typeface.MakeFromFile('C:/Windows/Fonts/seguibl.ttf') or sk.Typeface.MakeFromFile('C:/Windows/Fonts/segoeuib.ttf')
def clamp(t):return min(1,max(0,t))
def f(t,a=0,b=1):
    u=clamp((t-a)/(b-a));return u*u*(3-2*u)
def star(x,y,r,c='ffffff',n=4,a=0):
    path([(x+cos(i*pi/n+a)*r*(.37 if i%2 else 1),y+sin(i*pi/n+a)*r*(.37 if i%2 else 1)) for i in range(n*2)],c)
def flower(x,y,k=1):
    for j in range(6):e(x+cos(j*pi/3)*12*k,y+sin(j*pi/3)*12*k,9*k,9*k,white)
    e(x,y,9*k,9*k,gold)
def clock(x,y,k,shake=0):
    xy(x,y,k,shake)
    for j in (-1,1):
        line(53*j,48,72*j,86,D,14)
        line(47*j,-45,74*j,-85,D,7)
        xy(63*j,-70,1,j*34)
        path([(-38,7),(-38,-41,38,-41,38,7)],('ff9972','ed3b38',-28,37),D,5);end()
    line(0,-80,0,-105,D,6);box(-18,-111,36,12,5,gold,D)
    e(0,0,91,89,('ff9363','dc3443',-88,177),D,5)
    e(0,-3,77,75,'fff4ce',D,4)
    for i in range(12):
        a=i*pi/6;line(cos(a)*61,sin(a)*61-3,cos(a)*67,sin(a)*67-3,D,5)
    line(0,-3,51,-3,D,7);line(0,-3,-23,28,D,9);e(0,-3,9,9,red,D,3)
    l([(-58,-57),(-33,-79,-9,-78)],'ffffff',5)
    end()

def mouth(t):
    for v in LINES:
        u=t-v['start']
        if 0<=u<v['duration']:
            for m in v['marks']:
                if m['start']<=u<m['end']:return m['shape']
            return 'half' if sin(u*29)>0 else 'closed'
    return None

def face(t,look=0,mood='happy',tilt=0,bounce=0,pal=False):
    xy(0,0,1,tilt)
    for j in [-1,1]:
        xy(j*108,-40,1,j*(bounce+8*sin(7*t)))
        e(19*j,11,47,57,('654158',H,-42,95),D,5)
        e(19*j,45,37,30,H,D,4)
        path([(j*41,36),(j*51,75,j*75,61),(j*48,94,j*20,63)],H,D)
        e(j*32,-16,18,7,'886078')
        e(0,-5,13,26,red,D)
        end()
    e(0,-18,118,116,('664055','2e213c',-131,222),D,5)
    for j in (-1,1):
        e(j*99,29,18,23,skin,D,4);e(j*102,31,8,11,peach)
    path([(-100,-9),(-108,-92,97,-99,101,-10),(104,21,118,55,71,80),(35,100,-40,100,-77,77),(-114,53,-104,18,-100,-9)],('ffe2b1','ffb17f',-41,129),D,5)
    xy(look*12,0)
    blink=min(abs((t+u)%3.63-1.72) for u in (0,1.35))<.064
    for j in [-1,1]:
        x=46*j
        e(x*1.43,48,20,10,'fa896f')
        for dx in [-4,4]:line(x*1.43+dx-2,51,x*1.43+dx+2,45,'ffd3a1',2.1)
        if mood in ('sleep','joy','brush') or blink:
            a=16 if mood=='sleep' or blink else -19
            l([(x-17,20),(x,20+a,x+17,20)],D,6)
            line(x+j*13,21,x+j*20,17,D,3)
        else:
            w=23 if mood=='shock' else 19
            e(x,17,w,28,white,D,3)
            e(x+look*6,17,w-4,26,('2b213d','9d5043',3,43))
            e(x+look*6,11,w-6,18,'2e203a')
            e(x-6+look*6,6,6.7,7,'ffffff');e(x+7+look*6,24,3,3,'fff8e3')
            l([(x-19,11),(x-13,-15,x+12,-14,x+19,6)],D,5)
            line(x+j*16,0,x+j*24,-6,D,4.2)
        yy=-23-(9 if mood=='shock' else 0)
        l([(x-12,yy),(x-2,yy-9,x+11,yy-2)],'673748',4)
    l([(-2,37),(0,40,4,38)],'d3755d',3)
    m=mouth(t)
    if mood=='brush':
        box(-34,49,68,21,10,white,D,3)
        line(-29,59,31,59,'d89e81',2)
    elif mood=='sleep' and not m:e(2,60,6,5,D)
    elif m=='closed' or (not m and mood not in ('shock','joy','run')):
        l([(-12,58),(0,69,13,57)],D,4.4)
    else:
        w=9 if m=='round' or mood=='shock' else 22 if m=='flat' else 17
        h=8 if m in ('flat','half') else 13
        e(0,60,w,h,'69243a',D,3);e(1,60+h*.55,w*.69,h*.4,'ff7370')
        if w>10:box(-w*.7,59-h,w*1.4,5,2,white)
    end()
    path([(-105,14),(-142,-99,-45,-140,7,-130),(98,-131,131,-44,101,21),(83,0,65,-26,53,-64),(57,-38,67,-24,69,-18),(33,-17,5,-49,-3,-72),(-3,-55,7,-41,24,-27),(-13,-20,-48,-30,-63,-54),(-62,-24,-75,5,-105,14)],('6c4456','382439',-141,134),D,5)
    l([(-79,-73),(-56,-110,-13,-109)],'886071',8)
    l([(8,-109),(30,-111,50,-96)],'896076',6)
    l([(-21,-126),(-31,-150,-4,-153,10,-137)],D,5)
    xy(-78,-32,1,-26);box(-22,-4,44,10,5,'ff704f',D,2.3);flower(-9,-1,.85);end()
    if mood in ('shock','run'):
        path([(91,-27),(118,4,105,13,96,12),(79,11,84,-7,91,-27)],'92eeff','317b9e',3)
        e(91,1,3,5,white)
    end()

def shoe(x,y,ang,sock,side=1,wear=True):
    # Turn through a front view, keeping the shoe as wide as the ankle.
    if abs(side)<1:
        xy(x,y,1,ang)
        left=-25-10.5*(1-side)
        right=25+10.5*(1+side)
        path([(-22,-13-2*side),(-7,-7,7,-7,22,-13-2*side),
              (right,-19,right,7),(right,14,left,17,left,8),
              (left,-13,-22,-13-2*side)],red,D)
        box(left,3,right-left,15,7,white,D,4)
        for a in (14,22):
            line(a*side-3,-15,(a-5)*side+2,-8,white,3.5)
        end()
        return
    xy(x,y,side,ang,1)
    if wear:
        box(-18,-57,36,54,8,sock,D,4)
        box(-21,-58,42,12,5,white,D,3)
        star(0,-34,10,white,5)
    path([(-22,-15),(-5,-7,10,-8,14,-19),(25,-20,45,-11,44,6),(43,17,-23,19,-24,7)],red,D)
    box(-25,3,71,15,7,white,D,4)
    for j in (14,22):line(j,-16,j-5,-8,white,3.5)
    end()
def satchel(x,y,k=1,a=0):
    xy(x,y,k,a)
    box(-18,-98,36,40,12,red,D,5)
    box(-68,-79,136,164,34,('ffe053','f18a24',-70,155),D,5)
    box(-69,-19,138,31,9,'e7881f',D)
    box(-57,12,114,60,20,'ff7252',D)
    line(-44,28,41,28,D,3);box(24,26,9,16,4,gold,D,2)
    star(0,-40,24,white,5,.96)
    end()
def girl(x,y,k,t,act='stand',mood='happy',look=0,motion=None,bag=False,pj=False,tilt=0):
    # Feet at y, articulated knees, elbow swing and counter-rotating shoulder line.
    run=act=='run'
    phase=0.
    w=0.
    if run:
        scene,u=motion
        phase=2*pi*u/stride.CYCLE
        w=stride.weight(scene,u)
    bob=(1-w)*sin(4*t)*3 + w*(4-11*cos(2*(phase-1.0)))
    xy(x,y,k)
    for j in (1,-1):
        if run:
            hip,knee,foot,shin,pitch=stride.leg(scene,u,j,bob)
            # Socks rotate with the tibia. The shoe has its own ankle joint.
            band([hip,knee,foot],'ca86d7' if pj else skin,45 if pj else 31)
            if not pj:
                xy(*foot,1,shin)
                box(-18,-57,36,65,12,blue if j>0 else gold,D,4)
                box(-21,-58,42,12,5,white,D,3)
                star(0,-34,10,white,5)
                end()
        else:
            pitch=0
            hip=(j*27,-165-bob)
            knee=(j*32,-87)
            foot=(j*37,-17)
            if pj:band([hip,knee,(foot[0],foot[1]-18)],'ca86d7',45)
            else:band([hip,knee,(foot[0],foot[1]-16)],skin,31)
        if pj:
            xy(*foot,1,pitch)
            box(-20,-41,40,49,12,'ca86d7',D,4)
            box(-26,-17,75,34,13,'fff3d6',D,4)
            for a in (13,30):
                e(a,-26,6,14,white,D,3)
            e(23,-7,21,15,white,D,3)
            for a in (16,30):e(a,-7,2,3,D)
            e(23,-3,3,2,peach)
            end()
        else:
            if run and scene=="arrive" and j<0:
                # Turn the trailing shoe outward only while it is in the air.
                side=1-2*f(u,1.015,1.205)
            else:
                side=1 if run else j
            shoe(*foot,pitch,blue if j>0 else gold,side,not run)
    xy(0,-168-bob,1,10*w+tilt*(1-w))
    if bag:satchel(-75,-80,1,-13+5*w*sin(phase))
    box(-57,-138,114,113,32,'ffb3c0' if pj else white,D,5)
    path([(-52,-75),(52,-75),(74,2),(0,23,-74,2)],('43d0c3','087894',-71,80) if not pj else 'ce8ada',D,5)
    for v in [-1,1]:
        line(29*v,-74,38*v,-1,'1e7181' if not pj else '9c59b0',3)
        if bag:line(44*v,-128,44*v,-69,gold,16)
        path([(0,-135),(v*51,-137),(v*27,-95),(0,-109)],white,D,3)
    star(0,-109,18,red,5,1)
    for j in (1,-1):
        sh=(51*j,-112)
        elbow=(j*79,-66);hand=(j*80,-24)
        if run:
            swing=-j*cos(phase-.3)
            ex=26*j+73*swing
            ey=-58-24*swing*swing
            if scene=='rush':elbow,hand=(j*92,-83),(j*85,-153)
            elbow=(elbow[0]*(1-w)+w*ex,elbow[1]*(1-w)+w*ey)
            hand=(hand[0]*(1-w)+w*(ex+42+9*swing),hand[1]*(1-w)+w*(ey-27-27*swing))
        if act=='wave' and j<0:elbow=(-104,-98);hand=(-128+23*sin(t*16),-155)
        if act=='shock':elbow=(j*92,-83);hand=(j*85,-153)
        band([sh,elbow,hand],skin,26)
        band([sh,((sh[0]+elbow[0])*.5,(sh[1]+elbow[1])*.5)],'ffb3c0' if pj else white,40)
        e(*hand,19,19,skin,D,4)
    xy(0,-216,1,-6*w)
    face(t,look,mood,-tilt*.6+sin(t*4)*2,13*w*cos(phase*2))
    end();end();end()

def sky(t):
    box(-100,-100,1500,920,0,('74d4fb','fff3ca',-60,600))
    e(1030,123,110,110,'32fff0aa');e(1030,123,76,76,'63ffe790');e(1030,123,57,57,'fff4ad')
    for x,y,k in [(179,104,1),(723,170,.8),(1172,260,1.25),(20,251,.66)]:
        xy(x+26*sin(.23*t),y,k)
        for a,b,r in [(-56,4,34),(3,-19,56),(58,3,39)]:e(a,b,r,r,'fffef0')
        box(-108,3,220,39,20,'fffef0');end()
    for i in range(13):
        x=i*117-30;y=300+53*sin(i*1.84)
        box(x,y,104,242,6,'9ddcd9')
        for a in range(3):
            for b in range(3):box(x+14+a*29,y+18+37*b,16,21,3,'c7ece1')
def plant(x,y,k=1):
    xy(x,y,k)
    for a in range(-60,70,30):
        xy(0,-35,1,a)
        e(0,-44,20,50,('86ca77','249987',-87,70));line(0,-5,0,-67,'358476',3);end()
    box(-38,-56,76,62,18,'fa7858','b65a4e');box(-45,-64,90,18,8,'ffb278','b65a4e');end()
def floor(y,c='ffcb8d'):
    box(-200,y,1800,530,0,(c,'ffe8b1',y,300))
    for i in range(-2,13):line(i*125,y,(i-5)*220+620,y+361,'42c4775c',3)
    for j in range(1,5):line(-100,y+j*j*24,1400,y+j*j*24,'4cc4775c',3)
def bedroom(t):
    box(-200,-250,1800,1150,0,('ffd5ae','ffeebc',-35,520))
    for i in range(17):box(i*90-26,-110,32,725,0,'32ffffff')
    box(692,-48,501,415,24,'cb795c')
    C.save();C.clipRect(sk.Rect.MakeXYWH(710,-60,465,405));sky(t);end()
    for x in (707,923,1178):line(x,-50,x,347,white,17)
    line(701,170,1182,170,white,15)
    box(668,340,550,35,14,white,'b97862',4)
    for x,j in [(695,1),(1190,-1)]:
        xy(x,0,j,0,1)
        w=15*sin(t*2.8)
        path([(-61,-100),(140,-100),(110,142,-44,159,22,224),(48+w,298,32+w,376,40+w,401),(-30,440,-79,400),(-46,255)],('58dace','26afb5',-10,422),'219098',5)
        l([(62,-46),(62,134,-11,166,-16,202)],'98e8d0',12)
        box(-61,195,88,28,14,gold,'d68742');end()
    for j in range(8):
        x=43+j*74;y=70+46*sin(j*.42)
        line(x,y,117+j*74,70+46*sin((j+1)*.42),'a9584b',3)
        path([(x+8,y+3),(x+64,y+4),(x+38,y+62)],(red,gold,blue)[j%3])
    floor(532);box(-45,510,1450,26,6,'f2a16d')
    path([(776,0),(1119,0),(760,670),(44,670)],'52ffffda')
    box(26,175,626,384,60,('d39074','b6635a',192,376),'8a484a',6)
    box(59,210,559,280,47,'f6ae85','ad6458',4)
    for j in range(4):e(120+139*j,248,10,10,'b46452')
    box(16,496,909,141,30,'a85448','884041',6)
    box(8,402,940,178,54,('fff8e4','ffd2ae',428,138),'934750',5)
    box(943,451,286,199,20,'d06e49','884041',6)
    box(964,486,239,102,13,'ffb977','995149',5)
    e(1084,530,14,14,'f46d4e',D)
    box(919,425,332,49,18,'ffbc70','8c4645',5)
    plant(1192,418,.74)
_plate=None
def background(draw,t):
    global _plate
    # Retain a single full-resolution plate while the camera holds.
    if _plate and _plate[0]==view and _plate[1]==draw:
        np.copyto(framebuffer,_plate[2])
    elif camera(view[0],t+.05)==view[1]:
        draw(t)
        _plate=(view,draw,framebuffer.copy())
    else:
        draw(t)
def room(t):
    background(bedroom,t)
    rise=f(t,3.7,4.08)
    xy(328,380,1,-10)
    box(-219,-108,445,266,83,'fffdf3','d49c8a',4)
    box(-201,-91,409,234,70,'fff2ce','ffdad0',5);end()
    x=336+rise*79;y=342-122*rise+sin(t*5)*4-21*sin(rise*pi)
    box(x-115,y+58,230,152,66,'f287a5',D,7)
    xy(x,y,1.43,-24+rise*31)
    face(t,1 if rise>.1 else 0,'shock' if rise>.2 else 'sleep',0,20*sin(pi*rise))
    end()
    path([(58,538),(99,468,350,470,521,388),(750,324,906,362,941,452),(962,541,967,606,940,650),(189,650),(140,583,58,538)],('65d9d3','249bc0',415,251),'275477',6)
    for j in range(7):star(236+j*112,547+45*sin(2.4*j),23,'b7f7de',5,t*.09+j)
    l([(90,521),(325,470,422,466,541,413),(673,370,840,376,901,420)],'bcf9de',24)
    for j in (-1,1):
        e(344+135*j+rise*87,477-31*j-rise*52,36,27,skin,D)
    shake=sin(t*63)*7 if .52<t<2.27 else 0
    clock(1058,339-abs(shake),1,shake)
    if shake:
        for i in (-1,1):
            for j in range(3):line(1058+i*114,263+j*30,1058+i*(149+abs(shake)),237+j*46,'fa4f3d',8)
    if t<2:
        for j in range(3):
            q=(t*.57+j/3)%1
            text('z',490+71*q,280-124*q,28+42*q,white,'67508a')
    if rise>.2:
        for j in range(3):line(594,124+j*25,634+8*sin(21*t),89+48*j,red,9)
def rush(t):
    u=t-4.5;background(bedroom,t)
    clock(1058,339,1)
    dt=u-1.27
    x=571+1.08*stride.travel('rush',dt)
    e(x,641,155,23,'49ae4750')
    girl(x,641,1.08,t,'shock' if dt<0 else 'run','shock' if u<1.5 else 'run',1,('rush',dt),False,True,-5*sin(7*u))
    if u<1.45:
        xy(298,201,1+sin(u*5)*.04,-7)
        box(-143,-74,286,148,56,white,D,6)
        text("7:15",0,33,94,red);end()
    else:
        for j in range(7):
            q=clamp((u-1.44-j*.07)*1.65)
            e(470+180*j-q*128,606-84*q,42*sin(q*pi),27*sin(q*pi),'aefff9d7')
def mirror(t):
    box(-100,-100,1600,970,0,('83ddd9','ddffec',0,720))
    for i in range(17):line(i*95,0,i*95,740,'90ffffff',3)
    for i in range(9):line(-15,i*95,1300,i*95,'90ffffff',3)
    box(244,-75,796,721,130,'ffae59','975650',7)
    box(265,-66,753,673,120,('85d2e9','eefefa',0,610),white,10)
    for x in [327,410,825]:line(x+148,26,x-24,422,'77ffffff',31)
    plant(141,629,1.36)
    box(1039,476,127,172,22,'f9aa52',D);box(1066,446,74,42,6,white,D)
    box(1066,528,77,61,16,'fff5cd');flower(1104,557)
    box(1088,422,24,27,5,D);line(1100,424,1052,424,D,10)
def brush(t):
    u=t-7; background(mirror,t)
    xy(639+34*sin(u*4),304+11*sin(9*u),2,5*sin(u*4))
    box(-99,82,198,188,42,'ffa8ab',D)
    face(t,.3*sin(u*5),'brush' if u<2.76 else 'joy')
    xy(25*sin(u*25)+129*f(u,2.64,3.12),63+57*f(u,2.63,3.22),1,6*sin(u*9))
    box(-16,-6,145,14,6,'ff765a',D,3)
    box(-22,-13,44,13,4,'84e8f4',D,2)
    e(106,2,19,19,skin,D,3)
    for j in range(6):e(-25+j*9,1+4*sin(j+18*u),7,7,white)
    end();end()
    for j in range(16):
        q=(u*.52+j*.376)%1;x=630+(-1)**j*(130+q*392)+25*cos(q*12+j);y=493-q*552
        r=(11+j%4*7)*sin(q*pi)
        e(x,y,r,r,'58ffffff',white,2.5);e(x-r*.36,y-r*.41,r*.25,r*.21,white)
    box(-100,622,1500,134,23,'7ecfce','4b8e9b',6)
    box(234,587,830,107,41,white,'468593',7);e(650,608,340,16,'c4e4e9')
    if u>2.8:
        for x,y in [(414,294),(886,227),(842,397)]:star(x,y,43*sin((u-2.8)*4),white)
def pack(t):
    u=t-10.5
    box(-80,-30,1470,861,0,('ffd7ac','ffc58d',0,720))
    for j in range(10):line(j*144,0,j*144,720,'45bd6747',4)
    for x,y in [(110,122),(1144,423),(947,147),(260,563)]:
        xy(x,y,.87,x%37);box(-52,-68,104,136,12,'fff1b8','da8563');star(0,-3,36,gold,5);end()
    xy(637,443,2.2,4*sin(u*7)*(1-f(u,2.37,3)))
    satchel(0,0);e(0,-64,70,29,D,'c47628',4)
    end()
    for j in range(3):
        p=f(u,.02+j*.52,.72+j*.52)
        if p>=1:continue
        x=[200,1085,138][j]*(1-p)+p*636;y=[218,278,467][j]*(1-p)+p*356-164*sin(p*pi)
        if 0<p<1:
            for a in range(4):
                q=p*(.65+.082*a)
                star([200,1085,138][j]*(1-q)+q*636,[218,278,467][j]*(1-q)+q*356-164*sin(q*pi)+15*a,12*sin(q*pi),white,4,t)
        xy(x,y,1-.68*p,[14,-13,-22][j]*(1-p))
        w=93 if j!=2 else 115;h=119 if j!=2 else 53
        box(-w,-h,w*2,h*2,19,['39b6af','fb7477','8455a2'][j],D,6)
        if j==2:
            line(-102,-27,102,-27,white,6);star(0,9,29,gold,5)
        else:
            box(-w+9,h-33,w*2-18,27,6,white,D)
            line(-68,-110,-68,81,D,5);text(['A','1'][j],9,17,80,white)
        end()
    z=f(u,1.87,2.48)
    if z>0:
        xy(637,306,1)
        box(-159,-72,318,z*164,42,'ffc53c',D,6)
        line(-132,-61+z*149,132,-61+z*149,D,6)
        box(-144+264*f(u,2.33,2.76),-68+z*149,21,42,8,white,D)
        if z>.8:star(0,4,z*45,white,5)
        end()
    if u>2.65:
        for j in range(8):star(638+338*cos(j*pi/4),391+271*sin(j*pi/4),31*sin((u-2.65)*3.5),white,4,t*.5)
def shoes(t):
    u=t-14
    box(-100,-100,1600,910,0,('ffeabc','ffb680',0,710))
    box(89,-120,1100,602,20,'9cced2','4b889e',9)
    for j in range(8):box(124+135*j,-95,24,525,9,'7fb8bf')
    floor(438);plant(1126,477,2)
    e(635,574,446,102,'e77961','aa5044',6)
    e(635,574,405,83,'ffd27c')
    for j in [-1,1]:
        p=f(u,.23+(j+1)*.52,.65+(j+1)*.52)
        # Toe-off in close-up. The left shoe turns only as it lifts.
        launch=u-(2.24 if j<0 else 2.58)
        step=f(launch,.13,.84)
        x=635+j*154+1210*step
        y=521-170*(1-p)-164*sin(pi*step)
        angle=26*f(launch,0,.14)-44*f(launch,.18,.54)
        facing=1 if j>0 else 2*f(launch,.14,.32)-1
        px,py,_=stride.roll(0,angle)
        if j<0 and launch<.32:
            px*=facing
            angle*=facing
        xy(x+3.25*px,y+3.25*(py+20),3.25)
        xy(0,0,1,angle*.52)
        band([(0,-248),(0,-28)],skin,32)
        box(-19,-81,38,87,17,gold if j<0 else blue,D)
        box(-21,-83,42,12,6,white,D);star(0,-43,10,white,5)
        end()
        shoe(0,(521-y)/3.25 if p<1 else 0,angle,blue if j>0 else gold,facing,False)
        end()
        if .6<p<1:star(x+108,475,46,white)

def tree(x,y,k=1):
    xy(x,y,k)
    band([(0,0),(-9,-132),(32,-252)],'be7151',35,'894b46')
    band([(-4,-92),(-78,-190)],'c17c52',20,'894b46')
    for dx,dy,w in [(0,-233,126),(-80,-193,85),(88,-194,83),(17,-312,84)]:
        e(dx,dy,w,w,'258872')
        e(dx,dy-18,w-3,w-14,('abd960','34ad72',dy-w,1.6*w))
        for m in range(3):e(dx-41+m*29,dy-38+14*sin(m*5),10,7,'8be380')
    for j in range(6):
        e(-107+j*44,-216+sin(j*8)*57,12,13,'ff7251')
    end()
def street(t):
    u=t-17.5;sky(t)
    for j in range(6):
        x=(j*432-u*189+561)%2592-510
        y=207+54*cos(j*1.7)
        box(x,y,417,345,16,['ffbb86','ffc771','89cdd0'][j%3])
        box(x-9,y-29,435,40,14,'ef7958','a75c50')
        for a in (0,1,2):
            box(x+38+122*a,y+45,90,118,9,'517995',white,8)
            line(x+83+122*a,y+46,x+83+122*a,y+164,white,5)
            line(x+38+122*a,y+102,x+128+122*a,y+102,white,5)
    box(0,398,1290,183,0,'59bb80')
    for j in range(23):e(j*69-(u*250)%69,406,58,44+21*sin(j*2), '59bb80')
    for j in range(4):tree((j*681-425*u+260)%2724-330,529,1.13)
    box(-100,524,1500,215,0,('ffe6c1','fabf92',530,200))
    for j in range(14):
        x=j*165-(u*stride.STREET_SPEED)%165
        line(x,524,x-190,720,'e4ab83',4)
    line(0,681,1280,681,'fff2ce',13)
    dt=u-.05
    x=212+stride.travel('street',dt)*.95-dt*stride.STREET_SPEED
    phase=2*pi*dt/stride.CYCLE
    e(x,626,139+18*sin(2*phase),22,'5b9f6051')
    for j in range(2):
        q=(dt*2-.32+j/2)%1
        e(x-78-385*q,615-50*q,(1-q)*37,(1-q)*21,'aefffbed')
    girl(x,631,.95,t,'run','run' if u<2 else 'happy',1,('street',dt),True)
    for j in range(7):
        xx=1425-((u*692+j*288)%1738)
        xy(xx,289+191*sin(4*u+j*8),1,270*u+j*47)
        path([(-21,0),(-6,-21,23,-3),(1,18,-21,0)],'f2a944');end()
    for j in range(4):
        xx=(j*1111-1012*u+225)%4444-210
        for i in range(6):e(xx+42*i,752+25*sin(i*2),65,82,'329675')
        flower(xx+111,688,1.23)
def school(t):
    sky(t)
    box(80,103,1120,425,14,('fff0b1','ffc474',103,427),'bc7956',5)
    for j in range(10):
        for i in range(2):
            x=121+j*107;y=168+152*i
            box(x,y,76,99,4,'5e97ae','fff9df',9)
            line(x+40,y,x+40,y+99,'fff9df',5);line(x,y+48,x+76,y+48,'fff9df',5)
    box(48,92,1186,40,12,'ec684c','bb4d45')
    box(0,462,1350,121,0,'8bc66b')
    path([(213,606),(475,454),(790,454),(1048,606)],'ffe4b2')
    for j in (-1,1):
        x=640+j*423
        for a in range(8):box(x+j*40*a,235,19,299,9,'449fb3','396682',3)
        box(x-53,132,106,406,9,'ffa664','bf6252',6)
        box(x-64,115,128,65,9,'ffe9a8','bf6252',5)
        tree(646+j*614,525,1.5)
    if t>=26.5: return school_floor(t)
    box(186,34,907,142,49,'fff4bd','c85b43',8)
    box(201,48,877,113,40,'2d99a6','126376',4)
    text('TRƯỜNG TIỂU HỌC',640,125,57,white)
    for x in (267,1013):star(x,104,30,gold,5,-pi/2)
    school_floor(t)
def school_floor(t):
    box(0,535,1300,201,0,('ffe9b3','ffc08c',535,190))
    for j in range(2):
        for a in range(4):flower(64+j*1036+43*a,529+6*cos(a),.81)
    for j in range(16):
        q=(t*.29+j*.113)%1
        xy((j*221+129*sin(q*6))%1300,735*q,1,t*115+j*23);e(0,0,8,4,'fff1ad');end()
def arrive(t):
    u=t-22.5;background(school,t)
    dt=u-.05
    x=-151+stride.travel('arrive',dt)*.91
    e(x,651,139,20,'4688554c')
    if dt<1.27:girl(x,652,.91,t,'run','run',1,('arrive',dt),True,False,8*sin((u-1)*7))
    else:
        p=f(u,2.72,3.68)
        girl(x,652,.91,t,'stand' if u<2.0 else 'wave' if u<3.27 else 'stand','joy' if u<3.36 else 'shock',-.34,0,True,False,8*sin((u-1)*7)*(1-p)-9*p)
        if u>3.42:text('?',883,281,94+11*sin(9*u),red,white,10)
    if 1.13<u<2.07:
        for j in range(4):
            q=clamp((u-1.13-j*.08)*1.8)
            e(534-j*54-80*q,633-37*q,40*sin(q*pi),21*sin(q*pi),'bbfffad9')
def finale(t):
    u=t-26.5;background(school,t)
    girl(636,653,.93,t,'stand' if u<2.44 else 'wave','shock' if u<2.17 else 'joy' if u>4.3 else 'happy',-.21,0,True,False,4*sin(t*4))
    if u<2.26:
        for j in [-1,1]:
            for i in range(3):line(636+j*100,574+i*25,636+j*(130+sin(10*t)*10),557+i*43,red if j<0 else blue,6)
    else:
        for i in range(8):
            a=i*2.4
            star(641+(-1)**i*(198+92*sin(a)),364+129*cos(a),16+10*sin(6*u+i),white,4,u*1.4)
def camera(index,t):
    u=t-START[index]
    if index==0:
        a=f(u,.73,1.97);return 1058-418*a,326+34*a,2.69-1.69*a
    if index==1:
        a=f(u,1.08,1.76);return 568+72*a,254+106*a,1.39-.39*a
    if index==7:
        a=f(u,1.59,2.49);return 636,592-234*a,3.67-1.8*a
    return 640,360,1
SHOTS=[room,rush,brush,pack,shoes,street,arrive,finale]

def frame(index,t,w=1920,sub=True):
    global C,view,framebuffer
    rgba=np.empty((w*9//16,w,4),np.uint8)
    surf=sk.Surface(rgba,colorType=sk.ColorType.kRGBA_8888_ColorType);C=surf.getCanvas()
    C.scale(w/1280,w/1280);C.clear(color('ffe4bd'))
    x,y,k=camera(index,t)
    view=(index,(x,y,k),w);framebuffer=rgba
    xy(640,360,k);C.translate(-x,-y);SHOTS[index](t);end()
    if sub:
        for cue in LINES:
            if cue['start']<=t<cue['start']+cue['duration']+.26:
                text(cue['line'],640,691,43,white,D,10)
    fade=1-min(f(t,0,.26),1-f(t,31.48,32))
    if fade>0:box(0,0,1280,720,0,f'{int(fade*255):02x}241b34')
    return rgba


def hashfile(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
def render_one(args):
    index,file,key,meta=args
    stamp=file.with_suffix('.json')
    tmp=file.with_suffix('.%d.tmp.mp4'%os.getpid())
    try:
        with av.open(str(tmp),'w') as out:
            stream=out.add_stream('libx264',rate=FPS)
            enc=stream.codec_context
            enc.width=1920;enc.height=1080;enc.pix_fmt='yuv420p';enc.thread_count=3
            enc.options={'preset':'veryfast','crf':'16','bf':'0','g':'60','x264-params':'scenecut=0:open-gop=0'}
            for i in range(round((START[index+1]-START[index])*FPS)):
                t=START[index]+i/FPS
                pixels=frame(index,t,sub=meta.get('subtitles',True))
                vf=av.VideoFrame.from_ndarray(pixels,format='rgba')
                out.mux(stream.encode(vf))
            out.mux(stream.encode())
        tmp.replace(file)
        stamp.write_text(json.dumps([key,hashfile(file)]))
        return False
    finally:tmp.unlink(missing_ok=True)

def render(directory,settings):
    from concurrent.futures import ProcessPoolExecutor
    directory.mkdir(parents=True,exist_ok=True)
    files=[]
    started=time.perf_counter()
    common=[hashfile(Path(__file__)),sk.__version__,av.__version__,hashfile(Path('C:/Windows/Fonts/seguibl.ttf'))]
    for i,shot in enumerate(SHOTS):
        lines=[l for l in LINES if l['start']<START[i+1] and l['start']+l['duration']+.26>START[i]]
        meta=settings.get(shot.__name__,{})
        motion_key=hashfile(Path(stride.__file__)) if shot in (rush,shoes,street,arrive) else None
        key=hashlib.sha256(json.dumps([common,lines,meta,i,motion_key]).encode()).hexdigest()
        files.append((i,directory/f'{shot.__name__}.mp4',key,meta))
    # A warm project avoids worker startup entirely.
    hits=[]
    missing=[]
    for job in files:
        i,file,key,_=job
        try:ok=json.loads(file.with_suffix('.json').read_text())==[key,hashfile(file)]
        except (ValueError,OSError):ok=False
        if ok:hits.append(i)
        else:missing.append(job)
    if len(missing)==1:render_one(missing[0])
    elif missing:
        with ProcessPoolExecutor(max_workers=min(3,len(missing))) as pool:list(pool.map(render_one,missing))
    return dict(reused=len(hits),rendered=[p[1].stem for p in missing],render_s=round(time.perf_counter()-started,4))

if __name__=='__main__':
    print(json.dumps(render(ROOT/'shots',json.loads((ROOT/'settings.json').read_text())),indent=2))


