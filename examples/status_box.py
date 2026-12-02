# -*- coding: utf-8 -*-
"""Status box: ring gauge + step list, as a live click-through HUD window (simulated progress).

    python examples/status_box.py [--quit-after SECONDS]

Check by hand: clicks pass through the box to what is behind it, the X (top right) closes it, the cursor turns into a
move cursor on the border and dragging moves the box (position is saved).

render() is a pure function (no window), so tools/render_previews.py can draw the same picture offscreen.
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from PIL import Image, ImageDraw
from holo_hud import hudkit as K

STEPS = ['Fetch', 'Parse', 'Build', 'Test', 'Package', 'Upload']
MSGS = ['Downloading sources...', 'Reading project files...', 'Compiling 38 modules...',
        'Running the test suite...', 'Packing the artifacts...', 'Uploading to the server...']
MSG_WAIT = 'Waiting for a free worker. Continues by itself.'
MSG_DONE = 'All steps finished.'
COL = {'run': K.CYAN, 'wait': K.AMBER, 'fail': K.RED, 'done': K.CYAN}
TAG = {'run': 'ACTIVE', 'wait': 'HOLD', 'fail': 'FAULT'}
MSG_COL = {'run': (205, 232, 240, 255), 'wait': K.AMBER + (255,), 'fail': (255, 150, 140, 255), 'done': (205, 232, 240, 255)}
PW, PH = 480, 276
STEP_SEC, HOLD_AT, HOLD_SEC, REST_SEC = 1.4, 4, 1.6, 4.0
TOTAL = len(STEPS) * STEP_SEC + HOLD_SEC


def simulate(t):
    """Scripted run: (state, step index, message) at time t seconds. 'wait' = amber hold before one step."""
    acc = 0.0
    for i in range(len(STEPS)):
        if i == HOLD_AT:
            if t < acc + HOLD_SEC:
                return 'wait', i, MSG_WAIT
            acc += HOLD_SEC
        if t < acc + STEP_SEC:
            return 'run', i, MSGS[i]
        acc += STEP_SEC
    return 'done', len(STEPS) - 1, MSG_DONE


def render(state, step, elapsed, msg, spin=20.0, hover_x=False, steps=STEPS):
    """state = run | wait | fail | done. step = index of the active step (last step when done). Returns a 1x RGBA image."""
    col = COL[state]
    n = len(steps)
    done = step + (1 if state == 'done' else 0)
    L = K.Layers(PW + 2 * K.M, PH + 2 * K.M)
    s, poly, SS = K.s, K.poly, K.SS
    x0, y0, x1, y1 = K.M, K.M, K.M + PW, K.M + PH
    K.panel(L, (x0, y0, x1, y1), col, 16)
    K.x_button(L, K.x_box(x0, y0, x1), col, hover_x)

    # header: title, elapsed tag, divider with small ticks
    K.text(L, (x0 + 24, y0 + 11), 'BUILD PIPELINE', K.font('title'), (235, 250, 255, 255))
    K.text(L, (x1 - 44, y0 + 13), 'T+%02d:%02d' % (int(elapsed) // 60, int(elapsed) % 60), K.font('step'), col + (255,), 'ra')
    ly = y0 + 40
    L.c.line(s(x0 + 18, ly, x1 - 18, ly), fill=col + (90,), width=SS)
    for i in range(12):
        tx = x1 - 18 - i * 6
        L.c.line(s(tx, ly - 3, tx, ly), fill=col + (150,), width=SS)

    # ring gauge: one segment per step, tick ring, slow turning ring, counter turning fine ring, core
    import math
    cx, cy = x0 + 110, y0 + 136
    for i in range(n):
        a0, a1 = -90 + i * 360 / n + 3, -90 + (i + 1) * 360 / n - 3
        p = K._band(cx, cy, 70, 80, a0, a1)
        if i < done:
            L.c.polygon(p, fill=col + (205,))
            L.g.polygon(p, fill=col + (120,))
        elif i == done:
            L.c.polygon(p, fill=(255, 255, 255, 235) if state == 'run' else col + (255,))
            L.g.polygon(p, fill=col + (255,))
        else:
            L.c.polygon(p, fill=col + (30,))
    for i in range(72):
        a = i * 5
        r0, r1 = (61, 66) if i % 6 == 0 else (63, 66)
        ca, sa = math.cos(math.radians(a)), math.sin(math.radians(a))
        L.c.line(s(cx + r0 * ca, cy + r0 * sa, cx + r1 * ca, cy + r1 * sa), fill=col + (130,), width=SS)
    for i in range(3):
        a0 = spin + i * 120
        p = K._band(cx, cy, 51, 54, a0, a0 + 78)
        L.c.polygon(p, fill=col + (220,))
        L.g.polygon(p, fill=col + (170,))
    for i in range(6):
        a0 = -spin * 1.6 + i * 60
        L.c.polygon(K._band(cx, cy, 44, 45.5, a0, a0 + 30), fill=col + (110,))
    core = Image.new('RGBA', (L.w * SS, L.h * SS), (0, 0, 0, 0))
    ImageDraw.Draw(core).ellipse(s(cx - 40, cy - 40, cx + 40, cy + 40), fill=col + (60,))
    L.glow.alpha_composite(core)
    L.c.ellipse(s(cx - 39, cy - 39, cx + 39, cy + 39), fill=(4, 18, 34, 225), outline=col + (150,), width=SS)
    pct = int(round(100 * done / n))
    K.text(L, (cx, cy - 7), '%d%%' % pct if state != 'fail' else 'ERR', K.font('big'), (240, 252, 255, 255), 'mm')
    K.text(L, (cx, cy + 20), 'STEP %d/%d' % (min(done + 1, n), n), K.font('tag'), col + (255,), 'mm')

    # step list: check mark / active row with tag / small diamond
    lx = x0 + 218
    for i, name in enumerate(steps):
        y = y0 + 54 + i * 22
        mid = y + 10
        if i < done:
            ok = (100, 225, 215, 255) if state != 'fail' else (170, 190, 200, 255)
            L.c.line(poly([(lx, mid), (lx + 4, mid + 4), (lx + 11, mid - 5)]), fill=ok, width=2 * SS, joint='curve')
            K.text(L, (lx + 22, y), name, K.font('body'), (175, 210, 225, 255))
        elif i == done:
            L.c.polygon(poly([(lx + 16, y - 1), (x1 - 18, y - 1), (x1 - 18, y + 16), (lx + 16, y + 16)]), fill=col + (34,))
            L.c.line(s(lx + 16, y - 1, lx + 16, y + 16), fill=col + (255,), width=2 * SS)
            d = poly([(lx + 1, mid), (lx + 6, mid - 5), (lx + 11, mid), (lx + 6, mid + 5)])
            L.c.polygon(d, fill=col + (255,))
            L.g.polygon(d, fill=col + (255,))
            K.text(L, (lx + 22, y), name, K.font('bold'), (255, 255, 255, 255))
            K.text(L, (x1 - 24, y + 3), TAG[state], K.font('tag'), col + (255,), 'ra')
        else:
            L.c.polygon(poly([(lx + 3, mid), (lx + 6, mid - 3), (lx + 9, mid), (lx + 6, mid + 3)]), outline=(165, 192, 208, 210))
            K.text(L, (lx + 22, y), name, K.font('body'), (165, 192, 208, 235))

    # bottom: one message line
    by = y1 - 36
    L.c.line(s(x0 + 18, by - 3, x1 - 18, by - 3), fill=col + (70,), width=SS)
    K.text(L, (x0 + 24, by + 8), msg, K.font('msg'), MSG_COL[state])
    return K.compose(L)


class Sim:
    """Live simulation: a scripted run that repeats; the box redraws about 12 times a second while it runs."""

    def __init__(self):
        self.t0 = time.monotonic()
        self.t = 0.0

    def tick(self):
        self.t = (time.monotonic() - self.t0) % (TOTAL + REST_SEC)

    def key(self):
        state = simulate(self.t)[0]
        return (state, 'rest') if state == 'done' else (state, int(self.t * 12))

    def draw(self, win):
        state, step, msg = simulate(self.t)
        return render(state, step, min(self.t, TOTAL), msg, spin=(self.t * 40) % 360, hover_x=win.hover_x)


def main():
    qa = float(sys.argv[sys.argv.index('--quit-after') + 1]) if '--quit-after' in sys.argv else None
    sim = Sim()
    win = K.HudWindow('holo_hud_status_box', (PW, PH), sim.draw, period_ms=83, tick_fn=sim.tick, key_fn=sim.key,
                      quit_after=qa)
    win.run()


if __name__ == '__main__':
    main()
