# -*- coding: utf-8 -*-
"""Radial "fan" menu renderer: drawing, layout and motion state machine (no window). Pillow + math only (no tk, no ctypes),
so it can be tested and rendered to still images without a screen. A host feeds mouse, clicks and time into FanView and puts the
RGBA image returned by frame() on screen (for example with UpdateLayeredWindow, see examples/fan_menu.py).
Coordinates: fan centre = (0,0); an upward fan has negative screen y. Angles are in degrees (0 = right, 90 = up); items run left (large angle) to right.
Focus rule (only two levels): the hovered item is sharp and amber (alpha 100%), every other item gets the same dim level; with no hover all items use the default level.
Levels: 1 (main menu) -> 2 (group) -> 3 (sub bundle). Item keys: ("m",i) ("s",j) ("t",k)."""
import os
import math

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageChops

CYAN, AMBER, PANEL = (0, 225, 255), (255, 178, 40), (5, 14, 28)
# Per-level segment colours: level 1 and the recent row = cyan, level 2 = mint green, level 3 = violet. Hover/selection is amber at every level.
LV_COL = {"m": CYAN, "r": CYAN, "s": (90, 255, 160), "t": (200, 130, 255)}


def lvcol(it):
    """segment colour of a level (first letter of the key: m/r/s/t)"""
    return LV_COL.get(str(it["key"][0])[:1], CYAN)


TXT, TXT_HOT, TXT_INFO = (226, 246, 252), (255, 226, 160), (205, 232, 240)
GAP = 3.0  # gap between segments (degrees)
TS_DEFAULT, TS_MIN, TS_MAX = 1.25, 0.6, 2.5
TS = TS_DEFAULT  # text scale (also scales segment thickness, length, gaps and inner radius)
T_MAIN, T_ONE, T_TWO = 34.0 * TS, 32.0 * TS, 42.0 * TS


def set_text_scale(v):
    """Change the text scale (applies to FanView objects created afterwards). Out-of-range values are clamped to TS_MIN..TS_MAX, non-numbers fall back to the default. Returns the value used."""
    global TS, T_MAIN, T_ONE, T_TWO
    try:
        v = float(v)
    except (TypeError, ValueError):
        v = TS_DEFAULT
    if v != v:
        v = TS_DEFAULT
    TS = min(TS_MAX, max(TS_MIN, v))
    T_MAIN, T_ONE, T_TWO = 34.0 * TS, 32.0 * TS, 42.0 * TS
    return TS
LV_GAP = 18.0  # outer gap between levels (px); each level adds about 50 to the radius
LIM_MAIN, LIM_SUB = 140.0, 160.0
# All effect constants in one table (focus, magnetic pull, aim brackets, open/close timings).
FX = {
    "mid": 0.92, "dim": 0.62,  # alpha when nothing is hovered / alpha of the other items when one is hovered
    "focus_up": 0.14, "focus_down": 0.20,  # focus fade-in / fade-out time (s)
    "mag_max": 2.5, "mag_r": 110.0,  # magnetic pull: max px, radius px
    "mag_tau_on": 0.09, "mag_tau_off": 0.14,  # magnetic pull exponential smoothing time constants (s): pulling in / returning
    "mag_eps": 0.03,  # changes below this many px count as stopped
    "aim_move": 0.22, "aim_fresh": 0.45, "aim_near": 0.12,  # aim brackets: move time (s), enlarge ratio when newly shown / when moving to a neighbour
    "aim_pulse": 0.06, "aim_in": 0.12, "aim_out": 0.20,  # arrival pulse size, fade-in and fade-out time (s)
    "aim_pulse_t": 0.12, "aim_settle": 0.14,  # pulse duration, grace time after a move before the loop may idle (s)
    # open and level appearance timings
    "open_t": 0.42, "close_t": 0.20, "ext_t": 0.26,  # whole open / close / ring decoration unfold time (s)
    "item_t": 0.16, "main_delay": 0.06, "main_stg": 0.04,  # level 1: one item appear time, start delay, stagger from the middle outwards (s per slot)
    "rec_delay": 0.10, "rec_stg": 0.04,  # recent row: start delay, stagger
    "lv_ext": 0.14, "lv_item": 0.16, "lv_stg": 0.03, "lv_total": 0.12, "lv_wait": 0.12,  # levels 2 and 3: decoration, item, max stagger, total stagger, start delay
    "live_t": 0.12, "lv_deep": 0.30,  # open time when hover detection starts, progress (s) after which a level counts as innermost
    "click_life": 0.70, "leaf_life": 0.30, "flash_a": 0.04, "flash_b": 0.07,  # click clock life, leaf flash life, flash rise time, flash fall time (s)
    "text_bend": 0.6,  # text curvature: 1 = follow the segment arc exactly, 0 = no bending, tilt the whole line (baseline radius = segment radius / text_bend)
    "still_stop": 1.0,  # when the cursor is still this long (s) and no other effect runs, the 0.3 s decoration tick stops too
    "slide_main": 14.0, "slide_sub": 40.0,  # distance (px) items slide in from the centre when they appear
    "fade": False,  # fade-in (segment alpha 0 to 1): off; items are visible at once and only slide
}
MID, DIMV = FX["mid"], FX["dim"]  # alpha with no hover / alpha of the others while one is hovered
OPEN_T, CLOSE_T = FX["open_t"], FX["close_t"]
TICK_STEP = 1.25  # tick ring rotation step (degrees)
MARGIN = 6.0
ROT_MAX = 1.6  # if the angle-limited layout has an outer radius up to this multiple of the free layout, keep the centre where it is
MAG_MAX, MAG_R = FX["mag_max"], FX["mag_r"]  # magnetic pull: at most 2.5 px towards the cursor, only within 110 px (smooth, no wobble)
FPS_MS = 16  # frame interval cap, about 60 fps (one frame costs about 8 ms to draw and convert)


# ------------------------------------------------------------------ bending text along the arc
def _unit(x, y):
    n = math.hypot(x, y) or 1.0
    return x / n, y / n


def _glyph_ok(v, it, x, y, ang_ccw, w, h, m=2.0):
    """Would the four corners of one glyph cell (w x h) placed at screen (x,y) rotated ang_ccw degrees counter-clockwise lie inside the segment (rin..rout, ac +- half)?"""
    a = math.radians(-ang_ccw)
    ca, sa = math.cos(a), math.sin(a)
    mad = math.degrees(m / max(it["rc"], 1.0))
    for sx, sy in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
        dx, dy = sx * w / 2.0, sy * h / 2.0
        r, ang = v.g.inv(x + dx * ca - dy * sa, y + dx * sa + dy * ca)
        if not (it["rin"] + m <= r <= it["rout"] - m and abs(ang - it["ac"]) <= it["half"] - mad):
            return False
    return True


def _curve_try(v, it, lines, sz, bend):
    """Per-glyph positions for one setting (font size, lines). If everything fits in the segment: [(line, index, char, x, y, ccw angle, width)...], else None."""
    g = v.g
    rc, ac = it["rc"], it["ac"]
    P = g.pol(rc, ac)
    if math.hypot(*P) < 1.0:
        return None
    p1, p0 = g.pol(rc, ac + 1.0), g.pol(rc, ac - 1.0)
    d = _unit(p1[0] - p0[0], p1[1] - p0[1])
    out_sign = -1.0 if g.dir == "down" else 1.0  # one reading direction for the whole fan: glyph top points away from the fan centre (towards the centre only for a downward fan; never upside down)
    if (d[1] * P[0] - d[0] * P[1]) * out_sign < 0:
        d = (-d[0], -d[1])
    Rb = rc / bend
    nin = _unit(-P[0], -P[1])
    C = (P[0] + nin[0] * Rb, P[1] + nin[1] * Rb)  # centre of the baseline arc (on the fan-centre side)
    up = (d[1], -d[0])  # glyph up vector (screen counter-clockwise 90 degrees)
    lh = sz * 1.22
    n = len(lines)
    out = []
    h = sz * 1.15
    for j, ln in enumerate(lines):
        off = ((n - 1) / 2.0 - j) * lh
        Pj = (P[0] + up[0] * off, P[1] + up[1] * off)
        Rj = math.hypot(Pj[0] - C[0], Pj[1] - C[1])
        if Rj < 1.0:
            return None
        rv = ((Pj[0] - C[0]) / Rj, (Pj[1] - C[1]) / Rj)
        tq = (-rv[1], rv[0])
        if tq[0] * d[0] + tq[1] * d[1] < 0:
            tq = (-tq[0], -tq[1])
        ws = [tw(it["kind"], sz, ch) for ch in ln]
        tot = sum(ws)
        pos = -tot / 2.0
        for i, ch in enumerate(ln):
            sc = pos + ws[i] / 2.0
            pos += ws[i]
            psi_ = sc / Rj
            cp, sp_ = math.cos(psi_), math.sin(psi_)
            x = C[0] + Rj * (rv[0] * cp + tq[0] * sp_)
            y = C[1] + Rj * (rv[1] * cp + tq[1] * sp_)
            dx_, dy_ = -rv[0] * sp_ + tq[0] * cp, -rv[1] * sp_ + tq[1] * cp
            ang = -math.degrees(math.atan2(dy_, dx_))
            if ch != " " and not _glyph_ok(v, it, x, y, ang, ws[i], h):
                return None
            out.append((j, i, ch, x, y, ang, ws[i]))
    return out


def curve_layout(v, it):
    """Per-glyph layout of one segment: glyphs sit on an arc through the middle radius (softened by radius / text_bend), each rotated to the local tangent.
    The whole text must fit in the segment: if not, shrink the font once (x0.9), then truncate with an ellipsis. Rectangular items (recent row) or bend 0 return None (straight text).
    -> dict(lines=lines actually used, size=font size, chars=[(line, index, char, x, y, ccw angle, width)...])"""
    bend = FX["text_bend"]
    if it.get("shape") in ("rect", "circle") or bend <= 0.01 or not it.get("lines"):
        return None
    base = [str(x) for x in it["lines"]]
    for sz in (it["size"], it["size"] * 0.9):
        c = _curve_try(v, it, base, sz, bend)
        if c is not None:
            return dict(lines=base, size=sz, chars=c)
    sz = it["size"] * 0.9
    ln = list(base)
    while ln[-1]:
        t = ln[-1].rstrip(" …")
        if not t:
            break
        ln[-1] = t[:-1].rstrip() + "…" if len(t) > 1 else "…"
        c = _curve_try(v, it, ln, sz, bend)
        if c is not None:
            return dict(lines=ln, size=sz, chars=c)
        if ln[-1] == "…":
            break
    return None


# ------------------------------------------------------------------ curves
def bez(x1, y1, x2, y2):
    def f(x):
        if x <= 0:
            return 0.0
        if x >= 1:
            return 1.0
        t = x
        for _ in range(10):
            xx = 3 * (1 - t) ** 2 * t * x1 + 3 * (1 - t) * t * t * x2 + t ** 3 - x
            d = 3 * (1 - t) ** 2 * x1 + 6 * (1 - t) * t * (x2 - x1) + 3 * t * t * (1 - x2)
            if abs(d) < 1e-7:
                break
            t = min(1.0, max(0.0, t - xx / d))
        return 3 * (1 - t) ** 2 * t * y1 + 3 * (1 - t) * t * t * y2 + t ** 3
    return f


OUT, IN = bez(0, 0, 0.2, 1), bez(0.4, 0, 1, 1)  # ease-out (decelerate) and ease-in (accelerate) only


def cl(v, a=0.0, b=1.0):
    return a if v < a else b if v > b else v


def lerp(a, b, t):
    return a + (b - a) * t


# ------------------------------------------------------------------ fonts and text segment layout
_FD = os.path.join(os.environ.get("WINDIR") or r"C:\Windows", "Fonts")
_ft = {}


def fnt(kind, size, z=1):
    key = (kind, round(size, 3), z)
    f = _ft.get(key)
    if f is None:
        px = max(6, int(round(size * z)))
        names = ("malgunbd.ttf", "segoeuib.ttf", "arialbd.ttf") if kind == "b" else ("malgun.ttf", "segoeui.ttf", "arial.ttf")
        f = None
        for name in names:                       # Windows system fonts by name; first one that exists wins
            try:
                f = ImageFont.truetype(os.path.join(_FD, name), px)
                break
            except OSError:
                continue
        if f is None:
            f = ImageFont.load_default(px)
        _ft[key] = f
    return f


def tw(kind, size, s):
    return fnt(kind, size, 6).getlength(s) / 6.0


def wrap2(s, kind, size, one_max, line_max):
    if tw(kind, size, s) <= one_max:
        return [s]
    cands = []
    words = s.split(" ")
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        cands.append((max(tw(kind, size, a), tw(kind, size, b)), [a, b]))
    for i, ch in enumerate(s):  # a middle dot may also be a break point (the dot stays on the first line)
        if ch == "·" and 0 < i < len(s) - 1:
            a, b = s[:i + 1].strip(), s[i + 1:].strip()
            if a and b:
                cands.append((max(tw(kind, size, a), tw(kind, size, b)), [a, b]))
    # avoid one-word lines: candidates whose short line is under 35% of the long line go last
    good = [c for c in cands if min(tw(kind, size, l) for l in c[1]) >= 0.35 * c[0]]
    if good:
        cands = good
    if not cands or min(c[0] for c in cands) > line_max * 1.3:
        for i in range(1, len(s)):
            a, b = s[:i].strip(), s[i:].strip()
            if a and b:
                cands.append((max(tw(kind, size, a), tw(kind, size, b)), [a, b]))
    if not cands:
        return [s]
    cands.sort(key=lambda c: c[0])
    return cands[0][1]


def measure(label, kind, size, one_max, line_max):
    lines = wrap2(label, kind, size, one_max, line_max)
    return dict(label=label, lines=lines, kind=kind, size=size,
                tw=max(tw(kind, size, l) for l in lines), th=len(lines) * size * 1.22)


def fit_delta(tw_, th_, T, phi):
    """Largest tilt delta between text baseline and arc tangent (as close to horizontal as possible) that still fits the segment thickness T."""
    best, d = 0, 0
    while d <= phi:
        need = tw_ * math.sin(math.radians(d)) + th_ * math.cos(math.radians(d)) + 9
        if need <= T:
            best = d
        else:
            break
        d += 1
    return min(best, phi)


def fold90(a):
    """Fold a glyph rotation into -90..+90 degrees (flip by 180 if outside, so text never stands upside down)."""
    a = (a + 180.0) % 360.0 - 180.0
    if a > 90.0:
        a -= 180.0
    elif a < -90.0:
        a += 180.0
    return a


_TILT = [lambda a: a - 90.0]  # tilt of the arc tangent from horizontal at angle a (degrees, -90..90); Layout swaps it according to direction


def _ring_once(msr, T, limit, Rmin, center, pad):
    n = len(msr)
    w = [m["tw"] + pad for m in msr]
    Rm, spans, acs = Rmin, [], []
    for _ in range(3):
        denom = max(0.05, math.radians(limit) - (n - 1) * math.radians(GAP))
        Rm = max(Rmin, sum(w) / denom) if n > 1 else Rmin
        spans = [math.degrees(wi / Rm) for wi in w]
        total = sum(spans) + (n - 1) * GAP
        a, acs = center + total / 2.0, []
        for sp in spans:
            acs.append(a - sp / 2.0)
            a -= sp + GAP
        for i, m in enumerate(msr):
            d = fit_delta(m["tw"], m["th"], T, abs(_TILT[0](acs[i])))
            w[i] = m["tw"] * math.cos(math.radians(d)) + m["th"] * math.sin(math.radians(d)) + pad
    total = sum(spans) + (n - 1) * GAP
    items = []
    for i, m in enumerate(msr):
        phi = _TILT[0](acs[i])
        d = fit_delta(m["tw"], m["th"], T, abs(phi))
        psi = fold90(phi - math.copysign(d, phi) if phi else 0.0)
        items.append(dict(m, ac=acs[i], half=spans[i] / 2.0, rc=Rm, rin=Rm - T / 2.0, rout=Rm + T / 2.0, psi=psi))
    return dict(items=items, Rm=Rm, T=T, total=total, center=center,
                a_hi=acs[0] + spans[0] / 2.0, a_lo=acs[-1] - spans[-1] / 2.0)


def ring(msr, T, limit, Rmin, center, bfn=None, pad=14.0):
    """One ring row. bfn(rout) -> (amin, amax) = angle range that stays on screen at this radius (None = unlimited)."""
    lim = limit
    res = _ring_once(msr, T, lim, Rmin, center, pad)
    if bfn:
        for _ in range(6):
            amin, amax = bfn(res["items"][0]["rout"])
            room = amax - amin
            if res["total"] <= room + 0.01:
                break
            lim2 = max(8.0, room - 0.3)
            if lim2 >= lim - 0.01:
                break
            lim = lim2
            res = _ring_once(msr, T, lim, Rmin, center, pad)
        amin, amax = bfn(res["items"][0]["rout"])
        lo, hi = amin + res["total"] / 2.0, amax - res["total"] / 2.0
        c = (amin + amax) / 2.0 if lo > hi else min(max(center, lo), hi)
        if abs(c - center) > 1e-6:
            res = _ring_once(msr, T, lim, Rmin, c, pad)
    return res


def sub_rows(msr, par_ac, parent_rout, k, bfn):
    """Next level ring (normally one row, two rows if too wide). par_ac = angle of the parent segment (placed near it)."""
    T = (T_ONE if all(len(m["lines"]) == 1 for m in msr) else T_TWO) * k
    r0 = parent_rout + LV_GAP * TS * k + T / 2.0
    pad = 14.0 * TS * k
    one = ring(msr, T, LIM_SUB, r0, par_ac, bfn, pad)
    if one["Rm"] <= r0 + 60 * k or len(msr) < 3:  # if one row does not fit the angle range and is pushed outward, use two rows
        return [one]
    tot, cum, ks = sum(m["tw"] + pad for m in msr), 0.0, 1
    for i, m in enumerate(msr):
        cum += m["tw"] + pad
        if cum >= tot / 2.0:
            ks = i + 1
            break
    a = ring(msr[:ks], T, LIM_SUB, r0, par_ac, bfn, pad)
    b = ring(msr[ks:], T, LIM_SUB, a["items"][0]["rout"] + 22 * TS * k + T / 2.0, a["center"], bfn, pad)
    if a["Rm"] >= one["Rm"] - 1e-6:  # if splitting does not bring the inner row closer, keep one row
        return [one]
    return [a, b]


class Geo:
    """Fan coordinates (a: degrees, 90 = along the open axis) <-> screen coordinates (relative to the centre, y grows downward). dir = up/down/left/right."""
    ROT = {"up": (90.0, 1), "down": (270.0, -1), "left": (180.0, 1), "right": (0.0, 1)}

    def __init__(self, d="up"):
        if d is True:
            d = "up"
        elif d is False:
            d = "down"
        self.dir = d if d in self.ROT else "up"
        self.rot, self.s = self.ROT[self.dir]
        self.sgn = 1 if self.dir != "down" else -1

    def pol(self, r, a):
        th = math.radians(self.rot + self.s * (a - 90.0))
        return r * math.cos(th), -r * math.sin(th)

    def inv(self, x, y):
        """screen coordinates -> (radius, fan angle)."""
        th = math.degrees(math.atan2(-y, x))
        d = (th - self.rot + 180.0) % 360.0 - 180.0
        return math.hypot(x, y), 90.0 + self.s * d

    def tilt(self, a):
        """Tilt of the arc tangent from horizontal at angle a (visible counter-clockwise degrees, -90..90)."""
        t = self.rot - 90.0 + self.s * (a - 90.0)
        t = (t + 180.0) % 360.0 - 180.0
        if t > 90.0:
            t -= 180.0
        elif t <= -90.0:
            t += 180.0
        return t

    def axis(self):
        """Unit vector of the open axis in screen coordinates."""
        return self.pol(1.0, 90.0)

    def arc(self, r, a0, a1, step=0.8):
        n = max(3, int(abs(a1 - a0) / step))
        return [self.pol(r, a0 + (a1 - a0) * i / n) for i in range(n + 1)]

    def sector(self, rin, rout, a_hi, a_lo, cham=5.0, step=0.7):
        """Annular sector outline (1x coordinates). The outer-left and inner-right corners are chamfered."""
        cd_o, cd_i = math.degrees(cham / rout), math.degrees(cham / max(rin, 1.0))
        pts = [self.pol(rout - cham, a_hi)] + self.arc(rout, a_hi - cd_o, a_lo, step)
        pts += [self.pol(rin + cham, a_lo)] + self.arc(rin, a_lo + cd_i, a_hi, step)
        return pts


# ------------------------------------------------------------------ whole layout
class Layout:
    """vmenu = [{"label","info":(name,kind,target),"nodes":[{"label","bundle":bool,"info","children":[{"label","info"}]}]}]
    area = work area (l,t,r,b), center = fan centre (screen coordinates). The angle range is narrowed to stay on screen (sideways),
    and the layout is scaled down if there is not enough room along the axis (Layout.fit)."""

    def __init__(self, vmenu, k, area, center, geo, recent=None, free=False):
        """free = no work-area limit across the open axis (only used for a trial layout that measures how far to move the centre)."""
        if not isinstance(geo, Geo):
            geo = Geo(geo)
        self.k, self.area, self.center, self.g = k, area, center, geo
        self.dock, self.shifted = center, False
        self.sgn = geo.sgn
        _TILT[0] = geo.tilt
        l, t, r, b = area
        cx, cy = center
        self.room_v = {"up": cy - t, "down": b - cy, "left": cx - l, "right": r - cx}[geo.dir] - 4.0
        side = geo.dir in ("up", "down")

        def mk(lo, hi):
            def ok(rout, a):
                if free:
                    return True
                x, y = geo.pol(rout, a)
                if side:
                    return l + MARGIN <= cx + x <= r - MARGIN
                return t + MARGIN <= cy + y <= b - MARGIN

            def f(rout):
                rout += 8.0 * k
                if not ok(rout, 90.0):
                    return lo, hi
                amax, amin = 90.0, 90.0
                while amax < hi and ok(rout, amax + 0.5):
                    amax += 0.5
                while amin > lo and ok(rout, amin - 0.5):
                    amin -= 0.5
                return (amin + 1.0 if amin > lo else lo), (amax - 1.0 if amax < hi else hi)
            return f
        bm, bs = mk(2.0, 178.0), mk(12.0, 168.0)
        msr = [measure(g["label"], "b", 12 * TS * k, 200 * TS * k, 200 * TS * k) for g in vmenu]
        T1, r1, pad1 = T_MAIN * k, 136.0 * TS * k, 14.0 * TS * k  # inner radius also follows the text scale (1.25 -> 170)
        one = ring(msr, T1, LIM_MAIN, r1, 90.0, bm, pad1)
        self.main_rows = [one]
        if len(msr) >= 2:  # level 1 is always split into an inner and an outer row (half of the text width each)
            tot, cum, ks = sum(m["tw"] + pad1 for m in msr), 0.0, 1
            for i, m in enumerate(msr):
                cum += m["tw"] + pad1
                if cum >= tot / 2.0:
                    ks = i + 1
                    break
            ra = ring(msr[:ks], T1, LIM_MAIN, r1, 90.0, bm, pad1)  # ra / rb rather than a / b: b is the bottom edge of the work area (used by ok)
            rb = ring(msr[ks:], T1, LIM_MAIN, ra["items"][0]["rout"] + 22 * TS * k + T1 / 2.0, 90.0, bm, pad1)
            self.main_rows = [ra, rb]
        # self.main = shape of the first row + items of all rows (numbered in menu order)
        self.main = dict(self.main_rows[0], items=[it for rw in self.main_rows for it in rw["items"]])
        self.recent = self._build_recent(recent or [], min(it["rin"] for it in self.main_rows[0]["items"]))
        self.search = self._build_search(min(it["rin"] for it in self.main_rows[0]["items"]))
        uid = 0
        for i, it in enumerate(self.main["items"]):
            it["key"], it["uid"], it["info"] = ("m", i), uid, vmenu[i].get("info")
            it["subs"] = [n["label"] for n in (vmenu[i].get("nodes") or [])]  # names that will open on the next level
            uid += 1
        self.subs, self.subs3 = {}, {}
        top = max(rw["items"][0]["rout"] for rw in self.main_rows)
        for gi, g in enumerate(vmenu):
            nodes = g.get("nodes") or []
            if not nodes:
                continue
            msr2 = [measure(n["label"], "r", 11 * TS * k, 78 * TS * k, 70 * TS * k) for n in nodes]
            rows = sub_rows(msr2, self.main["items"][gi]["ac"], top, k, bs)
            uid = self._tag(rows, "s", [n.get("info") for n in nodes], uid,
                            [[c["label"] for c in (n.get("children") or [])] if n.get("bundle") else [] for n in nodes])
            self.subs[gi] = rows
            flat = [it for rw in rows for it in rw["items"]]
            outer = max(rw["items"][0]["rout"] for rw in rows)
            for ni, n in enumerate(nodes):
                ch = n.get("children") or []
                if not (n.get("bundle") and ch):
                    continue
                msr3 = [measure(c["label"], "r", 11 * TS * k, 78 * TS * k, 70 * TS * k) for c in ch]
                rows3 = sub_rows(msr3, flat[ni]["ac"], outer, k, bs)
                uid = self._tag(rows3, "t", [c.get("info") for c in ch], uid)
                self.subs3[(gi, ni)] = rows3
        self.rall = max(rw["items"][0]["rout"] for rw in self.rings())

    # recent row cell settings, one step at a time: (font size, max label width, cell gap, side padding). The first setting that fits 4 (the target) is used.
    def _build_search(self, rin0):
        """Search (magnifier) button: a circle on the open axis in the free space between the inner arc of level 1 and the recent row. Not part of the level-1 menu."""
        k, g = self.k, self.g
        ux, uy = g.axis()
        lo = 0.0
        for r in self.recent:
            x0, y0, x1, y1 = r["rect"]
            lo = max(lo, max(x0 * ux + y0 * uy, x1 * ux + y1 * uy, x0 * ux + y1 * uy, x1 * ux + y0 * uy))
        if not self.recent:
            lo = 16.0 * TS * k
        room = rin0 - lo
        rad = max(8.0 * k, min(17.0 * TS * k, room / 2.0 - 5.0 * k))
        d = (lo + rin0) / 2.0
        cx_, cy_ = d * ux, d * uy
        return dict(key=("i", 0), uid=10100, shape="circle", circ=(cx_, cy_, rad), rect=(cx_ - rad, cy_ - rad, cx_ + rad, cy_ + rad),
                    label="Search", lines=[], kind="b", size=12 * TS * k, tw=2 * rad, th=2 * rad, info=("Search", "Search button", ""), subs=[],
                    ac=90.0, half=0.0, rc=d, rin=0.0, rout=0.0, psi=0.0, name="Search", full="Search", icon="search")

    @staticmethod
    def recent_cfgs():
        """Recent-row settings scaled by the text scale TS. The last step = text at 10x scale (12.5 px at 1.25)."""
        return ((11.0 * TS, 96.0 * TS, 6.0 * TS, 18.0 * TS), (11.0 * TS, 64.0 * TS, 6.0 * TS, 18.0 * TS), (10.0 * TS, 52.0 * TS, 3.2 * TS, 8.0 * TS))
    RECENT_WANT = 4

    @staticmethod
    def ellipsize(label, size, maxw):
        """Shorten the label with an ellipsis if it is wider than maxw (px)."""
        if tw("r", size, label) <= maxw:
            return label
        t = label
        while len(t) > 1 and tw("r", size, t + "…") > maxw:
            t = t[:-1]
        return t.rstrip() + "…"

    def _recent_rects(self, ms, rin0, cfg):
        """Rectangles of the recent row that fit with setting cfg (up to 5). -> (rects, count)."""
        k, g = self.k, self.g
        _sz, _mw, gp, px = cfg
        h, gap, padx, a0 = 24.0 * TS * k, gp * k, px * k, 21.0 * TS * k
        lim = rin0 - 8.0 * k
        ux, uy = g.axis()
        horiz = g.dir in ("up", "down")
        for n in range(len(ms), 0, -1):
            ws = [m["tw"] + padx for m in ms[:n]]
            rects = []
            if horiz:
                xs = -(sum(ws) + gap * (n - 1)) / 2.0
                for w in ws:
                    ya, yb = a0 * uy, (a0 + h) * uy
                    rects.append((xs, min(ya, yb), xs + w, max(ya, yb)))
                    xs += w + gap
            else:
                wc = max(ws)
                ys = -(n * h + gap * (n - 1)) / 2.0
                for _ in ws:
                    xa, xb = a0 * ux, (a0 + wc) * ux
                    rects.append((min(xa, xb), ys, max(xa, xb), ys + h))
                    ys += h + gap
            moved = self._recent_into_area(rects, horiz)  # if the dock is near a screen edge, only the row is pushed into the screen (the whole fan is not moved)
            if moved is rects:
                if all(math.hypot(x, y) <= lim for (x0, y0, x1, y1) in rects for x in (x0, x1) for y in (y0, y1)):
                    return rects, n
            elif not self._rects_hit_main(moved, 4.0 * k):  # if pushed, test for overlap with level-1 segments instead of the radius
                return moved, n
        return [], 0

    def _rects_hit_main(self, rects, m):
        """Do the rectangles (with margin m) overlap a level-1 segment (corner, edge midpoint or centre inside a segment, or a segment corner inside a rectangle)?"""
        g = self.g
        its = [it for rw in self.main_rows for it in rw["items"]]
        for x0, y0, x1, y1 in rects:
            xa, ya, xb, yb = x0 - m, y0 - m, x1 + m, y1 + m
            pts = [(x, y) for x in (xa, (xa + xb) / 2.0, xb) for y in (ya, (ya + yb) / 2.0, yb)]
            for it in its:
                for x, y in pts:
                    r, a = g.inv(x, y)
                    if it["rin"] <= r <= it["rout"] and abs(a - it["ac"]) <= it["half"]:
                        return True
                for a in (it["ac"] - it["half"], it["ac"], it["ac"] + it["half"]):
                    for rr in (it["rin"], it["rout"]):
                        px, py = g.pol(rr, a)
                        if xa <= px <= xb and ya <= py <= yb:
                            return True
        return False

    def _recent_into_area(self, rects, horiz):
        """Push the recent-row rectangles along the row direction only so that they lie inside the work area (margin MARGIN). Unchanged if impossible."""
        if not rects:
            return rects
        l, t, r, b = self.area
        cx, cy = self.center
        if horiz:
            lo, hi, c0 = l + MARGIN - cx, r - MARGIN - cx, 0
            a0, a1 = min(x0 for x0, _y0, _x1, _y1 in rects), max(x1 for _x0, _y0, x1, _y1 in rects)
        else:
            lo, hi = t + MARGIN - cy, b - MARGIN - cy
            a0, a1 = min(y0 for _x0, y0, _x1, _y1 in rects), max(y1 for _x0, _y0, _x1, y1 in rects)
        sh = 0.0
        if a1 > hi:
            sh = hi - a1
        if a0 + sh < lo:
            sh = lo - a0
        if not sh:
            return rects
        if horiz:
            return [(x0 + sh, y0, x1 + sh, y1) for x0, y0, x1, y1 in rects]
        return [(x0, y0 + sh, x1, y1 + sh) for x0, y0, x1, y1 in rects]

    def _build_recent(self, recent, rin0):
        """Recent row: inside the level-1 arc, parallel to the taskbar (horizontal for bottom/top, vertical for left/right), newest first (left/top).
        If space is short, labels are ellipsized, then cell gaps and font size shrink one step to fit at least 4 (the target)."""
        k = self.k
        if not recent:
            return []
        best = None
        for cfg in self.recent_cfgs():
            sz, mw, _gp, _px = cfg
            ms = [measure(self.ellipsize(r["label"], sz * k, mw * k), "r", sz * k, 600 * k, 600 * k) for r in recent[:5]]
            rects, n = self._recent_rects(ms, rin0, cfg)
            if best is None or n > best[2]:
                best = (rects, ms, n)
            if n >= min(self.RECENT_WANT, len(ms)):
                break
        rects, ms, n = best
        if not n:
            return []
        out = []
        for j, (rc_, m) in enumerate(zip(rects, ms)):
            x0, y0, x1, y1 = rc_
            out.append(dict(m, key=("r", j), uid=10000 + j, info=None, subs=[], shape="rect", rect=rc_, ac=90.0, half=0.0,
                            rc=math.hypot((x0 + x1) / 2.0, (y0 + y1) / 2.0), rin=0.0, rout=0.0, psi=0.0,
                            name=recent[j].get("name"), full=recent[j]["label"]))
        return out

    @staticmethod
    def _tag(rows, kind, infos, uid, subs=None):
        j = 0
        for rw in rows:
            for it in rw["items"]:
                it["key"], it["uid"], it["info"] = (kind, j), uid, infos[j]
                it["subs"] = subs[j] if subs else []
                j += 1
                uid += 1
        return uid

    def rings(self):
        return list(self.main_rows) + [rw for rows in self.subs.values() for rw in rows] + [rw for rows in self.subs3.values() for rw in rows]

    def inside(self, tol=1.5):
        """Are all segments (including the amber line of the outer arc) and recent-row rectangles inside the work area?"""
        l, t, r, b = self.area
        cx, cy = self.center
        g = self.g
        for rc in self.recent + [self.search]:
            x0, y0, x1, y1 = rc["rect"]
            if not (l - tol <= cx + x0 and cx + x1 <= r + tol and t - tol <= cy + y0 and cy + y1 <= b + tol):
                return False
        for rg in self.rings():
            for it in rg["items"]:
                for a in (it["ac"] - it["half"], it["ac"] + it["half"]):
                    for rr in (it["rin"], it["rout"] + 6 * self.k):
                        x, y = g.pol(rr, a)
                        if not (l - tol <= cx + x <= r + tol and t - tol <= cy + y <= b + tol):
                            return False
        return True

    def perp_extent(self):
        """Extent of all segments (including the outer amber line) across the open axis (screen coordinates relative to the centre) = (min, max)."""
        horiz = self.g.dir in ("up", "down")
        lo, hi = 1e9, -1e9
        for rg in self.rings():
            for it in rg["items"]:
                for a in (it["ac"] - it["half"], it["ac"] + it["half"]):
                    for rr in (it["rin"], it["rout"] + 6 * self.k):
                        x, y = self.g.pol(rr, a)
                        v = x if horiz else y
                        lo, hi = min(lo, v), max(hi, v)
        for r in self.recent:
            x0, y0, x1, y1 = r["rect"]
            lo, hi = (min(lo, x0), max(hi, x1)) if horiz else (min(lo, y0), max(hi, y1))
        return lo, hi

    def fits(self):
        return not (self.rall + 20 * self.k > self.room_v or not self.inside())

    @classmethod
    def fit(cls, vmenu, scale, area, center, geo, recent=None):
        """If it does not fit: first move the centre inwards across the open axis (when the dock sits at the edge of the work area and the half circle is cut off),
        before squeezing the angle range; if that is not enough, shrink the scale (min 0.5x) and lay out again. If the centre moved, lay.center is the new centre."""
        k = scale
        l, t, r, b = area
        horiz = geo.dir in ("up", "down") if isinstance(geo, Geo) else geo in ("up", "down", True, False)
        lo_b, hi_b = ((l, r) if horiz else (t, b))
        lay = None
        while True:
            free = cls(vmenu, k, area, center, geo, recent, free=True)  # layout without the across-axis limit
            # First rotate the angle range towards the open side and keep the centre on the dock (ring lays out into the on-screen range).
            # If everything fits and the radius did not grow too much (within ROT_MAX times the free layout), use it. Otherwise move the centre below.
            rot = cls(vmenu, k, area, center, geo, recent)
            if rot.fits() and rot.rall <= free.rall * ROT_MAX:
                rot.dock, rot.shifted = center, False
                return rot
            lo, hi = free.perp_extent()
            c0 = center[0] if horiz else center[1]
            lo_l, hi_l = lo_b + MARGIN, hi_b - MARGIN
            cen = center
            if (c0 + lo < lo_l or c0 + hi > hi_l) and hi - lo <= hi_l - lo_l:  # cut off but the width fits: only move the centre inwards
                c1 = min(max(c0, lo_l - lo), hi_l - hi)
                cen = (c1, center[1]) if horiz else (center[0], c1)
            lay = cls(vmenu, k, area, cen, geo, recent)
            lay.dock, lay.shifted = center, tuple(cen) != tuple(center)  # remember the dock position if the centre moved (for the dock link line)
            if lay.fits() or k <= scale * 0.5 + 1e-6:
                return lay
            k = max(scale * 0.5, k - scale * 0.05)


# ------------------------------------------------------------------ drawing tools (local canvas)
def bbox(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


class LC:
    """Local canvas: bbox in 1x coordinates -> output scale OS, drawn at 3x and shrunk. Layers: b (fill), g (glow), c (lines and text). Layers are created on first use."""

    def __init__(s, x0, y0, x1, y1, OS, M=22):
        s.OS = OS
        s.ox, s.oy = int(math.floor((x0 - M) * OS)), int(math.floor((y0 - M) * OS))
        s.w = int(math.ceil((x1 + M) * OS)) - s.ox
        s.h = int(math.ceil((y1 + M) * OS)) - s.oy
        s._im, s._dr = {}, {}
        s.glow_used = False

    def _d(s, n):
        d = s._dr.get(n)
        if d is None:
            s._im[n] = Image.new("RGBA", (s.w * 3, s.h * 3), (0, 0, 0, 0))
            d = s._dr[n] = ImageDraw.Draw(s._im[n])
        return d

    @property
    def db(s):
        return s._d("b")

    @property
    def dg(s):
        return s._d("g")

    @property
    def dc(s):
        return s._d("c")

    @property
    def c(s):
        s._d("c")
        return s._im["c"]

    def P(s, x, y):
        return ((x * s.OS - s.ox) * 3.0, (y * s.OS - s.oy) * 3.0)

    def PP(s, pts):
        return [s.P(x, y) for x, y in pts]

    def wd(s, px):
        return max(1, int(round(px * s.OS * 3)))

    def line(s, pts, col, px, glow=None, gpx=5.0, closed=False):
        p = s.PP(pts) + (s.PP(pts[:1]) if closed else [])
        s.dc.line(p, fill=col, width=s.wd(px), joint="curve")
        if glow:
            s.glow_used = True
            s.dg.line(p, fill=tuple(col[:3]) + (glow,), width=s.wd(gpx), joint="curve")

    def fill(s, pts, col, layer="b"):
        (s.db if layer == "b" else s.dc).polygon(s.PP(pts), fill=col)

    def done(s):
        W1, H1 = s.w, s.h
        img = Image.new("RGBA", (W1, H1), (0, 0, 0, 0))
        base = s._im["b"].resize((W1, H1), Image.LANCZOS) if "b" in s._im else None
        crisp = s._im["c"].resize((W1, H1), Image.LANCZOS) if "c" in s._im else None
        if s.glow_used and "g" in s._im:
            gl = s._im["g"].resize((W1, H1), Image.BOX)
            soft = gl.filter(ImageFilter.GaussianBlur(5 * s.OS * 0.8))
            wide = gl.filter(ImageFilter.GaussianBlur(11 * s.OS * 0.8))
            img = Image.alpha_composite(img, wide)
            if base is not None:
                img = Image.alpha_composite(img, base)
            img = Image.alpha_composite(img, soft)
            if crisp is not None:
                img = Image.alpha_composite(img, crisp)
            return img
        if base is not None:
            img = Image.alpha_composite(img, base)
        if crisp is not None:
            img = Image.alpha_composite(img, crisp)
        return img


def alpha_scaled(img, a):
    if a >= 0.999:
        return img
    lut = [int(i * a) for i in range(256)]
    out = img.copy()
    out.putalpha(img.getchannel("A").point(lut))
    return out


class Canvas:
    def __init__(s, view, region=None):
        """region = (x0,y0,x1,y1) in full-canvas pixels: a small canvas that draws only that part (only changed items are recomposed)."""
        s.OS = view.OS
        s.bx, s.by = view.X0 * view.OS, view.Y0 * view.OS
        s.reg = region
        if region:
            s.ox, s.oy = s.bx + region[0], s.by + region[1]
            s.img = Image.new("RGBA", (region[2] - region[0], region[3] - region[1]), (0, 0, 0, 0))
        else:
            s.ox, s.oy = s.bx, s.by
            s.img = Image.new("RGBA", (view.CW * view.OS, view.CH * view.OS), (0, 0, 0, 0))
        s.cur = None  # key of the item being drawn; the rectangle (full canvas coordinates) its drawing covers is collected in rects
        s.rects = {}

    def hits(s, x0, y0, x1, y1, pad=8.0):
        """Does a rectangle (1x fan coordinates) touch this canvas? (effects that do not touch a small canvas are not even created)"""
        if s.reg is None:
            return True
        o = s.OS
        a0, b0, a1, b1 = (x0 - pad) * o - s.ox, (y0 - pad) * o - s.oy, (x1 + pad) * o - s.ox, (y1 + pad) * o - s.oy
        return not (a1 < 0 or b1 < 0 or a0 > s.img.width or b0 > s.img.height)

    def put(s, sp, dx=0, dy=0, a=1.0):
        """sp = (image, ox, oy); ox, oy = top-left in fan coordinates (OS scaled)."""
        if sp is None or a <= 0.01:
            return
        img, x, y = sp
        x, y = x + dx - s.ox, y + dy - s.oy
        if s.cur is not None:
            fx, fy = x + s.ox - s.bx, y + s.oy - s.by
            r = s.rects.get(s.cur)
            nr = (fx, fy, fx + img.width, fy + img.height)
            s.rects[s.cur] = nr if r is None else (min(r[0], nr[0]), min(r[1], nr[1]), max(r[2], nr[2]), max(r[3], nr[3]))
        sx0, sy0 = max(0, -x), max(0, -y)
        sx1, sy1 = min(img.width, s.img.width - x), min(img.height, s.img.height - y)
        if sx1 <= sx0 or sy1 <= sy0:
            return
        if sx0 or sy0 or sx1 < img.width or sy1 < img.height:
            img = img.crop((sx0, sy0, sx1, sy1))  # crop to the visible part and multiply the alpha (no copy of the whole image)
        if a < 0.999:
            img = alpha_scaled(img, a)
        s.img.alpha_composite(img, (x + sx0, y + sy0))


# ------------------------------------------------------------------ segment and decoration sprites (cached per state)
def item_shape(v, it):
    """Segment outline (pts) and the outer highlight line (arc), 1x coordinates relative to the fan centre."""
    g, kk = v.g, v.k
    if it.get("shape") == "circle":
        cx_, cy_, rad = it["circ"]
        pts = [(cx_ + rad * math.cos(math.radians(a)), cy_ + rad * math.sin(math.radians(a))) for a in range(0, 360, 15)]
        ux, uy = g.axis()
        a0 = math.degrees(math.atan2(uy, ux))
        arc = [(cx_ + (rad + 3 * kk) * math.cos(math.radians(a0 + t)), cy_ + (rad + 3 * kk) * math.sin(math.radians(a0 + t))) for t in range(-50, 51, 10)]
        return pts, arc
    if it.get("shape") == "rect":
        rx0, ry0, rx1, ry1 = it["rect"]
        c = 4.0 * kk
        pts = [(rx0 + c, ry0), (rx1, ry0), (rx1, ry1 - c), (rx1 - c, ry1), (rx0, ry1), (rx0, ry0 + c)]
        ax_, ay_ = g.axis()  # amber highlight line on the outer (axis side) edge
        if abs(ay_) > 0.5:
            yo = (ry0 - 3 * kk) if ay_ < 0 else (ry1 + 3 * kk)
            arc = [(rx0 + 3, yo), (rx1 - 3, yo)]
        else:
            xo = (rx0 - 3 * kk) if ax_ < 0 else (rx1 + 3 * kk)
            arc = [(xo, ry0 + 3), (xo, ry1 - 3)]
    else:
        pts = g.sector(it["rin"], it["rout"], it["ac"] + it["half"], it["ac"] - it["half"], 5.0 * kk)
        arc = g.arc(it["rout"] + 5 * kk, it["ac"] + it["half"] - 1, it["ac"] - it["half"] + 1)
    return pts, arc


def aim_corners(v, it, pad=4.0):
    """4 aim brackets, each [end, corner, end] (1x coordinates). All items use the same shape so they can slide point by point between segments."""
    g, kk = v.g, v.k
    leg, PAD = 9.0 * kk, pad * kk
    if it.get("shape") in ("rect", "circle"):
        x0, y0, x1, y1 = it["rect"]
        xa, xb, ya, yb = x0 - PAD, x1 + PAD, y0 - PAD, y1 + PAD
        return [[(px + ddx * leg, py), (px, py), (px, py + ddy * leg)]
                for px, py, ddx, ddy in ((xa, ya, 1, 1), (xb, ya, -1, 1), (xb, yb, -1, -1), (xa, yb, 1, -1))]
    rc = (it["rin"] + it["rout"]) / 2.0
    hf = it["half"] + math.degrees(PAD / rc)
    T = it["rout"] - it["rin"] + 2 * PAD
    ri, ro = rc - T / 2.0, rc + T / 2.0
    a_hi, a_lo = it["ac"] + hf, it["ac"] - hf
    out = []
    for ra, aa, rdir, adir in ((ro, a_hi, -1, -1), (ro, a_lo, -1, 1), (ri, a_lo, 1, 1), (ri, a_hi, 1, -1)):
        out.append([g.pol(ra + rdir * leg, aa), g.pol(ra, aa), g.pol(ra, aa + adir * math.degrees(leg / ra))])
    return out


class Sprites:
    def __init__(s, view):
        s.v = view
        s.cache = {}

    def item(s, it):
        """base_nt (fill + border, no text) / base (with text) / hot / sel / flash. Each is (image, x, y)."""
        k = it["uid"]
        if k in s.cache:
            return s.cache[k]
        v = s.v
        OS, g, kk = v.OS, v.g, v.k
        pts, arc = item_shape(v, it)
        x0, y0, x1, y1 = bbox(pts + arc)
        res = {}

        def new():
            return LC(x0, y0, x1, y1, OS)
        L = new()
        L.fill(pts, PANEL + (225,))  # denser segment background (the screen behind used to show through and bury the text)
        col = lvcol(it)
        L.line(pts, col + (190,), 1.4, closed=True)
        L.line(arc, col + (255,), 2.0)
        res["base_nt"] = (L.done(), L.ox, L.oy)
        L = new()
        L.fill(pts, AMBER + (48,))
        L.line(pts, AMBER + (255,), 2.0, glow=170, gpx=6, closed=True)
        L.line(arc, AMBER + (255,), 3.0, glow=170, gpx=7)
        res["hot"] = (L.done(), L.ox, L.oy)
        L = new()
        L.fill(pts, AMBER + (120,))
        L.line(pts, AMBER + (255,), 2.2, glow=140, gpx=5, closed=True)
        L.line(arc, AMBER + (255,), 3.0, glow=150, gpx=7)
        res["sel"] = (L.done(), L.ox, L.oy)
        L = new()
        L.fill(pts, (255, 228, 150, 235))
        L.line(pts, (255, 255, 235, 255), 2.0, glow=220, gpx=9, closed=True)
        res["flash"] = (L.done(), L.ox, L.oy)
        res["box"] = (x0, y0, x1, y1)
        res["curve"] = curve_layout(v, it)  # per-glyph curved layout (computed once per item and cached)
        if it.get("icon") == "search":
            res["text_n"] = s.icon_search(it, TXT, res)
            res["text_h"] = s.icon_search(it, TXT_HOT, res)
        else:
            res["text_n"] = s.text(it, it["lines"], TXT, res)
            res["text_h"] = s.text(it, it["lines"], TXT_HOT, res)
        bn = Image.alpha_composite(res["base_nt"][0], res["text_n"][0])
        res["base"] = (bn, res["base_nt"][1], res["base_nt"][2])
        s.cache[k] = res
        return res

    def icon_search(s, it, col, res):
        """Magnifier icon (search button): lens circle + handle at the lower right. Same size and position as the text layer."""
        x0, y0, x1, y1 = res["box"]
        L = LC(x0, y0, x1, y1, s.v.OS)
        cx_, cy_, rad = it["circ"]
        rl = rad * 0.38
        lx, ly = cx_ - rad * 0.12, cy_ - rad * 0.12
        ring_ = [(lx + rl * math.cos(math.radians(a)), ly + rl * math.sin(math.radians(a))) for a in range(0, 360, 12)]
        L.line(ring_, col + (255,), max(1.6, rad * 0.12), closed=True)
        e = rl * 0.7071
        L.line([(lx + e, ly + e), (lx + e + rad * 0.34, ly + e + rad * 0.34)], col + (255,), max(2.0, rad * 0.16))
        return (L.done(), L.ox, L.oy)

    def text(s, it, lines, col, res, char_a=None):
        """Text-only image (same size and position as base_nt). If char_a = [[alpha per char per line]], each glyph is drawn separately."""
        v = s.v
        OS = v.OS
        x0, y0, x1, y1 = res["box"]
        L = LC(x0, y0, x1, y1, OS)
        Z = 3 * OS
        cur = res.get("curve")
        if cur:
            for (j, i, ch, x, y, ang, _w) in cur["chars"]:
                if ch == " " or j >= len(lines) or i >= len(lines[j]):
                    continue
                c2 = lines[j][i]
                if c2 == " ":
                    continue
                al = 1.0 if char_a is None else char_a[j][i]
                gi = s.glyph(it["kind"], cur["size"], c2, col, al, ang, Z)
                px, py = L.P(x, y)
                L.c.alpha_composite(gi, (int(round(px - gi.width / 2.0)), int(round(py - gi.height / 2.0))))
            return (L.done(), L.ox, L.oy)
        f = fnt(it["kind"], it["size"], Z)
        lh = it["size"] * 1.22 * Z
        wref = max(f.getlength(l) for l in it["lines"])
        wmax = int(wref) + 12
        hh = int(lh * len(lines)) + 8
        t = Image.new("RGBA", (wmax, hh), (0, 0, 0, 0))
        d = ImageDraw.Draw(t)
        for i, l in enumerate(lines):
            y = 4 + lh * (i + 0.5)
            if char_a is None:
                d.text((wmax / 2.0, y), l, font=f, fill=col + (255,), anchor="mm")
            else:
                x = wmax / 2.0 - f.getlength(it["lines"][i] if i < len(it["lines"]) else l) / 2.0
                for ci, ch in enumerate(l):
                    if ch != " ":
                        d.text((x + f.getlength(l[:ci]), y), ch, font=f, fill=col + (int(255 * char_a[i][ci]),), anchor="lm")
        t = t.rotate(it["psi"], resample=Image.BICUBIC, expand=True)
        if it.get("shape") == "rect":
            rx0, ry0, rx1, ry1 = it["rect"]
            cx, cy = (rx0 + rx1) / 2.0, (ry0 + ry1) / 2.0
        else:
            cx, cy = v.g.pol(it["rc"], it["ac"])
        px, py = L.P(cx, cy)
        L.c.alpha_composite(t, (int(round(px - t.width / 2.0)), int(round(py - t.height / 2.0))))
        return (L.done(), L.ox, L.oy)

    def glyph(s, kind, size, ch, col, al, ang, Z):
        """One glyph rotated by ang (ccw degrees), drawn at 3x. The same glyph, colour and angle is created only once."""
        key = (kind, round(size, 2), ch, col, int(al * 255), int(round(ang * 2)), Z)
        gc = s.__dict__.setdefault("_gc", {})
        im = gc.get(key)
        if im is None:
            if len(gc) > 3000:
                gc.clear()
            f = fnt(kind, size, Z)
            n = int(f.size * 2.2) + 8
            t = Image.new("RGBA", (n, n), (0, 0, 0, 0))
            ImageDraw.Draw(t).text((n / 2.0, n / 2.0), ch, font=f, fill=col + (int(255 * al),), anchor="mm")
            im = gc[key] = t.rotate(ang, resample=Image.BICUBIC, expand=False)
        return im

    def decor(s, rg, ref, ticks, q):
        """Ring decoration: inner reference arc (ref) / outer ticks (ticks, q = rotation step)."""
        key = ("d", id(rg), ref, ticks, q)
        if key in s.cache:
            return s.cache[key]
        v = s.v
        g, kk = v.g, v.k
        its = rg["items"]
        rin, rout = its[0]["rin"], its[0]["rout"]
        hi, lo = rg["a_hi"], rg["a_lo"]
        ac = (hi + lo) / 2.0
        pts = g.arc(rout + 16 * kk, lo, hi, 4) + g.arc(rin - 10 * kk, lo, hi, 4)
        x0, y0, x1, y1 = bbox(pts)
        L = LC(x0, y0, x1, y1, v.OS, M=6)
        col = lvcol(its[0])
        if ref:
            L.line(g.arc(rin - 7 * kk, lo, hi, 0.6), col + (90,), 1.0)
        if ticks:
            sft, fr = q // 2, (q % 2) * TICK_STEP
            jm = int((hi - ac) / 2.5) + 6
            for j in range(-jm, jm + 1):
                a = ac + j * 2.5 + fr
                if not (lo + 0.4 <= a <= hi - 0.4):
                    continue
                ln = 6 if (j - sft) % 5 == 0 else 3
                L.line([g.pol(rout + 8 * kk, a), g.pol(rout + (8 + ln) * kk, a)], col + (110,), 1.0)
        s.cache[key] = (L.done(), L.ox, L.oy)
        return s.cache[key]

    def wedge(s, sp, a0, a1):
        """Keep only the wedge of sp between angles a0..a1 (degrees, a0>a1) seen from the centre."""
        v = s.v
        img, ox, oy = sp
        OS = v.OS
        m = Image.new("L", img.size, 0)
        pts = [(-ox, -oy)]
        n = max(2, int(abs(a0 - a1) / 3))
        for i in range(n + 1):
            a = a0 + (a1 - a0) * i / n
            x, y = v.g.pol(2000, a)
            pts.append((x * OS - ox, y * OS - oy))
        ImageDraw.Draw(m).polygon(pts, fill=255)
        out = img.copy()
        out.putalpha(ImageChops.multiply(img.getchannel("A"), m))
        return (out, ox, oy)

    def center_mark(s):
        if "cm" in s.cache:
            return s.cache["cm"]
        v = s.v
        OS = v.OS
        L = LC(-12, -12, 12, 12, OS)
        L.dc.ellipse([*L.P(-6, -6), *L.P(6, 6)], outline=CYAN + (170,), width=L.wd(1.0))
        L.dg.ellipse([*L.P(-6, -6), *L.P(6, 6)], outline=CYAN + (110,), width=L.wd(3.0))
        L.glow_used = True
        for a, b in (((-10, 0), (-3, 0)), ((3, 0), (10, 0)), ((0, -10), (0, -3)), ((0, 3), (0, 10))):
            L.line([(0.5 + a[0], 0.5 + a[1]), (0.5 + b[0], 0.5 + b[1])], CYAN + (200,), 1.0)
        s.cache["cm"] = (L.done(), L.ox, L.oy)
        return s.cache["cm"]


# ------------------------------------------------------------------ view + motion state machine
class FanView:
    def __init__(self, vmenu, scale=1.0, area=(0, 0, 1920, 1032), center=(960, 1000), up=True, OS=1, recent=None):
        """up = open direction: True/False (up/down) or "up"/"down"/"left"/"right". recent = [{"label","name"}] recent row (newest first)."""
        self.OS = OS
        self.vmenu = vmenu
        self.g = Geo(up)
        self.sgn = self.g.sgn
        self.area = tuple(area)
        self.lay = Layout.fit(vmenu, scale, self.area, (int(round(center[0])), int(round(center[1]))), self.g, recent)
        self.cx, self.cy = int(round(self.lay.center[0])), int(round(self.lay.center[1]))  # new centre if it was moved across the axis
        self.k = self.lay.k
        self.main = self.lay.main
        self.n_main = len(self.main["items"])
        self._canvas_rect()
        self.sp = Sprites(self)
        self.decor_off = False
        self.mag_on = True  # switched off first when slow (the timer stops once the offsets are back at 0)
        self.reset()

    # # --- canvas (rectangle in fan coordinates)
    def _canvas_rect(self):
        R = self.lay.rall + 24 * self.k
        l, t, r, b = self.area
        lat, ax = R + 330.0, R + 70.0
        d = self.g.dir
        x0, x1, y0, y1 = {"up": (-lat, lat, -ax, 10.0), "down": (-lat, lat, -10.0, ax),
                          "left": (-ax, 10.0, -lat, lat), "right": (-10.0, ax, -lat, lat)}[d]
        if d != "right":
            x0 = max(x0, l - self.cx)  # nothing is drawn outside the work area (behind the dock stays as it is)
        if d != "left":
            x1 = min(x1, r - self.cx)
        if d != "down":
            y0 = max(y0, t - self.cy)
        if d != "up":
            y1 = min(y1, b - self.cy)
        self.X0, self.Y0 = int(math.floor(x0)), int(math.floor(y0))
        self.CW, self.CH = int(math.ceil(x1)) - self.X0, int(math.ceil(y1)) - self.Y0

    def screen_rect(self):
        """(x, y, w, h) in screen coordinates (1x)."""
        return (self.cx + self.X0, self.cy + self.Y0, self.CW, self.CH)

    # # --- state
    def reset(self):
        self.t = 0.0
        self.mouse = None  # fan coordinates
        self.state = "closed"        # closed / opening / open / closing
        self.oc = self.ct = 0.0
        self.eng = 0.0
        self.eng_hold = 0.0
        self.focus = {}
        self.mag = {}  # current magnetic offset {key: (dx, dy)}
        self.mag_moving = False
        self.mag_dirty = set()  # items whose position changed in this step
        self.mag_acc = set()  # items moved since the last frame() = to be recomposed (frame reads it)
        self._pf = None  # previous frame {sig, img, rects}: if only the magnetic pull changed, only changed items are recomposed
        self.last_region = None
        self.fresh = True  # did the last frame() produce a different image (if not, no need to push it to the window again)
        self.still_t = 0.0  # time the cursor has not moved
        self._mouse_prev = None
        self.mag_pending = False  # pulled items are still returning to their place
        self.hover = None
        self.hov_t = 0.0
        self.sel = None  # group whose sub ring is drawn (kept while it folds)
        self.sel_hl = None  # group confirmed in amber
        self.bsel = None
        self.bsel_hl = None
        self.tc = None  # group click clock
        self.uc = None  # bundle click clock
        self.sc, self.sdir = 0.0, 0  # level 2 clock (negative = waiting)
        self.bc, self.bdir = 0.0, 0  # level 3 clock
        self.leaf = None  # [key, clock] leaf click flash
        self.fr = None
        self.rot = 0.0
        self.sweep_wait, self.sweep_t = 0.0, None
        self.tick_a = {1: 1.0, 2: 0.0, 3: 0.0}

    # # --- item access
    def rows2(self):
        return self.lay.subs.get(self.sel, []) if self.sel is not None else []

    def rows3(self):
        return self.lay.subs3.get((self.sel, self.bsel), []) if (self.sel is not None and self.bsel is not None) else []

    def items(self, level):
        if level == 0:
            return self.lay.recent + [self.lay.search]
        if level == 1:
            return self.main["items"]
        rows = self.rows2() if level == 2 else self.rows3()
        return [it for rw in rows for it in rw["items"]]

    def item(self, key):
        if key[0] == "i":
            return self.lay.search
        lv = {"r": 0, "m": 1, "s": 2, "t": 3}[key[0]]
        its = self.items(lv)
        return its[key[1]] if 0 <= key[1] < len(its) else None

    def find(self, label):
        """Key of the visible item whose label or full name is label."""
        for lv in (3, 2, 1, 0):
            for it in self.items(lv):
                info = it.get("info") or ("",)
                if label in (it["label"], it["label"].rstrip(" ›"), info[0]):
                    return it["key"]
        return None

    def geom(self, key):
        it = self.item(key)
        if it.get("shape") in ("rect", "circle"):  # the search circle also uses the rectangular brackets (avoids a division by radius 0)
            return (1.0,) + tuple(it["rect"])
        return (0.0, it["ac"], it["half"], it["rin"], it["rout"])

    def item_point(self, key):
        """A point inside the segment (lower inner part, covers the text least), fan coordinates."""
        it = self.item(key)
        if it.get("shape") in ("rect", "circle"):
            x0, y0, x1, y1 = it["rect"]
            return ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
        return self.g.pol(it["rc"] - 10 * self.k, it["ac"] - it["half"] * 0.35)

    # # --- finding the segment under a point (inside the annular sector shape?)
    def active_levels(self):
        out = [0, 1]  # 0 = recent row + search button (the magnifier exists even without a recent row)
        if self.sel is not None and self.sdir != -1 and self.sc > FX["live_t"]:
            out.append(2)
            if self.bsel is not None and self.bdir != -1 and self.bc > FX["live_t"]:
                out.append(3)
        return out

    def deepest(self):
        lv = 1
        if self.sel_hl is not None and self.sdir != -1 and self.sc > FX["lv_deep"]:
            lv = 2
            if self.bsel_hl is not None and self.bdir != -1 and self.bc > FX["lv_deep"]:
                lv = 3
        return lv

    @staticmethod
    def inside(it, r, a, m, x=0.0, y=0.0):
        if it.get("shape") == "circle":
            cx_, cy_, rad = it["circ"]
            return math.hypot(x - cx_, y - cy_) <= rad + m
        if it.get("shape") == "rect":
            x0, y0, x1, y1 = it["rect"]
            return x0 - m <= x <= x1 + m and y0 - m <= y <= y1 + m
        da = math.degrees(m / max(it["rc"], 1.0))
        return it["rin"] - m <= r <= it["rout"] + m and abs(a - it["ac"]) <= it["half"] + da

    def hit_xy(self, x, y, prev=None):
        """Which segment is the fan point (x,y) in -> key / None. The previously hovered segment gets a 3 px margin to avoid flicker."""
        r, a = self.g.inv(x, y)
        cands = []
        for lv in reversed(self.active_levels()):
            cands += [(it["key"], it) for it in self.items(lv)]
        if prev is not None:
            for k, it in cands:
                if k == prev and self.inside(it, r, a, 3.0, x, y):
                    return k
        for k, it in cands:
            if self.inside(it, r, a, 0.0, x, y):
                return k
        return None

    def hit_screen(self, sx, sy, pad=0.0):
        if self.state not in ("opening", "open"):
            return None
        if pad:
            k = self.hit_xy(sx - self.cx, sy - self.cy)
            if k:
                return k
            for dx, dy in ((pad, 0), (-pad, 0), (0, pad), (0, -pad)):
                k = self.hit_xy(sx - self.cx + dx, sy - self.cy + dy)
                if k:
                    return k
            return None
        return self.hit_xy(sx - self.cx, sy - self.cy)

    # # --- input
    def open(self):
        if self.state in ("closed", "closing"):
            self.state, self.oc, self.ct = "opening", 0.0, 0.0

    def close(self, leaf_key=None):
        if self.state in ("open", "opening"):
            self.state, self.ct = "closing", 0.0
            if leaf_key is not None:
                self.leaf = [leaf_key, 0.0]

    def set_mouse_screen(self, sx, sy):
        self.mouse = None if sx is None else (sx - self.cx, sy - self.cy)

    def sync(self, sel, bsel):
        """Match the drawing state to the host selection state (group index, bundle index, -1 for none); starts the animation."""
        ns = sel if (sel is not None and 0 <= sel < self.n_main and sel in self.lay.subs) else None
        if ns != self.sel_hl:
            if ns is None:
                self.sel_hl = None
                if self.sel is not None:
                    self.sdir = -1
                self.bsel_hl = None
                if self.bsel is not None:
                    self.bdir = -1
            else:
                self.sel = self.sel_hl = ns
                self.tc, self.sc, self.sdir = 0.0, -FX["lv_wait"], 1
                self.bsel = self.bsel_hl = None
                self.bc, self.bdir, self.uc = 0.0, 0, None
                for kk in [kk for kk in self.focus if kk[0] in "st"]:
                    del self.focus[kk]
        nb = bsel if (bsel is not None and bsel >= 0 and self.sel_hl is not None and (self.sel_hl, bsel) in self.lay.subs3) else None
        if nb != self.bsel_hl:
            if nb is None:
                self.bsel_hl = None
                if self.bsel is not None:
                    self.bdir = -1
            else:
                self.bsel = self.bsel_hl = nb
                self.uc, self.bc, self.bdir = 0.0, -FX["lv_wait"], 1
                for kk in [kk for kk in self.focus if kk[0] == "t"]:
                    del self.focus[kk]

    # # --- one step
    def alpha_of(self, key):
        """Current alpha (0..1) of the segment: hovered = 100%, all others the same dim level."""
        base = lerp(MID, DIMV, cl(self.eng))
        return base + (1 - base) * OUT(cl(self.focus.get(key, 0.0)))

    def step(self, dt):
        s = self
        s.t += dt
        if s.mouse != s._mouse_prev:
            s._mouse_prev, s.still_t = s.mouse, 0.0
        else:
            s.still_t += dt
        if s.state == "opening":
            s.oc += dt
            if s.oc >= OPEN_T:
                s.oc, s.state = OPEN_T, "open"
        elif s.state == "closing":
            s.ct += dt
            if s.leaf:
                s.leaf[1] += dt
            if s.ct >= CLOSE_T:
                keep = s.mouse
                s.reset()
                s.mouse = keep
                return
        live = s.state in ("opening", "open") and s.oc >= FX["live_t"]
        hov = s.hit_xy(s.mouse[0], s.mouse[1], s.hover) if (live and s.mouse is not None) else None
        if hov != s.hover:
            s.hover, s.hov_t = hov, 0.0
        else:
            s.hov_t += dt
        if hov is not None:
            s.eng_hold = 0.15
        else:
            s.eng_hold = max(0.0, s.eng_hold - dt)
        tgt = 1.0 if (hov is not None or s.eng_hold > 0) else 0.0
        s.eng += cl(tgt - s.eng, -dt / FX["focus_down"], dt / FX["focus_up"])
        keys = [it["key"] for lv in (0, 1, 2, 3) for it in s.items(lv)]
        for k in keys:
            f = s.focus.get(k, 0.0)
            t = 1.0 if k == hov else 0.0
            s.focus[k] = cl(f + cl(t - f, -dt / FX["focus_down"], dt / FX["focus_up"]))
        for nm in ("tc", "uc"):
            v = getattr(s, nm)
            if v is not None:
                v += dt
                setattr(s, nm, None if v > FX["click_life"] else v)
        if s.leaf and s.state != "closing":
            s.leaf[1] += dt
            if s.leaf[1] > FX["leaf_life"]:
                s.leaf = None
        if s.sdir == 1:
            s.sc = min(s.sc + dt, 1.0)
            if s.sc >= 1.0:
                s.sdir = 0
        elif s.sdir == -1:
            s.sc -= dt * 3.0
            if s.sc <= 0:
                s.sc, s.sdir, s.sel = 0.0, 0, None
        if s.bdir == 1:
            s.bc = min(s.bc + dt, 1.0)
            if s.bc >= 1.0:
                s.bdir = 0
        elif s.bdir == -1:
            s.bc -= dt * 3.0
            if s.bc <= 0:
                s.bc, s.bdir, s.bsel = 0.0, 0, None
        deep = s.deepest()
        for lv in (1, 2, 3):
            s.tick_a[lv] = cl(s.tick_a[lv] + (dt / 0.2 if lv == deep else -dt / 0.2))
        # Magnetic pull: a tiny amount towards the cursor. Exponential smoothing, so no overshoot.
        # Only items whose position changed enter mag_dirty (to be redrawn). Click and hover tests use the original geometry (hit_xy), not the pulled one.
        live_m = s.state == "open" and s.mouse is not None and s.mag_on
        mv_ = 0.0
        s.mag_dirty = set()
        s.mag_pending = False
        for lv in s.active_levels():
            for it in s.items(lv):
                k2 = it["key"]
                tx = ty = 0.0
                if live_m:
                    cx_, cy_ = s.item_point(k2) if it.get("shape") in ("rect", "circle") else s.g.pol(it["rc"], it["ac"])
                    dx_, dy_ = s.mouse[0] - cx_, s.mouse[1] - cy_
                    d_ = math.hypot(dx_, dy_)
                    if 0.1 < d_ < MAG_R:
                        m_ = MAG_MAX * (1 - d_ / MAG_R)
                        tx, ty = dx_ / d_ * m_, dy_ / d_ * m_
                if not (tx or ty) and k2 not in s.mag:
                    continue  # far away and at rest: leave the item alone
                mx_, my_ = s.mag.get(k2, (0.0, 0.0))
                mv_ = max(mv_, abs(tx - mx_) + abs(ty - my_))
                kf = 1 - math.exp(-dt / (FX["mag_tau_on"] if (tx or ty) else FX["mag_tau_off"]))
                mx_ += (tx - mx_) * kf
                my_ += (ty - my_) * kf
                if abs(mx_) < 0.02 and abs(my_) < 0.02 and not (tx or ty):
                    s.mag.pop(k2, None)
                else:
                    s.mag[k2] = (mx_, my_)
                    if not (tx or ty):
                        s.mag_pending = True  # returning to rest
                s.mag_dirty.add(k2)
        s.mag_moving = mv_ > FX["mag_eps"]
        s.mag_acc |= s.mag_dirty  # frame() reads and clears this (so nothing is lost across several steps)
        # aim brackets: slide to the hovered item
        if hov is not None and s.item(hov) is not None:
            g = s.geom(hov)
            if s.fr is None:
                s.fr = dict(cur=g, frm=g, to=g, mt=0.0, key=hov, alpha=0.0, fresh=True)
            elif hov != s.fr["key"]:
                s.fr.update(frm=(s.fr["cur"] if s.fr["cur"][0] == g[0] else g), to=g, mt=0.0, key=hov,
                            fresh=s.fr["alpha"] < 0.05 or s.fr["cur"][0] != g[0])
            s.fr["alpha"] = min(1.0, s.fr["alpha"] + dt / FX["aim_in"])
        elif s.fr:
            s.fr["alpha"] = max(0.0, s.fr["alpha"] - dt / FX["aim_out"])
            if s.fr["alpha"] <= 0:
                s.fr = None
        if s.fr:
            s.fr["mt"] += dt
            u = OUT(cl(s.fr["mt"] / FX["aim_move"]))
            s.fr["cur"] = tuple(lerp(a, b, u) for a, b in zip(s.fr["frm"], s.fr["to"]))
        # Quiet motion (only while open, paused while an item is hovered): slow tick-ring rotation + a sweep line every 8 s
        if s.slow_ok():
            s.rot = (s.rot + dt * 360.0 / 90.0) % 360.0
            s.sweep_wait += dt
            if s.sweep_t is None and s.sweep_wait >= 8.0:
                s.sweep_t, s.sweep_wait = 0.0, 0.0
        else:
            s.sweep_wait = 0.0
        if s.sweep_t is not None:
            s.sweep_t += dt
            if s.sweep_t > 0.9 or hov is not None or s.decor_off:
                s.sweep_t = None

    def slow_ok(self):
        return (self.state == "open" and self.hover is None and self.eng < 0.5 and not self.decor_off)

    def busy(self):
        """Is another frame needed? 0 = may stop, 1 = only slow decoration (slow tick), 2 = moving."""
        s = self
        if s.state in ("opening", "closing"):
            return 2
        if s.state == "closed":
            return 0
        tg = 1.0 if (s.hover is not None or s.eng_hold > 0) else 0.0
        if abs(s.eng - tg) > 1e-3:
            return 2
        for k, f in s.focus.items():
            if abs(f - (1.0 if k == s.hover else 0.0)) > 1e-3:
                return 2
        if s.tc is not None or s.uc is not None or s.leaf or s.sweep_t is not None:
            return 2
        if s.mag_moving or s.mag_pending:
            return 2
        if s.sdir or s.bdir or s.sc < 0 or s.bc < 0:
            return 2
        if s.fr and (s.fr["alpha"] not in (0.0, 1.0) or s.fr["mt"] < FX["aim_move"] + FX["aim_settle"]):
            return 2
        if any(abs(s.tick_a[lv] - (1.0 if lv == s.deepest() else 0.0)) > 1e-3 for lv in (1, 2, 3)):
            return 2
        return 1 if (s.slow_ok() and s.still_t < FX["still_stop"]) else 0

    # # --- draw one frame
    def frame(self):
        """-> (RGBA image (OS scaled), screen x, screen y). Empty image when closed."""
        st = self.state
        if st == "closed":
            ocv = 0.0
        elif st == "closing":
            ocv = OPEN_T * (1 - IN(cl(self.ct / CLOSE_T)))
        else:
            ocv = self.oc
        dirty, self.mag_acc = self.mag_acc, set()
        pos = (self.cx + self.X0, self.cy + self.Y0)
        pf = self._pf
        sig = self._sig() if st == "open" else None
        if pf is not None and sig is not None and pf["sig"] == sig and all(k in pf["rects"] for k in dirty):
            # Nothing but the magnetic pull changed: keep the unchanged picture and recompose only the rectangles of changed items (old + new position).
            self.last_region = None
            self.fresh = bool(dirty)
            if dirty:
                pad = int(MAG_MAX * self.OS) + 3
                rs = [pf["rects"][k] for k in dirty]
                img = pf["img"]
                reg = (max(0, min(r[0] for r in rs) - pad), max(0, min(r[1] for r in rs) - pad),
                       min(img.width, max(r[2] for r in rs) + pad), min(img.height, max(r[3] for r in rs) + pad))
                cv = Canvas(self, reg)
                self._fan(cv, ocv)
                img.paste(cv.img, (reg[0], reg[1]))
                pf["rects"].update(cv.rects)
                self.last_region = reg
            return pf["img"], pos[0], pos[1]
        cv = Canvas(self)
        if ocv > 0:
            self._fan(cv, ocv)
        self._pf = dict(sig=sig, img=cv.img, rects=cv.rects) if sig is not None else None
        self.last_region = None
        self.fresh = True
        return cv.img, pos[0], pos[1]

    def _sig(self):
        """Everything except the magnetic pull that affects the image (equal = reuse the last image). Endlessly growing clocks stop at a value that no longer changes the image."""
        s = self
        fr = s.fr
        frs = None if not fr else (fr["alpha"], min(fr["mt"], FX["aim_move"] + FX["aim_settle"]), fr["cur"], fr["key"], fr["fresh"])
        return (s.oc, s.sel, s.sel_hl, s.bsel, s.bsel_hl, s.sc, s.bc, s.tc, s.uc, tuple(s.leaf) if s.leaf else None,
                s.hover, round(s.eng, 6), tuple(sorted(s.focus.items())),
                frs, s.sweep_t, int(s.rot / TICK_STEP) % 20, tuple(sorted(s.tick_a.items())), s.decor_off)

    def _ring_decor(self, cv, rows, tag, ext, tick_a, open_a):
        s = self
        for ri, rg in enumerate(rows):
            if ri == 0:
                im = s.sp.decor(rg, True, False, 0)
                s._put_ext(cv, im, rg, ext, open_a)
            if ri == len(rows) - 1 and tick_a > 0.01:
                q = int(s.rot / TICK_STEP) % 20
                im = s.sp.decor(rg, False, True, q)
                s._put_ext(cv, im, rg, ext, tick_a * open_a)

    def _put_ext(self, cv, im, rg, ext, a):
        ac = (rg["a_hi"] + rg["a_lo"]) / 2.0
        hh = (rg["a_hi"] - rg["a_lo"]) / 2.0 * ext + 0.5
        if ext < 0.999:
            im = self.sp.wedge(im, ac + hh, ac - hh)
        cv.put(im, 0, 0, a)

    def _item_alpha(self, key):
        return self.alpha_of(key)

    def _draw_item(self, cv, it, v, off, selected, clk):
        s = self
        OS, g = s.OS, s.g
        key = it["key"]
        cv.cur = key
        try:
            s._draw_item2(cv, it, v, off, selected, clk)
        finally:
            cv.cur = None

    def _draw_item2(self, cv, it, v, off, selected, clk):
        s = self
        OS, g = s.OS, s.g
        key = it["key"]
        sp = s.sp.item(it)
        A = s._item_alpha(key) * (v if FX["fade"] else (1.0 if v > 0.01 else 0.0))  # fade-in off (sliding stays)
        f = OUT(cl(s.focus.get(key, 0.0)))
        ux, uy = g.pol(1.0, it["ac"])  # outward unit vector: on appearing, the item slides in from the centre
        mg = s.mag.get(key)
        dx = int(round((-ux * off + (mg[0] if mg else 0.0)) * OS))
        dy = int(round((-uy * off + (mg[1] if mg else 0.0)) * OS))
        if f <= 0.02 and not selected and not (s.leaf and s.leaf[0] == key):
            cv.put(sp["base"], dx, dy, A)
            return
        cv.put(sp["base_nt"], dx, dy, A)
        if selected:
            sel = sp["sel"]
            us = OUT(cl(((clk if clk is not None else 9.0) - 0.05) / 0.18))
            if us < 0.999:
                a0 = it["ac"] + it["half"]
                sel = s.sp.wedge(sel, a0 + 0.01, a0 - 2 * it["half"] * us)
            cv.put(sel, dx, dy, A)
        if f > 0.02:
            cv.put(sp["hot"], dx, dy, f * v)
        # text: cached glyphs (hovering overlays amber glyphs)
        cv.put(sp["text_n"], dx, dy, A * (1 - f))
        cv.put(sp["text_h"], dx, dy, A * f)
        if clk is not None and clk < FX["flash_a"] + FX["flash_b"]:
            fl = max(0.0, 1 - abs(clk - FX["flash_a"]) / (FX["flash_a"] if clk < FX["flash_a"] else FX["flash_b"]))
            cv.put(sp["flash"], dx, dy, fl)
        if s.leaf and s.leaf[0] == key:
            lc = s.leaf[1]
            cv.put(sp["flash"], dx, dy, max(0.0, 1 - abs(lc - FX["flash_a"]) / (FX["flash_a"] if lc < FX["flash_a"] else FX["flash_b"])))

    def _level(self, cv, lv, rows, clock, clk, hl_idx):
        s = self
        OS = s.OS
        kind = {2: "s", 3: "t"}[lv]
        ext = OUT(cl(clock / FX["lv_ext"]))
        nsub = sum(len(r["items"]) for r in rows)
        stg = min(FX["lv_stg"], FX["lv_total"] / max(1, nsub - 1))
        s._ring_decor(cv, rows, (kind,), ext, s.tick_a[lv], ext)
        j = 0
        for rg in rows:
            for it in rg["items"]:
                v = OUT(cl((clock - j * stg) / FX["lv_item"]))
                sel = hl_idx is not None and it["key"][1] == hl_idx
                j += 1
                if v <= 0.01:
                    continue
                s._draw_item(cv, it, v, (1 - v) * FX["slide_sub"], sel, clk if sel else None)

    def _connector(self, cv, par, rg, ext):
        """Short connector from outside the parent segment to the inside of the next ring (straight if the parent angle is inside the ring angle range)."""
        s = self
        first = rg["items"][0]
        a_m = par["ac"]
        a_e = cl(a_m, rg["a_lo"] + 1.0, rg["a_hi"] - 1.0)
        p0, p1 = s.g.pol(par["rout"] + 7 * s.k, a_m), s.g.pol(first["rin"] - 2 * s.k, a_e)
        x0, y0, x1, y1 = bbox([p0, p1])
        if not cv.hits(x0, y0, x1, y1):
            return
        L = LC(x0, y0, x1, y1, s.OS, M=10)
        q1 = (lerp(p0[0], p1[0], ext), lerp(p0[1], p1[1], ext))
        L.line([p0, q1], CYAN + (150,), 1.0, glow=60, gpx=3)
        cv.put((L.done(), L.ox, L.oy))

    def _fan(self, cv, ocv):
        s = self
        OS = s.OS
        ext = OUT(cl(ocv / FX["ext_t"]))
        tick_a = cl((ocv - 0.14) / 0.2)
        cv.put(s.sp.center_mark(), 0, 0, min(1.0, ocv / 0.1))
        if s.lay.shifted:
            s._dock_link(cv, min(1.0, ocv / 0.1))
        s._ring_decor(cv, s.lay.main_rows, ("m",), ext, s.tick_a[1] * tick_a, 1.0)
        for j, it in enumerate(s.lay.recent):
            v = OUT(cl((ocv - FX["rec_delay"] - j * FX["rec_stg"]) / FX["item_t"]))
            if v > 0.01:
                s._draw_item(cv, it, v, (1 - v) * FX["slide_main"], False, None)
        v = OUT(cl((ocv - FX["main_delay"]) / FX["item_t"]))  # search (magnifier) button: appears together with level 1
        if v > 0.01:
            s._draw_item(cv, s.lay.search, v, (1 - v) * FX["slide_main"], False, None)
        n = s.n_main
        for i, it in enumerate(s.main["items"]):
            rank = int(abs(i - (n - 1) / 2.0))
            v = OUT(cl((ocv - FX["main_delay"] - rank * FX["main_stg"]) / FX["item_t"]))
            if v <= 0.01:
                continue
            sel = s.sel_hl == i
            s._draw_item(cv, it, v, (1 - v) * FX["slide_main"], sel, s.tc if sel else None)
            if sel and s.tc is not None:
                s._spread(cv, it, s.tc)
        if s.sel is not None and s.sc > 0:
            rows = s.rows2()
            its2 = [it for rw in rows for it in rw["items"]]
            s._level(cv, 2, rows, s.sc, s.uc, s.bsel_hl)
            s._connector(cv, s.main["items"][s.sel], rows[0], OUT(cl(s.sc / FX["lv_ext"])))
            if s.bsel_hl is not None and s.uc is not None and 0 <= s.bsel_hl < len(its2):
                s._spread(cv, its2[s.bsel_hl], s.uc)  # bundle click: ring spreads
            if s.bsel is not None and s.bc > 0:
                rows3 = s.rows3()
                if rows3:
                    s._level(cv, 3, rows3, s.bc, None, None)
                    s._connector(cv, its2[s.bsel], rows3[0], OUT(cl(s.bc / FX["lv_ext"])))
        if s.fr and s.fr["alpha"] > 0.02:
            s._aim(cv)
        if s.sweep_t is not None and ocv >= OPEN_T:
            s._sweep(cv)

    def _dock_link(self, cv, a):
        """Only when the centre was moved away from the dock: thin line between the dock position and the fan centre (so they do not look detached)."""
        s = self
        dx, dy = s.lay.dock[0] - s.cx, s.lay.dock[1] - s.cy
        n = math.hypot(dx, dy)
        if n < 8:
            return
        ux, uy = dx / n, dy / n
        p0, p1 = (ux * 9, uy * 9), (dx - ux * 14, dy - uy * 14)
        x0, y0, x1, y1 = bbox([p0, p1])
        if not cv.hits(x0, y0, x1, y1):
            return
        L = LC(x0, y0, x1, y1, s.OS, M=8)
        L.line([p0, p1], CYAN + (int(120 * a),), 1.0, glow=40, gpx=3)
        cv.put((L.done(), L.ox, L.oy))

    def _spread(self, cv, it, tc):
        u = (tc - 0.28) / 0.25
        if not (0 <= u <= 1):
            return
        s = self
        e = OUT(u)
        r = it["rout"] + 6 * s.k + e * 38
        half = it["half"] + e * 10
        pts = s.g.arc(r, it["ac"] + half, it["ac"] - half, 0.8)
        x0, y0, x1, y1 = bbox(pts)
        if not cv.hits(x0, y0, x1, y1, 16.0):
            return
        L = LC(x0, y0, x1, y1, s.OS, M=14)
        L.line(pts, AMBER + (int(230 * (1 - u)),), 2.0, glow=int(150 * (1 - u)), gpx=6)
        L.line(s.g.arc(r - 7, it["ac"] + half * 0.8, it["ac"] - half * 0.8, 0.8), AMBER + (int(150 * (1 - u)),), 1.0)
        cv.put((L.done(), L.ox, L.oy))

    def _aim(self, cv):
        s = self
        fr = s.fr
        g = s.g
        u = cl(fr["mt"] / FX["aim_move"])
        e0 = FX["aim_fresh"] if fr["fresh"] else FX["aim_near"]
        e = e0 * (1 - OUT(u))
        up = (fr["mt"] - FX["aim_move"]) / FX["aim_pulse_t"]
        pulse = 1 + FX["aim_pulse"] * math.sin(math.pi * up) if 0 <= up <= 1 else 1.0
        sc = (1 + e) * pulse
        al = fr["alpha"]
        col = (255, 214, 120)
        leg = 9.0 * s.k
        PAD = 4.0 * s.k
        flag, p1, p2, p3, p4 = fr["cur"]
        if flag > 0.5:  # recent-row (rectangular) segment
            cxm, cym = (p1 + p3) / 2.0, (p2 + p4) / 2.0
            hw, hh = ((p3 - p1) / 2.0 + PAD) * sc, ((p4 - p2) / 2.0 + PAD) * sc
            xa, xb, ya, yb = cxm - hw, cxm + hw, cym - hh, cym + hh
            x0, y0, x1, y1 = xa - 6, ya - 6, xb + 6, yb + 6
            if not cv.hits(x0, y0, x1, y1):
                return
            L = LC(x0, y0, x1, y1, s.OS, M=16)
            for px, py, ddx, ddy in ((xa, ya, 1, 1), (xb, ya, -1, 1), (xb, yb, -1, -1), (xa, yb, 1, -1)):
                L.line([(px + ddx * leg, py), (px, py), (px, py + ddy * leg)], col + (int(255 * al),), 1.8,
                       glow=int(200 * al), gpx=5)
            cv.put((L.done(), L.ox, L.oy))
            return
        ac, half, rin, rout = p1, p2, p3, p4
        rc = (rin + rout) / 2.0
        hf = (half + math.degrees(PAD / rc)) * sc
        T = (rout - rin + 2 * PAD) * sc
        ri, ro = rc - T / 2.0, rc + T / 2.0
        a_hi, a_lo = ac + hf, ac - hf
        pts = [g.pol(ro, a_hi), g.pol(ro, a_lo), g.pol(ri, a_lo), g.pol(ri, a_hi)]
        x0, y0, x1, y1 = bbox(pts + [g.pol(rc, ac)])
        if not cv.hits(x0, y0, x1, y1, 24.0):
            return
        L = LC(x0, y0, x1, y1, s.OS, M=16)
        for ra, aa, rdir, adir in ((ro, a_hi, -1, -1), (ro, a_lo, -1, 1), (ri, a_lo, 1, 1), (ri, a_hi, 1, -1)):
            corner = g.pol(ra, aa)
            rad_end = g.pol(ra + rdir * leg, aa)
            arc_end = g.arc(ra, aa, aa + adir * math.degrees(leg / ra), 0.8)
            L.line([rad_end, corner] + arc_end[1:], col + (int(255 * al),), 1.8, glow=int(200 * al), gpx=5)
        cv.put((L.done(), L.ox, L.oy))
        # (the aim line from the centre to the menu was removed on purpose; do not add it back)

    def _sweep(self, cv):
        s = self
        u = s.sweep_t / 0.9
        if not (0 <= u <= 1):
            return
        e = IN(u) * 0.35 + OUT(u) * 0.65
        its = s.main["items"]
        a = lerp(s.main["a_hi"], s.main["a_lo"], e)
        rin, rout = its[0]["rin"] - 8, its[0]["rout"] + 16 * s.k
        fade = math.sin(math.pi * u)
        g = s.g
        bb = bbox([g.pol(rin, a), g.pol(rout, a), g.pol(rin, a + 10), g.pol(rout, a + 10)])
        if not cv.hits(*bb):
            return
        L = LC(*bb, s.OS, M=8)
        for k in range(3):
            ak = a + k * 0.7
            if s.main["a_lo"] <= ak <= s.main["a_hi"]:
                L.line([g.pol(rin, ak), g.pol(rout, ak)], CYAN + (int(150 * fade * (1 - k / 3.0)),), 1.0)
        cv.put((L.done(), L.ox, L.oy))


# ------------------------------------------------------------------ composition and still rendering
def premultiplied_bgra(img):
    """RGBA image -> premultiplied BGRA bytes for UpdateLayeredWindow."""
    return img.convert("RGBa").tobytes("raw", "BGRa")


def scene(view, img, tb=48):
    """For still images (upward fan): dark background + taskbar + dock button, with the fan image on top."""
    OS = view.OS
    cx, cy = -view.X0 * OS, -view.Y0 * OS
    top = cy - 4 * OS
    im = Image.new("RGBA", (img.width, top + tb * OS), (30, 30, 30, 255))
    d = ImageDraw.Draw(im)
    d.rectangle([0, top, im.width, im.height], fill=(34, 34, 38, 255))
    d.line([0, top, im.width, top], fill=(58, 58, 64, 255))
    bx0, by0 = cx - 20 * OS, top + 4 * OS
    d.rounded_rectangle([bx0, by0, bx0 + 40 * OS, by0 + 40 * OS], radius=6 * OS, fill=(47, 47, 52, 255))
    sym = os.path.join(_FD, "seguisym.ttf")
    f = ImageFont.truetype(sym, 16 * OS) if os.path.exists(sym) else fnt("r", 16, OS)
    d.text((cx, top + 24 * OS), "☰", font=f, fill=CYAN + (255,), anchor="mm")
    im.alpha_composite(img.crop((0, 0, img.width, min(img.height, im.height))), (0, 0))
    return im


def render_still(view, sel=-1, bsel=-1, hover=None, settle=2.4):
    """One still image without a window: open, run the selection flow, put a fake mouse on the item named hover, settle for settle seconds, draw. -> (scene image, hovered key)."""
    view.reset()
    view.open()
    dt = 1.0 / 30
    for _ in range(30):
        view.step(dt)
    if sel is not None and sel >= 0:
        view.sync(sel, -1)
        for _ in range(27):
            view.step(dt)
        if bsel is not None and bsel >= 0:
            view.sync(sel, bsel)
            for _ in range(27):
                view.step(dt)
    key = None
    if hover:
        key = view.find(hover)
        if key is not None:
            view.mouse = view.item_point(key)
    for _ in range(int(settle / dt)):
        view.step(dt)
    img, _x, _y = view.frame()
    return scene(view, img), key
