# SyncPad laptop app: redesign directions

Open `index.html` to compare all three. Each `direction-*.html` file is a single self-contained 960×640 window mockup with no dependencies. All three share the same screens and the same motion engine. They differ in visual language and in how navigation is built.

Covered in each mockup: Overview (status, phone, laptop link, drop zone, update line), Phones (QR, USB pairing, copy link, paired list), **Laptops** (a draggable monitor arrangement with snapping, momentum projection and a glowing shared edge; a 6-digit pairing code; the release shortcut), Files (transfers with live progress), Phone screen, Settings (all six current switches, version, speed test), the **capture pill** overlay ("Preview crossing"), a **Ctrl K command palette**, and placeholder pages for upcoming sections.

The inventory comes from `host/syncpad/ui.py` (tabs Share/Phone/Pair/Settings, transfers, QR, switches, update prompt, recording prompt) and `phonetab.py` (phone storage browser).

## Directions

| | A · Refined | B · Materials | C · Bold |
|---|---|---|---|
| Feel | Today's dark and lime, made calmer and more structured | Windows 11 Mica/Acrylic, Apple source-list sidebar | Editorial: paper canvas, black bar, lime used as a fill |
| Nav | Labelled sidebar, groups Connect / Transfer / Control, Settings pinned at the bottom | Translucent sidebar, collapsible groups, search at the top | Top bar with 5 primary pills, a **More** panel, Settings on the right |
| Indicator | Inset lime bar, spring (damping 1, response 0.32 s) | Frosted capsule, same spring | Lime pill that springs horizontally |
| Capture pill | Solid lime | Frosted glass that unblurs as it arrives | Black with a lime ring |
| Risk | Lowest | Medium (needs real blur) | Highest (big change for current users) |

## Scaling to 8–12 sections

Upcoming sections are already in the navigation: Laptops (new), Clipboard history, Remote window, Phone control, Phone to phone. Files covers transfers and phone storage.

- **A**: sections are rows inside groups. Each group can hold about 5 items before it gets long. At 12 or more items, groups collapse (only the active group stays open). Ctrl K reaches everything. "Soon" items show as a dim dot, not a text badge, so labels never truncate.
- **B**: same group model. Group headers collapse with a chevron, and the sidebar scrolls under a fading top edge, not behind a hard divider. Search at the top filters the list in place. This scales the furthest; the Windows Settings app uses the same pattern.
- **C**: the bar holds at most 5 primary sections plus Settings. Every other section lives in the **More** grid panel, where each card shows its group and status. When a More section is active, the More button takes the lime pill. Users can promote sections to the bar (a planned setting). Ctrl K covers the rest.

All three directions share one source of truth for navigation, `NAV = [(group, id, label, icon, status)]`. Adding a section means adding one tuple and one page.

## Motion spec

- **Springs** use damping ratio + response (Apple model), with a semi-implicit integrator. They are interruptible and always retarget from the live value and velocity.
  - Nav indicator: damping 1.0, response 0.32 s.
  - Monitor reposition: damping 1.0, response 0.40 s. If the release was a flick over 400 px/s, damping drops to 0.8 for a small overshoot.
  - Arrangement re-centring: damping 1.0, response 0.45 s.
- **Drag**: Pointer Events with capture, 1:1 tracking that keeps the grab offset, separate X and Y springs. Velocity comes from the last 5 samples. The landing point is projected with `v/1000 · d/(1−d)`, d = 0.99, and the monitor snaps to the nearest of 12 edge slots (left/right/top/bottom × start/centre/end). Edge glow turns on within 70 px of a slot.
- **Page switch**: 10 px directional slide (direction follows nav order) plus 2 px blur and fade. Out: 180 ms. In: 420 ms `cubic-bezier(.23,1,.32,1)` (the site's ease), 20–40 ms stagger.
- **Press**: `scale(.96–.97)` on pointer-down, 100 ms ease-out. Switch knob: 350 ms `cubic-bezier(.34,1.3,.64,1)`; the knob stretches while pressed.
- **Capture pill**: drops from the top, 500 ms `cubic-bezier(.34,1.25,.64,1)`. In B it also goes from blur(8px) to sharp, so it reads as a material arriving.
- **Palette / More**: 350 ms scale .97→1 from the trigger origin, 180 ms scrim fade.
- **Reduced motion**: springs jump to their target, slides and blurs are removed, everything becomes a ≤150 ms fade, and the pulse and progress sheen stop. B also handles `prefers-reduced-transparency` by switching to solid surfaces.

## Tokens

- A: bg `#0D0E10`, surfaces `#16181B / #1E2125 / #2A2E34`, ink `#F1F3F2`, dim `#8D949A`, accent `#C8F250`, on-accent `#12150A`, warn `#FFB454`, radius 9/10/14/16.
- B: window `rgba(22,23,26,.55)` + blur 40 px saturate 160%, fills `rgba(255,255,255,.05–.10)`, separators `rgba(255,255,255,.08)`, success `#34C759`, accent `#C8F250`, radius 7/14/18, pill-shaped buttons.
- C: paper `#F4F2EC`, card `#FFFFFF`, line `#E2DFD6`, ink/deep `#0E0F0C`, dim `#6A6C63`, accent `#C8F250`, radius 14/20/24, 44 px / 800 headings at −0.04 em.
- Type: Segoe UI Variable (Text for body, Display for B and C headings), Cascadia Mono for the pairing code. Tracking is −0.02 to −0.04 em on headings and 0 on body.

## How to build it (honest trade-off)

**tkinter (current).** A is achievable: the app already draws rounded shapes as images and has an `animate()` ease loop, and a sidebar with a sliding indicator is doable. Even so, tkinter has no compositor (no transforms, opacity, or blur), uses per-widget `place()` layout, and redraws on the Tk thread. Springs at 60 fps on a Canvas are possible but fragile, and they compete with the server's UI pump. The monitor drag would be a Canvas, which works. B's blur is impossible in tkinter. C's page transitions would have to be faked.

**Recommended: move the window UI to a WebView2 front end via `pywebview`** (Edge WebView2 ships with Windows 11). Keep all Python (`server.py`, the link, the tray) as it is, and expose a small JS↔Python bridge (`window.pywebview.api`) that carries the same events `_pump` handles today. Then:
- The mockup HTML/CSS/JS becomes the real UI almost directly, with GPU-composited springs, transforms and blur.
- It shares the design language and code with `web/` (same tokens, same ease).
- Window materials: pywebview with a frameless window and `transparent=True`, plus a DWM Mica/Acrylic call through `ctypes` (`DwmSetWindowAttribute` with `DWMWA_SYSTEMBACKDROP_TYPE`), gives B its real material on Windows 11. On Windows 10 it falls back to solid.
- Costs: about 30–60 MB more RAM for the WebView2 process and roughly 150–300 ms more cold start (hide this behind the tray: create the window lazily). File drag-and-drop from Explorer works through WebView2's drop events, so the existing `WM_DROPFILES` hook would no longer be needed. The capture pill should be its own small always-on-top, click-through window (layered Win32 or a second pywebview window), so it never steals focus while you control the other laptop.
- PyInstaller packaging: add `pywebview` and the `webview` folder of HTML assets. WebView2 Runtime is preinstalled on Windows 11; Windows 10 needs the Evergreen bootstrapper.

Not recommended: Qt/PySide6 (a heavier binary, and QML would be a third UI language) or WinUI 3 via a C# shell (best native feel, but a second codebase).

**Recommendation:** Direction **B's structure (grouped sidebar + search + Ctrl K) with A's palette** is the safest strong choice, built in pywebview; C is the one that feels like the website.

**Chosen:** Direction C, built with pywebview in `host/syncpad/webui` (0.8.0). The tkinter window stays as a fallback and by turning off *Use the new window* in Settings.

## On the phone

Since 0.12 the phone app uses the same tokens (`android/app/src/main/java/dev/syncpad/app/ui/Look.kt`): black bars in both themes, a lime pill that springs between the tabs, paper or charcoal, bordered cards, pill buttons and the same switch.
The pad, the air mouse, the laptop's screen and the device map are *stages*: black in both themes. Lime cannot be read as text on paper, so text and thin icons use `Mark`, a dark green there. `LookTest` checks the contrast.

## Direction C: dark theme

C now has Light, Dark and System themes. The top-bar sun/moon button switches between light and dark. Settings → Appearance is a three-way segmented control with a sliding lime thumb. The choice is stored in `localStorage` under `syncpad-theme`, and System follows `prefers-color-scheme` live. A script in the body sets `data-theme` on `<html>` before first paint, so there is no flash. Switching cross-fades colours over 0.4 s (class `theming`); with reduced motion the switch is instant.

The dark palette keeps C's warm, editorial character: warm charcoal, not blue-black. The top bar stays the darkest layer, and cards sit one step above the canvas. Lime is still used as a fill, but it is slightly darker and less saturated so it does not glare.

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | #F4F2EC | #161512 | canvas |
| `--card` | #FFFFFF | #211F1B | cards, list rows |
| `--menu` | #FFFFFF | #262420 | More panel, palette |
| `--deep` | #0E0F0C | #0C0C0A | top bar, pill |
| `--hero` | #0E0F0C | #0D0C0A (+1px #34312B) | hero card, chips |
| `--line` | #E2DFD6 | #34312B | borders, separators |
| `--ink` | #0E0F0C | #F2EFE6 | primary text |
| `--dim` | #6A6C63 | #A9A497 | secondary text |
| `--acc` | #C8F250 | #B9DE4C | lime fill: indicator, buttons, peer monitor |
| `--accink` | #0E0F0C | #12150A | text on lime |
| `--accdim` | #3f4a1c | #34401A | secondary text on lime |
| `--btn` / hover | #0E0F0C / #2a2b26 | #34312B / #403C35 | neutral buttons |
| `--track` / on | #d5d2c8 / ink | #3A3731 / lime (dark knob) | switches |
| `--mon` / line | #2a2b26 / #44463e | #2E2B26 / #4A463E | "This laptop" card |
| `--accglow` | lime 60% | lime 38% | shared-edge glow |

WCAG contrast, measured:

| Pair | Ratio |
|---|---|
| ink on canvas (dark) | 15.88 |
| ink on card (dark) | 14.31 |
| dim on canvas / card / menu (dark) | 7.34 / 6.62 / 6.23 |
| text on lime (dark) | 11.97 |
| secondary text on lime (dark) | 7.19 |
| top-bar labels #B5B0A3 on #0C0C0A | 9.05 |
| hero secondary #9C978A on #0D0C0A | 6.71 |
| button text on #34312B | 11.27 |
| monitor caption on #2E2B26 | 5.67 |
| dim on canvas / card (light) | 4.76 / 5.33 |

Every text pair passes AA, which is 4.5:1 for normal text.

## On the website

`web/` uses the same tokens. On a computer a bar of dark glass floats at the top (lime pill, `Ctrl K` search, sun and moon); at 880 px and below a second one floats at the bottom, with the phone app's tabs.

- The opening demo is one idea: the phone's pad moves the pointer on the laptop, and the sun in that small window is the page's own theme switch. The new theme spreads from the place that was pressed.
- `theme.js` runs before the first paint. The choice is kept under `syncpad-theme`; without one the page follows the system.
- Every app picture exists twice (`pad.webp`, `pad-light.webp`), from `SiteShots`, and follows the theme.
- Moving things are springs (`spring(x, damping, response)` in `app.js`) that can be caught at any moment. They run only while they are on screen, and the opening demo rests after two rounds.
- Detail is folded into `<details>`. Search builds its list from the page itself, so new sections, answers and versions are found without a second list.
- The pad's dot grid lies behind the whole page. Its dots light up around the mouse, and a press sends a wave through them. The page has its own pointer: an exact arrow, and a ring that wraps what can be pressed. Both step aside for the demos, the search and text fields.
- A mouse wheel glides; touchpads, touch and keys are left as they are.
- With reduced motion there is no own pointer, no gliding, no waves and no little scenes on the feature phones.
