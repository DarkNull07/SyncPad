package dev.syncpad.app.send

import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.isDisplayed
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.test.core.app.ApplicationProvider
import dev.syncpad.app.App
import dev.syncpad.app.MainActivity
import dev.syncpad.app.ui.Root
import dev.syncpad.app.ui.Shell
import dev.syncpad.app.ui.Tab
import org.junit.Assert.*
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File
import java.time.Duration

/** The page of "Send with a code", with made-up transfers. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h891dp-420dpi")
class SendUiTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()
    private val app get() = ApplicationProvider.getApplicationContext<App>()
    private val hub get() = app.hub
    private var scans = 0
    private val shell = object : Shell {
        override val hub get() = this@SendUiTest.hub
        override fun haptic(ms: Int) {}
        override fun scan() {}
        override fun scanCode() { scans++ }
        override fun paste() {}
        override fun landscape(on: Boolean) {}
        override fun enableBluetooth() {}
        override fun discoverable() {}
        override fun allowFiles() {}
    }
    private val out = CodeView("a", true, "ABCDEFGHJK", "Wedding video", 2, 52_000_000_000, CodeState.READY, "", until = 1)
    private val inn = CodeView("b", false, "KJHGFEDCBA", "Trip", 9, 3_400_000_000, CodeState.OFFERED, "", who = "Studio", items = List(9) { "Trip/day $it/film.mp4" to 380_000_000L })

    @Before fun up() { hub.theme = 1 }
    private fun idle(ms: Long = 400) { shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(ms)); rule.waitForIdle() }
    private fun shot(name: String) {
        idle()
        val v = rule.activity.window.decorView
        val b = Bitmap.createBitmap(v.width, v.height, Bitmap.Config.ARGB_8888)
        rule.runOnUiThread { v.draw(android.graphics.Canvas(b)) }
        File(System.getProperty("syncpad.shots")!!).apply { mkdirs() }.let { d -> File(d, "send-$name.png").outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) } }
    }

    @Test fun pages() {
        rule.setContent { Root(shell, Tab.MORE, "send") }
        shot("empty")
        rule.runOnUiThread { hub.codes.views = listOf(out) }; shot("code")
        rule.onNodeWithText("ABCDE-FGHJK").assertExists(); rule.onNodeWithText("Waiting for someone to use the code").assertExists()
        rule.runOnUiThread { hub.theme = 2; hub.codes.views = listOf(out.copy(who = "Asha's phone", looking = true, began = true, done = 21_000_000_000, rate = 11_000_000, slow = true)) }; shot("sending")
        rule.onNodeWithText("ABCDE-FGHJK").assertDoesNotExist()
        rule.runOnUiThread { hub.codes.views = listOf(inn, out.copy(id = "c", state = CodeState.DONE, had = listOf("Asha")), inn.copy(id = "d", state = CodeState.OVER, why = "taken")) }; shot("offered")
        rule.onNodeWithText("and 3 more").assertExists(); rule.onNodeWithText("Download").assertExists()
        rule.runOnUiThread { hub.theme = 1; hub.codes.views = listOf(inn.copy(state = CodeState.ACTIVE, done = 900_000_000, rate = 8_000_000)) }; shot("getting")
        rule.runOnUiThread { hub.codes.views = emptyList() }; idle()
        rule.onNodeWithText("Scan").performScrollTo().performClick(); assertEquals(1, scans)
    }

    @Test fun moreHasATileAndTheShareSheetOffersIt() {
        rule.setContent { Root(shell, Tab.MORE) }; idle()
        rule.onNodeWithText("Send with a code").performScrollTo(); shot("more")
        rule.runOnUiThread { hub.p2p.pending = dev.syncpad.app.p2p.P2p.Pending(listOf(Uri.parse("content://x/1")), null) }; idle()
        rule.onNodeWithText("Someone else, with a code").assertExists()
        rule.runOnUiThread { hub.p2p.pending = null }
    }

    @Test fun aLinkOpensThePageAndStartsNothing() {
        val a = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_VIEW, Uri.parse("syncpad://get/ABCDE-FGHJK"))).setup()
        idle()
        assertNull(hub.pendingPair); assertTrue("nobody is asked for yet", hub.codes.views.isEmpty()); assertEquals("ABCDEFGHJK", hub.codes.linked)
        a.pause().stop().destroy()
    }

    @Test fun aLinkIsAskedAbout() {
        hub.codes.link("syncpad://get/ABCDE-FGHJK")
        rule.setContent { Root(shell, Tab.MORE, "send") }; shot("linked")
        rule.onNodeWithText("Files for you").assertExists(); rule.onNodeWithText("No").performClick(); idle()
        rule.onNodeWithText("Files for you").assertDoesNotExist(); assertTrue(hub.codes.views.isEmpty()); assertEquals("", hub.codes.linked)
    }
}
