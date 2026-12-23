"""Remote window: see and drive a paired laptop that is not beside you (LAN or iroh).

A (this laptop) opens a second channel to B, KIND_SCREEN with link keys, and asks for
the same hardware H.264 stream the phone gets (server._stream, video.py). Frames are
decoded here by Windows' own H.264 decoder (Media Foundation, CLSID_CMSH264DecoderMFT)
through the same small COM layer video.py uses, so nothing extra ships in the onefile
build: PyAV/FFmpeg is not bundled and would add tens of MB. The decoder runs in
low-latency mode (one picture in, one out, no reordering buffer). Only the newest
decoded picture is kept; the window converts and shows it when it gets to it, so a
slow paint drops stale frames instead of queueing them. Colour conversion and scaling to
the letterbox use Windows' video processor MFT (BT.709, one SIMD pass, ~7 ms at 1080p),
then GDI blits it; Pillow is the fallback. If B cannot make video
("novideo"), the window falls back to the JPEG pictures of screen.py.

Clicking into the picture takes control through Link (L_ENTER at the clicked pixel). This
laptop's own pointer then points at the picture, so it moves without any delay and wears the
shape B's pointer has; its places go out as M_LABS (absolute pixels on B's virtual desktop).
Buttons, wheel and keys use the usual L_* messages. Keys come from the window, so Alt+Tab
and the Windows key stay here; in full screen linkinput takes the keyboard (not the mouse) and
those go to B too. Control ends on Scroll Lock, on the panic chord and whenever the window
loses the keyboard, and resumes when the window gets it back.

B accepts the screen channel only from a paired laptop with "Can control this laptop",
and over the internet (iroh bridge, 127.0.0.2) only with the internet permission too. What B
does about somebody looking is in viewers.py, how the window looks in viewchrome.py.
"""
from __future__ import annotations

import ctypes
import json
import os
import socket
import struct
import threading
import time
from collections import deque
from ctypes import POINTER, byref, c_int32, c_int64, c_uint32, c_uint64, c_void_p, wintypes

from . import viewchrome as vc
from . import wire
from .viewchrome import g32 as _g, u32 as _u
from .viewers import refusal
from .wire import KIND_SCREEN, MAGIC, Channel, LinkKeys, WireError


# ======================================================================== B: who may watch
def may_watch(config, device_id: bytes, addr, link_on: bool) -> bool:
    """Whether paired laptop device_id may open a screen channel to this one."""
    return not refusal(config, device_id, addr, link_on)


# ======================================================================== geometry
def fit(vw: int, vh: int, ax: int, ay: int, aw: int, ah: int):
    """The letterboxed rectangle (x, y, w, h) of a vw x vh picture inside an area."""
    if vw <= 0 or vh <= 0 or aw <= 0 or ah <= 0:
        return ax, ay, max(aw, 0), max(ah, 0)
    s = min(aw / vw, ah / vh)
    w, h = max(1, round(vw * s)), max(1, round(vh * s))
    return ax + (aw - w) // 2, ay + (ah - h) // 2, w, h


def to_target(px: float, py: float, rect, mon) -> tuple[int, int]:
    """A point in the window (inside rect) as a pixel on B's virtual desktop, on monitor mon."""
    x, y, w, h = rect
    fx = min(max((px - x) / max(w - 1, 1), 0.0), 1.0)
    fy = min(max((py - y) / max(h - 1, 1), 0.0), 1.0)
    return int(mon["x"] + round(fx * (mon["w"] - 1))), int(mon["y"] + round(fy * (mon["h"] - 1)))


def place(vw: int, vh: int, area, actual=False, pan=(0, 0)):
    """Where a vw x vh picture goes in area (x, y, w, h): fitted, or at its own size, moved by pan (how far
    its top left corner is past the area's) as far as it is larger than the area, else in the middle."""
    ax, ay, aw, ah = area
    if not actual:
        return fit(vw, vh, ax, ay, aw, ah)
    px, py = clamp_pan(vw, vh, area, pan)
    return (ax - px if vw > aw else ax + (aw - vw) // 2), (ay - py if vh > ah else ay + (ah - vh) // 2), vw, vh


def clamp_pan(vw, vh, area, pan):
    return min(max(int(pan[0]), 0), max(vw - area[2], 0)), min(max(int(pan[1]), 0), max(vh - area[3], 0))


def edge_push(x, y, area, zone, most):
    """At its own size, a pointer this near the area's edge moves the picture: pixels per step (dx, dy)."""
    def one(p, a, n):
        near, far = a + zone - p, p - (a + n - 1 - zone)
        d = -min(near, zone) if near > 0 else min(far, zone) if far > 0 else 0
        return round(d / zone * most)
    return one(x, area[0], area[2]), one(y, area[1], area[3])


def pick_monitor(monitors, index=None) -> int:
    if not monitors:
        return 0
    if index is not None:
        return min(max(int(index), 0), len(monitors) - 1)
    return next((i for i, m in enumerate(monitors) if m.get("primary")), 0)


# ======================================================================== picture quality
QUALITY = ("auto", "sharp", "fast")


def wish(quality: str, via: str, width: int, soft=False):
    """(width asked for, "sharp") for a monitor that wide. Sharp keeps every pixel, and a slow way then gets
    fewer pictures; without it a slow way gets smaller ones, sharpened as soon as the screen is still.
    Automatic: sharp on a cable or the same network, smooth first through the internet or when it jams (soft)."""
    full = min(int(width), 2560)
    if quality == "sharp":
        return full, True
    if quality == "fast":
        return min(full, 1280), False
    return full, via != "internet" and not soft


class Jam:
    """For Automatic on a local network: weak Wi-Fi shows as a round trip far above its best. True (go soft)
    after 3 bad seconds, False again after 15 good ones."""

    def __init__(self):
        self.best, self.soft, self._bad, self._good = None, False, 0, 0

    def look(self, rtt_ms) -> bool:
        """Once a second."""
        if rtt_ms is not None:
            self.best = rtt_ms if self.best is None else min(self.best * 1.01, rtt_ms)
            self._bad, self._good = (self._bad + 1, 0) if rtt_ms > self.best + 60 else (0, self._good + 1)
            self.soft = self._bad >= 3 or self.soft and self._good < 15
        return self.soft


# ======================================================================== A: the screen channel
class Refused(WireError):
    """That laptop answered and said no. why: off, permission, internet, stopped, or "" when it did not say."""

    def __init__(self, why=""):
        super().__init__("refused")
        self.why = why


def open_screen(config, device_id: bytes, host: str, port: int, timeout=5.0, only=False):
    """An authenticated screen channel to a paired laptop: (channel, welcome). only: just to look.
    Raises Refused if it says no, OSError or WireError if it cannot be reached."""
    key = config.devices[device_id]["key"]
    sock = socket.create_connection((host, port), timeout)
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(timeout)
        cn = os.urandom(16)
        sock.sendall(MAGIC + bytes([KIND_SCREEN]) + config.host_id + cn)
        try:
            r = wire.recv_exact(sock, 20)
        except TimeoutError:
            raise
        except (OSError, WireError):           # up to 0.8.3 a laptop that says no just hangs up
            raise Refused() from None
        if r[:4] != MAGIC:
            raise WireError("not SyncPad")
        keys = LinkKeys(key, cn, r[4:])
        ch = Channel(sock, keys.c2s, keys.s2c, wire.MAX_FRAME)
        ch.send(json.dumps({"t": "hello", "role": "host-window", "model": socket.gethostname()[:60],
                            "only": bool(only)}).encode())
        welcome = json.loads(ch.recv())
        if welcome.get("t") != "welcome":
            raise Refused(str(welcome.get("why", "")))
        return ch, welcome
    except BaseException:
        sock.close()
        raise


# ======================================================================== decoding
class DecodeError(OSError):
    pass


class H264Decoder:
    """Windows' software H.264 decoder MFT, low-latency, NV12 out. Use from one thread."""

    CLSID = "62ce7e72-4c71-4d20-b15d-452831a87d9d"
    NOT_ACCEPTING, NEED_MORE = 0xC00D36B5, 0xC00D6D72

    def __init__(self):
        from . import video as v
        self.v = v
        a = v.api()                                  # MFStartup, COM on its first thread
        ole = ctypes.WinDLL("ole32")
        ole.CoInitializeEx(None, 0)                  # and on this one
        self.mft = v.Com()
        hr = ole.CoCreateInstance(byref(v.guid(self.CLSID)), None, 1, byref(v.IID_TRANSFORM), byref(self.mft.p))
        if hr < 0 or not self.mft:
            raise v.Unavailable(f"no H.264 decoder: 0x{hr & 0xFFFFFFFF:08X}")
        self.a = a
        self.size = (0, 0)
        self.stride = 0
        self._t = 0
        try:
            attrs = v.Com()
            self.mft.call(8, (v.PTR,), byref(attrs.p))
            attrs.raw(21, (v.PTR, v.UINT), byref(v.LOW_LATENCY), 1)
            attrs.release()
            try:
                codec = self.mft.query(v.IID_CODEC_API)
                var = v.VARIANT()
                var.vt, var.v = 11, 0xFFFF
                codec.raw(9, (v.PTR, v.PTR), byref(v.LOW_LATENCY), byref(var))
                codec.release()
            except OSError:
                pass
            t = self._type(v.H264)
            try:
                self.mft.call(15, (v.UINT, v.PTR, v.UINT), 0, t.p, 0)
            finally:
                t.release()
            self._output()
            self.mft.call(23, (v.UINT, c_void_p), 0x10000000, None)     # begin streaming
            self.mft.call(23, (v.UINT, c_void_p), 0x10000003, None)     # start of stream
        except BaseException:
            self.close()
            raise

    def _type(self, sub):
        v = self.v
        t = v.Com()
        self.a.media_type(byref(t.p))
        t.call(24, (v.PTR, v.PTR), byref(v.MT_MAJOR), byref(v.VIDEO))
        t.call(24, (v.PTR, v.PTR), byref(v.MT_SUBTYPE), byref(sub))
        return t

    def _output(self):
        """Picks NV12 among what the decoder offers now, and learns the size and stride."""
        v = self.v
        i = 0
        while True:
            t = v.Com()
            if self.mft.raw(14, (v.UINT, v.UINT, v.PTR), 0, i, byref(t.p)) < 0:
                raise DecodeError("decoder offers no NV12")
            sub = v.GUID()
            t.raw(10, (v.PTR, v.PTR), byref(v.MT_SUBTYPE), byref(sub))
            if bytes(sub.b) == bytes(v.NV12.b):
                try:
                    self.mft.call(16, (v.UINT, v.PTR, v.UINT), 0, t.p, 0)
                    size, stride = c_uint64(), c_uint32()
                    t.raw(8, (v.PTR, v.PTR), byref(v.MT_SIZE), byref(size))
                    w, h = size.value >> 32, size.value & 0xFFFFFFFF
                    if t.raw(7, (v.PTR, v.PTR), byref(DEFAULT_STRIDE), byref(stride)) < 0 or not stride.value:
                        stride.value = w
                    self.size, self.stride = (w, h), c_int32(stride.value).value
                    info = v.OUT_INFO()
                    self.mft.call(7, (v.UINT, v.PTR), 0, byref(info))
                    self._provides = bool(info.flags & 0x300)
                    self._out = max(info.size, abs(self.stride) * h * 3 // 2, 1)
                finally:
                    t.release()
                return
            t.release()
            i += 1

    def decode(self, data: bytes):
        """Feeds one Annex B access unit. Returns the newest picture it produced as
        (nv12 bytes, stride, buffer height) or None."""
        v = self.v
        buf, sample = v.Com(), v.Com()
        try:
            self.a.memory_buffer(len(data), byref(buf.p))
            p = c_void_p()
            buf.call(3, (v.PTR, v.PTR, v.PTR), byref(p), None, None)
            ctypes.memmove(p, data, len(data))
            buf.raw(4, ())
            buf.call(6, (v.UINT,), len(data))
            self.a.sample(byref(sample.p))
            sample.call(42, (v.PTR,), buf.p)
            self._t += 166_666
            sample.call(36, (c_int64,), self._t)
            out = None
            for _ in range(2):
                hr = self.mft.raw(24, (v.UINT, v.PTR, v.UINT), 0, sample.p, 0) & 0xFFFFFFFF
                if hr != self.NOT_ACCEPTING:
                    break
                out = self._drain() or out
            if hr & 0x80000000 and hr != self.NOT_ACCEPTING:
                raise DecodeError(f"input: 0x{hr:08X}")
        finally:
            sample.release()
            buf.release()
        return self._drain() or out

    def _drain(self):
        v = self.v
        got = None
        while True:
            o = v.OUT_BUFFER()
            mine = v.Com()
            if not self._provides:
                mem = v.Com()
                self.a.sample(byref(mine.p))
                self.a.memory_buffer(self._out, byref(mem.p))
                mine.call(42, (v.PTR,), mem.p)
                mem.release()
                o.sample = mine.p.value
            status = c_uint32()
            hr = self.mft.raw(25, (v.UINT, v.UINT, v.PTR, v.PTR), 0, 1, byref(o), byref(status)) & 0xFFFFFFFF
            if o.events:
                v.Com(o.events).release()
            sample = v.Com(o.sample) if self._provides else mine
            try:
                if hr == self.NEED_MORE:
                    return got
                if hr == v.STREAM_CHANGE:
                    self._output()
                    continue
                if hr & 0x80000000:
                    raise DecodeError(f"output: 0x{hr:08X}")
                b = v.Com()
                sample.call(41, (v.PTR,), byref(b.p))
                p, n = c_void_p(), c_uint32()
                b.call(3, (v.PTR, v.PTR, v.PTR), byref(p), None, byref(n))
                try:
                    got = (ctypes.string_at(p, n.value), abs(self.stride), self.size[1])
                finally:
                    b.raw(4, ())
                    b.release()
            finally:
                if sample:
                    sample.release()

    def close(self):
        mft = getattr(self, "mft", None)
        if mft:
            mft.raw(23, (self.v.UINT, c_void_p), 0x10000001, None)      # end streaming
            mft.release()


DEFAULT_STRIDE = DISPLAY_APERTURE = None


def _init_guids():
    global DEFAULT_STRIDE, DISPLAY_APERTURE
    from .video import guid
    DEFAULT_STRIDE = guid("644b4e48-1e02-4516-b0eb-c01ca9d49ac6")
    DISPLAY_APERTURE = guid("d7388766-18fe-48c6-a177-ee894867c8c4")     # MF_MT_MINIMUM_DISPLAY_APERTURE


_init_guids()

class Converter:
    """Windows' video processor MFT: NV12 (BT.709 studio range) to top-down BGRX, scaled, in one
    SIMD pass. About ten times faster than doing it with Pillow. Use from one thread."""

    CLSID = "88753b26-5b24-49bd-b2e7-0c445c78c982"
    RGB32 = "00000016-0000-0010-8000-00aa00389b71"

    def __init__(self):
        from . import video as v
        self.v, self.a = v, v.api()
        ole = ctypes.WinDLL("ole32")
        ole.CoInitializeEx(None, 0)
        self.mft = v.Com()
        hr = ole.CoCreateInstance(byref(v.guid(self.CLSID)), None, 1, byref(v.IID_TRANSFORM), byref(self.mft.p))
        if hr < 0 or not self.mft:
            raise v.Unavailable(f"no video processor: 0x{hr & 0xFFFFFFFF:08X}")
        self.key = None
        self._t = 0

    def _type(self, sub, w, h, stride):
        v = self.v
        t = v.Com()
        self.a.media_type(byref(t.p))
        t.call(24, (v.PTR, v.PTR), byref(v.MT_MAJOR), byref(v.VIDEO))
        t.call(24, (v.PTR, v.PTR), byref(v.MT_SUBTYPE), byref(sub))
        t.call(22, (v.PTR, c_uint64), byref(v.MT_SIZE), w << 32 | h)
        t.call(22, (v.PTR, c_uint64), byref(v.MT_ASPECT), 1 << 32 | 1)
        t.call(21, (v.PTR, v.UINT), byref(v.MT_INTERLACE), 2)
        t.call(21, (v.PTR, v.UINT), byref(DEFAULT_STRIDE), stride)
        return t

    def _setup(self, stride, bh, w, h, ow, oh):
        v = self.v
        self.mft.raw(23, (v.UINT, c_void_p), 0, None)                  # flush
        inp = self._type(v.NV12, stride, bh, stride)
        inp.call(21, (v.PTR, v.UINT), byref(v.MT_MATRIX), 1)          # BT.709
        inp.call(21, (v.PTR, v.UINT), byref(v.MT_RANGE), 2)           # 16..235
        area = struct.pack("<hhhhii", 0, 0, 0, 0, w, h)               # the visible part: rows past h are padding
        inp.call(26, (v.PTR, ctypes.c_char_p, v.UINT), byref(DISPLAY_APERTURE), area, len(area))
        out = self._type(v.guid(self.RGB32), ow, oh, ow * 4)
        try:
            self.mft.call(15, (v.UINT, v.PTR, v.UINT), 0, inp.p, 0)
            self.mft.call(16, (v.UINT, v.PTR, v.UINT), 0, out.p, 0)
        finally:
            inp.release()
            out.release()
        self.mft.call(23, (v.UINT, c_void_p), 0x10000000, None)
        self.key = (stride, bh, w, h, ow, oh)

    def convert(self, data: bytes, stride: int, bh: int, w: int, h: int, ow: int, oh: int, into=None):
        """BGRX bytes, ow x oh, top-down, of the visible w x h of an NV12 picture (the rest is
        cropped by scaling only the visible rows: buffer rows past h are padding). into: an address
        to write them to instead of returning them."""
        v = self.v
        if (stride, bh, w, h, ow, oh) != self.key:
            self._setup(stride, bh, w, h, ow, oh)
        buf, sample = v.Com(), v.Com()
        try:
            self.a.memory_buffer(len(data), byref(buf.p))
            p = c_void_p()
            buf.call(3, (v.PTR, v.PTR, v.PTR), byref(p), None, None)
            ctypes.memmove(p, data, len(data))
            buf.raw(4, ())
            buf.call(6, (v.UINT,), len(data))
            self.a.sample(byref(sample.p))
            sample.call(42, (v.PTR,), buf.p)
            self._t += 166_666
            sample.call(36, (c_int64,), self._t)
            sample.call(38, (c_int64,), 166_666)
            self.mft.call(24, (v.UINT, v.PTR, v.UINT), 0, sample.p, 0)
        finally:
            sample.release()
            buf.release()
        n = ow * oh * 4
        o = v.OUT_BUFFER()
        mine, mem = v.Com(), v.Com()
        self.a.sample(byref(mine.p))
        self.a.memory_buffer(n, byref(mem.p))
        mine.call(42, (v.PTR,), mem.p)
        o.sample = mine.p.value
        status = c_uint32()
        try:
            hr = self.mft.raw(25, (v.UINT, v.UINT, v.PTR, v.PTR), 0, 1, byref(o), byref(status)) & 0xFFFFFFFF
            if o.events:
                v.Com(o.events).release()
            if hr & 0x80000000:
                raise DecodeError(f"convert: 0x{hr:08X}")
            p, size = c_void_p(), c_uint32()
            mem.call(3, (v.PTR, v.PTR, v.PTR), byref(p), None, byref(size))
            try:
                if into:
                    ctypes.memmove(into, p, min(size.value, n))
                    return None
                return ctypes.string_at(p, min(size.value, n))
            finally:
                mem.raw(4, ())
        finally:
            mem.release()
            mine.release()

    def close(self):
        if self.mft:
            self.mft.release()


# BT.709 studio range to the full range Pillow's YCbCr expects.
_YLUT = [min(max(round((i - 16) * 255 / 219), 0), 255) for i in range(256)]
_CLUT = [min(max(round((i - 128) * 255 / 224 + 128), 0), 255) for i in range(256)]


def nv12_image(data: bytes, stride: int, bh: int, w: int, h: int, out_w: int, out_h: int):
    """An RGB PIL image of the visible w x h of an NV12 picture, scaled to out_w x out_h."""
    from PIL import Image
    w, h = min(w, stride), min(h, bh)
    y = Image.frombuffer("L", (stride, bh), data[:stride * bh], "raw", "L", 0, 1).crop((0, 0, w, h))
    uv = Image.frombuffer("LA", (stride // 2, bh // 2), data[stride * bh:stride * bh + stride * (bh // 2)],
                          "raw", "LA", 0, 1).crop((0, 0, w // 2, h // 2))
    u, v = uv.split()
    size = (max(out_w, 1), max(out_h, 1))
    fast = Image.Resampling.BILINEAR
    planes = [y.resize(size, fast).point(_YLUT), u.resize(size, fast).point(_CLUT), v.resize(size, fast).point(_CLUT)]
    return Image.merge("YCbCr", planes).convert("RGB")


# ======================================================================== the stream reader
class ScreenStream:
    """Reads B's screen channel on its own thread. `latest` is the newest picture:
    ("nv12", data, stride, bh, w, h) or ("jpeg", bytes, w, h). on_frame() is called after each."""

    def __init__(self, ch, welcome, monitor=0, width=1920, far=False, on_frame=lambda: None, decoder=H264Decoder,
                 pictures=False, sharp=True, only=False):
        self.ch, self.welcome = ch, welcome
        self.monitor, self.width, self.far = monitor, width, far
        self.sharp, self.only = sharp, only
        self.shape = 0                   # B's pointer: one of video.SHAPES, 0 not told
        self.trouble = ""                # why there is no video now: locked, secure (a Windows prompt)
        self.bye = ""                    # why B ended it
        self.sizes = deque(maxlen=400)   # (arrival, bytes), for the data rate
        self.route = None                # (host, port) it was opened on
        self.moved = False               # closed here, to go on over a better route
        self.on_frame = on_frame
        self.decoder_factory = decoder
        self.latest = None
        self.pointer = (65535, 65535)
        self.monitors = 1
        self.mode = "starting"           # starting, video, pictures, ended
        self.frames = deque(maxlen=120)  # arrival times, for the frame rate
        self.decode_ms = deque(maxlen=60)
        self.error = ""
        self.pictures_only = pictures    # this laptop cannot decode H.264: ask for JPEG pictures
        self.no_decoder = False
        self._run = True
        self._dec = None
        self._lock = threading.Lock()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="syncpad-remotewin-rx")

    def start(self):
        self.thread.start()
        return self

    def fps(self):
        now = time.perf_counter()
        return sum(1 for t in self.frames if now - t < 1.0)

    def kbps(self):
        now = time.perf_counter()
        return round(sum(n for t, n in list(self.sizes) if now - t < 1.0) * 8 / 1000)

    def say(self, **m):
        try:
            self.ch.send(json.dumps(m).encode())
        except (OSError, WireError):
            pass

    def view(self, monitor=None, width=None, sharp=None, only=None):
        """Changes what is asked for, while it runs."""
        old = self.monitor
        self.monitor = old if monitor is None else monitor
        self.width = width or self.width
        self.sharp = self.sharp if sharp is None else sharp
        self.only = self.only if only is None else only
        self.say(t="view", m=self.monitor, w=self.width, sharp=self.sharp, far=self.far, only=self.only)
        if self.monitor != old:
            self.say(t="key")

    def rest(self, on: bool):
        """The window is minimised: B stops making pictures, but keeps everything ready."""
        if self.welcome.get("video", 0) >= 2:
            self.say(t="pause" if on else "resume")

    def close(self):
        self._run = False
        try:
            self.ch.close()
        except OSError:
            pass

    def _set(self, frame):
        self.latest = frame
        self.trouble = ""
        self.frames.append(time.perf_counter())
        self.on_frame()

    def _loop(self):
        try:
            if self.welcome.get("video") and not self.pictures_only:
                self.ch.send(json.dumps({"t": "stream", "w": self.width, "m": self.monitor,
                                         "sharp": self.sharp, "far": self.far, "only": self.only}).encode())
                self._video()
            if self._run:
                self._pictures()
        except (OSError, WireError, ValueError, struct.error) as e:
            self.error = self.error or str(e)
        finally:
            self.mode = "ended"
            if self._dec:
                self._dec.close()
            self.on_frame()

    def _video(self):
        from . import video
        dec = None
        self.ch.sock.settimeout(30)
        while self._run:
            d = self.ch.recv()
            self.sizes.append((time.perf_counter(), len(d)))
            if d[:1] == b"{":
                m = json.loads(d)
                if m.get("t") == "novideo":
                    return
                self._told(m)
                continue
            if len(d) < video.HEAD.size or d[0] != video.KIND:
                continue
            _, flags, n, px, py, w, h, mons = video.HEAD.unpack_from(d)
            body = d[video.HEAD.size:]
            if flags & video.ALIVE:
                self.ch.send(bytes([wire.M_ACK]) + (0).to_bytes(4, "big"))
                continue
            self.pointer, self.monitors = (px, py), max(mons, 1)
            if flags & video.POINTER_ONLY:
                if w in video.SHAPES or w == video.OWN_SHAPE:
                    self.shape = w
                self.on_frame()
                continue
            if flags & video.JPEG:
                self.ch.send(bytes([wire.M_ACK]) + (0).to_bytes(4, "big"))
                self._set(("jpeg", body, w, h))
                self.trouble = "helper"          # the lock screen, seen through the helper
                continue
            if dec is None:
                try:
                    dec = self._dec = self.decoder_factory()
                except OSError as e:          # no decoder on this laptop: the next channel asks for pictures
                    self.error, self.no_decoder = str(e), True
                    raise
            t0 = time.perf_counter()
            try:
                pic = dec.decode(body)
            except OSError:
                self.ch.send(b'{"t":"key"}')
                pic = None
            self.ch.send(bytes([wire.M_ACK]) + n.to_bytes(4, "big"))
            self.mode = "video"
            if pic:
                self.decode_ms.append((time.perf_counter() - t0) * 1000)
                self._set(("nv12", pic[0], pic[1], pic[2], w, h))

    def _told(self, m):
        if m.get("t") == "lost":
            self.trouble = "helper" if m.get("picture") else "locked" if m.get("locked") else "secure"
            self.on_frame()
        elif m.get("t") == "bye":
            self.bye = str(m.get("why", ""))

    def _pictures(self):
        self.mode = "pictures"
        self.ch.sock.settimeout(30)
        while self._run:
            self.ch.send(json.dumps({"t": "next", "w": self.width, "q": 70, "m": self.monitor,
                                     "wait": 250, "v": 2}).encode())
            d = self.ch.recv()
            while d[:1] == b"{":
                self._told(json.loads(d))
                d = self.ch.recv()
            self.sizes.append((time.perf_counter(), len(d)))
            if len(d) < 12 or d[0] != wire.M_FRAME:
                continue
            _, cx, cy, fw, fh, mons, _ = struct.unpack_from(">BHHHHBH", d)
            self.pointer, self.monitors = (cx, cy), max(mons, 1)
            if d[12:]:
                self._set(("jpeg", d[12:], fw, fh))
            else:
                self.on_frame()


# ======================================================================== control, without any window
KEEP = -0x80000000       # L_ENTER x, y: B's pointer stays where it is
NUMLOCK_SC, PAUSE_SC = 0x145, 0x245

# Left and right Ctrl, Shift, Alt and Windows keys: scancode -> virtual key.
MODIFIERS = {0x1D: 0xA2, 0x11D: 0xA3, 0x2A: 0xA0, 0x36: 0xA1, 0x136: 0xA1, 0x38: 0xA4, 0x138: 0xA5, 0x15B: 0x5B, 0x15C: 0x5C}


def _key_down(vk) -> bool:
    return bool(_u.GetAsyncKeyState(vk) & 0x8000)


# Menu "Send keys": (what it says, the keys as people know them, scancodes pressed in order)
COMBOS = (
    ("Task Manager", "Ctrl + Shift + Esc", (0x1D, 0x2A, 0x01)),
    ("Show desktop", "Win + D", (0x15B, 0x20)),
    ("Start", "Win", (0x15B,)),
    ("Switch window", "Alt + Tab", (0x38, 0x0F)),
    ("Close window", "Alt + F4", (0x38, 0x3E)),
    ("Print Screen", "PrtSc", (0x137,)),
    ("F11", "", (0x57,)),
)


def scancode(vk: int, lparam: int) -> int:
    """The Link scancode (0x100 E0, 0x200 E1) of a WM_KEYDOWN or WM_KEYUP."""
    if vk == 0x13:
        return PAUSE_SC
    return (lparam >> 16) & 0x1FF


class WindowControl:
    """The input half of a remote window: a click takes control, then every place, button, wheel turn and key
    goes to B until release().

    rect() gives the picture's place in window pixels (x, y, w, h); monitor() B's monitor dict
    shown in it; keys() whether all keys are wanted, also those Windows keeps (full screen).
    Called from the UI thread; move() from Link.feed, for a capture that takes the mouse too."""

    def __init__(self, link, device_id: bytes, rect, monitor, on_change=lambda: None, keys=lambda: False):
        self.link, self.device_id = link, device_id
        self.rect, self.monitor, self.keys = rect, monitor, keys
        self.on_change = on_change
        self.pos = (0.0, 0.0)              # the pointer in window pixels while controlling
        self.active = False
        self.view_only = False
        self.sent = None                   # the last place sent, B's pixels
        self.sent_at = 0.0
        self.again = False                 # it went out by UDP only: said once more when the pointer rests
        self.held = set()                  # buttons down over there
        self.session = None                # the link session it runs on: gone means a dropout, not a release

    @property
    def controller(self):
        return self.link.controllers.get(self.device_id)

    def _inside(self, x, y):
        r = self.rect()
        return r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]

    def take(self, x=None, y=None) -> bool:
        """Control starts, with B's pointer at that spot of the picture, or where it is."""
        if self.active:
            return True
        m = self.monitor()
        if self.view_only or not m:
            return False
        at = (KEEP, KEEP) if x is None else to_target(x, y, self.rect(), m)
        from . import linkinput
        self.link.window = self
        with linkinput.capturing(linkinput.KEYS if self.keys() else linkinput.OFF):
            ok = self.link.enter_at(self.device_id, wire.EDGE_LEFT, *at)
        if not ok:
            if self.link.window is self:
                self.link.window = None
            return False
        self.active, self.sent = True, None
        self.session = getattr(self.controller, "ch", None)
        self.held.clear()
        if x is not None:
            self.pos = (float(x), float(y))
            self._place(at)
        self.on_change()
        return True

    def recapture(self):
        """keys() changed while in control."""
        if self.active:
            from . import linkinput
            with linkinput.capturing(linkinput.KEYS if self.keys() else linkinput.OFF):
                self.link._capture(True)

    def click(self, x: int, y: int, button: int = 0) -> bool:
        """A button went down on the picture. The first one takes control, and lands too."""
        if not self._inside(x, y) or not self.take(x, y):
            return False
        self.to(x, y)
        c = self.controller
        if c is not None and button is not None:
            self.held.add(button)
            c.button(button, True)
        return True

    def button_up(self, button: int):
        self.held.discard(button)
        c = self.controller
        if self.active and c is not None:
            c.button(button, False)

    def let_go(self):
        """The window lost the mouse with buttons down."""
        for b in list(self.held):
            self.button_up(b)

    def _place(self, at):
        c = self.controller
        if c is not None:
            self.sent, self.sent_at, self.again = at, time.monotonic(), True
            c.absolute(*at)

    def to(self, x: int, y: int) -> bool:
        """The pointer is at x, y in the window. Beside the picture it only counts with a button held."""
        m = self.monitor()
        if not self.active or not m or not (self.held or self._inside(x, y)):
            return False
        self.pos = (float(x), float(y))
        at = to_target(x, y, self.rect(), m)
        if at != self.sent:
            self._place(at)
        return True

    def settle(self):
        """The pointer rests: its last place once more, in case that packet was lost."""
        if self.active and self.again and time.monotonic() - self.sent_at > 0.05:
            self.again = False
            c = self.controller
            if c is not None:
                c.absolute(*self.sent)

    def wheel(self, v: int, h: int = 0):
        c = self.controller
        if self.active and c is not None:
            c.wheel(v, h)

    def key(self, sc: int, down: bool) -> bool:
        c = self.controller
        return bool(self.active and c is not None and c.key(sc, down))

    def loose(self, is_down=_key_down):
        """Ctrl+Alt+Del and Windows prompts take the keyboard without a word, key-ups included: a modifier
        nobody holds here any more is let go over there too."""
        c = self.controller
        if self.active and c is not None:
            for kind, sc in list(c.down):
                if kind == "k" and sc in MODIFIERS and not is_down(MODIFIERS[sc]):
                    c.key(sc, False)

    def press(self, combo) -> bool:
        """A key combination from the menu. Takes control for it if need be."""
        if not self.take():
            return False
        for sc in combo:
            self.key(sc, True)
        for sc in reversed(combo):
            self.key(sc, False)
        return True

    def move(self, dx_q8: int, dy_q8: int) -> bool:
        if not self.active:
            return False
        c = self.controller
        r, m = self.rect(), self.monitor()
        x, y = self.pos[0] + dx_q8 / 256, self.pos[1] + dy_q8 / 256
        inside = r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]
        if not inside:
            if c is None or not (c._mask & 0xFF):
                self.release()             # out of the picture with nothing held: control comes back
                return True
            x = min(max(x, r[0]), r[0] + r[2] - 1)
            y = min(max(y, r[1]), r[1] + r[3] - 1)
        self.pos = (x, y)
        if c is not None and m:
            c.absolute(*to_target(x, y, r, m))
        self.on_change()
        return True

    def check(self) -> bool:
        """Control may have ended elsewhere: Scroll Lock, the panic chord, B locking, the link lost.
        True when it just did."""
        if self.active:
            c = self.link.current
            if c is None or c.device_id != self.device_id:
                self._done()
                return True
        return False

    def release(self):
        if self.active:
            c = self.link.current
            if c is not None and c.device_id == self.device_id:
                self.link.release()        # lets go of everything held over there
            self._done()

    def _done(self):
        self.active = False
        self.held.clear()
        if self.link.window is self:
            self.link.window = None
        self.on_change()


# ======================================================================== what the window says
def explain(phase: str, name: str, why="", internet=False):
    """(title, what to do, button) for a window without a live picture. button: "", "again"."""
    if phase == "connecting":
        return f"Connecting to {name}", "This takes a few seconds.", ""
    if phase == "starting":
        return f"Connecting to {name}", "Connected. Starting the picture.", ""
    if phase == "lost":
        return f"Reconnecting to {name}", "The connection dropped. This window carries on by itself.", ""
    if phase == "asleep":
        return f"{name} stopped answering", ("It may have gone to sleep or lost its network. Wake it up; "
                                             "this window carries on by itself."), "again"
    if phase == "missing":
        s = f"Turn {name} on, and check that SyncPad runs there and that both laptops are online or joined by a cable."
        if not internet:
            s += f" On different networks, turn on \u201cConnect over the internet\u201d for each other on both laptops."
        return f"Can't find {name}", s, "again"
    if phase == "locked":
        return f"{name} is locked", "Unlock it over there. The picture comes back by itself.", ""
    if phase == "secure":
        return f"{name} shows a Windows security prompt", "Only somebody at that laptop can answer it. The picture comes back afterwards.", ""
    if phase == "off":
        return "Laptop link is off here", "Turn it on in SyncPad, under Laptops.", ""
    if phase == "forgotten":
        return f"{name} is not paired any more", "Pair the two laptops again in SyncPad, under Laptops.", ""
    if phase == "stopped":
        return f"Stopped at {name}", "Somebody there pressed Stop. That keeps this laptop out for 30 seconds; after that you can try again.", "again"
    if phase == "refused":
        if why == "off":
            return f"Laptop link is off on {name}", f"On {name}, open SyncPad, Laptops, and turn it on.", "again"
        if why == "internet":
            return f"{name} allows this only on the same network", f"On {name}, open SyncPad, Laptops, and turn on \u201cConnect over the internet\u201d for this laptop.", "again"
        s = f"On {name}, open SyncPad, Laptops, and turn on \u201cCan control this laptop\u201d"
        s += " and \u201cConnect over the internet\u201d" if internet and why != "permission" else ""
        return f"{name} does not allow this yet", s + " for this laptop.", "again"
    return name, "", ""


ROUTES = {"cable": "Cable", "lan": "Network", "internet": "Internet"}


def stats_line(via, fps, ms, mode="video", relay=False):
    out = [ROUTES.get(via, "Network") + (" (relay)" if relay else ""), f"{fps} fps" if fps else "still"]
    if ms is not None:
        out.append("<1 ms" if ms < 1 else f"{ms:.0f} ms")
    if mode == "pictures":
        out.append("no video chip")
    return " \u00b7 ".join(out)


# ======================================================================== the window (Win32)
WM_DESTROY, WM_SIZE, WM_SETFOCUS, WM_KILLFOCUS, WM_PAINT, WM_CLOSE, WM_ERASEBKGND = 0x02, 0x05, 0x07, 0x08, 0x0F, 0x10, 0x14
WM_SETTINGCHANGE, WM_SETCURSOR, WM_MOUSEACTIVATE, WM_GETMINMAXINFO, WM_DRAWITEM, WM_MEASUREITEM = 0x1A, 0x20, 0x21, 0x24, 0x2B, 0x2C
WM_NCHITTEST, WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP, WM_SYSCHAR = 0x84, 0x100, 0x101, 0x104, 0x105, 0x106
WM_COMMAND, WM_SYSCOMMAND, WM_TIMER, WM_MOUSEMOVE = 0x111, 0x112, 0x113, 0x200
WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONDOWN, WM_RBUTTONUP, WM_MBUTTONDOWN, WM_MBUTTONUP = 0x201, 0x202, 0x204, 0x205, 0x207, 0x208
WM_MOUSEWHEEL, WM_XBUTTONDOWN, WM_XBUTTONUP, WM_MOUSEHWHEEL, WM_CAPTURECHANGED = 0x20A, 0x20B, 0x20C, 0x20E, 0x215
WM_DROPFILES, WM_DPICHANGED, WM_APP = 0x233, 0x02E0, 0x8000
WM_FRAME, WM_POINTER, WM_RAISE, WM_DO = WM_APP + 1, WM_APP + 2, WM_APP + 3, WM_APP + 4
BUTTON_MSGS = {WM_LBUTTONDOWN: (0, 1), WM_LBUTTONUP: (0, 0), WM_RBUTTONDOWN: (1, 1), WM_RBUTTONUP: (1, 0),
               WM_MBUTTONDOWN: (2, 1), WM_MBUTTONUP: (2, 0), WM_XBUTTONDOWN: (3, 1), WM_XBUTTONUP: (3, 0)}
VK_TAB, VK_RETURN, VK_ESCAPE, VK_SPACE, VK_F4, VK_F11 = 0x09, 0x0D, 0x1B, 0x20, 0x73, 0x7A
ARROWS = {0x25: (-1, 0), 0x26: (0, -1), 0x27: (1, 0), 0x28: (0, 1)}
TICK, ANIM = 1, 2

BAR = 44                 # toolbar height, DIP
QUIET = False            # tests: windows stay far off screen and never ask for the keyboard
SEARCH = 8.0             # seconds of looking for it before saying it is not there

_CLASS, _BAR_CLASS, _TOAST_CLASS = "SyncPadRemoteWindow", "SyncPadViewBar", "SyncPadViewToast"
_windows = {}            # hwnd (the window, its bar, its toast) -> RemoteWindow
_open = {}               # (id(link), device id) -> RemoteWindow


def _proc(hwnd, msg, wp, lp):
    w = _windows.get(hwnd)
    if w is not None:
        try:
            r = (w._msg if hwnd == w.hwnd else w._bar_msg if hwnd == w.bar else w._toast_msg)(hwnd, msg, wp, lp)
            if r is not None:
                return r
        except Exception:
            pass
    return _u.DefWindowProcW(hwnd, msg, wp, lp)


def _short(v):
    return ctypes.c_short(v & 0xFFFF).value


def _icon():
    """SyncPad's own icon, from the exe or from the source folder."""
    import sys
    from pathlib import Path
    try:
        sh = ctypes.WinDLL("shell32")
        sh.ExtractIconW.restype = wintypes.HICON
        sh.ExtractIconW.argtypes = (wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT)
        src = sys.executable if getattr(sys, "frozen", False) else str(Path(__file__).resolve().parents[1] / "syncpad.ico")
        return sh.ExtractIconW(None, src, 0) or None
    except OSError:
        return None


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("show", wintypes.UINT), ("min", wintypes.POINT),
                ("max", wintypes.POINT), ("normal", wintypes.RECT)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("icon", wintypes.BOOL), ("x", wintypes.DWORD), ("y", wintypes.DWORD), ("mask", wintypes.HBITMAP), ("colour", wintypes.HBITMAP)]


class RemoteWindow:
    """B's screen in a window on A. open() returns at once.

    Threads: the window's own (messages, input, blitting), one that keeps the connection (_connect), the
    stream's (decoding) and one that turns the newest picture into pixels at the window's size (_convert),
    so that input never waits for a picture."""

    def __init__(self, link, device_id: bytes, monitor=None, screen=open_screen, decoder=H264Decoder, view_only=False,
                 on_event=lambda kind, data: None):
        self.link, self.device_id = link, device_id
        self.name = link.config.devices.get(device_id, {}).get("name", "Laptop")
        self.screen_opener, self.decoder = screen, decoder
        self.on_event = on_event
        mine = self._saved()
        self.quality = mine.get("quality") if mine.get("quality") in QUALITY else "auto"
        self.actual = bool(mine.get("actual"))
        self.want_monitor = monitor
        self.view_only = bool(view_only)
        self.hwnd = self.bar = self.toast = None
        self.stream = None
        self.frame = None                   # the newest picture, kept when the connection drops
        self.monitors = []
        self.mon_index = 0
        self.phase, self.why = "connecting", ""
        self.had = False                    # there was a picture before
        self.full = False
        self.dpi, self.client, self.video = 96, (0, 0), (0, 0, 0, 0)
        self.pan = (0, 0)
        self.jam = Jam()
        self.present_ms = deque(maxlen=60)
        self._front = self._back = None     # vc.Dib: shown, being made
        self._made = self._made_at = None
        self._swap = threading.Lock()
        self._work = threading.Event()
        self._posted = self._pointer_posted = False
        self._arrived = 0.0
        self._again = threading.Event()     # "Try again"
        self._resume = False                # control goes on once the window has the keyboard and a picture
        self._kbd = False                   # moving through the toolbar with the keyboard: show where
        self._stats = ""
        self._hint = ("", 0.0)
        self._trouble_since = self._started = self._route_since = 0.0
        self._bar_y = 0.0                   # full screen: 0 shown, -height hidden
        self._bar_want = False
        self._bar_top_since = self._bar_left = 0.0
        self._drag = None
        self._said = None                   # the card on screen
        self._ended = "user"
        self.control = WindowControl(link, device_id, lambda: self.video, self._monitor, self._ctl_changed, lambda: self.full)
        self.control.view_only = self.view_only
        self.thread = None
        self.closed = threading.Event()
        self.opened = threading.Event()

    # ---- public
    def open(self):
        self.thread = threading.Thread(target=self._run, daemon=True, name="syncpad-remotewin")
        self.thread.start()
        return self

    def close(self):
        self.opened.wait(5)
        if self.hwnd:
            _u.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def raise_(self):
        self.opened.wait(5)
        if self.hwnd:
            _u.PostMessageW(self.hwnd, WM_RAISE, 0, 0)

    def do(self, what, arg=None):
        """Runs an action on the window's thread: what a button or menu does."""
        self._todo = (what, arg)
        _u.PostMessageW(self.hwnd, WM_DO, 0, 0)

    def leave_view_only(self):
        """The person took the mouse to that laptop at the screen edge or with the keys (Link, any thread)."""
        self.view_only = self.control.view_only = False
        self.do("toggle_view", False)

    def move(self, dx_q8, dy_q8):           # Link.feed, on the input thread
        return self.control.move(dx_q8, dy_q8)

    @property
    def device_id_hex(self):
        return self.device_id.hex()

    def _event(self, kind, **data):
        try:
            self.on_event(kind, data)
        except Exception:
            pass

    # ---- what is remembered for each laptop
    def _saved(self):
        try:
            return dict(self.link.config.settings.get("view_windows", {}).get(self.device_id.hex(), {}))
        except (AttributeError, TypeError, ValueError):
            return {}

    def _save(self):
        cfg = self.link.config
        try:
            with cfg.lock:
                cfg.settings.setdefault("view_windows", {})[self.device_id.hex()] = {"quality": self.quality, "actual": self.actual}
                cfg.save()
        except (AttributeError, OSError, TypeError):
            pass

    # ---- connection
    def _monitor(self):
        return self.monitors[self.mon_index] if self.mon_index < len(self.monitors) else None

    def _controller(self):
        return self.link.controllers.get(self.device_id)

    @property
    def via(self):
        c = self._controller()
        return getattr(c, "via", "lan") if c is not None else ""

    def _take_monitors(self):
        """B's monitors as it last told them, also when they change while the window is open. True if new."""
        c = self._controller()
        mons = ((c.welcome if c is not None else None) or {}).get("monitors") or [{"x": 0, "y": 0, "w": 1920, "h": 1080}]
        if mons == self.monitors:
            return False
        now = self._monitor()
        same = next((i for i, m in enumerate(mons) if now and m.get("id") and m.get("id") == now.get("id")), None)
        self.monitors = list(mons)
        self.mon_index = same if same is not None else pick_monitor(mons, self.want_monitor)
        return True

    def _wish(self):
        m = self._monitor() or {}
        return wish(self.quality, self.via, int(m.get("w", 1920)), self.jam.soft)

    def _set(self, phase, why=""):
        if (phase, why) != (self.phase, self.why):
            self.phase, self.why = phase, why
            self._refresh()

    def _refresh(self):
        if self.hwnd:
            _u.PostMessageW(self.hwnd, WM_POINTER, 1, 0)

    def _connect(self):
        pictures = False
        since, looked = time.monotonic(), False
        while not self.closed.is_set():
            if self._again.is_set():
                self._again.clear()
                since, looked = time.monotonic(), False
                self._set("lost" if self.had else "connecting")
            c = self._controller()
            route = tuple(getattr(c, "route", None) or ()) if c is not None else None
            if c is None and not self.link.config.is_host(self.device_id):
                self._ended = "lost"
                self._set("forgotten")
                self._again.wait(1)
                continue
            if not self.link.config.settings.get("link_enabled"):
                self._set("off")
                self._again.wait(0.5)
                continue
            if c is None or not c.connected or not route:
                if c is not None and not looked:
                    looked = True
                    self._look_now(c)
                long = time.monotonic() - since > SEARCH
                self._ended = "user"
                self._set(("asleep" if self.had else "missing") if long else ("lost" if self.had else "connecting"))
                self._pause(0.1)
                continue
            try:
                ch, welcome = self.screen_opener(self.link.config, self.device_id, *route, only=self.view_only)
            except Refused as e:
                self._ended = "user" if e.why == "stopped" else "refused"
                self._set("stopped" if e.why == "stopped" else "refused", e.why)
                self._pause(3600 if e.why == "stopped" else 3)
                continue
            except (OSError, WireError, ValueError, KeyError):
                self._set(("asleep" if self.had else "missing") if time.monotonic() - since > SEARCH else self.phase)
                self._pause(1)
                continue
            self._ended = "user"
            self._take_monitors()
            width, sharp = self._wish()
            s = ScreenStream(ch, welcome, self.mon_index, width, far=c.via == "internet", on_frame=self._frame,
                             decoder=self.decoder, pictures=pictures, sharp=sharp, only=self.view_only)
            s.route, self._started = route, time.monotonic()
            self.stream = s
            self._set("live")
            self._refresh()
            s.start()
            s.thread.join()
            pictures = pictures or s.no_decoder
            s.close()
            if self.closed.is_set():
                break
            since, looked = time.monotonic(), False
            if s.bye:
                self._ended = "user" if s.bye == "stopped" else "refused"
                self._set("stopped" if s.bye == "stopped" else "refused", s.bye)
                self._pause(3600 if s.bye == "stopped" else 3)
            elif not s.moved:
                self._set("lost" if self.had else "connecting")
                self._pause(0.2)

    @staticmethod
    def _look_now(c):
        """Link itself waits up to 15 s between tries; somebody is waiting now."""
        ev = getattr(c, "_wake_conn", None)
        if ev is not None:
            ev.set()

    def _pause(self, seconds):
        """Waits, but not past "Try again" or the window closing."""
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self.closed.is_set() and not self._again.wait(min(0.2, seconds)):
            pass

    # ---- pictures: from the stream's thread, over the converting thread, to the window
    def _frame(self):
        s = self.stream
        if s is None:
            return
        new = s.latest
        if new is not None and new is not self.frame:
            self.frame, self._arrived, self.had = new, time.perf_counter(), True
            self._work.set()
        else:
            self._ctl_changed()                # only the pointer moved, or there is trouble

    def _ctl_changed(self):
        if self.hwnd and not self._pointer_posted:
            self._pointer_posted = True
            _u.PostMessageW(self.hwnd, WM_POINTER, 0, 0)

    def _convert(self):
        self._conv = None
        while True:
            self._work.wait()
            self._work.clear()
            if self.closed.is_set():
                break
            frame, at, (_, _, w, h) = self.frame, self._arrived, self.video
            if frame is None or w <= 0 or h <= 0 or (frame is self._made and self._made_at == (w, h)):
                continue
            try:
                if self._back is None or (self._back.w, self._back.h) != (w, h):
                    if self._back is not None:
                        self._back.close()
                    self._back = vc.Dib(w, h)
                self._pixels(frame, self._back)
            except Exception:
                continue
            with self._swap:
                self._front, self._back = self._back, self._front
                self._made, self._made_at, self._front_at = frame, (w, h), at
            if self.hwnd and not self._posted:
                self._posted = True
                _u.PostMessageW(self.hwnd, WM_FRAME, 0, 0)
        if self._conv:
            self._conv.close()
        with self._swap:
            if self._back is not None:
                self._back.close()
            if self.hwnd is None and self._front is not None:      # swapped in after the window had closed its own
                self._front.close()
                self._front = None

    def _pixels(self, frame, dib):
        w, h = dib.w, dib.h
        if frame[0] == "nv12":
            _, data, stride, bh, vw, vh = frame
            if self._conv is None:
                try:
                    self._conv = Converter()
                except OSError:
                    self._conv = False
            if self._conv:
                try:
                    self._conv.convert(data, stride, bh, vw, vh, w, h, into=dib.bits)
                    return
                except OSError:
                    self._conv.close()
                    self._conv = False
            img = nv12_image(data, stride, bh, vw, vh, w, h)        # slower, but always there
        else:
            import io
            from PIL import Image
            img = Image.open(io.BytesIO(frame[1])).convert("RGB").resize((w, h), Image.Resampling.BILINEAR)
        raw = img.tobytes("raw", "BGRX")
        ctypes.memmove(dib.bits, raw, len(raw))

    # ---- the window thread
    def _run(self):
        try:
            _u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        except (AttributeError, OSError):
            pass
        icon = _icon() if _CLASS not in vc._classes else None
        for name in (_CLASS, _BAR_CLASS, _TOAST_CLASS):
            vc.register(name, _proc, 0, icon if name == _CLASS else None)
        self.theme = vc.Theme(vc.dark_wanted(self.link.config))
        self.hwnd = _u.CreateWindowExW(0x08000080 if QUIET else 0, _CLASS, f"{self.name} \u2014 SyncPad", 0x02CF0000,   # overlapped, clips its children
                                       -30000 if QUIET else -0x80000000, -30000 if QUIET else -0x80000000,
                                       1280, 800, None, None, None, None)
        if not self.hwnd:
            self.closed.set()
            self.opened.set()
            return
        _windows[self.hwnd] = self
        self.dpi = _u.GetDpiForWindow(self.hwnd) or 96
        self._build()
        k = self.dpi / 96
        area = self._screen()[1]                                   # not larger than the screen it is on
        w, h = min(round(1280 * k), area[2]), min(round(800 * k), area[3])
        _u.SetWindowPos(self.hwnd, None, area[0] + (area[2] - w) // 2, area[1] + (area[3] - h) // 2, w, h, 0x4 | 0x10 | (0x2 if QUIET else 0))
        sh = ctypes.WinDLL("shell32")
        sh.DragAcceptFiles.argtypes = (wintypes.HWND, wintypes.BOOL)
        sh.DragAcceptFiles(self.hwnd, True)
        self._layout()
        self._buttons()
        _u.ShowWindow(self.hwnd, 4 if QUIET else 1)
        if not QUIET:
            _u.SetForegroundWindow(self.hwnd)
        _u.SetTimer(self.hwnd, TICK, 100, None)
        from . import linkinput
        linkinput.taps.append(self._tap)
        views = getattr(self.link, "views", {})
        views[self.device_id] = self
        self.opened.set()
        self._event("open")
        threading.Thread(target=self._connect, daemon=True, name="syncpad-remotewin-conn").start()
        threading.Thread(target=self._convert, daemon=True, name="syncpad-remotewin-pixels").start()
        msg = wintypes.MSG()
        while _u.GetMessageW(byref(msg), None, 0, 0) > 0:
            if not self._bar_key(msg):
                _u.TranslateMessage(byref(msg))
                _u.DispatchMessageW(byref(msg))
        linkinput.taps.remove(self._tap)
        if views.get(self.device_id) is self:
            del views[self.device_id]
        self.closed.set()
        self._work.set()
        self._again.set()
        if _open.get((id(self.link), self.device_id)) is self:
            _open.pop((id(self.link), self.device_id))
        self._event("closed", why=self._ended)

    def _build(self):
        """The toolbar, its buttons, the card's button and the toast."""
        B = vc.Button
        self.fonts = vc.Fonts(self.dpi)
        self.bar = _u.CreateWindowExW(0x10000, _BAR_CLASS, "Tools", 0x40000000 | 0x10000000 | 0x02000000, 0, 0, 10, 10, self.hwnd, None, None, None)
        _windows[self.bar] = self
        self.b_mon = B(self.bar, "Choose display", "Display 1", "\uE7F4", menu=True)
        self.b_view = B(self.bar, "View only", "View only", "\uE7B3")
        self.b_quality = B(self.bar, "Picture quality", "Automatic", "\uE790", menu=True)
        self.b_fit = B(self.bar, "Fit to window", "Fit", "\uE9A6")
        self.b_keys = B(self.bar, "Send keys", "Keys", "\uE765", menu=True)
        self.b_full = B(self.bar, "Full screen (F11)", "Full screen", "\uE740")
        self.b_close = B(self.bar, "Close", "", "\uE711")
        self.buttons = [self.b_mon, self.b_view, self.b_quality, self.b_fit, self.b_keys, self.b_full, self.b_close]
        self.b_again = B(self.hwnd, "Try again", "Try again", kind="main")
        self.b_again.show(False)
        self.actions = {self.b_mon: self._menu_mon, self.b_view: self.toggle_view, self.b_quality: self._menu_quality,
                        self.b_fit: self.toggle_fit, self.b_keys: self._menu_keys, self.b_full: self.toggle_full,
                        self.b_close: lambda: _u.PostMessageW(self.hwnd, WM_CLOSE, 0, 0), self.b_again: self.again}
        self.toast = _u.CreateWindowExW(0x20, _TOAST_CLASS, "", 0x40000000, 0, 0, 10, 10, self.hwnd, None, None, None)
        _windows[self.toast] = self
        self.toast_words, self.toast_until = "", 0.0
        self.tips = vc.Tips(self.bar, self.theme.dark)
        self._menu = None
        vc.frame_colours(self.hwnd, self.theme)

    def _screen(self):
        """(whole, without the taskbar) of the screen the window is on, as x, y, w, h."""
        if QUIET:
            return ((-30000, -30000, 1920, 1080),) * 2
        info = (wintypes.DWORD * 10)()
        info[0] = 40
        _u.GetMonitorInfoW(_u.MonitorFromWindow(self.hwnd, 2), byref(info))
        v = [ctypes.c_int32(x).value for x in info]
        return tuple((a[0], a[1], a[2] - a[0], a[3] - a[1]) for a in (v[1:5], v[5:9]))

    # ---- places
    @property
    def k(self):
        return self.dpi / 96

    def _bar_h(self):
        return round(BAR * self.k)

    def _area(self):
        """Where the picture may be: under the toolbar, or everything in full screen."""
        w, h = self.client
        top = 0 if self.full else self._bar_h()
        return 0, top, w, max(h - top, 1)

    def _picture_size(self):
        m = self._monitor()
        if self.actual and m:
            return int(m["w"]), int(m["h"])
        if self.frame:
            return self.frame[-2], self.frame[-1]
        return (int(m["w"]), int(m["h"])) if m else (16, 9)

    def _layout(self):
        r = wintypes.RECT()
        _u.GetClientRect(self.hwnd, byref(r))
        self.client = (r.right, r.bottom)
        if r.right <= 0 or r.bottom <= 0:
            return
        self._bar_layout()
        size = self._picture_size()
        self.pan = clamp_pan(*size, self._area(), self.pan)
        self._shown_size = (self.frame[-2], self.frame[-1]) if self.frame else None
        self.video = place(*size, self._area(), self.actual, self.pan)
        self._card()
        self._work.set()
        self._invalidate()

    def _invalidate(self):
        _u.InvalidateRect(self.hwnd, None, False)

    def _bar_layout(self):
        """Labels if there is room, else icons alone; the hint and the numbers get what is left."""
        k, f, h = self.k, self.fonts, self._bar_h()
        shown = [b for b in self.buttons if (b is not self.b_mon or len(self.monitors) > 1) and (b is not self.b_close or self.full)]
        for b in self.buttons:
            b.show(b in shown)
            b.back = self.theme.deep
        gap, pad = round(6 * k), round(10 * k)
        self._name_w = min(f.width(f.title, self.name) + 2, round(200 * k))
        left = round(33 * k) + self._name_w
        stats = f.width(f.body, "Internet \u00b7 60 fps \u00b7 100 ms") + round(16 * k)

        def need():
            return sum(b.width(f, k) + gap for b in shown) + pad
        for b in shown:
            b.wide = True
        if self.full or left + stats + need() > self.client[0]:
            for b in shown:
                b.wide = b is self.b_full and self.full
        w = min(left + stats + need() + round(20 * k), self.client[0]) if self.full else self.client[0]
        x = w - pad
        bh = round(30 * k)
        for b in reversed(shown):
            bw = b.width(f, k)
            x -= bw
            b.place(x, (h - bh) // 2, bw, bh)
            b.redraw()
            x -= gap
        self._stats_box = (max(x - stats + round(8 * k), left), stats - round(8 * k)) if x - left > stats * 0.8 else (x, 0)
        self._hint_box = (left + round(12 * k), max(self._stats_box[0] - left - round(24 * k), 0))
        for b in shown:
            self.tips.set(b.hwnd, b.name)
        self.bar_rect = ((self.client[0] - w) // 2, round(self._bar_y) if self.full else 0, w, h)
        _u.SetWindowPos(self.bar, 0, *self.bar_rect, 0x10 | (0x80 if self.full and self._bar_y <= -h else 0x40))
        _u.InvalidateRect(self.bar, None, False)

    # ---- the card in the middle, when there is no live picture
    def _card_now(self):
        """What explain() is asked for now, or None while the picture is live."""
        if self.phase != "live":
            return self.phase
        s = self.stream
        t = s.trouble if s else ""
        if t in ("locked", "secure"):
            self._trouble_since = self._trouble_since or time.monotonic()
            if time.monotonic() - self._trouble_since > 0.7:            # a moment of it is only a mode switch
                return t
        else:
            self._trouble_since = 0.0
        if s and s.latest or self.had and time.monotonic() - self._started < 1.5:
            return None                                  # also while it moves to a better way: the last picture stays
        return "starting"

    def _card(self):
        now = self._card_now()
        say = explain(now, self.name, self.why, self.via == "internet") if now else None
        same = say == self._said
        self._said = say
        self._busy = now in ("connecting", "starting", "lost", "missing", "asleep")
        k, f = self.k, self.fonts
        if say:
            ax, ay, aw, ah = self._area()
            w = min(round(440 * k), aw - round(24 * k))
            inner = w - round(48 * k)
            title_h, text_h = f.lines(f.head, say[0], inner), f.lines(f.body, say[1], inner)
            bw, bh = self.b_again.width(f, k) + round(8 * k), round(34 * k)
            h = round(24 * k) + round(34 * k) + title_h + round(8 * k) + text_h + (round(18 * k) + bh if say[2] else 0) + round(24 * k)
            self.card = (ax + (aw - w) // 2, ay + (ah - h) // 2, w, h, title_h, text_h)
            self.b_again.back = self.theme.card
            self.b_again.place(self.card[0] + round(24 * k), self.card[1] + h - round(24 * k) - bh, bw, bh)
        self.b_again.show(bool(say and say[2]))
        if say and self._busy:
            _u.SetTimer(self.hwnd, ANIM, 15, None)
        if not same:
            _u.SetWindowTextW(self.hwnd, f"{say[0]} \u2014 SyncPad" if say else f"{self.name} \u2014 SyncPad")
            self._invalidate()
            self._bar_words()

    # ---- drawing
    def _pointer(self):
        """(x, y, shape) of B's pointer in the picture, or None. While we control it is our own pointer, unless
        a program or person over there put it somewhere else."""
        s = self.stream
        if s is None or self._said or s.pointer == (65535, 65535):
            return None
        _, _, w, h = self.video
        x, y = s.pointer[0] * (w - 1) / 65535, s.pointer[1] * (h - 1) / 65535
        if self.control.active:
            c, m = self.control, self._monitor()
            if c.sent is None or time.monotonic() - c.sent_at < 0.5 or not m:
                return None
            tx, ty = m["x"] + s.pointer[0] * (m["w"] - 1) / 65535, m["y"] + s.pointer[1] * (m["h"] - 1) / 65535
            if abs(tx - c.sent[0]) + abs(ty - c.sent[1]) < 12:
                return None
        return round(x), round(y), s.shape if s.shape > 1 else 32512

    def _draw_pointer(self, dc, x, y, shape):
        hot = _hot.get(shape)
        cur = _u.LoadCursorW(None, shape)
        if hot is None:
            info = ICONINFO()
            _u.GetIconInfo(cur, byref(info))
            for b in (info.mask, info.colour):
                if b:
                    _g.DeleteObject(b)
            hot = _hot[shape] = (info.x, info.y)
        _u.DrawIconEx(dc, x - hot[0], y - hot[1], cur, 0, 0, 0, None, 0x3)

    def _blit(self, dc):
        """The newest pixels, with B's pointer when it is to be seen, onto the window."""
        x, y, w, h = self.video
        ax, ay, aw, ah = self._area()
        cx, cy = max(x, ax), max(y, ay)
        cw, ch = min(x + w, ax + aw) - cx, min(y + h, ay + ah) - cy
        with self._swap:
            d = self._front
            if d is None or cw <= 0 or ch <= 0:
                return False
            p = self._pointer()
            under = None
            if p and (d.w, d.h) == (w, h):
                n = round(64 * self.k)
                ux, uy = p[0] - n, p[1] - n
                under = vc.Dib(2 * n, 2 * n)
                _g.BitBlt(under.dc, 0, 0, 2 * n, 2 * n, d.dc, ux, uy, vc.COPY)
                self._draw_pointer(d.dc, *p)
            if (d.w, d.h) == (w, h):
                _g.BitBlt(dc, cx, cy, cw, ch, d.dc, cx - x, cy - y, vc.COPY)
            else:                                     # another size is being made: stretched until then
                _g.SetStretchBltMode(dc, 3)
                _g.StretchBlt(dc, x, y, w, h, d.dc, 0, 0, d.w, d.h, vc.COPY)
            if under is not None:
                _g.BitBlt(d.dc, ux, uy, under.w, under.h, under.dc, 0, 0, vc.COPY)
                under.close()
        self._pointer_drawn = p
        return True

    def _paint(self, dc):
        """Everything but the toolbar."""
        t, (w, h) = self.theme, self.client
        ax, ay, aw, ah = self._area()
        if self._said:                                # composed in memory: it has soft edges on top of the picture
            m = vc.Dib(w, h)
            vc.fill(m.dc, 0, 0, w, h, t.around if self._front else t.bg)
            if self._blit(m.dc):
                with vc.Shapes(m.dc) as s:
                    s.shade(ax, ay, aw, ah, 0x0A0A08, 150)
            self._draw_card(m.dc)
            m.to(dc)
            m.close()
            return
        x, y, vw, vh = self.video
        if self._front is None:
            vc.fill(dc, ax, ay, aw, ah, t.bg)
            return
        for r in ((ax, ay, aw, y - ay), (ax, y + vh, aw, ay + ah - y - vh), (ax, max(y, ay), x - ax, vh), (x + vw, max(y, ay), ax + aw - x - vw, vh)):
            vc.fill(dc, *r, t.around)
        self._blit(dc)

    def _draw_card(self, dc):
        t, f, k = self.theme, self.fonts, self.k
        x, y, w, h, th, bh = self.card
        with vc.Shapes(dc) as s:
            s.round(x, y, w, h, 20 * k, t.card)
            s.ring(x, y, w, h, 20 * k, t.line, max(1, round(k)))
        self._draw_spinner(dc, x + round(24 * k), y + round(24 * k))
        ty = y + round(58 * k)
        vc.text(dc, f.head, self._said[0], x + round(24 * k), ty, w - round(48 * k), th, t.ink, wrap=True)
        vc.text(dc, f.body, self._said[1], x + round(24 * k), ty + th + round(8 * k), w - round(48 * k), bh, t.dim, wrap=True)

    def _draw_spinner(self, dc, x, y):
        t, k = self.theme, self.k
        m = vc.Dib(round(24 * k), round(24 * k))
        vc.fill(m.dc, 0, 0, m.w, m.h, t.card)
        lit = t.acc if t.dark else t.ink
        with vc.Shapes(m.dc) as s:
            if self._busy and vc.animations():
                s.ring(2 * k, 2 * k, 20 * k, 20 * k, 10 * k, t.line, 3 * k)
                s.arc(3.5 * k, 3.5 * k, 17 * k, time.monotonic() * 400 % 360, 100, lit, 3 * k)
            else:
                s.round(5 * k, 5 * k, 14 * k, 14 * k, 7 * k, t.warn if not self._busy else lit)
        m.to(dc, x, y)
        m.close()

    def _draw_bar(self, dc, w, h):
        t, f, k = self.theme, self.fonts, self.k
        m = vc.Dib(w, h)
        vc.fill(m.dc, 0, 0, w, h, t.deep)
        line = max(1, round(k))
        vc.fill(m.dc, 0, h - line, w, line, t.barline)
        live = not self._said
        with vc.Shapes(m.dc) as s:
            s.round(14 * k, h / 2 - 4 * k, 8 * k, 8 * k, 4 * k, t.acc if live else t.warn if not self._busy else t.bardim)
        vc.text(m.dc, f.title, self.name, round(32 * k), 0, self._name_w + 2, h - line, t.barink)
        words = self._hint_words()
        if not self.full and f.width(f.body, words) <= self._hint_box[1]:         # whole or not at all
            vc.text(m.dc, f.body, words, self._hint_box[0], 0, self._hint_box[1], h - line, t.bardim)
        if self._stats_box[1] and self._stats:
            vc.text(m.dc, f.body, self._stats, self._stats_box[0], 0, self._stats_box[1], h - line, t.bardim, vc.RIGHT)
        m.to(dc)
        m.close()

    def _hint_words(self):
        words, until = self._hint
        if time.monotonic() < until:
            return words
        if self._said:
            return ""
        if self.view_only:
            return "View only. Turn it off to control"
        return "You control it. Scroll Lock gives your keyboard back" if self.control.active else "Click the picture to control"

    def hint(self, words, seconds=6.0):
        """Something to know now: beside the name, or over the picture in full screen or a narrow window."""
        self._hint = (words, time.monotonic() + seconds)
        if self.full or self._hint_box[1] < self.fonts.width(self.fonts.body, words):
            self._toast(words, seconds)
        self._bar_words()

    def _bar_words(self):
        _u.InvalidateRect(self.bar, None, False)

    def _toast(self, words, seconds=3.5):
        k, f = self.k, self.fonts
        self.toast_words, self.toast_until = words, time.monotonic() + seconds
        w, h = min(f.width(f.strong, words) + round(40 * k), self.client[0]), round(38 * k)
        _u.SetWindowTextW(self.toast, words)
        _u.SetWindowPos(self.toast, 0, (self.client[0] - w) // 2, self.client[1] - h - round(28 * k), w, h, 0x10 | 0x40)
        _u.SetWindowRgn(self.toast, _g.CreateRoundRectRgn(0, 0, w + 1, h + 1, h, h), True)
        _u.InvalidateRect(self.toast, None, False)

    # ---- what the buttons do
    def toggle_view(self, on=None):
        self.view_only = not self.view_only if on is None else bool(on)
        self.control.view_only = self.view_only
        if self.view_only:
            self._resume = False
            self.control.release()
        if self.stream:
            self.stream.view(only=self.view_only)       # B holds us to it
        self._buttons()

    def toggle_fit(self):
        self.actual = not self.actual
        m = self._monitor()
        if self.actual and m:                           # what was in the middle stays there
            self.pan = ((int(m["w"]) - self._area()[2]) // 2, (int(m["h"]) - self._area()[3]) // 2)
        self._save()
        self._buttons()
        self._layout()

    def set_quality(self, q):
        self.quality = q
        self._save()
        self._ask()
        self._buttons()

    def _ask(self):
        """Tells B what picture is wanted now, if that is something else than before."""
        s = self.stream
        if s and (s.width, s.sharp) != self._wish():
            w, sharp = self._wish()
            s.view(width=w, sharp=sharp)

    def set_monitor(self, i):
        self.mon_index = self.want_monitor = i
        self.pan = (0, 0)
        if self.stream:
            self.stream.width = self._wish()[0]
            self.stream.view(monitor=i)
        self.control.sent = None
        self._buttons()
        self._layout()

    def again(self):
        self._again.set()
        if not QUIET:
            _u.SetFocus(self.hwnd)

    def press(self, n):
        """Item n of COMBOS, or "lock"."""
        if n == "lock":
            if self.stream:
                self.stream.say(t="lock")
        elif not self.control.press(COMBOS[n][2]):
            self.hint(self._why_no_control())

    def toggle_full(self):
        self.full = not self.full
        if self.full:
            self._was = WINDOWPLACEMENT(ctypes.sizeof(WINDOWPLACEMENT))
            _u.GetWindowPlacement(self.hwnd, byref(self._was))
            self._style = _u.GetWindowLongPtrW(self.hwnd, -16)
            self._bar_y, self._bar_want = -float(self._bar_h()), False
            x, y, w, h = self._screen()[0]
            _u.SetWindowLongPtrW(self.hwnd, -16, self._style & ~0x00CF0000 & ~0x01000000)     # no frame, not maximised
            _u.SetWindowPos(self.hwnd, 0, x, y, w, h, 0x20 | (0x10 if QUIET else 0))
        else:
            self._bar_y = 0.0
            _u.SetWindowLongPtrW(self.hwnd, -16, self._style)
            _u.SetWindowPlacement(self.hwnd, byref(self._was))
            _u.SetWindowPos(self.hwnd, 0, 0, 0, 0, 0, 0x1 | 0x2 | 0x20 | (0x10 if QUIET else 0))
        self._buttons()
        self._layout()
        self.control.recapture()                       # Alt+Tab and the Windows key go there now, or stay here again
        if self.full:
            self._toast("Full screen. F11, or the pointer at the middle of the top edge, brings you back")
        else:
            self.toast_until = 0.0

    def _buttons(self):
        """Labels, names for screen readers and which are lit."""
        many = len(self.monitors) > 1
        n = self.mon_index + 1
        self.b_mon.label = f"Display {n}"
        self.b_mon.say(f"Display {n} of {len(self.monitors)}. Choose another" if many else "Display")
        self.b_view.on = self.view_only
        self.b_view.say("View only is on. Turn it off to control" if self.view_only else "View only")
        q = {"auto": "Automatic", "sharp": "Sharp", "fast": "Fast"}[self.quality]
        self.b_quality.label = q
        self.b_quality.say(f"Picture quality: {q}")
        self.b_fit.label, self.b_fit.icon = ("100%", "\uE71E") if self.actual else ("Fit", "\uE9A6")
        self.b_fit.say("Actual size. Click to fit the window" if self.actual else "Fitted to the window. Click for actual size")
        self.b_keys.enable(not self.view_only)
        self.b_full.label, self.b_full.icon = ("Exit full screen", "\uE73F") if self.full else ("Full screen", "\uE740")
        self.b_full.say("Exit full screen (F11)" if self.full else "Full screen (F11)")
        self._bar_layout()

    def _popup(self, button, items):
        """Shows a menu under a button; the chosen id, or 0."""
        self._menu = vc.Menu(items, self.theme, self.fonts, self.k)
        p = wintypes.POINT(button.rect[0] + button.rect[2], button.rect[1] + button.rect[3] + round(6 * self.k))
        _u.ClientToScreen(self.bar, byref(p))
        try:
            return self._menu.pick(self.hwnd, p.x, p.y)
        finally:
            self._menu = None

    def mon_items(self):
        return [(i + 1, f"Display {i + 1}", f"{m['w']} \u00d7 {m['h']}" + (", main" if m.get("primary") else ""), i == self.mon_index, True)
                for i, m in enumerate(self.monitors)]

    def quality_items(self):
        return [("auto", "Automatic", "Sharp nearby, smooth from afar", self.quality == "auto", True),
                ("sharp", "Sharp", "Every pixel, for reading", self.quality == "sharp", True),
                ("fast", "Fast", "Smaller picture, quicker", self.quality == "fast", True)]

    def key_items(self):
        can_lock = bool(self.stream and self.stream.welcome.get("lock"))
        return [(i + 1, words, note, False, True) for i, (words, note, _) in enumerate(COMBOS)] + [
            None, ("lock", f"Lock {self.name}", "Win + L", False, can_lock)]

    def _menu_mon(self):
        got = self._popup(self.b_mon, self.mon_items())
        if got:
            self.set_monitor(got - 1)

    def _menu_quality(self):
        got = self._popup(self.b_quality, self.quality_items())
        if got:
            self.set_quality(got)

    def _menu_keys(self):
        got = self._popup(self.b_keys, self.key_items())
        if got:
            self.press(got if got == "lock" else got - 1)

    # ---- files dropped on the picture
    def send_files(self, paths, at=None) -> int:
        """To the other laptop's Desktop, or the folder window they were dropped on, by Link's own way of
        dragging files across. Returns how many go."""
        paths = [p for p in paths if os.path.isfile(p)][:200]
        clip = getattr(self.link, "clip", None)
        if not paths:
            self.hint("Only files can be sent, not folders")
            return 0
        if clip is None or not self.link.config.settings.get("link_files", True):
            self.hint("Sending files is off in SyncPad, under Laptops")
            return 0
        if at and not self.view_only:
            self.control.take(*at)                      # so they land where the pointer is
            self.control.to(*at)
        oid, offer = clip.register_files(paths)
        for m in ({"id": oid, "files": offer["files"], "size": offer["size"], "count": len(offer["files"])}, {"id": oid, "drop": True}):
            self.link.send_to(self.device_id, bytes([wire.L_DRAG]) + json.dumps(m).encode(), bulk=False)
        self.hint(f"Sending {os.path.basename(paths[0]) if len(paths) == 1 else f'{len(paths)} files'} to {self.name}")
        return len(paths)

    def _dropped(self, wp):
        sh = ctypes.WinDLL("shell32")
        sh.DragQueryFileW.argtypes = (ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT)
        sh.DragQueryPoint.argtypes = (ctypes.c_void_p, POINTER(wintypes.POINT))
        sh.DragFinish.argtypes = (ctypes.c_void_p,)
        p, paths = wintypes.POINT(), []
        for i in range(min(sh.DragQueryFileW(wp, 0xFFFFFFFF, None, 0), 1000)):
            n = sh.DragQueryFileW(wp, i, None, 0)
            buf = ctypes.create_unicode_buffer(n + 1)
            sh.DragQueryFileW(wp, i, buf, n + 1)
            paths.append(buf.value)
        sh.DragQueryPoint(wp, byref(p))
        sh.DragFinish(wp)
        if not QUIET:
            _u.SetForegroundWindow(self.hwnd)
        self.send_files(paths, (p.x, p.y) if self.control._inside(p.x, p.y) else None)

    # ---- messages
    def _focused(self):
        return QUIET or _u.GetFocus() == self.hwnd and _u.GetForegroundWindow() == self.hwnd

    def _why_no_control(self):
        c = self._controller()
        if self.view_only:
            return "View only is on"
        if time.monotonic() < self.link.paused_until:
            return "Link is paused for a moment after Ctrl + Alt + Esc"
        ctl = self.link.target.controlled_by()
        if ctl and ctl[0] == self.device_id:
            return f"{self.name} controls this laptop right now"
        f = c.flags if c is not None else 0
        if f & (wire.ST_LOCKED | wire.ST_SECURE):
            return f"{self.name} is locked"
        if f & wire.ST_BLOCKED:
            return f"Somebody at {self.name} stopped control for 30 seconds"
        if f & wire.ST_DENIED:
            return f"Turn on \u201cCan control this laptop\u201d on {self.name}"
        return f"{self.name} does not take control now"

    def _tap(self, ev) -> bool:
        """Input thread: F11 is ours also while every key goes to B; Scroll Lock starts control as it ends it."""
        from . import linkinput as li
        if self.closed.is_set() or not self.hwnd:
            return False
        if ev.kind == li.KEY:
            if ev.c == VK_F11 and not ev.b and self._f11:      # its key-up comes when full screen is over already
                self._f11 = False
                return True
            if ev.c != VK_F11 or not (self.full and self.control.active):
                return False
            if ev.b and not self._f11:
                _u.PostMessageW(self.hwnd, WM_DO, 1, 0)
            self._f11 = bool(ev.b)
            return True
        if ev.a == li.HK_TOGGLE and not self.control.active and not self.view_only and not self._said \
                and self.link.current is None and _u.GetForegroundWindow() == self.hwnd:
            _u.PostMessageW(self.hwnd, WM_DO, 2, 0)
            return True
        return False

    _f11 = False
    _todo = None

    def _bar_key(self, msg) -> bool:
        """Keys while a toolbar button has the keyboard: Tab and arrows move, Enter presses, Esc goes back."""
        if msg.message not in (WM_KEYDOWN, WM_SYSKEYDOWN) or msg.hWnd == self.hwnd:
            return False
        b = next((b for b in (*self.buttons, self.b_again) if b.hwnd == msg.hWnd), None)
        if b is None:
            return False
        vk = msg.wParam
        if vk == VK_F11:
            self.toggle_full()
        elif vk == VK_ESCAPE:
            self._kbd = False
            _u.SetFocus(self.hwnd)
        elif vk == VK_RETURN:
            _u.SendMessageW(self.hwnd, WM_COMMAND, b.id, b.hwnd)
        elif vk == VK_TAB or vk in (0x25, 0x27):
            back = vk == 0x25 or vk == VK_TAB and _u.GetKeyState(0x10) & 0x8000
            self._step(b, -1 if back else 1)
        else:
            return False
        return True

    def _step(self, now, d):
        """The keyboard goes to the next button, round through the picture."""
        order = [None] + [b for b in (*self.buttons, self.b_again) if b.shown and b.enabled]
        b = order[(order.index(now) + d) % len(order)] if now in order else None
        self._kbd = b is not None
        if self.full and b is not None and b is not self.b_again:
            self._reveal(True)
        for x in order[1:]:
            x.ring = self._kbd
        _u.SetFocus(b.hwnd if b else self.hwnd)

    def _press(self, id_):
        b = next((b for b in (*self.buttons, self.b_again) if b.id == id_), None)
        if b is None:
            return
        resume = self._resume
        self.actions[b]()
        if not self._kbd and not self.closed.is_set() and not QUIET:       # back to the picture, and to control if we had it
            _u.SetFocus(self.hwnd)
        self._resume = (resume or self._resume) and not self.view_only

    def _bar_msg(self, hwnd, msg, wp, lp):
        if msg == WM_PAINT:
            ps = vc.PAINTSTRUCT()
            dc = _u.BeginPaint(hwnd, byref(ps))
            self._draw_bar(dc, self.bar_rect[2], self.bar_rect[3])
            _u.EndPaint(hwnd, byref(ps))
            return 0
        if msg == WM_ERASEBKGND:
            return 1
        if msg == WM_DRAWITEM:
            return self._draw_item(lp)
        if msg == WM_COMMAND:
            self._press(wp & 0xFFFF)
            return 0
        if msg == WM_SETCURSOR:
            self._heat(wp)
        return None

    def _heat(self, hwnd):
        for b in (*self.buttons, self.b_again):
            hot = b.hwnd == hwnd and b.enabled
            if hot != b.hot:
                b.hot = hot
                b.redraw()

    def _draw_item(self, lp):
        d = vc.DRAWITEM.from_address(lp)
        if d.type == vc.ODT_MENU:
            if self._menu:
                self._menu.draw(d)
            return 1
        b = next((b for b in (*self.buttons, self.b_again) if b.hwnd == d.hwnd), None)
        if b:
            b.paint(d, self.theme, self.fonts, self.k)
        return 1

    def _toast_msg(self, hwnd, msg, wp, lp):
        if msg == WM_NCHITTEST:
            return -1                                 # clicks go to the picture
        if msg == WM_PAINT:
            ps, r = vc.PAINTSTRUCT(), wintypes.RECT()
            dc = _u.BeginPaint(hwnd, byref(ps))
            _u.GetClientRect(hwnd, byref(r))
            vc.fill(dc, 0, 0, r.right, r.bottom, self.theme.deep)
            vc.text(dc, self.fonts.strong, self.toast_words, 0, 0, r.right, r.bottom, self.theme.barink, vc.CENTER)
            _u.EndPaint(hwnd, byref(ps))
            return 0
        return None

    def _msg(self, hwnd, msg, wp, lp):
        ctl = self.control
        if msg == WM_MOUSEMOVE:
            x, y = _short(lp), _short(lp >> 16)
            ctl.to(x, y)
            self._hover(x, y)
            return 0
        if msg == WM_FRAME:
            self._posted = False
            if (self.frame[-2], self.frame[-1]) != self._shown_size:
                self._layout()
            if self._said and not self._card_now():
                self._card()
            if not self._greeted and not self._said:
                self._greeted = True
                if not self.view_only:
                    self.hint("Click the picture to control", 4.0)
            if not self._said:
                dc = _u.GetDC(hwnd)
                self._blit(dc)
                _u.ReleaseDC(hwnd, dc)
                self.present_ms.append((time.perf_counter() - self._front_at) * 1000)
            return 0
        if msg == WM_POINTER:
            self._pointer_posted = False
            if wp:                                     # another phase, perhaps other monitors
                self._buttons()
            if wp or self._card_now():
                self._card()
            s = self.stream
            if not self._said:
                if self._pointer() != getattr(self, "_pointer_drawn", None):
                    dc = _u.GetDC(hwnd)
                    self._blit(dc)
                    _u.ReleaseDC(hwnd, dc)
                if s and s.shape != self._cursor and ctl.active and self._over():
                    self._wear()
            self._active_changed()
            return 0
        if msg == WM_ERASEBKGND:
            return 1
        if msg == WM_PAINT:
            ps = vc.PAINTSTRUCT()
            dc = _u.BeginPaint(hwnd, byref(ps))
            self._paint(dc)
            _u.EndPaint(hwnd, byref(ps))
            return 0
        if msg == WM_SETCURSOR:
            if wp == hwnd and (lp & 0xFFFF) == 1:
                self._heat(None)
                if ctl.active and self._over():
                    self._wear()
                else:
                    self._cursor = 0
                    _u.SetCursor(_u.LoadCursorW(None, 32512))
                return 1
            self._heat(wp)
            return None
        if msg == WM_TIMER:
            self._tick() if wp == TICK else self._animate()
            return 0
        if msg in BUTTON_MSGS:
            b, down = BUTTON_MSGS[msg]
            b += (wp >> 16) == 2 if b == 3 else 0
            self._button(b, down, _short(lp), _short(lp >> 16))
            return 1 if b >= 3 else 0
        if msg == WM_CAPTURECHANGED:
            ctl.let_go()
            self._drag = None
            return 0
        if msg in (WM_MOUSEWHEEL, WM_MOUSEHWHEEL):
            v = _short(wp >> 16)
            if ctl.active:
                ctl.wheel(*((v, 0) if msg == WM_MOUSEWHEEL else (0, v)))
            else:
                n = v * round(100 * self.k) // 120
                self._pan(*((n if wp & 4 else 0, 0 if wp & 4 else -n) if msg == WM_MOUSEWHEEL else (n, 0)))
            return 0
        if msg in (WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP):
            return self._key(msg, wp, lp)
        if msg == WM_SYSCHAR or msg == WM_SYSCOMMAND and (wp & 0xFFF0) == 0xF100 and ctl.active:
            return 0                                   # no beep, no window menu: Alt was meant for B
        if msg == WM_KILLFOCUS:
            self._resume = ctl.active or self._resume and wp in {b.hwnd for b in self.buttons}
            ctl.release()
            return 0
        if msg == WM_SETFOCUS:
            self._resume_now()
            return 0
        if msg == WM_SIZE:
            if self.stream and (wp == 1) != getattr(self, "_small", False):
                self._small = wp == 1
                self.stream.rest(self._small)
            if wp == 1:
                self._resume = self._resume or ctl.active
                ctl.release()
            else:
                self._layout()
            return 0
        if msg == WM_COMMAND:
            self._press(wp & 0xFFFF)
            return 0
        if msg == WM_DRAWITEM:
            return self._draw_item(lp)
        if msg == WM_MEASUREITEM and self._menu:
            self._menu.measure(vc.MEASUREITEM.from_address(lp))
            return 1
        if msg == WM_DROPFILES:
            self._dropped(wp)
            return 0
        if msg == WM_DO:
            todo, self._todo = self._todo, None
            if wp == 1:
                self.toggle_full()
            elif wp == 2:
                ctl.take() or self.hint(self._why_no_control())
            elif todo:
                getattr(self, todo[0])(*(() if todo[1] is None else (todo[1],)))
            return 0
        if msg == WM_RAISE:
            if not QUIET:
                if _u.IsIconic(hwnd):
                    _u.ShowWindow(hwnd, 9)
                _u.SetForegroundWindow(hwnd)
            return 0
        if msg == WM_DPICHANGED:
            self.dpi = wp & 0xFFFF
            r = wintypes.RECT.from_address(lp)
            self.fonts.close()
            self.fonts = vc.Fonts(self.dpi)
            if not self.full:
                _u.SetWindowPos(hwnd, None, r.left, r.top, r.right - r.left, r.bottom - r.top, 0x4 | 0x10)
            self._layout()
            return 0
        if msg == WM_SETTINGCHANGE:
            dark = vc.dark_wanted(self.link.config)
            if dark != self.theme.dark:
                self.theme = vc.Theme(dark)
                vc.frame_colours(hwnd, self.theme)
                self.tips.theme(dark)
                self._layout()
            return None
        if msg == WM_GETMINMAXINFO:
            mm = (ctypes.c_long * 10).from_address(lp)
            mm[6], mm[7] = round(480 * self.k), round(320 * self.k)
            return 0
        if msg == WM_CLOSE:
            ctl.release()
            self.closed.set()
            if self.stream:
                self.stream.close()
            _u.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            for h in (hwnd, self.bar, self.toast):
                _windows.pop(h, None)
            self.hwnd = None
            with self._swap:
                if self._front:
                    self._front.close()
                self._front = None
            self.fonts.close()
            _u.PostQuitMessage(0)
            return 0
        return None

    # ---- the mouse
    _cursor = 0

    def _at(self):
        p = wintypes.POINT()
        _u.GetCursorPos(byref(p))
        _u.ScreenToClient(self.hwnd, byref(p))
        return p.x, p.y

    def _over(self):
        return self.control._inside(*self._at())

    def _wear(self):
        """Our pointer takes the shape B's has: text, hand, resize."""
        s = self.stream
        self._cursor = s.shape if s else 0
        _u.SetCursor(_u.LoadCursorW(None, self._cursor if self._cursor > 1 else 32512))

    def _button(self, b, down, x, y):
        ctl = self.control
        if down:
            if not QUIET and _u.GetFocus() != self.hwnd:
                self._kbd = False
                _u.SetFocus(self.hwnd)
            if self._said:
                return
            if self.view_only:
                if self.actual and b in (0, 2):
                    self._drag = (x, y)
                    None if QUIET else _u.SetCapture(self.hwnd)
                elif b == 0:
                    self.hint("View only is on. Turn it off to control")
                return
            if ctl.click(x, y, b):
                None if QUIET else _u.SetCapture(self.hwnd)      # a drag may leave the window
            elif ctl._inside(x, y):
                self.hint(self._why_no_control())
        else:
            ctl.button_up(b)
            self._drag = None
            if not ctl.held and not QUIET:
                _u.ReleaseCapture()

    def _hover(self, x, y):
        if self._drag:
            dx, dy = self._drag[0] - x, self._drag[1] - y
            self._drag = (x, y)
            self._pan(dx, dy)
        if self.full:
            bx, _, bw, bh = self.bar_rect
            if y <= 0 and bx <= x < bx + bw and not self.control.held:
                self._bar_top_since = self._bar_top_since or time.monotonic()
            elif not self._bar_want:
                self._bar_top_since = 0.0
        if self.actual and self.control.active:
            if any(edge_push(x, y, self._area(), round(28 * self.k), 10)):
                _u.SetTimer(self.hwnd, ANIM, 15, None)

    def _pan(self, dx, dy) -> bool:
        if not self.actual or not (dx or dy):
            return False
        size = self._picture_size()
        new = clamp_pan(*size, self._area(), (self.pan[0] + dx, self.pan[1] + dy))
        if new == self.pan:
            return False
        self.pan = new
        self.video = place(*size, self._area(), True, new)
        dc = _u.GetDC(self.hwnd)
        self._blit(dc)
        _u.ReleaseDC(self.hwnd, dc)
        return True

    # ---- the keyboard
    def _key(self, msg, vk, lp):
        down = msg in (WM_KEYDOWN, WM_SYSKEYDOWN)
        ctl = self.control
        if vk == VK_F11:
            if down and not lp & 0x40000000:
                self.toggle_full()
            return 0
        if vk == VK_F4 and msg == WM_SYSKEYDOWN and not self.full:
            return None                                # closes this window, as everywhere
        if ctl.active:
            if vk == 0x2C and not down:                # Windows reports Print Screen only when it comes up
                ctl.key(0x137, True)
            if vk not in (0xE5, 0xE7) or lp >> 16 & 0xFF:       # not from an input method without a key
                ctl.key(scancode(vk, lp), down)
            return 0
        if not down:
            return None
        if vk == VK_TAB:
            self._step(None, -1 if _u.GetKeyState(0x10) & 0x8000 else 1)
        elif vk in (VK_RETURN, VK_SPACE) and not self._said:
            ctl.take() or self.hint(self._why_no_control())
        elif vk == VK_ESCAPE and self.full:
            self.toggle_full()
        elif vk in ARROWS:
            n = round(60 * self.k)
            self._pan(ARROWS[vk][0] * n, ARROWS[vk][1] * n)
        else:
            return None
        return 0

    # ---- time passing
    def _resume_now(self):
        """Control goes on by itself after a dropout, a menu or another window."""
        if not self._resume or self._said or self.view_only or self.control.active or not self._focused():
            return
        c = self._controller()
        if c is None or not c.connected or c.state == "locked":
            return
        self._resume = False
        self.control.take()

    _was_active = _greeted = False

    def _active_changed(self):
        if self._was_active != self.control.active:
            self._was_active = self.control.active
            self._bar_words()

    def _tick(self):
        ctl, now = self.control, time.monotonic()
        c = self._controller()
        ended = ctl.check()
        if not ended:
            ctl.session = c.ch if c is not None else None        # it may move to a cable and go on
        else:
            if c is None or c.ch is None or c.ch is not ctl.session:
                self._resume = True                    # the connection dropped: carry on when it is back
            elif c.flags & (wire.ST_LOCKED | wire.ST_SECURE):
                self._resume = True
            elif c.flags & (wire.ST_BLOCKED | wire.ST_DENIED):
                self.hint(self._why_no_control())
        ctl.settle()
        if not self.full and not QUIET:                    # in full screen the hook has the keys, and hears of it
            ctl.loose()
        self._active_changed()
        self._resume_now()
        if self._card_now() or self._said:
            self._card()
        if self.toast_until and now > self.toast_until:
            self.toast_until = 0.0
            _u.ShowWindow(self.toast, 0)
        if self._hint[0] and now > self._hint[1]:
            self._hint = ("", 0.0)
            self._bar_words()
        if any(b.hot for b in self.buttons) and not QUIET:
            p = wintypes.POINT()
            _u.GetCursorPos(byref(p))
            self._heat(_u.WindowFromPoint(p))
        if self.phase == "live" and self._take_monitors():
            if self.stream and self.stream.monitor != self.mon_index:
                self.set_monitor(self.mon_index)
            else:
                self._buttons()
                self._layout()
        self._follow_route(now)
        if self.full:
            self._bar_watch(now)
        if now - getattr(self, "_second", 0) >= 1.0:
            self._second = now
            self._each_second()

    def _follow_route(self, now):
        """Link moved to another way (a cable was plugged in): the picture goes there too, once that has lasted."""
        c, s = self._controller(), self.stream
        if self.phase != "live" or s is None or c is None or not c.connected or s.route in (None, tuple(getattr(c, "route", None) or s.route)):
            self._route_since = 0.0
            return
        self._route_since = self._route_since or now
        if now - self._route_since > 0.5 and not s.moved:
            s.moved = True
            s.close()

    def _bar_watch(self, now):
        """Full screen: the toolbar comes when the pointer rests at the top edge, and goes when it left."""
        if not self._bar_want:
            if self._bar_top_since and now - self._bar_top_since > 0.2 and (QUIET or self._at()[1] <= 0):
                self._reveal(True)
            return
        x, y = self._at() if not QUIET else (0, self.client[1])
        bx, _, bw, bh = self.bar_rect
        if self._menu or self._kbd or bx - 20 <= x < bx + bw + 20 and y < bh + round(12 * self.k):
            self._bar_left = 0.0
        else:
            self._bar_left = self._bar_left or now
            if now - self._bar_left > 0.6:
                self._reveal(False)

    def _reveal(self, on):
        self._bar_want, self._bar_left, self._bar_top_since = on, 0.0, 0.0
        if vc.animations() and not QUIET:
            _u.SetTimer(self.hwnd, ANIM, 15, None)
        else:
            self._bar_y = 0.0 if on else -float(self._bar_h())
            self._bar_move()

    def _bar_move(self):
        x, _, w, h = self.bar_rect
        self.bar_rect = (x, round(self._bar_y), w, h)
        _u.SetWindowPos(self.bar, 0, *self.bar_rect, 0x10 | (0x80 if self._bar_y <= -h else 0x40))

    def _animate(self):
        """Every 15 ms while the toolbar slides, the card's ring turns or the pointer pushes the picture."""
        go = False
        if self.full:
            to = 0.0 if self._bar_want else -float(self._bar_h())
            if self._bar_y != to:
                self._bar_y += (to - self._bar_y) * 0.35
                if abs(self._bar_y - to) < 1:
                    self._bar_y = to
                self._bar_move()
                go = go or self._bar_y != to
        if self._said and self._busy and vc.animations():
            dc = _u.GetDC(self.hwnd)
            self._draw_spinner(dc, self.card[0] + round(24 * self.k), self.card[1] + round(24 * self.k))
            _u.ReleaseDC(self.hwnd, dc)
            go = True
        if self.actual and self.control.active and not QUIET:
            x, y = self._at()
            if self._area()[0] <= x < self.client[0] and self._area()[1] <= y < self.client[1]:
                if self._pan(*edge_push(x, y, self._area(), round(28 * self.k), 10)):
                    self.control.to(x, y)
                    go = True
        if not go:
            _u.KillTimer(self.hwnd, ANIM)

    def delay(self):
        """Milliseconds from doing something to seeing it: the way there and back, decoding, drawing. None: unknown."""
        c, s = self._controller(), self.stream
        if c is None or c.rtt is None:
            return None
        mean = lambda q: sum(q) / len(q) if q else 0.0
        return c.rtt * 1000 + mean(list(s.decode_ms) if s else ()) + mean(list(self.present_ms))

    def _relayed(self):
        """No direct path between the two networks: slower, and no fault of either laptop."""
        d = self.link.config.devices.get(self.device_id) or {}
        ask = getattr(self.link, "relayed", None)
        return bool(self.via == "internet" and ask and d.get("remote") and ask(d["remote"]))

    def _each_second(self):
        s = self.stream
        if self.phase != "live" or s is None:
            self._stats = ""
            return
        c = self._controller()
        if self.via != "internet":
            was = self.jam.soft
            if self.jam.look(c.rtt * 1000 if c is not None and c.rtt is not None else None) != was:
                self._ask()
        ms, fps = self.delay(), s.fps()
        line = stats_line(self.via, fps, ms, s.mode, self._relayed())
        if line != self._stats:
            self._stats = line
            self._bar_words()
        self._event("stats", fps=fps, ms=None if ms is None else round(ms, 1), kbps=s.kbps(), via=self.via)


_hot = {}                # cursor number -> its hot spot


def open_window(link, peer, monitor=None, view_only=False, on_event=lambda kind, data: None) -> RemoteWindow:
    """The screen of paired laptop `peer` (hex id or bytes) in a window here, to look at and to use.
    One window for each laptop: asked again, the one that is open comes to the front.
    on_event: ("open", {}), ("closed", {"why": "user" | "lost" | "refused"}), ("stats", {"fps", "ms", "kbps",
    "via"}) once a second, from a thread of the window."""
    d = bytes.fromhex(peer) if isinstance(peer, str) else peer
    w = _open.get((id(link), d))
    if w is not None and not w.closed.is_set():
        w.raise_()
        if bool(view_only) != w.view_only:
            w.do("toggle_view", bool(view_only))
        return w
    w = _open[(id(link), d)] = RemoteWindow(link, d, monitor, view_only=view_only, on_event=on_event)
    return w.open()
