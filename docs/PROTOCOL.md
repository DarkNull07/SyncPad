# SyncPad wire protocol, version 1

Everything except Bluetooth mode uses this protocol. Bluetooth mode is plain
HID: the phone is a standard mouse/keyboard/gamepad and no host software runs.

## Ports

| Port | Use |
|---|---|
| TCP 47800 | Control, screen and file channels |
| UDP 47800 | Low-latency pointer packets |
| UDP 47801 | Discovery |

All integers are big-endian.

## Pairing

The host shows a link (QR code, or sent over a USB cable with adb):

    syncpad://pair?v=1&h=<hostId hex8>&d=<deviceId hex8>&k=<key hex32>&n=<name>&p=47800&a=<ip,ip,...>&r=<iroh id>

`k` is a fresh 256-bit key. The first successful handshake stores the device on
the host and the host replaces the link, so a link pairs exactly one phone. It
also expires after 10 minutes.

## Discovery

Phone broadcasts `SPD?` to UDP 47801. Host answers `SPD!` + JSON
`{"h": hostId, "p": port}`, to nearby addresses only. Nothing in it is secret or names the laptop; a phone only
trusts a host after the handshake proves the host has the key.

## TCP handshake

    phone -> host   "SPD1" | kind u8 | deviceId 8 | clientNonce 16
    host  -> phone  "SPD1" | hostNonce 16          (or closes the socket)

kind: 1 control, 2 screen, 3 file, 4 and 5 laptop link, 6 the phone's screen on the laptop, 7 a laptop calling back
(see Link, "Calling back").

Keys: HKDF-SHA256(ikm = k, salt = clientNonce | hostNonce, info = label), 32
bytes each, labels `syncpad1 c2s`, `syncpad1 s2c`, `syncpad1 udp c2s`,
`syncpad1 udp s2c`.

## TCP frames

`length u32 | ciphertext`, AES-256-GCM. The nonce is 4 zero bytes plus a u64
counter per direction that starts at 0 and is never sent. The length bytes are
the AAD. Max frame 4 MiB (64 KiB for the phone's frames on control).

Plaintext starting with `{` is JSON, anything else is binary.

First phone frame: `{"t":"hello","model":...,"uid":...}` (`uid`: 32 hex, a hash that stays the same when the
app is installed again; a phone that pairs again replaces its old entry; older apps leave it out). Host answers
`{"t":"welcome","sid":u32,"name":...,"udp":47800,"h":hostId,"ips":[...],"r":remoteId,"link":{"peer":name,"role":role}}`.
`r` is the laptop's iroh endpoint id, or empty when it is not reachable from other networks.
`"hist":1` in either says that side knows the clipboard history.
`link` says whom this laptop is Linked with: `role` is `controller` (this laptop drives `peer`), `target`
(`peer` drives this laptop) or `idle` (`peer` is connected, or empty when none). When it changes the host
sends `{"t":"linkstate","peer":name,"role":role}`. Older hosts leave `link` out.

## UDP packets

`sid u32 | seq u64 | ciphertext`, AES-256-GCM, nonce = 4 zero bytes + seq, AAD =
the first 12 bytes. seq starts at 1 and strictly increases.

## Binary messages (TCP or UDP)

    state   01 | q u32 | x i32 | y i32 | sx i32 | sy i32
    button  02 | (same as state) | button u8 | down u8        (TCP only)
    uping   09 | ts u64          (UDP; host echoes it back)

**x, y, sx, sy are running totals, not deltas.** x/y are in 1/64 pixel, sx/sy
in wheel units (120 = one notch), all wrapping at 32 bits. The host applies
the difference from the last total it saw and ignores anything whose `q` is not
newer. So a lost UDP packet costs nothing: the next one already contains its
movement. A button message carries the totals too, so a click always lands
exactly where the cursor was when the finger tapped, even though it travels
over a different transport. Totals and `q` start at zero for every control connection. Phone sends state by UDP while the host answers
`uping`, otherwise by TCP.

## JSON messages, phone to host

| t | fields |
|---|---|
| ping | ts; host answers pong with the same ts |
| key | k name, d 1 down / 0 up / 2 tap |
| combo | keys [names] pressed in order, released in reverse |
| text | s |
| abs | x, y in 0..65535 of monitor m |
| zoom | d wheel units, sent as Ctrl+wheel |
| open | v URL, file or program |
| sys | a: lock, sleep, monitor_off |
| clip | s text; secret: true when the app it was copied in marked it as sensitive: it goes on the clipboard, marked so that nothing keeps it |
| clipget | host answers with clip, `secret` true when it is marked like that on the laptop: the phone marks it too |
| hist | clipboard history, only after `"hist":1` on both sides: see Clipboard history |
| pad | gamepad: b bitmask, lx ly rx ry -1..1, lt rt 0..1 |
| link | cable: true when this network is the USB cable (tethering) |
| record | ask for one shortcut pressed on the laptop's keyboard; recordstop cancels |
| opt | pointer: "precise" or "raw"; smooth: 0..1; clipsync: bool; stay: bool, whether this phone stays connected while SyncPad is closed |
| rest | v: SyncPad was closed (true) or opened, only after `"rest":1` in the welcome: see A phone that rests |
| still | the answer to the host's still |
| remote | id: this phone's iroh endpoint id (64 hex), so the laptop lets it in from other networks |

Host to phone: `pong`, `clip {s}`, `offer {id,name,size}`, `notice {s}`,
`bye {why}`, `recorded {keys}` or `recorded {err}`, `ask {rid,op,path,...}`,
`here {r}` (the laptop's iroh id, once known, if the welcome had none).

If the phone sends nothing for 4 s, or the socket drops, the host releases every
key and button that session was holding.

## What a phone may do

The host keeps four rights for each phone: `control`, `view`, `files`, `clip`, each `"yes"`, `"ask"` or `"no"` (`clip` has no `"ask"`), and checks them
for every message, channel and file request. The welcome has them as `can`, with `now`, the rights allowed for the moment although they say `"ask"`.
A phone whose hello says `"can":1` is told `{"t":"can",...}` whenever they change, and may send `{"t":"can","ask":right}` so that the laptop asks its person.
Hosts before 0.16 have no `can`: everything is allowed.

| Right | Needed for |
|---|---|
| control | key, combo, text, abs, zoom, pad, record, open, sys, unlock, binary messages on TCP and UDP, and the file operations open and reveal |
| view | the screen channel; without it the answer to hello is `{"t":"refused","why":"ask"}` or `"no"` |
| files | every `fs` operation; without it the answer is `err` |
| clip | clip, clipget, hist, and the laptop's own copied text |

What is not allowed is dropped. When a right ends, the host releases what the phone holds and closes the channels that needed it.
Apps that do not send `"can":1` get a `notice` in words instead, at most every 8 seconds.

## A phone that rests

While SyncPad is closed the phone sleeps, and pings would keep it awake. So it sends `rest {v:true}`, the host answers with the
same, and from then on neither side takes silence for a lost link. Anything the host sends wakes the phone. After 45 s of silence
the host sends `still`, which the phone returns; about 40 s without an answer end the session. Opening SyncPad sends
`rest {v:false}` and everything is as before. The phone checks the link itself with a ping when its screen goes on or its network changes.

A phone that said `stay:true` and is not connected is called: the host sends what it answers to discovery (`SPD!{...}`) to the
phone's last address on this network, UDP 47801, when it starts and then every 30 s. Such a packet proves nothing; the phone only
takes it as a reason to connect the usual way. An older host has no `rest` in its welcome, and the phone then disconnects when SyncPad is closed.

## Screen channel

After hello: phone sends `{"t":"next","w":maxWidth,"q":quality,"m":monitor}`;
host answers with one binary frame
`10 | cursorX u16 | cursorY u16 | width u16 | height u16 | monitors u8 | JPEG`.
One request, one frame: a slow link lowers the frame rate and never builds delay.

Newer phones add `"v":2,"wait":ms`. The host then answers only once the screen
changed, or after `wait` ms with an empty picture (width and height 0) that
just moves the cursor; and the header gains `waited u16`, the ms spent waiting
for a change, so the phone can tell the network's share of each frame. The
phone keeps two requests in flight and lowers width and quality when frames
take long. Through iroh, the control stream is sent before screen and file streams.

### Video

A laptop that may send video says so in this channel's welcome: `"video":2`. The
phone then sends `{"t":"stream","w":maxWidth,"m":monitor,"sharp":bool,"far":bool}`
(`far`: through the internet) instead of `next`, and the laptop sends on its own:

`11 | flags u8 | number u32 | cursorX u16 | cursorY u16 | width u16 | height u16 | monitors u8 | data`

| flag | data |
|---|---|
| 0 or 1 (key picture) | H.264, Annex B, no reordered pictures; a key picture carries its SPS and PPS |
| 2 | a JPEG: the lock screen or a UAC prompt, which video cannot see |
| 4 | none, only the cursor moved |
| 8 | none, a sign of life every 5 s while nothing changes |

The phone answers `12 | number u32` once it took a picture in (number 0 for flags
2 and 8). From how long that takes the laptop sets the bitrate, and on really
poor links the size; with too much unanswered it does not encode at all, so a slow link
means fewer and lighter pictures and not older ones. `{"t":"view",...}` changes the
wishes, `{"t":"key"}` asks for a fresh start. `{"t":"novideo"}` from the laptop:
it cannot, use `next`.

From `"video":2` on, `{"t":"pause"}` stops the pictures while the phone shows something
else, with everything kept ready; the signs of life go on. `{"t":"resume"}` continues with
a key picture. The laptop keeps a finished stream ready for two minutes as well, since
starting one takes about a second and continuing one about 20 ms.

## Phone screen on the laptop

Code: `host/syncpad/mirror.py`. A phone that can do this says `"mirror":1` in its control hello. On the control channel:

- laptop to phone: `{"t":"mirror","a":"start","rid":8 hex,"w":1920,"fps":60,"far":bool}`, `{"t":"mirror","a":"stop"}`
- phone to laptop: `{"t":"mirror","state":"asking"|"denied"|"stopped"|"error","rid","why":"user"|"locked"|"replaced"|"error"}`

Once the person agreed in Android's own dialog, the phone opens a channel of kind 6 with the usual handshake. Paired
phones only: a laptop's id and an unused pairing code are refused. The laptop answers `{"t":"welcome","mirror":1}` and the
phone starts with `{"t":"mirror","rid","w","h","control"}`. `rid` is the laptop's request, good for one channel, or empty
when the person started it on the phone; with any other the laptop answers `{"t":"stop"}` and hangs up. One session at a
time, a new one replaces the old. `control` says how the phone can be controlled: `shell`, `addon`, `off` (its switch is
off) or `none` (nothing set up).

Phone to laptop, frames up to 4 MiB:

- pictures as in Video above, `11 | flags u8 | number u32 | FFFF | FFFF | width u16 | height u16 | 1 u8 | H.264`, with flags
  1 (key picture, Annex B, starts with SPS and PPS), 0 (any other) or 8 (no data, every 5 s while nothing changes).
  Numbers count up from 1.
- `{"t":"geom","w","h"}` before the first picture of a new size, `{"t":"control","v"}`, `{"t":"locked","v"}` when the phone is locked or
  unlocked while Android lets sharing go on, `{"t":"bye","why"}` before closing.

Laptop to phone, frames up to 64 KiB:

| message | layout |
|---|---|
| ack | `12 \| number u32`: this picture and all before it are done with (0 for a sign of life) |
| touch | `13 \| action u8 (0 down, 1 move, 2 up, 3 cancel) \| x u16 \| y u16 \| ms u32`, x and y 0..65535 of the picture |
| scroll | `14 \| x u16 \| y u16 \| dx i16 \| dy i16`, 120 per notch, positive dy towards the top |
| `{"t":"nav","a"}` | back, home, recents, notifications, quick, volup, voldown |
| `{"t":"text","s"}` | a long text comes in several |
| `{"t":"key","k","m"}` | a key name with any of ctrl, shift, alt |
| `{"t":"sync"}` | send a key picture, also when nothing changes |
| `{"t":"pause","v"}` | true: nobody is looking; after false comes a `sync` |
| `{"t":"ask"}` | `control` is `off` and the laptop's person would like it on: the phone asks its own person |
| `{"t":"stop"}` | the end |

The phone ignores all input unless its own switch for it is on, which each paired laptop has by itself, and while it is
locked. The laptop ends the session when the phone's control
session is gone for 10 s. Through iroh, kind 6 has the priority of the screen.

### The phone's sound

A phone whose app can send its sound says `"sound"` in its hello: 1, or 0 when its Android is too old (before 10). The
laptop says `"sound":1` in the welcome of kind 6, and never asks a phone that did not say 1. All of it is on the same
channel as the pictures:

- laptop to phone: `{"t":"sound","v":bool}`: true asks for it, false ends it. A new channel starts without.
- phone to laptop: `{"t":"sound","s"}` after every true, and whenever it changes: `on`, `ask` (the phone's person has not
  allowed it yet and is being asked), `denied`, `partial` (only one app is shared), `old`, `error` or `off`.
- phone to laptop, 20 ms each: `15 | flags u8 | number u32 | codec u8 | ms u32 | data`. Flags: 1 the first after silence,
  2 silence from here on (no data). Codec: 1 Opus, 2 AAC-LC with an ADTS header, both 48 kHz stereo. `ms` counts from the
  start of the capture.
- laptop to phone: `{"t":"sound","n":number}` after every fifth packet: this one and all before it have come.

Nothing is sent while nothing plays. With more than 15 packets unanswered (35 through the internet) the phone leaves new
ones out instead of queueing them; they still take their number, so the laptop sees the gap. The phone sends only while the
laptop asks, its person allows it (a switch for each laptop, and Android's permission), the whole screen is shared, it is
not locked, and the laptop did not say `pause`. It ends with the session.

The phone reads a copy of what apps hand to Android's mixer (AudioPlaybackCaptureConfiguration, usages media, game and
unknown) and never opens the microphone, though Android's permission has that name. Apps can refuse to be heard. On
Android 11 alone the sharing service must also be of the `microphone` type for this to go on in the background.

### To the window

The SyncPad window decodes the pictures itself. It gets them from `ws://127.0.0.1:<port>/<key>`: loopback only, one client,
a random 32-hex key that opens it once (a new one is made when the page leaves), and only from a local page (`Origin`
absent, `null` or `file://`). Laptop to page: the picture messages unchanged, except that the SPS says pictures are never
reordered, the sound messages unchanged, and `geom` as text. Page to laptop, all JSON text: `ack {n}`, `touch {a,x,y}`, `scroll {x,y,dx,dy}`, `nav`,
`text`, `key`, `sync`, `pause` and `sound {v}` as above.

A page that falls behind is never sent a backlog: the laptop drops what waits, asks the phone for a key picture and
goes on from there. Of the sound at most 10 packets wait, apart from the pictures; then the oldest go. A finger that is down when the page goes away is cancelled.

## Clipboard history

Code: `host/syncpad/cliphist.py`, `ClipHistory.kt`. The laptop remembers what was copied on it, sent by its phones and
offered by its linked laptops. A phone that can show it says `"hist":1` in its control hello, a laptop that has it
`"hist":1` in its welcome; without both, neither says `hist`. All of it is JSON on the control channel, `t` = `hist`.

Phone to laptop:

- `{"op":"list","r":n,"from":0,"n":30,"q":"words"}`: at most 30 entries from that place of the list, newest first, with
  every word of `q` in them. `r` comes back in the answer, so that an older answer can be told from the newest.
- `{"op":"get","id"}`: the whole text of one. `{"op":"thumb","id"}`: the small picture of a picture.
- `{"op":"close"}`: the page is no longer open.

Laptop to phone:

- `{"op":"list","on":true,"r","from","total","items":[{"id":16 hex,"k":"text"|"link"|"picture","s":first 240 characters,
  "n":length in UTF-16 units,"src":device name,"st":"this"|"phone"|"laptop","ago":seconds,"pin":bool}]}`; a picture has `w` and `h` in
  place of `s` and `n`. `{"op":"list","on":false}`: the owner turned the history off; the answer to everything then.
- `{"op":"text","id","i","of","s","cut","put"}`: part `i` of `of`, 8,000 characters each, 100,000 in all (`cut`: there was
  more). `put` true: sent from the laptop's page, for the phone's clipboard; otherwise the answer to `get`.
- `{"op":"thumb","id","d":base64 JPEG}`, `{"op":"gone","id"}`: no longer there.
- `{"op":"changed","on":bool}`: only to a phone whose page is open, and never with what changed. The phone asks again.

The laptop answers from a thread of its own, never the control channel's, and lets 24 questions of one phone wait. The
phone takes an answer to `get` only for the entry that was tapped.

What is kept: 200 entries, 200,000 characters each, 40 MB of pictures as PNG (12 MB each); the oldest that is not pinned
goes first. In memory only. With "Keep after a restart" all of it, and otherwise only what is pinned, is also in the
settings folder under `clips` (`list.bin`, and `<id>.bin` for each picture), each file encrypted with DPAPI for the
Windows account. Turning the history off or clearing it removes the files before it returns.
Never kept: text and pictures marked `ExcludeClipboardContentFromMonitorProcessing`, `Clipboard Viewer Ignore` or
`CanIncludeInClipboardHistory` = 0, `clip` with `secret`, and anything that has a `syncpad://` link or is a pairing code.
A linked laptop's picture is fetched with L_CLIP_GET after its offer (over the bulk stream only, up to 36 MB, 6 MB over
the internet), and an entry sent to a laptop is an ordinary L_CLIP offer to that one.

## Notifications and photos

For the panel beside the laptop's Start menu. Only after `"notes":1` on both sides, on the control channel, all with `"t":"note"`.
Nothing goes out before the laptop sent `want` with `on:true` (its panel is on) and the phone's person switched it on for that laptop.
The laptop keeps all of it in memory only. Keys are 16 hex digits, a hash of what the phone calls the notification or photo.

| Laptop to phone, op | fields |
|---|---|
| want | on |
| ask | its person would like to see them; the phone asks its own person, who alone can allow it |
| reply | k, s: goes to the notification's own reply field |
| act | k, i: presses its button number i |
| dismiss, clear | k; all that can be cleared |
| icon, thumb | h; id: asks for that picture |
| photos | asks for the list again |
| photo | id: the phone sends the original as a file, `put` with `"photo": id`. The laptop opens only one it asked for |
| ring | on |

| Phone to laptop, op | fields |
|---|---|
| on | on, photos: what is allowed. Everything told before is void, all there is follows |
| add | k, app, ti, tx, kind (`msg`, `call`, `other`), ago in seconds, ic (the icon's key), re:1 if it can be answered, ac up to 3 buttons, li up to 8 lines `[who, text]`, new:1 if it has just come, q:1 if it made no sound. The same k replaces |
| gone | k |
| failed | k: the answer or button did not reach the app |
| icon, thumb | h or id, d: base64, at most 40 kB |
| photos | l: up to 12 of `{id, ago}`, newest first |
| ring | on |

Never sent: what goes on in the background, music, downloads, a group's head, what its app marks as secret, and SyncPad's own.

## File channel

Phone to host: `{"t":"put","name","size"}`, host `{"t":"go"}`, then binary frames
`20 | bytes`, then host `{"t":"done","name"}`.
Host to phone: `{"t":"get","id"}`, host `{"t":"go","name","size"}`, then
binary frames `20 | bytes`, `{"t":"done"}`, then phone `{"t":"saved"}`. The host repeats an
offer on every connection until it gets `saved`.
With several phones connected, an offer goes to one of them and stays with it.

### Laptop files

The phone sends `{"t":"fs","op":...}` repeatedly on one file channel, one answer each:
`{"t":"ok",...}` or `{"t":"err","s"}`.

| op | fields | answer |
|---|---|---|
| roots | | folders, drives |
| list | path, hidden | path, parent, items of {n, d, s, m, h}, more |
| search | path, q | items with `in` |
| thumb | path, w | binary `21 \| JPEG` |
| text | path | s, more |
| open, reveal, trash | path | |
| mkdir, rename | path, name | |
| get | path | `go`, data frames, `done`; a folder arrives as a zip with size -1 |
| put | path, name, size | as `put` above |

Only plain `X:\\` paths are accepted. Deleting means the Recycle Bin, or it is refused.

### Phone files

The laptop sends `ask {rid, op, path}` on the control channel. The phone opens a file channel and starts it with
`{"t":"reply","rid",...}`, with `err` if it refuses. Ops: `list` (items), `get` (size, then data frames, `done`), `put` (then the
laptop sends data frames and `done`, and the phone answers `saved`). The phone refuses everything unless its owner has
turned this on, and only answers while SyncPad is open.

### Phone to phone

Code: `host/syncpad/phones.py`, `android/.../p2p/`. Files and clipboard text from one paired phone to another, always through
the laptop. Nobody pairs anything new. A phone that can do this says `"p2p":1` in its hello, the laptop in its welcome; neither
sends anything of this to a side that did not. The laptop keeps a file in a temporary folder of its own from the first byte
until the other phone has saved it, and lets that phone read it while it still grows. Text is kept in memory only. What is
unfinished ends when the laptop's SyncPad closes; the folder is emptied then and at the next start.

On the control channel, laptop to phone:

- `{"t":"phones","on":bool,"list":[{"h","name","live","auto","r"}]}`: the other phones, again whenever it changes. `h` is a random
  word that means that phone to this phone only, until the laptop's SyncPad closes. `auto`: this phone always accepts from it.
  `on` is the owner's switch on the laptop. Paired laptops are never listed. `r` is there once the laptop knows that phone's iroh
  id: the first 16 hex digits of SHA-256(`syncpad-phone ` + the id in hex). A phone that is paired with it directly recognises it.
- `{"t":"p2p","a":"items","items":[{"id","b","dir":"in"|"out","kind":"file"|"clip","name","size","who","state","why","full","given"}]}`:
  what changed. The first one after connecting also has `ids`, everything the laptop knows of. `b` is the same for what was sent
  together, `full` means all of it is on the laptop, `given` how much went on to the other phone, size -1 is unknown. What should have
  gone directly also has `d` and `r` for its receiver, see "Files and copied text" below.
- `{"t":"p2p","a":"again","ids"}`: please send these again. `{"t":"p2p","a":"wantclip","h","name"}`: ask the person here whether
  to send the clipboard to that phone.

| state | why |
|---|---|
| asking, accepted, done, declined | |
| cancelled | `sender`, `receiver`, `laptop`, `off` (the switch) |
| failed | `full` (laptop's disk), `space` or `save` (receiver), `read` or `changed` (the file), `refused`, `dropped`, `expired` (24 h), `unpaired`, `old` (the receiver's app) |

Phone to laptop: `{"t":"p2p","a":"answer","b","ok","always"}`, `{"a":"cancel","id"` or `"b","why"}`, `{"a":"always","h","v"}`,
`{"a":"saved","id"}` (once more, in case the file channel dropped right after the last byte).

On a file channel, any number of these one after the other. The laptop answers `{"t":"err","s"}` when it refuses:

- `{"t":"p2p","a":"send","key","to":h,"files":[{"name","size"}]}` or `{"a":"clip","key","to","s","secret"}`, answer `{"t":"ok","ids"}`. The
  same `key` again gives the same ids. The other phone is asked from here on. Either may have `d`, 8 to 32 hex digits, which goes on to it.
- `{"a":"put","id"}`, answer `{"t":"go","at","full"}`: data frames `20 | bytes` from byte `at` on, then `{}` if the size was -1,
  then the laptop says `{"t":"done"}`. With `full` nothing is left to send.
- `{"a":"get","id","at"}` once accepted, answer `{"t":"go","name","size","at"}`, data frames, `{"t":"done","size"}`, then the phone
  says `{"t":"saved"}`. An empty data frame only keeps the line open. Text is answered with `{"t":"text","s"}`,
  and `secret` true when its app marked it as sensitive: the receiving phone marks it too.

After a dropout either side opens a new channel and goes on at `at`; the newest channel for a file is the one that counts. A
sender that stays away for 2 minutes in the middle of a file has failed. Bounds: 50 files a time, 200 waiting in all, 200,000
characters of text, and 512 MB of the laptop's disk always stay free.

A send started in the laptop's window uses `ask` with op `get` (see Phone files), which may carry `at`; the phone repeats it in
its reply when it starts there.

## From another network

The laptop runs an [iroh](https://www.iroh.computer) endpoint with ALPN `syncpad/1`
and a fixed key, so its id never changes. A phone dials that id; iroh resolves it
through its address lookup, punches a direct UDP path when the routers allow,
uses a relay otherwise, and switches to direct as soon as it can.

The laptop accepts only endpoints whose id a paired phone sent with `remote`.
Everything inside is this same protocol, unchanged: each TCP connection the phone
opens becomes one bidirectional QUIC stream, and each UDP packet one QUIC
datagram. The laptop bridges them to its own server on loopback, from
127.0.0.2, which is how it tells these sessions apart.

## Link: laptop to laptop (version 1)

One laptop (A, the controller) drives another (B, the target) with its own mouse and keyboard.
Code: `host/syncpad/link.py`, `linkpair.py`, `linkclip.py`. Plan: `docs/LAPTOP_LINK_PLAN.md`.

### Remote window

A paired laptop may open a screen channel (`KIND_SCREEN`) with its link key. Both sides then
use the link HKDF labels, the hello carries `role=host-window`, and everything after the
welcome is the phone's screen protocol above (`stream`, H.264 pictures, `12 | number` acks,
`view`, `key`, `novideo` and `next`). B accepts it only with "Can control this laptop" on,
and through the iroh bridge (127.0.0.2) only with the internet permission too. Control uses
the ordinary session: `L_ENTER` at the clicked pixel, then `M_LABS` (`>BIiiI`: epoch, x, y
on B's virtual desktop, buttons) for the pointer, and `L_BTN`, `L_KEY` and wheel totals as usual.
Code: `host/syncpad/remotewin.py`, on B's side `host/syncpad/viewers.py`.

Between two laptops the channel also carries these JSON messages. Everything in them may be missing, and a side that
does not know one ignores it:

- A's hello, `stream` and `view` carry `only`: true for a view only window. B then refuses that laptop's `L_ENTER`
  (`ST_DENIED`) and ends control it has. When A's person takes control in another way (screen edge, keys), A's window
  stops being view only, and A says so with L_HELLO `{"only":false}` on the control stream, so it arrives before L_ENTER.
- B's welcome carries `lock: 1` when A may send `{"t":"lock"}`, which locks B (Windows takes Win+L from nobody else).
- `{"t":"refused","why":...}` in place of the welcome: `off`, `permission`, `internet` or `stopped`.
- `{"t":"lost","locked":bool,"picture":bool}`: B cannot show its screen now (lock screen, security prompt).
- `{"t":"bye","why":...}` before B hangs up on purpose: `stopped` (its person pressed Stop or Ctrl+Alt+Esc; that laptop
  is kept out for 30 seconds) or one of the reasons above.

Monitor numbers count the main monitor first, then from left to right. In a picture message that only moves the pointer
(number 0) the width field is the pointer's shape: a Windows `IDC_` number, 1 for a program's own shape, 0 for hidden.

### Discovery

When Link is available the `SPD!` reply also carries `caps:["link"]`, `fp` (this laptop's
pairing fingerprint, 16 hex) and `name`. Phones ignore the extra fields.

A laptop asks from every real adapter at once: from a socket bound to each of its IPv4 addresses, to that network's
broadcast address and 255.255.255.255. The answering side also listens on its own address on each direct cable, so
the reply leaves through the network the question came from.

### Cable

Code: `host/syncpad/netif.py`. A cable is any wired adapter that is up and has no router: `USB4(TM) P2P Network
Adapter` (USB-C to USB-C between two USB4 or Thunderbolt 3+ ports), Ethernet ports and USB-to-Ethernet adapters, and
USB link cables whose driver is a network adapter. Both ends give themselves a 169.254.x.x address. A plain USB
cable makes no network, because a PC's USB port is host only.

**Routes.** All known ways are tried at once: cable addresses (only while a cable is up), LAN addresses and what
discovery finds, being called back, and the internet 0.4 s later. The first half of the handshake (up to the host
nonce) decides which work; the hello goes only to the best, cable before LAN before internet, with 0.3 s of patience
for a better one. While connected, a laptop looks for a cable every second for a minute after one appeared, then every
5 s, and moves (L_MOVE). When the network of a session disappears, or the session ends while in control, it has
1.5 s to come back another way and goes on with a new L_ENTER that leaves the cursor in place; after that control returns.

**Calling back.** Windows treats a cable as a public network, where one laptop's firewall may let nobody in. If a
session in any direction is up and the other laptop's caps have `back`, A sends L_DIAL
`{"t":token 32 hex,"a":[A's addresses],"p":A's port}`. B connects there and sends
`"SPD1" | 7 | B's hostId 8 | token 16`; from then on the connection is used as if A had opened it to B, handshake
included. A token works once and for 2 s; B only calls private, link-local and loopback addresses. Another machine may
have that address on B's network, so on this connection B serves nothing but `SPD1` with A's hostId and kinds 2, 4 and 5
(no pairing). Such a session
has no UDP: pointer totals go over its TCP connection.

### Pairing (TCP 47800, before any session)

    A -> B   "SPDP" | version u8 (2) | mode u8 (0 = 6-digit code, 1 = typed code) | A hostId 8 | 15 zero
    B -> A   01 (go on) or 00 (refused: busy, or no code is showing)
    A -> B   SHA-256("syncpad-link1 commit" | A's part) 32
    B -> A   ephB 32 | staticB 32 | len u16 | JSON {"name","h","p","r"}
    A -> B   A's part: ephA 32 | staticA 32 | len u16 | JSON {"name","h":hostIdHex,"p":port,"r":remoteId}

`r` is the laptop's iroh endpoint id, left out when it is not reachable from other networks. `eph` are fresh X25519 keys, `static` each laptop's kept X25519 key (fingerprint =
first 16 hex of SHA-256("syncpad-link1 fp" | static)). B hangs up when A's part does not fit the hash.
A is bound to its key before it sees B's, so someone in the middle cannot try keys until both 6-digit
codes match: one guess in a million per attempt. T = SHA-256(the 29-byte head | A's part | B's part).
With `shared` = X25519(eph) and `code` = the normalised 10-character code (empty in mode 0):

    sas   = HKDF(shared, T, "syncpad-link1 sas", 4) as u32 mod 1 000 000, 6 digits
    psk   = HKDF(shared | code, T, "syncpad-link1 psk")
    proof = HKDF(shared | code, T, "syncpad-link1 proof")

Mode 0: both laptops show `sas`; only B's person can accept.

Mode 1 runs CPace (draft-irtf-cfrg-cpace, X25519) on the code before any proof, so someone in the
middle gets one guess per connection and nothing to test offline. G = Elligator2(SHA-512 of
lv("CPace255") | lv(code) | lv(zero pad) | lv("syncpad-link1") | lv(T)), first 32 bytes little-endian,
top bit cleared (`lv` = LEB128 length then bytes). A sends Ya = X25519(ya, G) (32 bytes), B answers
Yb; K = X25519(y, other). Then T' = SHA-256(T | Ya | Yb), isk = HKDF(K | shared, T', "syncpad-link1 cpace
isk"), psk = HKDF(isk, T', "... psk"), proof = HKDF(isk, T', "... proof"), and everything below uses
T'. A sends HMAC(proof, "syncpad-link1 A code" | T'); a wrong proof costs one of 5 tries; the code
lives 2 minutes and works once. Then B sends `01 | HMAC(psk, "syncpad-link1 B ok" | T)` (or `00`) and A answers
`HMAC(psk, "syncpad-link1 A ok" | T)`. Both store the other as a device with `kind="host"`, the PSK
under DPAPI, and permissions `control=false, clipboard=true, files="ask", internet=false`.
Link turns on with the first pairing. In mode 1, when both sent `r`, both set `internet=true`: laptops that
paired by a typed code may be anywhere.

**Another network.** While B shows a code it also listens on a second iroh endpoint, ALPN `syncpad-pair/1`, whose
secret key is `scrypt(code, "syncpad-pair/1 meeting point", N=2^16, r=8, p=1, 32)`. A gets the same key from the
typed code, dials its public id and opens one stream that carries the exchange above, mode 1 only; nothing else is
accepted there. B shows the code only once that endpoint is online, and closes it when the code is used, cancelled
or 2 minutes old. The id is public to iroh's lookup service; scrypt keeps the code from being worked out from it
while it is good, and CPace makes a code that leaks later worthless. Laptops on the same network are tried first.

### Session

Same handshake as a phone with kind 4 (`KIND_LINK`) and A's hostId as the device id. Keys use
the labels `syncpad-link1 c2s`, `... s2c`, `... udp c2s`, `... udp s2c` (c = A), so a link key
never opens a phone session and back; a laptop's id is refused for kinds 1-3 and a phone's for 4.
A's hello: `{"t":"hello","role":"host-link","model":name,"v":1,"caps":[...]}`. B answers
`{"t":"welcome","v":1,"sid":u32,"udp":port,"name","screen":[vx,vy,vw,vh],"caps":[...]}`.
After that all frames are binary, first byte the type. 4 s of silence ends the session.

**Bulk stream.** Right after the welcome A opens a second connection for the same session, kind 5
(`KIND_LINK_BULK`), same handshake, keys with labels `syncpad-link1 bulk c2s` / `... bulk s2c`. Its
hello is `{"t":"hello","role":"host-link-bulk","sid":sid}`; B accepts it only for a live session of
that same laptop and answers `{"t":"welcome","bulk":1}`. L_CLIP, L_CLIP_GET and M_DATA go on the bulk
stream in both directions (each side falls back to control while bulk is down), so keys, clicks and
pointer totals never queue behind clipboard data or files. It has no idle timeout and closes with
the session.

| Type | Name | Layout after the type byte | Way |
|---|---|---|---|
| 0x40 | L_HELLO | JSON (screen, monitors, caps, power) | both |
| 0x41 | L_LAYOUT | JSON arrangement | both |
| 0x42 | L_ENTER | epoch u32, edge u8, x i32, y i32, mods u16 | A→B |
| 0x43 | L_LEAVE | epoch u32, reason u8 | A→B; B→A when another laptop took over |
| 0x44 | L_EDGE | epoch u32, side u8, pos u16 (0..65535 along that side), monitor u8 | B→A |
| 0x45 | L_KEY | epoch u32, seq u32, scancode u16 (0x100 = E0, 0x200 = E1), down u8 | A→B |
| 0x46 | L_BTN | epoch u32, seq u32, button u8 (0 left, 1 right, 2 middle, 3 back, 4 forward), down u8 | A→B |
| 0x47 | L_STATE | epoch u32, flags u16: 1 locked, 2 secure desktop, 4 elevated window, 8 injection failed, 16 blocked, 32 not allowed | B→A |
| 0x48 | L_CLIP | JSON, see Clipboard | both |
| 0x49 | L_CLIP_GET | JSON {"id","fmt":"text"/"files"} | both |
| 0x4A | L_RELEASE_ALL | (none) | A→B |
| 0x4B | L_PING | reply u8, sender ns u64, responder ns u64 | both |
| 0x4C | L_DRAG | JSON, see Dragging files | both, control stream |
| 0x4D | L_DIAL | JSON {"t","a","p"}, see Calling back; only with cap `back` | both, control stream |
| 0x4E | L_MOVE | JSON {"sid","epoch","kseq","down":[["k",scancode],["b",button]]}; only with cap `move` | A→B |
| 0x30 | M_LSTATE | epoch u32, dx i64, dy i64, wheel i64, hwheel i64, bq u32 | A→B, UDP or TCP |
| 0x31 | M_LABS | epoch u32, x i32, y i32, buttons u32 | A→B, UDP; TCP before a button |
| 0x20 | M_DATA | offer id 6 ASCII, index u16 (file, or 0xFF01 text, 0xFF02 html, 0xFF03 image), bytes | both, bulk stream |

Edges: 0 left, 1 right, 2 top, 3 bottom, always B's own side. `x = y = -2^31` in L_ENTER keeps
B's cursor where it is; otherwise it is placed there (virtual desktop pixels) with
`ABSOLUTE|VIRTUALDESK`.

**Epochs.** Each L_ENTER carries a new epoch. B applies L_KEY, L_BTN, M_LSTATE and M_LABS only
for the current epoch of the session in control, so nothing from an earlier crossing can land.
A later L_ENTER from another laptop wins; the earlier one gets L_LEAVE.

**L_MOVE.** Control goes over to a new session of the same laptop without letting go: A sends the last totals on the
old session, then L_MOVE as the first frame on the new one, with the old sid, the epoch, the last key or button seq and
what is held down. B waits up to 250 ms until the old session has delivered that seq, then carries on with the same
epoch and totals and makes what it holds equal to `down`. If control ended meanwhile B answers L_LEAVE. A keeps
reading the old session for 1 s and closes it. Laptops without the cap (0.8.3) are moved when control is over. Nothing
moves while clipboard data or files are on their way.

**M_LSTATE totals.** dx, dy are running totals in 1/256 px, wheel and hwheel in 1/120 notch,
all starting at 0 with each epoch and never wrapping. B moves by
`floor(total/256) - floor(previous/256)`, so lost packets heal and nothing drifts. `bq` holds
the button mask in bits 0-7 and a 24-bit sample number above; B ignores totals not newer than
the last it applied (UDP can fall behind a TCP copy). A sends on every change at up to 1 kHz
and repeats the last totals at 50 Hz, and sends a TCP copy before each button and before
L_LEAVE, so a click lands exactly where the pointer was.

**Never stuck.** B tracks every key and button it injected and releases them all on L_LEAVE,
L_RELEASE_ALL, a lost session, 250 ms with nothing from A while in control, B locking or showing
the secure desktop (then L_STATE locked, and A gets its cursor back), and panic. A key pressed on
A before crossing keeps its key-up on A. B never sends a key-up for a key it did not press.

**Control is B's choice.** L_ENTER is refused with L_STATE (32) unless Link is on and B allowed
"Can control this laptop" for that laptop; with 16 for 30 s after Ctrl+Alt+Esc on B; with 1/2
while locked. B never forwards injected input, and A refuses to enter the laptop that controls it.
B appends each session (who, start, end, length, reason) to `link_audit.log`.

**Edge return.** B owns its cursor; when it is pushed through the side it entered by, B sends
L_EDGE and releases everything; A puts its own cursor at the matching point.

### Clipboard

On a copy the laptop sends `L_CLIP {"id","formats":[...],"size","hash","text"?,"sizes"?}` to every
connected laptop it allows the clipboard. Formats: `text`, `html` (Windows "HTML Format" bytes as
they are), `image` (PNG; a CF_DIB copy is turned into PNG only when fetched), `files`. Text up to 1 MB
rides along. The receiver puts the rest on its clipboard with delayed rendering (SetClipboardData
with no data, owned by a hidden window): only when a program pastes does WM_RENDERFORMAT fetch it
with `L_CLIP_GET {"id","fmt"}`, which comes back as M_DATA with that format's index and then
`L_CLIP {"id","fmt","end":true,"ok"}` (`ok:false` if the offer is gone). Images go on as both "PNG"
and CF_DIB. A paste waits up to 10 s. Files: `{"formats":["files"],"files":[{"name","size"}],"size"}`;
the receiver (if its "files" permission allows, or its person says yes) sends L_CLIP_GET, gets
M_DATA chunks per file each ended by `L_CLIP {"id","i","end":true}`, stores them in
`%TEMP%/SyncPad/drop/` and puts them on its clipboard as files. Each side checks its own
permissions for the other when sending and when receiving.

### Dragging files across the edge

Where the drag starts, 2-px OLE drop targets (alpha 1, topmost) sit on every monitor side that no
other monitor touches, shown only while the left button is down. An Explorer drag on one gives the
file list (CF_HDROP). When control then crosses (A's L_ENTER, or B's L_EDGE back), that laptop first
sends `L_DRAG {"id","files":[{"name","size"}],"size","count"}` on the control stream; the other
laptop shows a ghost card that follows its cursor. Files are fetched like clipboard files
(`L_CLIP_GET {"id","fmt":"files"}`), into the folder under the cursor at the drop: the Explorer window
there (its visible tab, found with IShellWindows), else the Desktop. Progress shows on the card.

- A to B: the press happened on A, so the release stays on A and A's drag drops on the edge strip
  under the parked cursor; A then sends `L_DRAG {"id","drop":true}` and B drops at its cursor.
- B to A: crossing back releases B's injected press, which ends B's drag on its strip (ignored there).
  A's own mouse hook, on while the ghost shows, catches the release and drops.
- `L_DRAG {"id","cancel":true}`: the drag left the strip without a drop. Ghosts that never drop go
  away after 2 minutes or when control returns first.
- Each side checks its own "files" permission for the other: `false` refuses, `"ask"` and `true`
  allow a drag (letting go is the person's answer).


**Sending without a drag** (capability `resume`). The offer also says `"inbox":true`: the files go to the folder
for received files, after the "files" permission or its person allows them. A file may carry `"dir":"Trip/day 1"`;
each name in it is made safe and the top folder is always a new one. The receiver ends with
`L_DRAG {"id","ended":"ok"|"no"|"stopped"|"failed"}`; the sender stops with `{"id","cancel":true}`.

**Going on after a break** (capability `resume`). The receiver asks with
`L_CLIP_GET {"id","fmt":"files","run":"6 hex","from":{"0":bytes it has, ...}}`, naming only unfinished files. M_DATA and
`end` then carry the run id instead of the offer id, all on one stream, so a file is always a beginning without holes.
When the connection comes back within 2 minutes it asks again with a new run id; data of older runs is dropped. A file
that changed since its first part went is refused. `{"id","fmt":"files","stop":true}` ends it.

## Battery and delay

Only for showing; nothing depends on it, and older versions ignore it.

- Phone to laptop, control stream: `{"t":"health","battery":0..100,"charging":bool,"rtt":ms}`, each part optional. Sent on connecting, when the battery
  changes, and when the delay changed clearly (at most every 5 s). The laptop drops values outside these ranges.
- Laptop to laptop: `"power":{"battery","charging"}` in the first L_HELLO, and later an L_HELLO holding only `power` whenever it changes.

## Phone to phone, directly

Two phones that paired with each other need no laptop. iroh carries everything: it proves who the other side is (the endpoint
id is the public key), encrypts, and finds the way: the same Wi-Fi or a hotspot also without internet, a direct path through
both routers, or a relay. The way through the laptop ("Phone to phone" above) stays for when none of these works.

| ALPN | For |
|---|---|
| `syncpad-pair-phone/1` | Pairing, only while a code is shown |
| `syncpad-phone/1` | Paired phones only; anyone else is refused before a stream is opened |

A stream is a row of frames: length u32 big endian, then at most 1 MiB. The first frame of a stream is JSON and says what it is for.

### Pairing and finding each other

One iroh endpoint per phone serves this and the way to laptops (`net/IrohNode.kt`). It offers only the ALPNs in use, so any other is refused
in the handshake. It keeps its UDP port over restarts, and calls the nearest relay home, timed on the TLS greeting at start and after a change of network.

**The code** is the text `syncpad://phone/` and base64url without padding of:

| Field | Size | |
|---|---|---|
| version | 1 | 1. Higher: "made by a newer SyncPad" |
| id | 32 | endpoint id of the phone that shows it |
| secret | 16 | random, for this code only |
| until | u32 | seconds since 1970; two minutes ahead |
| relay | u8 length, text | without `https://` and the last `/`; `*` at the end stands for `.relay.n0.iroh.link.` |
| name | u8 length, UTF-8 | |
| addresses | u8 count, each IPv4 (4) and port (2) | at most 3, on the networks the phone is in |

**Pairing**, ALPN `syncpad-pair-phone/1`, offered only while a code is shown. The phone that scanned connects to the id, which iroh proves, and opens one stream:

1. Scanner: `{"t":"join","proof":hex,"name","relay","addrs":[...]}`. `proof` = HMAC-SHA256(secret, `"syncpad-pair-phone/1 " + shower's id + " " + scanner's id`), ids in hex.
2. The one who shows it checks the proof and asks its person. Yes: `{"t":"paired","name","relay","addrs"}`. Otherwise `{"t":"no","why"}`.
3. The scanner keeps the other phone and sends `{"t":"saved"}`; then the other keeps it too.

The first right proof uses the code up, whatever the person says. Five wrong ones end it. A code lasts two minutes; once scanned, the person has at least one more to answer.
`why`: `declined`, `late`, `used` (somebody was faster), `old` (the proof belongs to another code). A phone that shows no code (any more) does not offer the ALPN.

**Connections**, ALPN `syncpad-phone/1`. An id that is not paired gets close code 1, "not paired", before a stream is accepted; a phone that was forgotten learns it that way.
Messages are JSON frames of at most 4096 bytes on the first stream, opened by the one who dials, which stays open:

- `{"t":"hello","relay","addrs","front"}` from the dialler, then from the other. The connection counts from here on. `front`: SyncPad is on the screen.
- `{"t":"at",...}` with the same fields, when one of them changed. A relay is used only if it is one of iroh's own; at most 6 addresses, only numeric ones.
- `{"t":"ping"}`, `{"t":"pong"}`: sent before a new stream if nothing was heard for 5 s. No answer and no packet within 3 s: the connection is given up.
  A phone that vanishes while nobody asks is missed after 30 s, by iroh.
- `{"t":"rest","opened":n,"accepted":n}`, see below.

Every further stream belongs to "Files and copied text"; at most 32 are open at a time in each direction.

There is one connection between two phones, used by both. If both dial at once, the one dialled by the phone with the smaller id stays (of two by the same
phone, the newer). No new streams are opened on the other; once all of a phone's streams there have ended it sends `rest` with how many it opened and
accepted, and when both counts match on both sides it is closed. So no stream is cut off.

With SyncPad in front on neither phone, a connection without streams is closed after a minute.

**The same network without internet.** The remembered addresses are tried first. If they changed: with SyncPad in front, or when a phone is to be reached,
a phone sends a few UDP packets within five seconds to port 47813, by broadcast and to 239.255.83.80: kind u8 (1 call, 2 answer), iroh's port u16, and 8 tags of
8 bytes, unused ones random. A tag is the start of SHA-256(`"syncpad near " + day + " " + sender's id + " " + receiver's id`), day = days since 1970, UTC. A phone that
finds a tag meant for it (yesterday's and tomorrow's count too) tries that address through iroh, and answers a call once, only to the caller, with one tag.
There is no name or id in it, it changes daily, and it proves nothing: iroh does.

While a code is shown or was scanned, its secret (in hex) stands for the scanner's id in these tags, as the two do not know each other yet. So a code still
works when its addresses are older than the network.

On a Wi-Fi Direct link the one who is told the other's address dials it with the port remembered (or from the code) and also calls there, without
broadcast, to learn the port if it changed; while it shows a code it calls every six seconds. The owner of the link is not told an address and is found that way.

### Files and copied text

Code: `android/.../peer/PeerShare.kt`, `PeerWire.kt`. Every exchange is a short stream, and either phone opens one when it has something
to say. A message is a JSON frame of at most 128 KiB with `a`; file bytes are frames `20 | bytes` of up to 256 KiB, 32 KiB through a
relay. Several exchanges may follow each other on one stream; who opened it closes it, after the last answer. Everything may be said
twice: the second time changes nothing and gets the same answer. Ids are 32 random hex digits (8 to 32 are taken).

| First message | From | Answer |
|---|---|---|
| `{"a":"offer","b","items":[{"id","kind":"file"\|"clip","name","size"}]}` | sender | `{"a":"answer","b","items":[{"id","state","why"}]}`: how each one stands there. States are those of "Phone to phone", and `moved` |
| `{"a":"answer","b","ok":bool}` | receiver | `{"a":"ok"}` |
| `{"a":"get","id","at"}` | receiver | the file or text, see below. It says yes as well, if the answer is still on its way |
| `{"a":"saved","id"}` | receiver | `ok`. Only needed when the stream ended right after the last byte |
| `{"a":"cancel","id","why"}` | either | `ok`. `why` is `read` or `changed` from the sender, `space`, `save` or `hash` from the receiver, or nothing: the person did it |
| `{"a":"hi"}` | either | `ok`. SyncPad was started again: what is not over is to be offered once more |

`{"a":"no","why"}` instead: `gone` (unknown here), `moved` (goes through the laptop), `cancelled`, `read`, `changed`, `full` (200 are
waiting already), `unpaired`, `bad`.

After `get` the sender says `{"a":"go","size","at","secret"}`, then data frames from byte `at` on, then `{"a":"end","size","sha"}` with
the SHA-256 of the whole file, not only of this part. An empty data frame only says that it is still there; one comes at least every
4 s. Meanwhile the receiver says `{"a":"at","n"}` about three times a second: how far it is. At the end it checks size and sum, and
only then says `{"a":"saved"}`, answered by `ok`. Text goes the same way, as UTF-8, and `size` is then in bytes. An unknown size is -1.

- The receiver fetches, so after a dropout it asks again from the byte it has. The newest `get` for a file counts. The sender remembers
  the sum every 16 MB, and refuses to go on (`changed`) if the file has another time of change than before. When no app says that
  time, it reads and compares what it sent already.
- A phone can only fetch, answer or cancel what is between the two of them. A batch that was offered does not grow.
- An offer waits for up to a day, as long as SyncPad is not closed, and goes out when the other phone is there. Whoever connects again
  offers once more what is not over, so a lost answer or a restart on the other side is made up for.

**Through the laptop instead.** When the other phone was not reached for 8 seconds, and this phone's laptop lists a connected phone whose
`r` fits, a batch that nobody answered or fetched yet goes that way, once: it is sent as `send` or `clip` with `d` = its `b`. From
then on the sender answers `moved` to anything about it. The receiver gets `d` with it from the laptop, takes away its own question for `b` if
there is one, passes on the answer if one was given already, and answers a late offer of `b` with `moved`. So nobody is asked twice, in
whatever order the two arrive. If the laptop refuses the batch, it waits for the direct way again and is not moved a second time. An older
laptop sends no `r`; then it just waits.

## Send with a code

Files to somebody who is not paired: `sendcode.py`, and `send/` in the phone app. ALPN `syncpad-send/1` over iroh.

**Code.** 10 characters of `ABCDEFGHJKLMNPQRSTUVWXYZ23456789`, shown as `ABCDE-FGHJK`. `scrypt(code without the dash, salt "syncpad-send/1", N 2^15, r 8, p 1, 32 bytes)` is the secret key of a temporary iroh endpoint at the sender. The other side makes the same key, takes its public id and dials that. So the endpoint proves that it knows the code, and nobody gets from the id to the code. Link: `https://syncpad-dark.vercel.app/get#ABCDE-FGHJK` (the website never gets what is after the `#`), in the phone app also `syncpad://get/ABCDE-FGHJK`.

**Frames.** u32 big endian length (at most 1 MiB), then a JSON object, or byte `0x20` and file bytes (up to 256 KiB - 1, through a relay 16 KiB - 1).

**First stream**, opened by the receiver:

| From | Message | |
|---|---|---|
| receiver | `{"a":"hello","v":1,"name"}` | |
| sender | `{"a":"no","why"}` | `version`, `taken` (one person only, and somebody has it), `late` |
| sender | `{"a":"list","from","count","size","items":[[path, size, mtimeMs], ...]}` | again until `count` items came |
| receiver | `{"a":"at","n","files"}` | bytes and files that are saved, every second |
| receiver | `{"a":"done"}` | the sender answers `{"a":"ok"}` |
| sender | `{"a":"over","why"}` | `stopped` or `late` |

**Files.** Once the person has said yes, the receiver opens 4 streams, each for many files in turn: `{"a":"get","n":index,"at":offset}`, answered with `{"a":"go","size","at"}`, the bytes, and `{"a":"end","sha"}`: SHA-256 of the bytes of this answer. `{"a":"no","why"}` instead, also in the middle: `read`, `changed`, `taken`, `stopped`. Empty files are not asked for.

**Rules.** The first `get` makes a code for one person that endpoint's. A guest can read the listed files and nothing else. At most 20 guests, 20,000 files, 2^45 bytes. The receiver cleans every part of a path, never overwrites, and goes on from what it has after a dropout or a restart, if the list is the same.
