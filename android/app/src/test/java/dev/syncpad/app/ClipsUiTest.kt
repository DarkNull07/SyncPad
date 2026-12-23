package dev.syncpad.app

import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.graphics.Bitmap
import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.test.core.app.ApplicationProvider
import dev.syncpad.app.net.Phase
import dev.syncpad.app.ui.Root
import dev.syncpad.app.ui.Shell
import dev.syncpad.app.ui.Tab
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.Base64
import java.util.concurrent.TimeUnit

/** The Clipboard history page against a stand-in laptop, over the real connection. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h891dp-420dpi")
class ClipsUiTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()
    private val app get() = ApplicationProvider.getApplicationContext<App>()
    private val hub get() = app.hub
    private val clipboard get() = app.getSystemService(ClipboardManager::class.java)
    private val shell = object : Shell {
        override val hub get() = this@ClipsUiTest.hub
        override fun haptic(ms: Int) {}
        override fun scan() {}
        override fun paste() {}
        override fun landscape(on: Boolean) {}
        override fun enableBluetooth() {}
        override fun discoverable() {}
        override fun allowFiles() {}
    }

    @After fun down() { hub.link.stop() }

    private fun await(what: String, ms: Long = 8000, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + ms
        while (!ok()) { check(System.currentTimeMillis() < end) { "timed out: $what" }; shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(50)); rule.mainClock.advanceTimeBy(50); Thread.sleep(10) }
    }
    private fun has(t: String) = rule.onAllNodes(hasText(t, substring = true)).fetchSemanticsNodes().isNotEmpty()
    private fun save(name: String) {
        rule.waitForIdle()
        val v = rule.activity.window.decorView
        val b = Bitmap.createBitmap(v.width, v.height, Bitmap.Config.ARGB_8888)
        rule.runOnUiThread { v.draw(android.graphics.Canvas(b)) }
        File(System.getProperty("syncpad.shots")!!, "$name.png").apply { parentFile!!.mkdirs() }.outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }
    /** The next message about the history (or [t]) of kind [op]. */
    private fun FakeLaptop.asked(op: String, t: String = "hist"): JSONObject {
        var got: JSONObject? = null
        await("$t $op") { while (got == null) { val m = told.poll(0, TimeUnit.MILLISECONDS) ?: break; if (m.optString("t") == t && m.optString("op") == op) got = m }; got != null }
        return got!!
    }
    private fun FakeLaptop.say(m: JSONObject) = control!!.send(m.put("t", "hist").toString().toByteArray())
    private fun item(n: Int, k: String, s: String, src: String, st: String, ago: Int, len: Int = s.length, pin: Boolean = false) = JSONObject().put("id", "%016x".format(n)).put("k", k).put("src", src).put("st", st).put("ago", ago).put("pin", pin)
        .apply { if (k == "picture") put("w", 1920).put("h", 1080) else put("s", s).put("n", len) }
    private val five get() = listOf(item(1, "text", "Meeting moved to Thursday, 10:30", "This laptop", "this", 20), item(2, "link", "https://example.com/tickets/2026", "Pixel 8", "phone", 400, pin = true),
        item(3, "picture", "", "This laptop", "this", 4000), item(4, "text", "<b>Long</b> notes\nwith lines\n" + "word ".repeat(40), "Travel laptop", "laptop", 90_000, 9000))
    private fun list(q: JSONObject, items: List<JSONObject>) = JSONObject().put("op", "list").put("on", true).put("r", q.getInt("r")).put("from", 0).put("total", items.size).put("items", JSONArray(items))
    private fun thumb(): String {
        val b = Bitmap.createBitmap(320, 180, Bitmap.Config.ARGB_8888).apply { eraseColor(0xFF2C5364.toInt()) }
        return Base64.getEncoder().encodeToString(ByteArrayOutputStream().also { b.compress(Bitmap.CompressFormat.JPEG, 80, it) }.toByteArray())
    }
    private fun open(pc: FakeLaptop) {
        hub.pair(pc.laptop)
        rule.setContent { Root(shell, Tab.MORE) }
        await("connect") { hub.status.phase == Phase.CONNECTED }
        rule.onNodeWithText("Clipboard history").performScrollTo().performClick()
    }

    @Test fun theList() = FakeLaptop().use { pc ->
        pc.knowsHist = true
        open(pc)
        assertEquals(1, pc.hellos[0].getInt("hist"))
        pc.say(list(pc.asked("list"), five))
        await("list") { has("Meeting moved") }
        val t = pc.asked("thumb"); assertEquals("%016x".format(3), t.getString("id"))
        pc.say(JSONObject().put("op", "thumb").put("id", t.getString("id")).put("d", thumb()))
        await("thumb") { hub.clips.thumbs.size == 1 }
        assertTrue("shown as it is written", has("<b>Long</b> notes"))
        save("clips")
        // a short one is here already, a long one is asked for
        rule.onNodeWithText("Meeting moved to Thursday, 10:30").performClick()
        await("short") { clipboard.primaryClip?.getItemAt(0)?.text == "Meeting moved to Thursday, 10:30" }
        assertEquals("Copied. Paste it in any app", hub.notice)
        rule.onNodeWithText("<b>Long</b> notes", substring = true).performClick()
        val g = pc.asked("get"); assertEquals("%016x".format(4), g.getString("id"))
        for (i in 0..2) pc.say(JSONObject().put("op", "text").put("id", g.getString("id")).put("i", i).put("of", 3).put("s", "part $i ").put("put", false))
        await("long") { clipboard.primaryClip?.getItemAt(0)?.text == "part 0 part 1 part 2 " }
        rule.onNodeWithText("Picture").performClick()
        await("picture") { hub.notice == "Pictures can be copied on the laptop" }
        // a text nobody asked for does not reach the clipboard, one sent from the laptop's page does
        pc.say(JSONObject().put("op", "text").put("id", g.getString("id")).put("i", 0).put("of", 1).put("s", "sneaky"))
        pc.say(JSONObject().put("op", "changed").put("on", true))
        pc.say(list(pc.asked("list"), listOf(item(9, "text", "Newest", "Pixel 8", "phone", 0)) + five))
        await("changed") { has("Newest") }
        assertEquals("part 0 part 1 part 2 ", clipboard.primaryClip?.getItemAt(0)?.text)
        pc.say(JSONObject().put("op", "text").put("id", g.getString("id")).put("i", 0).put("of", 1).put("s", "from the page").put("put", true))
        await("sent") { clipboard.primaryClip?.getItemAt(0)?.text == "from the page" }
        rule.onNodeWithContentDescription("Search the clipboard history").performTextInput("zebra")
        val q = pc.asked("list"); assertEquals("zebra", q.getString("q"))
        pc.say(list(q, emptyList()))
        await("none") { has("Nothing found") }
        save("clips_search")
        pc.say(JSONObject().put("op", "changed").put("on", false))
        await("off") { has("History is off on the laptop") }
        save("clips_off")
    }

    @Test fun theSearchOutlivesADropout() = FakeLaptop().use { pc ->
        pc.knowsHist = true
        open(pc)
        pc.say(list(pc.asked("list"), five)); await("list") { has("Meeting moved") }
        rule.onNodeWithContentDescription("Search the clipboard history").performTextInput("moved")
        val q = pc.asked("list"); assertEquals("moved", q.getString("q")); pc.say(list(q, five.take(1)))
        pc.control!!.close()
        assertEquals("the box still says it, so the list has to follow", "moved", pc.asked("list").getString("q"))
    }

    @Test fun anOlderLaptopIsNotAsked() = FakeLaptop().use { pc ->
        open(pc)
        await("words") { has("Update SyncPad on the laptop") }
        save("clips_old")
        val end = System.currentTimeMillis() + 500
        while (System.currentTimeMillis() < end) assertNotEquals("hist", pc.told.poll(50, TimeUnit.MILLISECONDS)?.optString("t"))
    }

    @Test fun notConnected() {
        hub.pair(dev.syncpad.app.net.Laptop("0011223344556677", "8899aabbccddeeff", "ab".repeat(32), "MY-PC", 9, emptyList()))
        rule.setContent { Root(shell, Tab.MORE, "clips") }
        rule.onNodeWithText("Not connected").assertExists()
        save("clips_away")
    }

    /** A password copied from a password manager: only by hand, and the laptop is told not to remember it. */
    @Test fun sensitiveCopiesAreMarked() = FakeLaptop().use { pc ->
        pc.knowsHist = true
        open(pc)
        pc.say(list(pc.asked("list"), emptyList()))
        await("empty") { has("Nothing copied yet") }
        save("clips_empty")
        clipboard.setPrimaryClip(ClipData.newPlainText("x", "hunter2").apply { description.extras = android.os.PersistableBundle().apply { putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true) } })
        rule.onNodeWithText("Send to laptop").performClick()
        val a = pc.asked("", "clip"); assertEquals("hunter2", a.getString("s")); assertTrue(a.getBoolean("secret"))
        clipboard.setPrimaryClip(ClipData.newPlainText("x", "hello"))
        rule.onNodeWithText("Send to laptop").performClick()
        val b = pc.asked("", "clip"); assertEquals("hello", b.getString("s")); assertFalse(b.has("secret"))
    }

    @Test fun leavingThePageTellsTheLaptop() = FakeLaptop().use { pc ->
        pc.knowsHist = true
        open(pc)
        pc.say(list(pc.asked("list"), five)); await("list") { has("Meeting moved") }
        rule.runOnUiThread { rule.activity.onBackPressedDispatcher.onBackPressed() }
        pc.asked("close")
        await("nothing kept") { hub.clips.clips.isEmpty() && hub.clips.thumbs.isEmpty() }
    }

    /** The real page against the real laptop app: what is sent shows up, and a long text comes back whole. */
    @Test fun withTheRealLaptopApp() {
        val host = File(System.getProperty("syncpad.host")!!)
        val python = File(host, ".venv/Scripts/python.exe")
        org.junit.Assume.assumeTrue("needs the host virtualenv", python.exists())
        val cfg = java.nio.file.Files.createTempDirectory("cfg").toFile()
        val p = ProcessBuilder(python.path, "-u", "syncpad_host.py", "--console", "--dry-run", "--local-only", "--port", "${freePort()}", "--config", cfg.path).directory(host).redirectErrorStream(true).start()
        try {
            val link = p.inputStream.bufferedReader().readLine()
            hub.pair(dev.syncpad.app.net.Laptop.parse(link)!!)
            rule.setContent { Root(shell, Tab.MORE, "clips") }
            await("empty", 15_000) { has("Nothing copied yet") }
            val long = (1..1000).joinToString(" ") { "Zeile $it \u00fc" }.take(12_000)
            clipboard.setPrimaryClip(ClipData.newPlainText("x", long))
            rule.onNodeWithText("Send to laptop").performClick()
            await("it is in the list") { hub.clips.clips.size == 1 }
            assertEquals(long.length, hub.clips.clips[0].length); assertFalse(hub.clips.clips[0].whole); assertEquals("phone", hub.clips.clips[0].type)
            clipboard.setPrimaryClip(ClipData.newPlainText("x", "something else"))
            rule.onNodeWithText("Zeile 1 ", substring = true).performClick()
            await("the whole text") { clipboard.primaryClip?.getItemAt(0)?.text?.toString() == long }
            rule.onNodeWithContentDescription("Search the clipboard history").performTextInput("no such words")
            await("search") { has("Nothing found") }
        } finally { hub.link.stop(); p.destroyForcibly(); p.waitFor(); cfg.deleteRecursively() }
    }

    @Test @Config(qualifiers = "w340dp-h620dp-320dpi", fontScale = 1.3f) fun onASmallPhone() = FakeLaptop().use { pc ->
        pc.knowsHist = true
        open(pc)
        pc.say(list(pc.asked("list"), five)); await("list") { has("Meeting moved") }
        save("small_clips")
    }
}
