"""For the Android test P2pHostTest: the real server and a second phone, in one process.

Prints the pairing link for the phone under test. The second phone says yes to everything, prints what it got, and
answers every file with one of its own. A line "drop" on stdin cuts all connections of the phone under test once.
"""
import hashlib
import json
import sys
import threading
import time
from pathlib import Path

from client import Phone

from syncpad import wire
from syncpad.config import Config
from syncpad.server import Server
from syncpad.winput import DryInput

folder = Path(sys.argv[1])
config = Config(folder / "cfg")
server = Server(config, DryInput(), port=0, discovery_port=0, bind="127.0.0.1", clipboard=False)
server.phones.folder = folder / "passing"
lines = []
control, file = server._control, server._file
server._control = lambda ch, keys, device, *a: (lines.append((device, ch)), control(ch, keys, device, *a))
server._file = lambda ch, device: (lines.append((device, ch)), file(ch, device))
server.start()
other_link = config.pair_link()
other = Phone(other_link, server.port, model="Second phone", p2p=1)
print(config.pair_link(server.port), flush=True)
handles, busy = {}, set()


def channel():
    return Phone(other_link, server.port, kind=wire.KIND_FILE, model="Second phone")


def fetch(i):
    f = channel()
    f.send(t="p2p", a="get", id=i["id"], at=0)
    head = f.recv()
    if head["t"] == "text":
        f.send(t="saved")
        print("text", json.dumps(head["s"]), flush=True)
        return
    h, n = hashlib.sha256(), 0
    while (d := f.ch.recv())[:1] == b"\x20":
        h.update(d[1:])
        n += len(d) - 1
    f.send(t="saved")
    print("file", i["name"], n, h.hexdigest(), flush=True)
    blob = bytes(range(256)) * 9000
    f = channel()
    f.send(t="p2p", a="send", key="back", to=next(iter(handles.values())), files=[{"name": "back.bin", "size": len(blob)}])
    f.send(t="p2p", a="put", id=f.recv()["ids"][0])
    f.recv()
    for k in range(0, len(blob), 60000):
        f.ch.send(b"\x20" + blob[k:k + 60000])
        time.sleep(0.02)
    f.recv()
    print("sent", hashlib.sha256(blob).hexdigest(), flush=True)


def listen():
    while True:
        m = other.recv()
        if m["t"] == "phones":
            handles.clear()
            handles.update({o["name"]: o["h"] for o in m["list"]})
        elif m["t"] == "p2p" and m["a"] == "items":
            for i in m["items"]:
                if i["dir"] == "in" and i["state"] == "asking":
                    other.send(t="p2p", a="answer", b=i["b"], ok=True)
                elif i["dir"] == "in" and i["state"] == "accepted" and i["id"] not in busy:
                    busy.add(i["id"])
                    threading.Thread(target=fetch, args=(i,), daemon=True).start()
                elif i["dir"] == "out":
                    print("out", i["state"], flush=True)


def ping():
    while True:
        other.send(t="ping", ts=1)
        time.sleep(1)


threading.Thread(target=listen, daemon=True).start()
threading.Thread(target=ping, daemon=True).start()
for line in sys.stdin:
    if line.strip() == "drop":
        for device, ch in list(lines):
            if device != other.id:
                ch.close()
server.stop()
