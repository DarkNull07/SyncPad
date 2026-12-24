package dev.syncpad.app.peer

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.database.MatrixCursor
import android.net.Uri
import android.os.Looper
import android.provider.OpenableColumns
import androidx.test.core.app.ApplicationProvider
import dev.syncpad.app.App
import dev.syncpad.app.FakeLaptop
import dev.syncpad.app.net.Phase
import dev.syncpad.app.p2p.Item
import dev.syncpad.app.p2p.P2p
import dev.syncpad.app.p2p.P2pWire
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.security.MessageDigest
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.TimeUnit
import kotlin.random.Random

/** Two phones on this computer, each with the real transfers, over a connection that can be cut anywhere. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class PeerShareTest {
    private val app get() = ApplicationProvider.getApplicationContext<App>()
    private val hub get() = app.hub
    private val air = Ether()

    inner class Phone(val id: String, val name: String, val p2p: P2p = P2p(app, hub)) {
        val net = FakeNet(id, air)
        val book = PeerBook(app.getSharedPreferences(name, Context.MODE_PRIVATE))
        val saved = CopyOnWriteArrayList<Pair<String, ByteArray>>()
        val texts = CopyOnWriteArrayList<Pair<String, Boolean>>()
        var share: PeerShare = start()
        fun start(): PeerShare = PeerShare(app, hub, net, book, p2p).also { s ->
            s.save = { n, write -> val o = ByteArrayOutputStream(); write(o); saved += n to o.toByteArray(); Uri.parse("content://saved/$n") }
            s.copied = { t, secret -> texts += t to secret }
            s.free = { 1L shl 40 }
            s.waits = listOf(50, 100, 200, 400, 800)
        }
        val other get() = book.all.single()
        fun yes(always: Boolean = false) { await("question") { share.question != null }; share.answer(share.question!!, true, always) }
        fun states(out: Boolean) = share.rows.filter { it.item.out == out }.map { it.item.state }
        fun arrived() = share.rows.isNotEmpty() && share.rows.filter { it.item.out }.all { it.item.state == Item.DONE }
    }

    private lateinit var a: Phone
    private lateinit var b: Phone
    private fun two(p2p: P2p = P2p(app, hub), auto: Boolean = false) {
        a = Phone("a".repeat(64), "First phone", p2p); b = Phone("b".repeat(64), "Second phone")
        a.net.other = b.net; b.net.other = a.net
        a.book.put(Peer(b.id, b.name)); b.book.put(Peer(a.id, a.name, auto = auto))
    }
    @After fun down() { air.cut(); hub.link.stop() }

    private fun idle() { shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(50)) }
    private fun await(what: String, ms: Long = 20000, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + ms
        while (!ok()) { check(System.currentTimeMillis() < end) { "timed out: $what\n${a.share.rows.map { it.item }}\n${b.share.rows.map { it.item }}" }; idle(); Thread.sleep(5) }
    }
    private fun still(ms: Long = 300) { val end = System.currentTimeMillis() + ms; while (System.currentTimeMillis() < end) { idle(); Thread.sleep(5) } }
    private fun hash(b: ByteArray) = PeerWire.hex(MessageDigest.getInstance("SHA-256").digest(b))

    // ---- files of another app
    class Docs : ContentProvider() {
        class Doc(var size: Long, var stamp: Long?)
        companion object { val all = HashMap<String, Doc>() }
        override fun onCreate() = true
        override fun query(u: Uri, p: Array<String>?, s: String?, a: Array<String>?, o: String?) = all[u.lastPathSegment]?.let { d ->
            MatrixCursor(arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE, "last_modified")).apply { addRow(arrayOf<Any?>(u.lastPathSegment, d.size.takeIf { it >= 0 }, d.stamp)) } }
        override fun getType(u: Uri) = null
        override fun insert(u: Uri, v: ContentValues?) = null
        override fun delete(u: Uri, s: String?, a: Array<String>?) = 0
        override fun update(u: Uri, v: ContentValues?, s: String?, a: Array<String>?) = 0
    }
    private var docs = false
    private fun file(name: String, size: Long, stamp: Long? = null, open: () -> InputStream): Uri {
        if (!docs) { docs = true; Docs.all.clear(); Robolectric.setupContentProvider(Docs::class.java, "docs") }
        Docs.all[name] = Docs.Doc(size, stamp)
        return Uri.parse("content://docs/$name").also { shadowOf(app.contentResolver).registerInputStreamSupplier(it) { open() } }
    }
    private fun file(name: String, blob: ByteArray, stamp: Long? = null, size: Long = blob.size.toLong()) = file(name, size, stamp) { ByteArrayInputStream(blob) }
    private fun blob(n: Int, seed: Int = n) = Random(seed).nextBytes(n)

    // ---- what a hostile phone could say
    private fun say(from: Phone, to: Phone, vararg m: String): List<String> {
        val l = from.net.open(to.id)!!
        val out = ArrayList<String>()
        val t = kotlin.concurrent.thread(isDaemon = true) { try { for (s in m) { l.send(s.toByteArray()); out += String(l.recv()) } } catch (_: IOException) { out += "hung up" } }
        val end = System.currentTimeMillis() + 8000
        while (t.isAlive && System.currentTimeMillis() < end) { idle(); Thread.sleep(2) }
        check(!t.isAlive) { "no answer to ${m.last()}" }
        l.close()
        return out
    }

    @Test fun aWholeBatch() {
        two()
        val x = blob(3_000_001); val y = ByteArray(0); val z = blob(700_000)
        a.share.send(a.other, listOf(file("holiday.jpg", x), file("empty.txt", y), file("notes.bin", z, size = -1)))
        await("question") { b.share.question != null }
        assertEquals("First phone wants to send you 3 files", b.p2p.title(b.share.question!!))
        assertEquals("Waiting for an answer on Second phone", P2pWire.words(a.share.rows[0].item, there = true, online = false))
        assertTrue("nothing is fetched before the answer", b.saved.isEmpty())
        assertTrue("it stays while the other person decides", a.share.busy)
        b.yes()
        await("all") { a.arrived() && b.states(false).all { it == Item.DONE } }
        assertEquals(listOf("holiday.jpg", "empty.txt", "notes.bin"), b.saved.map { it.first })
        listOf(x, y, z).zip(b.saved).forEach { (p, q) -> assertArrayEquals(p, q.second) }
        assertEquals("Saved in Downloads/SyncPad", hub.notice)
        assertEquals(1, b.share.rows.count { it.item.name == "holiday.jpg" && it.uri != null })
        await("rest") { !a.share.busy && !b.share.busy }
        b.share.clear(); assertTrue(b.share.rows.isEmpty())
        // Said again by a sender that heard nothing: known, not asked, not fetched.
        val it = a.share.rows[0].item
        val r = say(a, b, PeerWire.offer(it.batch.substringAfter(' '), listOf(it)).toString()).single()
        assertEquals(Item.DONE, JSONObject(r).getJSONArray("items").getJSONObject(0).getString("state"))
        still(); assertTrue(b.share.question == null && b.saved.size == 3)
    }

    @Test fun cutTwentyTimes() {
        for (stamp in listOf(7L, null)) {
            two(auto = true)
            val x = blob(40_000_000)
            var opened = 0
            val u = file("film.mp4", x.size.toLong(), stamp) { opened++; ByteArrayInputStream(x) }
            val rnd = Random(5); val before = air.cuts.get(); val bytes = air.bytes.get()
            air.budget.set(rnd.nextLong(3_000_000))
            a.share.send(a.other, listOf(u))
            var seen = before
            await("arrived", 90_000) {
                val n = air.cuts.get()
                if (n != seen) { seen = n; if (n - before < 20) air.budget.set(rnd.nextLong(100, 4_000_000)) }
                a.arrived()
            }
            val cut = air.cuts.get() - before
            assertTrue("$cut cuts", cut >= 20 || air.bytes.get() - bytes >= x.size && cut >= 10)
            assertEquals(hash(x), hash(b.saved.single().second))
            val sent = air.bytes.get() - bytes
            println("PEER cut $cut times, opened $opened times, sent ${sent / 1000} kB for ${x.size / 1000} kB")
            assertTrue("goes on where it was: $sent", sent < x.size * 1.6)
        }
    }

    /** Small files, so that the cuts fall between the messages as well. Each arrives once, whatever was lost. */
    @Test fun cutBetweenTheMessages() {
        repeat(25) { round ->
            two(auto = round % 2 == 0)
            val rnd = Random(round)
            val blobs = List(5) { blob(rnd.nextInt(1, 3000), round * 10 + it) }
            var seen = air.cuts.get(); val first = seen
            air.budget.set(rnd.nextLong(1500))
            a.share.send(a.other, blobs.mapIndexed { i, x -> file("r$round-$i", x) })
            await("round $round", 60_000) {
                val n = air.cuts.get()
                if (n != seen) { seen = n; if (n - first < 12) air.budget.set(rnd.nextLong(4000)); a.net.tell(Way.NEARBY); b.net.tell(Way.NEARBY) }      // it connects again
                b.share.question?.let { b.share.answer(it, true) }
                a.arrived() && b.states(false).all { it == Item.DONE }
            }
            still(50)
            assertEquals("round $round", blobs.map(::hash), b.saved.map { hash(it.second) })
            assertEquals(5, b.share.rows.size)
        }
    }

    @Test fun textDoesNotWaitAndSecretsStaySecret() {
        two(auto = true)
        air.slow = 60
        a.share.send(a.other, listOf(file("big.bin", blob(30_000_000))))
        await("moving") { b.share.rows.any { it.moved > 600_000 } }
        a.share.sendText(a.other, "K\u00e4se \uD83E\uDDC0 " + "\u0001".repeat(1000), secret = true)
        await("text") { b.texts.isNotEmpty() }
        assertEquals(Item.ACCEPTED, b.share.rows.first { !it.item.clip }.item.state)
        assertEquals(("K\u00e4se \uD83E\uDDC0 " + "\u0001".repeat(1000)) to true, b.texts.single())
        await("it says how far it is") { a.share.rows.any { !it.item.clip && it.moved > 600_000 } }
        air.slow = 0
        await("both") { a.arrived() }
        val most = "\u20ac".repeat(P2pWire.MAX_TEXT)
        a.share.sendText(a.other, most)
        await("long") { b.texts.size == 2 }
        assertEquals(most to false, b.texts[1])
        a.share.sendText(a.other, most + "x")
        assertEquals("That is too much text. Send it as a file", hub.notice)
    }

    @Test fun decliningPuttingOffAndAlways() {
        two()
        a.share.send(a.other, listOf(file("a.txt", blob(10)), file("b.txt", blob(10))))
        await("question") { b.share.question != null }
        val q = b.share.question!!
        b.share.putOff(q)
        assertNull(b.share.question); assertEquals(1, b.share.questions.size)
        a.net.tell(Way.DIRECT); still()                                  // offered again: still put off
        assertNull(b.share.question)
        b.share.askAgain(q.batch)
        b.share.answer(b.share.question!!, false)
        await("declined") { a.states(true).all { it == Item.DECLINED } }
        assertEquals("Declined on Second phone", P2pWire.words(a.share.rows[0].item, true, false))
        a.share.sendText(a.other, "one"); a.share.sendText(a.other, "two")
        await("two questions") { b.share.questions.size == 2 }
        b.share.answer(b.share.questions[0], true, always = true)
        assertTrue(b.other.auto)
        await("both, and from now on") { b.texts.size == 2 }
        a.share.sendText(a.other, "three")
        await("without a question") { b.texts.size == 3 }
        a.share.resend(a.share.rows.filter { it.item.state == Item.DECLINED })
        await("sent again") { b.saved.size == 2 }
    }

    @Test fun cancelFromEitherSide() {
        two(auto = true)
        air.slow = 30
        a.share.send(a.other, listOf(file("1.bin", blob(30_000_000)), file("2.bin", blob(1000))))
        await("moving") { b.share.rows.any { it.moved > 0 } }
        a.share.cancel(a.share.rows.first { it.item.name == "1.bin" })
        await("gone there, and the next one came") { b.share.rows.first { it.item.name == "1.bin" }.item.let { it.state == Item.CANCELLED && it.why == "sender" } && b.saved.size == 1 }
        a.share.send(a.other, listOf(file("3.bin", blob(30_000_000))))
        await("moving") { b.share.rows.first().let { it.item.name == "3.bin" && it.moved > 0 } }
        b.share.cancel(b.share.rows.first())
        await("told") { a.share.rows.first { it.item.name == "3.bin" }.item.let { it.state == Item.CANCELLED && it.why == "receiver" } }
        // Cancelled while the other phone is away: it is told once it is back.
        b.book.edit(a.id) { it.copy(auto = false) }
        a.share.send(a.other, listOf(file("4.bin", blob(100))))
        await("question") { b.share.question != null }
        air.up(false, a.net, b.net)
        a.share.cancel(a.share.rows.first()); still()
        assertNotNull(b.share.question)
        air.up(true, a.net, b.net)
        await("no question any more") { b.share.question == null }
        assertEquals(listOf("2.bin"), b.saved.map { it.first })
        await("rest") { !a.share.busy && !b.share.busy }
    }

    @Test fun whatCanGoWrongWithAFile() {
        two(auto = true)
        fun why(name: String) = listOf(a, b).map { p -> p.share.rows.firstOrNull { it.item.name == name }?.item?.let { if (it.state == Item.FAILED) it.why else it.state } }
        a.share.send(a.other, listOf(file("gone", 10) { throw IOException("gone") }, file("longer", blob(20), size = 10), file("shorter", blob(5), size = 10), file("fine", blob(10))))
        await("each its own reason") { why("gone") == listOf("read", "read") && why("longer") == listOf("changed", "changed") && why("shorter") == listOf("changed", "changed") && why("fine") == listOf("done", "done") }
        b.share.free = { 1000 }
        a.share.send(a.other, listOf(file("no room", blob(5000))))
        await("space") { why("no room") == listOf("space", "space") }
        b.share.free = { 1L shl 40 }
        val save = b.share.save
        b.share.save = { n, write -> save(n) { o -> write(object : java.io.OutputStream() { override fun write(x: Int) = throw IOException("disk"); override fun write(d: ByteArray, off: Int, len: Int) = throw IOException("disk") }); o.flush() } }
        a.share.send(a.other, listOf(file("no disk", blob(5000))))
        await("save") { why("no disk") == listOf("save", "save") }
        b.share.save = save
        // One bit wrong on the way: never kept.
        air.filter = { d -> if (d[0] == PeerWire.DATA && d.size == 5001) d.copyOf().also { it[77] = (it[77] + 1).toByte() } else d }
        a.share.send(a.other, listOf(file("broken", blob(5000))))
        await("hash") { why("broken") == listOf("hash", "hash") }
        assertEquals(listOf("fine"), b.saved.map { it.first })
        assertEquals("This phone has no free space left", P2pWire.words(b.share.rows.first { it.item.name == "no room" }.item, true, false))
    }

    /** The other half would be from another file. With the time of the last change it is noticed at once, without by looking again. */
    @Test fun aFileThatChangedDuringADropout() {
        for (stamp in listOf(1L, null)) {
            two(auto = true)
            var x = blob(40_000_000)
            val u = file("log.txt", x.size.toLong(), stamp) { ByteArrayInputStream(x) }
            air.budget.set(25_000_000)
            a.share.send(a.other, listOf(u))
            val cut = air.cuts.get()
            await("cut") { if (air.cuts.get() > cut && air.up) { air.up(false); x = blob(40_000_000, 9); if (stamp != null) Docs.all["log.txt"]!!.stamp = 2 }; !air.up }
            still(100); air.up(true, a.net, b.net)
            await("noticed") { a.states(true) == listOf(Item.FAILED) && b.states(false) == listOf(Item.FAILED) }
            assertEquals("changed changed", "${a.share.rows[0].item.why} ${b.share.rows[0].item.why}")
            assertTrue(b.saved.isEmpty())
        }
    }

    @Test fun aHostilePhone() {
        two()
        val c = "c".repeat(64)
        a.share.send(a.other, listOf(file("mine.txt", blob(100))))
        await("offered") { b.share.question != null }
        val i = a.share.rows[0].item; val batch = i.batch.substringAfter(' ')
        // A third phone that is paired with the first one, and knows the words, gets and changes nothing.
        a.book.put(Peer(c, "Third phone"))
        val third = FakeNet(c, air).also { it.other = a.net }
        val x = Phone(c, "Third phone").also { it.net.other = a.net }
        assertTrue(third.me == x.id)
        for (m in listOf(PeerWire.get(i.id, 0), PeerWire.answer(batch, true)))
            assertEquals("gone", JSONObject(say(x, a, m.toString()).single()).getString("why"))
        say(x, a, PeerWire.saved(i.id).toString(), PeerWire.cancel(i.id).toString())
        assertEquals(Item.ASKING, a.share.rows[0].item.state)
        // The right phone, but nonsense.
        assertEquals("gone", JSONObject(say(b, a, PeerWire.get("ab".repeat(16), 0).toString()).single()).getString("why"))
        say(b, a, PeerWire.saved(i.id).toString())
        assertEquals("not fetched, so not saved", Item.ASKING, a.share.rows[0].item.state)
        for (m in listOf("hello", "", "{", "[]", "{}", """{"a":"get"}""", """{"a":"offer"}""", """{"a":"x"}""", "[".repeat(100_000), "{\"a\":" + "[".repeat(50_000), "{\"a\":\"offer\",\"b\":\"" + "x".repeat(300_000) + "\"}"))
            assertEquals(1, say(a, b, m).size)
        fun offer(n: Int, id: (Int) -> String = { "%08x".format(it) }, b: String = "00000001", more: String = "") =
            """{"a":"offer","b":"$b","items":[${(0 until n).joinToString(",") { """{"id":"${id(it)}","kind":"file","name":"../../x/ph\u202eoto.jpg","size":5$more}""" }}]}"""
        val before = b.share.rows.size
        for (m in listOf(offer(51), offer(0), offer(2, { "00000001" }), offer(1, { "../x" }), offer(1, b = "?"), offer(1, more = ",\"size\":-7").replace("\"size\":5,", ""), offer(1).replace("\"size\":5", "\"size\":99999999999999999")))
            assertEquals(m.take(80), "bad", JSONObject(say(a, b, m).single()).getString("why"))
        assertEquals(before, b.share.rows.size)
        say(a, b, offer(1))
        assertEquals("photo.jpg", b.share.rows[0].item.name)
        // A batch cannot grow after it was asked about.
        assertEquals(Item.CANCELLED, JSONObject(say(a, b, offer(2)).single()).getJSONArray("items").getJSONObject(1).getString("state"))
        // Not without end.
        for (n in 2..6) say(a, b, offer(50, { "%08x".format(n * 1000 + it) }, "0000000$n"))
        assertTrue(b.share.rows.count { !it.item.over } <= 200)
        // More bytes than it said, or from the wrong place.
        val evil = object { var at = 0L }
        val real = a.net.onLine
        a.net.onLine = { _, l -> runCatching { while (true) { val m = JSONObject(String(l.recv())); if (m.getString("a") == "get") { evil.at = m.getLong("at"); l.send(PeerWire.go(5, 0, false).toString().toByteArray()); repeat(50) { l.send(ByteArray(1000) { 32 }) } } else l.send(PeerWire.ok().toString().toByteArray()) } } }
        b.share.answer(b.share.questions.first { it.name == "photo.jpg" && it.count == 1 }, true)
        await("too much") { b.share.rows.any { it.item.state == Item.FAILED && it.item.why == "changed" } }
        a.net.onLine = real
        assertTrue(b.saved.isEmpty())
    }

    @Test fun waitsForTheOtherPhone() {
        two()
        air.up(false)
        a.share.send(a.other, listOf(file("later.txt", blob(5000))))
        await("said so") { a.share.rows.isNotEmpty() }
        assertEquals("Waits until SyncPad is opened on Second phone", P2pWire.words(a.share.rows[0].item, there = false, online = false))
        still(500)
        assertTrue("for a moment it may still come", a.share.busy)
        shadowOf(Looper.getMainLooper()).idleFor(130, TimeUnit.SECONDS)
        await("nothing is held while it only waits") { !a.share.busy }
        assertEquals(listOf(Item.ASKING), a.states(true))
        val tries = a.net.calls.get(); shadowOf(Looper.getMainLooper()).idleFor(1, TimeUnit.HOURS); still(1000)
        assertTrue("not tried over and over", a.net.calls.get() - tries <= 1)
        air.up(true, a.net)
        await("asked") { b.share.question != null }
        // Answered while they are apart. It is fetched as soon as they meet.
        air.up(false, a.net, b.net)
        b.yes()
        still(1500)
        await("does not hold anything") { !b.share.busy }
        air.up(true, b.net)
        await("arrived") { a.arrived() && b.saved.size == 1 }
        // Nobody comes for a day.
        air.up(false, a.net, b.net)
        a.share.sendText(a.other, "old news")
        shadowOf(Looper.getMainLooper()).idleFor(25, TimeUnit.HOURS)
        await("expired") { a.share.rows[0].item.let { it.state == Item.FAILED && it.why == "expired" } }
        air.up(true, a.net, b.net); still()
        assertNull(b.share.question)
    }

    @Test fun eitherOneIsRestarted() {
        two()
        a.share.send(a.other, listOf(file("x.txt", blob(5000))))
        await("question") { b.share.question != null }
        b.share = b.start()
        assertNull(b.share.question)
        b.net.tell(Way.NEARBY)                                           // it sees the other one, which may not have noticed anything
        await("asked again") { b.share.question != null }
        val old = a.share
        a.share = a.start()                                              // now the sender knows nothing of it
        b.yes()
        await("said") { b.share.rows[0].item.let { it.state == Item.FAILED && it.why == "restarted" } }
        assertEquals(1, old.rows.size)
        assertTrue(b.saved.isEmpty())
        await("rest") { !b.share.busy }
    }

    @Test fun bothSendAtOnceAndForgetting() {
        two(auto = true); a.book.edit(b.id) { it.copy(auto = true) }
        val x = List(4) { blob(4_000_000, it) }; val y = List(4) { blob(3_000_000, 50 + it) }
        a.share.send(a.other, x.mapIndexed { i, d -> file("x$i", d) }); b.share.send(b.other, y.mapIndexed { i, d -> file("y$i", d) })
        await("both") { a.share.rows.size == 8 && b.share.rows.size == 8 && (a.share.rows + b.share.rows).all { it.item.state == Item.DONE } }
        assertEquals(x.map(::hash), b.saved.map { hash(it.second) }); assertEquals(y.map(::hash), a.saved.map { hash(it.second) })
        air.slow = 30
        a.share.send(a.other, listOf(file("long", blob(30_000_000))))
        await("moving") { b.share.rows.any { it.item.name == "long" && it.moved > 0 } }
        a.share.forgot(b.id); a.book.forget(b.id)
        assertEquals("The other phone is not paired any more", P2pWire.words(a.share.rows.first { it.item.name == "long" }.item, true, true))
        await("ended there too") { b.share.rows.first { it.item.name == "long" }.item.over || b.share.rows.first { it.item.name == "long" }.lost }
        a.share.resend(a.share.rows.filter { it.item.name == "long" })
        assertEquals("Second phone is not paired any more", hub.notice)
        await("rest") { !a.share.busy }
    }

    // ================================================================ through the laptop
    private fun FakeLaptop.tell(s: String) = control!!.send(s.toByteArray())
    private fun FakeLaptop.next(what: String, a: String): JSONObject {
        val end = System.currentTimeMillis() + 8000
        while (true) { idle(); val m = told.poll(10, TimeUnit.MILLISECONDS); if (m != null && m.optString("t") == "p2p" && m.optString("a") == a) return m; check(System.currentTimeMillis() < end) { "no $what" } }
    }
    private fun FakeLaptop.said(): Pair<FakeLaptop.View, JSONObject> { await("the laptop is asked") { views.isNotEmpty() }; val v = views.poll()!!; return v to v.said("p2p") }
    private fun FakeLaptop.with(r: String, live: Boolean = true) = tell("""{"t":"phones","on":true,"list":[{"h":"0a","name":"Another name","live":$live,"r":"$r"},{"h":"0b","name":"Second phone","live":true}]}""")
    private fun meet(pc: FakeLaptop) {
        hub.checkUpdates = false; hub.foreground(); hub.pair(pc.laptop)
        await("laptop") { hub.status.phase == Phase.CONNECTED && pc.control != null }
        hub.p2p.save = { n, write -> val o = ByteArrayOutputStream(); write(o); a.saved += n to o.toByteArray(); null }
    }

    @Test fun throughTheLaptopExactlyOnce(): Unit = FakeLaptop().use { pc ->
        two(hub.p2p); meet(pc)
        pc.with(""); await("list") { hub.p2p.others != null }
        air.up(false, a.net, b.net)
        a.share.send(a.other, listOf(file("one.txt", blob(50)), file("two.txt", blob(60))))
        still(3000)
        assertTrue("an older laptop does not say who is who, and a name proves nothing", pc.views.isEmpty() && a.share.rows.size == 2)
        pc.with(PeerWire.hint(b.id), live = false); still(500)
        assertTrue("not there either", pc.views.isEmpty())
        pc.with(PeerWire.hint(b.id))
        val (v, m) = pc.said()
        assertEquals("send 0a 2", "${m["a"]} ${m["to"]} ${m.getJSONArray("files").length()}")
        val d = m.getString("d")
        assertTrue(a.share.rows.isEmpty()); assertEquals(2, hub.p2p.rows.size)
        assertEquals("Goes through the laptop. Waiting for an answer on Second phone", P2pWire.words(hub.p2p.rows[0].item, true, true))
        // The direct way comes back at that very moment.
        air.up(true, a.net, b.net); still(500)
        assertNull(b.share.question)
        assertEquals("moved", JSONObject(say(b, a, PeerWire.answer(d, true).toString()).single()).getString("why"))
        v.json("""{"t":"ok","ids":["1","2"]}""")
        await("ids") { hub.p2p.rows.map { it.item.id } == listOf("1", "2") }
        pc.with(PeerWire.hint(b.id)); still(500)
        assertEquals("the first upload, and nothing said a second time", "put 1", pc.views.poll()!!.said("p2p").let { "${it["a"]} ${it["id"]}" })
        assertTrue(pc.views.isEmpty())
        assertTrue(hub.p2p.rows.all { it.item.way == Item.MOVED } && a.share.rows.isEmpty())
        // On the other phone: once through the laptop, and what may still come directly is not asked about.
        b.p2p.told(JSONObject("""{"t":"p2p","a":"items","items":[{"id":"1","b":"bb","dir":"in","kind":"file","name":"one.txt","size":50,"who":"First phone","state":"asking","full":true,"d":"$d","r":"${PeerWire.hint(a.id)}"}]}"""))
        assertEquals(1, b.p2p.questions.size)
        val late = PeerWire.offer(d, listOf(Item("aa".repeat(16), "", true, false, "one.txt", 50, "x"))).toString()
        assertEquals("moved", JSONObject(say(a, b, late).single()).getJSONArray("items").getJSONObject(0).getString("state"))
        assertTrue(b.share.rows.isEmpty())
    }

    /** The first offer had arrived, only nobody could hear the answer. */
    @Test fun theQuestionIsNotAskedTwice(): Unit = FakeLaptop().use { pc ->
        two(hub.p2p); meet(pc)
        fun item(d: String, state: String = "asking", id: String = "1", b: String = "bb") = JSONObject("""{"t":"p2p","a":"items","items":[{"id":"$id","b":"$b","dir":"in","kind":"file","name":"one.txt","size":50,"who":"First phone","state":"$state","full":true,"d":"$d","r":"${PeerWire.hint(a.id)}"}]}""")
        a.share.send(a.other, listOf(file("one.txt", blob(50))))
        await("question") { b.share.question != null }
        air.up(false, a.net, b.net)
        pc.with(PeerWire.hint(b.id))
        val (v, m) = pc.said()
        val d = m.getString("d")
        v.json("""{"t":"ok","ids":["1"]}""")
        // Not answered yet: the laptop's takes its place.
        b.p2p.told(item(d))
        assertTrue(b.share.rows.isEmpty() && b.share.questions.isEmpty() && b.p2p.question != null)
        // Answered here while it could not be told: said to the laptop without asking.
        air.up(true, a.net, b.net)
        a.share.send(a.other, listOf(file("two.txt", blob(50)))); await("next") { b.share.question != null }
        air.up(false, a.net, b.net)
        b.yes()
        var e = ""
        await("the laptop again") { pc.views.poll()?.said("p2p")?.optString("d")?.let { if (it.isNotEmpty()) e = it }; e.isNotEmpty() }
        assertNotEquals(d, e)
        b.p2p.told(item(e, id = "2", b = "cc"))
        pc.next("answer", "answer").let { assertEquals("cc", it.getString("b")); assertTrue(it.getBoolean("ok")) }
        assertTrue(b.share.rows.isEmpty())
        assertEquals("only the first one", "bb", b.p2p.question!!.batch)
        // "Always" given to the phone counts on this way too.
        b.book.edit(a.id) { it.copy(auto = true) }
        b.p2p.told(item("ee".repeat(16), id = "3", b = "dd"))
        assertEquals("dd", pc.next("answer", "answer").getString("b"))
    }

    @Test fun whatTheLaptopRefusesWaitsHere(): Unit = FakeLaptop().use { pc ->
        two(hub.p2p); meet(pc)
        air.up(false, a.net, b.net)
        a.share.sendText(a.other, "hello", secret = true)
        pc.with(PeerWire.hint(b.id))
        val (v, m) = pc.said()
        assertTrue(m.getString("a") == "clip" && m.getBoolean("secret") && m.getString("d").length == 32)
        v.json("""{"t":"err","s":"The laptop does not have enough free space for this"}""")
        await("back") { a.share.rows.size == 1 && hub.p2p.rows.isEmpty() }
        assertEquals(Item.DIRECT, a.share.rows[0].item.way)
        pc.with(PeerWire.hint(b.id)); still(2500)
        assertTrue("not a second time", pc.views.isEmpty())
        air.up(true, a.net, b.net)
        b.yes()
        await("directly after all") { b.texts == listOf("hello" to true) && a.arrived() }
        // Reached in time, or answered already: never through the laptop.
        a.share.sendText(a.other, "quick"); b.yes(); await("text") { b.texts.size == 2 }
        still(2500)
        assertTrue(pc.views.isEmpty())
    }
}
