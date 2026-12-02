# -*- coding: utf-8 -*-
"""Radial fan menu in its own click-through-where-empty window, with a dummy 3-level menu.

    python examples/fan_menu.py [--quit-after SECONDS] [--dir up|down|left|right]

Click a group to open its second ring, click a name ending in a chevron to open the third ring, click a leaf to print its
name and close. Esc or a click outside closes. The window is a per-pixel-alpha layered window: transparent pixels pass
clicks to whatever is behind, and the menu never takes the keyboard focus.

build_menu() is shared with tools/render_previews.py. FanWindow is a small host you can copy: it feeds mouse, clicks and
time into holo_hud.fanmenu.FanView and puts each frame on screen with UpdateLayeredWindow.
"""
import ctypes
import os
import sys
import time
import tkinter as tk
from ctypes import wintypes

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from holo_hud import fanmenu as FM
from holo_hud import hudkit as K        # reused for the win32 declarations and the work-area helper

u32, g32 = K.u32, K.g32


def leaf(name, kind='command'):
    return {'label': name, 'bundle': False, 'info': (name, kind, '')}


def bundle(name, names):
    ch = [{'label': n, 'info': (n, 'command', '')} for n in names]
    return {'label': name + ' ›', 'bundle': True, 'children': ch, 'info': (name, 'bundle - %d items' % len(ch), '')}


def group(name, nodes):
    return {'label': name, 'nodes': nodes, 'info': (name, 'group - %d items' % len(nodes), '')}


def build_menu():
    """Dummy menu tree: 5 groups -> items -> bundles (level 3). Schema = see Layout in holo_hud/fanmenu.py."""
    return [
        group('Apps', [leaf('Browser'), leaf('Editor'), leaf('Terminal'), leaf('Calculator'), leaf('Notepad'),
                       bundle('Media', ['Player', 'Recorder', 'Converter'])]),
        group('Files', [leaf('Documents'), leaf('Downloads'), leaf('Pictures'), leaf('Recycle Bin'),
                        bundle('Archive', ['Zip folder', 'Unzip here', 'Backup now'])]),
        group('System', [leaf('Settings'), leaf('Task Manager'), leaf('Device Manager'), leaf('Network'),
                         bundle('Power', ['Sleep', 'Restart', 'Shut down'])]),
        group('Tools', [leaf('Screenshot'), leaf('Color Picker'), leaf('Clipboard'), leaf('Timer'), leaf('Notes')]),
        group('Help', [leaf('Documentation'), leaf('Shortcuts'), leaf('About')]),
    ]


class Layered:
    """One premultiplied-BGRA DIB pushed to a layered window with UpdateLayeredWindow."""
    VP = ctypes.c_void_p

    def __init__(self):
        self.dib = None

    def prepare(self, hwnd):
        ex = u32.GetWindowLongPtrW(hwnd, K.GWL_EXSTYLE)
        # layered + no activate + tool window; NOT transparent: segments must receive clicks
        ex = (ex | K.WS_EX_LAYERED | K.WS_EX_NOACTIVATE | K.WS_EX_TOOLWINDOW) & ~K.WS_EX_TRANSPARENT
        u32.SetWindowLongPtrW(hwnd, K.GWL_EXSTYLE, ex)

    def push(self, hwnd, img, x, y):
        w, h = img.size
        if self.dib is None or self.dib[0] != (w, h):
            self.free()
            sdc = u32.GetDC(None)
            mdc = g32.CreateCompatibleDC(sdc)
            bmi = K.BITMAPINFOHEADER(ctypes.sizeof(K.BITMAPINFOHEADER), w, -h, 1, 32, 0, w * h * 4, 0, 0, 0, 0)
            bits = self.VP()
            hbm = g32.CreateDIBSection(sdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
            old = g32.SelectObject(mdc, hbm)
            u32.ReleaseDC(None, sdc)
            self.dib = ((w, h), mdc, hbm, old, bits)
        data = FM.premultiplied_bgra(img)
        ctypes.memmove(self.dib[4], data, len(data))
        pt, sz, src = wintypes.POINT(x, y), wintypes.SIZE(w, h), wintypes.POINT(0, 0)
        u32.UpdateLayeredWindow(hwnd, None, ctypes.byref(pt), ctypes.byref(sz), self.dib[1], ctypes.byref(src), 0,
                                ctypes.byref(K.BLEND(0, 0, 255, 1)), 2)

    def free(self):
        if self.dib:
            _, mdc, hbm, old, _b = self.dib
            g32.SelectObject(mdc, old)
            g32.DeleteObject(hbm)
            g32.DeleteDC(mdc)
            self.dib = None


class FanWindow:
    """Hosts a FanView: pointer polling, hit testing, selection flow, frame loop, Esc / outside click to close."""

    def __init__(self, vmenu, direction='up', quit_after=None):
        self.vmenu = vmenu
        self.recent = []                         # newest first: [{"label", "name"}]
        self.sel, self.bsel = -1, -1
        self.chosen = None
        self.quit_after = quit_after
        self.ly = Layered()
        self.root = tk.Tk()
        self.root.withdraw()
        area = K.primary_work_area()
        cx = (area[0] + area[2]) // 2
        if direction == 'up':
            center = (cx, area[3] - 30)
        elif direction == 'down':
            center = (cx, area[1] + 30)
        elif direction == 'left':
            center = (area[2] - 30, (area[1] + area[3]) // 2)
        else:
            center = (area[0] + 30, (area[1] + area[3]) // 2)
        self.view = FM.FanView(vmenu, 1.0, area, center, direction, recent=self.recent)
        self.win = tk.Toplevel(self.root)
        self.win.overrideredirect(True)
        self.win.attributes('-topmost', True)
        self.win.bind('<ButtonPress-1>', self.on_press)
        self.last = 0.0
        self.prev_down = True                    # ignore the click that started the program
        self.prev_esc = bool(u32.GetAsyncKeyState(0x1B) & 0x8000)
        self.hwnd = 0
        self.shown = False

    # ---- window plumbing
    def present(self, img, x, y):
        if self.hwnd == 0:
            v = self.view
            sx, sy, w, h = v.screen_rect()
            self.win.geometry('%dx%d%+d%+d' % (w, h, sx, sy))
            self.win.update_idletasks()
            self.hwnd = u32.GetAncestor(self.win.winfo_id(), 2) or self.win.winfo_id()
            self.ly.prepare(self.hwnd)
        self.ly.push(self.hwnd, img, x, y)
        if not self.shown:
            u32.ShowWindow(self.hwnd, 4)         # SW_SHOWNOACTIVATE
            u32.SetWindowPos(self.hwnd, K.HWND_TOPMOST, 0, 0, 0, 0, K.SWP_NOMOVE | K.SWP_NOSIZE | K.SWP_NOACTIVATE)
            self.shown = True

    # ---- clicks
    def on_press(self, e):
        v = self.view
        if v.state not in ('opening', 'open'):
            return
        key = v.hit_screen(e.x_root, e.y_root)
        if key is None:
            return
        kind, i = key
        if kind == 'm':                          # group: toggle the second ring
            self.sel = -1 if self.sel == i else i
            self.bsel = -1
            v.sync(self.sel, self.bsel)
        elif kind == 's':
            node = self.vmenu[self.sel]['nodes'][i]
            if node.get('bundle'):               # bundle: toggle the third ring
                self.bsel = -1 if self.bsel == i else i
                v.sync(self.sel, self.bsel)
            else:
                self.choose(key, node['label'])
        elif kind == 't':
            self.choose(key, self.vmenu[self.sel]['nodes'][self.bsel]['children'][i]['label'])
        elif kind == 'r':
            self.choose(key, self.recent[i]['name'])
        elif kind == 'i':
            self.choose(key, 'Search')
        self.kick()

    def choose(self, key, name):
        print(name, flush=True)
        self.chosen = name
        self.recent[:] = ([{'label': name, 'name': name}] + [r for r in self.recent if r['name'] != name])[:5]
        self.view.close(leaf_key=key)

    # ---- frame loop
    def kick(self):
        self.root.after(1, self.tick)

    def tick(self):
        v = self.view
        now = time.perf_counter()
        dt = min(0.12, max(0.001, now - self.last)) if self.last else 1.0 / 60
        self.last = now
        try:
            esc = bool(u32.GetAsyncKeyState(0x1B) & 0x8000)
            down = bool(u32.GetAsyncKeyState(0x01) & 0x8000)
            pt = wintypes.POINT()
            u32.GetCursorPos(ctypes.byref(pt))
            if v.state in ('opening', 'open'):
                v.set_mouse_screen(pt.x, pt.y)
                if (esc and not self.prev_esc) or (down and not self.prev_down and v.hit_screen(pt.x, pt.y) is None):
                    v.close()                    # Esc or a click outside the segments
            self.prev_esc, self.prev_down = esc, down
            v.step(dt)
            img, x, y = v.frame()
            if v.state == 'closed':
                self.root.destroy()
                return
            if v.fresh or not self.shown:
                self.present(img, x, y)
        except tk.TclError:
            return
        wait = FM.FPS_MS if v.busy() == 2 else 33   # the pointer is polled, so keep a light tick while open
        self.root.after(wait, self.tick)

    def run(self):
        self.view.open()
        if self.quit_after:
            self.root.after(int(self.quit_after * 1000), self.view.close)
        self.kick()
        self.root.mainloop()
        self.ly.free()


if __name__ == '__main__':
    qa = float(sys.argv[sys.argv.index('--quit-after') + 1]) if '--quit-after' in sys.argv else None
    d = sys.argv[sys.argv.index('--dir') + 1] if '--dir' in sys.argv else 'up'
    FanWindow(build_menu(), d, qa).run()
