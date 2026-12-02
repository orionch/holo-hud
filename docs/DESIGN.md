# Design spec

The rules every Holo HUD box follows. New HUDs use these as defaults; deviate only on purpose and say why.
`holo_hud/hudkit.py` implements sections 1 and 2, `holo_hud/fanmenu.py` implements section 3.

## 1. Window behaviour (all HUDs)

- **Built with**: tkinter (message loop and mouse only) + Pillow drawing + ctypes `UpdateLayeredWindow`
  (premultiplied BGRA, `ULW_ALPHA`). No Qt.
- **Style**: `WS_EX_NOACTIVATE | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT`.
  Never steals focus (`SW_SHOWNOACTIVATE`; if Tk takes focus anyway, give it back), not in the taskbar, always on top
  (re-raised with `HWND_TOPMOST` every 2 s, except while dragging), worker process priority `BELOW_NORMAL`.
- **Translucent**: panel alpha 160/255 (the background shows through).
- **Click-through**: on by default; clicking on the box clicks the window behind it. The cursor position is checked every
  50 ms; click-through is switched off only over the X button and the border band.
- **Border drag**: when the cursor is in the band 5 px outside / 7 px inside the panel outline it turns into a move cursor
  (fleur); dragging more than 3 px moves the box; on release `%LOCALAPPDATA%\<name>\pos.json` `{x, top}` is saved.
- **Close X**: top right, 20x20 (30..10 px from the panel's right edge, 8..28 px from its top), hand cursor, brightens on
  hover. It closes only when both the press and the release happen inside the X.
- **Size**: fixed by default. A HUD whose height changes keeps its top edge and grows downward (never grows upward and
  shrinks again). No large windows that cover the screen, no full-height windows: shrink the content instead.
- **Position**: first start = top right of the primary monitor's work area, margin 12. At start and on display changes, if
  the box is off screen it is pulled back into the work area of a visible monitor (monitors can have negative coordinates).
- **Single instance**: named mutex `Local\<name>_single_instance`; if one is already running the second copy exits quietly.
- **Log**: `%LOCALAPPDATA%\<name>\<name>.log`.
- **Animation budget**: a resident HUD does not animate all the time; it redraws only when data or hover changes. A short
  slide when a value changes (about 0.6 s, ease-out, 20 fps, then stop) is allowed, but redrawing everything on every frame
  costs about 250 ms per picture, so cache the static layers and text pieces and draw only the moving parts (about 9 ms per
  frame, about 4.5% CPU). Only progress displays (a job status box) may run the turning rings at 12 fps.
- **Do not**: reserve work area (AppBar), steal focus, use an opaque large window that blocks clicks, leave a test window
  running.

## 2. Design elements

- **Panel**: navy `(5,14,28)`, alpha 160. Top-left and bottom-right corners cut off (chamfer 12..16), a faint grid (18 px,
  alpha 11), bright bracket marks on all four corners (length 20..26).
- **Glow**: a glow layer shrunk to 1x gets two Gaussian blurs (5 px and 11 px); composition order wide -> base -> soft -> crisp.
- **Supersampling**: draw at 3x (`SS=3`), shrink with LANCZOS. Cache frames and text.
- **Ring gauge**: outer ring split into as many segments as there are steps (r 70..80, 3 degrees between segments), 72 ticks
  (a long tick every 6th), a centre circle (r 40) with a big number and a small label.
- **List**: a check mark for finished steps, a highlighted band plus a tag for the active row (ACTIVE / HOLD / FAULT; a system
  monitor uses NOMINAL / WARN / CRIT), a small diamond for waiting steps.
- **Bottom**: one message line and, if needed, a corner-cut button. A time tag at the right of the header (`T+mm:ss`, `5s`, ...).

### Colour rules: one colour at a time, the state colours the whole box

| Colour | RGB | Meaning |
|---|---|---|
| Cyan | `(0,225,255)` | running / normal |
| Amber | `(255,178,40)` | waiting for the user / warning |
| Red | `(255,64,56)` | failed / danger |
| Blue | `(64,140,255)` | idle but healthy (when it must differ from the cyan of "running") |

Text: title near-white `(235,250,255)`, body `(205,232,240)`, dim `(125,170,190)`.

### Fonts

Title and body use Malgun Gothic (`malgunbd.ttf`, `malgun.ttf`), numbers and Latin tags use Bahnschrift (`bahnschrift.ttf`,
falling back to Malgun Gothic when missing). All fonts come from `%WINDIR%\Fonts` by name; none are bundled. Sizes: title 15,
body 12, message 11, big number 28, tag 10..11.

## 3. Radial fan menu

This section is the design spec for menus that fan out from a HUD. For plain rows or grids of buttons the emphasis, colour,
focus, glow and motion rules apply unchanged; only the arrangement differs.
It uses the same colours, fonts and drawing method as the box HUDs (draw at 3x and shrink with LANCZOS, composite layers,
layered window); only the shape is circular.

- **Window**: `UpdateLayeredWindow` with per-pixel alpha (never colour-key transparency: edges become jagged). Pixels with alpha
  0 pass clicks through to the window behind; only segments and arcs receive them. Never steals focus (NOACTIVATE), always on top.
- **Shape**: an upward arc around a point above the dock button. The opening angle fits the number of items: 3 degrees between
  segments, segment length fits its text (do not spread wide), at most 140 degrees (160 for sub levels). The radius is
  computed from the sum of segment lengths and the angle.
- **Three ring layers**: (1) an inner thin reference arc (1 px, alpha 90); (2) the main arc, one broken cell per item (3 degrees
  between cells, 1.5 px, alpha 200); (3) an outer tick arc (short tick 3 px, long tick 6 px, every 2.5 degrees, a long tick every
  5th, alpha 110). A small cross and ring r 6 at the centre point.
- **Items are text** (no icon drawings: with many similar functions icons cannot be told apart). Each item is a ring segment
  (annular sector) laid along the arc, with the text inside. The segment length differs per item (text width + padding). Long
  text may use two lines.
- **Display names**: shorter is better but long names are allowed. In sub menus the leading words shared with the group name
  are dropped ("Network Connect" under "Network" becomes "Connect"). Hand-written display names win over automatic ones.
- **Focus: exactly two levels.** The hovered item is sharp (alpha 100%, glow); every other item is dimmed to the same level
  (alpha about 45%). No distance-based gradient blur (no flashlight effect). If the mouse is over no item, all items use the
  default brightness (alpha about 75%).
- **Hover / selection colour**: the hovered item is amber. A click = amber confirmation + the sub menu opens. Sub menus follow the
  same focus rule.
- **Aim frame**: a bracket frame around the hovered item glides from item to item (aim point movement); see "Motion" below.
- **Level 1** is always split into an inner and an outer row. Fan text size = setting `text_scale` (default 1.25); segment
  thickness, length and gaps scale with it.
- **Colours per level** (segment border and arc; the segment background is not filled, the dark panel shows): level 1 and the recent
  row = cyan, level 2 = mint green, level 3 = violet (`LV_COL`). Hover and selection are amber at every level.
- **Text never leaves its segment**: each text is rotated to follow the segment's arc (border line) so that it fits inside (it is
  not fixed horizontal). Glyphs are placed one by one along the fan arc (curved text), bending about 60% of the arc curvature.
  One reading direction per fan: the glyph top points away from the fan centre (towards the centre only when opening downward;
  never upside down). The recent row uses straight text.
- **Levels**: up to three (1 main menu -> 2 group -> 3 sub bundle). Big groups are split into level-3 bundles instead of folding
  into two rows. A bundle item ends in a chevron, a click opens a third arc outside it. Level-3 display names also drop leading
  words shared with the bundle name.
- **Effects**: two-level dimming, amber hover, aim bracket movement, magnetic pull (weak), slide-in on appearing, tick-ring
  decoration, execute flash. Left out: fade-in (segments appear at once, only sliding; `FX["fade"] = False`), text scramble
  reveal, info tooltips.
- **Recent row**: inside the level-1 arc (between dock and arc) up to 5 recently used items in a straight horizontal line, the
  newest leftmost. The label is the last item name only ("Programs > Calculator" shows "Calculator"). A click runs at once, no
  tooltip. Nothing is drawn without history.
- **Dock anchoring**: the fan centre sits on the dock button. If the dock is near a screen edge, the opening angle is rotated
  towards the open side and only the recent row is pushed into the screen. Moving the centre away from the dock (with a link
  line) is only for real corners where it still does not fit. If level 2 does not fit the angle range in one row, do not push it
  outwards; use two rows.
- **Direction**: the taskbar position is detected at run time and the fan opens to the opposite side; the recent row runs parallel to
  the taskbar (horizontal: newest at the left, vertical: newest at the top). Magnetic pull stays weak (at most 2..3 px, almost no
  wobble when returning; an 8 px pull with big wobble was too shaky and rejected). No other effects (flashlight, glitch, ...).
  Effects save resources: timers stop when closed or idle, about 30 fps, item pictures are cached.
- **Glow**: only for active elements (main arc, hovered cell): two blurs (wide at low alpha + a 1 px bright line). No permanent glow.
- **Motion** (easing curves: decelerate `(0,0,0.2,1)` and accelerate `(0.4,0,1,1)` only; new input continues from the current value):
  - Open about 400 ms: the arc draws from the middle to both sides -> ticks spread -> items appear with a 30..50 ms stagger.
    Close about 200 ms in reverse (accelerate).
  - Aim frame: one frame moves to the hovered item in 180..240 ms (decelerate, overshoot at most 5%), starting 10..15% larger
    than the target and settling with a 1.06x pulse of 120 ms. If another item is hovered mid-move it turns around on the spot.
    Avoid 2..4 px hesitation at borders.
  - Focus change: 120..160 ms when entering, 200 ms when leaving.
  - Click: amber flash 100 ms -> segment fill sweep 180 ms -> ring spread 250 ms, then the sub menu grows outward from the parent
    segment at 220 ms per item with a 30..50 ms stagger (within 400 ms in total).
  - While open only, at most two quiet motions: a very slow tick-ring rotation (one turn per 60..120 s) and a sweep line passing
    every 8 s. Both pause while an item is hovered. When closed nothing moves.
  - Animation never blocks input.
- **At rest only the dock button is visible** (the centre of the fan). The fan opens on a click on the button, never by hovering.
  Hover effects only apply after it opened. A text input is not part of level 1; it opens only from the magnifier circle button
  in the free space on the open axis between the level-1 arc and the recent row (a magnifier icon, not the word "Input").
- **Sharpness**: all lines are drawn at 3x resolution and shrunk. 1 px straight lines snap to half pixels, arcs and diagonals use
  1.25..1.5 px.
