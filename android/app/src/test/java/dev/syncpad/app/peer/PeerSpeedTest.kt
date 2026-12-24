package dev.syncpad.app.peer

import android.content.Context
import android.net.Uri
import android.os.Looper
import androidx.test.core.app.ApplicationProvider
import computer.iroh.BiStream
import computer.iroh.Connection
import computer.iroh.Endpoint
import computer.iroh.EndpointAddr
import computer.iroh.EndpointOptions
import computer.iroh.presetN0
import dev.syncpad.app.App
import dev.syncpad.app.p2p.Item
import dev.syncpad.app.p2p.P2p
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.DataInputStream
import java.io.DataOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest
import kotlin.concurrent.thread
import kotlin.random.Random

/** How fast the transfers are on this computer, over plain TCP and over real iroh. The numbers are printed; only the content is checked. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class PeerSpeedTest {
    private val app get() = ApplicationProvider.getApplicationContext<App>()
    private fun idle() { shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(1)) }

    private open class Net(override val me: String, val dial: () -> Line) : PeerNet {
        override fun open(peer: String, timeoutMs: Long): Line? = try { dial() } catch (_: IOException) { null }
        override fun way(peer: String) = Way.NEARBY
        override fun greet() {}
        override fun drop(peer: String) {}
        override var onLine: (String, Line) -> Unit = { _, l -> l.close() }
        override var onWay: (String, Way) -> Unit = { _, _ -> }
        override fun invite(ask: (String, (Boolean) -> Unit) -> Unit, done: (Peer?, String) -> Unit): PeerCode? = null
        override fun join(code: PeerCode, done: (Peer?, String) -> Unit) {}
        override fun cancelPairing() {}
    }

    private class Tcp(private val s: Socket) : Line {
        private val i = DataInputStream(s.getInputStream().buffered(65536)); private val o = DataOutputStream(s.getOutputStream().buffered(65536))
        init { s.tcpNoDelay = true }
        override fun send(d: ByteArray, off: Int, len: Int) { o.writeInt(len); o.write(d, off, len); o.flush() }
        override fun recv() = ByteArray(i.readInt()).also { i.readFully(it) }
        override fun close() = s.close()
    }

    private class Iroh(bi: BiStream) : Line {
        private val tx = bi.send(); private val rx = bi.recv()
        private fun <T> io(f: suspend () -> T): T = try { runBlocking { f() } } catch (e: Exception) { throw IOException(e) }
        override fun send(d: ByteArray, off: Int, len: Int) = io { tx.writeAll(java.nio.ByteBuffer.allocate(4 + len).putInt(len).put(d, off, len).array()) }
        override fun recv(): ByteArray = io { val n = java.nio.ByteBuffer.wrap(rx.readExact(4u)).int; if (n == 0) ByteArray(0) else rx.readExact(n.toUInt()) }
        override fun close() { runCatching { io { tx.finish() } }; runCatching { io { rx.stop(0u) } } }
    }

    private fun run(what: String, a: Net, b: Net, size: Long, frame: Int, count: Int = 1): Double {
        val hub = app.hub
        val books = listOf(a to b, b to a).map { (x, y) -> PeerBook(app.getSharedPreferences("$what${x.me.take(3)}", Context.MODE_PRIVATE)).also { it.put(Peer(y.me, "Other", auto = true)) } }
        val from = PeerShare(app, hub, a, books[0], P2p(app, hub)); val to = PeerShare(app, hub, b, books[1], P2p(app, hub))
        val block = Random(1).nextBytes(1 shl 20)
        fun source() = object : InputStream() {
            var at = 0L
            override fun read() = if (at >= size) -1 else block[(at++ % block.size).toInt()].toInt() and 255
            override fun read(d: ByteArray, off: Int, len: Int): Int {
                if (at >= size) return -1
                val p = (at % block.size).toInt(); val n = minOf(len.toLong(), (block.size - p).toLong(), size - at).toInt()
                System.arraycopy(block, p, d, off, n); at += n; return n
            }
        }
        val want = MessageDigest.getInstance("SHA-256").also { d -> val s = source(); val buf = ByteArray(1 shl 20); while (true) { val n = s.read(buf); if (n < 0) break; d.update(buf, 0, n) } }.digest()
        val sums = ArrayList<ByteArray>()
        to.free = { 1L shl 40 }
        to.save = { _, w -> val d = MessageDigest.getInstance("SHA-256"); w(java.security.DigestOutputStream(java.io.OutputStream.nullOutputStream(), d).also { it.on(count > 1) }); sums += d.digest(); null }
        from.frame = frame
        val uris = List(count) { i -> Uri.parse("content://x/$i").also { shadowOf(app.contentResolver).registerInputStreamSupplier(it) { source() } } }
        val t = System.nanoTime()
        from.send(books[0].all[0], uris)
        while (from.rows.size < count || from.rows.any { !it.item.over }) { idle(); Thread.sleep(1); check(System.nanoTime() - t < 120e9) { "slow: ${from.rows.map { it.item }}" } }
        val s = (System.nanoTime() - t) / 1e9
        assertEquals(count, from.rows.count { it.item.state == Item.DONE })
        if (count > 1) sums.forEach { org.junit.Assert.assertArrayEquals(want, it) }
        val speed = size * count / 1e6 / s
        println("PEER $what, frames of ${(frame + 1) / 1024} kB, $count x ${size / 1000} kB: ${speed.toInt()} MB/s (${"%.2f".format(s)} s)")
        return speed
    }

    @Test fun overTcp() {
        lateinit var a: Net; lateinit var b: Net
        val door = ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))
        b = Net("b".repeat(64)) { throw IOException("not here") }
        // Both dial; the first byte says who.
        fun dial(me: Int) = Socket("127.0.0.1", door.localPort).let { it.getOutputStream().write(me); Tcp(it) }
        a = Net("a".repeat(64)) { dial(0) }
        val bb = Net("b".repeat(64)) { dial(1) }; b = bb
        thread(isDaemon = true) { while (!door.isClosed) { val s = runCatching { door.accept() }.getOrNull() ?: break; thread(isDaemon = true) { if (s.getInputStream().read() == 0) b.onLine(a.me, Tcp(s)) else a.onLine(b.me, Tcp(s)) } } }
        for (kb in listOf(64, 256, 512, 1024)) run("tcp", a, b, 600_000_000, kb * 1024 - 1)
        run("tcp", a, b, 200_000, PeerWire.FRAME, 50)
        door.close()
    }

    @Test fun overIroh() {
        val alpn = "syncpad-speed".toByteArray()
        val (x, y) = List(2) { runBlocking { Endpoint.bind(EndpointOptions(preset = presetN0(), alpns = listOf(alpn))) } }
        try {
            lateinit var there: Connection
            val t = thread { there = runBlocking { y.acceptNext()!!.accept().connect() } }
            val port = y.boundSockets().first { !it.startsWith("[") }.substringAfterLast(':')
            val here = runBlocking { x.connect(EndpointAddr(y.id(), null, listOf("127.0.0.1:$port")), alpn) }
            t.join()
            // As the real ones are, a stream only exists for the other side once something was said on it.
            val a = Net(x.id().toString()) { Iroh(runBlocking { here.openBi() }) }
            val b = Net(y.id().toString()) { Iroh(runBlocking { there.openBi() }) }
            fun serve(c: Connection, me: Net, from: Net) = thread(isDaemon = true) { runCatching { while (true) { val bi = runBlocking { c.acceptBi() }; thread(isDaemon = true) { me.onLine(from.me, Iroh(bi)) } } } }
            serve(here, a, b); serve(there, b, a)
            for (kb in listOf(64, 256, 512, 1024)) run("iroh", a, b, 300_000_000, kb * 1024 - 1)
            run("iroh", a, b, 200_000, PeerWire.FRAME, 50)
        } finally { runBlocking { x.shutdown(); y.shutdown() } }
    }
}
