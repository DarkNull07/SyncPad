"""The laptop screen as H.264, made entirely by the graphics chip.

Windows hands over each changed frame in video memory (Desktop Duplication), the
chip scales it and turns it into NV12, and its own encoder compresses it. The
picture never passes through the processor, and only what changed is sent.

Spoken to directly through COM, so there is no codec library to ship. Anything
missing (no hardware encoder, a rotated screen, an old driver) raises
Unavailable, and the caller goes on with the JPEG pictures of screen.py.
"""
import ctypes
import math
import struct
import time
import uuid
from collections import deque
from ctypes import POINTER, byref, c_int32, c_int64, c_ubyte, c_uint32, c_uint64, c_void_p, wintypes

UINT, PTR = c_uint32, c_void_p


class Unavailable(Exception):
    """This laptop cannot make video of its screen."""


class Lost(Exception):
    """The picture was taken away: a locked screen, a UAC prompt or a mode switch. Try again shortly."""


# ---- a minimum of COM
class GUID(ctypes.Structure):
    _fields_ = [("b", c_ubyte * 16)]


def guid(s):
    return GUID.from_buffer_copy(uuid.UUID(s).bytes_le)


class ComError(OSError):
    def __init__(self, hr, what):
        self.hr = hr & 0xFFFFFFFF
        super().__init__(f"{what}: 0x{self.hr:08X}")


_protos = {}


class Com:
    """A COM pointer whose methods are called by their place in the interface."""

    def __init__(self, p=None):
        self.p = p if isinstance(p, c_void_p) else c_void_p(p)

    def __bool__(self):
        return bool(self.p.value)

    def raw(self, index, types, *args):
        proto = _protos.get(types)
        if proto is None:
            proto = _protos[types] = ctypes.WINFUNCTYPE(c_int32, c_void_p, *types)
        table = ctypes.cast(self.p, POINTER(POINTER(c_void_p))).contents
        return proto(table[index])(self.p, *args)

    def call(self, index, types, *args):
        hr = self.raw(index, types, *args)
        if hr < 0:
            raise ComError(hr, f"method {index}")
        return hr

    def query(self, iid):
        out = Com()
        self.call(0, (PTR, PTR), byref(iid), byref(out.p))
        return out

    def release(self):
        if self.p.value:
            self.raw(2, ())
            self.p = c_void_p()


def _flat(dll, name, *types):
    f = getattr(dll, name)
    f.argtypes, f.restype = types, c_int32

    def run(*args):
        hr = f(*args)
        if hr < 0:
            raise ComError(hr, name)
        return hr
    return run


IID_FACTORY1 = guid("770aae78-f26f-4dba-a829-253c83d1b387")
IID_OUTPUT1 = guid("00cddea8-939b-4b83-a340-a685226666cc")
IID_TEXTURE2D = guid("6f15aaf2-d208-4e89-9ab4-489535d34f9c")
IID_VIDEO_DEVICE = guid("10ec4d5b-975a-4689-b9e4-d0aac30fe333")
IID_VIDEO_CONTEXT = guid("61f21c45-3c0e-4a74-9cea-67100d9ad5e4")
IID_MULTITHREAD = guid("9b7e4e00-342c-4106-a19f-4f2704f689f0")
IID_TRANSFORM = guid("bf94c121-5b05-4e6f-8000-ba598961414d")
IID_EVENTS = guid("2cd0bd52-bcd5-4b89-b62c-eadc0c031e7d")
IID_CODEC_API = guid("901db4c7-31ce-41a2-85dc-8fa0bf41b8da")
CATEGORY_ENCODER = guid("f79eac7d-e545-4387-bdee-d647d7bde42a")
VIDEO = guid("73646976-0000-0010-8000-00aa00389b71")
H264 = guid("34363248-0000-0010-8000-00aa00389b71")
NV12 = guid("3231564e-0000-0010-8000-00aa00389b71")
MT_MAJOR = guid("48eba18e-f8c9-4687-bf11-0a74c9f96a8f")
MT_SUBTYPE = guid("f7e34c9a-42e8-4714-b74b-cb29d72c35e5")
MT_BITRATE = guid("20332624-fb0d-4d9e-bd0d-cbf6786c102e")
MT_SIZE = guid("1652c33d-d6b2-4012-b834-72030849a37d")
MT_RATE = guid("c459a2e8-3d2c-4e44-b132-fee5156c7bb0")
MT_ASPECT = guid("c6376a1e-8d0a-4027-be45-6d9a0ad39bb6")
MT_INTERLACE = guid("e2724bb8-e676-4806-b4b2-a8d6efb44ccd")
MT_PROFILE = guid("ad76a80b-2d5c-4e0b-b375-64e520137036")
MT_MATRIX = guid("3e23d450-2c75-4d25-a00e-b91670d12327")
MT_RANGE = guid("c21b8ee5-b956-4071-8daf-325edf5cab11")
ASYNC_UNLOCK = guid("e5666d6b-3422-4eb6-a421-da7db1f8e207")
LOW_LATENCY = guid("9c27891a-ed7a-40e1-88e8-b22727a024ee")
RATE_CONTROL = guid("1c0608e9-370c-4710-8a58-cb6181c42423")
MEAN_BITRATE = guid("f7222374-2144-4815-b550-a37f8e12ee52")
MAX_BITRATE = guid("9651eae4-39b9-4ebf-85ef-d7f444ec7465")
BUFFER_SIZE = guid("0db96574-b6a4-4c8b-8106-3773de0310cd")
GOP_SIZE = guid("95f31b26-95a4-41aa-9303-246a7fc6eef1")
B_FRAMES = guid("8d390aac-dc5c-4200-b57f-814d04babab2")
FORCE_KEY = guid("398c1b98-8353-475a-9ef2-8f265d260345")

ACCESS_LOST, WAIT_TIMEOUT, NO_EVENT = 0x887A0026, 0x887A0027, 0xC00D3E80
STREAM_CHANGE = 0xC00D6D61
NEED_INPUT, HAVE_OUTPUT, ERROR_EVENT = 601, 602, 1
FORMAT_BGRA, FORMAT_NV12 = 87, 103


class OUTPUT_DESC(ctypes.Structure):
    _fields_ = [("name", ctypes.c_wchar * 32), ("rect", wintypes.RECT), ("attached", wintypes.BOOL), ("rotation", UINT),
                ("monitor", c_void_p)]


class FRAME_INFO(ctypes.Structure):
    _fields_ = [("present", c_int64), ("mouse", c_int64), ("frames", UINT), ("coalesced", wintypes.BOOL),
                ("masked", wintypes.BOOL), ("at", wintypes.POINT), ("visible", wintypes.BOOL), ("meta", UINT), ("shape", UINT)]


class STREAM(ctypes.Structure):
    _fields_ = [("enable", wintypes.BOOL), ("index", UINT), ("frame", UINT), ("past", UINT), ("future", UINT),
                ("a", PTR), ("surface", PTR), ("b", PTR), ("c", PTR), ("d", PTR), ("e", PTR)]


class TYPE_INFO(ctypes.Structure):
    _fields_ = [("major", GUID), ("sub", GUID)]


class VARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("pad", ctypes.c_ushort * 3), ("v", c_uint64), ("more", c_uint64)]


class OUT_INFO(ctypes.Structure):
    _fields_ = [("flags", UINT), ("size", UINT), ("align", UINT)]


class OUT_BUFFER(ctypes.Structure):
    _fields_ = [("stream", UINT), ("sample", PTR), ("status", UINT), ("events", PTR)]


_api = None


class _Api:
    def __init__(self):
        try:
            dxgi, d3d, mf = ctypes.WinDLL("dxgi"), ctypes.WinDLL("d3d11"), ctypes.WinDLL("mfplat")
            self.ole = ctypes.WinDLL("ole32")
            self.factory = _flat(dxgi, "CreateDXGIFactory1", PTR, PTR)
            self.device = _flat(d3d, "D3D11CreateDevice", PTR, UINT, PTR, UINT, PTR, UINT, UINT, PTR, PTR, PTR)
            self.startup = _flat(mf, "MFStartup", UINT, UINT)
            self.enum = _flat(mf, "MFTEnumEx", GUID, UINT, PTR, PTR, PTR, PTR)
            self.manager = _flat(mf, "MFCreateDXGIDeviceManager", PTR, PTR)
            self.media_type = _flat(mf, "MFCreateMediaType", PTR)
            self.sample = _flat(mf, "MFCreateSample", PTR)
            self.surface_buffer = _flat(mf, "MFCreateDXGISurfaceBuffer", PTR, PTR, UINT, wintypes.BOOL, PTR)
            self.memory_buffer = _flat(mf, "MFCreateMemoryBuffer", UINT, PTR)
            self.ole.CoInitializeEx(None, 0)
            self.startup(0x00020070, 0)
        except (OSError, AttributeError) as e:        # editions of Windows without media features
            raise Unavailable(str(e)) from None


def api():
    global _api
    if _api is None:
        _api = _Api()
    return _api


def _outputs():
    """(adapter, output, description) of every monitor in use. The caller releases both."""
    factory = Com()
    api().factory(byref(IID_FACTORY1), byref(factory.p))
    i = 0
    while True:
        adapter = Com()
        if factory.raw(12, (UINT, PTR), i, byref(adapter.p)) < 0:
            break
        i += 1
        j = 0
        while True:
            out = Com()
            if adapter.raw(7, (UINT, PTR), j, byref(out.p)) < 0:
                break
            j += 1
            d = OUTPUT_DESC()
            out.call(7, (PTR,), byref(d))
            if d.attached:
                adapter.raw(1, ())
                yield Com(adapter.p.value), out, d
            else:
                out.release()
        adapter.release()
    factory.release()


class Screen:
    """One monitor, duplicated in video memory."""

    def __init__(self, left=0, top=0):
        self.device = self.context = self.dup = self.output1 = self.kept = None
        chosen = None
        for adapter, out, d in _outputs():
            if chosen is None and (d.rect.left, d.rect.top) == (left, top):
                chosen = adapter, out, d
            else:
                adapter.release()
                out.release()
        if chosen is None:
            raise Unavailable("monitor not found")
        adapter, out, d = chosen
        self.left, self.top = d.rect.left, d.rect.top
        if d.rotation > 1:
            raise Unavailable("rotated screen")
        device, context = Com(), Com()
        try:
            api().device(adapter.p, 0, None, 0x20 | 0x800, None, 0, 7, byref(device.p), None, byref(context.p))
            self.device, self.context = device, context
            m = context.query(IID_MULTITHREAD)          # the encoder uses the device from its own threads
            m.raw(5, (wintypes.BOOL,), 1)
            m.release()
            self.output1 = out.query(IID_OUTPUT1)
        except ComError as e:
            raise Unavailable(str(e)) from None
        finally:
            adapter.release()
            out.release()
        self.duplicate()

    def duplicate(self):
        if self.dup:
            self.dup.release()
        self.dup = Com()
        self.seen = False            # Windows may first report only the pointer, with no picture yet
        try:
            self.output1.call(22, (PTR, PTR), self.device.p, byref(self.dup.p))
        except ComError as e:
            self.dup = None
            # 5: not while locked. 887A0026/28: mid switch. 887A0022: too many apps are doing this.
            if e.hr in (0x80070005, ACCESS_LOST, 0x887A0028, 0x887A0022):
                raise Lost(str(e)) from None
            raise Unavailable(str(e)) from None
        desc = (UINT * 9)()
        self.dup.raw(7, (PTR,), desc)
        size = desc[0], desc[1]
        if self.kept:
            if size == self.size:
                return                      # taken up again: an encoder may be reading from the old one
            self.kept.release()
        self.size = size
        self.kept = self.texture(*self.size, FORMAT_BGRA, 0x20 | 0x8)

    def texture(self, w, h, fmt, bind):
        t = Com()
        self.device.call(5, (PTR, PTR, PTR), (UINT * 11)(w, h, 1, 1, fmt, 1, 0, 0, bind, 0, 0), None, byref(t.p))
        return t

    def rest(self):
        """Stops watching without giving anything up. The next wait() starts with a whole picture."""
        if self.dup:
            self.dup.release()
        self.dup = None

    def wait(self, ms):
        """(picture changed, pointer moved). The newest picture is then in self.kept."""
        if self.dup is None:
            size = self.size
            self.duplicate()
            if self.size != size:
                raise Lost("the screen changed size")
        info, res = FRAME_INFO(), Com()
        hr = self.dup.raw(8, (UINT, PTR, PTR), ms, byref(info), byref(res.p)) & 0xFFFFFFFF
        if hr == WAIT_TIMEOUT:
            return False, False
        if hr & 0x80000000:
            self.dup.release()
            self.dup = None
            raise Lost(f"0x{hr:08X}")
        try:
            if info.present:
                tex = res.query(IID_TEXTURE2D)
                self.context.raw(47, (PTR, PTR), self.kept.p, tex.p)
                tex.release()
                self.seen = True
            return bool(info.present), bool(info.mouse)
        finally:
            res.release()
            self.dup.raw(14, ())

    def close(self):
        for c in (self.dup, self.kept, self.output1, self.context, self.device):
            if c:
                c.release()
        self.dup = self.kept = self.output1 = self.context = self.device = None


class Encoder:
    """Scales and compresses what is in screen.kept. One picture in, one out, with nothing held back."""

    RING = 4
    CEILING = 40_000_000        # what the encoder is built for; it can go below this at will, but not above
    FLOOR = 600_000             # below this Intel's encoder fails at some sizes; fewer pictures do the rest
    fixed = False               # this laptop's encoder keeps the rate it started with

    def __init__(self, screen, width, fps, bitrate):
        self.screen, self.fps = screen, fps
        sw, sh = screen.size
        w = self.asked = min(width, sw)
        self.built = bitrate         # the rate it was made for
        self.live = True             # whether it takes a new rate while running
        self.size = w & ~1, max(2, round(sh * w / sw)) & ~1
        self._own = []
        self._started = time.perf_counter()
        self._want = 0               # pictures the encoder is ready to take
        self._n = 0
        self.head = b""
        self.name = ""
        try:
            self._scaler()
            if not Encoder.fixed:
                # Raising a rate past what it was built with makes Intel's encoder start over with a poor
                # whole picture, seen as pulsing. So it is built for the most and lowered before it begins.
                self._transform(self.CEILING, bitrate)
                if not self.bitrate(bitrate):
                    Encoder.fixed = True
                    self._stop()
            if Encoder.fixed:
                self.live = False
                self._transform(bitrate, bitrate)
        except ComError as e:
            self.close()
            raise Unavailable(str(e)) from None
        except BaseException:
            self.close()
            raise

    def _keep(self, c):
        self._own.append(c)
        return c

    def _scaler(self):
        s = self.screen
        vdev = self._keep(s.device.query(IID_VIDEO_DEVICE))
        self.vctx = self._keep(s.context.query(IID_VIDEO_CONTEXT))
        enum, self.proc, self.view = Com(), Com(), Com()
        desc = (UINT * 10)(0, self.fps, 1, *s.size, self.fps, 1, *self.size, 1)
        vdev.call(10, (PTR, PTR), desc, byref(enum.p))
        self._keep(enum)
        vdev.call(4, (PTR, UINT, PTR), enum.p, 0, byref(self.proc.p))
        self._keep(self.proc)
        vdev.call(8, (PTR, PTR, PTR, PTR), s.kept.p, enum.p, (UINT * 4)(0, 1, 0, 0), byref(self.view.p))
        self._keep(self.view)
        self.targets = []
        for _ in range(self.RING):
            t = self._keep(s.texture(*self.size, FORMAT_NV12, 0x20 | 0x400))
            v = Com()
            vdev.call(9, (PTR, PTR, PTR, PTR), t.p, enum.p, (UINT * 4)(1, 0, 0, 0), byref(v.p))
            self.targets.append((t, self._keep(v)))
        # Full-range RGB in, BT.709 studio range out; and no "enhancement" by the driver.
        self.vctx.raw(28, (PTR, UINT, PTR), self.proc.p, 0, byref(UINT(0)))
        self.vctx.raw(15, (PTR, PTR), self.proc.p, byref(UINT(0x14)))
        self.vctx.raw(37, (PTR, UINT, wintypes.BOOL), self.proc.p, 0, 0)

    def _type(self, sub, bitrate=0):
        t = Com()
        api().media_type(byref(t.p))
        put32 = lambda k, v: t.call(21, (PTR, UINT), byref(k), v)
        put64 = lambda k, a, b: t.call(22, (PTR, c_uint64), byref(k), a << 32 | b)
        t.call(24, (PTR, PTR), byref(MT_MAJOR), byref(VIDEO))
        t.call(24, (PTR, PTR), byref(MT_SUBTYPE), byref(sub))
        put64(MT_SIZE, *self.size)
        put64(MT_RATE, self.fps, 1)
        put64(MT_ASPECT, 1, 1)
        put32(MT_INTERLACE, 2)
        put32(MT_MATRIX, 1)
        put32(MT_RANGE, 2)
        if bitrate:
            put32(MT_BITRATE, bitrate)
            put32(MT_PROFILE, 100)
        return t

    def _transform(self, most, bitrate):
        a = api()
        manager, token = Com(), UINT()
        a.manager(byref(token), byref(manager.p))
        self._keep(manager).call(7, (PTR, UINT), self.screen.device.p, token.value)
        found, n = POINTER(c_void_p)(), UINT()
        # Hardware only, the maker's own order.
        a.enum(CATEGORY_ENCODER, 0x4 | 0x40, byref(TYPE_INFO(VIDEO, NV12)), byref(TYPE_INFO(VIDEO, H264)), byref(found), byref(n))
        makers = [Com(found[i]) for i in range(n.value)]
        a.ole.CoTaskMemFree(found)
        why = "no hardware encoder"
        self.mft = None
        for maker in makers:
            if self.mft is None:
                mft = Com()
                try:
                    maker.call(33, (PTR, PTR), byref(IID_TRANSFORM), byref(mft.p))
                    self._configure(mft, manager, most, bitrate)
                    self.mft = mft
                except ComError as e:       # usually the other graphics chip, which cannot reach this screen
                    why = str(e)
                    mft.release()
            maker.release()
        if self.mft is None:
            raise Unavailable(why)

    def _configure(self, mft, manager, most, bitrate):
        attrs = Com()
        mft.call(8, (PTR,), byref(attrs.p))
        attrs.call(21, (PTR, UINT), byref(ASYNC_UNLOCK), 1)
        attrs.raw(21, (PTR, UINT), byref(LOW_LATENCY), 1)
        attrs.release()
        mft.call(23, (UINT, c_void_p), 2, manager.p)
        codec = mft.query(IID_CODEC_API)
        self.codec = codec
        try:
            for key, value, vt in ((LOW_LATENCY, 0xFFFF, 11), (RATE_CONTROL, 1, 19), (B_FRAMES, 0, 19), (GOP_SIZE, 0x7FFFFFFF, 19)):
                if self._set(key, value, vt) < 0:
                    # Peak-constrained: with a constant rate, Intel's encoder ignores every later change of it.
                    if key is RATE_CONTROL:
                        self._set(key, 0, vt)
                    elif key is GOP_SIZE:
                        self._set(key, self.fps * 60, vt)
            self._set(MEAN_BITRATE, most)
            self._set(MAX_BITRATE, most)
            # What one burst may take, so that no single picture blocks the link for long.
            self._set(BUFFER_SIZE, max(400_000, min(bitrate // 5, 2_000_000)))
            out, inp = self._type(H264, most), self._type(NV12)
            try:
                mft.call(16, (UINT, PTR, UINT), 0, out.p, 0)
                mft.call(15, (UINT, PTR, UINT), 0, inp.p, 0)
            finally:
                out.release()
                inp.release()
            info = OUT_INFO()
            mft.call(7, (UINT, PTR), 0, byref(info))
            self._provides = bool(info.flags & 0x300)
            self._out_size = max(info.size, self.size[0] * self.size[1])
            self.events = mft.query(IID_EVENTS)
            mft.call(23, (UINT, c_void_p), 0x10000000, None)
            mft.call(23, (UINT, c_void_p), 0x10000003, None)
        except ComError:
            codec.release()
            self.codec = None
            raise

    def _set(self, key, value, vt=19):
        v = VARIANT()
        v.vt, v.v = vt, value
        return self.codec.raw(9, (PTR, PTR), byref(key), byref(v))

    def bitrate(self, bps, boost=1):
        """Takes effect from the next picture; nothing restarts. False if this encoder cannot.

        The encoder shares the rate out over its full frame rate. Where fewer pictures are made,
        [boost] is by how much, so that they get all of it.
        """
        self.live = self.live and self._set(MEAN_BITRATE, max(self.FLOOR, min(int(bps * boost), self.CEILING))) == 0    # 1 is also a no
        return self.live

    def _pump(self, seconds, until):
        """Handles the encoder's events until until() is true."""
        end = time.perf_counter() + seconds
        out = []
        while True:
            e = Com()
            hr = self.events.raw(3, (UINT, PTR), 1, byref(e.p)) & 0xFFFFFFFF
            if hr == NO_EVENT:
                if until(out):
                    return out
                if time.perf_counter() > end:
                    raise ComError(0x80004005, "encoder stopped answering")
                time.sleep(0.0005)
                continue
            if hr & 0x80000000:
                raise ComError(hr, "events")
            kind = UINT()
            e.raw(33, (PTR,), byref(kind))
            status = c_int32()
            e.raw(35, (PTR,), byref(status))
            e.release()
            if kind.value == NEED_INPUT:
                self._want += 1
            elif kind.value == HAVE_OUTPUT:
                got = self._take()
                if got:
                    out.append(got)
            elif kind.value == ERROR_EVENT:
                raise ComError(status.value or 0x80004005, "encoder")

    def encode(self, key=False):
        """The H.264 of what is on the screen now, as (data, is a key frame)."""
        self._pump(1.0, lambda _: self._want > 0)
        target, view = self.targets[self._n % self.RING]
        self._n += 1
        stream = STREAM(enable=1, surface=self.view.p)
        self.vctx.call(53, (PTR, PTR, UINT, UINT, PTR), self.proc.p, view.p, 0, 1, byref(stream))
        if key:
            self._set(FORCE_KEY, 1)
        buf, sample = Com(), Com()
        try:
            api().surface_buffer(byref(IID_TEXTURE2D), target.p, 0, 0, byref(buf.p))
            buf.call(6, (UINT,), self.size[0] * self.size[1] * 3 // 2)
            api().sample(byref(sample.p))
            sample.call(42, (PTR,), buf.p)
            sample.call(36, (c_int64,), int((time.perf_counter() - self._started) * 1e7))
            sample.call(38, (c_int64,), 10_000_000 // self.fps)
            self.mft.call(24, (UINT, PTR, UINT), 0, sample.p, 0)
            self._want -= 1
        finally:
            sample.release()
            buf.release()
        data = b"".join(self._pump(1.0, lambda out: out))
        kinds = {t for t, _, _ in nals(data)}
        if 7 in kinds:
            data = tidy_sps(data)
        return data, 5 in kinds

    def _take(self):
        o = OUT_BUFFER()
        mine = None
        if not self._provides:
            mine, mem = Com(), Com()
            api().sample(byref(mine.p))
            api().memory_buffer(self._out_size, byref(mem.p))
            mine.call(42, (PTR,), mem.p)
            mem.release()
            o.sample = mine.p.value
        status = UINT()
        hr = self.mft.raw(25, (UINT, UINT, PTR, PTR), 0, 1, byref(o), byref(status)) & 0xFFFFFFFF
        if o.events:
            Com(o.events).release()
        sample = Com(o.sample)
        if hr == STREAM_CHANGE:             # the encoder settled its own format; accept it
            if sample:
                sample.release()
            t = Com()
            self.mft.call(14, (UINT, UINT, PTR), 0, 0, byref(t.p))
            self.mft.call(16, (UINT, PTR, UINT), 0, t.p, 0)
            t.release()
            return b""
        if hr & 0x80000000:
            if sample:
                sample.release()
            raise ComError(hr, "output")
        buf = Com()
        try:
            sample.call(41, (PTR,), byref(buf.p))
            p, size = c_void_p(), UINT()
            buf.call(3, (PTR, PTR, PTR), byref(p), None, byref(size))
            data = ctypes.string_at(p, size.value)
            buf.raw(4, ())
            return data
        finally:
            buf.release()
            sample.release()

    def _stop(self):
        if getattr(self, "mft", None):
            self.mft.raw(23, (UINT, c_void_p), 0x10000001, None)
            self.mft.raw(23, (UINT, c_void_p), 2, None)
        for c in (getattr(self, "codec", None), getattr(self, "events", None), getattr(self, "mft", None)):
            if c:
                c.release()
        self.codec = self.events = self.mft = None
        self._want = 0

    def close(self):
        self._stop()
        for c in reversed(self._own):
            c.release()
        self._own = []


# ---- the few bits of H.264 that matter here
def nals(data):
    """(type, start of the unit after its start code, end) for each unit."""
    out, i = [], data.find(b"\0\0\1")
    while i >= 0:
        j = data.find(b"\0\0\1", i + 3)
        end = len(data) if j < 0 else (j - 1 if data[j - 1] == 0 else j)
        if i + 3 < len(data):
            out.append((data[i + 3] & 31, i + 3, end))
        i = j
    return out


class _Bits:
    def __init__(self, data):
        self.s = "".join(f"{b:08b}" for b in data)
        self.i = 0

    def u(self, n):
        v = self.s[self.i:self.i + n]
        if len(v) < n:
            raise ValueError("short")
        self.i += n
        return int(v, 2) if n else 0

    def ue(self):
        z = 0
        while self.u(1) == 0:
            z += 1
            if z > 32:
                raise ValueError("bad code")
        return (1 << z) - 1 + self.u(z)

    def se(self):
        v = self.ue()
        return (v + 1) // 2 if v & 1 else -(v // 2)


def _ue(v):
    b = f"{v + 1:b}"
    return "0" * (len(b) - 1) + b


def low_delay_sps(sps: bytes) -> bytes:
    """Says in the stream's own header that pictures are never reordered.

    Without that promise many phones' decoders hold several pictures back, which is
    felt as lag. Returns the unit unchanged if it already says so or has parts not known here.
    """
    raw = sps.replace(b"\0\0\3", b"\0\0")
    b = _Bits(raw)
    try:
        b.u(8)
        profile = b.u(8)
        b.u(16)
        b.ue()
        if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128):
            if b.ue() == 3:
                b.u(1)
            b.ue(), b.ue()
            b.u(1)
            if b.u(1):
                return sps                     # scaling lists: not made by these encoders
        b.ue()
        kind = b.ue()
        if kind == 0:
            b.ue()
        elif kind == 1:
            return sps
        refs = b.ue()
        b.u(1)
        b.ue(), b.ue()
        if b.u(1) == 0:
            b.u(1)
        b.u(1)
        if b.u(1):
            b.ue(), b.ue(), b.ue(), b.ue()
        at = b.i
        tail = "1" + "1" + _ue(2) + _ue(1) + _ue(11) + _ue(11) + _ue(0) + _ue(refs)
        if b.u(1) == 0:
            # No usability section at all: add one that holds only this.
            bits = b.s[:at] + "1" + "0" * 8 + tail
        else:
            if b.u(1) and b.u(8) == 255:
                b.u(32)
            if b.u(1):
                b.u(1)
            if b.u(1):
                b.u(4)
                if b.u(1):
                    b.u(24)
            if b.u(1):
                b.ue(), b.ue()
            if b.u(1):
                b.u(32), b.u(32), b.u(1)
            hrd = 0
            for _ in range(2):
                if b.u(1):
                    hrd = 1
                    n = b.ue() + 1
                    b.u(8)
                    for _ in range(n):
                        b.ue(), b.ue(), b.u(1)
                    b.u(20)
            if hrd:
                b.u(1)
            b.u(1)
            at = b.i
            if b.u(1):
                b.u(1)
                for _ in range(4):
                    b.ue()
                if b.ue() == 0:
                    return sps                 # it already promises
            bits = b.s[:at] + tail
    except ValueError:
        return sps
    bits += "1"
    bits += "0" * (-len(bits) % 8)
    body = int(bits, 2).to_bytes(len(bits) // 8, "big")
    out, zeros = bytearray(), 0
    for x in body:
        if zeros >= 2 and x <= 3:
            out.append(3)
            zeros = 0
        out.append(x)
        zeros = zeros + 1 if x == 0 else 0
    return bytes(out)


def tidy_sps(data: bytes) -> bytes:
    for kind, a, b in nals(data):
        if kind == 7:
            return data[:a] + low_delay_sps(data[a:b]) + data[b:]
    return data


# ---- how much to send
class Flow:
    """Decides how fast to send from how long each picture takes to be acknowledged.

    Pictures pile up in the network before they get lost, so a growing delay is the
    first sign of sending too much. The rate then drops to what actually got through,
    and creeps up again while there is room. Nothing is encoded while too much is under
    way, so what does go out is always the newest picture.
    """

    LOW, HIGH = 250_000, 25_000_000
    ROOM = 0.15                         # seconds of pictures that may be under way beyond what fills the line

    def __init__(self, rate, fps, top=HIGH, clock=time.perf_counter):
        self.rate, self.fps, self.top, self.clock = float(rate), fps, top, clock
        self.out = {}                   # number -> (sent at, bytes)
        self.base = None                # the quickest round trip lately: the link with nothing queued
        self._bases = deque()
        self._got = deque()             # (at, bytes) acknowledged in the last second
        self._late = 0.0
        self._judged = clock()
        self._busy = 0

    def sent(self, n, size):
        self.out[n] = (self.clock(), size)
        self._busy += size

    def acked(self, n):
        now = self.clock()
        for k in [k for k in self.out if k <= n]:
            at, size = self.out.pop(k)
            self._got.append((now, size))
            if k == n:
                took = now - at
                self._bases.append((now, took))
                while self._bases[0][0] < now - 10:
                    self._bases.popleft()
                self.base = min(t for _, t in self._bases)
                self._late = self._late * 0.7 + (took - self.base) * 0.3
        while self._got and self._got[0][0] < now - 1:
            self._got.popleft()

    def clear(self):
        """Whether another picture may go out now."""
        if not self.out:
            return True
        now, base = self.clock(), self.base if self.base is not None else 0.1
        oldest = now - min(t for t, _ in self.out.values())
        if len(self.out) >= 2 + math.ceil(base * self.fps) or oldest >= base + 0.12:
            return False
        return len(self.out) < 2 or sum(s for _, s in self.out.values()) * 8 < self.rate * (base + self.ROOM)

    def gap(self):
        """Seconds from one picture to the next. The encoder does not go below Encoder.FLOOR, so on a slower line
        there have to be fewer pictures: sent at full pace they only wait in the network, and all is seen late."""
        return max(1.0, Encoder.FLOOR / self.rate) / self.fps

    def slower(self, rate):
        """The line is known to carry no more than about this from now on. It may still find that it does."""
        self.rate = min(self.rate, max(self.LOW, float(rate)))

    def judge(self):
        """The new rate when it should change, else None. Call it often."""
        now = self.clock()
        if now - self._judged < 0.25:
            return None
        span, self._judged = now - self._judged, now
        used, self._busy = self._busy * 8 / span, 0
        stuck = max((now - t for t, _ in self.out.values()), default=0) - (self.base or 0.1)
        late = max(self._late, stuck)
        old = self.rate
        if late > 0.07:
            through = sum(s for _, s in self._got) * 8
            self.rate = max(self.LOW, min(self.rate * 0.75, max(through * 0.9, self.rate * 0.4)))
            self._late *= 0.5               # judged once; give the new rate a chance to show
        elif late < 0.045 and used > self.rate * 0.4:
            self.rate = min(self.top, self.rate * 1.1 + 50_000)
        return self.rate if abs(self.rate - old) > old * 0.02 else None


def fitting(rate, want, now=None):
    """The width that still looks good at this rate. Changes late rather than flicker between two.

    Text suffers far more from being shrunk than from a low rate, so only a really poor link gets less.
    """
    steps = [(900_000, 1 << 16), (450_000, 1280), (0, 960)]
    best = next(w for r, w in steps if rate >= r)
    if now is not None and min(best, want) > now:
        best = next(w for r, w in steps if rate >= r * 1.5)
        best = max(best, now)
    return min(best, want)


class Side:
    """fitting(), held still: every new width is a whole new picture, which on a slow line is itself what jams it."""

    def __init__(self, down=1.5, up=4.0, clock=time.perf_counter):
        self.down, self.up, self.clock = down, up, clock
        self.now = self.want = self.other = None
        self.since = 0.0

    def pick(self, rate, want):
        if self.now is None or want != self.want:
            self.want, self.now, self.other = want, fitting(rate, want), None
            return self.now
        to = fitting(rate, want, self.now)
        if to == self.now:
            self.other = None
        elif self.other is None or (to < self.now) != (self.other < self.now):
            self.other, self.since = to, self.clock()
        elif self.clock() - self.since >= (self.down if to < self.now else self.up):
            self.now, self.other = to, None
        return self.now


# ---- the process that does it
HEAD = struct.Struct(">BBIHHHHB")          # kind, flags, number, pointer x, y, width, height, monitors
KIND = 0x11
KEY, JPEG, POINTER_ONLY, ALIVE = 1, 2, 4, 8

# The pointer's shape, in the unused width of a POINTER_ONLY message: the number Windows gives its own cursors
# (arrow, text, wait, cross, up, five sizes, no, hand, working, help), 1 for a program's own. Phones ignore it.
SHAPES = (32512, 32513, 32514, 32515, 32516, 32642, 32643, 32644, 32645, 32646, 32648, 32649, 32650, 32651)
OWN_SHAPE = 1


class CURSORINFO(ctypes.Structure):
    _fields_ = [("size", UINT), ("flags", UINT), ("cursor", c_void_p), ("at", wintypes.POINT)]


_cursors = {}


def pointer_shape():
    """One of SHAPES, or OWN_SHAPE when it is none of them or cannot be told."""
    u = ctypes.windll.user32
    if not _cursors:
        load = ctypes.WINFUNCTYPE(c_void_p, c_void_p, c_void_p)(("LoadCursorW", u))
        for n in SHAPES:
            _cursors.setdefault(load(None, n), n)
        _cursors.pop(None, None)
    info = CURSORINFO(ctypes.sizeof(CURSORINFO))
    if not u.GetCursorInfo(byref(info)) or not info.cursor:
        return OWN_SHAPE
    return _cursors.get(info.cursor, OWN_SHAPE)


def worker(conn):
    """Runs on its own, so that neither a driver fault nor the work here can touch the pointer.

    Takes ("start", options), ("ack", n), ("view", options), ("slower", rate), ("key",), ("pause", mark) and ("resume",).
    Gives ready-made messages as bytes starting with KIND, or pickled tuples: ("ready",), ("lost",),
    ("paused", mark), ("none", why).
    """
    from .winput import full_speed, set_dpi_aware
    set_dpi_aware()
    full_speed()
    try:
        try:
            api()                           # so the libraries are loaded by the time somebody looks
            from . import screen            # noqa: F401
        except OSError:
            pass
        _Worker(conn).run()
    except (Unavailable, OSError, EOFError) as e:
        try:
            conn.send(("none", str(e)))
        except OSError:
            pass


class _Worker:
    SETTLE_AFTER = 0.12     # this long without a change, and the picture gets sharpened
    SETTLE_EVERY = 1 / 15
    SETTLE_MOST = 45        # pictures; by then there is nothing left to gain

    def __init__(self, conn):
        self.conn = conn
        self.o = {"monitor": 0}
        self.flow = self.side = None
        self.screen = self.enc = None
        self.number = 0
        self.dirty = False              # something to send that has not been sent
        self.changed_at = self.sent_at = 0.0
        self.settled = 0                # pictures sent since the last change
        self.boost = 1
        self.broke = []                 # when the encoder failed lately
        self.fresh = False              # the phone has nothing to build on: the next picture must stand alone
        self.paused = True
        self.lost = False
        self.ready = False
        self.where = None
        self.shape = 0                  # the pointer's shape as last told

    def run(self):
        try:
            while True:
                while self.conn.poll(None if self.paused else 0):
                    self.told(self.conn.recv())
                if self.paused:
                    continue
                try:
                    self.look()
                except Lost:
                    self.drop()
                    if not self.lost:
                        self.lost = True
                        self.conn.send(("lost",))
                    self.conn.poll(0.4)
                    continue
                if not self.screen.seen:
                    continue
                self.encoder()
                now = time.perf_counter()
                gap = self.flow.gap() * 0.9
                due = self.dirty and now - self.sent_at >= gap
                if (due or self.settling(now) and now - self.sent_at >= max(self.SETTLE_EVERY, gap)) and self.flow.clear():
                    self.picture(now)
                else:
                    self.pointer()
        finally:
            self.drop()

    def settling(self, now):
        return not self.dirty and self.settled < self.SETTLE_MOST and now - self.changed_at >= self.SETTLE_AFTER

    def told(self, m):
        if m[0] == "start":
            self.view(m[1])
            self.flow, self.side = Flow(self.o["rate"], self.o["fps"], self.o["top"]), Side()
            self.number = 0
            self.ready = self.lost = False
            self.begin()
        elif m[0] == "ack":
            self.flow.acked(m[1])
        elif m[0] == "view":
            self.view(m[1])
            self.flow.top = self.o["top"]
            self.flow.rate = min(self.flow.rate, self.flow.top)
            self.settled = 0
        elif m[0] == "slower":
            if self.flow:
                self.flow.slower(m[1])
        elif m[0] == "key":                 # the phone starts over
            self.flow.out.clear()
            self.fresh = True
        elif m[0] == "resume" and self.flow:
            self.flow.out.clear()
            self.lost = False               # said again if it still is
            self.begin()
        elif m[0] == "pause":
            # Everything stays ready, but Windows is no longer asked for pictures.
            self.paused = True
            if self.screen:
                self.screen.rest()
            self.conn.send(("paused", m[1]))

    def begin(self):
        self.paused, self.fresh, self.where, self.shape = False, True, None, 0

    def view(self, o):
        other = o.get("monitor", self.o["monitor"]) != self.o["monitor"]
        fps = self.o.get("fps")
        self.o.update(o)
        if other or fps != self.o.get("fps"):
            self.drop()

    def drop(self):
        if self.enc:
            self.enc.close()
        if self.screen:
            self.screen.close()
        self.enc = self.screen = None

    def look(self):
        """Waits for something to happen on the screen, but not past the moment something is due."""
        if self.screen is None:
            from .screen import monitors
            self.mons = monitors()
            self.mon = self.mons[min(max(self.o["monitor"], 0), len(self.mons) - 1)]
            self.screen = Screen(self.mon["left"], self.mon["top"])
        now = time.perf_counter()
        if self.dirty:                       # held back by the frame rate or by a full link
            ms = 2
        elif self.settled < self.SETTLE_MOST:
            ms = 12
        else:
            ms = 50
        changed, _ = self.screen.wait(ms if self.enc else 250)
        self.lost = False
        if changed:
            self.dirty, self.changed_at, self.settled = True, time.perf_counter(), 0

    def encoder(self):
        rate = self.flow.judge()
        e = self.enc
        want = min(self.o["width"], self.screen.size[0])
        # "Sharper picture" keeps every pixel; a slow link then gets fewer pictures instead of smaller ones.
        width = want if self.o.get("sharp") else self.side.pick(self.flow.rate, want)
        now = time.perf_counter()
        boost = 1
        if e and self.settling(now):
            boost = max(1, round(self.o["fps"] * self.SETTLE_EVERY))
        off = e and not e.live and not 0.6 < self.flow.rate / e.built < 1.7       # it has to be made anew to change
        if e is None or width != e.asked or off:
            if e:
                e.close()
                self.enc = None
            self.enc = Encoder(self.screen, width, self.o["fps"], int(self.flow.rate))
            self.boost = 1
            self.dirty, self.changed_at, self.settled = True, now, 0
        elif rate or boost != self.boost:
            self.boost = boost
            e.bitrate(self.flow.rate, boost)
        if not self.ready:
            self.ready = True
            self.conn.send(("ready",))
        if self.fresh:
            self.dirty = True

    def at(self):
        from .winput import cursor_pos
        pos = cursor_pos()
        if pos:
            x = (pos[0] - self.mon["left"]) * 65535 // max(self.mon["width"] - 1, 1)
            y = (pos[1] - self.mon["top"]) * 65535 // max(self.mon["height"] - 1, 1)
            if 0 <= x <= 65535 and 0 <= y <= 65535:
                return x, y
        return 65535, 65535

    def picture(self, now):
        if not self.dirty:
            self.settled += 1
        try:
            data, key = self.enc.encode(self.fresh)
        except ComError as e:
            # A driver hiccup or a graphics reset: start over, unless that keeps happening.
            self.broke = [t for t in self.broke if now - t < 10] + [now]
            if len(self.broke) > 3:
                raise Unavailable(str(e)) from None
            self.drop()
            self.fresh = True
            return
        self.dirty, self.sent_at = False, now
        if not data:
            return
        if self.fresh and not key and self.enc._n > 1:          # an encoder that does not take the hint
            self.enc.close()
            self.enc = None
            return
        self.fresh = False
        self.number += 1
        self.where = self.at()
        self.flow.sent(self.number, len(data))
        self.conn.send_bytes(HEAD.pack(KIND, KEY if key else 0, self.number, *self.where, *self.enc.size, min(len(self.mons), 255)) + data)

    def pointer(self):
        at, shape = self.at(), pointer_shape()
        if at != self.where or shape != self.shape:
            self.where, self.shape = at, shape
            self.conn.send_bytes(HEAD.pack(KIND, POINTER_ONLY, 0, *at, shape, 0, min(len(self.mons), 255)))


class Stream:
    """The worker, from the server's side."""

    def __init__(self, options=None):
        import multiprocessing as mp
        self.conn, child = mp.Pipe()
        self.proc = mp.get_context("spawn").Process(target=worker, args=(child,), daemon=True)
        self.proc.start()
        child.close()
        if options:
            self.start(options)

    def start(self, options):
        self.send("start", options)

    def rest(self):
        """Stops it for later use, with nothing left in between. False if it does not answer."""
        self.send("pause", "end")
        end = time.perf_counter() + 1.5
        while (left := end - time.perf_counter()) > 0:
            got = self.get(left)
            if got == ("paused", "end"):
                return True
            if got is None or got[0] == "none":
                break
        return False

    def send(self, *m):
        try:
            self.conn.send(m)
        except OSError:
            pass

    def get(self, seconds):
        """Bytes for the phone, a tuple, or None after that long. ("none", why) once it ended."""
        try:
            if not self.conn.poll(seconds):
                return None
            d = self.conn.recv_bytes()
        except (OSError, EOFError):
            return "none", "stopped"
        if d[:1] == bytes([KIND]):
            return d
        import pickle
        return pickle.loads(d)

    def close(self):
        self.proc.kill()
        self.conn.close()
