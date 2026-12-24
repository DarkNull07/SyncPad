package dev.syncpad.app.net

import computer.iroh.AddrChangeCallback
import computer.iroh.Connection
import computer.iroh.Endpoint
import computer.iroh.EndpointAddr
import computer.iroh.EndpointId
import computer.iroh.EndpointOptions
import computer.iroh.NetworkChangeCallback
import computer.iroh.RelayMode
import computer.iroh.WatchHandle
import computer.iroh.presetMinimal
import computer.iroh.presetN0
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull
import java.net.Inet4Address
import java.net.Inet6Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.Socket
import java.net.URI
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLSocketFactory

/**
 * This phone's one iroh endpoint, shared by the way to the laptop ([IrohTunnel]) and the ways to other phones.
 * It takes connections only for what is being served ([serve]) and turns everything else away.
 *
 * It keeps its UDP port over restarts, so that the addresses other phones remember stay good where nothing else
 * can tell them: on a hotspot without internet. [recall] and [keep] store that and the nearest relay.
 *
 * Pure JVM. [local]: no relays and no lookups, only addresses; for tests.
 */
class IrohNode(
    private val secret: () -> ByteArray,
    private val recall: (String) -> String? = { null },
    private val keep: (String, String) -> Unit = { _, _ -> },
    private val local: Boolean = false,
) {
    /** Takes the connections of one ALPN. */
    interface Door {
        /** iroh has proven the id by now. Asked before any stream is accepted. */
        fun allowed(id: String): Boolean
        /** Returns when it is done with the connection, which is then closed. */
        suspend fun enter(id: String, c: Connection)
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO + CoroutineExceptionHandler { _, _ -> })     // the network side never takes the app down
    private val lock = Mutex()
    @Volatile private var endpoint: Endpoint? = null
    @Volatile private var down = false
    private val calling = java.util.concurrent.atomic.AtomicInteger()
    private var staying: kotlinx.coroutines.Job? = null
    private val doors = ConcurrentHashMap<String, Door>()
    private val live = ConcurrentHashMap.newKeySet<Connection>()
    private val watches = CopyOnWriteArrayList<WatchHandle>()
    private val look = Channel<Unit>(Channel.CONFLATED)
    private val slots = Semaphore(12)              // handshakes at a time: anyone who knows the id can start one
    /** The relay this phone calls home; null: iroh picks among all. */
    @Volatile private var near: String? = null
    @Volatile private var later = false
    @Volatile private var nets = ""
    @Volatile private var extra = ""

    @Volatile var id = ""
        private set
    /** Why the endpoint could not start. */
    @Volatile var error = ""
        private set
    val onId = CopyOnWriteArrayList<(String) -> Unit>()
    /** This phone's addresses or its relay may have changed. */
    val onMoved = CopyOnWriteArrayList<() -> Unit>()

    /** The UDP port on all networks, 0 until bound. */
    val port: Int get() = runCatching { endpoint?.boundSockets()?.firstOrNull { !it.startsWith("[") }?.substringAfterLast(':')?.toInt() }.getOrNull() ?: 0

    /** The relay others can reach this phone through, "" without one. */
    val relay: String get() = runCatching { endpoint?.addr()?.use { it.relayUrl() } }.getOrNull().orEmpty()

    /** This phone's addresses on the networks it is in, Wi-Fi and hotspot first. Not those of mobile data, where nobody can reach it. */
    fun locals(): List<String> = port.let { p -> if (p == 0) emptyList() else (listOf(extra).filter { Addrs.here(it) } + Addrs.mine()).distinct().take(6).map { "$it:$p" } }

    /** Binds the endpoint, so the id is known before it is needed. */
    fun start() { scope.launch { runCatching { bound() } } }

    /** Returns once others can find this endpoint; throws if that takes too long. */
    suspend fun online(ms: Long) { val e = bound(); if (!local) withTimeout(ms) { e.online() } }

    suspend fun bound(): Endpoint = endpoint ?: lock.withLock {
        endpoint ?: runCatching { bind() }.onFailure { error = it.toString() }.getOrThrow().also { e ->
            if (down) { runCatching { e.shutdown() }; error("closed") }
            endpoint = e
            error = ""
            id = e.id().use { it.toString() }
            runCatching { e.setAlpns(alpns()) }            // something may have been served in the meantime
            keep("irohPort", "$port")
            scope.launch { accept(e) }
            watch(e)
            if (!local) staying = scope.launch { stayNear(e) }
            onId.forEach { it(id) }
        }
    }

    private suspend fun bind(): Endpoint {
        val old = recall("irohPort")?.toIntOrNull()?.takeIf { it in 1024..65535 }
        near = recall("irohRelay")?.takeIf { !local && it in relays() }
        suspend fun at(port: Int?) = Endpoint.bind(EndpointOptions(
            preset = if (local) presetMinimal() else presetN0(), bindAddr = port?.let { "0.0.0.0:$it" }, secretKey = secret(), alpns = alpns(),
            relayMode = if (local) RelayMode.disabled() else near?.let { RelayMode.customFromUrls(listOf(it)) }))
        if (old != null) runCatching { return at(old) }        // somebody else has it: any other will do
        return at(null)
    }

    private fun alpns() = doors.keys.map { it.toByteArray() }

    /** Takes connections for this ALPN from now on, or with null no longer. Those that are open stay. */
    fun serve(alpn: String, door: Door?) {
        if (door != null) doors[alpn] = door else doors.remove(alpn)
        runCatching { endpoint?.setAlpns(alpns()) }
    }

    suspend fun connect(to: String, relay: String?, addrs: List<String>, alpn: String): Connection {
        calling.incrementAndGet()
        try {
            val e = bound()
            val c = EndpointId.fromString(to).use { i -> EndpointAddr(i, relay?.ifEmpty { null }, addrs) }.let { a -> try { e.connect(a, alpn.toByteArray()) } finally { a.destroy() } }
            track(c)
            return c
        } finally { calling.decrementAndGet() }
    }

    /**
     * Closes the endpoint when nothing goes through it: it keeps a line to its relay, which would wake a sleeping phone
     * again and again. The id and the port stay, and [start] or the next [connect] opens it again. False: it is in use.
     */
    suspend fun nap(): Boolean = lock.withLock {
        val e = endpoint ?: return true
        if (down || calling.get() > 0 || live.isNotEmpty()) return false
        endpoint = null
        staying?.cancel()
        watches.forEach { runCatching { it.stop() }; it.destroy() }
        watches.clear()
        withTimeoutOrNull(3000) { runCatching { e.shutdown() } }
        e.destroy()
        true
    }

    fun napSoon() { scope.launch { runCatching { nap() } } }
    val napping get() = endpoint == null

    private fun track(c: Connection) {
        live += c
        scope.launch {
            runCatching { c.closed() }
            live -= c
            if (later && !relayed()) { later = false; look.trySend(Unit) }
        }
    }

    private suspend fun accept(e: Endpoint) {
        while (true) {
            val inc = runCatching { e.acceptNext() }.getOrNull() ?: return
            if (!slots.tryAcquire()) { scope.launch { runCatching { inc.refuse() }; inc.destroy() }; continue }
            scope.launch {
                var c: Connection? = null
                var door: Door? = null
                try {
                    withTimeoutOrNull(10_000) {
                        inc.accept().let { a -> try { door = doors[String(a.alpn())]; c = a.connect() } finally { a.destroy() } }
                    }
                } catch (_: Exception) {
                } finally {
                    slots.release()
                    inc.destroy()
                }
                c?.let { visit(it, door) }
            }
        }
    }

    private suspend fun visit(c: Connection, door: Door?) {
        var why = "bye"
        try {
            val who = c.remoteId().use { it.toString() }
            if (door == null || !door.allowed(who)) why = STRANGER
            else { track(c); door.enter(who, c) }
        } catch (_: Exception) {
        } finally {
            runCatching { c.close(if (why == STRANGER) 1 else 0, why.toByteArray()) }
            live -= c
            c.destroy()
        }
    }

    // ---- addresses and networks
    private fun watch(e: Endpoint) {
        nets = Addrs.nets()
        runCatching { watches += e.watchNetworkChange(object : NetworkChangeCallback { override suspend fun onChange() = netChanged() }) }
        runCatching { watches += e.watchAddr(object : AddrChangeCallback { override suspend fun onChange(addr: EndpointAddr) { addr.destroy(); onMoved.forEach { it() } } }) }
    }

    /** This phone may be on another network now. From any thread. */
    fun netChanged() {
        val now = Addrs.nets()
        if (now == nets) return
        nets = now
        look.trySend(Unit)
        onMoved.forEach { it() }
    }

    /** An address of this phone that iroh may not find by itself (Wi-Fi Direct); "" once it is gone. */
    fun also(ip: String) {
        val old = extra
        extra = ip
        val p = port
        if (old != ip) scope.launch {
            if (old.isNotEmpty()) runCatching { endpoint?.removeExternalAddr("$old:$p") }
            if (ip.isNotEmpty()) runCatching { endpoint?.addExternalAddr("$ip:$p") }
        }
    }

    // ---- which relay
    // Without a direct path everything goes through the relay the reached side calls home, there and back, and iroh by
    // itself often takes a far one. So they are timed here, as on the laptop (remote.py), and iroh gets only the nearest.
    private suspend fun stayNear(e: Endpoint) {
        look.trySend(Unit)
        var first = true
        for (u in look) {
            if (!first) { delay(4000); look.tryReceive() }                  // networks come and go in bursts
            first = false
            runCatching {
                val times = relayTimes(relays())
                val to = pickRelay(times, near)
                if (to != near) {
                    if (near in times && relayed()) { later = true; return@runCatching }        // never under a connection that works
                    use(e, to)
                }
                if (times.isNotEmpty() && withTimeoutOrNull(12_000) { e.online() } == null) use(e, null)     // it answers, but does not take us: any will do
                near?.let { keep("irohRelay", it) }
            }
        }
    }

    /** Makes a relay the home, or gives iroh the choice among all (null). Direct paths do not notice. */
    private suspend fun use(e: Endpoint, url: String?) {
        val old = near?.let { listOf(it) } ?: relays()
        val new = url?.let { listOf(it) } ?: relays()
        RelayMode.defaultMode().use { m -> m.relayMap().use { all -> new.filter { it !in old }.mapNotNull { all.get(it) } } }.forEach { e.insertRelay(it) }
        near = url
        delay(3000)                                                         // the new one first, so that nobody finds this phone gone
        old.filter { it !in new }.forEach { e.removeRelay(it) }
    }

    /** Whether something goes through a relay right now. */
    private fun relayed() = live.any { c -> runCatching { c.paths().firstOrNull { it.isSelected }?.isRelay }.getOrNull() == true }

    /** Ends everything. Blocks for a moment. */
    fun shutdown() {
        down = true
        doors.clear()
        val e = endpoint
        endpoint = null
        runBlocking { withTimeoutOrNull(3000) {
            watches.forEach { runCatching { it.stop() }; it.destroy() }
            live.forEach { runCatching { it.close(0, "bye".toByteArray()) } }
            if (e != null) runCatching { e.shutdown() }
        } }
        scope.cancel()
        e?.destroy()
    }

    companion object {
        /** Told to one who is not paired (any more). */
        const val STRANGER = "not paired"
        private val all by lazy { RelayMode.defaultMode().use { m -> m.relayMap().use { it.urls() } } }
        /** The relays there are. What another phone names is used only if it is one of them. */
        fun relays(): List<String> = runCatching { all }.getOrDefault(emptyList())

        /** The relay to use. The one in use stays unless another is clearly nearer: a change costs a moment. */
        fun pickRelay(times: Map<String, Double>, now: String?): String? {
            val best = times.minByOrNull { it.value } ?: return now
            val t = times[now]
            return if (t != null && t < best.value * 1.5 + 0.02) now else best.key
        }

        /** url to seconds, of those that answer. All at once, so it takes as long as the slowest. */
        suspend fun relayTimes(urls: List<String>): Map<String, Double> = coroutineScope {
            urls.map { u -> async(Dispatchers.IO) { relayTime(u)?.let { u to it } } }.awaitAll().filterNotNull().toMap()
        }

        /** Seconds for one round trip, or null. Timed on the TLS greeting: a mobile network may answer the TCP one itself. */
        private fun relayTime(url: String, tries: Int = 2, timeout: Int = 2500): Double? {
            var best: Double? = null
            repeat(tries) {
                try {
                    val u = URI(url)
                    val host = u.host.trimEnd('.')
                    val port = if (u.port > 0) u.port else 443
                    Socket().use { raw ->
                        raw.tcpNoDelay = true
                        raw.connect(InetSocketAddress(host, port), timeout)
                        raw.soTimeout = timeout
                        (SSLSocketFactory.getDefault() as SSLSocketFactory).createSocket(raw, host, port, true).use { s ->
                            val t = System.nanoTime()
                            (s as SSLSocket).startHandshake()
                            best = minOf(best ?: 99.0, (System.nanoTime() - t) / 1e9)
                        }
                    }
                } catch (_: Exception) { if (best == null) return null }
            }
            return best
        }
    }
}

/** Addresses, without ever asking a name server. */
object Addrs {
    private val V4 = Regex("""(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})""")
    private val V6 = Regex("""[0-9a-fA-F:]{2,39}""")
    private val FAR = Regex("""(rmnet|r_rmnet|v4-rmnet|ccmni|pdp|ppp|tun|wwan|seth|clat|v4-|dummy|ipsec|lo).*""")
    private val WIFI = Regex("""(wlan|swlan|ap|p2p|softap|wl).*""")

    /** Loopback counts as a network. For tests: it has as many addresses as one likes, and iroh does not look for them. */
    @Volatile internal var loop = false

    fun ip(s: String): InetAddress? = when {
        V4.matches(s) -> if (s.split('.').all { it.toInt() < 256 }) InetAddress.getByName(s) else null
        ':' in s && V6.matches(s) -> runCatching { InetAddress.getByName(s) }.getOrNull()
        else -> null
    }

    /** "ip:port" or "[ip]:port" as two parts, or null. */
    fun split(s: String): Pair<InetAddress, Int>? {
        if (s.length > 60) return null
        val port = s.substringAfterLast(':', "").takeIf { it.length in 1..5 && it.all(Char::isDigit) }?.toInt()?.takeIf { it in 1..65535 } ?: return null
        return ip(s.substringBeforeLast(':').removePrefix("[").removeSuffix("]"))?.let { it to port }
    }

    /** What another phone says about where it is: only what can be another phone's address, and not many. */
    fun clean(l: List<String>): List<String> = l.asSequence().take(20).filter { s ->
        split(s)?.first?.let { (loop || !it.isLoopbackAddress) && !it.isAnyLocalAddress && !it.isMulticastAddress && !it.isLinkLocalV6() && it.address.first() != 255.toByte() } == true
    }.distinct().take(6).toList()

    private fun InetAddress.isLinkLocalV6() = this is Inet6Address && isLinkLocalAddress       // useless without the interface

    private fun cards() = runCatching { NetworkInterface.getNetworkInterfaces()?.toList() }.getOrNull().orEmpty()
        .filter { n -> runCatching { n.isUp && !n.isLoopback }.getOrDefault(false) && !FAR.matches(n.name) }

    /** This phone's own IPv4 addresses on Wi-Fi, hotspot, Wi-Fi Direct and cables. */
    fun mine(): List<String> = cards().sortedBy { !WIFI.matches(it.name) }
        .flatMap { n -> n.inetAddresses.toList().filterIsInstance<Inet4Address>().filter { !it.isLoopbackAddress }.mapNotNull { it.hostAddress } }

    /** Whether it is an address of this phone at this moment. */
    fun here(s: String): Boolean = ip(s)?.let { a -> loop && a.isLoopbackAddress || runCatching { NetworkInterface.getByInetAddress(a) }.getOrNull() != null } == true

    /** Changes when this phone is on other networks, but not when an address on the same one is only renewed. */
    fun nets(): String = runCatching { NetworkInterface.getNetworkInterfaces()?.toList() }.getOrNull().orEmpty().flatMap { n ->
        n.inetAddresses.toList().filter { !it.isLoopbackAddress && !it.isLinkLocalAddress }.map { a -> n.name + " " + if (a is Inet4Address) a.hostAddress else a.address.take(8) }
    }.distinct().sorted().joinToString()

    /** Whether that address is on a network this phone is in too, or can only be nearby. */
    fun near(a: InetAddress): Boolean {
        if (a.isLoopbackAddress || a.isLinkLocalAddress || a.isSiteLocalAddress || a is Inet6Address && a.address[0].toInt() and 0xfe == 0xfc) return true
        return cards().any { n -> n.interfaceAddresses.any { i -> i.address != null && same(i.address.address, a.address, i.networkPrefixLength.toInt()) } }
    }

    private fun same(a: ByteArray, b: ByteArray, bits: Int): Boolean {
        if (a.size != b.size || bits !in 1..a.size * 8) return false
        return (0 until bits).all { (a[it / 8].toInt() xor b[it / 8].toInt()) and (0x80 shr it % 8) == 0 }
    }
}
