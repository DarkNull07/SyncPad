# SyncPad

Your Android phone as a trackpad, keyboard, air mouse, presenter, gamepad, shortcut deck,
file/clipboard link and screen viewer for a Windows laptop. Over Wi-Fi, USB or Bluetooth.
The laptop can show and control the phone too and remembers what you copied. Two phones can send files straight to each other, without a laptop.
And with **Laptop Link**, two Windows laptops share one mouse and keyboard, or one shows and controls the other in a window.

**Download: [syncpad-dark.vercel.app](https://syncpad-dark.vercel.app)**, or from [Releases](https://github.com/DarkNull07/SyncPad/releases).

- Laptop: `SyncPad.exe`, Windows 10 or 11, 64-bit
- Phone: `SyncPad.apk`, Android 9 or newer
- Optional: `SyncPad-Control.apk`, lets the laptop control the phone without a cable (see below)

## Set up

1. **Laptop:** run `SyncPad.exe`. Windows SmartScreen may warn because it is unsigned. Windows
   Firewall will ask about network access, which only Wi-Fi needs. Allow the kind your Wi-Fi is
   set to (Public or Private); at home, setting it to Private first is safer.
2. **Phone:** open `SyncPad.apk` and allow the install.
3. **Pair once:** scan the code in the laptop window, or press *Pair over USB*, or copy the link.

## Laptop Link

Run SyncPad on two Windows laptops, open *Laptops* and choose *Share mouse and keyboard* or *View and control*. Use either, or both.

- **Pairing:** press *Set up* on one laptop and pick the other. Both show the same 6-digit code; accept on the
  laptop that will be controlled. On different networks, one shows a 10-character code and you type it on the other
  (2 minutes, one use, 5 tries; it is used through CPace, so it cannot be guessed offline). Each side chooses
  what the other may do: control, clipboard, and files (always, ask, never).
- **Share mouse and keyboard:** one mouse for both laptops, which sit side by side. Place the other laptop where it
  really stands, then push the pointer over that edge: touchpad, mouse, wheel and keys go to it until you come back.
  *Cross at the screen edge* can be turned off, and *Easy / Normal / Firm* sets how hard to push.
- **Hotkeys:** `Ctrl+Alt+Right` / `Ctrl+Alt+Left` switch laptops, `Scroll Lock` returns, `Ctrl+Alt+Esc` always
  releases control at once (handled on its own thread, and every held key is released).
- **View and control:** the other laptop's screen in a window here, like a remote desktop. Click into it to use it, or only
  watch; go full screen, choose the display and the picture quality. The watched laptop shows who is connected, with a *Stop* button.
  Hardware H.264, over a cable, the local network or, when both allow it, the internet.
- **Cable (0.9):** put a cable between the laptops and SyncPad moves to it by itself, and back to Wi-Fi when it is unplugged. USB-C to USB-C works
  if both ports are USB4 or Thunderbolt; so do network cables, USB-to-Ethernet adapters and some USB link cables. Other USB cables carry nothing
  between two laptops. *Which cables work?* on the Laptops page shows them.
- **Clipboard and files:** text, HTML and pictures both ways; big items are fetched only when pasted. Drag files from
  Explorer across the edge into the folder under the pointer, or the Desktop. Files from a laptop set to *ask* show
  Accept / Decline (declined after a minute).
- **On the phone:** the status line shows the link, e.g. `A ⇄ B · A controlling`.

Limits: Windows to Windows only; the Ctrl+Alt+Del screen and UAC prompts on the controlled laptop are out of reach;
programs running as administrator there need SyncPad's *Lock screen and admin windows* switch, and SyncPad says when one is in front. Cables and
*View and control* are new and not yet tested on many laptops. Design notes:
[docs/LAPTOP_LINK_PLAN.md](docs/LAPTOP_LINK_PLAN.md), wire format: [docs/PROTOCOL.md](docs/PROTOCOL.md).

## With SyncPad closed on the phone (0.14)

The phone stays connected to the laptop after you close SyncPad, so files and copied text still arrive. It sleeps meanwhile: on the same
network nothing is sent until the laptop has something for it. Over the internet it lets go two minutes after the screen turns off, and looks again when
the screen turns on and about every 15 minutes. A quiet notification shows it; *Stop* there ends it until SyncPad is opened again,
and *Connection > Stay connected when closed* turns it off. Some phones close apps to save power; *Allow it in the background* opens the setting for that.
To browse the phone's files or start showing its screen, SyncPad still has to be open there. Both sides need 0.14.

## Your phone beside the Start menu (0.16)

Press the Windows key, and the phone is right beside the Start menu, where Phone Link has its panel: battery and connection, your newest photos,
your notifications, and *Screen*, *Send files*, *Clipboard* and *Ring*. Start stays open while you use it.

- **Messages:** read them and answer right there, from WhatsApp, SMS and every other app that can be answered in its notification. **Calls:** see who it is, answer or decline.
- **Photos:** one click brings the original to the laptop and opens it.
- **Glass** like Start, when *Transparency effects* are on in Windows; otherwise a plain panel. Light and dark follow SyncPad's theme.
- **Pin** keeps the panel open; drop files on it to send them. It is also in the tray menu: *Phone panel*.
- **Your phone decides.** Press *Turn on* in the panel, or open *On the laptop* under More on the phone. Notifications and photos are separate switches, for each laptop, and off from the start.
  Android then asks for *notification access*. If it says *Restricted setting*: App info, the three dots, *Allow restricted settings*.
- **Private:** everything goes straight to the laptop, encrypted, and stays only in its memory.
- **Limits:** only notifications there are, no older chats, and a call's sound stays on the phone. Windows lets no other app into Phone Link's own place, so this is a window of SyncPad's beside it.
  If Phone Link's panel is there too, turn off *Show mobile device in Start* in Windows' settings.

The switch is in SyncPad on the laptop: *Settings > Phone beside the Start menu*. Google may block new installs of apps with notification access in some countries when they come from a browser.

## What each phone may do (0.16)

On the laptop, open *Phones* and press *Permissions* beside a phone. Each phone has its own settings, so one can control the laptop while another only sends files.

| | |
|---|---|
| **Mouse and keyboard** | the pad, typing, the gamepad, shortcuts, opening apps, locking and unlocking |
| **See the screen** | the laptop's screen on the phone |
| **Files** | looking at, opening and changing the laptop's files |
| **Clipboard** | copied text and the clipboard history |

- **Always** works by itself. With **Ask me** a question comes up on the laptop: *Always allow*, *Just this time* or *Don't allow*. *Just this time* ends when the phone has been away for five minutes. **Never** is never.
- A phone you pair now asks first. Phones paired before 0.16 keep what they could do, until you change it.
- A change works at once: keys are let go, the picture and running file transfers end.
- Sending files to the laptop and from phone to phone, notifications, and the phone's own screen are not part of this: the phone decides about those.
- Good to know: a phone that may use the mouse and keyboard can do whatever you can, also change these settings. And a phone in *Bluetooth* mode is a keyboard paired with Windows itself; remove it in Windows' Bluetooth settings.

## Your phone's screen on the laptop (0.9)

Open *Phone screen* in the laptop window and press *Start*, then agree on the phone. The phone's screen shows live, over USB,
Wi-Fi or the internet, and turns when the phone turns. The bar beside it has Back, Home, Recent apps, Notifications, Take a picture, Expand and Stop; drop files on the phone to send them.

- **Control it:** click to tap, hold, drag to swipe, wheel to scroll, right-click for Back, and type with the laptop's keyboard.
  It is off until you allow it: press *Ask the phone* on the laptop, or turn on *Let my laptop control this phone* in More > Share screen on the
  phone. It works only while sharing.
- **Two ways to set that up,** either is enough. *With the cable:* USB debugging, then the button on the Phone screen page starts
  a small helper from SyncPad's own app. It goes on without the cable, ends when the phone restarts or SyncPad updates, and comes back by itself the next time the cable is in. Some phones also need *USB debugging (Security settings)* or
  *Disable permission monitoring* in Developer options. *Without a cable:* `SyncPad-Control.apk`, a separate small app that holds only an
  accessibility service, has no internet access, and takes orders only from SyncPad. SyncPad itself never asks for accessibility.
- **Limits set by Android:** it asks every time, and newer versions stop sharing when the phone locks. Both end if you turn on **Start without
  asking** on the phone's Share screen page and set it up over the cable once (some phones also need *Disable permission monitoring*). SyncPad must be
  open on the phone, and the picture comes back if you unlock within ten minutes. Protected apps (banking, some video) stay black.
- **Sound (0.10):** off until you press the speaker on the Phone screen page and allow it on the phone. Needs Android 10 and the whole screen shared. The phone keeps playing too.
  Android calls the permission *microphone*; SyncPad uses it only for what apps play and never opens the microphone. Calls and some music and video apps do not allow it and stay silent.

## Clipboard history (0.10)

On the laptop under *More*, on the phone under *More* while it is connected. Text, links and pictures copied on the laptop or a linked laptop, and text sent from
your phones: up to 200 entries, with search, pins, copy again and send to a device. Pictures can be copied on the laptop only.

- It is on from the start and kept in memory only, so it is gone when SyncPad closes. Pinned entries are saved, encrypted for your Windows account (DPAPI); *Keep after a restart* in Options
  does that for all of them. Turning the history off deletes everything in it.
- What a password manager or app marks as secret is never kept, nor are SyncPad's own pairing links and codes. A password copied from an ordinary text is kept like any text.
- Every paired phone can look through the list while it is connected.

## Phone to phone

**Directly (0.12), without a laptop.** On both phones open *More > Phones*. One shows its code, the other scans it, and the first one taps *Pair*. From then on photos, files and copied
text go straight from one to the other, end-to-end encrypted.

- On the same Wi-Fi or a hotspot they find each other by themselves; on different networks they connect over the internet, directly where the networks allow it, otherwise through a relay that cannot read anything.
- No network at all? *No Wi-Fi? Connect the phones directly* links the two by radio (Wi-Fi Direct). Both people tap it.
- The other phone is asked first, unless it chose *Always accept* from that one. A transfer that is cut off goes on where it stopped, and a file is kept only if it arrived whole.
- *Stay reachable* receives while SyncPad is closed, for a little more battery and with a notification. It is off from the start.

**Through the laptop (0.10).** Phones that are paired with the same laptop can also send to each other through it, and two directly paired phones use that way by themselves when they cannot reach each other.
On the laptop: More > *Phone to phone* (choosing files there needs *Phone files* on the sending phone). An unanswered file waits for up to a day. The laptop keeps a file in a temporary folder until it is passed on, and copied text in memory only.

Phone to phone is new and not yet widely tested on two real phones, above all the radio link.

## Send with a code (0.13)

Files or whole folders of any size to anybody who has SyncPad, without pairing, an account or an upload. On the laptop it is on the *Files* page, on the phone under *More > Send with a code* or in the share menu.

- Choose files and SyncPad shows a code, a QR code and a link. The other person scans, types or pastes it, sees what it is and who sends it, and nothing is saved before they press *Download*.
- For one person or for anyone with the code; for an hour, a day, or until you stop it. Whoever has the code can get the files, so only give it to people who should have them.
- The files go from device to device, end-to-end encrypted, so SyncPad has to keep running on both until it is done. After a dropout or a restart it goes on where it stopped.
- Where two networks allow no direct path it goes through a free public relay at about 0.4 Mbit/s, which is too slow for large files. SyncPad says so when that happens.

It is new and not yet tested between two real devices on different networks. Wire format: [docs/PROTOCOL.md](docs/PROTOCOL.md).

## The phone app

Since 0.12 it looks like the laptop window: light, dark, or as Android has it (More > Settings, or the sun and moon under More). *More* opens with a map of your devices: how each is connected,
its delay and this phone's battery, with quick actions below. *Search* there finds pages, settings, your deck keys and things to do on the laptop.

## The laptop window

The window is drawn with WebView2 (part of Windows 11; Windows 10 may need the Evergreen runtime) in the
website's style, light or dark: Overview, Phones, Laptops, Files, Phone screen and Settings, with Clipboard history and Phone to phone under More, and `Ctrl+K` to find
any page or setting. It resizes, snaps, keeps its size, and leaves a hidden taskbar reachable when maximised. It is created only when opened, so SyncPad in the tray runs no browser process, and there it sleeps until something happens: in our test it used almost no processor time. If WebView2 is missing or the
page does not load, the classic window opens instead; turn off *Use the new window* in Settings to keep the classic one.
The design study is in [docs/design](docs/design/README.md).

## Files and shortcuts

- **From the laptop to the phone**: with several phones connected, a file goes to one of them, not to all.
- **Laptop files** (phone: More): browse, search, preview, rename, delete to the Recycle Bin, save to the phone (folders as
  zip), upload into a folder, open on the laptop. Programs are shown in their folder, never started from the list.
- **Phone files** (laptop: Files): off until you turn on *Phone files* in More > Share and allow file access in Android.
  Browse, open, save, and drop files into a folder. The laptop cannot delete anything on the phone. *Open in Explorer* needs the
  phone's USB mode set to File transfer.
- **Deck shortcuts**: tap *Press on laptop* and press the keys on the laptop's keyboard, or *Pick keys*. Add several to run them in
  order. While recording, the laptop shows a notice and the keys do nothing else. Win+L and Ctrl+Alt+Del belong to Windows and cannot be sent.

## Choosing a connection

| | Needs | Good for | Does not do |
|---|---|---|---|
| USB | USB debugging on the phone | lowest latency, any network | - |
| Wi-Fi | same network | everything, no cable | networks that isolate devices |
| Bluetooth | Windows pairing, no laptop software | other PCs, lock screen | files, clipboard, screen, deck "Open" |
| Anywhere | paired once, both online | another Wi-Fi or mobile data | a laptop that is asleep |

Tap the connection label at the top right to choose Automatic, USB, Wi-Fi or Bluetooth at any time. In Bluetooth mode, files and
the screen still use USB or Wi-Fi when there is one. In Automatic, USB and Wi-Fi switch by themselves. On campus or hotel Wi-Fi that blocks devices from seeing
each other, connect the laptop to the phone's hotspot.

**Anywhere:** in Automatic, when nothing nearby answers, the phone reaches the laptop over the internet with
[iroh](https://www.iroh.computer): both sides dial each other by key, iroh punches a direct UDP path through
the routers when it can and otherwise relays, and keeps trying to go direct. SyncPad's own encrypted
protocol runs inside, unchanged. Only phones paired with the laptop are let in. Turn it off with
*Connect from anywhere* on the phone or *Reachable from other networks* on the laptop.

**Bluetooth, first time:** More > Connection > Turn on Bluetooth mouse > Make phone visible, then on
Windows: Bluetooth > Add device. If the phone was already paired with this laptop, remove it
there first, or Windows will not notice that it is now a mouse.

## Limits worth knowing

- Windows blocks injected input to programs running as administrator, the UAC prompt and the lock screen
  until you turn on *Lock screen and admin windows* on the laptop. Bluetooth mode has no such limit.
- The screen is sent as video made by the laptop's graphics chip. Where that is not possible (no hardware
  encoder, a rotated monitor) it is sent as pictures, which is slower.
- The Wi-Fi/USB gamepad presses keys (WASD etc.). Games that need a real controller: use Bluetooth mode, or
  install the ViGEmBus driver and `vgamepad` and run the host from source.
- Android only lets the open app read the clipboard, so phone-to-laptop sync happens when SyncPad is in front.
- Bluetooth typing uses a US keyboard layout; accents and emoji need Wi-Fi or USB.

## Security

Every phone has its own 256-bit key, exchanged through the pairing code. All traffic, including
keystrokes, is AES-256-GCM encrypted and authenticated with fresh keys per connection. Direct phone to phone
and Send with a code are encrypted end to end by [iroh](https://www.iroh.computer) instead. Whoever made a code
sees the name of the device that looks at it. A pairing code
works for one phone and expires after 10 minutes. Laptop-side keys are protected with Windows DPAPI.
There is no forward secrecy: someone who records traffic and later steals the key could read it.
A phone can do on the laptop what you allow it under [Permissions](#what-each-phone-may-do-016); press *Forget* if you lose it.
What the clipboard history keeps, and what never, is under [Clipboard history](#clipboard-history-010).

Away from home, iroh's free address and relay servers help the two find each other. A relay sees only
encrypted traffic, plus addresses and amounts. The same goes for two phones paired directly. A phone's pairing code works once and for two minutes. Both apps ask GitHub for the newest version number now
and then; turn that off in Settings. Nothing else leaves your devices.

## Updates

Both apps check GitHub for a newer version (turn it off in Settings) and ask before updating.

- **Windows:** the new version is downloaded in the background and checked against the release's
  `SHA256SUMS.txt`. Choose *Update now* and it is put beside the running copy (as
  `SyncPad vX.Y.Z.exe` when the app is named that way), started, and the old copy removed.
  Pairings and settings live in `%APPDATA%\SyncPad`, so nothing is lost.
- **Android:** tap the update card under More. The app downloads the APK, checks it the same way,
  and installs it with Android's own installer as an update of itself, so paired laptops and
  settings stay. Android asks once to let SyncPad install apps; from Android 12 on, later updates
  need no further taps.

## Development

    host/      Windows app (Python 3.14)
    android/   phone app and the SyncPad Control add-on (Kotlin)
    docs/PROTOCOL.md   the wire protocol
    host/syncpad/webui the laptop window's page (HTML/CSS/JS, no build step)

Laptop app, from `host/`:

    python -m venv .venv
    .venv\Scripts\pip install -r requirements.txt pytest pyinstaller
    .venv\Scripts\python -m pytest
    .venv\Scripts\python syncpad_host.py      (run from source)
    .venv\Scripts\python build_release.py     (build the download)

Phone app, from `android/`, with JDK 17 and the Android SDK (put its path in `local.properties` as
`sdk.dir=...`):

    gradlew :app:testDebugUnitTest
    gradlew :app:assembleRelease

The Android tests run the phone's networking code against the real laptop app, so set up `host/.venv`
first; without it those tests are skipped. The APK is signed with the building machine's debug key: keep
`%USERPROFILE%\.android\debug.keystore` to be able to update an installed app in place.

Website: `web/`, static files with no build step.

### Releases

`tools/release.py` keeps one version number in both apps, [CHANGELOG.md](CHANGELOG.md) and the website. It runs every test, builds and signs both downloads, checks them for private text and commits. Publishing is a separate step.

```
host\.venv\Scripts\python tools\release.py 0.2.1 "What changed"
host\.venv\Scripts\python tools\release.py 0.2.1 --publish
```

## Licence

MIT, see `LICENSE`. Third-party software is listed in `THIRD_PARTY.md`. The website's font is Hanken Grotesk (SIL Open Font License 1.1).
