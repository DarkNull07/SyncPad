# SyncPad Link: one laptop controls another (plan)

Status: built in SyncPad 0.8.0 "Link". This is the plan it was built from, kept for the reasoning behind it; the code in `host/syncpad` (link, linkinput, linkpair, linkclip, linkbackend, remotewin) is the reference where they differ.
Verified from web sources: the low-level hook timeout behaviour, and the Ctrl+Alt+Del and UAC limits. Everything else in section 1 comes from general knowledge and needs checking before it is built. Check `screen.py`, `video.py` and `remote.py` before Phase 4.

## 0. Goals
- Laptop A (the controller) drives laptop B (the target) with A's own touchpad, mouse and keyboard.
- It should feel like a second monitor. On a LAN, input should reach B within 4 ms half the time and within 12 ms 99% of the time.
- Keys must never be lost or left stuck. Clipboard and files work in both directions.
- Either laptop can control the other, and both can at the same time. The current theme and motion stay.
- Not in v1:
  - macOS and Linux.
  - The Windows secure desktop (the Ctrl+Alt+Del screen and UAC prompts), unless the optional service is added.
  - Getting around anti-cheat.

## 1. Research
### 1.1 How similar apps work
- **Mouse without Borders (PowerToys)**:
  - Low-level hooks on the controller.
  - At the screen edge it parks the local cursor and sends movement over TCP with a shared key.
  - An optional service makes it work on the secure desktop.
  - Clipboard and file drag go over a separate channel.
- **Synergy, Barrier, Input Leap, Deskflow**:
  - A server and client model. The server hooks input and keeps the cursor at the centre of the screen.
  - It sends an absolute position when the cursor enters, then relative movement, keys as scancodes, and the wheel in steps of 120.
  - The client injects input with SendInput.
  - Ctrl+Alt+Del and UAC prompts only work through a service running as SYSTEM, and Ctrl+Alt+Del also needs the SoftwareSASGeneration policy.
- **ShareMouse**: dims the inactive screen and has a drag-to-arrange monitor screen. This is the UX bar to beat.

### 1.2 Capturing input on the controller
- **The hook timeout problem (verified)**:
  - Low-level hooks (WH_MOUSE_LL and WH_KEYBOARD_LL) are the only user-mode way to stop input reaching the local laptop.
  - If a hook takes longer than `LowLevelHooksTimeout` (300 ms by default, 1000 ms at most), Windows skips it. On Windows 7 and later, Windows can silently remove the hook.
  - Python's GIL is a risk here, because the video encoder, file transfers and tkinter all compete for it.
- **Raw Input** gives true device movement, with no acceleration and high-resolution wheel values, but it cannot block input.
- **Design: use both.**
  - The hooks block input and detect edges.
  - Raw Input supplies the movement that is sent.
  - Pointer acceleration is applied on B (`raw=False`).
- **ClipCursor**: while controlling, clip A's cursor to a 1×1 rectangle. This avoids the jitter of warping the cursor back to centre. Re-apply it on display changes and focus changes.
- **Precision touchpad**:
  - One-finger movement and two-finger scroll pass through, with fractional wheel values kept.
  - Three- and four-finger gestures stay local in v1. Forwarding them through HID touchpad reports is planned for v1.1.
- **Native helper `syncpad_input.dll`** (C, about 600 lines) owns:
  - a high-priority thread running the hooks and Raw Input,
  - ClipCursor and edge detection,
  - a lock-free queue of events,
  - the panic key chord,
  - a watchdog that releases control if Python stops responding for 500 ms.

  A pure-ctypes hook remains as a fallback for development.

### 1.3 Injecting input on the target
- **Keys**: use `winput.SendInput` with scancodes (`KEYEVENTF_SCANCODE`, plus the E0 flag for extended keys). B's own keyboard layout then interprets them.
- **Windows running as administrator**: UIPI blocks injecting into elevated windows. There are two options:
  - Start SyncPad elevated through a scheduled task.
  - Add an optional SYSTEM service in v2.

  UIAccess is not possible, because it needs a signed exe installed in Program Files.
- **Ctrl+Alt+Del**: only through `SendSAS` from the service. Otherwise B shows a toast asking the user to press it on that laptop.
- **B locked or on the secure desktop**: B sends `L_STATE{locked}` and A gets control back. Detect this with `WTSRegisterSessionNotification` plus an `OpenInputDesktop` check.

### 1.4 Screen scaling (DPI) and multiple monitors
- Each side reports its monitors: position, size, DPI and a stable ID.
- Edges are matched in physical inches, so a 4K screen at 150% lines up with a 1080p screen at 100%. Gaps between screens are dead zones.
- When the cursor enters B, it is placed with an absolute position (`ABSOLUTE|VIRTUALDESK`). After that, movement is relative.
- B owns its own cursor. When it reaches the return edge, B sends `L_EDGE`, and A places its cursor at the matching point.

### 1.5 Stopping stuck keys
- Both sides track which keys and buttons are held.
- B releases everything it injected when any of these happen:
  - control is released,
  - the connection drops,
  - nothing arrives for 250 ms,
  - B locks, sleeps or switches user.
- A also checks its own modifier keys and releases them.
- A key pressed before crossing stays local, and its key-up is delivered locally.

### 1.6 Latency budget
| Step | Time |
|---|---|
| Hook to queue | under 0.1 ms |
| Python batching | under 1 ms |
| Encrypt and send | under 0.2 ms |
| Wi-Fi | 1–5 ms, with spikes when the radio saves power |
| Inject | under 0.2 ms |

Ways to keep it low:
- `full_speed()`.
- A tip in the app to turn off Wi-Fi power saving.
- Prefer Ethernet or USB tethering when available.

### 1.7 Games
- Injected input is flagged `LLMHF_INJECTED`. Competitive anti-cheat may ignore it. This is unsupported, and the flag is never hidden.
- Edge crossing is turned off while a fullscreen game is in front on A. The hotkey still works.

## 2. Modes
1. **Edge (seamless)**:
   - Push the cursor through a screen edge to move to the other laptop.
   - Crossing can need a short wait at the edge: 0, 40 or 120 ms. The default is 40 ms in corners and 0 ms elsewhere.
   - Double-tapping the edge is an option.
2. **Hotkey**: `Ctrl+Alt+→/←` cycles through laptops, and `Scroll Lock` switches to the last one.
3. **Remote window**, for a laptop that isn't next to you, on the LAN or over iroh:
   - B's H.264 screen video shows in a window on A.
   - Clicking into the window sends absolute positions.
   - An RTT pill shows the delay.
   - Moving out of the window or using the panic chord gives control back.

## 3. Pairing
- **Discovery**: the reply on UDP 47801 adds `caps:["link"]`, the host fingerprint and the device name.
- **Pairing flow**:
  1. On A, open "Add laptop" and pick B.
  2. Both laptops show the same 6-digit code, made from an X25519 exchange with HKDF.
  3. The user must confirm **on B**, the laptop that will be controlled.
  4. The PSK is stored with DPAPI as a device record with `kind="host"`.
- **Fallback**: an 8-character code that expires in 2 minutes, typed in along with B's IP address.
- **Remote (iroh)**: a pasted `syncpad://pair?...&a=host` link that carries the endpoint.
- **Permissions, set on B**:
  - "Can control this laptop" is off unless the user turns it on.
  - Clipboard is on.
  - Files ask first.
- **Loop guard**: B never forwards input it receives. Chaining laptops is planned for v2.

## 4. Protocol
New `KIND_LINK = 4` on TCP. The hello carries `role=host-link`, and link traffic uses its own HKDF labels.

| Type | Name | Contents |
|---|---|---|
| 0x40 | L_HELLO | monitors, capabilities, version |
| 0x41 | L_LAYOUT | the agreed arrangement |
| 0x42 | L_ENTER | edge, absolute x and y, epoch, modifiers held |
| 0x43 | L_LEAVE | epoch, reason |
| 0x44 | L_EDGE | B→A: side, position 0–1, monitor |
| 0x45 | L_KEY | scancode (E0/E1 bits), down, seq |
| 0x46 | L_BTN | button, down, seq |
| 0x47 | L_STATE | B→A: locked, secure desktop, elevated window in front, injection failed |
| 0x48 | L_CLIP | clipboard offer: formats, size, hash |
| 0x49 | L_CLIP_GET | uses winclip and file transfers |
| 0x4A | L_RELEASE_ALL | release every key and button |
| 0x4B | L_PING | RTT and clock offset |

- **Keys and buttons** go over TCP with `TCP_NODELAY`. Key repeat is done by B.
- **Pointer movement (UDP)**: `M_LSTATE = 0x30`, format `>BIqqqqI`. It carries epoch, total dx, total dy (64-bit, 1/256 px), total wheel, total horizontal wheel and the button mask.
  - Totals are cumulative, so lost packets heal themselves.
  - The epoch goes up on every L_ENTER.
  - The rate is up to 1 kHz, plus a 50 Hz keepalive.
  - If nothing arrives for 250 ms, B releases everything.
- **Remote window**: `M_LABS = 0x31` sends absolute x and y plus buttons.
- **Clipboard**:
  - A copy on A sends only the metadata.
  - B fetches the data when it pastes, using delayed rendering. Text under 1 MB is sent straight away.
  - Files arrive in `%TEMP%/SyncPad/drop/`.
- **Dragging files across the edge**: an OLE drop target sits on the edge of A, B shows a ghost card, and the transfer has progress. This is Phase 5.
- Write all of this into `docs/PROTOCOL.md`.

## 5. File changes
**New**
- `native/syncpad_input/`: the DLL. It exports `si_start`, `si_stop`, `si_capture`, `si_set_edges`, `si_poll`, `si_heartbeat` and `si_set_hotkeys`.
- `host/syncpad/linkinput.py`: the ctypes wrapper and the Python fallback.
- `host/syncpad/layout.py`: monitor list, arrangement, edge maths and saving.
- `host/syncpad/link.py`: `LinkController` for A and `LinkTarget` for B. It covers epochs, the UDP sender, key origin, release-all, lock handling and RTT.
- `host/syncpad/linkpair.py`: the 6-digit code pairing, the fallback code and the discovery capability.
- `host/syncpad/remotewin.py`: the remote-window viewer.
- `host/syncpad/linkclip.py`: clipboard listener, delayed rendering and file staging.
- `host/syncpad/motion.py`: spring and ease helpers, plus reduced motion.

**Changed**
- `wire.py`: `KIND_LINK`, the message constants, the `LSTATE` and `LABS` structs, and the HKDF labels.
- `winput.py`: `key_scan`, `wheel_hr`, `release_all` with tracking of held keys, and a check that `move_to` uses VIRTUALDESK.
- `config.py`: device `kind` and permissions, the layout, link hotkeys, `link_enabled` (off by default), the X25519 key, and `remote_allowed` for laptops.
- `server.py`: the `host-link` role, routing for KIND_LINK, UDP routing for `M_LSTATE` and `M_LABS`, the discovery capability, and outgoing controller connections. If the phone and a laptop both move the cursor, the last one wins.
- `remote.py`: link sessions over iroh.
- `video.py`: a stream a laptop peer can request, and a flag to include the cursor.
- `ui.py` and the tray: a "Laptops" tab, a pairing modal and capture overlays. The tray gets a "Laptops ▸" menu with Release and Pause.
- Build: bundle the DLL with PyInstaller and test that it loads from the one-file build.
- Android: show paired laptops and their link status. Optionally, send the phone's keyboard to a chosen laptop.

## 6. UI/UX (same theme)
**Theme**
- Colours:
  - BG #0D0E10
  - S1 #191B1E
  - S2 #22252A
  - S3 #30353B
  - INK #F1F3F2
  - DIM #8D949A
  - ACCENT #C8F250
  - WARN #FFB454
- Easing: `cubic-bezier(.23,1,.32,1)`.
- Press: scale to .965 over 60 ms.
- Animation loop: `after(8)`.
- Springs: stiffness 380, damping 32.
- Reduced motion follows the Windows `SPI_GETCLIENTAREAANIMATION` setting.

**Laptops tab, arrangement screen**
- Monitors appear as rounded S2 cards, sized in physical inches and labelled like "1920×1200 · 150%". This laptop's screens have a lime ring; other laptops' screens have a DIM ring.
- **Dragging a card**: it lifts (scale 1.03 with a shadow, 120 ms). Within 24 px of an edge it snaps with a spring that settles in about 220 ms, and the shared edge lights up as a 3 px lime line with a glow. Dropping in an invalid spot springs the card back.
- **Controls under the canvas**:
  - Edge · Hotkey · Window mode pills, using the tab slider animation.
  - Crossing wait.
  - Hotkeys.
  - Clipboard and files switches.
- **Status chip on each laptop**, cross-fading over 200 ms between states:
  - Searching: a DIM dot pulsing every 1.6 s.
  - Connected: a lime dot.
  - "In control": a lime pill.
  - "Locked": WARN.
  - "Offline": DIM.

**Crossing**
- **Edge glow**: a click-through strip on the screen edge. It fades to 60% lime within 8 px over 90 ms. On crossing it flashes to 100% and fades over 260 ms. B glows on its matching edge.
- **Pill on A**: shows "Controlling B · Scroll Lock to return". It slides down 14 px over 280 ms, then shrinks to a dot after 2.5 s.
- **A's screens** dim by 12% (optional, on by default).
- **B** shows a "Controlled by A" badge.

**Onboarding**
- Card 1: install SyncPad on both laptops.
- Card 2: pick the laptop from a list with a scanning shimmer.
- Card 3: match the large 6-digit code.
- Then the arrangement screen, with a ghost hand animating a drag in the style of the website's finger motif.

**Escape hatch**
- **Scroll Lock** switches control back and forth.
- **Hold Ctrl+Alt+Esc for 600 ms** to panic:
  - control comes back to A,
  - every key is released,
  - the link pauses for 10 s.

  A ring fills during the hold. The DLL handles this, so it works even if Python freezes.
- **Ctrl+Alt+Del on A** always frees the cursor.
- **Tray → Release** does the same.
- **Warnings**: "B locked, control returned", "Can't control admin window on B", "Link lost, keys released".

## 7. Security
- B accepts input only when all of these are true:
  - the laptop is paired,
  - "Can control" was turned on **on B**,
  - the session is authenticated with AES-GCM.

  Link stays off until the first pairing.
- **Lock screen, secure desktop or another user's session on B**: input stops and A is told. The Winlogon desktop is never used without the service and a separate opt-in.
- **Panic on B**: Ctrl+Alt+Esc on B blocks the controlling laptop for 30 s.
- **Keys and replay**: link traffic has its own HKDF labels, and counter nonces stop replays. Pairing codes expire after 2 minutes, with 5 tries at most.
- **Over the internet**: needs "Allow over internet" turned on for each pairing. B always shows the badge while controlled.
- **Log**: every link session is recorded: who, when and how long.

## 8. Testing
- **Latency**:
  - L_PING plus a pixel-flip test.
  - Target: under 4 ms half the time wired, under 8 ms on Wi-Fi.
  - Run 1 kHz synthetic movement for 10 minutes with 5% packet loss. B's position must not drift.
- **Stuck keys**: randomly press keys while killing the socket, Wi-Fi, process or sleep. B must have nothing held within 300 ms.
- **Hook survival**: encoder at 100% CPU for an hour. The hook must not be dropped.
- **System events**: sleep and wake, lock, user switching, plugging in a display, changing DPI.
- **DPI combinations**: 100, 125, 150 and 200% with 1, 2 and 3 monitors and mixed orientation. Entry must land within ±1 px.
- **Keyboard layouts**: US on A with DE on B, Japanese IME, AltGr, extended keys and Pause.
- **Admin windows on B**: elevated windows, UAC prompts, Ctrl+Alt+Del.
- **Both ways and mixed**: each laptop controlling the other, and the phone and a laptop together.
- **Remote window**: over iroh at 80 ms RTT.

## 9. Milestones (one developer)
| Phase | What | Days |
|---|---|---|
| P0 | Test build: DLL hooks, Raw Input, ClipCursor, panic, moving B's cursor over UDP | 3 |
| P1 | Pairing, KIND_LINK, M_LSTATE, keys over TCP, release-all, lock handling, saving | 5 |
| P2 | Layout and DPI maths, arrangement UI, edge glow, indicator, hotkey mode | 6 |
| P3 | Clipboard: text, HTML, images, files when pasted | 3 |
| P4 | Remote window: video, absolute input, iroh, RTT | 5 |
| P5 | Dragging files across the edge | 5 |
| P6 | Onboarding, phone view, reduced motion, test matrix, packaging | 5 |
| P7 | (v2) SYSTEM service for UAC, Ctrl+Alt+Del and admin windows | 7+ |

v1 (P0 to P6) takes about **32 days**.

## Risks
| Risk | Fix |
|---|---|
| Windows drops the hook under load | Native DLL with a watchdog |
| Wi-Fi power-saving jitter | Tips in the app, wired preference, RTT pill |
| Admin windows on B | The SYSTEM service or starting elevated |
| Antivirus flags a keyboard-hooking DLL | Code signing, no obfuscation |
| Touchpad gestures are hard to read | Leave them for later |
| ClipCursor resets | Re-apply it on desktop, focus and display events |
| Crossing by accident | Wait at the edge, resistance in corners, fullscreen guard |
| Anti-cheat | Unsupported |

## Sources
Verified:
- https://learn.microsoft.com/windows/win32/winmsg/lowlevelmouseproc
- https://learn.microsoft.com/windows/win32/winmsg/about-hooks
- https://blogs.msdn.microsoft.com/alejacma/2010/10/14/global-hooks-getting-lost-on-windows-7
- https://support.symless.com/hc/en-us/articles/35740420499089-How-do-I-type-Ctrl-Alt-Del-on-a-Windows-client
- https://docs.veyon.io/de/latest/_sources/admin/platform-notes.rst.txt
- https://learn.microsoft.com/en-ca/Windows/Win32/secauthn/initializing-winlogon
- https://docs.connectwise.com/ScreenConnect_Documentation/Get_started/Knowledge_base/Control_Windows_UAC_dialogs

Still to check: Raw Input (`RIDEV_INPUTSINK`), ClipCursor, touchpad HID reports, UIPI and UIAccess, SendSAS, and how Mouse without Borders, Deskflow and ShareMouse work inside.
