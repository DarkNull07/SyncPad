package dev.syncpad.app

import android.graphics.Bitmap
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipeDown
import androidx.compose.ui.test.swipeUp
import androidx.test.core.app.ApplicationProvider
import dev.syncpad.app.net.Laptop
import dev.syncpad.app.ui.Root
import dev.syncpad.app.ui.Shell
import dev.syncpad.app.ui.Tab
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/** Renders every screen for real, which catches crashes and lets a person look at them. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h891dp-420dpi")
class UiTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()

    private fun shot(name: String, tab: Tab, sub: String? = null, paired: Boolean = true, then: () -> Unit = {}) {
        val hub = (ApplicationProvider.getApplicationContext<App>()).hub
        if (paired) hub.pair(Laptop("0011223344556677", "8899aabbccddeeff", "ab".repeat(32), "MY-PC", 9, emptyList()))
        val shell = object : Shell {
            override val hub = hub
            override fun haptic(ms: Int) {}
            override fun scan() {}
            override fun paste() {}
            override fun landscape(on: Boolean) {}
            override fun enableBluetooth() {}
            override fun discoverable() {}
            override fun allowFiles() {}
        }
        rule.mainClock.autoAdvance = true
        hub.theme = 2
        rule.setContent { Root(shell, tab, sub) }
        rule.waitForIdle()
        then()
        rule.waitForIdle()
        for (light in listOf(false, true)) {
            rule.runOnUiThread { hub.theme = if (light) 1 else 2 }           // while it is open: everything has to follow
            rule.waitForIdle()
            save(if (light) "light/$name" else name)
        }
        hub.link.stop()
    }

    private val hub get() = ApplicationProvider.getApplicationContext<App>().hub

    private fun limited(name: String, tab: Tab, sub: String?, can: String) = FakeLaptop().use { pc ->
        pc.can = org.json.JSONObject(can)
        shot(name, tab, sub) { hub.pair(pc.laptop); hub.foreground(); rule.waitUntil(8000) { org.robolectric.Shadows.shadowOf(android.os.Looper.getMainLooper()).idle(); hub.online && !hub.can.may("control") } }
        hub.background()
    }
    @Test fun padNotAllowed() = limited("can_pad", Tab.PAD, null, """{"control":"ask","view":"ask","files":"no","clip":"yes"}""")
    @Test fun screenNotAllowed() = limited("can_screen", Tab.SCREEN, null, """{"control":"no","view":"ask","files":"no","clip":"yes"}""")
    @Test fun filesNotAllowed() = limited("can_files", Tab.MORE, "browse", """{"control":"no","view":"no","files":"no","clip":"yes"}""")

    @Test fun welcome() = shot("welcome", Tab.PAD, paired = false)
    @Test fun pad() = shot("pad", Tab.PAD)
    @Test fun keyboard() = shot("keyboard", Tab.PAD) { rule.onNodeWithContentDescriptionClick("Keyboard") }
    @Test fun air() = shot("air", Tab.AIR)
    @Test fun slides() = shot("slides", Tab.AIR) { rule.onNodeWithText("Slides").performClick() }
    @Test fun screen() = shot("screen", Tab.SCREEN)
    @Test fun deck() = shot("deck", Tab.DECK)

    // ---- the laptop's screen, with a made-up laptop in it
    private fun screenView(): android.view.View {
        fun find(v: android.view.View): android.view.View? = if (v.javaClass.simpleName == "ScreenView") v
            else (v as? android.view.ViewGroup)?.let { g -> (0 until g.childCount).firstNotNullOfOrNull { find(g.getChildAt(it)) } }
        return find(rule.activity.window.decorView)!!
    }
    private fun field(name: String) = screenView().let { v -> v.javaClass.getDeclaredField(name).apply { isAccessible = true } }

    private fun laptop(cursorY: Float = .5f) {
        rule.runOnUiThread {
            val b = Bitmap.createBitmap(1920, 1080, Bitmap.Config.ARGB_8888)
            val c = android.graphics.Canvas(b)
            val p = android.graphics.Paint(1)
            c.drawColor(0xFF1D4E6B.toInt())
            p.color = 0xFFF4F4F2.toInt(); c.drawRect(220f, 90f, 1700f, 960f, p)
            p.color = 0xFF33383D.toInt(); c.drawRect(0f, 1032f, 1920f, 1080f, p)
            p.color = 0xFF202326.toInt(); p.textSize = 30f
            repeat(19) { c.drawText("Line ${it + 1}: the quick brown fox jumps over the lazy dog, twice, to fill it.", 270f, 160f + it * 42f, p) }
            field("bmp").set(screenView(), b)
            field("cur").set(screenView(), floatArrayOf(.5f, cursorY))
            screenView().invalidate()
        }
        rule.waitForIdle()
    }
    /** Where the picture is on the view, after a real draw. */
    private fun picture(): android.graphics.RectF {
        rule.runOnUiThread { screenView().draw(android.graphics.Canvas(Bitmap.createBitmap(screenView().width, screenView().height, Bitmap.Config.ARGB_8888))) }
        return android.graphics.RectF(field("fit").get(screenView()) as android.graphics.RectF)
    }
    private fun there(d: String) = rule.onAllNodes(androidx.compose.ui.test.hasContentDescription(d)).fetchSemanticsNodes().isNotEmpty()
    private fun dock() = rule.onAllNodes(androidx.compose.ui.test.hasText("Deck")).fetchSemanticsNodes().isNotEmpty()
    private fun bounds(d: String) = rule.onNode(androidx.compose.ui.test.hasContentDescription(d)).fetchSemanticsNode().boundsInRoot

    /** A phone on its side: the picture has the full height, and the tools stand beside it rather than on it. */
    @Test @Config(qualifiers = "w800dp-h360dp-land-480dpi") fun screenSideways() = shot("screen_wide", Tab.SCREEN) {
        laptop()
        org.junit.Assert.assertFalse("no tab bar", dock())
        org.junit.Assert.assertEquals("the view is the whole display", rule.activity.window.decorView.height, screenView().height)
        val p = picture()
        org.junit.Assert.assertEquals(screenView().height.toFloat(), p.height(), 2f)
        org.junit.Assert.assertTrue("tools start at ${bounds("Rotate").left}, picture ends at ${p.right}", bounds("Rotate").left >= p.right)
        listOf("Hide tools", "Show bars", "Rotate", "Keyboard", "Extra keys", "Sharper picture").forEach {
            val b = bounds(it); org.junit.Assert.assertTrue("$it is ${b.width / 3} by ${b.height / 3} dp", b.height / 3 >= 40 && b.bottom <= screenView().height)
        }
    }
    @Test @Config(qualifiers = "w800dp-h360dp-land-480dpi") fun screenToolsFold() = shot("screen_wide_folded", Tab.SCREEN) {
        laptop()
        rule.onNodeWithContentDescriptionClick("Hide tools"); rule.waitForIdle()
        org.junit.Assert.assertFalse(there("Rotate"))
        rule.onNodeWithContentDescriptionClick("Show tools"); rule.waitForIdle()
        org.junit.Assert.assertTrue(there("Rotate"))
        rule.onNodeWithContentDescriptionClick("Show bars"); rule.waitForIdle()
        org.junit.Assert.assertTrue("the tab bar comes back", dock())
        rule.onNodeWithContentDescriptionClick("Full screen"); rule.waitForIdle()
        org.junit.Assert.assertFalse(dock())
        rule.onNodeWithContentDescriptionClick("Hide tools"); rule.waitForIdle()
    }
    @Test @Config(qualifiers = "w800dp-h360dp-land-480dpi") fun screenKeysSideways() = shot("screen_wide_keys", Tab.SCREEN) {
        laptop()
        rule.onNodeWithContentDescriptionClick("Extra keys"); rule.waitForIdle()
        org.junit.Assert.assertTrue(there("Esc") && there("Left arrow"))
        org.junit.Assert.assertTrue("one low row", (bounds("Esc").height / 3) <= 48)
    }
    /** The height a sideways phone has left above its keyboard: wide, readable, and around the pointer. */
    @Test @Config(qualifiers = "w800dp-h170dp-land-480dpi") fun screenTypingSideways() = shot("screen_wide_typing", Tab.SCREEN) {
        laptop(cursorY = .75f)
        rule.onNodeWithContentDescriptionClick("Keyboard"); rule.waitForIdle()
        val p = picture()
        org.junit.Assert.assertEquals("fills the width", screenView().width.toFloat(), p.width(), 2f)
        val at = p.top + .75f * p.height()
        org.junit.Assert.assertTrue("pointer at $at of ${screenView().height}", at > 0 && at < screenView().height)
        org.junit.Assert.assertTrue(there("Esc")); org.junit.Assert.assertFalse(there("Rotate"))
        rule.onNodeWithContentDescriptionClick("Keyboard"); rule.waitForIdle()
        org.junit.Assert.assertFalse("the keys leave with the keyboard", there("Esc"))
        org.junit.Assert.assertTrue(there("Rotate")); org.junit.Assert.assertTrue(picture().height() <= screenView().height + 2)
        rule.onNodeWithContentDescriptionClick("Keyboard"); rule.waitForIdle()
    }
    @Test @Config(qualifiers = "w360dp-h800dp-480dpi") fun screenUpright() = shot("screen_tall", Tab.SCREEN) {
        laptop()
        org.junit.Assert.assertTrue(dock())
        org.junit.Assert.assertTrue("tools are under the picture", bounds("Rotate").top >= picture().bottom)
    }
    @Test @Config(qualifiers = "w360dp-h800dp-480dpi") fun screenUprightFull() = shot("screen_tall_full", Tab.SCREEN) {
        laptop()
        rule.onNodeWithContentDescriptionClick("Full screen"); rule.waitForIdle()
        org.junit.Assert.assertFalse(dock())
        org.junit.Assert.assertEquals(rule.activity.window.decorView.height, screenView().height)
    }
    @Test @Config(qualifiers = "w360dp-h800dp-480dpi") fun screenUprightTyping() = shot("screen_tall_typing", Tab.SCREEN) {
        laptop()
        rule.onNodeWithContentDescriptionClick("Keyboard"); rule.waitForIdle()
        org.junit.Assert.assertTrue("the same keys as the pad", there("Esc") && there("Ctrl") && there("Up arrow"))
    }
    /** Two fingers on the view, from [a] apart to [b] apart, around the middle, moving by [dy]. */
    private fun fingers(a: Float, b: Float, dy: Float = 0f) = rule.runOnUiThread {
        val v = screenView(); val t = android.os.SystemClock.uptimeMillis()
        val ids = Array(2) { i -> android.view.MotionEvent.PointerProperties().apply { id = i; toolType = 1 } }
        fun send(action: Int, n: Int, i: Int) {
            val f = i / 20f; val half = (a + (b - a) * f) / 2
            val at = Array(2) { k -> android.view.MotionEvent.PointerCoords().apply { x = v.width / 2f + if (k == 0) -half else half; y = v.height / 2f + dy * f; pressure = 1f; size = 1f } }
            v.dispatchTouchEvent(android.view.MotionEvent.obtain(t, t + i * 16L, action, n, ids, at, 0, 0, 1f, 1f, 0, 0, 0, 0))
        }
        send(0, 1, 0); send(5 or (1 shl 8), 2, 0)
        for (i in 1..20) {
            send(2, 2, i)
            // The picture and everything drawn over it must agree at every step, not only once the next video picture comes.
            val fit = field("fit").get(v) as android.graphics.RectF
            val tex = (v as android.view.ViewGroup).getChildAt(0)
            org.junit.Assert.assertEquals(fit.left, tex.translationX, .5f); org.junit.Assert.assertEquals(fit.top, tex.translationY, .5f)
            org.junit.Assert.assertEquals(fit.width(), tex.width * tex.scaleX, .5f); org.junit.Assert.assertEquals(fit.height(), tex.height * tex.scaleY, .5f)
        }
        send(6 or (1 shl 8), 2, 20); send(1, 1, 20)
    }
    private fun zoom() = field("zoom").getFloat(screenView())

    @Test @Config(qualifiers = "w360dp-h800dp-480dpi") fun screenZooms() = shot("screen_zoomed", Tab.SCREEN) {
        laptop(); picture()
        fingers(300f, 900f)
        org.junit.Assert.assertTrue("zoom is ${zoom()}", zoom() in 2.2f..3.1f)
        org.junit.Assert.assertFalse("a pinch does not scroll the laptop", field("slide").getBoolean(screenView()))
        fingers(900f, 200f)
        org.junit.Assert.assertEquals("closed again", 1f, zoom(), 0f)
        fingers(400f, 410f, dy = 300f)                      // side by side: a scroll, which must not zoom
        org.junit.Assert.assertEquals(1f, zoom(), 0f)
        org.junit.Assert.assertTrue(field("slide").getBoolean(screenView()))
        fingers(300f, 700f)
    }

    /** Another tab and back: the same view with the same zoom, not a new start. */
    @Test @Config(qualifiers = "w360dp-h800dp-480dpi") fun screenIsKept() = shot("screen_kept", Tab.SCREEN) {
        laptop(); picture()
        rule.onNodeWithContentDescriptionClick("Sharper picture"); rule.waitForIdle()
        val before = screenView()
        fingers(300f, 700f)
        val z = zoom()
        rule.onNodeWithText("Pad").performClick(); rule.waitForIdle()
        org.junit.Assert.assertFalse(before.isAttachedToWindow)
        rule.onNodeWithText("Screen").performClick(); rule.waitForIdle()
        org.junit.Assert.assertSame(before, screenView())
        org.junit.Assert.assertEquals(z, zoom(), 0f)
        org.junit.Assert.assertTrue("still set", hub.sharp)
        org.junit.Assert.assertEquals(85, field("quality").getInt(before))
    }

    /** Leaving the tab gives the bars back. */
    @Test @Config(qualifiers = "w800dp-h360dp-land-480dpi") fun screenGivesTheBarsBack() = shot("screen_wide_left", Tab.SCREEN) {
        laptop()
        rule.onNodeWithContentDescriptionClick("Show bars"); rule.waitForIdle()
        rule.onNodeWithText("Deck").performClick(); rule.waitForIdle()
        org.junit.Assert.assertTrue(dock()); org.junit.Assert.assertFalse(there("Rotate"))
    }
    @Test fun extraKeys() = shot("extra_keys", Tab.PAD) { rule.onNodeWithContentDescriptionClick("Extra keys") }
    /** Exactly what was asked: the button is always there, and the keyboard brings the keys with it. */
    @Test fun extraKeysFollowTheKeyboard() = shot("extra_follow", Tab.PAD) {
        fun shown() = rule.onAllNodes(androidx.compose.ui.test.hasContentDescription("Esc")).fetchSemanticsNodes().isNotEmpty()
        org.junit.Assert.assertFalse(shown())
        rule.onNodeWithContentDescriptionClick("Keyboard"); rule.waitForIdle(); org.junit.Assert.assertTrue(shown())
        rule.onNodeWithContentDescriptionClick("Keyboard"); rule.waitForIdle(); org.junit.Assert.assertFalse(shown())
        rule.onNodeWithContentDescriptionClick("Extra keys"); rule.waitForIdle(); org.junit.Assert.assertTrue(shown())
        rule.onNodeWithContentDescriptionClick("Keyboard"); rule.waitForIdle()
        rule.onNodeWithContentDescriptionClick("Keyboard"); rule.waitForIdle(); org.junit.Assert.assertTrue(shown())
        rule.onNodeWithContentDescriptionClick("Extra keys"); rule.waitForIdle(); org.junit.Assert.assertFalse(shown())
    }
    @Test fun shortcutPicker() = shot("shortcut", Tab.DECK) {
        rule.onNodeWithText("Add key").performClick(); rule.waitForIdle()
        rule.onNodeWithText("Pick keys").performClick(); rule.waitForIdle()
        rule.onNode(androidx.compose.ui.test.hasContentDescription("Win")).performClick()
        rule.onNodeWithText("PrtScn").performScrollTo().performClick(); rule.waitForIdle()
        rule.onNodeWithText("Win + PrtScn").assertExists()
        rule.runOnUiThread { hub.recorded = listOf("ctrl", "shift", "esc") }; rule.waitForIdle()
        rule.onNodeWithText("Ctrl + Shift + Esc").assertExists()
    }
    /** The real screens against the real laptop app, with a folder made for the purpose. */
    @Test fun browseLive() {
        val host = File(System.getProperty("syncpad.host")!!)
        val python = File(host, ".venv/Scripts/python.exe")
        org.junit.Assume.assumeTrue(python.exists())
        val cfg = java.nio.file.Files.createTempDirectory("cfg").toFile()
        val box = java.nio.file.Files.createTempDirectory("box").toFile()
        File(box, "Semester 5").mkdir(); File(box, "Project photos").mkdir()
        File(box, "Lecture notes week 9.pdf").writeBytes(ByteArray(2_400_000))
        File(box, "todo.txt").writeText("Finish the rover report\nBook the lab\nCall the hostel office\n")
        File(box, "demo-recording.mp4").writeBytes(ByteArray(900_000))
        listOf("sunset.jpg" to 0xFFE08A4B.toInt(), "circuit.png" to 0xFF3C7A6B.toInt()).forEach { (n, c) ->
            val b = Bitmap.createBitmap(900, 600, Bitmap.Config.ARGB_8888)
            android.graphics.Canvas(b).apply { drawColor(c); drawCircle(450f, 300f, 170f, android.graphics.Paint().apply { color = 0xFFF5E6C8.toInt() }) }
            File(box, n).outputStream().use { o -> b.compress(if (n.endsWith("png")) Bitmap.CompressFormat.PNG else Bitmap.CompressFormat.JPEG, 90, o) }
        }
        File(cfg, "config.json").writeText(org.json.JSONObject().put("host_id", "0011223344556677").put("settings", org.json.JSONObject().put("save_dir", box.path)).toString())
        val port = freePort()
        val p = ProcessBuilder(python.path, "-u", "syncpad_host.py", "--console", "--dry-run", "--local-only", "--port", "$port", "--config", cfg.path).directory(host).redirectErrorStream(true).start()
        val link = p.inputStream.bufferedReader().readLine()
        fun await(what: String, ok: () -> Boolean) {
            val end = System.currentTimeMillis() + 12_000
            while (!ok()) {
                check(System.currentTimeMillis() < end) { what }
                org.robolectric.Shadows.shadowOf(android.os.Looper.getMainLooper()).idle()
                Thread.sleep(25)
            }
        }
        fun has(t: String) = rule.onAllNodes(androidx.compose.ui.test.hasText(t)).fetchSemanticsNodes().isNotEmpty()
        try {
            shot("browse_folder", Tab.MORE, "browse", paired = false) {
                rule.runOnUiThread { hub.pair(Laptop.parse(link)!!) }
                await("connected") { hub.status.phase == dev.syncpad.app.net.Phase.CONNECTED }
                await("roots") { has("Drives") }
                rule.onNodeWithText("SyncPad").performScrollTo().performClick()
                await("folder") { has("todo.txt") }
                Thread.sleep(1500); org.robolectric.Shadows.shadowOf(android.os.Looper.getMainLooper()).idle()
            }
            hub.link.stop(); rule.waitForIdle()
            rule.runOnUiThread { hub.foreground() }
            await("again") { hub.status.phase == dev.syncpad.app.net.Phase.CONNECTED && has("sunset.jpg") }
            rule.onNodeWithText("sunset.jpg").performClick(); rule.waitForIdle()
            Thread.sleep(1200); org.robolectric.Shadows.shadowOf(android.os.Looper.getMainLooper()).idle(); rule.waitForIdle()
            rule.onNodeWithText("Open on laptop").assertExists()
            save("browse_sheet")
            rule.onNodeWithText("Delete").performClick(); rule.waitForIdle()
            rule.onNodeWithText("Delete sunset.jpg?").assertExists()
            rule.onNodeWithText("Cancel").performClick(); rule.waitForIdle()
            org.junit.Assert.assertTrue(File(box, "sunset.jpg").exists())
        } finally { hub.link.stop(); p.destroyForcibly(); cfg.deleteRecursively(); box.deleteRecursively() }
    }

    private fun save(name: String) {
        val v = rule.activity.window.decorView
        val b = Bitmap.createBitmap(v.width, v.height, Bitmap.Config.ARGB_8888)
        rule.runOnUiThread { v.draw(android.graphics.Canvas(b)) }
        File(System.getProperty("syncpad.shots")!!, "$name.png").apply { parentFile!!.mkdirs() }.outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    @Test fun modeSheet() = shot("mode_sheet", Tab.PAD) {
        rule.onNodeWithText("Searching").performClick(); rule.waitForIdle()
        rule.onNodeWithText("Connect with").assertExists()
        rule.onNodeWithText("USB").performClick(); rule.waitForIdle()
        org.junit.Assert.assertEquals(dev.syncpad.app.net.Mode.USB, hub.mode)
        rule.onNodeWithText("Finding USB").performClick(); rule.waitForIdle()
    }
    @Test fun modeIsRemembered() = shot("mode_more", Tab.MORE, "connect") {
        rule.onNodeWithText("Wi-Fi").performClick(); rule.waitForIdle()
        org.junit.Assert.assertEquals(dev.syncpad.app.net.Mode.WIFI, Hub(ApplicationProvider.getApplicationContext()).mode)
    }
    /** A common 1080 by 2400 phone, less its status and navigation bars: the whole pad must show without scrolling. */
    @Test @Config(qualifiers = "w360dp-h730dp-480dpi") fun deckFitsThisPhone() = shot("deck_360", Tab.DECK) {
        val root = rule.onNodeWithText("Deck").fetchSemanticsNode().boundsInRoot.top
        val left = rule.onNode(androidx.compose.ui.test.hasContentDescription("Left click")).fetchSemanticsNode().boundsInRoot
        org.junit.Assert.assertTrue("buttons end at ${left.bottom}, dock starts near $root", left.bottom <= root && left.height > 100)
        val pad = rule.onNode(androidx.compose.ui.test.hasContentDescription("Mouse pad")).fetchSemanticsNode().boundsInRoot
        org.junit.Assert.assertTrue("pad is ${pad.height / 3} dp tall", pad.height / 3 >= 148)
    }
    private fun manyKeys() = rule.runOnUiThread { hub.saveDeck(List(22) { DeckKey("Key ${it + 1}", "keys", "f5", it % 6) }) }
    /** With many keys the pad moves down; swiping the keys scrolls, swiping the pad does not. */
    @Test fun deckScrollsButThePadDoesNot() = shot("deck_many", Tab.DECK) {
        manyKeys(); rule.waitForIdle()
        fun top(t: String) = rule.onNodeWithText(t).fetchSemanticsNode().boundsInRoot.top
        val before = top("Key 1")
        rule.onNodeWithText("Key 8").performTouchInput { swipeUp(startY = centerY, endY = centerY - 500f) }; rule.waitForIdle()
        org.junit.Assert.assertTrue("keys scroll the page", top("Add key") != before)
        rule.onNode(androidx.compose.ui.test.hasContentDescription("Mouse pad")).performScrollTo(); rule.waitForIdle()
        val at = top("Add key")
        rule.onNode(androidx.compose.ui.test.hasContentDescription("Mouse pad")).performTouchInput { swipeDown(startY = centerY - 100f, endY = centerY + 300f) }; rule.waitForIdle()
        org.junit.Assert.assertEquals("the pad must not scroll the page", at, top("Add key"), 1f)
    }
    @Test fun browseOffline() = shot("browse_offline", Tab.MORE, "browse")
    @Test fun deckEdit() = shot("deck_edit", Tab.DECK) { rule.onNodeWithText("Add key").performClick() }
    @Test fun more() = shot("more", Tab.MORE)
    @Test fun remote() = shot("remote", Tab.MORE, "remote")
    @Test fun files() = shot("files", Tab.MORE, "files")
    @Test fun filesBusy() = shot("files_busy", Tab.MORE, "files") {
        rule.runOnUiThread {
            hub.transfers += Transfer("holiday-in-goa-2026-final-cut.mp4", 812_000_000, true).apply { done = 342_000_000; rate = 24_600_000f }
            hub.transfers += Transfer("Assignment 4.pdf", 1_840_000, false).apply { state = "Saved"; uri = android.net.Uri.parse("content://x/1") }
            hub.transfers += Transfer("IMG_20261124_181203.jpg", 4_100_000, true).apply { state = "Sent" }
            hub.transfers += Transfer("backup.zip", 90_000_000, true).apply { state = "Failed: the connection dropped" }
        }
    }
    @Test fun connect() = shot("connect", Tab.MORE, "connect")
    @Test fun settings() = shot("settings", Tab.MORE, "settings")
    @Test @Config(qualifiers = "w891dp-h411dp-land-420dpi") fun gamepad() = shot("gamepad", Tab.MORE, "gamepad")
    /** A small phone with large text: nothing may be cut off. */
    @Test @Config(qualifiers = "w340dp-h620dp-320dpi", fontScale = 1.3f) fun smallShortcut() = shot("small_shortcut", Tab.DECK) {
        rule.onNodeWithText("Add key").performScrollTo().performClick(); rule.waitForIdle(); rule.onNodeWithText("Pick keys").performScrollTo().performClick()
    }
    @Test @Config(qualifiers = "w340dp-h620dp-320dpi", fontScale = 1.3f) fun smallMode() = shot("small_mode", Tab.PAD) { rule.onNodeWithText("Searching").performClick() }
    @Test @Config(qualifiers = "w340dp-h620dp-320dpi", fontScale = 1.3f) fun smallDeck() = shot("small_deck", Tab.DECK)
    @Test @Config(qualifiers = "w340dp-h620dp-320dpi", fontScale = 1.3f) fun smallPad() = shot("small_pad", Tab.PAD) { rule.onNodeWithContentDescriptionClick("Keyboard") }
    @Test @Config(qualifiers = "w340dp-h620dp-320dpi", fontScale = 1.3f) fun smallMedia() = shot("small_media", Tab.MORE, "remote")
    @Test @Config(qualifiers = "w340dp-h620dp-320dpi", fontScale = 1.3f) fun smallWelcome() = shot("small_welcome", Tab.PAD, paired = false)
    @Test @Config(qualifiers = "w340dp-h620dp-320dpi", fontScale = 1.3f) fun smallSlides() = shot("small_slides", Tab.AIR) { rule.onNodeWithText("Slides").performClick() }
}

private fun androidx.compose.ui.test.junit4.ComposeTestRule.onNodeWithContentDescriptionClick(s: String) {
    onNode(androidx.compose.ui.test.hasContentDescription(s)).performClick()
}
