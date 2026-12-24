package dev.syncpad.app.peer

import dev.syncpad.app.freePort
import dev.syncpad.app.net.Addrs
import dev.syncpad.app.net.IrohNode
import org.junit.After
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.io.IOException
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.security.SecureRandom
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** Phones that talk through real iroh on this computer, without relays or lookups: addresses alone have to do. */
class IrohPeersTest {
    class Phone(val name: String, val key: ByteArray = ByteArray(32).also { SecureRandom().nextBytes(it) }, near: InetSocketAddress = InetSocketAddress(freePort()), targets: () -> List<InetSocketAddress> = { emptyList() },
                air: Air = Air(), codeLife: Long = 120_000, idle: Long = 60_000, local: Boolean = true, val kept: MutableMap<String, String> = ConcurrentHashMap()) {
        val book = ConcurrentHashMap<String, Peer>()
        val ways = CopyOnWriteArrayList<Pair<String, Way>>()
        val forgotten = CopyOnWriteArrayList<String>()
        val node = IrohNode({ key }, kept::get, kept::set, local)
        val net = IrohPeers(node, { name }, { book.values.toList() }, { id, r, a, t -> book.computeIfPresent(id) { _, p -> p.copy(relay = r, addrs = a, seen = t) } }, { book[it.id] = it }, air, near, targets, codeLife, idle)
        val me get() = net.me

        init {
            net.onLine = { _, l -> try { while (true) l.send(l.recv()) } catch (_: IOException) { } finally { l.close() } }       // says everything back
            net.onWay = { p, w -> ways += p to w }
            net.onForgotten = { forgotten += it }
            node.start()
            await("$name is up") { node.port != 0 && net.me.isNotEmpty() }
        }

        fun knows(o: Phone, addrs: List<String> = o.node.locals()) { book[o.me] = Peer(o.me, o.name, addrs = addrs) }
        fun down() { net.shutdown(); node.shutdown() }
    }

    private val phones = CopyOnWriteArrayList<Phone>()
    private fun phone(name: String, p: Phone = Phone(name)) = p.also { phones += it }
    private fun pair(): Pair<Phone, Phone> = (phone("Ada") to phone("Ben")).also { (a, b) -> a.knows(b); b.knows(a) }
    private fun Line.echoes(s: String) { send(s.toByteArray()); assertEquals(s, String(recv())) }
    private fun Phone.says(o: Phone, s: String = "hi") = (net.open(o.me) ?: error("$name does not reach ${o.name}")).run { echoes(s); close() }

    @Before fun network() = assumeTrue("needs some network", Addrs.mine().isNotEmpty())
    @After fun down() { phones.forEach { it.down() }; Addrs.loop = false }

    private class Result { val q = LinkedBlockingQueue<Pair<Peer?, String>>(); val done = { p: Peer?, w: String -> q.put(p to w) }; fun get(s: Long = 30) = q.poll(s, TimeUnit.SECONDS) ?: error("no result") }

    /** As if scanned: through the text in the picture. */
    private fun scan(c: PeerCode) = (PeerCodes.read(PeerCodes.text(c)) as PeerCodes.Read.Phone).code

    /** Closed while SyncPad is, and the same phone afterwards. */
    @Test fun theEndpointNapsWhenNobodyNeedsIt() {
        val (a, b) = pair(); a.says(b); val me = a.node.id; val port = a.node.port
        assertFalse("in use", kotlinx.coroutines.runBlocking { a.node.nap() }); assertFalse(a.node.napping)
        a.net.drop(b.me); await("dropped") { kotlinx.coroutines.runBlocking { a.node.nap() } }
        assertTrue(a.node.napping); assertEquals(me, a.node.id)
        a.says(b); assertEquals(me, a.node.id); assertEquals("so that others still find it", port, a.node.port)
        a.net.drop(b.me); await("again") { kotlinx.coroutines.runBlocking { a.node.nap() } }
        a.node.start(); await("up") { a.node.port != 0 }; b.says(a)
    }

    @Test fun pairing() {
        val a = phone("Ada"); val b = phone("Ben\n\u202Ex")
        val ra = Result(); val rb = Result(); val asked = LinkedBlockingQueue<String>()
        val code = a.net.invite({ n, answer -> asked.put(n); answer(true) }, ra.done)!!
        b.net.join(scan(code), rb.done)
        val (pb, wb) = rb.get(); val (pa, wa) = ra.get()
        assertEquals("" to "", wa to wb)
        assertEquals("Ben x", asked.poll())
        assertEquals(b.me, pa!!.id); assertEquals(a.me, pb!!.id); assertEquals("Ada", pb.name)
        assertEquals(setOf(b.me), a.book.keys.toSet()); assertEquals(setOf(a.me), b.book.keys.toSet())
        // They find each other by themselves afterwards, and either can start.
        await("connected") { a.net.way(b.me) == Way.NEARBY && b.net.way(a.me) == Way.NEARBY }
        a.says(b); b.says(a)
        // The code is worth nothing now.
        val c = phone("Cleo"); val rc = Result()
        c.net.join(scan(code), rc.done)
        assertEquals(null to "used", rc.get())
    }

    @Test fun pairingRefused() {
        val a = phone("Ada"); val b = phone("Ben")
        val ra = Result(); val rb = Result()
        val code = a.net.invite({ _, _ -> fail("asked") }, ra.done)!!
        b.net.join(code.copy(secret = "00".repeat(16)), rb.done)
        assertEquals(null to "old", rb.get())
        a.net.join(code, rb.done); assertEquals("self", rb.get().second)
        assertNull("joining ends one's own code quietly", ra.q.poll(300, TimeUnit.MILLISECONDS))

        // The person says no; after that the code is used.
        val again = a.net.invite({ _, answer -> answer(false) }, ra.done)!!
        b.net.join(scan(again), rb.done)
        assertEquals("declined", rb.get().second); assertEquals("declined", ra.get().second)
        b.net.join(scan(again), rb.done)
        assertEquals("used", rb.get().second)
        assertTrue(a.book.isEmpty() && b.book.isEmpty())
        // Nobody there.
        val gone = phone("Gone"); val old = gone.net.invite({ _, _ -> }, {_, _ -> })!!
        gone.down()
        b.net.join(old, rb.done)
        assertEquals("unreachable", rb.get().second)
    }

    @Test fun pairingWrongTries() {
        val a = phone("Ada"); val b = phone("Ben")
        val ra = Result(); val rb = Result()
        val code = a.net.invite({ _, _ -> fail("asked") }, ra.done)!!
        repeat(5) { b.net.join(code.copy(secret = "%032x".format(it)), rb.done); assertEquals("old", rb.get().second) }
        assertEquals(null to "old", ra.get())
        b.net.join(code, rb.done)
        assertEquals("used", rb.get().second)
    }

    @Test fun pairingTooLate() {
        val a = phone("Ada", Phone("Ada", codeLife = 1500)); val b = phone("Ben")
        val ra = Result(); val rb = Result()
        val code = a.net.invite({ _, _ -> fail("asked") }, ra.done)!!
        assertEquals("late", ra.get().second)
        b.net.join(scan(code), rb.done)
        assertEquals("old", rb.get().second)
        b.net.join(code.copy(until = System.currentTimeMillis() - 3_600_000), rb.done)
        assertEquals("old", rb.get().second)
    }

    @Test fun pairingStopped() {
        val a = phone("Ada"); val b = phone("Ben"); val c = phone("Cleo")
        val ra = Result(); val rb = Result(); val rc = Result()
        val asked = CountDownLatch(1)
        a.net.invite({ _, _ -> asked.countDown() }, ra.done)!!.let { code ->
            b.net.join(scan(code), rb.done)
            assertTrue(asked.await(10, TimeUnit.SECONDS))
            // Somebody else is too late, also while the person still thinks.
            c.net.join(scan(code), rc.done)
            assertEquals("used", rc.get().second)
        }
        b.net.cancelPairing()                       // the one who scanned stops
        assertEquals("declined", ra.get().second)
        val again = CountDownLatch(1)
        b.net.join(scan(a.net.invite({ _, _ -> again.countDown() }, ra.done)!!), rb.done)
        assertTrue(again.await(10, TimeUnit.SECONDS))
        a.net.cancelPairing()                       // the one who shows the code stops
        assertEquals("declined", rb.get().second)
        assertTrue(ra.q.isEmpty() && rb.q.isEmpty() && a.book.isEmpty() && b.book.isEmpty())
    }

    @Test fun strangersAreRefused() {
        val a = phone("Ada"); val b = phone("Ben")
        val heard = CopyOnWriteArrayList<String>()
        a.net.onLine = { p, l -> heard += p; l.close() }
        b.knows(a)
        val t = System.currentTimeMillis()
        assertNull(b.net.open(a.me, 5000))
        assertTrue("says so at once", System.currentTimeMillis() - t < 4000)
        assertNull(b.net.open("ab".repeat(32), 1000))
        assertTrue(heard.isEmpty())
        await("told") { a.me in b.forgotten }
        assertEquals(Way.NONE, a.net.way(b.me))
    }

    @Test fun bothDialAtOnce() {
        val (a, b) = pair()
        repeat(20) { n ->
            val go = CountDownLatch(1)
            val bad = CopyOnWriteArrayList<Throwable>()
            val lines = listOf(a to b, b to a).flatMap { (x, y) -> (1..3).map { i -> thread { try {
                go.await()
                val l = x.net.open(y.me) ?: error("not reached")
                for (k in 0 until 20) { l.echoes("${x.name} $n $i $k"); if (k % 5 == 0) Thread.sleep(20) }      // long enough for the two connections to be sorted out
                l.close()
            } catch (e: Throwable) { bad += e } } } }
            go.countDown()
            lines.forEach { it.join(20_000) }
            assertTrue("round $n: $bad", bad.isEmpty())
            assertFalse(lines.any { it.isAlive })
            await("one connection in round $n: ${a.net.connections(b.me)} ${b.net.connections(a.me)}") { a.net.connections(b.me) == 1 && b.net.connections(a.me) == 1 }
            a.net.drop(b.me)
            await("gone") { b.net.connections(a.me) == 0 }
        }
    }

    @Test fun bigFramesAndManyStreams() {
        val (a, b) = pair()
        val big = ByteArray(Line.MAX).also { SecureRandom().nextBytes(it) }
        listOf(a to b, b to a).map { (x, y) -> thread {
            val l = x.net.open(y.me)!!
            repeat(8) { l.send(big); assertArrayEquals(big, l.recv()) }
            l.send(ByteArray(0)); assertEquals(0, l.recv().size)
            l.send(big, 5, 10); assertArrayEquals(big.copyOfRange(5, 15), l.recv())
            assertThrows(IllegalArgumentException::class.java) { l.send(ByteArray(Line.MAX + 1)) }
            l.close()
            assertThrows(IOException::class.java) { l.recv() }
        } }.forEach { it.join(60_000); assertFalse(it.isAlive) }
        repeat(100) { a.says(b, "$it") }             // finished streams do not use up the allowance
        // Closing lets go of whoever waits.
        val l = a.net.open(b.me)!!
        val end = LinkedBlockingQueue<Throwable>()
        thread { try { l.recv() } catch (e: Throwable) { end += e } }
        Thread.sleep(200); l.close()
        assertTrue(end.poll(3, TimeUnit.SECONDS) is IOException)
    }

    @Test fun comesBack() {
        var (a, b) = pair()
        val l = a.net.open(b.me)!!
        l.echoes("one")
        assertEquals(Way.NEARBY, a.net.way(b.me))
        val port = b.node.port
        b.down()
        assertThrows(IOException::class.java) { l.recv() }
        await("noticed") { a.net.way(b.me) == Way.NONE }
        assertNull(a.net.open(b.me, 1500))
        // The same phone, started again: its port stayed, so the remembered address is still good.
        val b2 = phone("Ben", Phone("Ben", b.key, kept = b.kept)); b2.knows(a)
        assertEquals(port, b2.node.port)
        a.says(b2)
        await("told") { a.ways.map { it.second }.takeLast(3) == listOf(Way.NEARBY, Way.NONE, Way.NEARBY) }
    }

    @Test fun forgetting() {
        val (a, b) = pair()
        val l = a.net.open(b.me)!!
        l.echoes("one")
        a.book.remove(b.me); a.net.drop(b.me)
        assertThrows(IOException::class.java) { l.recv() }
        await("told") { a.me in b.forgotten }
        assertNull(b.net.open(a.me, 3000)); assertNull(a.net.open(b.me, 3000))
    }

    @Test fun hintsAreLearned() {
        val (a, b) = pair()
        a.book.computeIfPresent(b.me) { _, p -> p.copy(seen = 0) }; b.knows(a, emptyList())
        a.says(b)
        await("learned") { b.book[a.me]!!.addrs == a.node.locals() && a.book[b.me]!!.seen > 0 }
    }

    @Test fun rests() {
        val a = phone("Ada", Phone("Ada", idle = 800)); val b = phone("Ben", Phone("Ben", idle = 800))
        a.knows(b); b.knows(a)
        a.says(b)
        a.net.state(front = false, keep = true)
        Thread.sleep(1500)
        assertEquals("the other one is in front", Way.NEARBY, b.net.way(a.me))
        val l = a.net.open(b.me)!!.also { it.echoes("one") }
        b.net.state(front = false, keep = true)
        Thread.sleep(1500)
        l.echoes("still"); l.close()
        await("both rest") { a.net.connections(b.me) == 0 && b.net.connections(a.me) == 0 }
        b.says(a)                                    // reachable all the same
        a.net.state(front = false, keep = false)
        await("rests") { a.net.connections(b.me) == 0 }
        Thread.sleep(500)
        assertNull(b.net.open(a.me, 2000))
        a.net.state(front = true, keep = false)
        b.says(a)
    }

    /** Two phones that can call each other, as on one Wi-Fi, but remember nothing useful. */
    @Test fun foundNearby() {
        val here = Addrs.mine().first(); val pa = freePort(); val pb = freePort()
        val a = phone("Ada", Phone("Ada", near = InetSocketAddress(pa), targets = { listOf(InetSocketAddress(here, pb)) }))
        val b = phone("Ben", Phone("Ben", near = InetSocketAddress(pb), targets = { listOf(InetSocketAddress(here, pa)) }))
        val c = phone("Cleo", Phone("Cleo", targets = { listOf(InetSocketAddress(here, pa)) }))
        a.knows(b, emptyList()); b.knows(a, listOf("10.255.255.1:9")); c.knows(a, emptyList())
        b.net.state(front = true, keep = false)
        a.says(b)
        assertEquals(Way.NEARBY, b.net.way(a.me))
        assertNull("not known there, so not answered", c.net.open(a.me, 3000))
    }

    /** A Wi-Fi Direct link: addresses that came after the endpoint and that iroh knows nothing of. The owner is not told the other's. */
    private fun linked(): Pair<Phone, Phone> {
        Addrs.loop = true
        val port = freePort()
        return phone("Owner", Phone("Owner", near = InetSocketAddress(OWNER, port))) to phone("Client", Phone("Client", near = InetSocketAddress(CLIENT, port)))
    }

    @Test fun linkThatCameLater() {
        val (o, c) = linked()
        o.knows(c, listOf("10.255.255.1:${c.node.port}")); c.knows(o, listOf("10.255.255.2:${o.node.port}"))
        assertNull(c.net.open(o.me, 1000))
        o.net.hint(OWNER, null); c.net.hint(CLIENT, OWNER)
        await("connected", 5000) { o.net.way(c.me) == Way.NEARBY && c.net.way(o.me) == Way.NEARBY }
        o.says(c); c.says(o)
        assertTrue("$OWNER:${o.node.port}" in o.node.locals())
        o.net.hint("", null)
        assertFalse("$OWNER:${o.node.port}" in o.node.locals())
    }

    @Test fun linkWithAnotherPort() {
        val (o, c) = linked()
        o.knows(c, emptyList()); c.knows(o, listOf("10.255.255.2:9"))
        o.net.state(front = true, keep = false); c.net.state(front = true, keep = false)
        o.net.hint(OWNER, null); c.net.hint(CLIENT, OWNER)
        await("connected", 8000) { o.net.way(c.me) == Way.NEARBY && c.net.way(o.me) == Way.NEARBY }
    }

    /** The code is older than the link, and either end may be the one that shows it. */
    @Test fun pairingOverALink() {
        for (ownerShows in listOf(true, false)) for (linkFirst in listOf(true, false)) {
            val (o, c) = linked()
            o.net.state(front = true, keep = false); c.net.state(front = true, keep = false)
            val (a, b) = if (ownerShows) o to c else c to o
            val ra = Result(); val rb = Result()
            val code = scan(a.net.invite({ _, answer -> answer(true) }, ra.done)!!).copy(addrs = listOf("10.255.255.1:9"))
            fun link() { o.net.hint(OWNER, null); c.net.hint(CLIENT, OWNER) }
            if (linkFirst) link()
            b.net.join(code, rb.done)
            if (!linkFirst) { Thread.sleep(1500); link() }
            assertEquals("owner shows $ownerShows, link first $linkFirst", "" to "", rb.get().second to ra.get().second)
            await("connected") { o.net.way(c.me) == Way.NEARBY }
        }
    }

    @Test fun tagsSayNothing() {
        val a = "aa".repeat(32); val b = "bb".repeat(32)
        assertEquals(8, Nearby.tag(1, a, b).size)
        assertFalse(Nearby.tag(1, a, b).contentEquals(Nearby.tag(2, a, b)))
        assertFalse(Nearby.tag(1, a, b).contentEquals(Nearby.tag(1, b, a)))
    }

    /** As on a hotspot without internet: the plain address leads nowhere, only the detour does. */
    @Test fun aroundTheWrongNetwork() {
        val a = phone("Ada")
        val real = InetAddress.getByName(Addrs.mine().first())
        val detoured = CopyOnWriteArrayList<DatagramSocket>()
        val b = phone("Ben", Phone("Ben", air = object : Air() {
            override fun astray(to: InetAddress) = to.hostAddress == real.hostAddress
            override fun bind(s: DatagramSocket, to: InetAddress) { detoured += s }
        }))
        val d = Detour(InetSocketAddress(real, a.node.port), Air(), b.node.port)
        a.knows(b, emptyList()); b.knows(a, emptyList())
        val c = kotlinx.coroutines.runBlocking { b.node.connect(a.me, null, listOf(d.addr), IrohPeers.ALPN) }
        assertEquals(d.addr, c.paths().first { it.isSelected }.remoteAddr)
        c.close(0, ByteArray(0)); d.close()
        b.knows(a)
        b.says(a)
        val big = ByteArray(Line.MAX)
        b.net.open(a.me)!!.run { repeat(10) { send(big); assertEquals(big.size, recv().size) }; close() }
        assertTrue(detoured.isNotEmpty())
        assertEquals(Way.NEARBY, b.net.way(a.me))
        b.net.drop(a.me)
        await("closed") { detoured.all { it.isClosed } }
    }

    @Test fun nothingIsLeftBehind() {
        fun mine() = Thread.getAllStackTraces().keys.count { it.name.startsWith("syncpad-") }
        val before = mine()
        repeat(5) {
            val a = Phone("Ada"); val b = Phone("Ben"); a.knows(b); b.knows(a)
            val l = a.net.open(b.me)!!; l.echoes("x")
            a.net.invite({ _, _ -> }, { _, _ -> })
            a.net.greet()
            val t = System.currentTimeMillis()
            a.down(); b.down()
            assertTrue(System.currentTimeMillis() - t < 7000)
            assertThrows(IOException::class.java) { l.recv() }
        }
        await("threads: $before, now ${mine()}") { mine() <= before }
    }

    private fun lone(a: Phone): Process = ProcessBuilder(File(System.getProperty("java.home"), "bin/java").path, "-cp", System.getProperty("java.class.path"),
        "dev.syncpad.app.peer.LonePhone", a.me, a.node.locals().joinToString(",")).redirectError(File.createTempFile("syncpad", ".txt").apply { deleteOnExit() }).start()

    /** Killed without a word, as when Android ends the app or the phone leaves the Wi-Fi. */
    @Test fun vanishes() {
        val a = phone("Ada")
        val child = lone(a)
        try {
            val (id, addrs) = child.inputStream.bufferedReader().readLine().split(' ')
            a.book[id] = Peer(id, "Lone", addrs = addrs.split(','))
            a.net.greet()                            // it may have called before it was known here, and been refused
            await("connected") { a.net.way(id) == Way.NEARBY }
            a.net.open(id)!!.run { echoes("there"); close() }
            Thread.sleep(6000)                       // so that it was not heard just now
            assertNotNull(a.net.open(id)?.also { it.echoes("still there"); it.close() })
            Thread.sleep(6000)
            child.destroyForcibly().waitFor()
            val t = System.currentTimeMillis()
            assertNull(a.net.open(id, 5000))
            await("noticed by the question") { a.net.way(id) == Way.NONE }
            println("noticed after ${System.currentTimeMillis() - t} ms when asked")
        } finally { child.destroyForcibly() }
    }

    /** A second greeting right after the first is not lost: what is known now may not have been known then. */
    @Test fun greetsAgainAfterThePause() {
        val (a, b) = phone("Ada") to phone("Ben")          // both have just greeted, and knew nobody
        Thread.sleep(300)
        a.knows(b); b.knows(a)
        a.net.greet(); a.net.greet()
        await("connected", 8000) { a.net.way(b.me) == Way.NEARBY }
        a.says(b)
    }

    /** The same, but nobody asks. */
    @Test fun vanishesUnasked() {
        val a = phone("Ada")
        val child = lone(a)
        try {
            val (id, addrs) = child.inputStream.bufferedReader().readLine().split(' ')
            a.book[id] = Peer(id, "Lone", addrs = addrs.split(','))
            a.net.open(id)!!.run { echoes("there"); close() }
            child.destroyForcibly().waitFor()
            val t = System.currentTimeMillis()
            await("noticed", 45_000) { a.net.way(id) == Way.NONE }
            println("noticed after ${System.currentTimeMillis() - t} ms by itself")
        } finally { child.destroyForcibly() }
    }

    /** With the real relays. Needs the internet, so only with -Pnet. */
    @Test fun throughRelays() {
        assumeTrue(System.getProperty("syncpad.net") == "true")
        val a = phone("Ada", Phone("Ada", local = false)); val b = phone("Ben", Phone("Ben", local = false))
        await("nearest relay", 30_000) { a.kept["irohRelay"] != null && b.kept["irohRelay"] != null && a.node.relay == a.kept["irohRelay"] }
        println("home ${a.node.relay}")
        // Only the relay is known; iroh may then find the direct path.
        a.book[b.me] = Peer(b.me, "Ben", relay = b.node.relay); b.book[a.me] = Peer(a.me, "Ada")
        a.says(b)
        println("ways ${a.ways}")
        // Nothing at all is known but the id: iroh's own lookup.
        a.net.drop(b.me)
        a.book[b.me] = Peer(b.me, "Ben")
        a.says(b)
    }
}

// Windows answers from 127.0.0.1 whichever loopback address was called, so only that one can be dialled.
private const val OWNER = "127.0.0.1"
private const val CLIENT = "127.0.0.6"

/** A phone in a process of its own, so that it can be killed. */
object LonePhone {
    @JvmStatic fun main(args: Array<String>) {
        val p = IrohPeersTest.Phone("Lone")
        p.book[args[0]] = Peer(args[0], "Ada", addrs = args[1].split(','))
        println(p.me + " " + p.node.locals().joinToString(","))
        Thread.sleep(120_000)
    }
}

private fun await(what: String, ms: Long = 15_000, ok: () -> Boolean) {
    val end = System.currentTimeMillis() + ms
    while (!ok()) { if (System.currentTimeMillis() > end) fail("timed out: $what"); Thread.sleep(20) }
}
