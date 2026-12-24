package dev.syncpad.app.peer

import computer.iroh.BiStream
import computer.iroh.Connection
import computer.iroh.PathChangeCallback
import computer.iroh.PathSnapshot
import dev.syncpad.app.net.Addrs
import dev.syncpad.app.net.IrohNode
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.cancelChildren
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.selects.select
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.io.EOFException
import java.io.IOException
import java.net.InetSocketAddress
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import kotlin.concurrent.thread

/** Length u32 big endian, then the bytes. */
internal class Frames(bi: BiStream) {
    private val tx = bi.send()
    private val rx = bi.recv()

    init { bi.destroy() }

    suspend fun write(d: ByteArray, off: Int = 0, len: Int = d.size) {
        val b = ByteArray(4 + len)
        for (i in 0..3) b[i] = (len ushr 24 - 8 * i).toByte()
        d.copyInto(b, 4, off, off + len)
        try { tx.writeAll(b) } catch (e: computer.iroh.IrohException) { throw IOException("connection lost", e) }
    }

    suspend fun read(max: Int): ByteArray = try {
        val h = rx.readExact(4u)
        val n = h.fold(0L) { a, x -> a shl 8 or (x.toLong() and 0xff) }
        if (n > max) throw IOException("frame of $n bytes")
        if (n == 0L) ByteArray(0) else rx.readExact(n.toUInt())
    } catch (e: computer.iroh.IrohException) { throw EOFException("ended").apply { initCause(e) } }

    suspend fun json(m: JSONObject) = write(m.toString().toByteArray())
    suspend fun json(): JSONObject = read(4096).let { try { JSONObject(String(it)) } catch (e: org.json.JSONException) { throw IOException("not JSON", e) } }
    suspend fun priority(p: Int) { runCatching { tx.setPriority(p) } }
    suspend fun finish() { runCatching { tx.finish() } }
    suspend fun stop() { runCatching { rx.stop(0u) } }
    fun free() { tx.destroy(); rx.destroy() }
}

/**
 * The ways to the paired phones, over iroh. One connection to each, opened by whoever needs it first and used by both.
 *
 * Its first stream stays open for small JSON messages: who is where, whether SyncPad is in front, and whether the other is
 * still there. Every further stream is a [Line]. When both phones dial at once there are two connections for a moment;
 * the one dialled by the phone with the smaller id stays, and the other ends when all its streams have ended on both sides.
 *
 * Nothing here needs Android except through [air]. [known] is asked on any thread; the callbacks come on threads of their own.
 */
class IrohPeers(
    private val node: IrohNode,
    private val name: () -> String,
    private val known: () -> List<Peer>,
    /** Where a paired phone is now, to remember for the next time. */
    private val learned: (id: String, relay: String, addrs: List<String>, seen: Long) -> Unit = { _, _, _, _ -> },
    /** A phone was just paired. Called before `done` of the pairing. */
    private val paired: (Peer) -> Unit = {},
    private val air: Air = Air(),
    nearbyAt: InetSocketAddress = InetSocketAddress(Nearby.PORT), nearbyTargets: (() -> List<InetSocketAddress>)? = null, codeLife: Long = 120_000, private val idle: Long = 60_000,
) : PeerNet {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO + CoroutineExceptionHandler { _, _ -> })     // the network side never takes the app down
    private val serial = Dispatchers.IO.limitedParallelism(1)          // so that the news arrive in order
    private val lock = Any()
    private val all = ArrayList<Wire>()                                // under lock, like the marks in them
    private val calls = HashMap<String, Job>()                         // under lock
    private val ways = ConcurrentHashMap<String, Way>()
    private val fresh = ConcurrentHashMap<String, Peer>()              // just paired; whoever keeps the list may need a moment
    private val extra = ConcurrentHashMap<String, MutableStateFlow<Set<String>>>()     // addresses found nearby
    private val changed = MutableStateFlow(0L)
    private val count = AtomicLong()
    @Volatile private var front = true
    @Volatile private var keep = true
    private var resting: Job? = null
    @Volatile private var told = ""
    private var greeted: Long? = null                                  // under lock
    private var waiting = false                                        // under lock

    override val me get() = node.id
    override var onLine: (String, Line) -> Unit = { _, l -> l.close() }
    override var onWay: (String, Way) -> Unit = { _, _ -> }
    /** The other phone answered that it does not know this one (any more). */
    var onForgotten: (peer: String) -> Unit = {}

    private val nearby: Nearby = Nearby(scope, { node.port }, { pairing.pairs() + known().map { Nearby.Pair(me, it.id) } }, air, nearbyAt, nearbyTargets) { p, a -> if (!pairing.found(p, a)) found(p, listOf(a)) }
    private val pairing: PeerPairing = PeerPairing(scope, node, name, ::detours, { nearby.call() }, { p ->
        val whole = p.copy(auto = known().firstOrNull { it.id == p.id }?.auto ?: false)
        fresh[p.id] = whole
        scope.launch { delay(10_000); fresh.remove(p.id, whole) }
        paired(whole)
        scope.launch { delay(300); call(p.id) }
    }, codeLife)

    private val door = object : IrohNode.Door {
        override fun allowed(id: String) = peerOf(id) != null
        override suspend fun enter(id: String, c: Connection) {
            c.setMaxConcurrentBiStreams(STREAMS.toULong())
            c.setMaxConcurrentUniStreams(0uL)
            val f = withTimeoutOrNull(HELLO) { Frames(c.acceptBi()) } ?: return
            val m = withTimeoutOrNull(HELLO) { f.json(); }?.takeIf { it.optString("t") == "hello" } ?: return f.free()
            f.json(hello("hello"))
            run(Wire(id, c, false, f, emptyList()), m)
        }
    }

    init {
        node.serve(ALPN, door)
        node.onMoved += ::moved
        node.onId += { if (front) greet() }
    }

    private fun peerOf(id: String) = known().firstOrNull { it.id == id } ?: fresh[id]

    // ---- one connection
    private inner class Wire(val peer: String, val c: Connection, val mine: Boolean, val ctl: Frames, val doors: List<Detour>) {
        val born = count.incrementAndGet()
        /** No new streams: the other connection stays. For good, as the other phone may already count on it. */
        var retired = false
        var gone = false
        var opened = 0
        var accepted = 0
        var active = 0
        /** The other side's counts, once it opens no more and all of its streams have ended. */
        var rested: Pair<Int, Int>? = null
        @Volatile var heard = System.nanoTime()
        @Volatile var way = Way.NONE
        @Volatile var farFront = true
        val pongs = MutableStateFlow(0L)
        private val writing = Mutex()

        suspend fun say(m: JSONObject) { runCatching { writing.withLock { ctl.json(m) } } }
        fun hangUp(code: Long, why: String) { runCatching { c.close(code, why.toByteArray()) } }

        /** Asks whether the other is still there, unless it was heard just now. A phone that vanished is otherwise only missed after 30 s. */
        suspend fun alive(): Boolean {
            if (System.nanoTime() - heard < 5_000_000_000L) return true
            val rx = runCatching { c.stats().udpRxDatagrams }.getOrDefault(0)
            val before = pongs.value
            withTimeoutOrNull(3000) { say(JSONObject().put("t", "ping")); pongs.first { it != before } }?.let { return true }
            return runCatching { c.closeReason() == null && c.stats().udpRxDatagrams > rx }.getOrDefault(false)       // slow is not gone
        }
    }

    private fun hello(t: String) = JSONObject().put("t", t).put("relay", node.relay).put("addrs", JSONArray(node.locals())).put("front", front)

    /** From the greeting to the end. */
    private suspend fun run(w: Wire, hello: JSONObject) {
        val ok = synchronized(lock) {
            val l = all.filter { it.peer == w.peer }
            (peerOf(w.peer) != null && l.count { !it.retired } < 4).also { if (it) { all += w; l.filter { o -> o.retired }.sortedBy { o -> o.born }.dropLast(3).forEach { o -> o.hangUp(0, "settled") } } }
        }
        if (!ok) { w.hangUp(if (peerOf(w.peer) == null) 1 else 0, if (peerOf(w.peer) == null) IrohNode.STRANGER else "enough"); w.ctl.free(); w.doors.forEach { it.close() }; return }
        w.ctl.priority(10)
        where(w, hello)
        w.way = runCatching { w.c.paths() }.getOrNull()?.let(::wayOf) ?: Way.RELAY
        bump()
        news(w.peer)
        val watch = runCatching { w.c.watchPaths(object : PathChangeCallback {
            override suspend fun onChange(paths: List<PathSnapshot>) { wayOf(paths)?.let { if (it != w.way) { w.way = it; news(w.peer) } } }
        }) }.getOrNull()
        val jobs = listOf(scope.launch { talk(w) }, scope.launch { streams(w) }, scope.launch { settle(w) })
        rest()
        var why = ""
        try { why = w.c.closed() } catch (_: computer.iroh.IrohException) {
        } finally {
            lost(w)
            withContext(NonCancellable) {
                jobs.forEach { it.cancel() }
                runCatching { watch?.stop() }
                watch?.destroy()
                w.ctl.free()
                w.doors.forEach { it.close() }
            }
            if (IrohNode.STRANGER in why && peerOf(w.peer) != null) scope.launch(serial) { onForgotten(w.peer) }
        }
    }

    /** Out of the list, at once. */
    private fun lost(w: Wire) {
        val was = synchronized(lock) { w.gone = true; all.remove(w) }
        if (!was) return
        bump()
        news(w.peer)
    }

    private fun bump() { changed.update { it + 1 } }

    private suspend fun talk(w: Wire) {
        try {
            while (true) {
                val m = w.ctl.json()
                w.heard = System.nanoTime()
                when (m.optString("t")) {
                    "ping" -> w.say(JSONObject().put("t", "pong"))
                    "pong" -> w.pongs.update { it + 1 }
                    "at" -> where(w, m)
                    "rest" -> { synchronized(lock) { w.rested = m.optInt("opened", -1) to m.optInt("accepted", -1) }; finished(w) }
                }
            }
        } catch (_: IOException) { if (runCatching { w.c.closeReason() == null }.getOrDefault(false)) w.hangUp(0, "bye") }
    }

    private fun where(w: Wire, m: JSONObject) {
        w.farFront = m.optBoolean("front", true)
        val (relay, addrs) = PeerPairing.where(m)
        // Between two networks it has none; the last ones are the better guess then.
        val p = peerOf(w.peer)
        scope.launch(serial) { learned(w.peer, relay.ifEmpty { p?.relay.orEmpty() }, addrs.ifEmpty { p?.addrs.orEmpty() }, System.currentTimeMillis()) }
        rest()
    }

    private suspend fun streams(w: Wire) {
        while (true) {
            val f = Frames(runCatching { w.c.acceptBi() }.getOrNull() ?: return)
            synchronized(lock) { w.accepted++; w.active++ }
            w.heard = System.nanoTime()
            val l = Stream(w, f)
            thread(isDaemon = true, name = "syncpad-peer") { runCatching { onLine(w.peer, l) }.onFailure { l.close() } }
        }
    }

    /** Which of several connections to a phone stays: the same answer on both. */
    private fun best(peer: String): Wire? = synchronized(lock) {
        all.filter { it.peer == peer && !it.retired && !it.gone }.sortedWith(compareBy<Wire> { it.mine != (me < peer) }.thenByDescending { it.born }).firstOrNull()
    }

    private suspend fun settle(new: Wire) {
        val older = synchronized(lock) { all.filter { it.peer == new.peer && it !== new && !it.retired } }
        if (older.isEmpty()) return
        older.forEach { if (!it.alive()) { it.hangUp(0, "lost"); lost(it) } }
        val out = synchronized(lock) {
            val stays = best(new.peer)
            all.filter { it.peer == new.peer && !it.retired && it !== stays }.onEach { it.retired = true }
        }
        out.forEach { finished(it) }
        news(new.peer)
    }

    /** A connection nobody will use again ends once both sides are through with every stream there ever was on it. */
    private suspend fun finished(w: Wire) {
        val (say, end) = synchronized(lock) {
            val idle = w.retired && w.active == 0 && !w.gone
            (if (idle) w.opened to w.accepted else null) to (idle && w.rested == (w.accepted to w.opened))
        }
        if (say != null) w.say(JSONObject().put("t", "rest").put("opened", say.first).put("accepted", say.second))
        if (end) { delay(500); w.hangUp(0, "settled") }                // so that the other side reads that too
    }

    private inner class Stream(private val w: Wire, private val f: Frames) : Line {
        private val life = SupervisorJob()
        private val shut = AtomicBoolean()

        override fun send(d: ByteArray, off: Int, len: Int) {
            require(len in 0..Line.MAX && off >= 0 && off + len <= d.size)
            block { f.write(d, off, len) }
        }

        override fun recv(): ByteArray = block { f.read(Line.MAX) }.also { w.heard = System.nanoTime() }

        private fun <T> block(what: suspend () -> T): T = try { runBlocking(life) { what() } }
            catch (e: IOException) { throw e }
            catch (e: InterruptedException) { Thread.currentThread().interrupt(); throw IOException("interrupted", e) }
            catch (e: Exception) { throw IOException("closed", e) }

        /** What was sent still arrives. Another thread that waits in [recv] or [send] is let go. */
        override fun close() {
            if (!shut.compareAndSet(false, true)) return
            scope.launch {
                life.cancelAndJoin()
                withTimeoutOrNull(5000) { f.finish(); f.stop() }
                f.free()
                synchronized(lock) { w.active-- }
                finished(w)
                rest()
            }
        }
    }

    private suspend fun stream(w: Wire): Line? {
        synchronized(lock) { if (w.retired || w.gone) return null; w.opened++; w.active++ }
        var f: Frames? = null
        try { f = withTimeoutOrNull(4000) { Frames(w.c.openBi()) } } catch (_: computer.iroh.IrohException) {
        } finally { if (f == null) synchronized(lock) { w.opened--; w.active-- } }
        return f?.let { Stream(w, it) }
    }

    // ---- reaching a phone
    override fun open(peer: String, timeoutMs: Long): Line? {
        var got: Line? = null
        val ok = try {
            runBlocking { withTimeoutOrNull(timeoutMs) {
                while (got == null) { val w = reach(peer) ?: return@withTimeoutOrNull false; got = stream(w); if (got == null) delay(50) }
                true
            } }
        } catch (e: InterruptedException) { Thread.currentThread().interrupt(); null }
        if (ok != true) { got?.close(); return null }
        return got
    }

    private suspend fun reach(peer: String): Wire? {
        while (true) { val w = best(peer) ?: break; if (w.alive()) return w; w.hangUp(0, "lost"); lost(w) }
        if (peerOf(peer) == null) return null
        nearby.call()
        val job = call(peer) ?: return null
        while (true) {
            val v = changed.value
            best(peer)?.let { return it }
            if (job.isCompleted) return null
            changed.first { it != v }
        }
    }

    /** Dials, once at a time for each phone. */
    private fun call(peer: String): Job? = synchronized(lock) {
        calls[peer]?.takeIf { it.isActive } ?: if (peerOf(peer) == null) null else scope.launch {
            coroutineScope {
                val dial = launch { withTimeoutOrNull(DIAL) { dial(peer) } }
                val there = launch { changed.first { best(peer) != null } }
                select { dial.onJoin {}; there.onJoin {} }
                coroutineContext.cancelChildren()
            }
        }.also { calls[peer] = it; it.invokeOnCompletion { bump() } }
    }

    private suspend fun dial(peer: String): Unit = coroutineScope {
        val more = extra(peer)
        val first = more.value
        // An address that turns up on the way is tried at once, beside what is already being tried.
        val beside = launch { var seen = first; var left = 4; more.collect { s -> val new = s - seen; seen = seen + new; if (new.isNotEmpty() && left-- > 0) launch { attempt(peer, new.toList()) } } }
        var pause = 700L
        while (attempt(peer, (first + more.value + peerOf(peer)?.addrs.orEmpty()).toList())) { delay(pause); pause = minOf(pause * 2, 4000) }
        beside.cancel()
    }

    /** False when there is no point in trying again. */
    private suspend fun attempt(peer: String, addrs: List<String>): Boolean {
        val p = peerOf(peer) ?: return false
        val doors = detours(addrs)
        val c = try { node.connect(peer, PeerPairing.relayOf(p.relay), addrs + doors.map { it.addr }, ALPN) }
            catch (e: Throwable) { doors.forEach { it.close() }; if (e is Exception && e !is CancellationException) return true else throw e }
        // From here on the other phone may count on it, so it is not given up halfway.
        return withContext(NonCancellable) {
            var f: Frames? = null
            val m = withTimeoutOrNull(HELLO) { runCatching { c.setMaxConcurrentBiStreams(STREAMS.toULong()); c.setMaxConcurrentUniStreams(0uL); f = Frames(c.openBi()); f!!.json(hello("hello")); f!!.json() }.getOrNull() }
            if (m == null || m.optString("t") != "hello") {
                val stranger = IrohNode.STRANGER in runCatching { c.closeReason() }.getOrNull().orEmpty()
                runCatching { c.close(0, "bye".toByteArray()) }
                f?.free()
                c.destroy()
                doors.forEach { it.close() }
                if (stranger) scope.launch(serial) { if (peerOf(peer) != null) onForgotten(peer) }
                return@withContext !stranger
            }
            val w = Wire(peer, c, true, f!!, doors)
            scope.launch { try { run(w, m) } finally { c.destroy() } }
            true
        }
    }

    /** Ways around Android's choice of network, for the addresses that need one. */
    private fun detours(addrs: List<String>) = addrs.mapNotNull { Addrs.split(it) }.filter { air.astray(it.first) }.take(3)
        .mapNotNull { (ip, port) -> runCatching { Detour(InetSocketAddress(ip, port), air, node.port) }.getOrNull() }

    private fun extra(peer: String) = extra.getOrPut(peer) { MutableStateFlow(emptySet()) }

    /** These may be where it is. iroh finds out whether it really is that phone. */
    private fun found(peer: String, addrs: List<String>) {
        val ok = Addrs.clean(addrs)
        if (ok.isEmpty() || peerOf(peer) == null) return
        extra(peer).update { old -> (old - ok.toSet() + ok).toList().takeLast(4).toSet() }
        if (best(peer) == null) call(peer)
    }

    /** Not more often than every 3 s. One that comes too soon is not lost but waits: the network may be there only now. */
    override fun greet() {
        if (me.isEmpty()) return
        val now = System.nanoTime() / 1_000_000
        val wait = synchronized(lock) {
            val left = greeted?.let { it + PAUSE - now } ?: 0
            if (left <= 0) greeted = now else if (waiting) return else waiting = true
            left
        }
        if (wait > 0) {
            scope.launch { delay(wait); synchronized(lock) { waiting = false }; if (front || keep) greet() }
            return
        }
        nearby.call()
        scope.launch { known().forEach { p -> if (best(p.id) == null) { call(p.id); delay(200) } } }
    }

    /**
     * An address of this phone, and the other's if known, on a link that Android made for the two (Wi-Fi Direct). [mine] is "" once it is gone.
     *
     * iroh listens on every address, those that come later too, so nothing has to be bound again. Whoever knows the other's address dials
     * with the port remembered from last time, and calls there to learn it if it is another; the one who does not know is found by that.
     */
    fun hint(mine: String, other: String?) {
        val ip = mine.takeIf { Addrs.ip(it) != null }.orEmpty()
        val there = other?.takeIf { ip.isNotEmpty() && it != ip }?.let(Addrs::ip)
        node.also(ip)
        nearby.straight = there
        pairing.link = there?.hostAddress.orEmpty()
        if (ip.isEmpty()) return
        moved()
        nearby.call()
        if (there != null) known().forEach { p -> found(p.id, p.addrs.mapNotNull { Addrs.split(it)?.second }.distinct().take(2).map { "${there.hostAddress}:$it" }) }
    }

    /** This phone is somewhere else now. */
    private fun moved() {
        val m = hello("at")
        val s = m.toString()
        val news = synchronized(lock) { (s != told).also { told = s } }
        if (!news || me.isEmpty()) return
        scope.launch { synchronized(lock) { all.toList() }.forEach { it.say(m) } }
        if (front) greet()
    }

    /**
     * Whether SyncPad is in front, and if not, whether other phones may still reach it ([keep]: the person wants that, or something is on its way).
     * With neither, connections end a minute after their last stream and no new ones are taken.
     */
    fun state(front: Boolean, keep: Boolean) {
        val was = this.front
        this.front = front
        this.keep = keep
        nearby.front(front)
        if (front || keep) node.serve(ALPN, door)
        if (was != front) moved()
        if (front) greet() else rest()
    }

    /** Lets go of what nobody needs, a minute from now: a connection costs power, as it has to be kept open. */
    private fun rest() {
        synchronized(lock) {
            resting?.cancel()
            resting = if (front) null else scope.launch {
                delay(idle)
                val (out, left) = synchronized(lock) { all.filter { it.active == 0 && !(keep && it.farFront) } to all.count { it.active > 0 } }
                out.forEach { it.hangUp(0, "resting") }
                if (!front && !keep && left == 0) node.serve(ALPN, null)
            }
        }
    }

    /** Ends the connection. If the phone was forgotten before, the other one is told so. */
    override fun drop(peer: String) {
        fresh.remove(peer)
        extra.remove(peer)
        val (l, job) = synchronized(lock) { all.filter { it.peer == peer } to calls.remove(peer) }
        job?.cancel()
        val stranger = peerOf(peer) == null
        l.forEach { it.hangUp(if (stranger) 1 else 0, if (stranger) IrohNode.STRANGER else "bye"); lost(it) }
    }

    // ---- how it is reached
    override fun way(peer: String) = ways[peer] ?: Way.NONE

    /** How many connections there are to it; more than one only for a moment. For the tests. */
    internal fun connections(peer: String) = synchronized(lock) { all.count { it.peer == peer } }

    private fun wayOf(paths: List<PathSnapshot>): Way? {
        val p = paths.firstOrNull { it.isSelected } ?: return null
        if (p.isRelay) return Way.RELAY
        return if (Addrs.split(p.remoteAddr)?.first?.let(Addrs::near) == true) Way.NEARBY else Way.DIRECT
    }

    private fun news(peer: String) {
        scope.launch(serial) {
            val now = (best(peer) ?: synchronized(lock) { all.firstOrNull { it.peer == peer } })?.way ?: Way.NONE
            if (now != (ways.put(peer, now) ?: Way.NONE)) onWay(peer, now)
        }
    }

    // ---- pairing
    override fun invite(ask: (String, (Boolean) -> Unit) -> Unit, done: (Peer?, String) -> Unit) = pairing.invite(ask, done).also { if (front) nearby.front(true) }
    override fun join(code: PeerCode, done: (Peer?, String) -> Unit) = pairing.join(code, done)
    override fun cancelPairing() = pairing.cancel()

    /** Before the node's. */
    fun shutdown() {
        pairing.cancel()
        nearby.stop()
        node.serve(ALPN, null)
        node.onMoved -= ::moved
        synchronized(lock) { all.toList() }.forEach { it.hangUp(0, "bye"); lost(it) }
        scope.cancel()
    }

    companion object {
        const val ALPN = "syncpad-phone/1"
        private const val STREAMS = 33            // one for the messages
        private const val HELLO = 8000L
        private const val PAUSE = 3000L
        private const val DIAL = 15_000L
    }
}
