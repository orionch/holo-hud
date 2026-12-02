# -*- coding: utf-8 -*-
"""Render the preview images in docs/ offscreen (no window is created):
    docs/status_box.png   design sheet of the status box (4 states over dark and light backgrounds)
    docs/status_box.gif   animated simulated run of the status box
    docs/fan_menu.png     radial fan menu with a dummy menu, level 1 + 2 + 3 open

    python tools/render_previews.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'examples'))
from PIL import Image, ImageDraw
from holo_hud import hudkit as K
from holo_hud import fanmenu as FM
import status_box as SB
import fan_menu as FMX

DOCS = os.path.join(ROOT, 'docs')


def bg_dark(w, h):
    """plain dark grid background"""
    im = Image.new('RGBA', (w, h), (33, 40, 48, 255))
    d = ImageDraw.Draw(im)
    for x in range(0, w, 40):
        d.line((x, 0, x, h), fill=(45, 54, 64, 255))
    for y in range(0, h, 40):
        d.line((0, y, w, y), fill=(45, 54, 64, 255))
    return im


def bg_light(w, h):
    """generic light document-like background (shows the panel translucency)"""
    im = Image.new('RGBA', (w, h), (236, 238, 241, 255))
    d = ImageDraw.Draw(im)
    for y in range(24, h, 22):
        d.line((30, y, w - 60, y), fill=(190, 195, 202, 255), width=2)
    return im


def status_sheet():
    cases = [
        (bg_dark, 'run', 3, 207, 'Running the test suite...', 20),
        (bg_light, 'run', 4, 288, 'Translucent panel over a light background', 55),
        (bg_dark, 'wait', 1, 41, SB.MSG_WAIT, 90),
        (bg_dark, 'fail', 3, 263, 'Tests failed. See the log for details.', 125),
    ]
    w, h = SB.PW + 2 * K.M + 30, SB.PH + 2 * K.M + 24
    sheet = Image.new('RGBA', (w * 2, h * 2), (0, 0, 0, 255))
    for i, (bg, st, step, el, msg, spin) in enumerate(cases):
        tile = bg(w, h)
        tile.alpha_composite(SB.render(st, step, el, msg, spin=spin), (15, 12))
        sheet.paste(tile, ((i % 2) * w, (i // 2) * h))
    out = os.path.join(DOCS, 'status_box.png')
    sheet.convert('RGB').save(out)
    return out


def status_gif(fps=12):
    W, H = 580, 360
    bg = bg_dark(W, H)
    frames = []
    t = 0.0
    end = SB.TOTAL + 2.0
    while t < end:
        state, step, msg = SB.simulate(t)
        im = SB.render(state, step, min(t, SB.TOTAL), msg, spin=(t * 40) % 360)
        f = bg.copy()
        f.alpha_composite(im, ((W - im.size[0]) // 2, (H - im.size[1]) // 2))
        frames.append(f.convert('RGB'))
        t += 1.0 / fps
    pal = Image.new('RGB', (W, H * 3))
    for i, n in enumerate((6, len(frames) // 2, len(frames) - 1)):     # palette from a few representative frames
        pal.paste(frames[n], (0, H * i))
    pal = pal.quantize(colors=256, method=Image.MEDIANCUT)
    out = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    path = os.path.join(DOCS, 'status_box.gif')
    out[0].save(path, save_all=True, append_images=out[1:], duration=int(1000 / fps), loop=0, optimize=False)
    return path, len(out)


def fan_png():
    area = (0, 0, 1000, 640)
    view = FM.FanView(FMX.build_menu(), 1.0, area, (500, 588), 'up', OS=2,
                      recent=[{'label': 'Browser', 'name': 'Browser'}, {'label': 'Terminal', 'name': 'Terminal'},
                              {'label': 'Settings', 'name': 'Settings'}])
    img, key = FM.render_still(view, sel=0, bsel=5, hover='Recorder')
    path = os.path.join(DOCS, 'fan_menu.png')
    img.convert('RGB').save(path)
    return path, img.size, key


if __name__ == '__main__':
    os.makedirs(DOCS, exist_ok=True)
    print(status_sheet())
    print(status_gif())
    print(fan_png())
