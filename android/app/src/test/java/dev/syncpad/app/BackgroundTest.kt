package dev.syncpad.app

import android.app.AlarmManager
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.os.Looper
import androidx.test.core.app.ApplicationProvider
import dev.syncpad.app.net.Laptop
import dev.syncpad.app.net.Phase
import dev.syncpad.app.peer.PeerBoot
import dev.syncpad.app.peer.PeerService
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

/** SyncPad is closed and the laptop stays connected. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class BackgroundTest {
    private val app = ApplicationProvider.getApplicationContext<App>()
    private val hub get() = app.hub
    private val pc = FakeLaptop()
    private val notes get() = shadowOf(app.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager)
    private val alarms get() = shadowOf(app.getSystemService(Context.ALARM_SERVICE) as AlarmManager)

    private fun idle() = shadowOf(Looper.getMainLooper()).idle()
    private fun await(what: String, ms: Long = 8000, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + ms
        while (true) { idle(); if (ok()) return; if (System.currentTimeMillis() > end) fail("timed out: $what, ${hub.status}, told ${pc.told}"); Thread.sleep(10) }
    }
    private fun rested(v: Boolean) = pc.told.any { it.optString("t") == "rest" && it.optBoolean("v") == v }
    private fun service() = generateSequence { shadowOf(app).nextStartedService }.any { it.component?.className == PeerService::class.java.name }

    @Before fun up() { pc.knowsRest = true; hub.back.knockPort = java.net.DatagramSocket(0).use { it.localPort } }
    @After fun down() { hub.background(); hub.stayLinked = false; idle(); hub.link.stop(); pc.close() }

    private fun open() { hub.pair(pc.laptop); hub.foreground(); await("connected") { hub.online } }

    @Test fun leavingKeepsTheLaptop() {
        open(); assertTrue("the service runs before SyncPad is left", service())
        val s = hub.link.session
        hub.background(); await("rests") { rested(true) }
        Thread.sleep(5500); idle(); assertTrue(hub.online); assertEquals(s, hub.link.session)
        val c = Robolectric.buildService(PeerService::class.java).create().startCommand(0, 1)
        assertEquals("Connected to MY-PC", shadowOf(shadowOf(c.get()).lastForegroundNotification).contentTitle)
        // Copied text sent on purpose is set and shown.
        pc.control!!.send("""{"t":"hist","op":"text","id":"${"a".repeat(16)}","i":0,"of":1,"s":"hello","put":true}""".toByteArray())
        await("told") { notes.getNotification(42) != null }
        assertEquals("hello", hub.clipText)
        hub.foreground(); await("awake") { rested(false) }; assertEquals("no new connection", s, hub.link.session)
        c.destroy()
    }

    @Test fun switchedOffItLetsGo() {
        open(); hub.stayLinked = false; idle()
        hub.background(); await("gone") { hub.status.phase == Phase.OFF }
        assertFalse(rested(true))
    }

    @Test fun anOlderLaptopIsLetGo() {
        pc.knowsRest = false; open(); hub.background(); await("gone") { hub.status.phase == Phase.OFF }; assertFalse(rested(true))
    }

    @Test fun stoppedInTheNotificationUntilOpenedAgain() {
        open(); hub.background(); await("rests") { rested(true) }
        val c = Robolectric.buildService(PeerService::class.java).create().startCommand(0, 1)
        c.withIntent(Intent(app, PeerService::class.java).setAction(PeerService.STOP)).startCommand(0, 2)
        await("gone") { hub.status.phase == Phase.OFF }; assertTrue(shadowOf(c.get()).isStoppedBySelf); assertTrue("only for now", hub.stayLinked)
        hub.foreground(); await("back") { hub.online }
    }

    @Test fun aLostLaptopIsLookedForNowAndThen() {
        open(); hub.background(); await("rests") { rested(true) }
        pc.close(); pc.control!!.close(); await("lost") { !hub.online }
        await("an alarm") { alarms.scheduledAlarms.isNotEmpty() }
    }

    @Test fun afterARestartOfThePhone() {
        hub.pair(pc.laptop); idle(); hub.link.stop(); service()
        PeerBoot().onReceive(app, Intent(Intent.ACTION_BOOT_COMPLETED)); assertTrue(service())
        val c = Robolectric.buildService(PeerService::class.java).create().startCommand(0, 1)
        await("connected by itself") { hub.online && rested(true) }
        c.destroy()
    }

    /** That was allowed only while SyncPad is open. */
    @Test fun phoneFilesStayClosed() {
        hub.shareFiles = true; open(); hub.background(); await("rests") { rested(true) }
        pc.control!!.send("""{"t":"ask","rid":"r1","op":"list","path":""}""".toByteArray())
        val v = pc.views.poll(5, java.util.concurrent.TimeUnit.SECONDS)!!
        assertEquals("Open SyncPad on your phone to see its files", v.said("reply").getString("err"))
    }
}
