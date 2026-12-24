package dev.syncpad.app

import android.content.ClipData
import android.content.ClipboardManager
import android.graphics.Bitmap
import android.net.Uri
import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.test.core.app.ApplicationProvider
import dev.syncpad.app.net.Laptop
import dev.syncpad.app.net.Phase
import dev.syncpad.app.p2p.Item
import dev.syncpad.app.p2p.P2p
import dev.syncpad.app.ui.Root
import dev.syncpad.app.ui.Shell
import dev.syncpad.app.ui.Tab
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.ByteArrayInputStream
import java.io.File
import java.nio.file.Files
import java.security.MessageDigest
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread

/** Phone to phone on this phone: against a made-up laptop, and once against the real one with a second phone. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h891dp-420dpi")
class P2pTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()
    private val app get() = ApplicationProvider.getApplicationContext<App>()
    private val hub get() = app.hub
    private val p get() = hub.p2p
    private val saved = CopyOnWriteArrayList<Pair<String, ByteArray>>()
    private val notes get() = shadowOf(app.getSystemService(android.app.NotificationManager::class.java)).size()

    private val shell = object : Shell {
        override val hub get() = this@P2pTest.hub
        override fun haptic(ms: Int) {}
        override fun scan() {}
        override fun paste() {}
        override fun landscape(on: Boolean) {}
        override fun enableBluetooth() {}
        override fun discoverable() {}
        override fun allowFiles() {}
    }

    @Before fun up() { p.save = { n, write -> val o = java.io.ByteArrayOutputStream(); write(o); saved += n to o.toByteArray(); null } }
    @After fun down() { hub.link.stop() }

    private fun idle() { shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(50)) }
    private fun await(what: String, ms: Long = 10000, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + ms
        while (!ok()) { check(System.currentTimeMillis() < end) { "timed out: $what\n${p.rows.map { it.item }}" }; idle(); Thread.sleep(10) }
    }
    private fun save(name: String) {
        rule.waitForIdle()
        val v = rule.activity.window.decorView
        val b = Bitmap.createBitmap(v.width, v.height, Bitmap.Config.ARGB_8888)
        rule.runOnUiThread { v.draw(android.graphics.Canvas(b)) }
        File(System.getProperty("syncpad.shots")!!, "$name.png").apply { parentFile!!.mkdirs() }.outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }
    private fun content(name: String, blob: ByteArray): Uri = Uri.parse("content://other.app/$name").also { u -> shadowOf(app.contentResolver).registerInputStreamSupplier(u) { ByteArrayInputStream(blob) } }

    /** Otherwise the phone lets the laptop go once nothing is on its way. */
    private fun front() { hub.checkUpdates = false; hub.foreground() }
    private fun connect(pc: FakeLaptop) {
        hub.pair(pc.laptop)
        await("connect") { hub.status.phase == Phase.CONNECTED && pc.control != null }
        say(pc, """{"t":"phones","on":true,"list":[{"h":"0a0b0c0d","name":"Second phone","live":true},{"h":"01020304","name":"Tablet","live":false}]}""")
        await("phones") { p.others != null }
    }
    private fun say(pc: FakeLaptop, s: String) = pc.control!!.send(s.toByteArray())
    private fun item(id: String, dir: String, state: String, name: String = "holiday.jpg", size: Long = 11, why: String = "", full: Boolean = true, given: Long = 0, kind: String = "file", b: String = "b$id") =
        """{"id":"$id","b":"$b","dir":"$dir","kind":"$kind","name":"$name","size":$size,"who":"Second phone","state":"$state","why":"$why","full":$full,"given":$given}"""
    private fun items(pc: FakeLaptop, vararg i: String, ids: String? = null) = say(pc, """{"t":"p2p","a":"items",${ids?.let { "\"ids\":[$it]," } ?: ""}"items":[${i.joinToString(",")}]}""")
    /** The next file channel the phone opens. */
    private fun FakeLaptop.channel(): FakeLaptop.View { await("a file channel") { views.isNotEmpty() }; return views.poll()!! }
    private fun FakeLaptop.toldP2p(a: String): JSONObject {
        val end = System.currentTimeMillis() + 6000
        while (true) { idle(); val m = told.poll(20, java.util.concurrent.TimeUnit.MILLISECONDS); if (m != null && m.optString("t") == "p2p" && m.optString("a") == a) return m; check(System.currentTimeMillis() < end) { "phone did not say $a" } }
    }

    @Test fun saysHelloAndAsksThePerson(): Unit = FakeLaptop().use { pc ->
        connect(pc)
        assertEquals(1, pc.hellos.first().getInt("p2p"))
        assertEquals(listOf("Second phone", "Tablet"), p.others!!.map { it.name })
        items(pc, item("1", "in", "asking"), item("2", "in", "asking", "b.txt", b = "b1"), ids = "\"1\",\"2\"")
        await("question") { p.question != null }
        assertEquals("Second phone wants to send you 2 files", p.title(p.question!!))
        assertEquals("not in front, so a notification", 1, notes)
        assertTrue("nothing is fetched before the answer", pc.views.isEmpty() && saved.isEmpty())
        p.answer(p.question!!, ok = true, always = true)
        pc.toldP2p("answer").let { assertEquals("b1", it.getString("b")); assertTrue(it.getBoolean("ok") && it.getBoolean("always")) }
        assertNull(p.question)
        assertEquals(0, notes)
        front()
        // The first file, dropped half way.
        items(pc, item("1", "in", "accepted"))
        var v = pc.channel()
        assertEquals(0, v.said("p2p").getInt("at"))
        v.json("""{"t":"go","name":"holiday.jpg","size":11,"at":0}""")
        v.ch.send(" ".toByteArray())                                 // an empty one keeps the line open
        v.ch.send(" hello".toByteArray())
        v.ch.close()
        v = pc.channel()
        assertEquals("goes on where it was", 5, v.said("p2p").getInt("at"))
        v.json("""{"t":"go","name":"holiday.jpg","size":11,"at":5}""")
        v.ch.send("  world".toByteArray())
        v.json("""{"t":"done","size":11}""")
        assertEquals("1", pc.toldP2p("saved").getString("id"))
        assertEquals("holiday.jpg" to "hello world", saved.single().let { it.first to String(it.second) })
        // The laptop missed that: it is told again, and nothing is fetched twice.
        items(pc, item("1", "in", "accepted"))
        assertEquals("1", pc.toldP2p("saved").getString("id"))
        assertTrue(pc.views.isEmpty())
    }

    @Test fun sendsAndGoesOnAfterADrop(): Unit = FakeLaptop().use { pc ->
        connect(pc); front()
        p.send(p.others!![0], listOf(content("notes.txt", "0123456789".toByteArray())))
        var v = pc.channel()
        val m = v.said("p2p")
        assertEquals("send 0a0b0c0d notes.txt", "${m["a"]} ${m["to"]} ${m.getJSONArray("files").getJSONObject(0)["name"]}")
        items(pc, item("9", "out", "asking", "notes.txt", -1, full = false))       // the control connection may be quicker
        await("row") { p.rows.any { it.item.id == "9" } }
        v.json("""{"t":"ok","ids":["9"]}""")
        v = pc.channel()
        assertEquals("9", v.said("p2p").getString("id"))
        assertEquals(1, p.rows.size)
        v.ch.close()                                                                // the connection drops
        v = pc.channel()
        v.said("p2p")
        v.json("""{"t":"go","at":4}""")
        assertEquals(" 456789", String(v.next("data") { it[0] == ' '.code.toByte() }))
        v.next("end") { String(it) == "{}" }
        v.json("""{"t":"done"}""")
        items(pc, item("9", "out", "done", "notes.txt", 10))
        await("done") { p.rows.single().item.state == Item.DONE && !p.busy }
        // Refused by the laptop: said once, not tried for ever.
        p.send(p.others!![1], listOf(content("big.bin", ByteArray(5))))
        pc.channel().apply { said("p2p"); json("""{"t":"err","s":"The laptop does not have enough free space for this"}""") }
        await("refused") { p.rows[0].item.state == Item.FAILED }
        assertEquals("The laptop does not have enough free space for this", hub.notice)
        assertTrue(p.rows[0].canResend)
    }

    @Test fun cancelUnreadableAndForgotten(): Unit = FakeLaptop().use { pc ->
        connect(pc); front()
        p.send(p.others!![0], listOf(Uri.parse("content://other.app/gone")))
        shadowOf(app.contentResolver).registerInputStreamSupplier(Uri.parse("content://other.app/gone")) { throw java.io.IOException("gone") }
        pc.channel().apply { said("p2p"); json("""{"t":"ok","ids":["1"]}""") }
        pc.channel().apply { said("p2p"); json("""{"t":"go","at":0}""") }
        pc.toldP2p("cancel").let { assertEquals("1", it.getString("id")); assertEquals("read", it.getString("why")) }
        p.sendText(p.others!![0], "hi")
        pc.channel().apply { assertEquals("hi", said("p2p").getString("s")); json("""{"t":"ok","ids":["2"]}""") }
        await("id") { p.rows[0].item.id == "2" }
        p.cancel(p.rows[0])
        assertEquals("2", pc.toldP2p("cancel").getString("id"))
        items(pc, item("2", "out", "asking", kind = "clip"), ids = "\"2\"")          // it had not heard that
        assertEquals("2", pc.toldP2p("cancel").getString("id"))
        items(pc, item("3", "out", "asking"))
        await("third") { p.rows.any { it.item.id == "3" } }
        items(pc, ids = "")                                                        // the laptop was started again
        await("restarted") { p.rows.first { it.item.id == "3" }.item.why == "restarted" }
        // The laptop's window asks for the clipboard: a question, never by itself.
        say(pc, """{"t":"p2p","a":"wantclip","h":"ffffffff"}""")
        say(pc, """{"t":"p2p","a":"wantclip","h":"0a0b0c0d"}""")
        await("clipboard question") { p.wantsClip?.name == "Second phone" }
        app.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("x", "copied"))
        assertTrue(pc.views.isEmpty())
        p.sendClip(p.wantsClip!!)
        assertEquals("copied", pc.channel().said("p2p").getString("s"))
        assertNull(p.wantsClip)
        hub.forget(pc.laptop)
        assertTrue(p.rows.isEmpty() && p.others == null)
    }

    private val clip get() = app.getSystemService(ClipboardManager::class.java).primaryClip
    private val marked get() = clip?.description?.extras?.getBoolean("android.content.extra.IS_SENSITIVE") == true

    /** A password sent on by hand stays marked on every device, so that no clipboard history keeps it. */
    @Test fun aSecretStaysOne(): Unit = FakeLaptop().use { pc ->
        connect(pc); front()
        app.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("x", "hunter2").apply {
            description.extras = android.os.PersistableBundle().apply { putBoolean("android.content.extra.IS_SENSITIVE", true) } })
        p.sendClip(p.others!![0])
        pc.channel().apply { said("p2p").let { assertEquals("hunter2", it.getString("s")); assertTrue(it.getBoolean("secret")) }; json("""{"t":"ok","ids":["1"]}""") }
        items(pc, item("5", "in", "accepted", kind = "clip"))
        pc.channel().apply { said("p2p"); json("""{"t":"text","s":"other one","secret":true}""") }
        await("copied") { clip?.getItemAt(0)?.text == "other one" }
        assertTrue(marked)
        hub.sendClip()
        await("sent on, marked") { val m = pc.told.poll(); m?.optString("t") == "clip" && m.getBoolean("secret") }
        say(pc, """{"t":"clip","s":"from the laptop","asked":true,"secret":true}""")
        await("fetched") { clip?.getItemAt(0)?.text == "from the laptop" }
        assertTrue(marked)
        say(pc, """{"t":"clip","s":"plain"}""")
        await("plain") { clip?.getItemAt(0)?.text == "plain" }
        assertFalse(marked)
    }

    @Test fun aNotificationComesOnce(): Unit = FakeLaptop().use { pc ->
        connect(pc)
        fun more(id: String) { items(pc, item(id, "out", "accepted")); await("progress") { p.rows.any { it.item.id == id } } }
        say(pc, """{"t":"p2p","a":"wantclip","h":"0a0b0c0d"}""")
        await("asked for the clipboard") { notes == 1 }
        more("1"); assertEquals("something else on its way does not take it back", 1, notes)
        items(pc, item("2", "in", "asking"))
        await("question") { p.question != null }
        app.getSystemService(android.app.NotificationManager::class.java).cancelAll()       // swiped away
        more("3"); assertEquals("not again with every message", 0, notes)
        items(pc, item("4", "in", "asking")); await("another") { p.questions.size == 2 }
        p.answer(p.questions.first { it.batch == "b2" }, ok = true)
        assertEquals("the next question", 1, notes)
    }

    /** The page can be drawn anew, or the connection drop, while files are being picked. */
    @Test fun pickedFilesAreNeverLost(): Unit = FakeLaptop().use { pc ->
        connect(pc); front()
        p.choosing = p.others!![0]
        p.linked(false)
        assertNull(p.others)
        p.chosen(listOf(content("a.txt", ByteArray(3))))
        assertEquals("0a0b0c0d", pc.channel().said("p2p").getString("to"))
        p.chosen(emptyList()); assertNull(p.pending)
        p.chosen(listOf(content("b.txt", ByteArray(3))))                             // nobody knows for whom any more: asked again
        assertEquals(1, p.pending!!.uris.size)
    }

    @Test fun whatALaptopThatWasLeftStillSaysIsIgnored(): Unit = FakeLaptop().use { pc ->
        connect(pc); front()
        items(pc, item("1", "out", "done")); Thread.sleep(400)                        // it is here, but not handled yet
        hub.pair(Laptop("ff11223344556677", "8899aabbccddeeff", "cd".repeat(32), "OTHER-PC", 9, emptyList()))
        repeat(5) { idle() }
        assertTrue(p.rows.isEmpty() && p.others == null)
    }

    @Test fun pages(): Unit = FakeLaptop().use { pc ->
        connect(pc)
        rule.setContent { Root(shell, Tab.MORE) }
        rule.onNodeWithText("Phones").performScrollTo(); save("p2p_more")
        rule.onNodeWithText("Phones").performClick(); rule.waitForIdle()
        rule.onNodeWithText("Through your laptop").performScrollTo()
        rule.onNodeWithText("Second phone").performScrollTo().performClick(); rule.waitForIdle()
        rule.onNodeWithText("Clipboard").assertExists()
        save("p2p")
        items(pc, item("1", "out", "accepted", "Trip to the lake.mp4", 512_000_000, given = 210_000_000), item("2", "out", "done", kind = "clip"),
            item("3", "out", "declined"), item("4", "in", "failed", why = "space"), item("5", "out", "asking", "notes.pdf"))
        await("rows") { p.rows.size == 5 }
        rule.waitForIdle()
        rule.onNodeWithText("Declined on Second phone").performScrollTo(); save("p2p_rows")
        items(pc, item("6", "in", "asking"), item("7", "in", "asking", b = "b6"))
        await("asked") { p.question != null }
        rule.waitForIdle()
        rule.onNodeWithText("Second phone wants to send you 2 files").assertExists()
        rule.onNodeWithText("Always accept from Second phone").performClick()
        rule.onNodeWithText("Accept").performClick()
        pc.toldP2p("answer").let { assertTrue(it.getBoolean("ok") && it.getBoolean("always")) }
        p.pending = P2p.Pending(listOf(Uri.parse("content://a/b"), Uri.parse("content://a/c")), null)
        rule.waitForIdle()
        rule.onNodeWithText("Send 2 files to").assertExists(); save("p2p_share")
        say(pc, """{"t":"phones","on":false,"list":[]}""")
        await("off") { !p.on }
        rule.waitForIdle()
        rule.onNodeWithText("Through your laptop").assertDoesNotExist()
        rule.onNodeWithText("Show my code").assertExists()
    }

    /** It cannot pass anything on, which nobody needs to know: two phones pair without it. */
    @Test @Config(qualifiers = "w340dp-h620dp-320dpi", fontScale = 1.3f) fun aLaptopThatIsTooOld(): Unit = FakeLaptop().use { pc ->
        hub.pair(pc.laptop)
        await("connect") { hub.status.phase == Phase.CONNECTED }
        rule.setContent { Root(shell, Tab.MORE, "p2p") }
        rule.waitForIdle()
        rule.onNodeWithText("Show my code").assertExists()
        rule.onNodeWithText("Through your laptop").assertDoesNotExist()
        save("small_p2p")
    }

    /** The real laptop app and a second phone (host/tests/p2p_peer.py): there and back, with a dropout on the way. */
    @Test fun throughTheRealLaptop() {
        val host = File(System.getProperty("syncpad.host")!!)
        val python = File(host, ".venv/Scripts/python.exe")
        assumeTrue("needs the host virtualenv", python.exists())
        val dir = Files.createTempDirectory("syncpad").toFile()
        val pb = ProcessBuilder(python.path, "-u", "tests/p2p_peer.py", dir.path).directory(host).redirectErrorStream(true)
        pb.environment()["PYTHONPATH"] = host.path
        val proc = pb.start()
        val out = CopyOnWriteArrayList<String>()
        try {
            val r = proc.inputStream.bufferedReader()
            val laptop = Laptop.parse(r.readLine() ?: error("host did not start"))!!
            thread(isDaemon = true) { runCatching { r.forEachLine { out += it } } }
            fun wait(what: String, ok: () -> Boolean) = try { await(what, 25000, ok) } catch (e: IllegalStateException) { throw AssertionError("${e.message}\n${out.joinToString("\n")}") }
            hub.pair(laptop)
            wait("list") { p.others?.any { it.name == "Second phone" && it.live } == true }
            val blob = ByteArray(5_000_000) { (it * 31 + it / 977).toByte() }
            var opened = 0
            val uri = Uri.parse("content://other.app/video.mp4")
            shadowOf(app.contentResolver).registerInputStreamSupplier(uri) {
                val slow = opened++ == 0
                object : ByteArrayInputStream(blob) {
                    override fun read(b: ByteArray, off: Int, len: Int): Int { if (slow) Thread.sleep(80); return super.read(b, off, minOf(len, 200_000)) }
                }
            }
            p.send(p.others!![0], listOf(uri))
            wait("some of it") { p.rows.any { it.moved > 600_000 } }
            proc.outputStream.write("drop\n".toByteArray()); proc.outputStream.flush()
            val want = MessageDigest.getInstance("SHA-256").digest(blob).joinToString("") { "%02x".format(it) }
            wait("arrived") { out.any { it == "file video.mp4 ${blob.size} $want" } }
            assertTrue("it was cut and opened again", opened >= 2)
            wait("told") { p.rows.any { it.item.out && it.item.state == Item.DONE } }
            wait("question") { p.question != null }
            p.answer(p.question!!, true)
            wait("the other way") { out.contains("out done") && saved.isNotEmpty() }
            val hash = MessageDigest.getInstance("SHA-256").digest(saved.single().second).joinToString("") { "%02x".format(it) }
            assertTrue(out.contains("sent $hash"))
            p.sendText(p.others!!.first(), "Käse 🧀")
            wait("text") { out.any { it.startsWith("text ") && "K\\u00e4se" in it } }
        } finally { hub.link.stop(); proc.destroyForcibly(); proc.waitFor(); dir.deleteRecursively() }
    }
}
