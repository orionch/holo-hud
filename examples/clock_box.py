# -*- coding: utf-8 -*-
"""Smallest HUD: one box with a clock. Check by hand: clicks go through the box to what is behind it; the X (top right)
closes; the cursor turns into a move cursor on the border and dragging moves the box (position saved).

    python examples/clock_box.py [--quit-after SECONDS] [--name STATE_NAME]
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from holo_hud import hudkit as K

PW, PH = 240, 90


def draw(win):
    L = K.Layers(PW + 2 * K.M, PH + 2 * K.M)
    x0, y0, x1, y1 = K.M, K.M, K.M + PW, K.M + PH
    K.panel(L, (x0, y0, x1, y1), K.CYAN, 12)
    K.text(L, (x0 + 20, y0 + 11), 'HUD DEMO', K.font('title'), (235, 250, 255, 255))
    K.x_button(L, K.x_box(x0, y0, x1), K.CYAN, win.hover_x)
    K.text(L, (x0 + 20, y0 + 44), 'Click-through - drag the border', K.font('small'), (200, 225, 238, 255))
    K.text(L, (x0 + 20, y0 + 62), time.strftime('%H:%M:%S'), K.font('step'), K.CYAN + (255,))
    return K.compose(L)


if __name__ == '__main__':
    qa = float(sys.argv[sys.argv.index('--quit-after') + 1]) if '--quit-after' in sys.argv else None
    name = sys.argv[sys.argv.index('--name') + 1] if '--name' in sys.argv else 'holo_hud_clock_box'
    K.HudWindow(name, (PW, PH), draw, period_ms=1000, key_fn=lambda: int(time.time()), quit_after=qa).run()
