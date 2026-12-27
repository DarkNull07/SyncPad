package dev.syncpad.app

import android.os.Looper
import androidx.test.core.app.ApplicationProvider
import dev.syncpad.app.control.AddonControl
import dev.syncpad.app.net.Can
import dev.syncpad.app.ui.ScreenView
import dev.syncpad.app.ui.canWords
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.util.concurrent.TimeUnit

/** What the laptop lets this phone do: shown here, decided and checked there. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class CanTest {
    private val app = ApplicationProvider.getApplicationContext<App>()
    private val hub get() = app.hub
    private val pc = FakeLaptop()

    private fun can(control: String, view: String, vararg now: String) = """{"t":"can","control":"$control","view":"$view","files":"yes","clip":"yes","now":[${now.joinToString { "\"$it\"" }}]}"""
    private fun await(what: String, ok: () -> Boolean) {
        val end = System.nanoTime() + 8_000_000_000
        while (!ok()) { shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(20)); if (System.nanoTime() > end) fail(what); Thread.sleep(5) }
    }
    private fun open(can: String?) { pc.can = can?.let(::JSONObject); hub.pair(pc.laptop); hub.foreground(); await("connected") { hub.online } }

    @After fun down() { hub.background(); hub.link.stop(); pc.close() }

    @Test fun reading() {
        val old = Can.parse(null)
        assertTrue(listOf("control", "view", "files", "clip").all(old::may))
        val c = Can.parse(JSONObject(can("ask", "ask", "view")))
        assertFalse(c.may("control")); assertTrue(c.asks("control")); assertTrue(c.may("view")); assertFalse(c.asks("view")); assertTrue(c.may("files"))
        val no = Can.parse(JSONObject("""{"control":"no","view":7,"now":"x"}"""))
        assertFalse(no.may("control")); assertFalse(no.asks("control")); assertFalse(no.may("view"))
    }

    @Test fun toldWithTheWelcomeAndLater() {
        open(can("ask", "no"))
        assertEquals(1, pc.hellos.first().optInt("can"))
        await("the levels") { !hub.can.may("control") && hub.can.asks("control") && !hub.can.may("view") }
        assertTrue(canWords(hub, "control").contains("asks before")); assertTrue(canWords(hub, "view").contains("choose Phones"))
        hub.askFor("control")
        var asked: JSONObject? = null
        await("the question") { asked = pc.told.poll(); asked?.optString("t") == "can" }
        assertEquals("control", asked!!.getString("ask"))
        pc.control!!.send(can("ask", "no", "control").toByteArray())
        await("allowed for now") { hub.can.may("control") }
        pc.control!!.send(can("no", "yes").toByteArray())
        await("taken away") { !hub.can.may("control") && !hub.can.asks("control") && hub.maySee }
    }

    @Test fun whatIsNotAllowedIsNotClaimed() {
        pc.can = JSONObject("""{"control":"no","view":"yes","files":"yes","clip":"no"}"""); hub.pair(pc.laptop); hub.foreground()
        await("connected") { hub.online && !hub.can.may("clip") }
        while (pc.told.poll() != null) Unit
        app.getSystemService(android.content.ClipboardManager::class.java).setPrimaryClip(android.content.ClipData.newPlainText("x", "copied"))
        hub.notice = null
        assertFalse(hub.sendClip()); assertTrue(hub.notice!!.contains("clipboard"))
        hub.fetchClip(); hub.system("lock"); hub.record(true)
        assertFalse(hub.recording); assertTrue(hub.notice!!.contains("control it"))
        Thread.sleep(300)
        assertTrue(pc.told.none { it.optString("t") in setOf("clip", "clipget", "sys", "record") })
    }

    @Test fun olderLaptopsAllowEverything() { open(null); assertTrue(hub.can.may("control") && hub.maySee) }

    @Test fun aLaptopThatRefusesIsNotKnockedAt() {
        open(can("yes", "no"))
        await("told") { !hub.maySee }
        val stage = org.robolectric.Robolectric.buildActivity(android.app.Activity::class.java).setup().visible().get()
        stage.setContentView(ScreenView(app, hub) {})
        shadowOf(Looper.getMainLooper()).idle()
        assertNull("no screen channel while it is not allowed", pc.views.poll(1200, TimeUnit.MILLISECONDS))
        pc.control!!.send(can("yes", "yes").toByteArray())
        assertNotNull("it opens by itself once it is", pc.views.poll(8, TimeUnit.SECONDS))
        stage.setContentView(android.view.View(app))
    }

    @Test fun keepingTheAddOnAlive() {
        assertTrue(AddonControl.keep("Xiaomi").contains("autostart")); assertTrue(AddonControl.keep("OPPO").contains("auto launch"))
        assertTrue(AddonControl.keep("Google").contains("auto launch"))
    }
}
