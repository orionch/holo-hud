# Holo HUD

A small kit for translucent, click-through sci-fi HUD boxes on Windows, plus a radial "fan" menu renderer.
Everything is drawn with Pillow (3x supersampled, glow layers) and shown with a layered window
(`UpdateLayeredWindow`) hosted by plain tkinter. No Qt, no extra dependencies besides Pillow.

![status box](docs/status_box.png)

![status box animation](docs/status_box.gif)

![fan menu](docs/fan_menu.png)

## Features

- **HudWindow**: layered window with per-pixel alpha (panel alpha 160), click-through, always on top, never takes focus,
  not in the taskbar.
- Close **X** button, **drag by the border** (move cursor appears on the border band), position saved to
  `%LOCALAPPDATA%\<name>\pos.json`, pulled back on screen when monitors change.
- One instance per name (named mutex), rotating log file, redraw only when your key function changes.
- **Drawing helpers**: `panel` (chamfered frame, grid, corner brackets), `ring_gauge`, `bar`, `text`, `fit`, `wrap`,
  `compose` (glow blur + shrink). Colours: cyan / amber / red / blue.
- **fanmenu**: radial fan menu with up to 3 levels, curved text along the arc, two-level focus (hovered item sharp and
  amber, the rest dimmed), gliding aim brackets, magnetic pull, open/close animation, recent row, search button. The
  renderer has no window code; it can also render still images offscreen.
- System fonts only (Malgun Gothic / Bahnschrift / Segoe UI from `%WINDIR%\Fonts`, with fallbacks). No font files are bundled.

## Requirements

Windows 10/11, Python 3.9+. Install with `pip install git+https://github.com/orionch/holo-hud` (pulls in Pillow; tkinter ships with the standard Windows Python installer), or clone and run the examples directly.

## Quick start

```python
import time
from holo_hud import hudkit as K

PW, PH = 300, 160                                   # panel size (1x px); the picture adds K.M on every side

def draw(win):                                      # win.hover_x = cursor is on the X; return a 1x RGBA image
    L = K.Layers(PW + 2 * K.M, PH + 2 * K.M)
    x0, y0, x1, y1 = K.M, K.M, K.M + PW, K.M + PH
    K.panel(L, (x0, y0, x1, y1), K.CYAN, 12)
    K.text(L, (x0 + 20, y0 + 11), 'TITLE', K.font('title'), (235, 250, 255, 255))
    K.text(L, (x0 + 20, y0 + 50), time.strftime('%H:%M:%S'), K.font('num'), K.CYAN + (255,))
    K.x_button(L, K.x_box(x0, y0, x1), K.CYAN, win.hover_x)
    return K.compose(L)

K.HudWindow('my_hud', (PW, PH), draw, period_ms=1000, key_fn=lambda: int(time.time())).run()   # closes on the X
```

Run the examples from the repository root:

```
python examples/clock_box.py     [--quit-after N]
python examples/status_box.py    [--quit-after N]   # ring gauge + step list, simulated progress
python examples/fan_menu.py      [--quit-after N] [--dir up|down|left|right]
python tools/render_previews.py                     # regenerates docs/*.png and docs/*.gif without a window
```

## API overview

`holo_hud.hudkit`

| Name | Purpose |
|---|---|
| `HudWindow(name, (w, h), draw_fn, period_ms, pos_default, tick_fn, key_fn, quit_after)` | the window; `.run()`, `.invalidate()`, `.resize(h)`, `.close()` |
| `Layers(w, h)` | three 3x layers: base (fill), glow, crisp (lines, text) |
| `panel`, `x_box`, `x_button` | frame and close button |
| `ring_gauge`, `bar` | gauges |
| `text`, `font`, `text_w`, `fit`, `wrap` | text helpers (font kinds: `title body bold msg small tiny big num step tag label`) |
| `compose(L)` | glow blur at 1x + shrink, returns the final 1x RGBA image |
| `CYAN AMBER RED BLUE`, `PANEL_RGB`, `PANEL_ALPHA`, `SS`, `M` | constants |

`holo_hud.fanmenu` (Pillow + math only)

| Name | Purpose |
|---|---|
| `FanView(vmenu, scale, area, center, up, OS, recent)` | layout + motion state machine |
| `view.open() / close(leaf_key) / step(dt) / frame()` | `frame()` returns `(RGBA image, screen x, screen y)` |
| `view.set_mouse_screen(x, y)`, `view.hit_screen(x, y)`, `view.sync(sel, bsel)` | feed the mouse, find the segment under it, open sub rings |
| `render_still(view, sel, bsel, hover)` | one offscreen picture (open, select, hover, settle) |
| `premultiplied_bgra(img)` | bytes for `UpdateLayeredWindow` |
| `set_text_scale(v)`, `FX` | text scale and the table of effect timings |

The menu is a plain list: `[{"label": "Apps", "nodes": [{"label": "Browser", "bundle": False},
{"label": "Media ›", "bundle": True, "children": [{"label": "Player"}]}]}]`.
`examples/fan_menu.py` contains a complete host (window, pointer polling, click flow, Esc / outside click).

Design rules (window behaviour, colours, fan menu motion): [docs/DESIGN.md](docs/DESIGN.md).

## License

MIT, see [LICENSE](LICENSE).

---

## 한국어 요약

윈도우용 반투명 클릭 통과 HUD 상자와 부채꼴 메뉴 그리기 도구입니다. Pillow 로 그리고(3배 해상도), tkinter 가 띄우는
레이어드 창(`UpdateLayeredWindow`)에 올립니다. Windows 10/11, Python 3.9 이상, `pip install pillow` 만 필요합니다.

- 창: 뒤 창으로 클릭 통과, 오른쪽 위 X 로 닫기, 테두리를 끌어 이동(위치 저장), 중복 실행 방지, 항상 위, 포커스 안 뺏음.
- 그림 도구: 모서리를 깎은 패널, 원형 게이지, 막대, 글자, 글로우 합성.
- 부채꼴 메뉴: 최대 3단계, 호를 따라 휘는 글자, 두 단계 초점(올린 항목만 선명), 조준 꺾쇠 이동.
- 글꼴은 `%WINDIR%\Fonts` 의 시스템 글꼴을 이름으로 쓰며 글꼴 파일은 포함하지 않습니다.

예제: `python examples/status_box.py`, `python examples/fan_menu.py`. 디자인 규칙은 [docs/DESIGN.md](docs/DESIGN.md)(영문).
