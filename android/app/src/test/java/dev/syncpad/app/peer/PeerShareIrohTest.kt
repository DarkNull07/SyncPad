package dev.syncpad.app.peer

import android.content.Context
import android.net.Uri
import android.os.Looper
import androidx.test.core.app.ApplicationProvider
import dev.syncpad.app.App
import dev.syncpad.app.freePort
import dev.syncpad.app.net.IrohNode
import dev.syncpad.app.p2p.Item
import dev.syncpad.app.p2p.P2p
import org.junit.After
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.net.InetSocketAddress
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.random.Random

/** The transfers over the connections SyncPad really makes: two phones on this computer, through iroh. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class PeerShareIrohTest {
    private val app get() = ApplicationProvider.getApplicationContext<App>()

    inner class Phone(val name: String, private val key: ByteArray = Random.nextBytes(32)) {
        val book = PeerBook(app.getSharedPreferences(name, Context.MODE_PRIVATE))
        val saved = CopyOnWriteArrayList<ByteArray>()
        val texts = CopyOnWriteArrayList<String>()
        lateinit var node: IrohNode; lateinit var net: IrohPeers; lateinit var share: PeerShare
        fun up() {
            node = IrohNode({ key }, local = true)
            net = IrohPeers(node, { name }, { book.all }, nearbyAt = InetSocketAddress(freePort()), nearbyTargets = { emptyList<InetSocketAddress>() })
            share = PeerShare(app, app.hub, net, book, P2p(app, app.hub))
            share.save = { _, w -> val o = ByteArrayOutputStream(); w(o); saved += o.toByteArray(); null }
            share.copied = { t, _ -> texts += t }
            node.start()
            await("$name is up") { node.port != 0 && net.me.isNotEmpty() }
        }
        fun knows(o: Phone) = book.put(Peer(o.net.me, o.name, auto = true, addrs = o.node.locals()))
        fun down() { net.shutdown(); node.shutdown() }
    }
    private val a by lazy { Phone("Ada") }
    private val b by lazy { Phone("Ben") }
    @After fun down() { a.down(); b.down() }

    private fun await(what: String, ms: Long = 60_000, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + ms
        while (!ok()) { check(System.currentTimeMillis() < end) { "timed out: $what" }; shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(5)); Thread.sleep(5) }
    }
    private fun file(name: String, d: ByteArray) = Uri.parse("content://x/$name").also { shadowOf(app.contentResolver).registerInputStreamSupplier(it) { ByteArrayInputStream(d) } }

    @Test fun thereAndBackAndAfterADropout() {
        a.up(); b.up(); a.knows(b); b.knows(a)
        val x = List(20) { Random(it).nextBytes(300_000) }; val big = Random(99).nextBytes(150_000_000)
        val t = System.nanoTime()
        a.share.send(a.book.all[0], x.mapIndexed { i, d -> file("$i", d) })
        b.share.sendText(b.book.all[0], "hello")
        await("small ones") { b.saved.size == 20 && a.texts.size == 1 && a.share.rows.filter { it.item.out }.all { it.item.state == Item.DONE } }
        println("PEER real: 20 small files after ${(System.nanoTime() - t) / 1_000_000} ms, connecting included")
        x.zip(b.saved).forEach { (p, q) -> assertArrayEquals(p, q) }
        val s = System.nanoTime()
        a.share.send(a.book.all[0], listOf(file("big", big)))
        await("big") { b.saved.size == 21 && !a.share.rows.any { !it.item.over } }
        println("PEER real: 150 MB in ${(System.nanoTime() - s) / 1_000_000} ms")
        assertArrayEquals(big, b.saved[20])
        // The connection ends in the middle, a few times.
        a.share.send(a.book.all[0], listOf(file("again", big)))
        repeat(4) { n ->
            await("moving $n") { b.share.rows.first().let { it.item.name == "again" && (it.moved > (n + 1) * 20_000_000L || it.item.over) } }
            (if (n % 2 == 0) a else b).let { it.net.drop(it.book.all[0].id) }
        }
        await("again") { b.saved.size == 22 && a.share.rows.all { it.item.over } }
        assertArrayEquals(big, b.saved[21])
        assertEquals(22, b.share.rows.count { it.item.state == Item.DONE && !it.item.out })
    }

    @Test fun oneIsNotThereYet() {
        b.up(); a.up(); a.knows(b); b.knows(a); b.down()
        a.share.send(a.book.all[0], listOf(file("later", ByteArray(1000) { 7 })))
        val end = System.currentTimeMillis() + 4000
        await("a moment") { System.currentTimeMillis() > end }
        assertEquals(Item.ASKING, a.share.rows.single().item.state)
        b.up(); b.knows(a); b.net.greet()
        await("arrived") { b.saved.size == 1 && a.share.rows.single().item.state == Item.DONE }
    }
}
