package dev.syncpad.app

import android.app.NotificationManager
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.core.content.pm.ShortcutManagerCompat
import androidx.test.core.app.ApplicationProvider
import com.google.zxing.BinaryBitmap
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import dev.syncpad.app.net.Laptop
import dev.syncpad.app.p2p.Item
import dev.syncpad.app.p2p.P2p
import dev.syncpad.app.peer.Pairing
import dev.syncpad.app.peer.Pairing.Step
import dev.syncpad.app.peer.Peer
import dev.syncpad.app.peer.PeerCode
import dev.syncpad.app.peer.PeerCodes
import dev.syncpad.app.peer.PeerService
import dev.syncpad.app.peer.Phones
import dev.syncpad.app.peer.Radio
import dev.syncpad.app.peer.Way
import dev.syncpad.app.ui.Question
import dev.syncpad.app.ui.Root
import dev.syncpad.app.ui.Shell
import dev.syncpad.app.ui.Tab
import dev.syncpad.app.ui.Theme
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

/** The Phones page and pairing, with a made-up other phone. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h891dp-420dpi")
class PhonesUiTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()
    private val app get() = ApplicationProvider.getApplicationContext<App>()
    private val hub get() = app.hub
    private val phones get() = hub.phones
    private val net = FakeNet()
    private val radio = FakeRadio()
    private var scans = 0
    private var asked = emptyList<String>()

    private val shell = object : Shell {
        override val hub get() = this@PhonesUiTest.hub
        override fun haptic(ms: Int) {}
        override fun scan() {}
        override fun scanPhone() { scans++ }
        override fun allow(needed: List<String>, then: (Boolean) -> Unit) { asked = needed; then(true) }
        override fun paste() {}
        override fun landscape(on: Boolean) {}
        override fun enableBluetooth() {}
        override fun discoverable() {}
        override fun allowFiles() {}
    }

    private val one = Peer("b".repeat(64), "Kitchen phone")
    private val two = Peer("c".repeat(64), "Blue phone", auto = true)

    @Before fun up() {
        android.provider.Settings.Global.putString(app.contentResolver, android.provider.Settings.Global.DEVICE_NAME, "My phone")
        phones.use(net, radio)
    }

    private fun idle(ms: Long = 60) { shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(ms)); rule.waitForIdle() }
    private fun await(what: String, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + 10_000
        while (!ok()) { check(System.currentTimeMillis() < end) { "timed out: $what" }; Thread.sleep(10); idle(20) }
        idle()
    }
    private fun page(then: () -> Unit = {}) { rule.setContent { Root(shell, Tab.MORE, "p2p") }; idle(); then(); idle() }
    private fun has(t: String) = rule.onAllNodes(hasText(t, substring = true)).fetchSemanticsNodes().isNotEmpty()
    private fun tap(t: String) { rule.onNodeWithText(t).performClick(); idle() }
    private fun row(id: String, out: Boolean, state: String, name: String, size: Long, clip: Boolean = false, who: String = one.name, why: String = "", moved: Long = 0) =
        P2p.Row(Item(id, "b$id", out, clip, name, size, who, state, why, way = Item.DIRECT), peer = one.id).also { it.moved = moved }

    private fun grab(): Bitmap {
        rule.waitForIdle()
        val v = rule.activity.window.decorView
        val b = Bitmap.createBitmap(v.width, v.height, Bitmap.Config.ARGB_8888)
        rule.runOnUiThread { v.draw(android.graphics.Canvas(b)) }
        return b
    }
    /** Dialogs have a window of their own, on top of the page. */
    private fun grabAll(): Bitmap {
        val b = grab()
        val g = Class.forName("android.view.WindowManagerGlobal").let { c -> val i = c.getMethod("getInstance").invoke(null); c.getDeclaredField("mViews").apply { isAccessible = true }.get(i) as List<*> }
        rule.runOnUiThread { g.filterIsInstance<android.view.View>().filter { it !== rule.activity.window.decorView && it.width > 0 }.forEach { v ->
            android.graphics.Canvas(b).apply { drawColor(0x99000000.toInt()); translate((b.width - v.width) / 2f, (b.height - v.height) / 2f); v.draw(this) } } }
        return b
    }
    private fun save(name: String, b: Bitmap = grab()) =
        File(System.getProperty("syncpad.shots")!!, "v12/$name.png").apply { parentFile!!.mkdirs() }.outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }

    private fun transfers() {
        phones.share.rows += listOf(
            row("1", true, Item.ACCEPTED, "Trip to the lake.mp4", 512_000_000, moved = 210_000_000),
            row("2", false, Item.DONE, "Reading list.pdf", 1_840_000).also { it.uri = Uri.parse("content://x/1") },
            row("3", true, Item.DONE, "", 40, clip = true),
            row("4", true, Item.DECLINED, "IMG_2041.jpg", 4_100_000))
    }
    private fun laptop(vararg names: String) {
        hub.pair(Laptop("0011223344556677", "8899aabbccddeeff", "ab".repeat(32), "MY-PC", 9, emptyList()))
        // It looks for the laptop now; that it is not connected must have been said before the list comes, as it empties it.
        idle(); hub.link.stop(); Thread.sleep(50); idle()
        hub.p2p.told(org.json.JSONObject().put("t", "phones").put("on", true).put("list", org.json.JSONArray().apply {
            names.forEachIndexed { i, n -> put(org.json.JSONObject().put("h", "h$i").put("name", n).put("live", i == 0).put("auto", false)) } }))
    }

    // ---- the page in every state, as pictures: all of them at two text sizes
    private fun pictures(tag: String) {
        rule.setContent { Root(shell, Tab.MORE, "p2p") }
        idle(); save("none$tag")
        assertFalse("no laptop here", has("laptop"))
        phones.network(false); idle(); save("none_no_wifi$tag")
        phones.pairing.show(); await("code") { (phones.pairing.step as? Step.Showing)?.link != null }; idle(400); save("code$tag")
        net.ask!!("Kitchen phone") {}; await("asks") { phones.pairing.step is Step.Asking }; idle(400); save("asks$tag")
        tap("Pair"); idle(400); save("finishing$tag")
        net.done!!(one, ""); await("done") { phones.pairing.step is Step.Done }; idle(600); save("done$tag")
        idle(3000); assertNull(phones.pairing.step)
        save("one_away$tag")
        rule.onNodeWithText("Stay reachable").performScrollTo(); idle(); save("one_away_end$tag")
        phones.stay(true); idle(300); rule.onNodeWithText("Allow it in the background").performScrollTo(); save("stay_on$tag"); phones.stay(false); idle(300)
        rule.onNodeWithText("Pair another phone").performScrollTo(); tap("Pair another phone"); idle(500); rule.onNodeWithText("Scan a code").performScrollTo(); save("another$tag"); tap("Pair another phone"); idle(500)
        rule.onNodeWithText("Kitchen phone").performScrollTo()
        net.onWay(one.id, Way.NEARBY); await("there") { phones.there(one.id) }; save("one$tag")
        tap("Kitchen phone"); idle(500); save("one_options$tag")
        tap("Rename"); idle(300); rule.onNodeWithText("Name on this phone").performScrollTo(); save("rename$tag"); rule.onNodeWithText("Cancel").performScrollTo(); tap("Cancel")
        rule.onNodeWithText("Forget this phone").performScrollTo(); tap("Forget this phone"); idle(300); save("forget$tag", grabAll()); tap("Cancel")
        rule.onNodeWithText("Kitchen phone").performScrollTo(); tap("Kitchen phone"); idle(500)
        rule.runOnUiThread { transfers() }; idle(500); save("one_transfers$tag")
        phones.book.put(two); net.onWay(two.id, Way.RELAY); phones.picked = one.id
        await("two") { phones.there(two.id) }; laptop("Old tablet", "Spare phone"); idle(300); save("several$tag")
        rule.onNodeWithText("Through your laptop").performScrollTo(); idle()
        rule.onNodeWithText("Old tablet").performScrollTo(); tap("Old tablet"); idle(500); assertEquals("one for each way", 2, rule.onAllNodes(hasText("Clipboard")).fetchSemanticsNodes().size); rule.onNodeWithText("Spare phone").performScrollTo(); save("laptop$tag")
        hub.p2p.pending = P2p.Pending(listOf(Uri.parse("content://a/b"), Uri.parse("content://a/c")), null); idle(400); rule.onNodeWithText("Send 2 files to").assertIsDisplayed(); save("send_to$tag")
        hub.p2p.pending = null; phones.share.rows.clear(); idle(400)
        for ((name, stage) in listOf("radio_search" to Radio.Stage.SEARCHING, "radio_on" to Radio.Stage.ON, "radio_failed" to Radio.Stage.FAILED)) {
            radio.stage = stage; radio.why = if (stage == Radio.Stage.FAILED) "The other phone was not found. Tap the same there too." else ""
            idle(300); rule.onNodeWithText("Photos").performScrollTo(); save(name + tag)
        }
        radio.stage = Radio.Stage.OFF
        phones.pairing.join(PeerCode("d".repeat(64), "ab".repeat(16), "Garden phone", "", emptyList(), 0)); idle(400); save("joining$tag")
        net.done!!(null, "unreachable"); await("failed") { phones.pairing.step is Step.Failed }; idle(400); save("failed$tag")
        phones.pairing.close(); idle(400)
    }

    @Test fun picturesPlain() = pictures("")
    @Test @Config(fontScale = 1.5f) fun picturesLarge() = pictures("_large")
    @Test @Config(qualifiers = "w340dp-h600dp-320dpi", fontScale = 1.5f) fun picturesSmall() = pictures("_small")
    @Test @Config(qualifiers = "w800dp-h360dp-land-420dpi") fun picturesWide() = pictures("_wide")

    @Test fun question() {
        rule.setContent { Theme { Question(P2p.Question("b", "Kitchen phone", false, 3, "Trip to the lake.mp4", 520_000_000), "Kitchen phone wants to send you 3 files", { _, _ -> }) {} } }
        idle(300); save("question", grabAll())
    }

    @Test @Config(qualifiers = "w340dp-h600dp-320dpi", fontScale = 1.3f) fun welcomeLeadsHere() {
        rule.setContent { Root(shell) }; idle(); save("welcome_small")
        tap("No laptop? Connect two phones"); idle(400)
        assertTrue(has("Connect two phones") && has("Show my code"))
    }

    @Test fun morePage() { phones.book.put(one); rule.setContent { Root(shell, Tab.MORE) }; idle(); rule.onNodeWithText("Phones").performScrollTo(); save("more"); tap("Phones"); idle(400); assertTrue(has("Photos")) }

    // ---- pairing
    @Test fun theCodeCanBeScannedOffTheScreen() {
        page { phones.pairing.show() }
        await("code") { (phones.pairing.step as? Step.Showing)?.link != null }; idle(500)
        val b = grab()
        val px = IntArray(b.width * b.height).also { b.getPixels(it, 0, b.width, 0, 0, b.width, b.height) }
        val text = QRCodeReader().decode(BinaryBitmap(HybridBinarizer(RGBLuminanceSource(b.width, b.height, px)))).text
        val c = (PeerCodes.read(text) as PeerCodes.Read.Phone).code
        assertEquals(net.me, c.id); assertEquals("Käthe's phone", c.name); assertEquals("only the IPv4 one goes into the code", 1, c.addrs.size)
        assertTrue(has("My phone"))
    }

    @Test fun aNewCodeComesByItself() {
        page { phones.pairing.show() }
        await("first") { net.codes == 1 && (phones.pairing.step as? Step.Showing)?.link != null }
        val first = (phones.pairing.step as Step.Showing).link
        idle(121_000); await("second") { net.codes == 2 && (phones.pairing.step as? Step.Showing)?.link.let { it != null && it != first } }
        idle(60_000); net.done!!(null, "late")                                       // the other side of the clock was quicker
        await("third") { net.codes == 3 }
        phones.pairing.left(); idle(200_000); assertEquals("nobody looks, so no code", 3, net.codes)
        phones.pairing.back(); await("back") { net.codes == 4 }
        phones.pairing.close(); idle(); await("called off") { net.did.last() == "cancel" }
    }

    @Test fun pairingOnThePhoneThatShows() {
        page { tap("Show my code") }
        await("code") { net.ask != null && (phones.pairing.step as? Step.Showing)?.link != null }
        var answer: Boolean? = null
        net.ask!!("Kitchen\u202E phone\n") { answer = it }
        await("asks") { has("Pair with Kitchen phone?") }
        var second: Boolean? = null
        net.ask!!("Someone") { second = it }; await("one at a time") { second == false }
        tap("Pair"); assertEquals(true, answer)
        net.done!!(one, ""); await("done") { has("Kitchen phone is paired") }
        idle(3000); await("closed") { phones.pairing.step == null }
        assertEquals(listOf(one.name), phones.all.map { it.name })
        assertTrue(has("Photos"))
    }

    @Test fun sayingNo() {
        page { phones.pairing.show() }
        await("code") { net.ask != null }
        var answer: Boolean? = null
        net.ask!!("Kitchen phone") { answer = it }; await("asks") { has("Not now") }
        tap("Not now"); assertEquals(false, answer)
        net.done!!(null, "declined"); idle(300)
        assertNull("no error for one's own no", phones.pairing.step)
    }

    @Test fun everyFailureHasASentenceAndAButton() {
        page()
        val code = PeerCode("d".repeat(64), "ab".repeat(16), "Garden phone", "", emptyList(), 0)
        val seen = HashSet<String>()
        for (why in listOf("late", "declined", "unreachable", "used", "old", "something new")) {
            net.done = null
            hub.scanned(PeerCodes.text(code)); await("joining") { net.done != null }
            assertTrue(has("Tap Pair on Garden phone"))
            net.done!!(null, why); await(why) { has("Not paired") }
            seen += (phones.pairing.step as Step.Failed).let { dev.syncpad.app.ui.pairWords(it.why, it.name, it.showing).first }
        }
        assertEquals(6, seen.size)
        tap("Try again"); assertEquals(1, scans); assertNull(phones.pairing.step)
        hub.scanned(PeerCodes.text(code.copy(id = net.me))); idle(); assertTrue(has("this phone's own code"))
        net.ready = false
        phones.pairing.show(); await("no start") { has("could not start") }
        tap("Try again"); await("again") { has("could not start") }
        net.done = null
        hub.scanned(PeerCodes.text(code)); await("joining") { net.done != null }
        net.done!!(null, ""); await("called off") { phones.pairing.step == null }
    }

    @Test fun theScannerKnowsBothKinds() {
        page()
        hub.scanned("syncpad://pair?v=1&h=0011223344556677&d=8899aabbccddeeff&k=${"ab".repeat(32)}&n=PC&p=9&a=10.0.0.2")
        assertEquals("PC", hub.laptops.single().name)
        hub.scanned("https://example.org"); assertEquals("That is not a SyncPad code", hub.notice)
        listOf("syncpad://phone", "syncpad://phone/", "syncpad://phone/!!", "syncpad://phone/AQID", "syncpad://phone/" + "x".repeat(4000)).forEach { hub.notice = null; hub.scanned(it); assertEquals(it.take(30), "That is not a SyncPad code", hub.notice) }
        assertNull(phones.pairing.step)
    }

    @Test fun pairingOnceMoreKeepsWhatThePersonSet() {
        phones.book.put(one.copy(name = "Mum", auto = true))
        phones.pairing.join(PeerCode(one.id, "ab".repeat(16), "Kitchen phone", "", emptyList(), 0))
        await("joining") { net.done != null }
        net.done!!(one.copy(addrs = listOf("10.0.0.9:1")), ""); await("done") { phones.pairing.step is Step.Done }
        phones.all.single().let { assertEquals("Mum", it.name); assertTrue(it.auto); assertEquals(1, it.addrs.size) }
    }

    // ---- one phone
    @Test fun optionsOfAPhone() {
        phones.book.put(one); page { tap("Kitchen phone") }; idle(500)
        tap("Rename"); rule.onNodeWithText("Name on this phone").performTextReplacement("Attic phone"); tap("Save")
        assertEquals("Attic phone", phones.all.single().name)
        phones.always(one.id, true); assertTrue(phones.all.single().auto)
        tap("Forget this phone"); assertTrue(has("Forget Attic phone?")); assertEquals(1, phones.all.size)
        rule.onNodeWithText("Forget").performClick(); idle(400)
        assertTrue(phones.all.isEmpty()); assertTrue(has("Show my code"))
        await("dropped") { "drop b" in net.did }
    }

    @Test fun radioAsksOnlyWhenTapped() {
        phones.book.put(one); radio.need = listOf("android.permission.NEARBY_WIFI_DEVICES")
        page(); assertTrue(asked.isEmpty())
        tap("No Wi-Fi? Connect the phones directly")
        assertEquals(radio.need, asked); assertTrue(has("Looking for the other phone"))
        tap("Cancel"); assertEquals(Radio.Stage.OFF, radio.stage)
        net.onWay(one.id, Way.NEARBY); await("there") { phones.there(one.id) }
        assertFalse(has("No Wi-Fi?"))
    }

    /** Not paired yet and no network: first the link, then the code. */
    @Test fun radioBeforePairing() {
        page(); phones.network(false); phones.pairing.show()
        await("code") { (phones.pairing.step as? Step.Showing)?.link != null }; save("code_no_wifi")
        tap("No Wi-Fi? Connect the phones directly first"); idle(400)
        assertNull(phones.pairing.step); assertTrue(has("It can take a minute"))
        radio.why = "Accept the question on the other phone."; idle(); assertTrue(has("Accept the question on the other phone."))
        val heard = ArrayList<String>(); phones.hint = { m, o -> heard += "$m $o" }
        radio.stage = Radio.Stage.ON; radio.why = ""; radio.onLink("192.168.49.1", null); idle()
        assertTrue(has("Now show the code")); save("radio_unpaired")
        tap("Disconnect"); assertEquals(listOf("192.168.49.1 null", " null"), heard)
    }

    @Test fun theNetworkSideHearsWhetherAnyoneIsReachable() {
        val heard = java.util.concurrent.CopyOnWriteArrayList<String>()
        phones.tell = { f, k -> heard += "$f $k" }
        phones.book.put(one); hub.foreground(); await("front") { heard.lastOrNull() == "true false" }
        hub.background(); await("left") { heard.last() == "false false" }
        hub.foreground(); phones.stay(true); hub.background(); await("stays") { heard.last() == "false true" }
    }

    @Test fun radioStopsSearchingWhenLeft() {
        phones.book.put(one); phones.stay(true); hub.foreground(); page()
        radio.start(""); idle(); hub.background(); idle(); assertEquals(Radio.Stage.OFF, radio.stage)
    }

    @Test fun radioIsHiddenWhereItCannotWork() { radio.possible = false; phones.book.put(one); phones.network(false); page(); assertFalse(has("No Wi-Fi?")) }

    // ---- the share sheet
    private fun shortcuts() = ShortcutManagerCompat.getDynamicShortcuts(app).map { it.shortLabel.toString() }.sorted()

    @Test fun eachPhoneIsATargetInTheShareSheet() {
        phones.book.put(one); phones.book.put(two); hub.foreground()
        await("there") { shortcuts() == listOf("Blue phone", "Kitchen phone") }
        ShortcutManagerCompat.getDynamicShortcuts(app).forEach { assertTrue(Phones.CATEGORY in it.categories!!); assertFalse("the id gives nothing away", it.id.contains(one.id) || it.id.contains(two.id)) }
        phones.rename(two.id, "Red phone"); await("renamed") { shortcuts() == listOf("Kitchen phone", "Red phone") }
        phones.forget(one.id); await("gone") { shortcuts() == listOf("Red phone") }
    }

    private fun shared(id: String?) = Intent(Intent.ACTION_SEND).setClassName(app, "dev.syncpad.app.MainActivity").setType("text/plain").putExtra(Intent.EXTRA_TEXT, "hello").apply { if (id != null) putExtra(ShortcutManagerCompat.EXTRA_SHORTCUT_ID, id) }

    @Test fun aTargetGoesStraightToItsPhone() {
        phones.book.put(one); phones.book.put(two); phones.picked = one.id
        val a = Robolectric.buildActivity(MainActivity::class.java, shared(phones.shareId(two.id))).setup().get()
        assertNull(hub.p2p.pending); assertEquals(two.id, phones.picked); assertEquals("Sending to Blue phone", hub.notice)
        a.finish()
        Robolectric.buildActivity(MainActivity::class.java, shared("phone-made-up")).setup()
        assertEquals("nobody guesses a phone: the page asks", "hello", hub.p2p.pending!!.text)
    }

    @Test fun aLinkFromAnotherAppOnlyAsks() {
        val link = PeerCodes.text(PeerCode(two.id, "ab".repeat(16), two.name, "", emptyList(), 0))
        Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_VIEW, Uri.parse(link)).setClassName(app, "dev.syncpad.app.MainActivity")).setup()
        assertTrue(phones.pairing.step is Step.Offered); assertTrue(net.did.none { it.startsWith("join") })
    }

    // ---- while SyncPad is closed
    private fun started() = shadowOf(app).nextStartedService?.component?.className == PeerService::class.java.name

    @Test fun leavingLetsTheConnectionsRest() {
        phones.book.put(one); hub.foreground(); await("hello") { "greet" in net.did }
        assertFalse(started())
        hub.background(); await("dropped") { "drop b" in net.did }
        assertFalse("nothing runs on", started())
    }

    @Test @Config(sdk = [30, 34, 36]) fun stayingReachable() {
        phones.book.put(one); hub.foreground()
        page(); rule.onNodeWithText("Stay reachable").performScrollTo()
        assertFalse(phones.book.stay)
        rule.onNode(androidx.compose.ui.test.isToggleable()).performClick(); idle()
        assertTrue(phones.book.stay); assertTrue(started())
        val c = Robolectric.buildService(PeerService::class.java).create().startCommand(0, 1)
        val note = shadowOf(c.get()).lastForegroundNotification
        assertEquals("Your phones can reach this one", shadowOf(note).contentTitle); assertEquals("Stop", note.actions.single().title)
        hub.background(); idle(500); assertFalse("still held", "drop b" in net.did)
        c.withIntent(Intent(app, PeerService::class.java).setAction(PeerService.STOP)).startCommand(0, 2)
        assertFalse(phones.book.stay); assertTrue(shadowOf(c.get()).isStoppedBySelf)
        await("rests") { "drop b" in net.did }
    }

    /** startForegroundService must always be followed by a notification, or Android ends the app. */
    @Test fun aServiceThatIsNotNeededShowsItselfAndLeaves() {
        val c = Robolectric.buildService(PeerService::class.java).create().startCommand(0, 1)
        assertEquals("shown first", 31, shadowOf(c.get()).lastForegroundNotificationId); assertTrue(shadowOf(c.get()).isStoppedBySelf); assertNull(PeerService.now)
    }

    @Test fun afterARestartOfThePhone() {
        phones.book.put(one); phones.stay(true); while (started()) {}
        dev.syncpad.app.peer.PeerBoot().onReceive(app, Intent(Intent.ACTION_BOOT_COMPLETED)); assertTrue(started())
        phones.stay(false); while (started()) {}
        dev.syncpad.app.peer.PeerBoot().onReceive(app, Intent(Intent.ACTION_BOOT_COMPLETED)); assertFalse(started())
    }
}
