package dev.syncpad.app

import android.app.Activity
import android.content.Intent
import android.graphics.Bitmap
import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.test.core.app.ApplicationProvider
import dev.syncpad.app.control.Controls
import dev.syncpad.app.mirror.Mirror
import dev.syncpad.app.net.Laptop
import dev.syncpad.app.net.Phase
import dev.syncpad.app.ui.Root
import dev.syncpad.app.ui.Shell
import dev.syncpad.app.ui.Tab
import org.junit.After
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/** Asking, answering and the page, as far as that goes without a real screen to share. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h891dp-420dpi")
class MirrorUiTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()
    private val app get() = ApplicationProvider.getApplicationContext<App>()
    private val hub get() = app.hub
    private val called = ArrayList<String>()

    private val shell = object : Shell {
        override val hub get() = this@MirrorUiTest.hub
        override fun haptic(ms: Int) {}
        override fun scan() {}
        override fun paste() {}
        override fun landscape(on: Boolean) {}
        override fun enableBluetooth() {}
        override fun discoverable() {}
        override fun allowFiles() {}
        override fun askScreen() { called += "ask" }
        override fun askSound() { called += "sound" }
        override fun installAddon() { called += "install" }
        override fun openAddonSettings() { called += "settings" }
        override fun openBatterySettings() { called += "battery" }
    }

    @After fun down() { Controls.all = emptyList(); hub.link.stop() }

    private fun idle() { shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(100)) }
    private fun await(what: String, ms: Long = 8000, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + ms
        while (!ok()) { check(System.currentTimeMillis() < end) { "timed out: $what" }; idle(); Thread.sleep(20) }
    }

    private fun save(name: String) {
        val v = rule.activity.window.decorView
        val b = Bitmap.createBitmap(v.width, v.height, Bitmap.Config.ARGB_8888)
        rule.runOnUiThread { v.draw(android.graphics.Canvas(b)) }
        File(System.getProperty("syncpad.shots")!!, "$name.png").apply { parentFile!!.mkdirs() }.outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    @Test fun page() {
        hub.pair(Laptop("0011223344556677", "8899aabbccddeeff", "ab".repeat(32), "MY-PC", 9, emptyList()))
        rule.setContent { Root(shell, Tab.MORE) }
        rule.onNodeWithText("Share screen").performScrollTo().performClick(); rule.waitForIdle()
        rule.onNodeWithText("Not shared").assertExists()
        rule.onNodeWithText("Start").assertIsNotEnabled()             // no laptop there
        assertFalse("off unless the person wants it", hub.mirrorControl)
        save("mirror")
        rule.onNodeWithText("Let my laptop control this phone").assertExists()
        rule.onNodeWithText("Get it").performScrollTo().performClick()
        rule.onNodeWithText("Switch on").assertDoesNotExist()          // only once it is installed
        rule.onNodeWithText("Keep SyncPad running").performScrollTo().performClick(); rule.waitForIdle()
        assertEquals(listOf("install", "battery"), called)
        save("mirror_end")
        assertEquals(2, rule.onAllNodes(hasText("Not set up")).fetchSemanticsNodes().size)
        Controls.all = listOf(FakeControl("addon"))
        await("ready") { rule.mainClock.advanceTimeBy(300); rule.waitForIdle(); rule.onAllNodes(hasText("Ready")).fetchSemanticsNodes().size == 1 }
        assertTrue(rule.onAllNodes(hasText("Get it")).fetchSemanticsNodes().isEmpty())
    }

    @Test @Config(qualifiers = "w340dp-h620dp-320dpi", fontScale = 1.3f) fun pageOnASmallPhone() {
        hub.pair(Laptop("0011223344556677", "8899aabbccddeeff", "ab".repeat(32), "MY-PC", 9, emptyList()))
        rule.setContent { Root(shell, Tab.MORE, "mirror") }
        rule.waitForIdle(); save("small_mirror")
    }

    /** The laptop asks, SyncPad is not in front: the link stays while the question is open, and goes when it is answered. */
    @Test fun linkStaysWhileAsking() = FakeLaptop().use { pc ->
        hub.pair(pc.laptop)
        await("connect") { hub.status.phase == Phase.CONNECTED }
        pc.control!!.send("""{"t":"mirror","a":"start","rid":"01020304","w":1920,"fps":60,"far":false}""".toByteArray())
        await("asking") { hub.mirror.stage == Mirror.Stage.ASKING }
        pc.toldState().let { assertEquals("asking", it.getString("state")); assertEquals("01020304", it.getString("rid")) }
        assertEquals("a notification brings the person back", 1, shadowOf(app.getSystemService(android.app.NotificationManager::class.java)).size())
        hub.background()
        val end = System.currentTimeMillis() + 1500
        while (System.currentTimeMillis() < end) { idle(); Thread.sleep(20); assertEquals(Phase.CONNECTED, hub.link.status.phase) }
        hub.mirror.answered(Activity.RESULT_CANCELED, null)
        pc.toldState().let { assertEquals("denied", it.getString("state")); assertEquals("user", it.getString("why")) }
        assertFalse(hub.mirror.busy)
        assertEquals(0, shadowOf(app.getSystemService(android.app.NotificationManager::class.java)).size())
        await("then the link goes") { hub.link.status.phase == Phase.OFF }
    }

    /** Android would not ask any more, but the switch here is off: SyncPad asks itself. With the switch on nobody is asked. */
    @Test fun askingWithoutAndroid() {
        val ops = shadowOf(app.getSystemService(android.app.AppOpsManager::class.java))
        ops.setMode("android:project_media", android.os.Process.myUid(), app.packageName, android.app.AppOpsManager.MODE_ALLOWED)
        hub.pair(Laptop("0011223344556677", "8899aabbccddeeff", "ab".repeat(32), "MY-PC", 9, emptyList()))
        hub.foreground(); hub.shellForUpdate = shell
        rule.setContent { Root(shell, Tab.MORE, "mirror") }
        val start = org.json.JSONObject("""{"a":"start","rid":"01020304"}""")
        rule.runOnIdle { hub.mirror.told(start) }; rule.waitForIdle()
        assertTrue(called.isEmpty()); save("mirror_own_question")
        rule.onNodeWithText("Not now").performClick(); rule.waitForIdle()
        assertEquals("denied", hub.mirror.ended)
        rule.runOnIdle { hub.mirror.told(start) }; rule.waitForIdle()
        rule.runOnIdle { hub.mirror.allowStart(true) }
        assertEquals(listOf("ask"), called)
        rule.runOnIdle { hub.mirror.answered(Activity.RESULT_CANCELED, null); hub.mirrorFree = true; hub.mirror.settle() }
        assertTrue(hub.mirror.free); save("mirror_free")
        rule.runOnIdle { hub.mirror.told(start) }
        assertEquals("nothing to tap", listOf("ask", "ask"), called); assertFalse(hub.mirror.wantsStart)
        rule.runOnIdle { hub.mirror.answered(Activity.RESULT_CANCELED, null); hub.mirrorFree = false }
    }

    private val laptopA = Laptop("0011223344556677", "8899aabbccddeeff", "ab".repeat(32), "MY-PC", 9, emptyList())
    private val laptopB = laptopA.copy(hostId = "7766554433221100", name = "OTHER")

    /** What one laptop may do says nothing about another. */
    @Test fun permissionsAreForOneLaptop() {
        hub.pair(laptopA)
        hub.mirrorControl = true; hub.mirrorFree = true
        hub.pair(laptopB)
        assertFalse(hub.mirrorControl); assertFalse(hub.mirrorFree)
        assertTrue(laptopA.hostId in hub.mayControl); assertFalse(laptopB.hostId in hub.mayControl)
        hub.select(laptopA)
        assertTrue(hub.mirrorControl); assertTrue(hub.mirrorFree)
        assertTrue("kept", app.getSharedPreferences("syncpad", 0).getStringSet("maycontrol", null)!!.contains(laptopA.hostId))
        hub.forget(laptopA); hub.pair(laptopA)
        assertFalse("forgotten with the laptop", hub.mirrorControl || hub.mirrorFree)
    }

    /** The page says how far the helper got with Android's setting. */
    @Test fun pageSaysWhyAndroidStillAsks() {
        shadowOf(app.getSystemService(android.app.AppOpsManager::class.java))
            .setMode("android:project_media", android.os.Process.myUid(), app.packageName, android.app.AppOpsManager.MODE_DEFAULT)
        hub.pair(laptopA); Controls.all = emptyList(); hub.mirrorFree = true
        rule.setContent { Root(shell, Tab.MORE, "mirror") }; rule.waitForIdle()
        assertEquals(Mirror.Free.NO_HELPER, hub.mirror.freeing)
        rule.onNode(hasText("the cable helper is not connected", substring = true)).assertExists()
        rule.runOnIdle { hub.mirrorFree = false }; rule.waitForIdle()
        assertEquals(Mirror.Free.DONE, hub.mirror.freeing)
        assertTrue(rule.onAllNodes(hasText("cable helper", substring = true)).fetchSemanticsNodes().isEmpty())
    }

    /** Sharing as far as it goes here: the service in front, with a projection that shows nothing. */
    private fun share(): android.app.Service {
        val i = Intent("yes")
        hub.mirror.start(); hub.mirror.answered(Activity.RESULT_OK, i)
        val s = org.robolectric.Robolectric.buildService(dev.syncpad.app.mirror.MirrorService::class.java, shadowOf(app).nextStartedService).create().get()
        val p = org.robolectric.shadow.api.Shadow.newInstanceOf(android.media.projection.MediaProjection::class.java)
        begun(s, p)
        return s
    }
    /** What Mirror.begin leaves behind, without an encoder. */
    private fun begun(s: android.app.Service, p: android.media.projection.MediaProjection) {
        for ((n, v) in listOf("service" to s, "projection" to p)) Mirror::class.java.getDeclaredField(n).apply { isAccessible = true }.set(hub.mirror, v)
    }

    /** Stopped and started at once: Android gives the new one the same service, which the old one must not end. */
    @Test fun startedAgainWhileTheLastOneEnds() {
        hub.pair(laptopA)
        val s = share()
        hub.mirror.stop("user")
        hub.mirror.start(); hub.mirror.answered(Activity.RESULT_OK, Intent("yes"))
        await("the old one is gone") { Thread.getAllStackTraces().keys.none { it.name == "syncpad-mirror-end" } }; idle()
        assertFalse("the service stays", shadowOf(s).isStoppedBySelf); assertTrue(hub.mirror.sharing)
        hub.mirror.stop("user"); idle()
        val t = share()
        hub.mirror.stop("user")
        await("else it ends") { shadowOf(t).isStoppedBySelf }
    }

    private val notes get() = shadowOf(app.getSystemService(android.app.NotificationManager::class.java))
    private fun askControl() { Mirror::class.java.getDeclaredMethod("askControl").apply { isAccessible = true }.invoke(hub.mirror) }

    /** Swiped away is not an answer: asking again shows it again. */
    @Test fun askedAgainAfterASwipe() {
        hub.pair(laptopA); shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(11))
        askControl(); assertEquals(1, notes.size())
        assertEquals(listOf("Allow", "Not now"), notes.allNotifications.single().actions.map { it.title })
        app.getSystemService(android.app.NotificationManager::class.java).cancelAll(); assertEquals(0, notes.size())
        askControl(); assertEquals(1, notes.size())
        // Before Android 12 a button would work on the lock screen, for anyone.
        org.robolectric.util.ReflectionHelpers.setStaticField(android.os.Build.VERSION::class.java, "SDK_INT", 30)
        try { askControl() } finally { org.robolectric.util.ReflectionHelpers.setStaticField(android.os.Build.VERSION::class.java, "SDK_INT", 34) }
        assertEquals(listOf("Not now"), notes.allNotifications.single().actions.map { it.title })
        hub.mirror.allowControl(false); assertEquals(0, notes.size())
        askControl(); assertEquals("not at once after a no", 0, notes.size())
        assertFalse(hub.mirrorControl)
    }

    /** A question nobody answers ends by itself once SyncPad is not in front, whoever asked it. */
    @Test fun anOpenQuestionEnds() {
        hub.pair(laptopA); hub.foreground(); hub.shellForUpdate = shell
        hub.mirror.start(); assertEquals(listOf("ask"), called)
        fun wait(s: Long) = shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(s))
        wait(300); assertTrue("Android's question is on the screen", hub.mirror.busy)
        hub.background(); wait(50); assertTrue(hub.mirror.busy)
        hub.foreground(); wait(300); assertTrue("came back in time", hub.mirror.busy)
        hub.background(); wait(61); assertFalse(hub.mirror.busy)
        hub.mirror.answered(Activity.RESULT_OK, Intent("yes")); assertFalse("too late", hub.mirror.busy)
    }

    /** Agreed: the service is started with the answer, and the link stays while it shares. */
    @Test fun linkStaysWhileSharing() = FakeLaptop().use { pc ->
        hub.pair(pc.laptop)
        await("connect") { hub.status.phase == Phase.CONNECTED }
        hub.mirror.start()
        hub.mirror.answered(Activity.RESULT_OK, Intent("yes"))
        assertEquals(Mirror.Stage.STARTING, hub.mirror.stage)
        assertEquals("dev.syncpad.app.mirror.MirrorService", generateSequence { shadowOf(app).nextStartedService }.map { it.component!!.className }.first { "PeerService" !in it })
        hub.background()
        val end = System.currentTimeMillis() + 1500
        while (System.currentTimeMillis() < end) { idle(); Thread.sleep(20); assertEquals(Phase.CONNECTED, hub.link.status.phase) }
        assertEquals("asking", pc.toldState().getString("state"))
        pc.control!!.send("""{"t":"mirror","a":"stop"}""".toByteArray())
        await("stopped") { !hub.mirror.busy }
        assertEquals("stopped", pc.toldState().getString("state"))
        await("then the link goes") { hub.link.status.phase == Phase.OFF }
    }

    /** Agreed for one laptop: never shown to another. */
    @Test fun anotherLaptopEndsIt() = FakeLaptop().use { pc ->
        hub.pair(pc.laptop)
        await("connect") { hub.status.phase == Phase.CONNECTED }
        hub.mirror.start()
        hub.mirror.answered(Activity.RESULT_OK, Intent("yes"))
        hub.select(pc.laptop)
        assertTrue(hub.mirror.sharing)
        hub.pair(pc.laptop.copy(hostId = "7766554433221100", name = "OTHER"))
        assertFalse(hub.mirror.busy)
    }

    private fun grant() = shadowOf(app).grantPermissions(android.Manifest.permission.RECORD_AUDIO)

    /** One plain sentence first, then Android's question, and only then the switch counts. For one laptop. */
    @Test fun allowingSound() {
        shadowOf(app).denyPermissions(android.Manifest.permission.RECORD_AUDIO)
        hub.pair(laptopA); hub.maySound.put(laptopA.hostId, false); hub.foreground(); hub.shellForUpdate = shell
        rule.setContent { Root(shell, Tab.MORE, "mirror") }; rule.waitForIdle()
        assertFalse("off unless the person wants it", hub.mirrorSound)
        rule.runOnIdle { hub.mirror.switchSound(true) }; rule.waitForIdle()
        assertFalse(hub.mirrorSound); assertTrue(called.isEmpty()); save("sound_question")
        rule.onNodeWithText("Not now").performClick(); rule.waitForIdle()
        assertFalse(hub.mirrorSound || hub.mirror.wantsSound)
        rule.runOnIdle { hub.mirror.switchSound(true) }; rule.waitForIdle()
        rule.onNodeWithText("Allow").performClick(); rule.waitForIdle()
        assertEquals(listOf("sound"), called); assertTrue(hub.mirrorSound); assertFalse("Android has not said yes", hub.mirror.maySound())
        rule.onNodeWithText("Allow it in Android").performScrollTo(); save("sound_not_yet")
        grant(); rule.runOnIdle { hub.mirror.soundAnswered() }; rule.waitForIdle()
        assertTrue(hub.mirror.maySound())
        rule.onNodeWithText("Allow it in Android").assertDoesNotExist(); save("sound_on")
        rule.runOnIdle { hub.pair(laptopB) }
        assertFalse("another laptop", hub.mirror.maySound())
        rule.runOnIdle { hub.mirror.switchSound(true) }; assertTrue("nothing left to ask", hub.mirrorSound && !hub.mirror.wantsSound)
        rule.runOnIdle { hub.forget(laptopB) }; assertFalse(laptopB.hostId in hub.maySound)
    }

    /** The laptop asks while another app is in front: a notification brings the person to the question. */
    @Test fun soundAskedFromAfar() {
        shadowOf(app).denyPermissions(android.Manifest.permission.RECORD_AUDIO)
        hub.pair(laptopA); hub.maySound.put(laptopA.hostId, false); hub.background()
        Mirror::class.java.getDeclaredMethod("askSound").apply { isAccessible = true }.invoke(hub.mirror)
        assertTrue(hub.mirror.wantsSound)
        assertEquals("Play this phone's sound on MY-PC?", notes.allNotifications.single().extras.getString("android.title"))
        hub.mirror.allowSound(false); assertEquals(0, notes.size()); assertFalse(hub.mirrorSound)
    }

    /** Only Android 11 wants the service to be of the microphone type, and only once sound is allowed. */
    @Test @Config(sdk = [30]) fun serviceTypeOnAndroid11() {
        hub.pair(laptopA)
        val s = share() as dev.syncpad.app.mirror.MirrorService
        val screen = android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION
        s.front(false); assertEquals(screen, s.foregroundServiceType)
        s.front(true); assertEquals(screen or android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE, s.foregroundServiceType)
        hub.mirror.stop("user")
    }
    @Test fun serviceTypeSince() {
        hub.pair(laptopA)
        val s = share() as dev.syncpad.app.mirror.MirrorService
        s.front(true); assertEquals(android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION, s.foregroundServiceType)
        hub.mirror.stop("user")
    }

    @Test fun manifest() {
        val s = app.packageManager.getServiceInfo(android.content.ComponentName(app, "dev.syncpad.app.mirror.MirrorService"), 0)
        assertFalse(s.exported)
        // The second is for Android 11 only, see MirrorService.front.
        assertEquals(android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION or android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE, s.foregroundServiceType)
        val asks = app.packageManager.getPackageInfo(app.packageName, android.content.pm.PackageManager.GET_PERMISSIONS).requestedPermissions!!.toList()
        assertFalse("never the microphone in the background", "android.permission.FOREGROUND_SERVICE_MICROPHONE" in asks)
        assertTrue(asks.containsAll(listOf("RECORD_AUDIO", "FOREGROUND_SERVICE", "FOREGROUND_SERVICE_MEDIA_PROJECTION", "POST_NOTIFICATIONS").map { "android.permission.$it" }))
    }
}
