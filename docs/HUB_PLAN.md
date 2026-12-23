# Devices at a glance: plan for 0.11

Eight ideas, built on top of `v10` (nearest relay, side-by-side Overview, resuming transfers).
The popup rework is separate work on `viewers.py`, `overlay.py`, `viewchrome.py`, `linkbackend.py` and `webapp.py`.
So new code lives in new files, and those five get small hooks only.

## What exists and what is missing

| Idea | Today | Missing |
|---|---|---|
| Live device map | Overview shows devices side by side | How they are connected, and what moves between them |
| Battery and charging | Nothing | All of it: Windows, Android, protocol |
| Speed and latency | Delay on the Laptops page, speed on a running transfer | Phones' delay, and both in one place |
| Diagnostics | "Looking for it" | Every failed attempt is thrown away without a reason |
| Activity timeline | `link_audit` file with control sessions, shown nowhere | Connections, transfers, permissions, a page |
| Screen arrangement | Works: drag laptops on the Laptops page | Arrow keys, and a way to it from the map |
| Quick actions | Buttons on each pane | A row you choose yourself |
| Temporary permissions | Permissions are forever | "Until it disconnects" and "For 1 hour" |

## Rules
- Nothing polls while the window is closed. Battery is read once a minute, and only sent when it changed.
- The map moves only while something really happens, and stands still under "reduce motion".
- Older versions keep working: unknown messages are ignored on both sides.
- The timeline stays on this laptop: names and times, never contents, file names only. 500 entries, and Clear.
- A temporary permission is never saved as a permanent one. A crash or restart ends it.

## Parts

### 1. Core: `host/syncpad/hub.py`
- `Activity`: JSON lines `activity.jsonl`, `add(kind, device, text)`, `read(n)`, `clear()`.
- `battery()`: Windows' own state, `None` on a computer without one.
- `Leases`: device id -> what it was before, and when it ends (`session` or a time). `begin`, `end`, `due`.
  Permissions saved to disk are the old ones, so a restart ends the lease.
- `diagnose(...)`: a list of checks, each `ok`, `bad` or `unknown`, with one sentence and one thing to do.

### 2. Temporary permissions
- Options of a laptop: **Always / Until it disconnects / For 1 hour**, next to "What it may do".
- Expiry ends control and open windows at once, and is written to the timeline.

### 3. Why is it not connecting?
- `link.py` remembers the reason of each failed attempt per way (cable, network, internet).
- Checks in order: sharing on here; a network here; found on this network; port answers; key accepted;
  internet allowed on both; this laptop online; relay or direct.
- Shown from "Why?" beside "Looking for it", with **Check again** and **Copy report** (no keys, no addresses of others).

### 4. Overview: side by side or map
- A switch at the top. Map: this laptop in the middle, a line to each device with way, delay and speed.
- Line style tells the way: cable solid, Wi-Fi dashed, internet dotted. Files move as dots along the line.
- Devices on the map take dropped files too, as the panes do.
- Battery and delay on the panes as well.

### 5. Battery over the wire (`docs/PROTOCOL.md`)
- Laptops: a new small JSON frame. Phones: `{"t":"health","battery","charging","rtt"}` on change.

### 6. Quick actions
- A row on the Overview, up to six, chosen in a sheet: send files, clipboard history, view a laptop,
  phone screen, received files, speed test, pause sharing.

### 7. Activity page under More
- Grouped by day, filter by device, Clear.

### 8. Arrangement
- Arrow keys move the chosen laptop. The map links to it.

## Order
1. Core with tests. 2. Temporary permissions. 3. Diagnostics. 4. Activity. 5. Map, quick actions.
6. Battery on Windows, then Android. 7. Arrangement keys. 8. Full tests, then merge after the popup rework.

## Afterwards: run on the other laptop
Send a script or folder to a paired laptop with a strong graphics card, run it there, watch the output live,
and get the results back. Needs: a new permission that is off by default and can be temporary (part 2),
resuming transfers (done), the timeline (part 7) and a Stop button on both sides. Planned on its own.
