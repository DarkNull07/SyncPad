package dev.syncpad.app

import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.assertIsOff
import androidx.compose.ui.test.assertIsOn
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasScrollAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipeUp
import androidx.test.core.app.ApplicationProvider
import dev.syncpad.app.net.Laptop
import dev.syncpad.app.net.Phase
import dev.syncpad.app.net.Status
import dev.syncpad.app.peer.Peer
import dev.syncpad.app.peer.Way
import dev.syncpad.app.ui.Dark
import dev.syncpad.app.ui.Light
import dev.syncpad.app.ui.Palette
import dev.syncpad.app.ui.Root
import dev.syncpad.app.ui.Shell
import dev.syncpad.app.ui.Tab
import dev.syncpad.app.ui.look
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/** The look shared with the window on the laptop: both themes, the devices on the More page, and the search. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h891dp-420dpi")
class LookTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()
    private val hub get() = ApplicationProvider.getApplicationContext<App>().hub
    private val net = FakeNet()

    private val shell get() = object : Shell {
        override val hub = this@LookTest.hub
        override fun haptic(ms: Int) {}
        override fun scan() {}
        override fun paste() {}
        override fun landscape(on: Boolean) {}
        override fun enableBluetooth() {}
        override fun discoverable() {}
        override fun allowFiles() {}
    }

    @Before fun up() { hub.theme = 2; hub.phones.use(net, FakeRadio()) }

    private fun idle(ms: Long = 40) { Thread.sleep(ms); shadowOf(Looper.getMainLooper()).idle(); rule.waitForIdle() }
    private fun laptop(n: Int, name: String) = hub.pair(Laptop("001122334455667$n", "8899aabbccddeeff", "ab".repeat(32), name, 9, emptyList()))

    private fun open(tab: Tab = Tab.MORE, sub: String? = null, via: String? = "USB", rtt: Int = 2) {
        laptop(7, "Studio laptop")
        idle(); hub.link.stop(); idle()
        if (via != null) hub.link.onStatus(Status(Phase.CONNECTED, via, rtt))
        rule.mainClock.autoAdvance = true
        rule.setContent { Root(shell, tab, sub) }
        idle()
    }

    private fun save(name: String) = listOf(2, 1).forEach { t ->
        rule.runOnUiThread { hub.theme = t }; idle()
        val v = rule.activity.window.decorView
        val b = Bitmap.createBitmap(v.width, v.height, Bitmap.Config.ARGB_8888)
        rule.runOnUiThread { v.draw(Canvas(b)) }
        File(System.getProperty("syncpad.shots")!!, (if (t == 1) "light/" else "") + "$name.png").apply { parentFile!!.mkdirs() }.outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    @Test fun oneLaptop() { open(); rule.onNodeWithText("USB · 2 ms").assertIsDisplayed(); rule.onNodeWithText("Send photos").assertExists(); save("home") }

    @Test fun laptopAndPhones() {
        hub.phones.book.put(Peer("b".repeat(64), "Kitchen phone")); hub.phones.book.put(Peer("c".repeat(64), "Blue phone"))
        laptop(1, "Old laptop")
        open(via = "Wi-Fi", rtt = 6)
        net.onWay("b".repeat(64), Way.NEARBY); idle()
        assertEquals(2, rule.onAllNodesWithText("Kitchen phone", substring = true).fetchSemanticsNodes().size)       // on the map and on its tile
        rule.onNodeWithText("Wi-Fi · 6 ms").assertIsDisplayed()
        save("home_many")
        rule.onNodeWithText("Old laptop").performClick(); idle()
        assertEquals("one tap changes the laptop", "0011223344556671", hub.current)
    }

    @Test fun overTheInternet() { open(via = "Internet, relayed", rtt = 84); rule.onNodeWithText("Internet · 84 ms").assertIsDisplayed(); save("home_net") }
    @Test @Config(qualifiers = "w340dp-h620dp-320dpi", fontScale = 1.3f) fun small() { open(); save("home_small") }
    @Test @Config(qualifiers = "w800dp-h360dp-land-480dpi") fun wide() { open(); save("home_wide") }

    @Test fun pagesWithoutAPictureElsewhere() {
        open(sub = null)
        for ((tile, name) in listOf("Internet speed" to "speed", "Share screen" to "mirror", "Clipboard history" to "clips", "Laptop files" to "browse_wait")) {
            rule.onNodeWithText(tile).performScrollTo().performClick(); idle(300); save(name)
            rule.onNode(hasContentDescription("Back")).performClick(); idle(300)
        }
    }

    @Test fun theHeadingMovesIntoTheBar() {
        open(sub = "settings")
        assertEquals(1, rule.onAllNodesWithText("Settings").fetchSemanticsNodes().size)
        rule.onNode(hasScrollAction()).performTouchInput { swipeUp() }; idle(300)
        assertEquals("the heading, out of sight, and the bar", 2, rule.onAllNodesWithText("Settings").fetchSemanticsNodes().size)
        save("settings_scrolled")
    }

    @Test fun theSearchFindsPagesSettingsAndShortcuts() {
        open()
        rule.onNodeWithText("Search").performClick(); idle()
        save("search_all")
        val box = rule.onNode(hasContentDescription("Search SyncPad"))
        box.performTextInput("scr"); idle(); save("search")
        rule.onNodeWithText("Scroll speed").assertExists(); rule.onNodeWithText("Screenshot").assertExists()
        rule.onNodeWithText("Natural scrolling").performClick(); idle(400)
        rule.onNodeWithText("Natural scrolling").assertIsDisplayed()          // it came into view by itself
        rule.onNodeWithText("Natural scrolling").assertIsOn().performClick(); idle()
        rule.onNodeWithText("Natural scrolling").assertIsOff()
        assertTrue(!hub.natural)
    }

    @Test fun theThemeIsRememberedAndFollowsAndroid() {
        open(sub = "settings")
        rule.onNodeWithText("Light").performClick(); idle()
        assertTrue(look === Light)
        assertEquals(1, Hub(ApplicationProvider.getApplicationContext()).theme)
        rule.onNodeWithText("System").performClick(); idle()
        assertTrue("Android is light in this test", look === Light)
        rule.onNodeWithText("Dark").performClick(); idle()
        assertTrue(look === Dark)
    }

    /** What is read must be readable: 4.5 to 1 for text, 3 to 1 for signs. */
    @Test fun contrast() {
        fun f(v: Float): Double = if (v <= 0.03928f) v / 12.92 else Math.pow((v + 0.055) / 1.055, 2.4)
        fun l(c: androidx.compose.ui.graphics.Color): Double = 0.2126 * f(c.red) + 0.7152 * f(c.green) + 0.0722 * f(c.blue)
        fun r(a: androidx.compose.ui.graphics.Color, b: androidx.compose.ui.graphics.Color): Double = (maxOf(l(a), l(b)) + 0.05) / (minOf(l(a), l(b)) + 0.05)
        listOf(Dark, Light).forEach { p: Palette ->
            val n = if (p.dark) "dark" else "light"
            listOf("ink on bg" to r(p.ink, p.bg), "dim on bg" to r(p.dim, p.bg), "dim on card" to r(p.dim, p.card), "dim on quiet" to r(p.dim, p.surf), "on lime" to r(p.accInk, p.acc), "mark on card" to r(p.mark, p.card),
                "mark on bg" to r(p.mark, p.bg), "warn" to r(p.warn, p.warnBg), "warn on card" to r(p.warn, p.card), "bad" to r(p.bad, p.card), "button" to r(p.btnInk, p.btn), "bar" to r(p.barInk, dev.syncpad.app.ui.Deep), "bar pill" to r(p.barInk, p.deep2),
                "stage" to r(p.heroDim, p.hero)).forEach { (w, v) -> assertTrue("$n: $w is %.2f".format(v), v >= 4.5) }
            p.tints.forEachIndexed { i, c -> assertTrue("$n: tint $i is %.2f".format(r(c, p.card)), r(c, p.card) >= 3) }
        }
    }
}
