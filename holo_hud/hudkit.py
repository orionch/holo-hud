# -*- coding: utf-8 -*-
r"""holo_hud.hudkit: common frame for HUD boxes.
Layered window (tk message loop + Pillow picture + UpdateLayeredWindow), click-through, X to close,
move cursor on the border and drag to move, position saved, one instance, log. No Qt.

Skeleton for a new HUD (copy this):
    import time
    from holo_hud import hudkit as K
    PW, PH = 300, 160                                   # panel size (1x px); the picture adds K.M on every side
    def draw(win):                                      # win.hover_x = cursor on the X; return 1x RGBA image
        L = K.Layers(PW + 2 * K.M, PH + 2 * K.M); x0, y0, x1, y1 = K.M, K.M, K.M + PW, K.M + PH
        K.panel(L, (x0, y0, x1, y1), K.CYAN, 12)
        K.text(L, (x0 + 20, y0 + 11), 'TITLE', K.font('title'), (235, 250, 255, 255))
        K.x_button(L, K.x_box(x0, y0, x1), K.CYAN, win.hover_x)
        return K.compose(L)
    win = K.HudWindow('my_hud', (PW, PH), draw, period_ms=1000, tick_fn=lambda: None, key_fn=lambda: int(time.time()))
    win.run()       # does not return; closes on the X. Another copy running = exits quietly (mutex).
Redraw happens only when key_fn() or the X hover changes (or win.invalidate()). win.resize(new_panel_h) grows downward.
Position file %LOCALAPPDATA%\<name>\pos.json {x, top}; log %LOCALAPPDATA%\<name>\<name>.log.
"""
import os, sys, json, time, ctypes
from ctypes import wintypes

u32 = ctypes.windll.user32
k32 = ctypes.windll.kernel32
g32 = ctypes.windll.gdi32

from PIL import Image, ImageDraw, ImageFont, ImageFilter
import tkinter as tk

# ---------------------------------------------------------------- constants
CYAN, AMBER, RED, BLUE = (0, 225, 255), (255, 178, 40), (255, 64, 56), (64, 140, 255)
PANEL_RGB, PANEL_ALPHA = (5, 14, 28), 160
SS = 3                      # drawing scale (everything is drawn 3x and shrunk)
M = 18                      # margin around the panel for the glow
BLUR_SOFT, BLUR_WIDE = 5, 11
XB = (30, 8, 10, 28)        # X button: x from the panel's right edge (30..10), y from its top (8..28)
EDGE_OUT, EDGE_IN = 5, 7    # border band, px outside / inside the panel outline
CORNER = 12                 # default distance from the screen corner
FD = os.path.join(os.environ.get('WINDIR') or r'C:\Windows', 'Fonts')       # system fonts, never bundled
_FONT_FILES = {'title': ('malgunbd.ttf', 15), 'body': ('malgun.ttf', 12), 'bold': ('malgunbd.ttf', 12),
               'msg': ('malgun.ttf', 11), 'small': ('malgun.ttf', 10), 'tiny': ('malgun.ttf', 9),
               'big': ('bahnschrift.ttf', 28), 'num': ('bahnschrift.ttf', 20), 'step': ('bahnschrift.ttf', 13),
               'tag': ('bahnschrift.ttf', 10), 'label': ('bahnschrift.ttf', 11)}
_fonts = {}


def font(kind, size=None):
    """kind = key of _FONT_FILES, or a font file name with size. Falls back through malgun -> segoe -> arial (bold variants
    for bold files) and finally Pillow's default font when a file is missing."""
    k = (kind, size)
    if k in _fonts:
        return _fonts[k]
    fn, sz = _FONT_FILES[kind] if kind in _FONT_FILES else (kind, size or 12)
    if size and kind in _FONT_FILES:
        sz = size
    bold = 'bd' in fn or 'bahn' in fn
    f = None
    for name in (fn,) + (('malgunbd.ttf', 'segoeuib.ttf', 'arialbd.ttf') if bold else ('malgun.ttf', 'segoeui.ttf', 'arial.ttf')):
        try:
            f = ImageFont.truetype(os.path.join(FD, name), sz * SS)
            break
        except OSError:
            continue
    if f is None:
        f = ImageFont.load_default(sz * SS)
    _fonts[k] = f
    return f


# ---------------------------------------------------------------- drawing (Pillow, 3x coordinates)
def s(*v):
    return [x * SS for x in v]


def poly(pts):
    return [(x * SS, y * SS) for x, y in pts]


def chamfer_pts(x0, y0, x1, y1, c):
    return [(x0 + c, y0), (x1, y0), (x1, y1 - c), (x1 - c, y1), (x0, y1), (x0, y0 + c)]


def mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


class Layers:
    """three drawing layers at SS x: base (panel fill), glow (blurred later), crisp (lines, text). w, h = 1x size."""

    def __init__(self, w, h):
        self.w, self.h = w, h
        W, H = w * SS, h * SS
        self.base = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        self.glow = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        self.crisp = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        self.b = ImageDraw.Draw(self.base)
        self.g = ImageDraw.Draw(self.glow)
        self.c = ImageDraw.Draw(self.crisp)


def panel(L, box, col, ch=12):
    """chamfered panel: fill, faint grid, frame, bright corner brackets. box = (x0,y0,x1,y1) in 1x"""
    x0, y0, x1, y1 = box
    W, H = L.w * SS, L.h * SS
    shape = poly(chamfer_pts(x0, y0, x1, y1, ch))
    L.b.polygon(shape, fill=PANEL_RGB + (PANEL_ALPHA,))
    grid = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    for x in range(x0, x1, 18):
        gd.line(s(x, y0, x, y1), fill=col + (11,), width=SS)
    for y in range(y0, y1, 18):
        gd.line(s(x0, y, x1, y), fill=col + (11,), width=SS)
    mask = Image.new('L', (W, H), 0)
    ImageDraw.Draw(mask).polygon(shape, fill=255)
    L.base.paste(Image.alpha_composite(L.base, grid), (0, 0), mask)
    L.g.line(shape + shape[:1], fill=col + (150,), width=2 * SS)
    L.c.line(shape + shape[:1], fill=col + (95,), width=SS)
    n = 20
    for pts in ([(x0, y0 + ch + n), (x0, y0 + ch), (x0 + ch, y0), (x0 + ch + n, y0)],
                [(x1 - n, y0), (x1, y0), (x1, y0 + n)],
                [(x0, y1 - n), (x0, y1), (x0 + n, y1)],
                [(x1, y1 - ch - n), (x1, y1 - ch), (x1 - ch, y1), (x1 - ch - n, y1)]):
        L.g.line(poly(pts), fill=col + (255,), width=4 * SS, joint='curve')
        L.c.line(poly(pts), fill=col + (255,), width=2 * SS, joint='curve')


def x_box(x0, y0, x1):
    """box of the X button for a panel (x0,y0)-(x1,..) in 1x"""
    return (x1 - XB[0], y0 + XB[1], x1 - XB[2], y0 + XB[3])


def x_button(L, box, col, hover=False):
    bx0, by0, bx1, by1 = box
    sh = poly(chamfer_pts(bx0, by0, bx1, by1, 4))
    if hover:
        L.c.polygon(sh, fill=col + (70,))
        L.g.line(sh + sh[:1], fill=col + (200,), width=2 * SS)
    L.c.line(sh + sh[:1], fill=col + (230 if hover else 120,), width=SS)
    k = 5
    for pts in (((bx0 + k, by0 + k), (bx1 - k, by1 - k)), ((bx1 - k, by0 + k), (bx0 + k, by1 - k))):
        L.c.line(poly(pts), fill=(255, 255, 255, 255) if hover else col + (255,), width=2 * SS)
        L.g.line(poly(pts), fill=col + (160,), width=3 * SS)


def text(L, xy, string, f, fill, anchor='la', glow=0):
    """fill = RGBA. glow = alpha of a glow copy (0 = none)"""
    L.c.text(s(*xy), string, font=f, fill=fill, anchor=anchor)
    if glow:
        L.g.text(s(*xy), string, font=f, fill=tuple(fill[:3]) + (glow,), anchor=anchor)


def text_w(f, string):
    return f.getlength(string) / SS


def fit(string, f, maxw):
    """cut from the end with an ellipsis so it is at most maxw wide (1x px)"""
    if text_w(f, string) <= maxw:
        return string
    while len(string) > 1 and text_w(f, string + '…') > maxw:
        string = string[:-1]
    return string + '…'


def wrap(string, f, widths):
    """greedy character wrap into at most len(widths) lines (width of line i = widths[i]); the last line gets an ellipsis"""
    lines, cur, i, used = [], '', 0, 0
    for ch in string:
        if text_w(f, cur + ch) > widths[i] and cur:
            if i == len(widths) - 1:
                lines.append(fit(string[used:], f, widths[i]))
                return lines
            lines.append(cur)
            used += len(cur)
            cur, i = '', i + 1
            if ch == ' ':
                used += 1
                continue
        cur += ch
    lines.append(cur)
    return lines


def _arc(cx, cy, r, a0, a1, n=40):
    import math
    return [((cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n))) * SS,
             (cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / n))) * SS) for i in range(n + 1)]


def _band(cx, cy, r0, r1, a0, a1):
    return _arc(cx, cy, r1, a0, a1) + _arc(cx, cy, r0, a1, a0)


def ring_gauge(L, cx, cy, r, value, col, label='', segs=10, vtext=None):
    """still version of the status_ui gauge: segmented outer ring (value 0..100 fills it), tick ring,
    two fixed fine rings, dark core with a big number and a small label. r = outer radius (1x px)."""
    import math
    k = r / 80.0
    done = value / 100.0 * segs if value is not None else 0
    for i in range(segs):
        a0 = -90 + i * 360 / segs + 3
        a1 = -90 + (i + 1) * 360 / segs - 3
        p = _band(cx, cy, 70 * k, 80 * k, a0, a1)
        if i + 1 <= done + 1e-6:
            L.c.polygon(p, fill=col + (205,))
            L.g.polygon(p, fill=col + (120,))
        elif i < done:                                    # partly filled segment: bright
            L.c.polygon(p, fill=(255, 255, 255, 235))
            L.g.polygon(p, fill=col + (255,))
        else:
            L.c.polygon(p, fill=col + (30,))
    for i in range(72):
        a = i * 5
        r0, r1 = (61, 66) if i % 6 == 0 else (63, 66)
        ca, sa = math.cos(math.radians(a)), math.sin(math.radians(a))
        L.c.line(s(cx + r0 * k * ca, cy + r0 * k * sa, cx + r1 * k * ca, cy + r1 * k * sa), fill=col + (130,), width=SS)
    for i in range(3):
        a0 = 20 + i * 120
        p = _band(cx, cy, 51 * k, 54 * k, a0, a0 + 78)
        L.c.polygon(p, fill=col + (220,))
        L.g.polygon(p, fill=col + (170,))
    for i in range(6):
        a0 = -32 + i * 60
        L.c.polygon(_band(cx, cy, 44 * k, 45.5 * k, a0, a0 + 30), fill=col + (110,))
    core = Image.new('RGBA', (L.w * SS, L.h * SS), (0, 0, 0, 0))
    ImageDraw.Draw(core).ellipse(s(cx - 40 * k, cy - 40 * k, cx + 40 * k, cy + 40 * k), fill=col + (60,))
    L.glow.alpha_composite(core)
    L.c.ellipse(s(cx - 39 * k, cy - 39 * k, cx + 39 * k, cy + 39 * k), fill=(4, 18, 34, 225), outline=col + (150,), width=SS)
    vt = vtext if vtext is not None else ('--' if value is None else '%d' % round(value))
    text(L, (cx, cy - 6 * k), vt, font('num'), (240, 252, 255, 255), 'mm')
    if label:
        text(L, (cx, cy + 20 * k), label, font('tag'), col + (255,), 'mm')


def bar(L, box, frac, col):
    """horizontal gauge bar: dim track + bright fill with glow. box = (x0,y0,x1,y1) 1x, frac 0..1"""
    x0, y0, x1, y1 = box
    frac = 0.0 if frac is None else max(0.0, min(1.0, frac))
    L.c.rectangle(s(x0, y0, x1, y1), fill=col + (30,), outline=col + (70,), width=SS)
    if frac > 0:
        xe = x0 + max(2, (x1 - x0) * frac)
        L.c.rectangle(s(x0, y0, xe, y1), fill=col + (205,))
        L.g.rectangle(s(x0, y0, xe, y1), fill=col + (140,))


def compose(L):
    """glow blur at 1x + shrink -> final 1x RGBA image"""
    W1, H1 = L.w, L.h
    gl = L.glow.resize((W1, H1), Image.BOX)
    soft, wide = gl.filter(ImageFilter.GaussianBlur(BLUR_SOFT)), gl.filter(ImageFilter.GaussianBlur(BLUR_WIDE))
    img = Image.alpha_composite(Image.alpha_composite(wide, L.base.resize((W1, H1), Image.LANCZOS)), soft)
    return Image.alpha_composite(img, L.crisp.resize((W1, H1), Image.LANCZOS))


# ---------------------------------------------------------------- win32 plumbing
GWL_EXSTYLE = -20
WS_EX_NOACTIVATE, WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT = 0x08000000, 0x80000, 0x80, 0x20
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_NOZORDER = 0x1, 0x2, 0x10, 0x4
HWND_TOPMOST = -1
VP = ctypes.c_void_p
u32.GetAncestor.restype = wintypes.HWND
u32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
u32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
u32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
u32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
u32.GetDC.restype = VP
u32.ReleaseDC.argtypes = [VP, VP]
g32.CreateCompatibleDC.restype = VP
g32.CreateCompatibleDC.argtypes = [VP]
g32.CreateDIBSection.restype = VP
g32.CreateDIBSection.argtypes = [VP, VP, wintypes.UINT, ctypes.POINTER(VP), VP, wintypes.DWORD]
g32.SelectObject.restype = VP
g32.SelectObject.argtypes = [VP, VP]
g32.DeleteObject.argtypes = [VP]
g32.DeleteDC.argtypes = [VP]
u32.GetForegroundWindow.restype = wintypes.HWND
u32.SetForegroundWindow.argtypes = [wintypes.HWND]
u32.IsWindow.argtypes = [wintypes.HWND]
u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
u32.MonitorFromRect.restype = VP
u32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
u32.MonitorFromPoint.restype = VP
u32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
k32.CreateMutexW.restype = wintypes.HANDLE


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', wintypes.DWORD), ('biWidth', ctypes.c_long), ('biHeight', ctypes.c_long),
                ('biPlanes', wintypes.WORD), ('biBitCount', wintypes.WORD), ('biCompression', wintypes.DWORD),
                ('biSizeImage', wintypes.DWORD), ('biXPelsPerMeter', ctypes.c_long), ('biYPelsPerMeter', ctypes.c_long),
                ('biClrUsed', wintypes.DWORD), ('biClrImportant', wintypes.DWORD)]


class BLEND(ctypes.Structure):
    _fields_ = [('BlendOp', ctypes.c_ubyte), ('BlendFlags', ctypes.c_ubyte), ('SourceConstantAlpha', ctypes.c_ubyte),
                ('AlphaFormat', ctypes.c_ubyte)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT), ('rcWork', wintypes.RECT), ('dwFlags', wintypes.DWORD)]


u32.UpdateLayeredWindow.argtypes = [wintypes.HWND, VP, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE), VP,
                                    ctypes.POINTER(wintypes.POINT), wintypes.DWORD, ctypes.POINTER(BLEND), wintypes.DWORD]
u32.GetMonitorInfoW.argtypes = [VP, ctypes.POINTER(MONITORINFO)]


def work_area_of(x, y, w, h, nearest=True):
    """work area (l,t,r,b) of the monitor the rect is on (nearest one when it is off every screen); None if not on any (nearest=False)"""
    rc = wintypes.RECT(x, y, x + w, y + h)
    hm = u32.MonitorFromRect(ctypes.byref(rc), 2 if nearest else 0)
    if not hm:
        return None
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    u32.GetMonitorInfoW(hm, ctypes.byref(mi))
    r = mi.rcWork
    return (r.left, r.top, r.right, r.bottom)


def primary_work_area():
    rc = wintypes.RECT()
    u32.SystemParametersInfoW(0x30, 0, ctypes.byref(rc), 0)
    return (rc.left, rc.top, rc.right, rc.bottom)


class HudWindow:
    """size = (panel w, panel h) in 1x px. draw_fn(win) -> 1x RGBA image of (w + 2M, h + 2M).
    tick_fn() runs every period_ms (read data there); key_fn() -> hashable, redraw only when it (or the X hover) changes."""

    def __init__(self, name, size, draw_fn, period_ms=1000, pos_default='top-right', tick_fn=None, key_fn=None,
                 quit_after=None):
        self.name, self.draw_fn, self.period = name, draw_fn, period_ms
        self.tick_fn, self.key_fn, self.pos_default = tick_fn, key_fn, pos_default
        self.pw, self.ph = size
        self.quit_after = quit_after
        self.state_dir = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), name)
        self.pos_file = os.path.join(self.state_dir, 'pos.json')
        self.log_file = os.path.join(self.state_dir, name + '.log')
        # one instance (named mutex dies with the process)
        self._mutex = k32.CreateMutexW(None, False, 'Local\\%s_single_instance' % name)
        if k32.GetLastError() == 183:
            sys.exit(0)
        os.makedirs(self.state_dir, exist_ok=True)
        self.hover_x = False
        self.zone = None
        self.press = None
        self.drag = None
        self.dragging = False
        self.through = True
        self.dib = None
        self.img = None
        self.key = None
        self.dirty = True
        self.pos = (0, 0)           # (x, top) of the picture; top never moves except by dragging
        self.last_top = 0.0
        self.last_clamp = 0.0
        self.root = None

    # ---- log
    def log(self, msg):
        try:
            if os.path.exists(self.log_file) and os.path.getsize(self.log_file) > 1048576:
                with open(self.log_file, 'rb') as f:
                    f.seek(-262144, 2)
                    tail = f.read()
                with open(self.log_file, 'wb') as f:
                    f.write(tail[tail.find(b'\n') + 1:])
            with open(self.log_file, 'a', encoding='utf-8') as f:
                f.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg))
        except Exception:
            pass

    # ---- public
    def invalidate(self):
        self.dirty = True

    def resize(self, panel_h):
        """change the panel height: the top edge stays, the box grows downward"""
        if panel_h != self.ph:
            self.ph = panel_h
            self.dirty = True

    def run(self):
        k32.SetPriorityClass(k32.GetCurrentProcess(), 0x4000)      # BELOW_NORMAL
        prev = u32.GetForegroundWindow()
        self.root = r = tk.Tk()
        r.withdraw()
        r.update_idletasks()
        self.give_back(prev)
        r.overrideredirect(True)
        r.bind('<ButtonPress-1>', self.on_press)
        r.bind('<B1-Motion>', self.on_drag)
        r.bind('<ButtonRelease-1>', self.on_release)
        if self.tick_fn:
            self.tick_fn()
        self.redraw(force=True)
        w, h = self.img.size
        self.pos = self.load_pos(w, h)
        r.geometry('%dx%d+%d+%d' % (w, h, self.pos[0], self.pos[1]))
        r.update_idletasks()
        hw = self.hwnd()
        ex = u32.GetWindowLongPtrW(hw, GWL_EXSTYLE) | WS_EX_NOACTIVATE | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT
        u32.SetWindowLongPtrW(hw, GWL_EXSTYLE, ex)
        self.push(255)
        u32.ShowWindow(hw, 4)                                       # SW_SHOWNOACTIVATE
        u32.SetWindowPos(hw, HWND_TOPMOST, self.pos[0], self.pos[1], w, h, SWP_NOACTIVATE)
        self.push(255)
        self.give_back(prev)
        self.log('start pos=%s size=%s' % (self.pos, (w, h)))
        r.after(self.period, self.tick)
        r.after(100, self.zone_tick)
        if self.quit_after:
            r.after(int(self.quit_after * 1000), self.close)
        r.mainloop()

    # ---- window helpers
    def give_back(self, prev):
        if not prev or not u32.IsWindow(prev):
            return
        for _ in range(20):
            if u32.GetForegroundWindow() == prev:
                return
            u32.SetForegroundWindow(prev)
            time.sleep(0.01)

    def hwnd(self):
        return u32.GetAncestor(self.root.winfo_id(), 2) or self.root.winfo_id()

    def load_pos(self, w, h):
        try:
            d = json.load(open(self.pos_file))
            x, top = int(d['x']), int(d['top'])
        except Exception:
            wa = primary_work_area()
            if self.pos_default == 'top-left':
                x = wa[0] + CORNER - M
            else:
                x = wa[2] - w + M - CORNER
            top = wa[1] + CORNER - M
        return self.clamp(x, top, w, h, strict=True)

    def clamp(self, x, top, w, h, strict=False):
        """pull the picture back so the panel is inside the work area of the monitor it is on.
        strict=False (periodic check): only when the panel has (almost) left every monitor."""
        wa = work_area_of(x + M, top + M, w - 2 * M, h - 2 * M)
        if not strict:
            vis = work_area_of(x + w // 2 - 30, top + M, 60, 30, nearest=False)
            if vis is not None:
                return (x, top)
        l, t, r, b = wa
        nx = min(max(x, l - M), max(l - M, r - w + M))
        nt = min(max(top, t - M), max(t - M, b - h + M))
        return (nx, nt)

    def set_pos(self, x, top):
        self.pos = (x, top)
        u32.SetWindowPos(self.hwnd(), None, x, top, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOZORDER)
        self.push(255)

    def save_pos(self):
        try:
            tmp = self.pos_file + '.tmp'
            with open(tmp, 'w') as f:
                f.write(json.dumps({'x': self.pos[0], 'top': self.pos[1]}))
            os.replace(tmp, self.pos_file)
        except Exception as e:
            self.log('pos save failed %r' % e)

    # ---- picture
    def redraw(self, force=False):
        key = (self.key_fn() if self.key_fn else None, self.hover_x, self.ph)
        if not force and not self.dirty and key == self.key:
            return False
        self.key, self.dirty = key, False
        self.img = self.draw_fn(self)
        return True

    def push(self, alpha=255):
        img = self.img
        w, h = img.size
        if self.dib is None or self.dib[0] != (w, h):
            self.free_dib()
            sdc = u32.GetDC(None)
            mdc = g32.CreateCompatibleDC(sdc)
            bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, w * h * 4, 0, 0, 0, 0)
            bits = VP()
            hbm = g32.CreateDIBSection(sdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
            old = g32.SelectObject(mdc, hbm)
            u32.ReleaseDC(None, sdc)
            self.dib = ((w, h), mdc, hbm, old, bits)
        data = img.convert('RGBa').tobytes('raw', 'BGRa')
        ctypes.memmove(self.dib[4], data, len(data))
        pt, sz, src = wintypes.POINT(*self.pos), wintypes.SIZE(w, h), wintypes.POINT(0, 0)
        u32.UpdateLayeredWindow(self.hwnd(), None, ctypes.byref(pt), ctypes.byref(sz), self.dib[1], ctypes.byref(src), 0,
                                ctypes.byref(BLEND(0, 0, alpha, 1)), 2)

    def free_dib(self):
        if self.dib:
            _, mdc, hbm, old, _b = self.dib
            g32.SelectObject(mdc, old)
            g32.DeleteObject(hbm)
            g32.DeleteDC(mdc)
            self.dib = None

    def refresh(self, force=False):
        """redraw if needed and put it on the screen (size change keeps the top edge)"""
        old = self.img.size if self.img else None
        if self.redraw(force):
            w, h = self.img.size
            if (w, h) != old:
                self.root.geometry('%dx%d+%d+%d' % (w, h, self.pos[0], self.pos[1]))
                u32.SetWindowPos(self.hwnd(), HWND_TOPMOST, self.pos[0], self.pos[1], w, h, SWP_NOACTIVATE)
            self.push(255)

    # ---- timers
    def tick(self):
        try:
            if self.tick_fn:
                self.tick_fn()
            self.refresh()
        except tk.TclError:
            return
        except Exception as e:
            self.log('tick error %r' % e)
        try:
            now = time.monotonic()
            if now - self.last_top >= 2.0 and not self.dragging:       # keep on top (no focus steal)
                self.last_top = now
                u32.SetWindowPos(self.hwnd(), HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            if now - self.last_clamp >= 5.0 and not self.dragging:     # screens changed -> bring it back
                self.last_clamp = now
                w, h = self.img.size
                np_ = self.clamp(self.pos[0], self.pos[1], w, h)
                if np_ != self.pos:
                    self.log('clamp %s -> %s' % (self.pos, np_))
                    self.set_pos(*np_)
                    self.save_pos()
        except tk.TclError:
            return
        except Exception as e:
            self.log('topmost/clamp error %r' % e)
        self.root.after(self.period, self.tick)

    # ---- mouse: click-through except on the X and on the border
    def set_through(self, on):
        if on == self.through:
            return
        self.through = on
        hw = self.hwnd()
        ex = u32.GetWindowLongPtrW(hw, GWL_EXSTYLE)
        ex = ex | WS_EX_TRANSPARENT if on else ex & ~WS_EX_TRANSPARENT
        u32.SetWindowLongPtrW(hw, GWL_EXSTYLE, ex)

    def zone_at(self, px, py):
        w, h = self.img.size
        x0, y0 = self.pos[0] + M, self.pos[1] + M
        x1, y1 = self.pos[0] + w - M, self.pos[1] + h - M
        if x1 - XB[0] - 3 <= px <= x1 - XB[2] + 3 and y0 + XB[1] - 3 <= py <= y0 + XB[3] + 3:
            return 'x'
        outer = x0 - EDGE_OUT <= px <= x1 + EDGE_OUT and y0 - EDGE_OUT <= py <= y1 + EDGE_OUT
        inner = x0 + EDGE_IN < px < x1 - EDGE_IN and y0 + EDGE_IN < py < y1 - EDGE_IN
        return 'edge' if outer and not inner else None

    def zone_tick(self):
        try:
            if self.drag is None:
                pt = wintypes.POINT()
                u32.GetCursorPos(ctypes.byref(pt))
                z = self.zone_at(pt.x, pt.y)
                if z != self.zone:
                    old, self.zone = self.zone, z
                    self.set_through(z is None)
                    self.root.config(cursor={'x': 'hand2', 'edge': 'fleur'}.get(z, ''))
                    if 'x' in (old, z):
                        self.hover_x = (z == 'x')
                        self.refresh()
        except tk.TclError:
            return
        except Exception as e:
            self.log('zone tick error %r' % e)
        self.root.after(50, self.zone_tick)

    def on_press(self, e):
        z = self.zone_at(e.x_root, e.y_root)
        self.press = z
        self.dragging = False
        self.drag = (e.x_root, e.y_root, self.pos[0], self.pos[1]) if z == 'edge' else None

    def on_drag(self, e):
        if not self.drag:
            return
        dx, dy = e.x_root - self.drag[0], e.y_root - self.drag[1]
        if not self.dragging and max(abs(dx), abs(dy)) < 3:
            return
        self.dragging = True
        self.set_pos(self.drag[2] + dx, self.drag[3] + dy)

    def on_release(self, e):
        if self.dragging:
            self.save_pos()
        if self.press == 'x' and self.zone_at(e.x_root, e.y_root) == 'x':
            self.close()
            return
        self.press = None
        self.drag = None
        self.dragging = False

    def close(self):
        self.log('closed (X or quit_after)')
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        os._exit(0)
