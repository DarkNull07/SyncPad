package dev.syncpad.app.net

import org.json.JSONArray
import org.json.JSONObject
import java.io.DataInputStream
import java.io.IOException
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.Socket
import java.nio.ByteBuffer
import java.security.SecureRandom
import java.util.concurrent.ExecutorCompletionService
import java.util.concurrent.Executors
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread

enum class Phase { OFF, SEARCHING, CONNECTED }

/** Which way to reach the laptop. Bluetooth mode keeps this link too, for files and the screen. */
enum class Mode(val label: String) { AUTO("Automatic"), USB("USB"), WIFI("Wi-Fi"), BT("Bluetooth") }

data class Status(val phase: Phase, val via: String = "", val rtt: Int = -1, val udp: Boolean = false, val unsteady: Boolean = false)

/** Judges a link by its recent round trips. One slow reply is normal; several in 20 seconds is a pattern. */
class Steadiness(private val slow: Int = 80, private val size: Int = 80, private val enough: Int = 5) {
    private val recent = ArrayDeque<Int>()

    /** Turns on at [enough] slow replies and off again only when nearly clear, so it does not flicker. */
    var unsteady = false
        private set

    fun add(ms: Int): Boolean {
        recent.addLast(ms)
        if (recent.size > size) recent.removeFirst()
        val n = recent.count { it > slow }
        unsteady = if (unsteady) n > 1 else n >= enough
        return unsteady
    }

    /** What the link is usually like just now: the middle of the last few. */
    fun typical(): Int = recent.takeLast(9).sorted().let { if (it.isEmpty()) -1 else it[it.size / 2] }
}

/**
 * The connection to one laptop: finds it, keeps it, and moves to a better
 * transport when one appears. Pure JVM, so the tests run it against the real host.
 */
class Link(
    private val model: String,
    private val bindTcp: (Socket, InetAddress) -> Unit = { _, _ -> },
    private val bindUdp: (DatagramSocket, InetAddress) -> Unit = { _, _ -> },
    private val extraHosts: () -> List<String> = { emptyList() },
    private val discover: Boolean = true,
    private val urgent: () -> Unit = {},
    private val tunnel: Tunnel? = null,
) {
    /** A way to the laptop from another network. See [IrohTunnel]. */
    interface Tunnel {
        /** This phone's id there, empty until known. */
        val id: String
        /** Connects to the laptop with that id; returns the loopback port that reaches it. */
        fun open(laptop: String, timeoutMs: Long): Int?
        fun route(): String?
        fun close()
    }

    /** Off: only nearby ways are used. */
    @Volatile var remote = true
        set(v) { field = v; if (!v) live?.let { if (it.remote) it.close() } }

    @Volatile var onStatus: (Status) -> Unit = {}
    @Volatile var onMessage: (JSONObject) -> Unit = {}
    @Volatile var onIps: (Laptop) -> Unit = {}
    /** Tells this phone from another of the same model, also after a reinstall, so pairing again replaces the old entry. */
    @Volatile var uid = ""
    /** 1: this phone can send its sound with its screen. 0: its Android is too old for that. */
    @Volatile var sound = 1
    /** Every laptop that answered discovery, paired or not; tells which can Link. */
    @Volatile var onBeacon: (Beacon) -> Unit = {}
    /** Whom the laptop is Linked with: (host id, state). */
    @Volatile var onLinkState: (String, LinkState) -> Unit = { _, _ -> }
    /** What the laptop lets this phone do, told with every connection and whenever it changes. */
    @Volatile var onCan: (Can) -> Unit = {}

    /** Sent on every connect, so the laptop always has this phone's options. */
    @Volatile var options: JSONObject = JSONObject().put("t", "opt")
        set(v) { field = v; json(v) }

    /** Changing it drops a link it rules out, and looks again at once. */
    @Volatile var mode = Mode.AUTO
        set(v) {
            field = v
            live?.let { if (!allowed(it.ip)) it.close() }
            nudge()
        }

    private fun allowed(ip: String) = when (mode) {
        Mode.USB -> rank(ip) < 2
        Mode.WIFI -> rank(ip) == 2
        else -> ip != REMOTE || remote
    }

    @Volatile var laptop: Laptop? = null
        private set
    @Volatile var status = Status(Phase.OFF)
        private set
    /** Another number after every reconnect, so a second channel can tell what happened to it. */
    @Volatile var session = 0
        private set
    /** This laptop has a clipboard history to show. */
    @Volatile var hist = false
        private set
    /** This laptop can show notifications beside its Start menu. */
    @Volatile var notes = false
        private set
    @Volatile private var running = false
    @Volatile private var live: Live? = null
    private var loop: Thread? = null
    private val random = SecureRandom()
    private val wake = Object()

    /** Lower is better: the adb cable, then a tethering cable, then the network, then the internet. */
    private fun rank(ip: String) = if (ip == LOOPBACK) 0 else if (ip == REMOTE) 3 else if (cableTo(ip)) 1 else 2

    private class Raw(val socket: Socket, val ip: String, val port: Int, val clientNonce: ByteArray, val hostNonce: ByteArray)

    // ---- lifecycle
    @Synchronized
    fun start(to: Laptop) {
        if (running && laptop?.deviceId == to.deviceId && laptop?.hostId == to.hostId) return
        stop()
        laptop = to
        rests = true
        parked = false
        running = true
        loop = thread(name = "syncpad-link") { run() }
    }

    @Synchronized
    fun stop() {
        running = false
        live?.close()
        synchronized(wake) { wake.notifyAll() }
        loop?.interrupt()
        loop?.join(1500)
        loop = null
        set(Status(Phase.OFF))
    }

    /** Try again at once: the network changed or the app came back. */
    fun nudge() = synchronized(wake) { nudges++; parked = false; wake.notifyAll() }

    // ---- resting: SyncPad is closed and the phone may sleep
    /** This laptop knows how to hold a line to a phone that sleeps. Believed until it has said otherwise. */
    @Volatile var rests = true
        private set
    @Volatile private var quiet = false
    @Volatile private var parked = false
    private var nudges = 0
    /** Waiting for a nudge, so nothing here needs a network. */
    @Volatile var idle = false
        private set
    /** While resting, something has to be done: the phone should stay awake for this many milliseconds. */
    @Volatile var onWork: (Long) -> Unit = {}

    /**
     * With [on] nothing is sent by itself any more. The laptop asks now and then whether this phone is still there, and
     * anything it sends wakes the phone. When the laptop cannot be found it is not searched for: [nudge] says when to try.
     */
    fun rest(on: Boolean) {
        if (quiet == on) return
        quiet = on
        live?.rest(on)
        if (!on) nudge()
    }

    /** Is the laptop really still there? Drops the link within seconds if not. [moved]: on another network, so maybe there is a better way. */
    fun check(moved: Boolean = false) { nudge(); if (quiet) live?.check(moved) }

    /** Lets the laptop go until the next [nudge]. */
    fun park() { if (quiet) { parked = true; live?.close() } }

    private fun set(s: Status) {
        if (s != status) { status = s; onStatus(s) }
    }

    private fun run() {
        val me = Thread.currentThread()
        var miss = 0
        while (running && loop.let { it == null || it === me }) {
            set(Status(Phase.SEARCHING))
            val seen = synchronized(wake) {
                while (running && parked && quiet) { idle = true; try { wake.wait() } catch (_: InterruptedException) { } }
                idle = false
                nudges
            }
            if (!running) break
            if (quiet) onWork(14_000)
            val l = try { connect() } catch (_: InterruptedException) { null }
            if (l == null) {
                synchronized(wake) {
                    if (running && nudges == seen) try {
                        if (quiet && miss >= 2) { idle = true; while (running && quiet && nudges == seen) wake.wait() }
                        else wake.wait(if (miss > 30) 8000L else minOf(400L + 300L * miss, 2500L))      // it is not there: a touch looks at once
                    } catch (_: InterruptedException) { }
                    idle = false
                    if (nudges != seen && quiet) miss = 0 else miss++
                }
                continue
            }
            miss = 0
            // The laptop counts from zero for each connection, so must we, or it
            // would replay everything since the app started as one cursor jump.
            synchronized(totals) { totals.fill(0); fraction.fill(0f); q = 0 }
            live = l
            session++
            if (running) {
                set(Status(Phase.CONNECTED, l.label()))
                l.serve()
            }
            live = null
            l.close()
        }
    }

    // ---- finding the laptop
    private fun connect(): Live? {
        val to = laptop ?: return null
        val hosts = LinkedHashSet<String>().apply {
            add(LOOPBACK)
            addAll(to.ips)
            addAll(extraHosts())
        }
        val pool = Executors.newCachedThreadPool { Thread(it).apply { isDaemon = true } }
        try {
            val race = ExecutorCompletionService<Raw?>(pool)
            var pending = 0
            for (h in hosts) if (allowed(h)) { race.submit { open(h, to.port, Wire.CONTROL, 1500) }; pending++ }
            if (discover) { race.submit { discovered(to)?.takeIf { it !in hosts && allowed(it) }?.let { open(it, to.port, Wire.CONTROL, 1500) } }; pending++ }
            val end = System.nanoTime() + 2_600_000_000L
            var winner: Raw? = null
            var grace = Long.MAX_VALUE
            while (pending > 0) {
                val left = minOf(end, grace) - System.nanoTime()
                if (left <= 0) break
                val r = race.poll(left, TimeUnit.NANOSECONDS) ?: break
                pending--
                val raw = runCatching { r.get() }.getOrNull() ?: continue
                if (!allowed(raw.ip)) { raw.socket.close(); continue }      // the mode changed while this was connecting
                // First answer wins, but a cable gets a moment to overtake Wi-Fi.
                if (winner == null) { winner = raw; grace = System.nanoTime() + 150_000_000L }
                else if (rank(raw.ip) < rank(winner.ip)) { winner.socket.close(); winner = raw }
                else raw.socket.close()
                if (winner.ip == LOOPBACK) break
            }
            val left = pending
            pool.execute { repeat(left) { race.poll(3, TimeUnit.SECONDS)?.let { f -> runCatching { f.get()?.socket?.close() } } } }
            if (winner == null && tunnel != null && remote && to.remote.isNotEmpty() && allowed(REMOTE)) {
                val port = tunnel.open(to.remote, 9000)
                if (port != null) winner = open(REMOTE, port, Wire.CONTROL, 5000)
            }
            return winner?.let { w ->
                runCatching { greet(w, to) }.getOrElse { w.socket.close(); null }
            }
        } finally {
            pool.shutdown()
        }
    }

    /** TCP connect plus nonce exchange. Nothing on the laptop changes until hello. */
    private fun open(host: String, port: Int, kind: Int, timeout: Int): Raw? {
        val to = laptop ?: return null
        val s = Socket()
        try {
            val addr = InetAddress.getByName(host)
            if (!addr.isLoopbackAddress) runCatching { bindTcp(s, addr) }
            s.tcpNoDelay = true
            s.connect(InetSocketAddress(addr, port), timeout)
            s.soTimeout = timeout
            val cn = ByteArray(16).also { random.nextBytes(it) }
            s.getOutputStream().write(Wire.MAGIC + byteArrayOf(kind.toByte()) + Wire.unhex(to.deviceId) + cn)
            val reply = ByteArray(20)
            DataInputStream(s.getInputStream()).readFully(reply)
            if (!reply.copyOf(4).contentEquals(Wire.MAGIC)) throw IOException("not SyncPad")
            return Raw(s, host, port, cn, reply.copyOfRange(4, 20))
        } catch (_: Exception) {
            runCatching { s.close() }
            return null
        }
    }

    private fun channel(r: Raw, to: Laptop): Pair<Channel, SessionKeys> {
        val keys = SessionKeys(Wire.unhex(to.key), r.clientNonce, r.hostNonce)
        val ch = Channel(r.socket, keys.c2s, keys.s2c)
        ch.send(JSONObject().put("t", "hello").put("model", model).put("uid", uid).put("mirror", 1).put("p2p", 1).put("hist", 1).put("notes", 1).put("can", 1).put("sound", sound).toString().toByteArray())
        return ch to keys
    }

    private fun greet(r: Raw, to: Laptop): Live {
        val (ch, keys) = channel(r, to)
        val w = JSONObject(String(ch.recv()))
        if (w.optString("t") != "welcome" || w.optString("h") != to.hostId) throw IOException("wrong host")
        hist = w.optInt("hist") == 1
        notes = w.optInt("notes") == 1
        rests = w.optInt("rest") == 1
        val ips = LinkedHashSet<String>()
        if (r.ip != LOOPBACK) ips += r.ip
        w.optJSONArray("ips")?.let { a -> for (i in 0 until a.length()) ips += a.getString(i) }
        val fresh = to.copy(name = w.optString("name", to.name), ips = (ips + to.ips).take(8), remote = w.optString("r").ifEmpty { to.remote })
        if (fresh != to) { laptop = fresh; onIps(fresh) }
        runCatching { onCan(Can.parse(w.optJSONObject("can"))) }
        runCatching { onLinkState(to.hostId, LinkState.parse(w.optJSONObject("link")) ?: LinkState()) }
        // Through the tunnel, UDP goes to the tunnel's own port.
        return Live(ch, keys, w.getLong("sid").toInt(), r.ip, r.port, if (r.ip == REMOTE) r.port else w.getInt("udp"))
    }

    private fun discovered(to: Laptop): String? = runCatching {
        DatagramSocket().use { s ->
            s.broadcast = true
            s.soTimeout = 350
            val targets = LinkedHashSet<InetAddress>()
            targets += InetAddress.getByName("255.255.255.255")
            for (n in NetworkInterface.getNetworkInterfaces()) if (n.isUp && !n.isLoopback)
                n.interfaceAddresses.mapNotNullTo(targets) { it.broadcast }
            val q = "SPD?".toByteArray()
            val buf = ByteArray(600)
            repeat(3) {
                for (t in targets) runCatching { s.send(DatagramPacket(q, q.size, t, Wire.DISCOVERY_PORT)) }
                val end = System.nanoTime() + 350_000_000L
                while (System.nanoTime() < end) {
                    val p = DatagramPacket(buf, buf.size)
                    try { s.receive(p) } catch (_: IOException) { break }
                    val text = String(p.data, 0, p.length)
                    val b = Beacon.parse(text) ?: continue
                    runCatching { onBeacon(b) }
                    if (b.hostId == to.hostId) return@use p.address.hostAddress
                }
            }
            null
        }
    }.getOrNull()

    /** A second encrypted connection, for screen frames or a file. Blocking. */
    fun openChannel(kind: Int): Channel? {
        val to = laptop ?: return null
        val l = live ?: return null
        val raw = open(l.ip, l.port, kind, 4000) ?: return null
        return runCatching {
            raw.socket.soTimeout = 30_000
            channel(raw, to).first.also { it.welcome = JSONObject(String(it.recv())) }
        }.getOrElse { raw.socket.close(); null }
    }

    /** Tells the laptop this phone's id, so it can let this phone in from elsewhere. Only over a paired link. */
    fun tellRemote() {
        val id = tunnel?.id.orEmpty()
        if (id.isNotEmpty() && remote) json(JSONObject().put("t", "remote").put("id", id))
    }

    /** Whether the laptop answers nearby, without disturbing the current link. */
    private fun nearby(to: Laptop): Boolean {
        val hosts = (listOf(LOOPBACK) + to.ips + extraHosts()).distinct().filter { allowed(it) }
        val pool = Executors.newCachedThreadPool { Thread(it).apply { isDaemon = true } }
        try {
            val race = ExecutorCompletionService<Raw?>(pool)
            hosts.forEach { h -> race.submit { open(h, to.port, Wire.CONTROL, 700) } }
            if (discover) race.submit { discovered(to)?.takeIf { allowed(it) }?.let { open(it, to.port, Wire.CONTROL, 700) } }
            var found = false
            repeat(hosts.size + if (discover) 1 else 0) {
                val r = race.poll(1500, TimeUnit.MILLISECONDS) ?: return found
                runCatching { r.get() }.getOrNull()?.let { it.socket.close(); found = true }
                if (found) return true
            }
            return found
        } finally {
            pool.shutdownNow()
        }
    }

    // ---- input
    private val totals = IntArray(4)
    private val fraction = FloatArray(4)
    private var q = 0

    private fun snapshot(kind: Byte, extra: Int = 0): ByteBuffer = ByteBuffer.allocate(21 + extra).put(kind).putInt(q)
        .putInt(totals[0]).putInt(totals[1]).putInt(totals[2]).putInt(totals[3])

    private fun add(i: Int, v: Float) {
        val f = fraction[i] + v
        val whole = f.toInt()
        fraction[i] = f - whole
        totals[i] += whole
    }

    /** Pixels. Safe from any thread and never blocks. */
    fun move(dx: Float, dy: Float) {
        if (live == null) return
        synchronized(totals) { add(0, dx * 64); add(1, dy * 64); q++ }
        live?.dirty()
    }

    /** Wheel units: 120 is one notch. */
    fun scroll(dx: Float, dy: Float) {
        if (live == null) return
        synchronized(totals) { add(2, dx); add(3, dy); q++ }
        live?.dirty()
    }

    fun button(b: Int, down: Boolean) {
        val l = live ?: return
        val m = synchronized(totals) { q++; snapshot(Wire.BUTTON, 2) }
        l.post(m.put(b.toByte()).put(if (down) 1 else 0).array())
    }

    fun json(m: JSONObject) { live?.post(m.toString().toByteArray()) }

    // ---- an established connection
    private inner class Live(val ch: Channel, keys: SessionKeys, sid: Int, val ip: String, val port: Int, udpPort: Int) {
        val usb = ip == LOOPBACK
        val remote = ip == REMOTE
        private val cable = !usb && !remote && cableTo(ip)
        val via = if (usb || cable) "USB" else if (remote) "Internet" else "Wi-Fi"

        /** Through a relay is slower, so say so. */
        fun label() = if (remote && tunnel?.route() == "relay") "Internet, relayed" else via
        val queue = LinkedBlockingQueue<ByteArray>()
        private val closed = AtomicBoolean()
        private val lock = Object()
        private var pendingState = false
        private var lastState = 0L
        private var tail = TAIL.size          // nothing to resend until something moves
        private val tcpState = AtomicBoolean()
        private val crypto = UdpCrypto(sid, keys.udpC2s, keys.udpS2c)
        @Volatile private var udpSeen = 0L
        private val steady = Steadiness()
        private val addr = InetAddress.getByName(ip)
        // adb forwards TCP only, so the cable carries state over TCP.
        private val udp: DatagramSocket? = if (usb && !udpOnLoopback) null else runCatching {
            DatagramSocket().also { s ->
                runCatching { bindUdp(s, addr) }
                runCatching { s.trafficClass = 0xB8 }      // expedited: Wi-Fi voice queue
                s.connect(addr, udpPort)
            }
        }.getOrNull()

        private fun udpOk() = udp != null && System.nanoTime() - udpSeen < 2_500_000_000L

        /** When the person last did something. Pings slow down after that, to let the phone's radio rest. */
        @Volatile private var used = System.nanoTime()
        private val restLock = Object()

        private fun inUse() {
            val idle = resting()
            used = System.nanoTime()
            if (idle) synchronized(restLock) { restLock.notifyAll() }       // and at once back to full attention
        }

        private fun resting() = System.nanoTime() - used > REST_AFTER_NS

        /** The laptop agreed that this phone may be silent. */
        @Volatile private var asleep = false
        /** When the laptop was asked to show that it is there; 0 when it did. This clock stands still while the phone sleeps. */
        @Volatile private var asked = 0L
        @Volatile private var moved = false

        fun rest(on: Boolean) {
            if (!rests) return
            if (!on) { asleep = false; probe() }
            queue.add(JSONObject().put("t", "rest").put("v", on).toString().toByteArray())
        }

        fun check(moved: Boolean) { if (moved) this.moved = true; if (asleep) { onWork(6000); probe() } }

        private fun probe() { asked = System.nanoTime(); synchronized(restLock) { restLock.notifyAll() } }

        fun dirty() { inUse(); synchronized(lock) { pendingState = true; tail = 0; lock.notify() } }

        fun post(m: ByteArray) { inUse(); queue.add(m) }

        fun close() {
            if (!closed.compareAndSet(false, true)) return
            queue.add(STOP)
            synchronized(lock) { lock.notifyAll() }
            synchronized(restLock) { restLock.notifyAll() }
            udp?.close()
            ch.close()
        }

        fun serve() {
            queue.add(options.toString().toByteArray())
            if (cable) queue.add(JSONObject().put("t", "link").put("cable", true).toString().toByteArray())
            tellRemote()
            if (quiet) rest(true)
            thread(name = "syncpad-tx") { runCatching { txLoop() }; close() }
            thread(name = "syncpad-state") { urgent(); runCatching { stateLoop() } }
            if (udp != null) thread(name = "syncpad-urx") { urgent(); runCatching { urxLoop() } }
            val beat = thread(name = "syncpad-beat") { runCatching { beatLoop() } }
            try {
                while (running && !closed.get()) {
                    ch.socket.soTimeout = if (asleep) 0 else 4000
                    val d = ch.recv()
                    if (d.isEmpty() || d[0] != '{'.code.toByte()) continue
                    val m = runCatching { JSONObject(String(d)) }.getOrNull() ?: continue
                    if (m.optString("t") == "pong") {
                        if (m.optLong("ts") >= asked) asked = 0
                        if (!udpOk()) report(m.optLong("ts"))
                        continue
                    }
                    if (m.optString("t") == "still") { queue.add(d); onWork(1000); continue }       // the same back
                    if (m.optString("t") == "rest") { asleep = quiet && m.optBoolean("v"); continue }
                    if (asleep) onWork(5000)
                    if (m.optString("t") == "here") laptop?.let { to ->
                        val r = m.optString("r")
                        if (r.isNotEmpty() && r != to.remote) to.copy(remote = r).also { laptop = it; onIps(it) }
                    }
                    else if (m.optString("t") == "linkstate") laptop?.let { to ->
                        runCatching { onLinkState(to.hostId, LinkState.parse(m) ?: LinkState()) }
                    }
                    else if (m.optString("t") == "can") runCatching { onCan(Can.parse(m)) }
                    else runCatching { onMessage(m) }
                }
            } catch (_: IOException) {
            } finally {
                close()
                beat.interrupt()
            }
        }

        private fun report(sentNs: Long) {
            val ms = ((System.nanoTime() - sentNs) / 1_000_000.0)
            val s = synchronized(steady) {
                // While nobody does anything Wi-Fi may save power, and then answers come late without anything being wrong.
                if (!resting() || steady.typical() < 0) steady.add(if (ms < 1) 1 else Math.round(ms).toInt())
                Status(Phase.CONNECTED, label(), steady.typical(), udpOk(), steady.unsteady && !usb && !cable && !remote)
            }
            if (!closed.get()) set(s)
        }

        private fun txLoop() {
            while (!closed.get()) {
                val m = queue.take()
                if (m === STOP) return
                if (m === STATE_MARK) {
                    tcpState.set(false)
                    ch.send(synchronized(totals) { snapshot(Wire.STATE) }.array())
                } else ch.send(m)
            }
        }

        private fun stateLoop() {
            while (!closed.get()) {
                synchronized(lock) {
                    while (!pendingState && !closed.get()) {
                        if (tail >= TAIL.size) lock.wait() else {
                            val due = lastState + TAIL[tail] * 1_000_000L - System.nanoTime()
                            if (due <= 0) break
                            lock.wait(due / 1_000_000, (due % 1_000_000).toInt())
                        }
                    }
                    if (!pendingState) tail++ else { lastState = System.nanoTime(); tail = 0 }
                    pendingState = false
                }
                if (closed.get()) return
                val u = udp
                if (u != null && udpOk()) {
                    val p = synchronized(crypto) { crypto.seal(synchronized(totals) { snapshot(Wire.STATE) }.array()) }
                    try { u.send(DatagramPacket(p, p.size)) } catch (_: IOException) { udpSeen = 0 }
                } else {
                    tail = TAIL.size               // TCP does not lose the last packet
                    if (tcpState.compareAndSet(false, true)) queue.add(STATE_MARK)
                }
            }
        }

        private fun urxLoop() {
            val buf = ByteArray(256)
            while (!closed.get()) {
                val p = DatagramPacket(buf, buf.size)
                try { udp!!.receive(p) } catch (e: IOException) { if (closed.get()) return; Thread.sleep(50); continue }
                val m = crypto.open(buf, p.length) ?: continue
                if (m.size == 9 && m[0] == Wire.UPING) {
                    udpSeen = System.nanoTime()
                    report(ByteBuffer.wrap(m, 1, 8).long)
                }
            }
        }

        private fun beatLoop() {
            var n = 0
            var beat = 0
            while (!closed.get()) {
                if (asked != 0L && System.nanoTime() - asked > 4_000_000_000L) { close(); return }
                if (asleep && asked == 0L) {
                    if (moved) { moved = false; if (remote && laptop?.let { nearby(it) } == true) { close(); return } }
                    synchronized(restLock) { while (asleep && asked == 0L && !closed.get()) restLock.wait() }
                    continue
                }
                // Pings are tiny; four a second is enough to notice a link that keeps pausing.
                val rest = resting()
                val full = rest || asked != 0L || beat++ % 3 == 0
                if (full) queue.add(JSONObject().put("t", "ping").put("ts", System.nanoTime()).toString().toByteArray())
                udp?.let { u ->
                    val body = ByteBuffer.allocate(9).put(Wire.UPING).putLong(System.nanoTime()).array()
                    val p = synchronized(crypto) { crypto.seal(body) }
                    runCatching { u.send(DatagramPacket(p, p.size)) }
                }
                // Through the internet, check now and then whether the laptop is nearby again.
                if (full && remote && ++n % 5 == 0) laptop?.let { to ->
                    if (nearby(to)) { close(); return }
                }
                // On Wi-Fi, look for a cable now and then. A tethering cable is not worth leaving for adb.
                if (full && mode != Mode.WIFI && !usb && !cable && !remote && ++n % 3 == 0) laptop?.let { to ->
                    open(LOOPBACK, to.port, Wire.CONTROL, 300)?.let { it.socket.close(); close(); return }
                    if (discover && n % 6 == 0 && cableUp()) discovered(to)?.takeIf { rank(it) == 1 }?.let { found ->
                        laptop = to.copy(ips = (listOf(found) + to.ips).distinct().take(8))
                        close()
                        return
                    }
                }
                if (!rest) Thread.sleep(260) else synchronized(restLock) { if (resting() && !(asleep && asked == 0L)) restLock.wait(1000) }
            }
        }
    }

    companion object {
        const val LOOPBACK = "127.0.0.1"
        const val REMOTE = IrohTunnel.HERE
        /** Tests have no second machine; on a phone loopback means adb, which has no UDP. */
        @JvmField var udpOnLoopback = false
        private val STOP = ByteArray(0)
        private const val REST_AFTER_NS = 8_000_000_000L
        private val STATE_MARK = ByteArray(0)
        /** Resend the last state this long after motion stops, in case that packet was lost. */
        private val TAIL = intArrayOf(8, 24, 70)

        fun strings(a: JSONArray?) = if (a == null) emptyList() else List(a.length()) { a.getString(it) }
        fun ipv4(a: InetAddress) = a is Inet4Address

        /** Network interfaces Android uses for USB tethering. */
        fun isCable(name: String) = name.startsWith("rndis") || name.startsWith("usb") || name.startsWith("ncm")

        private fun interfaces() = runCatching { NetworkInterface.getNetworkInterfaces().toList().filter { it.isUp && !it.isLoopback } }.getOrDefault(emptyList())

        fun cableUp() = interfaces().any { isCable(it.name) }

        fun sameNet(a: ByteArray, b: ByteArray, prefix: Int): Boolean {
            if (a.size != b.size || prefix !in 1..a.size * 8) return false
            for (i in 0 until prefix) if ((a[i / 8].toInt() xor b[i / 8].toInt()) shr (7 - i % 8) and 1 != 0) return false
            return true
        }

        private fun cableTo(ip: String): Boolean = runCatching {
            val to = InetAddress.getByName(ip).address
            interfaces().any { n -> isCable(n.name) && n.interfaceAddresses.any { sameNet(it.address.address, to, it.networkPrefixLength.toInt()) } }
        }.getOrDefault(false)
    }
}

/**
 * Hears a laptop that calls this phone: a packet to this phone's own address wakes it, which a broadcast does not.
 * Anybody can send one, so it only ever leads to looking for the paired laptop.
 */
class Knocks(port: Int = Wire.DISCOVERY_PORT, private val heard: (Beacon) -> Unit) : AutoCloseable {
    private val s = DatagramSocket(port)
    init {
        thread(isDaemon = true, name = "syncpad-knocks") {
            val buf = ByteArray(600)
            while (!s.isClosed) {
                val p = DatagramPacket(buf, buf.size)
                try { s.receive(p) } catch (_: IOException) { if (s.isClosed) break; Thread.sleep(200); continue }
                Beacon.parse(String(p.data, 0, p.length))?.let { b -> runCatching { heard(b) } }
            }
        }
    }
    override fun close() = s.close()
}
