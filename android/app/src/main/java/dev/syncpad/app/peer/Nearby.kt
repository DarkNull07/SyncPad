package dev.syncpad.app.peer

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.wifi.WifiManager
import dev.syncpad.app.net.Addrs
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.io.Closeable
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.MulticastSocket
import java.net.NetworkInterface
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.security.SecureRandom
import kotlin.concurrent.thread

/** What only Android knows about the networks. This one does nothing, for tests. */
open class Air {
    /** While it is open, Wi-Fi lets through what is sent to everybody. */
    open fun ear(): Closeable? = null
    /** Sends over the network that holds this address, whichever Android prefers. */
    open fun bind(s: DatagramSocket, to: InetAddress) {}
    /** Whether iroh's own packets to this address would leave over another network. */
    open fun astray(to: InetAddress): Boolean = false
}

/** Android sends everything over the network with internet, so a hotspot or a Wi-Fi without it is missed unless asked for. */
class PhoneAir(private val ctx: Context) : Air() {
    private val cm = ctx.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager

    @Suppress("DEPRECATION")
    private fun network(a: InetAddress): Network? = cm.allNetworks.firstOrNull { n ->
        val caps = cm.getNetworkCapabilities(n) ?: return@firstOrNull false
        if (caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) || caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) return@firstOrNull false
        cm.getLinkProperties(n)?.routes?.any { !it.isDefaultRoute && it.matches(a) } == true
    }

    override fun ear(): Closeable? = runCatching {
        val l = (ctx.applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager).createMulticastLock("SyncPad")
        l.setReferenceCounted(false)
        l.acquire()
        Closeable { runCatching { l.release() } }
    }.getOrNull()

    override fun bind(s: DatagramSocket, to: InetAddress) { runCatching { network(to)?.bindSocket(s) } }
    override fun astray(to: InetAddress) = runCatching { network(to)?.let { it != cm.activeNetwork } }.getOrNull() ?: false
}

/**
 * Finds paired phones on the same network when their addresses changed and nothing on the internet can tell.
 *
 * For a few seconds a phone calls out small packets of tags. A tag is a hash of the day and both phones' ids, so only the
 * phone it is meant for can make anything of it, and tomorrow it is another. A phone that hears its tag knows the address
 * from the packet, and answers once, only to the caller. A tag proves nothing: it only says where iroh may try.
 *
 * With somebody it does not know yet, as while pairing, a phone uses the code's secret in place of the unknown id.
 *
 * Packet: kind(1: call, 2: answer), port of iroh(2), 8 tags of 8 bytes; those not needed are random.
 */
class Nearby(
    private val scope: CoroutineScope, private val port: () -> Int, private val pairs: () -> List<Pair>,
    private val air: Air = Air(), private val at: InetSocketAddress = InetSocketAddress(PORT), private val targets: (() -> List<InetSocketAddress>)? = null,
    private val found: (peer: String, addr: String) -> Unit,
) {
    /** Whom to look for: how this phone is called between the two, and how the other. */
    data class Pair(val me: String, val other: String)

    /** The other end of a link of just two phones, if known: called straight, also where nothing passes that is sent to everybody. */
    @Volatile var straight: InetAddress? = null
    private var ear: MulticastSocket? = null
    private var calling: Job? = null
    private var began = 0L
    private var front = false
    private val random = SecureRandom()
    private val answered = LinkedHashMap<String, Long>()

    /** Listens while SyncPad is in front. A waiting socket costs nothing; the lock is only held while calling. */
    @Synchronized fun front(on: Boolean) {
        front = on
        if (on) listen() else if (calling?.isActive != true) deaf()
    }

    /** Calls out for a few seconds. */
    @Synchronized fun call() {
        if (port() == 0 || pairs().isEmpty()) return
        val now = System.nanoTime() / 1_000_000
        if (calling?.isActive == true && now - began < 2000) return
        calling?.cancel()
        began = now
        listen()
        calling = scope.launch {
            val lock = air.ear()
            try {
                for (wait in longArrayOf(0, 300, 700, 1500, 2000)) { delay(wait); shout() }
                delay(1500)
            } finally { runCatching { lock?.close() }; quiet(this.coroutineContext[Job]) }
        }
    }

    @Synchronized private fun quiet(j: Job?) { if (calling === j) { calling = null; if (!front) deaf() } }
    @Synchronized fun stop() { front = false; calling?.cancel(); calling = null; deaf() }
    private fun deaf() { ear?.close(); ear = null }

    private fun listen() {
        val s = ear?.takeIf { !it.isClosed } ?: runCatching {
            MulticastSocket(null).apply { reuseAddress = true; bind(at) }.also { s ->
                ear = s
                thread(isDaemon = true, name = "syncpad-nearby") { hear(s) }
            }
        }.getOrNull() ?: return
        if (targets == null) cards().forEach { (n, _) -> runCatching { s.joinGroup(InetSocketAddress(GROUP, at.port), n) } }       // again on networks that are new
    }

    private fun cards(): List<kotlin.Pair<NetworkInterface, Inet4Address>> = Addrs.mine().mapNotNull { a ->
        val ip = InetAddress.getByName(a) as? Inet4Address ?: return@mapNotNull null
        runCatching { NetworkInterface.getByInetAddress(ip) }.getOrNull()?.let { it to ip }
    }

    private fun shout() {
        val packets = pairs().take(32).chunked(8).map { l -> packet(CALL, l) }
        straight?.let { a -> packets.forEach { p -> send(p, InetSocketAddress(a, at.port)) } }
        if (targets != null) { targets.invoke().forEach { to -> packets.forEach { p -> send(p, to) } }; return }
        for ((n, ip) in cards()) {
            val all = n.interfaceAddresses.firstOrNull { it.address == ip }?.broadcast
            packets.forEach { p ->
                if (all != null) send(p, InetSocketAddress(all, at.port)) { it.broadcast = true }
                runCatching { MulticastSocket(InetSocketAddress(ip, 0)).use { s -> air.bind(s, ip); s.networkInterface = n; s.timeToLive = 1; s.send(DatagramPacket(p, p.size, GROUP, at.port)) } }
            }
        }
    }

    private fun send(p: ByteArray, to: InetSocketAddress, first: (DatagramSocket) -> Unit = {}) {
        runCatching { DatagramSocket(InetSocketAddress(at.address, 0)).use { s -> air.bind(s, to.address); first(s); s.send(DatagramPacket(p, p.size, to)) } }
    }

    private fun packet(kind: Int, to: List<Pair>): ByteArray {
        val b = ByteArray(SIZE).also(random::nextBytes)
        ByteBuffer.wrap(b).put(kind.toByte()).putShort(port().toShort())
        to.forEachIndexed { i, p -> tag(day(), p.me, p.other).copyInto(b, 3 + i * 8) }
        return b
    }

    private fun hear(s: MulticastSocket) {
        val buf = ByteArray(SIZE + 1)
        while (!s.isClosed) {
            val p = DatagramPacket(buf, buf.size)
            runCatching { s.receive(p) }.onFailure { if (s.isClosed) return; Thread.sleep(200); return@onFailure }.getOrNull() ?: continue
            if (p.length != SIZE || buf[0].toInt() !in CALL..ANSWER) continue
            val from = heard(buf) ?: continue
            val port = ByteBuffer.wrap(buf, 1, 2).short.toInt() and 0xffff
            if (port == 0) continue
            runCatching { found(from.other, "${p.address.hostAddress}:$port") }
            if (buf[0].toInt() == CALL && mayAnswer(p.address.hostAddress!!)) send(packet(ANSWER, listOf(from)), InetSocketAddress(p.address, at.port))
        }
    }

    /** Whose call to this phone it is, if any. Yesterday's and tomorrow's tags count too: clocks differ. */
    private fun heard(b: ByteArray): Pair? {
        val tags = (0 until 8).map { b.copyOfRange(3 + it * 8, 11 + it * 8) }
        return pairs().take(32).firstOrNull { p -> (-1..1).any { d -> tag(day() + d, p.other, p.me).let { t -> tags.any { it.contentEquals(t) } } } }
    }

    private fun mayAnswer(ip: String): Boolean {
        val now = System.nanoTime() / 1_000_000
        answered.values.removeAll { now - it > 1000 }
        return ip !in answered && answered.size < 8 && answered.put(ip, now) == null
    }

    companion object {
        const val PORT = 47813
        private val GROUP: InetAddress = InetAddress.getByName("239.255.83.80")
        private const val CALL = 1
        private const val ANSWER = 2
        private const val SIZE = 3 + 8 * 8

        private fun day() = System.currentTimeMillis() / 86_400_000
        fun tag(day: Long, from: String, to: String): ByteArray = MessageDigest.getInstance("SHA-256").digest("syncpad near $day $from $to".toByteArray()).copyOf(8)
    }
}

/**
 * A way around Android's choice of network. iroh's socket goes wherever Android likes, which on a hotspot without internet
 * is mobile data. So iroh is given [addr] on loopback instead, and what it sends there leaves by a socket tied to the right network.
 */
class Detour(to: InetSocketAddress, air: Air, private val iroh: Int) : Closeable {
    private val here = DatagramSocket(InetSocketAddress(InetAddress.getByName("127.0.0.1"), 0))
    private val out = DatagramSocket()
    val addr = "127.0.0.1:${here.localPort}"

    init {
        runCatching { for (s in listOf(here, out)) { s.receiveBufferSize = 1 shl 20; s.sendBufferSize = 1 shl 20 } }
        air.bind(out, to.address)
        val back = InetSocketAddress(InetAddress.getByName("127.0.0.1"), iroh)
        pump(here, out, to) { it.port == iroh }          // other apps can reach loopback too
        pump(out, here, back) { it.address == to.address && it.port == to.port }
    }

    private fun pump(from: DatagramSocket, by: DatagramSocket, to: InetSocketAddress, ok: (DatagramPacket) -> Boolean) = thread(isDaemon = true, name = "syncpad-detour") {
        val buf = ByteArray(65535)
        while (!from.isClosed) {
            val p = DatagramPacket(buf, buf.size)
            if (runCatching { from.receive(p) }.isFailure) { if (!from.isClosed) Thread.sleep(50); continue }
            if (ok(p)) runCatching { by.send(DatagramPacket(buf, p.length, to)) }
        }
    }

    override fun close() { here.close(); out.close() }
}
