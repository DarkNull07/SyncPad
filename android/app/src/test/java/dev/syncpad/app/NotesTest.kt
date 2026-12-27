package dev.syncpad.app

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Person
import android.app.RemoteInput
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Looper
import android.os.Process
import android.service.notification.StatusBarNotification
import androidx.test.core.app.ApplicationProvider
import dev.syncpad.app.notes.NoteListener
import dev.syncpad.app.notes.PhoneNotes
import dev.syncpad.app.notes.Told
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
import java.util.concurrent.CopyOnWriteArrayList

/** Notifications of this phone on the laptop: only when both sides want it, and only what is fit to be shown. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class NotesTest {
    private val app = ApplicationProvider.getApplicationContext<App>()
    private val hub get() = app.hub
    private val pc = FakeLaptop()
    private val got = CopyOnWriteArrayList<JSONObject>()
    private lateinit var listener: NoteListener

    private fun idle(ms: Long = 0) = shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(ms))
    private fun drain() { while (true) got += pc.told.poll() ?: break }
    private fun ops() = got.filter { it.optString("t") == "note" }.map { it.optString("op") }
    private fun await(what: String, ms: Long = 8000, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + ms
        while (true) { idle(30); drain(); if (ok()) return; if (System.currentTimeMillis() > end) fail("timed out: $what, got $got"); Thread.sleep(10) }
    }
    private fun note(op: String) = got.last { it.optString("t") == "note" && it.optString("op") == op }
    private fun say(s: String) = pc.control!!.send(s.toByteArray())

    private fun sbn(n: Notification, id: Int = 1, pkg: String = "com.example.chat") = @Suppress("DEPRECATION") StatusBarNotification(pkg, pkg, id, null, 10001, 1, 0, n, Process.myUserHandle(), System.currentTimeMillis())
    private fun plain(title: String, text: String = "text", more: Notification.Builder.() -> Unit = {}) = Notification.Builder(app, "c").setSmallIcon(android.R.drawable.ic_dialog_info).setContentTitle(title).setContentText(text).apply(more).build()
    private fun button(action: String) = PendingIntent.getBroadcast(app, 0, Intent(action).setPackage(app.packageName), PendingIntent.FLAG_MUTABLE)
    private fun chat(vararg lines: Pair<String, String>) = Notification.Builder(app, "c").setSmallIcon(android.R.drawable.ic_dialog_info)
        .setStyle(Notification.MessagingStyle(Person.Builder().setName("Me").build()).also { s -> lines.forEach { (w, t) -> s.addMessage(t, 1L, if (w.isEmpty()) null else Person.Builder().setName(w).build()) } })
        .addAction(Notification.Action.Builder(null, "Reply", button("test.REPLY")).addRemoteInput(RemoteInput.Builder("answer").build()).build())
        .addAction(Notification.Action.Builder(null, "Mute", button("test.MUTE")).build()).setContentTitle(lines.last().first).build()

    private fun allow(on: Boolean = true) = shadowOf(app.getSystemService(NotificationManager::class.java)).setNotificationListenerAccessGranted(android.content.ComponentName(app, NoteListener::class.java), on)

    @Before fun up() { listener = Robolectric.buildService(NoteListener::class.java).create().get() }
    @After fun down() { listener.onListenerDisconnected(); hub.stayLinked = false; hub.background(); hub.link.stop(); pc.close() }
    private fun open() { hub.pair(pc.laptop); hub.foreground(); await("connected") { hub.online } }

    // ---- what is fit to be shown
    @Test fun aConversation() {
        val t = Told.of(app, sbn(chat("Ada" to "Coming?", "" to "Yes", "Ada" to "Great")))!!
        assertEquals("msg", t.kind); assertEquals(listOf("Ada" to "Coming?", "You" to "Yes", "Ada" to "Great"), t.lines)
        assertEquals(listOf("Mute"), t.acts.map { it.title }); assertNotNull(t.reply)
        val j = t.json("k", System.currentTimeMillis(), fresh = true, quiet = false)
        assertEquals(1, j.getInt("re")); assertEquals("Ada", j.getJSONArray("li").getJSONArray(2).getString(0))
    }

    @Test fun aCallHasItsButtons() {
        val n = Notification.Builder(app, "c").setSmallIcon(android.R.drawable.ic_dialog_info).setCategory(Notification.CATEGORY_CALL).setOngoing(true).setContentTitle("Ada")
            .setStyle(Notification.CallStyle.forIncomingCall(Person.Builder().setName("Ada").build(), button("test.NO"), button("test.YES"))).build()
        val t = Told.of(app, sbn(n))!!
        assertEquals("call", t.kind); assertTrue("${t.acts.map { it.title }}", t.acts.size == 2)
    }

    @Test fun whatIsNotShown() {
        assertNotNull(Told.of(app, sbn(plain("Hi"))))
        assertNull("goes on in the background", Told.of(app, sbn(plain("Music") { setOngoing(true) })))
        assertNull("secret", Told.of(app, sbn(plain("Bank") { setVisibility(Notification.VISIBILITY_SECRET) })))
        assertNull("a group's head", Told.of(app, sbn(plain("3 new") { setGroup("g"); setGroupSummary(true) })))
        assertNull("a download", Told.of(app, sbn(plain("Loading") { setCategory(Notification.CATEGORY_PROGRESS) })))
        assertNull("SyncPad's own", Told.of(app, sbn(plain("x"), pkg = app.packageName)))
        assertNull("the system's", Told.of(app, sbn(plain("USB"), pkg = "android")))
    }

    // ---- both sides have to want it
    @Test fun nothingGoesOutBeforeBothWantIt() {
        open(); shadowOf(listener).addActiveNotification(sbn(chat("Ada" to "Coming?"))); listener.onListenerConnected(); idle(500)
        listener.onNotificationPosted(sbn(plain("Hi"), 2), null); idle(600); drain()
        assertEquals("nobody asked", emptyList<String>(), ops())
        say("""{"t":"note","op":"want","on":true}"""); await("answered") { "on" in ops() }
        assertFalse("not allowed here", note("on").getBoolean("on")); assertFalse("add" in ops())
        hub.mayNotes.put(pc.laptop.hostId, true); idle(500); drain()
        assertFalse("Android has not allowed it", note("on").getBoolean("on"))
        allow(); hub.notes.changed(); await("everything there is") { "add" in ops() }
        assertTrue(note("on").getBoolean("on")); assertEquals("a chat", 1, note("add").getInt("re"))
        allow(false); hub.notes.changed(); await("taken away again") { !note("on").getBoolean("on") }
    }

    private fun shown(): String {
        open(); allow(); listener.onListenerConnected(); hub.mayNotes.put(pc.laptop.hostId, true)
        say("""{"t":"note","op":"want","on":true}"""); await("ready") { got.any { it.optString("op") == "on" && it.optBoolean("on") } }
        val s = sbn(chat("Ada" to "Coming?")); shadowOf(listener).addActiveNotification(s); listener.onNotificationPosted(s, null)
        await("shown") { "add" in ops() }
        return note("add").getString("k")
    }

    @Test fun changesAreToldOnceAndItGoesWhenItIsGone() {
        val k = shown(); got.clear()
        repeat(5) { listener.onNotificationPosted(sbn(chat("Ada" to "Coming?")), null) }; idle(600); drain()
        assertEquals("nothing new in it", emptyList<String>(), ops())
        listener.onNotificationPosted(sbn(chat("Ada" to "Coming?", "Ada" to "Hello?")), null); await("news") { "add" in ops() }
        assertEquals("the same one", k, note("add").getString("k")); assertEquals(1, note("add").getInt("new"))
        listener.onNotificationRemoved(sbn(chat("Ada" to "Coming?"))); await("gone") { "gone" in ops() }
    }

    @Test fun anAnswerGoesToItsApp() {
        val heard = CopyOnWriteArrayList<Intent>()
        val r = object : BroadcastReceiver() { override fun onReceive(c: Context?, i: Intent?) { heard += i!! } }
        app.registerReceiver(r, IntentFilter("test.REPLY").apply { addAction("test.MUTE") }, Context.RECEIVER_NOT_EXPORTED)
        val k = shown()
        say("""{"t":"note","op":"reply","k":"$k","s":"On my way"}"""); await("answered") { heard.any { it.action == "test.REPLY" } }
        assertEquals("On my way", RemoteInput.getResultsFromIntent(heard.first { it.action == "test.REPLY" })?.getCharSequence("answer").toString())
        say("""{"t":"note","op":"act","k":"$k","i":0}"""); await("muted") { heard.any { it.action == "test.MUTE" } }
        val n = heard.size
        say("""{"t":"note","op":"reply","k":"0000000000000000","s":"x"}"""); say("""{"t":"note","op":"act","k":"$k","i":7}"""); say("""{"t":"note","op":"reply","k":"$k","s":"  "}"""); Thread.sleep(300); idle(300)
        assertEquals("only what is there", n, heard.size)
        hub.mayNotes.put(pc.laptop.hostId, false); await("told") { !note("on").getBoolean("on") }; got.clear()
        say("""{"t":"note","op":"reply","k":"$k","s":"x"}"""); listener.onNotificationPosted(sbn(plain("late"), 9), null); Thread.sleep(300); idle(600); drain()
        assertEquals("switched off", n, heard.size); assertFalse("add" in ops())
        app.unregisterReceiver(r)
    }

    @Test fun turningItOnIsAskedHere() {
        pc.knowsRest = true; open(); hub.background(); idle(200); say("""{"t":"note","op":"ask"}""")
        val m = shadowOf(app.getSystemService(NotificationManager::class.java)); await("asked") { m.getNotification(51) != null }
        assertEquals(PhoneNotes.OPEN, shadowOf(m.getNotification(51).contentIntent).savedIntent.action)
        hub.foreground(); say("""{"t":"note","op":"ask"}"""); await("the page") { hub.notes.wantsPage }
        assertFalse("nothing is on by itself", pc.laptop.hostId in hub.mayNotes)
    }

    /** SyncPad is closed and the phone sleeps: a message still goes out at once. */
    @Test fun withSyncPadClosedItKeepsThePhoneAwakeToSend() {
        pc.knowsRest = true; hub.stayLinked = true; shown(); hub.background(); idle(200); assertTrue("closed, still there", hub.back.away && hub.online)
        val work = CopyOnWriteArrayList<Long>(); val old = hub.link.onWork; hub.link.onWork = { work += it }; got.clear()
        listener.onNotificationPosted(sbn(chat("Ada" to "Coming?", "Ada" to "Now?")), null); idle(0)
        assertTrue("awake before it waits", work.isNotEmpty()); await("sent") { "add" in ops() }
        hub.link.onWork = old
    }

    @Test fun aForgottenLaptopKeepsNoRight() { hub.pair(pc.laptop); hub.mayNotes.put(pc.laptop.hostId, true); hub.mayPhotos.put(pc.laptop.hostId, true); hub.forget(pc.laptop); assertFalse(pc.laptop.hostId in hub.mayNotes); assertFalse(pc.laptop.hostId in hub.mayPhotos) }
}
