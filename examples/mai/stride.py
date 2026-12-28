"""Side-view run cycle. X is positive forward, Y down, angles clockwise.
All distances are in the character's local units. Time is in seconds.
"""
from math import sin, cos, pi, radians, degrees, atan2, hypot, sqrt

CYCLE = 0.50
CONTACT = 0.16
STREET_SPEED = 610.0


def ease(t):
    t = min(1., max(0., t))
    return t*t*(3-2*t)


def travel(scene, u):
    """Hip translation relative to the ground, including the camera pan."""
    if scene == "street":
        return (161 + STREET_SPEED) * u / .95
    if scene == "rush":
        # Push off from rest and keep accelerating until the first full step.
        return (max(0., u)**2 / .48 if u < .24 else u - .12) * 900
    # Brake over the last two strides, then hold the final pose.
    t = min(1.22, u)
    return (t - max(0., t - .72)**2) * (819 / (.97 * .91))


def weight(scene, u):
    if scene == "rush":
        return ease(u / .205)
    if scene == "arrive":
        return 1 - ease((u - .91) / .36)
    return 1.


def spline(t, keys):
    """Cubic Hermite interpolation, tangents in units per second."""
    for (a, p, m), (b, q, n) in zip(keys, keys[1:]):
        if t <= b:
            r = max(0., (t-a)/(b-a))
            return p + (q-p)*r*r*(3-2*r) + (b-a)*r*(1-r)*((1-r)*m-r*n)
    return keys[-1][1]


def roll(x, angle, slipper=False):
    # Pivot about the rounded sole's supporting edge, not the ankle.
    if slipper:
        pivot, centre, radius = (36 if angle > 0 else -13), 4, 15
    else:
        pivot, centre, radius = (39 if angle > 0 else -18), 11, 9
    a = radians(angle)
    return (x + pivot*(1-cos(a)) + centre*sin(a),
            -radius - pivot*sin(a) - centre*cos(a), angle)


def planted(scene, u, strike, side):
    flat = travel(scene, strike+.08)
    if scene == "rush" and abs(strike) < .001:
        flat = 37.
    if scene == "arrive" and strike >= .999:
        flat = travel(scene, 1.22) + 37*side
    return flat - travel(scene, u)


def stance(scene, u, strike, side):
    age = u - strike
    heel = -11*(1-ease(age/.045))
    if (scene == "rush" and abs(strike) < .001) or (scene=="arrive" and strike>1.2):
        heel = 0
    toe = 32*ease((age-.094)/.066)
    if scene == "arrive" and strike >= .999:
        toe = 0
    return roll(planted(scene, u, strike, side), heel+toe, scene=="rush")


def foot(scene, u, side):
    """Return ankle location and shoe pitch. Strikes alternate every 0.25 s."""
    if scene == "rush" and side < 0 and u < .25:
        # First recovery from the rear foot, initially resting on the floor.
        contact = stance(scene, .25, .25, side)
        if u < .06:
            return roll(-37-travel(scene,u), 24*ease(u/.06), True)
        x, y, _ = roll(-37-travel(scene,.06),24,True)
        return (spline(u,[(.06,x,-225),(.147,21,1020),(.212,85,0),(.25,contact[0],-900)]),
                spline(u,[(.06,y,0),(.122,-79,0),(.25,contact[1],0)]),
                spline(u,[(.06,24,0),(.13,14,-276),(.215,-16,0),(.25,-11,0)]))

    if scene=="arrive" and u >= (1. if side>0 else 1.25):
        return stance(scene,u,1. if side>0 else 1.25,side)

    phase = (u + (0 if side>0 else .25)) % CYCLE
    strike = u-phase
    if phase < CONTACT:
        return stance(scene,u,strike,side)

    lift, land = strike+CONTACT, strike+CYCLE
    x0,y0,a0 = stance(scene,lift,strike,side)
    x1,y1,a1 = stance(scene,land,land,side)
    v0 = (travel(scene,lift-.001)-travel(scene,lift)) * 1000
    v1 = (travel(scene,land)-travel(scene,land+.001)) * 1000
    if scene=="arrive" and land > 1.2:
        # Bring the trailing foot underneath the pelvis for the stop.
        return (spline(phase,[(.16,x0,v0),(.22,-77,0),(.42,-34,0),(.50,x1,v1)]),
                spline(phase,[(.16,y0,0),(.24,-69,0),(.50,y1,0)]),
                spline(phase,[(.16,a0,0),(.22,44,0),(.48,0,0)]))

    reach = x1 + 23
    x = spline(phase,[(.16,x0,v0),(.235,-93,0),(.332,-15,1170),
                      (.437,reach,0),(.50,x1,v1)])
    y = spline(phase,[(.16,y0,0),(.223,-97,-640),(.272,-113,0),
                      (.365,-79,550),(.444,-41,325),(.50,y1,0)])
    angle = spline(phase,[(.16,a0,0),(.246,68,0),(.332,44,-480),
                          (.43,-20,0),(.50,a1,0)])
    return x, y, angle


def leg(scene, u, side, bob):
    """Two-link IK. The knee stays in front of the hip-to-ankle line."""
    w=weight(scene,u)
    hip=(side*(27-20*w),-165-bob)
    x,y,pitch=foot(scene,u,side)
    dx,dy=x-hip[0],y-hip[1]
    length=hypot(dx,dy)
    bend=sqrt(max(0.,90**2-(length/2)**2))/max(length,.001)
    # The front-facing standing pose projects the bend out of the image plane.
    knee=((x+hip[0])*.5 + dy*bend*w, (y+hip[1])*.5 - dx*bend*w)
    shin=degrees(atan2(knee[0]-x,y-knee[1]))
    return hip,knee,(x,y),shin,pitch

