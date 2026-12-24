package dev.syncpad.app

import android.annotation.SuppressLint
import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import dev.syncpad.app.net.Knocks
import dev.syncpad.app.net.Phase
import dev.syncpad.app.net.Status
import dev.syncpad.app.peer.PeerBoot

/**
 * The laptop stays connected while SyncPad is closed. PeerService keeps the process; this decides when there is
 * something to do. On the same network the line costs next to nothing: nothing is sent, and what the laptop sends wakes
 * the phone. Over the internet the line has to be kept open with traffic, so with the screen off it is let go after a
 * while, and a look every [LOOK] brings what waits meanwhile.
 *
 * A laptop that is away is not searched for all the time. It calls when it is back (Knocks), and the phone looks when the
 * screen goes on, the network changes or the alarm rings. Main thread.
 */
class Background(private val ctx: Context, private val hub: Hub) {
    private val main = Handler(Looper.getMainLooper())
    private val power = ctx.getSystemService(PowerManager::class.java)
    private val alarms = ctx.getSystemService(AlarmManager::class.java)
    private val cpu by lazy { power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "SyncPad:laptop").apply { setReferenceCounted(false) } }
    /** Stopped in the notification, until SyncPad is opened again. */
    private var stopped = false
    /** SyncPad is closed and this is at work. */
    var away = false; private set
    private var knocks: Knocks? = null
    private var looked = 0L
    private var knocked = 0L
    internal var knockPort = dev.syncpad.app.net.Wire.DISCOVERY_PORT

    /** The laptop is kept: the switch is on, there is one, and it knows how. */
    val on get() = hub.stayLinked && !stopped && hub.link.rests && hub.laptops.any { it.hostId == hub.current }

    init { hub.link.onWork = { ms -> runCatching { cpu.acquire(ms) } } }

    /** The switch, the laptops or what the laptop can do may have changed. */
    fun settle() {
        PeerBoot.enable(ctx, hub.stayLinked && hub.current != null || hub.phones.staying)
        if (away && !on) end()
        hub.phones.settle()
    }

    fun stop() { stopped = true; settle(); hub.rested() }

    /** SyncPad was left, or Android started it again without anybody opening it. */
    fun left() {
        if (away || !on) return
        away = true
        hub.link.rest(true)
        ContextCompat.registerReceiver(ctx, events, IntentFilter().apply { addAction(Intent.ACTION_SCREEN_ON); addAction(Intent.ACTION_SCREEN_OFF); addAction(ALARM) }, ContextCompat.RECEIVER_NOT_EXPORTED)
        knocks = runCatching { Knocks(knockPort) { b -> main.post { if (b.hostId == hub.current) knock() } } }.getOrNull()
        told(hub.status)
        main.postDelayed(nap, NAP)
    }

    fun came() {
        stopped = false
        end()
        hub.link.rest(false)
    }

    private fun end() {
        if (!away) return
        away = false
        runCatching { ctx.unregisterReceiver(events) }
        knocks?.close(); knocks = null
        alarms.cancel(alarm())
        listOf(nap, letGo).forEach(main::removeCallbacks)
    }

    private val events = object : BroadcastReceiver() {
        override fun onReceive(c: Context?, i: Intent?) {
            if (!away) return
            when (i?.action) {
                Intent.ACTION_SCREEN_ON -> {
                    main.removeCallbacks(letGo)
                    // Connected: make sure. Not: a look, but not each time when it was in vain a moment ago.
                    if (hub.online || SystemClock.elapsedRealtime() - looked > 60_000) look()
                }
                Intent.ACTION_SCREEN_OFF -> spare()
                ALARM -> { look(); ring() }
            }
        }
    }

    private fun look() { looked = SystemClock.elapsedRealtime(); hub.link.check() }

    /** The laptop calls: it is there and does not see this phone. Anybody can send that, so not too often. */
    private fun knock() {
        val now = SystemClock.elapsedRealtime()
        if (!away || knocked != 0L && now - knocked < 3000) return
        knocked = now
        look()
    }

    /** The connection came, went or changed its way. */
    fun told(s: Status) {
        if (!away) return
        if (s.phase == Phase.CONNECTED) alarms.cancel(alarm()) else ring()
        spare()
        main.removeCallbacks(nap); main.postDelayed(nap, NAP)
    }

    private val far get() = hub.online && hub.status.via.startsWith("Internet")

    /** Over the internet with the screen off: only for a while. */
    private fun spare() { main.removeCallbacks(letGo); if (away && far && !power.isInteractive) main.postDelayed(letGo, FAR) }
    private val letGo: Runnable = Runnable { if (away && far && !power.isInteractive) { if (hub.moving) spare() else hub.link.park() } }

    private fun alarm() = PendingIntent.getBroadcast(ctx, 0, Intent(ALARM).setPackage(ctx.packageName), PendingIntent.FLAG_IMMUTABLE)
    /** Android decides when exactly, and joins it with others. */
    private fun ring() { alarms.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, SystemClock.elapsedRealtime() + LOOK, alarm()) }

    /** The way through the internet keeps a line open even when nobody uses it, so it closes when it is not needed. */
    private val nap: Runnable = Runnable { if (away && !far && !hub.moving) { if (hub.online || hub.link.idle) hub.napNode() else again() } }
    private fun again() { main.postDelayed(nap, NAP) }

    // ---- what arrived meanwhile
    @SuppressLint("MissingPermission")
    private fun say(id: Int, title: String, text: String, tap: Intent, gone: Long = 0) {
        ctx.getSystemService(NotificationManager::class.java)
            .createNotificationChannel(NotificationChannel("arrived", "Files and text from your laptop", NotificationManager.IMPORTANCE_DEFAULT).apply { setShowBadge(false) })
        val open = PendingIntent.getActivity(ctx, id, tap.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = NotificationCompat.Builder(ctx, "arrived").setSmallIcon(R.drawable.ic_note).setContentTitle(title).setContentText(text)
            .setContentIntent(open).setAutoCancel(true).apply { if (gone > 0) setTimeoutAfter(gone) }.build()
        runCatching { NotificationManagerCompat.from(ctx).notify(id, n) }
    }

    private fun home() = Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
    private var files = 0
    private var filesAt = 0L

    /** A file was saved. Several in a row share one notification. */
    fun saved(name: String, uri: Uri?) {
        if (hub.inFront) return
        val now = SystemClock.elapsedRealtime()
        files = if (now - filesAt < 60_000) files + 1 else 1
        filesAt = now
        if (files == 1 && uri != null) say(41, name, "From ${hub.laptopName}, saved in Downloads/SyncPad",
            Intent(Intent.ACTION_VIEW).setDataAndType(uri, ctx.contentResolver.getType(uri) ?: "*/*").addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
        else say(41, if (files == 1) name else "$files files from ${hub.laptopName}", "Saved in Downloads/SyncPad", home())
    }

    /** Text somebody sent on purpose. What is only kept in step arrives without a word. */
    fun copied() { if (!hub.inFront) say(42, "Copied from ${hub.laptopName}", "Paste it in any app", home(), 15_000) }

    companion object {
        private const val ALARM = "dev.syncpad.app.LOOK"
        const val LOOK = 15 * 60_000L
        const val FAR = 2 * 60_000L
        const val NAP = 75_000L            // a phone's own connections rest after a minute
    }
}
