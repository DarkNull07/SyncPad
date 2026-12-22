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

Clicking into the picture takes control through Link (L_ENTER at the clicked pixel).
linkinput then captures the mouse and keyboard; pointer deltas are integrated into a
position confined to the picture and sent as M_LABS (absolute pixels on B's virtual
desktop). Buttons, wheel and keys use the usual L_* messages. Control comes back when
the pointer leaves the picture with no button held, on Scroll Lock, on the panic chord,
or when the window loses focus.

B accepts the screen channel only from a paired laptop with "Can control this laptop",
and over the internet (iroh bridge, 127.0.0.2) only with the internet permission too.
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

from . import wire
from .wire import KIND_SCREEN, MAGIC, Channel, LinkKeys, WireError

IROH_FROM = "127.0.0.2"


# ======================================================================== B: who may watch
def may_watch(config, device_id: bytes, addr, link_on: bool) -> bool:
    """Whether paired laptop device_id may open a screen channel to this one."""
    if not link_on or not config.settings.get("link_enabled"):
        return False
    perms = config.host_perms(device_id)
    if not perms.get("control"):
        return False
    if addr and addr[0] == IROH_FROM and not perms.get("internet"):
        return False
    return True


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


def pick_monitor(monitors, index=None) -> int:
    if not monitors:
        return 0
    if index is not None:
        return min(max(int(index), 0), len(monitors) - 1)
    return next((i for i, m in enumerate(monitors) if m.get("primary")), 0)


# ======================================================================== A: the screen channel
def open_screen(config, device_id: bytes, host: str, port: int, timeout=5.0):
    """An authenticated screen channel to a paired laptop: (channel, welcome). Raises if refused."""
    key = config.devices[device_id]["key"]
    sock = socket.create_connection((host, port), timeout)
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(timeout)
        cn = os.urandom(16)
        sock.sendall(MAGIC + bytes([KIND_SCREEN]) + config.host_id + cn)
        r = wire.recv_exact(sock, 20)
        if r[:4] != MAGIC:
            raise WireError("not SyncPad")
        keys = LinkKeys(key, cn, r[4:])
        ch = Channel(sock, keys.c2s, keys.s2c, wire.MAX_FRAME)
        ch.send(json.dumps({"t": "hello", "role": "host-window", "model": socket.gethostname()[:60]}).encode())
        welcome = json.loads(ch.recv())
        if welcome.get("t") != "welcome":
            raise WireError("refused")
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

    def convert(self, data: bytes, stride: int, bh: int, w: int, h: int, ow: int, oh: int) -> bytes:
        """BGRX bytes, ow x oh, top-down, of the visible w x h of an NV12 picture (the rest is
        cropped by scaling only the visible rows: buffer rows past h are padding)."""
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
                 pictures=False):
        self.ch, self.welcome = ch, welcome
        self.monitor, self.width, self.far = monitor, width, far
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
        self._lock = threading.Lock()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="syncpad-remotewin-rx")

    def start(self):
        self.thread.start()
        return self

    def fps(self):
        now = time.perf_counter()
        return sum(1 for t in self.frames if now - t < 1.0)

    def view(self, monitor):
        self.monitor = monitor
        try:
            self.ch.send(json.dumps({"t": "view", "m": monitor, "w": self.width}).encode())
            self.ch.send(b'{"t":"key"}')
        except OSError:
            pass

    def close(self):
        self._run = False
        try:
            self.ch.close()
        except OSError:
            pass

    def _set(self, frame):
        self.latest = frame
        self.frames.append(time.perf_counter())
        self.on_frame()

    def _loop(self):
        dec = None
        try:
            if self.welcome.get("video") and not self.pictures_only:
                self.ch.send(json.dumps({"t": "stream", "w": self.width, "m": self.monitor,
                                         "sharp": True, "far": self.far}).encode())
                dec = self._video()
            if self._run:
                self._pictures()
        except (OSError, WireError, ValueError, struct.error) as e:
            self.error = self.error or str(e)
        finally:
            self.mode = "ended"
            if dec:
                dec.close()
            self.on_frame()

    def _video(self):
        from . import video
        dec = None
        self.ch.sock.settimeout(30)
        while self._run:
            d = self.ch.recv()
            if d[:1] == b"{":
                if json.loads(d).get("t") == "novideo":
                    return dec
                continue
            if len(d) < video.HEAD.size or d[0] != video.KIND:
                continue
            _, flags, n, px, py, w, h, mons = video.HEAD.unpack_from(d)
            self.pointer, self.monitors = (px, py), max(mons, 1)
            body = d[video.HEAD.size:]
            if flags & video.ALIVE:
                self.ch.send(bytes([wire.M_ACK]) + (0).to_bytes(4, "big"))
                continue
            if flags & video.POINTER_ONLY:
                self.on_frame()
                continue
            if flags & video.JPEG:
                self.ch.send(bytes([wire.M_ACK]) + (0).to_bytes(4, "big"))
                self._set(("jpeg", body, w, h))
                continue
            if dec is None:
                try:
                    dec = self.decoder_factory()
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
        return dec

    def _pictures(self):
        self.mode = "pictures"
        self.ch.sock.settimeout(30)
        while self._run:
            self.ch.send(json.dumps({"t": "next", "w": self.width, "q": 70, "m": self.monitor,
                                     "wait": 250, "v": 2}).encode())
            d = self.ch.recv()
            if len(d) < 12 or d[0] != wire.M_FRAME:
                continue
            _, cx, cy, fw, fh, mons, _ = struct.unpack_from(">BHHHHBH", d)
            self.pointer, self.monitors = (cx, cy), max(mons, 1)
            if d[12:]:
                self._set(("jpeg", d[12:], fw, fh))
            else:
                self.on_frame()


# ======================================================================== control, without any window
class WindowControl:
    """The input half of a remote window: clicks take control, deltas become absolute positions.

    rect() gives the picture's place in window pixels (x, y, w, h); monitor() B's monitor dict
    shown in it. Called from the UI thread (click, leave) and from Link.feed (move)."""

    def __init__(self, link, device_id: bytes, rect, monitor, on_change=lambda: None):
        self.link, self.device_id = link, device_id
        self.rect, self.monitor = rect, monitor
        self.on_change = on_change
        self.pos = (0.0, 0.0)              # the pointer in window pixels while controlling
        self.active = False

    @property
    def controller(self):
        return self.link.controllers.get(self.device_id)

    def click(self, x: int, y: int, button: int = 0) -> bool:
        """A click on the picture: control starts with B's pointer at that spot, and the click lands."""
        if self.active:
            return True
        r, m = self.rect(), self.monitor()
        if not m or not (r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]):
            return False
        bx, by = to_target(x, y, r, m)
        self.link.window = self
        if not self.link.enter_at(self.device_id, wire.EDGE_LEFT, bx, by):
            if self.link.window is self:
                self.link.window = None
            return False
        self.pos, self.active = (float(x), float(y)), True
        c = self.controller
        if c is not None:
            c.absolute(bx, by)
            if button is not None:
                c.button(button, True)
        self.on_change()
        return True

    def button_up(self, button: int):
        """The up of the click that started control arrives as a window message, not from capture."""
        c = self.controller
        if self.active and c is not None:
            c.button(button, False)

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

    def check(self):
        """Control may have ended elsewhere: Scroll Lock, the panic chord, B locking, the link lost."""
        if self.active:
            c = self.link.current
            if c is None or c.device_id != self.device_id:
                self._done()

    def release(self):
        if self.active:
            c = self.link.current
            if c is not None and c.device_id == self.device_id:
                self.link.release()
            self._done()

    def _done(self):
        self.active = False
        if self.link.window is self:
            self.link.window = None
        self.on_change()


# ======================================================================== the window (Win32)
WM_DESTROY, WM_SIZE, WM_PAINT, WM_CLOSE, WM_ERASEBKGND = 0x02, 0x05, 0x0F, 0x10, 0x14
WM_ACTIVATE, WM_SETCURSOR, WM_KILLFOCUS, WM_TIMER = 0x06, 0x20, 0x08, 0x113
WM_GETMINMAXINFO = 0x24
WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONDOWN, WM_RBUTTONUP, WM_MBUTTONDOWN, WM_MBUTTONUP = 0x201, 0x202, 0x204, 0x205, 0x207, 0x208
WM_DPICHANGED, WM_APP = 0x02E0, 0x8000
WM_FRAME, WM_CURSOR = WM_APP + 1, WM_APP + 2

# Direction C, dark (docs/design/README.md)
C_DEEP, C_BG, C_LINE, C_INK, C_DIM = 0x0A0C0C, 0x121516, 0x2B3134, 0xE6EFF2, 0x97A4A9     # COLORREF is 0x00BBGGRR
C_ACC, C_ACCINK, C_WARN, C_BAD, C_HERO = 0x4CDEB9, 0x0A1512, 0x54B4FF, 0x5B6BFF, 0x0A0C0D
C_BTN = 0x2B3134

BAR = 44                 # chrome height, DIP


def _rgb(c):
    return c & 0xFFFFFF


if os.name == "nt":
    _u = ctypes.WinDLL("user32", use_last_error=True)
    _g = ctypes.WinDLL("gdi32")
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    _u.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    _u.DefWindowProcW.restype = LRESULT
    _u.CreateWindowExW.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                   wintypes.HINSTANCE, wintypes.LPVOID)
    _u.CreateWindowExW.restype = wintypes.HWND
    _u.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    _u.GetDC.restype = wintypes.HDC
    _u.GetDC.argtypes = (wintypes.HWND,)
    _u.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
    _u.BeginPaint.restype = wintypes.HDC
    _u.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
    _u.SetCursor.argtypes = (wintypes.HANDLE,)
    _u.LoadCursorW.argtypes = (wintypes.HINSTANCE, ctypes.c_void_p)
    _u.LoadCursorW.restype = wintypes.HANDLE
    _u.SetTimer.argtypes = (wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p)
    _u.FillRect.argtypes = (wintypes.HDC, POINTER(wintypes.RECT), wintypes.HBRUSH)
    _u.DrawTextW.argtypes = (wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, POINTER(wintypes.RECT), wintypes.UINT)
    _u.GetDpiForWindow.argtypes = (wintypes.HWND,)
    for name, res, args in (
            ("CreateSolidBrush", wintypes.HBRUSH, (wintypes.COLORREF,)),
            ("CreatePen", wintypes.HPEN, (ctypes.c_int, ctypes.c_int, wintypes.COLORREF)),
            ("SelectObject", wintypes.HGDIOBJ, (wintypes.HDC, wintypes.HGDIOBJ)),
            ("DeleteObject", wintypes.BOOL, (wintypes.HGDIOBJ,)),
            ("CreateCompatibleDC", wintypes.HDC, (wintypes.HDC,)),
            ("DeleteDC", wintypes.BOOL, (wintypes.HDC,)),
            ("CreateCompatibleBitmap", wintypes.HBITMAP, (wintypes.HDC, ctypes.c_int, ctypes.c_int)),
            ("BitBlt", wintypes.BOOL, (wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD)),
            ("SetDIBitsToDevice", ctypes.c_int, (wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD, wintypes.DWORD,
                                                 ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT,
                                                 ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT)),
            ("RoundRect", wintypes.BOOL, (wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)),
            ("Ellipse", wintypes.BOOL, (wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)),
            ("Polygon", wintypes.BOOL, (wintypes.HDC, ctypes.c_void_p, ctypes.c_int)),
            ("SetTextColor", wintypes.COLORREF, (wintypes.HDC, wintypes.COLORREF)),
            ("SetBkMode", ctypes.c_int, (wintypes.HDC, ctypes.c_int)),
            ("CreateFontW", wintypes.HFONT, (ctypes.c_int,) * 5 + (wintypes.DWORD,) * 8 + (wintypes.LPCWSTR,)),
            ("GetStockObject", wintypes.HGDIOBJ, (ctypes.c_int,))):
        f = getattr(_g, name)
        f.restype, f.argtypes = res, args


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", ctypes.c_void_p),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL), ("fIncUpdate", wintypes.BOOL), ("rgbReserved", ctypes.c_byte * 32)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


_CLASS = "SyncPadRemoteWindow"
_registered = None
_windows = {}


def _proc(hwnd, msg, wp, lp):
    w = _windows.get(hwnd)
    if w is not None:
        try:
            r = w._msg(hwnd, msg, wp, lp)
            if r is not None:
                return r
        except Exception:
            pass
    return _u.DefWindowProcW(hwnd, msg, wp, lp)


def _register():
    global _registered
    if _registered is None:
        _registered = WNDPROC(_proc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(wc)
        wc.style = 0x3                         # redraw on resize
        wc.lpfnWndProc = ctypes.cast(_registered, ctypes.c_void_p)
        wc.hInstance = ctypes.WinDLL("kernel32").GetModuleHandleW(None)
        wc.hCursor = _u.LoadCursorW(None, ctypes.c_void_p(32512))
        wc.lpszClassName = _CLASS
        _u.RegisterClassExW(byref(wc))
    return _registered


class RemoteWindow:
    """B's screen in a window on A, with control on click. open() returns at once."""

    def __init__(self, link, device_id: bytes, monitor=None, screen=open_screen, decoder=H264Decoder):
        self.link, self.device_id = link, device_id
        self.name = link.config.devices.get(device_id, {}).get("name", "Laptop")
        self.screen_opener, self.decoder = screen, decoder
        self.want_monitor = monitor
        self.hwnd = None
        self.stream = None
        self.monitors = []
        self.mon_index = 0
        self.dpi = 96
        self.client = (0, 0)
        self.video = (0, 0, 0, 0)
        self.bitmap = None                  # (bgrx bytes, w, h) at the current letterbox size
        self._shown = None                  # the stream frame the bitmap was made from
        self._posted = False
        self._cursor_posted = False
        self.present_ms = deque(maxlen=60)
        self._conv = None                   # Converter, made on the window thread
        self.status = "Connecting"
        self.control = WindowControl(link, device_id, lambda: self.video, self._monitor, self._ctl_changed)
        self.thread = None
        self.closed = threading.Event()

    # ---- public
    def open(self):
        self.thread = threading.Thread(target=self._run, daemon=True, name="syncpad-remotewin")
        self.thread.start()
        return self

    def close(self):
        if self.hwnd:
            _u.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def move(self, dx_q8, dy_q8):           # Link.feed, on the input thread
        return self.control.move(dx_q8, dy_q8)

    @property
    def device_id_hex(self):
        return self.device_id.hex()

    # ---- connection
    def _monitor(self):
        return self.monitors[self.mon_index] if self.monitors else None

    def _connect(self):
        c = self.link.controllers.get(self.device_id)
        pictures = False
        while not self.closed.is_set():
            route = getattr(c, "route", None) if c is not None else None
            if c is not None and c.connected and route:
                try:
                    ch, welcome = self.screen_opener(self.link.config, self.device_id, route[0], route[1])
                except (OSError, WireError, ValueError, KeyError):
                    self.status = "Not allowed or unreachable"
                    self._invalidate()
                    self.closed.wait(3)
                    continue
                self.monitors = (c.welcome or {}).get("monitors") or [{"x": 0, "y": 0, "w": 1920, "h": 1080}]
                self.mon_index = pick_monitor(self.monitors, self.want_monitor)
                m = self.monitors[self.mon_index]
                self.stream = ScreenStream(ch, welcome, self.mon_index, min(int(m.get("w", 1920)), 2560),
                                           far=c.via == "internet", on_frame=self._frame, decoder=self.decoder,
                                           pictures=pictures).start()
                self.status = ""
                self.stream.thread.join()
                pictures = pictures or self.stream.no_decoder
                self.stream.close()
                if not self.closed.is_set():
                    self.status = "Reconnecting"
                    self._invalidate()
            else:
                self.status = "Waiting for " + self.name
                self._invalidate()
                self.closed.wait(1)
                c = self.link.controllers.get(self.device_id)

    def _frame(self):
        if self.hwnd and not self._posted:
            self._posted = True
            _u.PostMessageW(self.hwnd, WM_FRAME, 0, 0)

    def _ctl_changed(self):
        if self.hwnd and not self._cursor_posted:
            self._cursor_posted = True
            _u.PostMessageW(self.hwnd, WM_CURSOR, 0, 0)

    def _invalidate(self):
        if self.hwnd:
            _u.InvalidateRect(self.hwnd, None, False)

    # ---- the window thread
    def _run(self):
        try:
            _u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        except (AttributeError, OSError):
            pass
        _register()
        sx, sy = 1280, 800
        self.hwnd = _u.CreateWindowExW(0, _CLASS, f"{self.name} — SyncPad", 0x10CF0000, 0x80000000, 0x80000000,
                                       sx, sy, None, None, None, None)
        if not self.hwnd:
            self.closed.set()
            return
        _windows[self.hwnd] = self
        self.dpi = _u.GetDpiForWindow(self.hwnd) or 96
        self._dark_frame()
        self._fonts()
        k = self.dpi / 96
        _u.SetWindowPos(self.hwnd, None, 0, 0, int(sx * k), int(sy * k), 0x2 | 0x4)       # NOMOVE | NOZORDER
        self._layout()
        _u.SetTimer(self.hwnd, 1, 250, None)
        threading.Thread(target=self._connect, daemon=True, name="syncpad-remotewin-conn").start()
        msg = wintypes.MSG()
        while _u.GetMessageW(byref(msg), None, 0, 0) > 0:
            _u.TranslateMessage(byref(msg))
            _u.DispatchMessageW(byref(msg))
        self.closed.set()

    def _dark_frame(self):
        try:
            dwm = ctypes.WinDLL("dwmapi")
            for attr, val in ((20, 1), (35, C_DEEP), (36, C_INK), (34, C_DEEP)):    # dark, caption, text, border
                v = c_uint32(val)
                dwm.DwmSetWindowAttribute(self.hwnd, attr, byref(v), 4)
        except OSError:
            pass

    def _fonts(self):
        for f in getattr(self, "_font_objs", ()):
            _g.DeleteObject(f)
        px = lambda pt: -round(pt * self.dpi / 72)
        mk = lambda pt, weight: _g.CreateFontW(px(pt), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI Variable Text")
        self.f_title, self.f_body, self.f_pill = mk(10.5, 700), mk(9.5, 400), mk(9, 700)
        self._font_objs = (self.f_title, self.f_body, self.f_pill)

    def _bar(self):
        return round(BAR * self.dpi / 96)

    def _layout(self):
        r = wintypes.RECT()
        _u.GetClientRect(self.hwnd, byref(r))
        self.client = (r.right, r.bottom)
        bar = self._bar()
        s = self.stream
        vw, vh = 16, 9
        if s and s.latest:
            vw, vh = s.latest[-2], s.latest[-1]
        elif self._monitor():
            vw, vh = self._monitor()["w"], self._monitor()["h"]
        self.video = fit(vw, vh, 0, bar, r.right, max(r.bottom - bar, 1))
        self.bitmap = None

    def _msg(self, hwnd, msg, wp, lp):
        if msg == WM_FRAME:
            self._posted = False
            self._present(new=True)
            return 0
        if msg == WM_CURSOR:
            self._cursor_posted = False
            self._present(new=False)
            return 0
        if msg == WM_ERASEBKGND:
            return 1
        if msg == WM_PAINT:
            ps = PAINTSTRUCT()
            dc = _u.BeginPaint(hwnd, byref(ps))
            self._paint(dc)
            _u.EndPaint(hwnd, byref(ps))
            return 0
        if msg == WM_SIZE:
            self._layout()
            self._invalidate()
            return 0
        if msg == WM_TIMER:
            self.control.check()
            self._paint_bar()
            return 0
        if msg in (WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN):
            x, y = ctypes.c_short(lp & 0xFFFF).value, ctypes.c_short((lp >> 16) & 0xFFFF).value
            if y < self._bar():
                self._bar_click(x, y)
            elif self.stream and self.stream.latest:
                self.control.click(x, y, {WM_LBUTTONDOWN: 0, WM_RBUTTONDOWN: 1, WM_MBUTTONDOWN: 2}[msg])
            return 0
        if msg in (WM_LBUTTONUP, WM_RBUTTONUP, WM_MBUTTONUP):
            self.control.button_up({WM_LBUTTONUP: 0, WM_RBUTTONUP: 1, WM_MBUTTONUP: 2}[msg])
            return 0
        if msg == WM_SETCURSOR and self.control.active and (lp & 0xFFFF) == 1:
            _u.SetCursor(None)                  # B's pointer is drawn in the picture
            return 1
        if msg == WM_KILLFOCUS or (msg == WM_ACTIVATE and (wp & 0xFFFF) == 0):
            self.control.release()
            return None
        if msg == WM_DPICHANGED:
            self.dpi = wp & 0xFFFF
            r = wintypes.RECT.from_address(lp)
            self._fonts()
            _u.SetWindowPos(hwnd, None, r.left, r.top, r.right - r.left, r.bottom - r.top, 0x4 | 0x10)
            self._layout()
            return 0
        if msg == WM_GETMINMAXINFO:
            mm = (ctypes.c_long * 10).from_address(lp)
            mm[6], mm[7] = round(480 * self.dpi / 96), round(320 * self.dpi / 96)
            return 0
        if msg == WM_CLOSE:
            self.control.release()
            if self.stream:
                self.stream.close()
            self.closed.set()
            _u.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            _windows.pop(hwnd, None)
            _u.PostQuitMessage(0)
            return 0
        return None

    # ---- drawing
    def _paint(self, dc):
        w, h = self.client
        bar = self._bar()
        br = _g.CreateSolidBrush(C_DEEP)
        _u.FillRect(dc, byref(wintypes.RECT(0, bar, w, h)), br)
        _g.DeleteObject(br)
        self._draw_bar(dc)
        self._present(new=False, dc=dc)

    def _present(self, new, dc=None):
        s = self.stream
        frame = s.latest if s else None
        if frame is None:
            if dc is not None:
                self._placeholder(dc)
            return
        t0 = time.perf_counter()
        vw, vh = frame[-2], frame[-1]
        x, y, w, h = self.video
        if (vw, vh) != getattr(self, "_vsize", None):
            self._vsize = (vw, vh)
            self._layout()
            self._invalidate()
            x, y, w, h = self.video
        if self.bitmap is None or frame is not self._shown:
            try:
                self.bitmap = (self._bgrx(frame, w, h), w, h)
            except Exception:
                return
            self._shown = frame
        own = dc is None
        if own:
            dc = _u.GetDC(self.hwnd)
        try:
            mem = _g.CreateCompatibleDC(dc)
            bmp = _g.CreateCompatibleBitmap(dc, w, h)
            old = _g.SelectObject(mem, bmp)
            bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0)
            data = self.bitmap[0]
            _g.SetDIBitsToDevice(mem, 0, 0, w, h, 0, 0, 0, h, data, byref(bi), 0)
            self._draw_pointer(mem, w, h, s)
            _g.BitBlt(dc, x, y, w, h, mem, 0, 0, 0x00CC0020)
            _g.SelectObject(mem, old)
            _g.DeleteObject(bmp)
            _g.DeleteDC(mem)
        finally:
            if own:
                _u.ReleaseDC(self.hwnd, dc)
        if new:
            self.present_ms.append((time.perf_counter() - t0) * 1000)

    def _bgrx(self, frame, w, h) -> bytes:
        if frame[0] == "nv12":
            _, data, stride, bh, vw, vh = frame
            if self._conv is None:
                try:
                    self._conv = Converter()
                except OSError:
                    self._conv = False
            if self._conv:
                try:
                    return self._conv.convert(data, stride, bh, vw, vh, w, h)
                except OSError:
                    self._conv.close()
                    self._conv = False
            img = nv12_image(data, stride, bh, vw, vh, w, h)        # slower, but always there
        else:
            import io
            from PIL import Image
            img = Image.open(io.BytesIO(frame[1])).convert("RGB").resize((w, h), Image.Resampling.BILINEAR)
        return img.tobytes("raw", "BGRX")

    def _draw_pointer(self, dc, w, h, s):
        if self.control.active:
            vx, vy, _, _ = self.video
            px, py = self.control.pos[0] - vx, self.control.pos[1] - vy
        else:
            fx, fy = s.pointer
            if fx >= 65535 and fy >= 65535:
                return
            px, py = fx * (w - 1) / 65535, fy * (h - 1) / 65535
        k = self.dpi / 96
        pts = [(0, 0), (0, 16), (4, 12), (7, 18), (9, 17), (6, 11), (11, 11)]
        arr = (wintypes.POINT * len(pts))(*[wintypes.POINT(int(px + a * k), int(py + b * k)) for a, b in pts])
        pen = _g.CreatePen(0, max(1, round(k)), 0x000000)
        brush = _g.CreateSolidBrush(0xFFFFFF)
        op, ob = _g.SelectObject(dc, pen), _g.SelectObject(dc, brush)
        _g.Polygon(dc, arr, len(pts))
        _g.SelectObject(dc, op)
        _g.SelectObject(dc, ob)
        _g.DeleteObject(pen)
        _g.DeleteObject(brush)

    def _placeholder(self, dc):
        w, h = self.client
        bar = self._bar()
        _g.SetBkMode(dc, 1)
        _g.SetTextColor(dc, C_DIM)
        _g.SelectObject(dc, self.f_body)
        _u.DrawTextW(dc, self.status or "Starting the picture…", -1, byref(wintypes.RECT(0, bar, w, h)), 0x25)

    def _paint_bar(self):
        if self.hwnd:
            dc = _u.GetDC(self.hwnd)
            try:
                self._draw_bar(dc)
            finally:
                _u.ReleaseDC(self.hwnd, dc)

    def quality(self):
        """(rtt ms or None, text, colour) for the pill."""
        c = self.link.controllers.get(self.device_id)
        rtt = c.rtt * 1000 if c is not None and c.rtt is not None else None
        if rtt is None:
            return None, "—", C_DIM
        colour = C_ACC if rtt < 40 else C_WARN if rtt < 120 else C_BAD
        return rtt, ("<1 ms" if rtt < 1 else f"{rtt:.0f} ms"), colour

    def _draw_bar(self, dc):
        w, _ = self.client
        bar = self._bar()
        k = self.dpi / 96
        mem = _g.CreateCompatibleDC(dc)
        bmp = _g.CreateCompatibleBitmap(dc, w, bar)
        old = _g.SelectObject(mem, bmp)
        try:
            br = _g.CreateSolidBrush(C_DEEP)
            _u.FillRect(mem, byref(wintypes.RECT(0, 0, w, bar)), br)
            _g.DeleteObject(br)
            line = _g.CreateSolidBrush(C_LINE)
            _u.FillRect(mem, byref(wintypes.RECT(0, bar - max(1, round(k)), w, bar)), line)
            _g.DeleteObject(line)
            _g.SetBkMode(mem, 1)
            c = self.link.controllers.get(self.device_id)
            on = bool(c and c.connected and self.stream and self.stream.latest)
            # status dot
            d = round(8 * k)
            cx, cy = round(16 * k), bar // 2
            self._fill_round(mem, cx, cy - d // 2, cx + d, cy + d // 2, d, C_ACC if on else C_DIM)
            # name and hint
            _g.SetTextColor(mem, C_INK)
            _g.SelectObject(mem, self.f_title)
            x = cx + d + round(10 * k)
            _u.DrawTextW(mem, self.name, -1, byref(wintypes.RECT(x, 0, x + round(220 * k), bar)), 0x24 | 0x8000)
            x += round(min(220, 12 + 8 * len(self.name)) * k)
            _g.SetTextColor(mem, C_DIM)
            _g.SelectObject(mem, self.f_body)
            if self.control.active:
                hint = "Controlling · leave the picture, Scroll Lock or Ctrl+Alt+Esc to stop"
            elif on:
                hint = "Click the screen to control"
            else:
                hint = self.status or "Connecting"
            right = self._pills(mem, w, bar, k, c)
            _u.DrawTextW(mem, hint, -1, byref(wintypes.RECT(x, 0, max(x, right - round(12 * k)), bar)), 0x24 | 0x8000)
            _g.BitBlt(dc, 0, 0, w, bar, mem, 0, 0, 0x00CC0020)
        finally:
            _g.SelectObject(mem, old)
            _g.DeleteObject(bmp)
            _g.DeleteDC(mem)

    def _pills(self, dc, w, bar, k, c):
        """Draws, from the right: RTT pill, link quality, display switch. Returns the free left edge."""
        h = round(24 * k)
        top = (bar - h) // 2
        x = w - round(12 * k)
        rtt, text, colour = self.quality()
        pw = round((14 + 7 * len(text)) * k)
        self._fill_round(dc, x - pw, top, x, top + h, h, colour if rtt is not None else C_BTN)
        _g.SetTextColor(dc, C_ACCINK if rtt is not None else C_DIM)
        _g.SelectObject(dc, self.f_pill)
        _u.DrawTextW(dc, text, -1, byref(wintypes.RECT(x - pw, top, x, top + h)), 0x25)
        x -= pw + round(10 * k)
        s = self.stream
        via = "Internet" if c is not None and c.via == "internet" else "LAN"
        mode = {"video": "H.264", "pictures": "JPEG"}.get(s.mode if s else "", "")
        q = f"{via} · {s.fps() if s else 0} fps" + (f" · {mode}" if mode else "")
        _g.SetTextColor(dc, C_DIM)
        _g.SelectObject(dc, self.f_body)
        qw = round((8 + 6.4 * len(q)) * k)
        _u.DrawTextW(dc, q, -1, byref(wintypes.RECT(x - qw, 0, x, bar)), 0x26 | 0x20)
        x -= qw + round(10 * k)
        self._mon_button = None
        if len(self.monitors) > 1:
            t = f"Display {self.mon_index + 1} of {len(self.monitors)}"
            bw = round((18 + 6.4 * len(t)) * k)
            self._fill_round(dc, x - bw, top, x, top + h, h, C_BTN)
            _g.SetTextColor(dc, C_INK)
            _u.DrawTextW(dc, t, -1, byref(wintypes.RECT(x - bw, top, x, top + h)), 0x25)
            self._mon_button = (x - bw, x)
            x -= bw + round(10 * k)
        return x

    def _bar_click(self, x, y):
        b = getattr(self, "_mon_button", None)
        if b and b[0] <= x < b[1] and self.stream and self.monitors:
            self.mon_index = (self.mon_index + 1) % len(self.monitors)
            self.stream.view(self.mon_index)
            self._layout()
            self._invalidate()

    @staticmethod
    def _fill_round(dc, l, t, r, b, d, colour):
        pen = _g.CreatePen(0, 1, colour)
        br = _g.CreateSolidBrush(colour)
        op, ob = _g.SelectObject(dc, pen), _g.SelectObject(dc, br)
        _g.RoundRect(dc, l, t, r, b, d, d)
        _g.SelectObject(dc, op)
        _g.SelectObject(dc, ob)
        _g.DeleteObject(pen)
        _g.DeleteObject(br)


def open_window(link, peer, monitor=None) -> RemoteWindow:
    """Opens a remote window on paired laptop `peer` (hex id or bytes)."""
    d = bytes.fromhex(peer) if isinstance(peer, str) else peer
    return RemoteWindow(link, d, monitor).open()
