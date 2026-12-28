"""Run with python test_stride.py. Geometry in 1280x720 stage coordinates."""
from math import cos, hypot, pi, radians, sin
from stride import CONTACT, CYCLE, leg, travel, weight, roll


def verify(scene, start, stop):
    count, drift, below, longest = 0, 0., 0., 0.
    for j in (1,-1):
        last=None
        for tick in range(start,stop):
            u=tick/1000
            amplitude=weight(scene,u)
            bob=(4-11*cos(8*pi*u-2))*amplitude
            hip,knee,pos,shin,pitch=leg(scene,u,j,bob)
            x,y=pos
            if last:
                assert hypot(last[0]-x,last[1]-y)<2.5
                assert abs(last[2]-pitch)<2
            last=(x,y,pitch)
            longest=max(longest,hypot(x-hip[0],y-hip[1]))
            if amplitude==1:
                assert abs(hypot(knee[0]-x,knee[1]-y)-90)<1e-6
                assert abs(hypot(knee[0]-hip[0],knee[1]-hip[1])-90)<1e-6
            # Ground coordinates of the sole's supporting corner.
            c=(39 if pitch>0 else -18) if scene!='rush' else (36 if pitch>0 else -13)
            h,r=(11,9) if scene!='rush' else (4,15)
            a=radians(pitch)
            bottom=y+c*sin(a)+h*cos(a)+r
            below=max(below,bottom)
            age=(tick+(0 if j==1 else 250))%500
            if age>=round(1000*CONTACT):continue
            strike=(tick-age)/1000.
            anchor=travel(scene,strike+.08)
            if scene=='rush' and strike==0:anchor=37
            if scene=='arrive' and strike>=1:anchor=travel(scene,1.22)+37*j
            if scene=='rush' and strike<0:continue
            contact_x=travel(scene,u)+x+c*cos(a)-h*sin(a)
            drift=max(drift,abs(contact_x-(anchor+c)))
            assert abs(bottom)<1e-6,(scene,u,bottom)
            count+=1
    assert drift<1e-6 and below<1e-6 and longest<=180
    print(scene,count,"contact samples, drift",round(drift,6),"max penetration",round(below,6))


if __name__=="__main__":
    assert CYCLE==.5
    verify('rush',0,1230)
    verify('street',-50,4950)
    verify('arrive',-50,1270)
