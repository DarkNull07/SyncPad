"""A pretend phone and host for trying the "Phone screen" page in a browser. Not a test by itself.

    python tests/mirror_page_demo.py [port]        then open http://127.0.0.1:8791/

The page is the real one (index.html, app.js, mirror.js) with a small stand-in for the Python side. The
picture is real H.264 from this laptop's encoder, of a drawn phone: never of the screen. Everything the
page sends is kept, and shown on the drawn phone. By hand or from a script:

    /do?state=ready|none|away|old|denied|stopped&why=locked&control=shell|addon|off|none
    /do?live=1  /do?turn=1  /do?still=1  /do?drop=1 (a gap)  /do?break=1 (a spoilt picture)  /do?bye=1  /do?clear=1
    /do?black=1  /do?tips=1  /do?viewing=1  /do?via=USB  /do?files=active,400
    /do?sound=on|ask|denied|partial|error|old|app      what the phone says about its sound
    /log        what the page sent
The sound is a tone the browser makes and posts to /tone. It goes the whole way, but is played with no volume.
"""
import base64
import ctypes
import hashlib
import json
import math
import os
import queue
import secrets
import socket
import struct
import sys
import threading
import time
from ctypes import byref
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from syncpad import video  # noqa: E402

WEBUI = Path(__file__).resolve().parent.parent / "syncpad" / "webui"
GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
PTR, UINT = ctypes.c_void_p, ctypes.c_uint32


class Canvas:
    """What video.Encoder needs of a Screen, holding a drawn picture instead."""

    def __init__(self, w, h):
        self.size = w, h
        self.device, self.context = video.Com(), video.Com()
        video.api().device(None, 1, None, 0x20 | 0x800, None, 0, 7, byref(self.device.p), None, byref(self.context.p))
        m = self.context.query(video.IID_MULTITHREAD)
        m.raw(5, (ctypes.wintypes.BOOL,), 1)
        m.release()
        self.kept = self.texture(w, h, video.FORMAT_BGRA, 0x20 | 0x8)

    texture = video.Screen.texture

    def put(self, image):
        data = image.tobytes("raw", "BGRA")
        self.context.raw(48, (PTR, UINT, PTR, ctypes.c_char_p, UINT, UINT), self.kept.p, 0, None, data, image.width * 4, 0)

    def close(self):
        for c in (self.kept, self.context, self.device):
            c.release()


def font(size):
    try:
        return ImageFont.truetype("segoeui.ttf", size)
    except OSError:
        return ImageFont.load_default(size)


class Phone:
    """Draws a phone, encodes it, and speaks the WebSocket of the contract to one page."""

    TALL = 1080, 2400

    def __init__(self, emit):
        self.emit = emit
        self.state = {"state": "ready", "name": "Test phone", "via": "Wi-Fi", "why": "", "w": 0, "h": 0, "control": "", "ws": None,
                      "sound": "off", "sound_set": {"on": False, "volume": 80, "mute": False}, "id": "ab12", "tips": True}
        self.tone, self.sounding, self.lock = [], False, threading.Lock()
        self.size = self.TALL
        self.log, self.dots, self.text = [], [], ""
        self.still = self.skip = self.spoil = self.black = False
        self.paused = False
        self.key = None
        self.control = "shell"
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.conn = None
        self.sent, self.acked, self.delay = {}, 0, 0.0
        threading.Thread(target=self._accept, daemon=True).start()

    def tell(self, **change):
        self.state = {**self.state, **change}
        self.emit("mirror", self.state)

    def live(self):
        self.bye()
        self.key = secrets.token_hex(16)
        self.tell(state="live", why="", w=self.size[0], h=self.size[1], control=self.control,
                  ws={"port": self.listener.getsockname()[1], "key": self.key})

    def bye(self):
        self.key = None
        c, self.conn = self.conn, None
        if c:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()

    def api(self, name):
        if name == "mirror_start":
            self.tell(state="asking")
            threading.Timer(1.0, lambda: self.state["state"] == "asking" and self.live()).start()
        elif name == "mirror_stop":
            self.bye()
            self.tell(state="ready", ws=None)
        elif name == "mirror_tips_seen":
            self.state["tips"] = False
        elif name == "mirror_setup":
            self.control = "shell"
            self.emit("toast", {"text": "Control is ready over the cable", "tone": "ok"})
            self.tell(control="shell")

    # ---- the socket
    def _accept(self):
        while True:
            c, _ = self.listener.accept()
            try:
                head = b""
                while b"\r\n\r\n" not in head:
                    d = c.recv(4096)
                    if not d:
                        raise OSError("closed")
                    head += d
                lines = head.decode("latin-1").split("\r\n")
                fields = dict(x.lower().split(": ", 1)[0:1] + x.split(": ", 1)[1:] for x in lines[1:] if ": " in x)
                if not self.key or lines[0].split()[1] != "/" + self.key:
                    c.sendall(b"HTTP/1.1 403 No\r\n\r\n")
                    raise OSError("wrong key")
                self.key = None             # once only
                accept = base64.b64encode(hashlib.sha1(fields["sec-websocket-key"].encode() + GUID).digest()).decode()
                c.sendall(f"HTTP/1.1 101 Go\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode())
                c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.conn, self.sync, self.paused, self.sent = c, True, False, {}
                threading.Thread(target=self._read, args=(c,), daemon=True).start()
                threading.Thread(target=self._film, args=(c,), daemon=True).start()
                threading.Thread(target=self._sing, args=(c,), daemon=True).start()
            except (OSError, KeyError, IndexError):
                c.close()

    @staticmethod
    def _frame(op, data):
        n = len(data)
        size = bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n) if n < 65536 else b"\x7f" + struct.pack(">Q", n)
        return bytes([0x80 | op]) + size + data

    def _read(self, c):
        f = c.makefile("rb")
        try:
            while True:
                a, b = f.read(2)
                n = b & 127
                n = struct.unpack(">H", f.read(2))[0] if n == 126 else struct.unpack(">Q", f.read(8))[0] if n == 127 else n
                mask, data = f.read(4), f.read(n)
                if a & 15 == 8:
                    break
                self._told(json.loads(bytes(x ^ mask[i & 3] for i, x in enumerate(data))))
        except (OSError, ValueError, struct.error):
            pass

    def _told(self, m):
        t = m["t"]
        if t == "ack":
            at = self.sent.pop(m["n"], None)
            self.acked = max(self.acked, m["n"])
            if at:
                self.delay = self.delay * .9 + (time.perf_counter() - at) * 100
            return
        self.log.append(m)
        if t == "touch":
            self.dots = [(m["x"], m["y"], m["a"])] if m["a"] == 0 else self.dots[-60:] + [(m["x"], m["y"], m["a"])]
        elif t == "text":
            self.text += m["s"]
        elif t == "key" and m["k"] == "backspace":
            self.text = self.text[:-1]
        elif t == "sync":
            self.sync = True
        elif t == "pause":
            self.paused, self.sync = m["v"], True
        elif t == "sound":
            self.sounding = m["v"]
            if m["v"] and self.state["sound"] not in ("app", "old"):
                self.tell(sound="on" if self.state["sound"] == "on" else "ask")

    def _sing(self, c):
        """The tone in packets of 20 ms, for as long as the page wants it."""
        n, first, at = 0, True, time.perf_counter()
        try:
            while self.conn is c:
                if self.sounding and not self.paused and self.tone and self.state["sound"] == "on":
                    n += 1
                    d = struct.pack(">BBIBI", 0x15, int(first), n, 1, n * 20) + self.tone[n % len(self.tone)]
                    with self.lock:
                        c.sendall(self._frame(2, d))
                    first = False
                else:
                    first = True
                at = max(at + .02, time.perf_counter() - .1)
                time.sleep(max(0, at - time.perf_counter()))
        except OSError:
            pass

    def draw(self, base, t):
        w, h = base.size
        if self.black:
            return Image.new("RGBA", (w, h), (0, 0, 0))
        im = base.copy()
        d = ImageDraw.Draw(im)
        y = h * .55 + math.sin(t * 2) * h * .2
        for i in range(6):
            x = (t * 260 + i * w / 5) % (w + 200) - 100
            d.ellipse((x - 70, y - 70 + i * 24, x + 70, y + 70 + i * 24), fill=(200, 242, 80) if i % 2 else (90, 150, 220))
        d.text((60, h - 260), self.text[-34:] or "typed text shows here", font=self.small, fill="white")
        d.text((60, 190), f"{t:6.1f} s", font=self.big, fill="white")
        pts = [(x / 65535 * w, y / 65535 * h) for x, y, _ in self.dots]
        if len(pts) > 1:
            d.line(pts, fill=(255, 90, 90), width=10)
        if pts:
            x, y = pts[-1]
            d.ellipse((x - 34, y - 34, x + 34, y + 34), outline=(255, 90, 90), width=10)
        return im

    def _base(self, w, h):
        im = Image.new("RGBA", (w, h), (24, 30, 38))
        d = ImageDraw.Draw(im)
        for i in range(0, h, 12):
            d.rectangle((0, i, w, i + 12), fill=(28 + i * 200 // h, 70 + i * 40 // h, 150 - i * 60 // h))
        d.text((60, 40), "12:30", font=self.small, fill="white")
        for (x, y) in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, h // 2)):     # places to tap
            d.line((x - 60, y, x + 60, y), fill="white", width=4)
            d.line((x, y - 60, x, y + 60), fill="white", width=4)
        d.text((60, 330), "Small text, to see how sharp it is: The quick brown fox 0123456789", font=font(34), fill="white")
        return im

    def _film(self, c):
        self.big, self.small = font(120), font(54)
        video.api()
        video.api().ole.CoInitializeEx(None, 0)
        n, start, size, canvas, enc = 0, time.perf_counter(), None, None, None
        said = 0
        try:
            while self.conn is c:
                now = time.perf_counter()
                if size != self.size:
                    if enc:
                        enc.close()
                        canvas.close()
                    size = self.size
                    canvas, base = Canvas(*size), self._base(*size)
                    enc = video.Encoder(canvas, size[0], 60, 12_000_000)
                    with self.lock:
                        c.sendall(self._frame(1, json.dumps({"t": "geom", "w": size[0], "h": size[1]}).encode()))
                    self.sync = True
                if self.paused or (self.still and not self.sync) or len(self.sent) > 8:
                    time.sleep(.01)
                    if len(self.sent) > 8 and now - min(self.sent.values()) > 2:
                        print("no ack for 2 s: the page is stuck", flush=True)
                        self.sent = {}
                    continue
                canvas.put(self.draw(base, 0 if self.still else now - start))
                key, self.sync = self.sync, False
                data, is_key = enc.encode(key)
                n += 1
                if self.skip:
                    n, self.skip = n + 1, False
                if self.spoil:
                    data, self.spoil = data[:40] + os.urandom(max(0, len(data) - 40)), False
                self.sent[n] = time.perf_counter()
                with self.lock:
                    c.sendall(self._frame(2, video.HEAD.pack(video.KIND, 1 if is_key else 0, n, 0xFFFF, 0xFFFF, *size, 1) + data))
                if now - said > 1:
                    said = now
                    self.emit("mirror_stats", {"ms": round(self.delay), "kbps": 9000})
                time.sleep(max(0, 1 / 60 - (time.perf_counter() - now)))
        except OSError:
            pass
        except (video.Unavailable, video.ComError) as e:
            print("no picture:", e, flush=True)
        finally:
            if enc:
                enc.close()
                canvas.close()


SHIM = """<script>
{const c=AudioNode.prototype.connect;AudioNode.prototype.connect=function(t,...a){if(t instanceof AudioDestinationNode&&!this._off){const g=this.context.createGain();g.gain.value=0;g._off=true;c.call(g,t);c.call(this,g);return t}return c.call(this,t,...a)}}
(async()=>{const o=[],e=new AudioEncoder({output:c=>{const d=new Uint8Array(c.byteLength);c.copyTo(d);o.push([...d])},error:console.error});
 e.configure({codec:'opus',sampleRate:48000,numberOfChannels:2,bitrate:128000,opus:{frameDuration:20000}});
 for(let k=0;k<100;k++){const d=new Float32Array(1920);for(let i=0;i<960;i++)d[i]=d[960+i]=.3*Math.sin(2*Math.PI*440*(k*960+i)/48000);
  const a=new AudioData({format:'f32-planar',sampleRate:48000,numberOfFrames:960,numberOfChannels:2,timestamp:k*20000,data:d});e.encode(a);a.close()}
 await e.flush();fetch('/tone',{method:'POST',body:JSON.stringify(o)})})();
window.pywebview={api:new Proxy({},{get:(_,n)=>n==='then'?undefined:(...a)=>n==='init'?Promise.resolve({version:'demo',settings:{},
 status:{paired:true,connected:true,phone:'Test phone',via:'Wi-Fi',address:'127.0.0.1',port:0,away:'off'},devices:[{id:'ab12',name:'Test phone',live:true,via:'Wi-Fi'}],transfers:[],update:{},link:{peers:[],arrangement:[],options:{}},qr:''})
 :fetch('/api/'+n,{method:'POST',body:JSON.stringify(a)}).then(r=>r.json())})};
addEventListener('load',()=>{new EventSource('/events').onmessage=e=>{const{k,d}=JSON.parse(e.data);SP.recv([{k,d}])}});
</script>"""
LATE = """<script>
if(!window.__mirrorWired){const p=document.querySelector('.page[data-page=screen]');const r=SP.recv;
 SP.recv=b=>{for(const{k,d}of b){if(k==='mirror')MirrorPage.state(d);else if(k==='mirror_stats')MirrorPage.stats(d);else r([{k,d}])}};
 MirrorPage.mount(p,{api,toast,svg,esc})}
</script>"""


def serve(port=8791):
    pages, last = [], {}

    def emit(k, d):
        last[k] = d
        for q in list(pages):
            q.put((k, d))

    phone = Phone(emit)
    emit("mirror", phone.state)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def reply(self, body, kind="application/json"):
            self.send_response(200)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if self.path == "/tone":
                phone.tone = [bytes(d) for d in json.loads(body)]
            elif self.path == "/api/mirror_sound":
                phone.state["sound_set"].update(json.loads(body)[0])
                phone.log.append({"t": "sound_set", **phone.state["sound_set"]})
            else:
                phone.log.append({"t": "api", "name": self.path.rsplit("/", 1)[-1], "args": [str(a)[:80] for a in json.loads(body or b"[]")]})
                phone.api(self.path.rsplit("/", 1)[-1])
            self.reply(b'{"name":"Phone screen.png","copied":true}' if self.path == "/api/mirror_picture" else b"null")

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/":
                html = (WEBUI / "index.html").read_text("utf-8")
                for old in ("connect-src 'none'", "connect-src ws://127.0.0.1:*"):
                    html = html.replace(old, "connect-src 'self' ws://127.0.0.1:*")
                wired = "MirrorPage" in (WEBUI / "app.js").read_text("utf-8")
                if "mirror.css" not in html:
                    html = html.replace("</head>", '<link rel="stylesheet" href="mirror.css"></head>')
                if "mirror.js" not in html:
                    html = html.replace('<script src="app.js">', '<script src="mirror.js"></script><script src="app.js">')
                html = html.replace('<script src="mirror.js">', SHIM + '<script src="mirror.js">')
                html = html.replace("</body>", (f"<script>window.__mirrorWired={str(wired).lower()}</script>{LATE}") + "</body>")
                self.reply(html.encode(), "text/html")
            elif url.path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                q = queue.Queue()
                for k in ("mirror",):
                    q.put((k, last[k]))
                pages.append(q)
                try:
                    while True:
                        try:
                            k, d = q.get(timeout=5)
                            self.wfile.write(f"data: {json.dumps({'k': k, 'd': d})}\n\n".encode())
                        except queue.Empty:
                            self.wfile.write(b": still here\n\n")
                        self.wfile.flush()
                except OSError:
                    pages.remove(q)
                    self.close_connection = True
            elif url.path == "/log":
                self.reply(json.dumps({"log": phone.log, "acked": phone.acked, "waiting": len(phone.sent), "ms": round(phone.delay, 1),
                                       "size": phone.size}).encode())
            elif url.path == "/do":
                q = dict(parse_qsl(url.query))
                if "control" in q:
                    phone.control = q["control"]
                    phone.tell(control=q["control"])
                if "state" in q:
                    phone.bye()
                    phone.tell(state=q["state"], why=q.get("why", ""), ws=None)
                if "live" in q:
                    phone.live()
                if "sound" in q:
                    phone.tell(sound=q["sound"])
                if "locked" in q:
                    phone.tell(locked=q["locked"] == "1")
                if "turn" in q:
                    phone.size = phone.size[::-1]
                if "still" in q:
                    phone.still = q["still"] == "1"
                if "black" in q:
                    phone.black = q["black"] == "1"
                if "tips" in q:
                    phone.tell(tips=q["tips"] == "1")
                if "via" in q:
                    phone.tell(via=q["via"])
                if "files" in q:              # state,done of a file of 1000 on its way to the phone
                    st, done = q["files"].split(",")
                    emit("transfers", [{"dev": "ab12", "laptop": False, "with": "phone", "note": "", "stalled": False, "count": 1, "rate": "", "left": "", "id": 5, "name": "holiday.jpg",
                                        "state": st, "done": int(done), "size": 1000, "to_phone": True, "has_path": False, "sdone": done + " B", "ssize": "1 kB"}])
                if "viewing" in q:
                    emit("status", {"paired": True, "connected": True, "phone": "Test phone", "via": "Wi-Fi", "address": "", "port": 0, "away": "off", "viewing": q["viewing"] == "1"})
                if "drop" in q:
                    phone.skip = True
                if "break" in q:
                    phone.spoil = True
                if "bye" in q:
                    phone.bye()
                if "clear" in q:
                    phone.log.clear()
                    phone.text, phone.dots = "", []
                self.reply(b"{}")
            elif (WEBUI / url.path[1:]).is_file():
                f = WEBUI / url.path[1:]
                self.reply(f.read_bytes(), {".js": "text/javascript", ".css": "text/css"}.get(f.suffix, "application/octet-stream"))
            else:
                self.send_error(404)

    class Http(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, *_):
            pass

    http = Http(("127.0.0.1", port), Handler)
    return http, phone


if __name__ == "__main__":
    server, _ = serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8791)
    print(f"http://127.0.0.1:{server.server_port}/", flush=True)
    server.serve_forever()
