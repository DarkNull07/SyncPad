"""Reaching this laptop from another network.

A paired phone that is not on the same network dials this laptop by its iroh
endpoint id. iroh finds the laptop, punches a direct UDP path through both
routers when it can and falls back to a relay when it cannot, and keeps trying
to go direct. Each connection is checked against the phones paired here and is
then bridged into the ordinary server on loopback: its streams become TCP
connections and its datagrams become UDP packets. So everything the phone sends
is still SyncPad's own encrypted protocol, end to end, inside iroh's.

The bridge connects from 127.0.0.2, which is how the server tells these phones apart.
"""
import asyncio
import socket
import threading
import time

ALPN = b"syncpad/1"
PAIR_ALPN = b"syncpad-pair/1"       # the short-lived meeting point of two laptops that pair by a typed code
FROM = "127.0.0.2"          # source address of bridged connections, so the server can say "Internet"
PRIORITY = {1: 10, 2: 0, 3: -10, 4: 10, 5: -10, 6: 0}   # control, screen, file, laptop link, its bulk stream, the phone's screen: higher goes first


def meeting_key(code: str) -> bytes:
    """The iroh key both laptops get from a pairing code: one listens with it, the other dials its public id.
    scrypt, so that nobody can work back from that id to the code while it is good."""
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=b"syncpad-pair/1 meeting point", length=32, n=2 ** 16, r=8, p=1).derive(code.encode())


def meeting_id(key: bytes) -> str:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    return Ed25519PrivateKey.from_private_bytes(key).public_key().public_bytes_raw().hex()


# What a public relay passes for sure, bits a second. They are free and slow each connection down (0.4 Mbit/s measured
# in December 2026) by letting the rest wait: whatever is sent beyond it is seen seconds late.
RELAY_RATE = 400_000


class Pace:
    """Files and clipboard on a relay: only as fast as nothing has to wait. A relay queues seconds of data, and what
    is in that queue delays everything behind it, the pointer too, so priorities here alone do not help. On a direct
    path it does nothing."""

    PIECE, LOW = 4096, 80_000
    LATE = 0.12                      # seconds over the best round trip

    def __init__(self, conn, clock=time.monotonic):
        self.conn, self.clock = conn, clock
        self.rate, self.base = RELAY_RATE * 0.75, None
        self.free = self.judged = 0.0

    def due(self, n):
        """Seconds to wait before the next piece, after one of n bytes. None: not on a relay."""
        kind, rtt = route_of(self.conn)
        if kind != "relay":
            self.base = None
            return None
        now = self.clock()
        if rtt > 0:
            rtt /= 1000
            self.base = rtt if self.base is None else min(self.base, rtt)
            if now - self.judged > max(0.1, rtt):
                late = rtt > self.base + self.LATE
                self.rate = max(self.LOW, self.rate * 0.7) if late else self.rate * 1.05
                self.judged = now + 0.5 * late          # what is queued has to drain before that shows
        self.free = max(self.free, now) + n * 8 / self.rate
        return self.free - now

    async def send(self, stream, data):
        at = 0
        while at < len(data):
            wait = self.due(min(self.PIECE, len(data) - at))
            if wait is None:
                await stream.write_all(data[at:] if at else data)
                return
            await stream.write_all(data[at:at + self.PIECE])
            at += self.PIECE
            await asyncio.sleep(wait)


# ---- which relay
# Without a direct path everything goes through the relay the reached laptop calls home, there and back. iroh picks that
# home itself, and from India it took one in the USA in six starts of six, with one in Singapore five times nearer:
# 600 ms instead of 120. So the relays are timed here, and iroh gets only the nearest.
def relay_urls() -> list:
    from iroh import iroh_ffi as f
    return [str(u) for u in f.RelayMode.default_mode().relay_map().urls()]


def relay_time(url: str, tries=3, timeout=2.5):
    """Seconds for one round trip to a relay, or None. Timed on the TLS greeting: a mobile network may answer
    the TCP one itself, and then all of them look equally near."""
    import ssl
    from urllib.parse import urlsplit
    u = urlsplit(url)
    host, port, best = (u.hostname or "").rstrip("."), u.port or 443, None
    context = ssl.create_default_context()
    for _ in range(tries):
        try:
            with socket.create_connection((host, port), timeout) as raw:
                raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                with context.wrap_socket(raw, server_hostname=host, do_handshake_on_connect=False) as s:
                    t = time.perf_counter()
                    s.do_handshake()
                    t = time.perf_counter() - t
        except (OSError, ValueError):
            if best is None:
                return None
            continue
        best = t if best is None else min(best, t)
    return best


def relay_times(urls) -> dict:
    """url -> seconds, of those that answer. All at once, so it takes as long as the slowest."""
    from concurrent.futures import ThreadPoolExecutor
    if not urls:
        return {}
    with ThreadPoolExecutor(len(urls), "syncpad-relay") as pool:
        return {u: t for u, t in zip(urls, pool.map(relay_time, urls)) if t is not None}


def pick_relay(times: dict, now=None):
    """The relay to use. The one in use stays unless another is clearly nearer: a change costs a moment."""
    if not times:
        return now
    best = min(times, key=times.get)
    return now if now in times and times[now] < times[best] * 1.5 + 0.02 else best


def route_of(conn):
    """('direct' or 'relay', rtt ms) of a connection."""
    try:
        for p in conn.paths():
            if p.is_selected:
                return ("relay" if p.is_relay else "direct", int(p.rtt_ms))
    except Exception:
        pass
    return ("relay", -1)


def available() -> bool:
    try:
        import iroh  # noqa: F401
        return True
    except Exception:       # missing, or its library failed to load
        return False


class Remote:
    def __init__(self, config, port, on_change=lambda: None):
        self.config, self.port, self.on_change = config, port, on_change
        self.id = ""                 # this laptop's endpoint id, once bound
        self.online = False
        self.error = ""
        self.links = {}              # stable id -> Link, for the window
        self.on_ready = lambda id_: None
        self._loop = None
        self._ep = None
        self.dials = {}              # remote id -> Dial, laptops this one reaches over the internet
        self._thread = None
        self.relay = None            # the relay this laptop calls home; None: iroh picks among all
        self._look = None            # set when the network changed: another relay may be nearer now

    # ---- lifecycle, from any thread
    def start(self):
        if self._thread or not available():
            return self
        self._thread = threading.Thread(target=self._run, daemon=True, name="syncpad-remote")
        self._thread.start()
        return self

    def stop(self):
        loop, ep, t = self._loop, self._ep, self._thread
        self._thread = None
        if not loop or loop.is_closed():
            return
        for link in list(self.links.values()):
            link.close()
        for d in list(self.dials.values()):
            d.close()
        try:
            if ep:
                asyncio.run_coroutine_threadsafe(ep.close(), loop).result(3)   # ends the accept loop, and so the thread
            else:
                loop.call_soon_threadsafe(loop.stop)
        except Exception:
            pass
        if t:
            t.join(3)

    def net_changed(self):
        """This laptop is on another network now. From any thread."""
        loop, look = self._loop, self._look
        if look is not None and loop and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(look.set)
            except RuntimeError:
                pass

    def options(self, **more):
        """How an endpoint here is made: with the nearest relay, if one is known."""
        from iroh import iroh_ffi as f
        if self.relay:
            more["relay_mode"] = f.RelayMode.custom_from_urls([self.relay])
        return f.EndpointOptions(preset=f.preset_n0(), **more)

    def dial(self, remote_id: str, timeout=12.0):
        """Another laptop by its endpoint id, as loopback ports its link session can use:
        (host, tcp port, udp port), or None while that laptop can't be reached."""
        loop, ep = self._loop, self._ep
        if not loop or not ep or loop.is_closed():
            return None
        d = self.dials.get(remote_id)
        if d is None or d.closed:
            d = self.dials[remote_id] = Dial(self, remote_id)
        try:
            if not asyncio.run_coroutine_threadsafe(d.ready(), loop).result(timeout):
                return None
        except Exception:
            return None
        return ("127.0.0.1", d.tcp_port, d.udp_port)

    # ---- two laptops that only share a code
    def meet(self, code: str, timeout=15.0):
        """Listens at the code's meeting point. Returns a Meeting once others can find it, or None.
        close() it when the code is used, cancelled or too old."""
        loop = self._loop
        if not loop or not self._ep or loop.is_closed():
            return None
        m = Meeting(self, meeting_key(code))
        try:
            if asyncio.run_coroutine_threadsafe(m.open(), loop).result(timeout):
                return m
        except Exception:
            pass
        m.close()
        return None

    def find(self, code: str, cancel=None, timeout=25.0):
        """The laptop showing this code, as a Dial whose tcp_port reaches its pairing, or None."""
        loop = self._loop
        if not loop or not self._ep or loop.is_closed():
            return None
        rid, end = meeting_id(meeting_key(code)), time.time() + timeout
        while time.time() < end and not (cancel is not None and cancel.is_set()):
            d = Dial(self, rid, PAIR_ALPN)
            try:
                if asyncio.run_coroutine_threadsafe(d.ready(), loop).result(12):
                    return d
            except Exception:
                d.close()
            time.sleep(0.7)
        return None

    def drop(self, remote_id: str):
        """Close a phone's connection, for example after it was forgotten."""
        for link in list(self.links.values()):
            if link.peer == remote_id:
                link.close()

    def paths(self):
        """(phone id, 'direct' or 'relay', rtt ms) for each live connection."""
        out = []
        for link in list(self.links.values()):
            out.append((link.peer, *link.route()))
        return out

    def relayed(self, remote_id: str) -> bool:
        """Whether what goes to that device through the internet takes a relay right now."""
        conns = [x.conn for x in list(self.links.values()) if x.peer == remote_id and not x.closed]
        conns += [x.conn for x in list(self.dials.values()) if x.rid == remote_id and x.conn is not None and not x.closed]
        return bool(conns) and all(route_of(c)[0] == "relay" for c in conns)

    # ---- the iroh side
    def _run(self):
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._serve())
        except Exception as e:      # the network side must never take the app down
            self.error = str(e)[:200]
            self.online = False
            self.on_change()
        finally:
            # Let iroh finish its callbacks before the loop goes, or they land on a closed loop.
            try:
                tasks = [t for t in asyncio.all_tasks(loop) if not t.done()]
                for t in tasks:
                    t.cancel()
                loop.run_until_complete(asyncio.gather(*tasks, asyncio.sleep(0.3), return_exceptions=True))
                loop.close()
            except Exception:
                pass

    async def _serve(self):
        from iroh import iroh_ffi as f
        f.uniffi_set_event_loop(asyncio.get_running_loop())
        self._look = asyncio.Event()
        self.relay = await self._nearest()
        ep = await f.Endpoint.bind(self.options(alpns=[ALPN], secret_key=self.config.remote_secret()))
        self._ep = ep
        self.id = str(ep.id())
        self.config.remote_id = self.id
        self.on_ready(self.id)
        self.on_change()
        asyncio.get_running_loop().create_task(self._come_online(ep))
        asyncio.get_running_loop().create_task(self._stay_near(ep))
        while True:
            inc = await ep.accept_next()
            if inc is None:
                return
            asyncio.get_running_loop().create_task(self._take(inc))

    async def _come_online(self, ep):
        try:
            try:
                await asyncio.wait_for(ep.online(), 12 if self.relay else 30)
            except asyncio.TimeoutError:
                if not self.relay:
                    raise
                await self._use(ep, None)            # it answers, but does not take us: any of them will do
                await asyncio.wait_for(ep.online(), 30)
            self.online = True
        except Exception:
            self.online = False
        self.on_change()

    async def _nearest(self):
        try:
            loop = asyncio.get_running_loop()
            return pick_relay(await loop.run_in_executor(None, relay_times, relay_urls()), self.relay)
        except Exception:                            # iroh's own choice still works
            return None

    async def _use(self, ep, url):
        """Makes a relay the home, or gives iroh the choice among all (None). Direct paths do not notice."""
        from iroh import iroh_ffi as f
        old = [self.relay] if self.relay else relay_urls()
        new = [url] if url else relay_urls()
        for u in new:
            if u not in old or not self.relay:
                await ep.insert_relay(f.RelayConfig(url=u))
        self.relay = url
        await asyncio.sleep(3)                       # the new one first, so that nobody finds this laptop gone
        for u in old:
            if u not in new:
                await ep.remove_relay(u)

    async def _stay_near(self, ep):
        """Another network, a VPN, a relay that is gone: looks again, but never moves under a connection that works."""
        while not ep.is_closed():
            try:
                await asyncio.wait_for(self._look.wait(), 1800 if self.relay else 60)
                await asyncio.sleep(4)               # networks come and go in bursts
            except asyncio.TimeoutError:
                pass
            self._look.clear()
            try:
                times = await asyncio.get_running_loop().run_in_executor(None, relay_times, relay_urls())
                to = pick_relay(times, self.relay)
                if to == self.relay:
                    continue
                if self.relay in times and self._relayed():
                    asyncio.get_running_loop().call_later(120, self._look.set)
                    continue
                await self._use(ep, to)
                if not self.online:
                    asyncio.get_running_loop().create_task(self._come_online(ep))
            except Exception:
                continue

    def _relayed(self):
        """Whether somebody is connected through a relay right now."""
        conns = [x.conn for x in [*self.links.values(), *self.dials.values()] if x.conn is not None and not x.closed]
        return any(route_of(c)[0] == "relay" for c in conns)

    async def _take(self, inc):
        try:
            conn = await (await inc.accept()).connect()
        except Exception:
            return
        peer = str(conn.remote_id())
        if not self.config.remote_allowed(peer):
            # A phone that scanned the code elsewhere has not told us its id yet. It may come in,
            # but only to pair with the live code, and only a couple at a time.
            if not self.config.settings.get("remote", True) or sum(not x.trusted() for x in self.links.values()) >= 2:
                conn.close(1, b"not paired")
                return
        link = Link(self, conn, peer)
        self.links[conn.stable_id()] = link
        self.on_change()
        try:
            await link.run()
        finally:
            self.links.pop(conn.stable_id(), None)
            self.on_change()


class Link:
    """One phone's connection: datagrams to one UDP socket, each stream to its own TCP connection."""

    def __init__(self, remote, conn, peer):
        self.remote, self.conn, self.peer = remote, conn, peer
        self.pace = Pace(conn)
        self.closed = False
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind((FROM, 0))
        self.udp.connect(("127.0.0.1", remote.port))
        self.udp.settimeout(1)
        self.socks = set()
        self.born = time.time()

    def trusted(self):
        return self.remote.config.remote_allowed(self.peer)

    def may_open(self, head: bytes) -> bool:
        """Which SyncPad connection a stream starts. A stranger may only pair, and has a minute to."""
        if len(head) < 13 or head[:4] != b"SPD1":
            return False
        if self.trusted():
            return True
        c = self.remote.config
        return time.time() - self.born < 60 and head[5:13] == c.pair_id and time.time() < c.pair_until

    def route(self):
        return route_of(self.conn)

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.conn.close(0, b"")
        except Exception:
            pass
        for s in list(self.socks) + [self.udp]:
            try:
                s.close()
            except OSError:
                pass

    async def run(self):
        loop = asyncio.get_running_loop()
        threading.Thread(target=self._udp_back, daemon=True, name="syncpad-remote-udp").start()
        dg = loop.create_task(self._datagrams())
        watch = loop.create_task(self._watch())
        try:
            while not self.closed:
                bi = await self.conn.accept_bi()
                loop.create_task(self._stream(bi))
        except Exception:
            pass
        finally:
            dg.cancel()
            watch.cancel()
            self.close()

    async def _watch(self):
        """A stranger that has not paired within a minute is sent away."""
        while not self.closed:
            await asyncio.sleep(5)
            if not self.trusted() and time.time() - self.born > 60:
                self.close()
                return

    async def _datagrams(self):
        while not self.closed:
            try:
                d = await self.conn.read_datagram()
            except Exception:
                return
            if not self.trusted():
                continue
            try:
                self.udp.send(d)
            except OSError:
                pass

    def _udp_back(self):
        """The server's UDP answers go back as datagrams. A thread, since they are rare and tiny."""
        while not self.closed:
            try:
                d = self.udp.recv(2048)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                self.conn.send_datagram(d)
            except Exception:
                pass

    async def _stream(self, bi):
        loop = asyncio.get_running_loop()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socks.add(s)
        send, recv = bi.send(), bi.recv()
        try:
            head = b""
            while len(head) < 13:
                d = await recv.read(65536)
                if not d:
                    return
                head += d
            if not self.may_open(head):
                return
            # The pointer and keys go first; the screen and files share what is left.
            level = PRIORITY.get(head[4], 0)
            await send.set_priority(level)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.bind((FROM, 0))
            s.setblocking(False)
            await loop.sock_connect(s, ("127.0.0.1", self.remote.port))
            await loop.sock_sendall(s, head)
            back = loop.create_task(self._to_phone(s, send, level < 0))
            try:
                while True:
                    d = await recv.read(65536)
                    if not d:
                        break
                    await loop.sock_sendall(s, d)
            except Exception:
                pass
            try:
                s.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            await back
        except Exception:
            pass
        finally:
            self.socks.discard(s)
            s.close()
            try:
                await send.finish()
            except Exception:
                pass

    async def _to_phone(self, s, send, gives_way=False):
        loop = asyncio.get_running_loop()
        try:
            while True:
                d = await loop.sock_recv(s, 65536)
                if not d:
                    break
                if gives_way:
                    await self.pace.send(send, d)
                else:
                    await send.write_all(d)
        except Exception:
            pass
        try:
            await send.finish()
        except Exception:
            pass


class PairLink(Link):
    """Someone who came to the meeting point: may do the typed-code exchange and nothing else."""

    def trusted(self):
        return False

    def may_open(self, head: bytes) -> bool:
        from .linkpair import MODE_CODE
        return head[:4] == b"SPDP" and head[5] == MODE_CODE


class Meeting:
    """The laptop that shows a code waits here: a second iroh endpoint, with the key the code gives."""

    MOST = 3                         # visitors at a time

    def __init__(self, remote, key):
        self.remote, self.key = remote, key
        self.ep = None
        self.closed = False
        self.links = set()

    async def open(self) -> bool:
        from iroh import iroh_ffi as f
        ep = await f.Endpoint.bind(self.remote.options(alpns=[PAIR_ALPN], secret_key=self.key))
        self.ep = ep
        if self.closed:
            await ep.close()
            return False
        # Only once it is online can others look it up; asking earlier makes their "not found" stick for a while.
        await asyncio.wait_for(ep.online(), 14)
        asyncio.get_running_loop().create_task(self._serve(ep))
        return True

    async def _serve(self, ep):
        try:
            while not self.closed:
                inc = await ep.accept_next()
                if inc is None:
                    return
                asyncio.get_running_loop().create_task(self._take(inc))
        except Exception:
            pass

    async def _take(self, inc):
        try:
            conn = await (await inc.accept()).connect()
        except Exception:
            return
        if self.closed or len(self.links) >= self.MOST:
            conn.close(1, b"busy")
            return
        link = PairLink(self.remote, conn, str(conn.remote_id()))
        self.links.add(link)
        try:
            await link.run()
        finally:
            self.links.discard(link)

    def close(self):
        if self.closed:
            return
        self.closed = True
        loop = self.remote._loop
        if not loop or loop.is_closed():
            return

        async def end():
            for link in list(self.links):
                link.close()
            if self.ep:
                try:
                    await self.ep.close()
                except Exception:
                    pass
        asyncio.run_coroutine_threadsafe(end(), loop)


class Dial:
    """The outgoing side, for laptops: a loopback TCP listener whose every connection becomes a
    stream to the other laptop, and a loopback UDP socket whose packets become datagrams.
    The link session inside is SyncPad's own encrypted protocol, as on a LAN."""

    def __init__(self, remote, rid, alpn=ALPN):
        self.remote, self.rid, self.alpn = remote, rid, alpn
        self.conn = None
        self.closed = False
        self.tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.tcp.bind(("127.0.0.1", 0))
        self.tcp.listen(4)
        self.tcp.setblocking(False)
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind(("127.0.0.1", 0))
        self.udp.settimeout(1)
        self.tcp_port, self.udp_port = self.tcp.getsockname()[1], self.udp.getsockname()[1]
        self.back = None             # where the local UDP packets came from
        self._lock = None

    async def ready(self) -> bool:
        if self.conn is not None:
            return True
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self.conn is not None:
                return True
            from iroh import iroh_ffi as f
            try:
                addr = f.EndpointAddr(f.EndpointId.from_string(self.rid), None, [])
                self.conn = await self.remote._ep.connect(addr, self.alpn)
                self.pace = Pace(self.conn)
            except Exception:
                self.close()
                return False
            loop = asyncio.get_running_loop()
            loop.create_task(self._accept())
            loop.create_task(self._datagrams())
            threading.Thread(target=self._udp_out, daemon=True, name="syncpad-dial-udp").start()
            return True

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            if self.conn:
                self.conn.close(0, b"")
        except Exception:
            pass
        for s in (self.tcp, self.udp):
            try:
                s.close()
            except OSError:
                pass
        if self.remote.dials.get(self.rid) is self:
            self.remote.dials.pop(self.rid, None)

    async def _accept(self):
        loop = asyncio.get_running_loop()
        try:
            while not self.closed:
                s, _ = await loop.sock_accept(self.tcp)
                loop.create_task(self._stream(s))
        except Exception:
            self.close()

    async def _stream(self, s):
        loop = asyncio.get_running_loop()
        s.setblocking(False)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            bi = await self.conn.open_bi()
            send, recv = bi.send(), bi.recv()

            async def down():
                try:
                    while True:
                        d = await recv.read(65536)
                        if not d:
                            break
                        await loop.sock_sendall(s, d)
                except Exception:
                    pass
                try:
                    s.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
            back = loop.create_task(down())
            try:
                level = None
                while True:
                    d = await loop.sock_recv(s, 65536)
                    if not d:
                        break
                    if level is None:    # the greeting says what the stream carries: files wait for input
                        level = PRIORITY.get(d[4], 0) if len(d) > 4 else 0
                        await send.set_priority(level)
                    if level < 0:
                        await self.pace.send(send, d)
                    else:
                        await send.write_all(d)
            except Exception:
                pass
            try:
                await send.finish()
            except Exception:
                pass
            await back
        except Exception:
            self.close()
        finally:
            s.close()

    async def _datagrams(self):
        while not self.closed:
            try:
                d = await self.conn.read_datagram()
            except Exception:
                self.close()
                return
            if self.back:
                try:
                    self.udp.sendto(d, self.back)
                except OSError:
                    pass

    def _udp_out(self):
        while not self.closed:
            try:
                d, self.back = self.udp.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                self.conn.send_datagram(d)
            except Exception:
                pass


def wait_until(pred, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()
