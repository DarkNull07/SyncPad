package dev.syncpad.app.peer

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import dev.syncpad.app.App
import dev.syncpad.app.MainActivity
import dev.syncpad.app.R

/**
 * Keeps SyncPad alive for the laptop (Background.kt) and for the phones paired directly: while the person wants to be reachable, and while something is on
 * its way and SyncPad was left. It holds nothing itself; the connections and transfers are where they always are.
 * Idle it does nothing at all. Only while something moves it looks once a second, for the notification.
 */
class PeerService : Service() {
    private val hub get() = (application as App).hub
    private val phones get() = hub.phones
    private val stays get() = phones.staying || hub.back.on
    private val codes get() = (application as App).hub.codes
    private val main = Handler(Looper.getMainLooper())
    private val tick = Runnable { look() }
    private val awake by lazy { getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "SyncPad:transfer").apply { setReferenceCounted(false) } }
    private var said: Any? = null
    private var mark = 0L                       // how far everything was when it last moved
    private var movedAt = 0L
    private var until = 0L                      // looks at least until then: something was announced

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) { STOP -> { if (phones.staying) phones.stay(false); hub.back.stop() }; STOP_MOVING -> { phones.stopMoving(); hub.transfers.filter { it.running }.forEach(hub::cancel) } }
        // Whoever starts it this way must show it, even when it turned out not to be needed any more.
        val shown = runCatching { ServiceCompat.startForeground(this, NOTE, note(), ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE) }.isSuccess
        if (!shown) { stopSelf(); return START_NOT_STICKY }        // Android does not allow it now. Opening SyncPad starts it again
        now = this
        movedAt = SystemClock.elapsedRealtime()
        if (!hub.inFront) { phones.network(phones.wifi); hub.restarted() }        // after a restart nobody has said hello yet
        look()
        return if (stays) START_STICKY else START_NOT_STICKY
    }

    /** Something changed. [coming]: the other phone has just opened a line, so something may start to move. */
    fun look(coming: Boolean = false) {
        main.removeCallbacks(tick)
        val t = SystemClock.elapsedRealtime()
        if (coming) until = t + 5000
        val mine = hub.transfers.toList()
        val busy = phones.share.busy || codes.moving || mine.any { it.running }
        val far = mine.sumOf { it.done } + mine.count { !it.running } + phones.share.rows.sumOf { it.moved } + phones.share.rows.count { it.item.over } + codes.moved
        if (far != mark || coming) { mark = far; movedAt = t }
        val stuck = t - movedAt > STUCK                            // the other phone went away: it goes on another time
        if (!phones.needed || stuck && !stays && !codes.live) return finish()
        val moving = busy && !stuck
        if (moving) awake.acquire(10_000) else if (awake.isHeld) awake.release()
        val n = words()
        if (n != said) runCatching { getSystemService(NotificationManager::class.java).notify(NOTE, note()) }
        if (moving || t < until || codes.live) main.postDelayed(tick, if (moving || t < until) 1000 else 15_000)
    }

    private fun finish() {
        now = null
        if (awake.isHeld) awake.release()
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        if (now === this) now = null
        main.removeCallbacks(tick)
        if (awake.isHeld) awake.release()
        super.onDestroy()
    }

    private data class Words(val title: String, val text: String, val part: Int)      // -1: nothing moves, -2: moves, unknown how far

    private fun words(): Words {
        val rows = phones.moving
        val code = codes.views.firstOrNull { it.moving } ?: codes.views.firstOrNull { it.live }
        if (rows.isEmpty() && code != null) return Words(when { !code.moving -> "Your code still works"; code.out -> "Sending to ${code.who}"; else -> "Receiving from ${code.who}" }, code.name.ifEmpty { "Tap to open SyncPad" },
            if (!code.moving) WAITS else if (code.size > 0) (code.done * 100 / code.size).toInt().coerceIn(0, 100) else -2)
        val file = hub.transfers.firstOrNull { it.running }
        if (rows.isEmpty() && file != null) return Words(if (file.up) "Sending to ${hub.laptopName}" else "Receiving from ${hub.laptopName}", file.name,
            if (file.size > 0) (file.done * 100 / file.size).toInt().coerceIn(0, 100) else -2)
        if (rows.isEmpty() && hub.back.on) return Words(if (hub.online) "Connected to ${hub.laptopName}" else "Waiting for ${hub.laptopName}", "Files and copied text arrive while SyncPad is closed", -1)
        if (rows.isEmpty()) return if (phones.staying) Words("Your phones can reach this one", "Tap to open SyncPad", -1) else Words("Finishing a transfer", "Tap to open SyncPad", -2)
        val who = rows.map { it.item.who }.distinct().singleOrNull() ?: "your phones"
        val what = when { rows.all { it.item.out } -> "Sending to $who"; rows.none { it.item.out } -> "Receiving from $who"; else -> "Sending and receiving" }
        val size = rows.sumOf { it.item.size.coerceAtLeast(0) }
        val part = if (size <= 0 || rows.any { it.item.size < 0 }) -2 else (rows.sumOf { it.moved } * 100 / size).toInt().coerceIn(0, 100)
        val name = rows.first().item.let { if (it.clip) "Copied text" else it.name }
        return Words(what, if (rows.size == 1) name else "${rows.size} files", part)
    }

    private fun note(): Notification {
        val w = words().also { said = it }
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel("reach", "Your devices, while SyncPad is closed", NotificationManager.IMPORTANCE_LOW).apply { setShowBadge(false) })
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        // Two different buttons, so a late tap on one never does the other's work.
        val stop = PendingIntent.getService(this, if (w.part == -1) 1 else 2,
            Intent(this, PeerService::class.java).setAction(if (w.part == -1) STOP else STOP_MOVING), PendingIntent.FLAG_IMMUTABLE)
        return NotificationCompat.Builder(this, "reach").setSmallIcon(R.drawable.ic_note).setContentTitle(w.title).setContentText(w.text)
            .setContentIntent(open).addAction(0, "Stop", stop).setOngoing(true).setSilent(true).setOnlyAlertOnce(true).setShowWhen(false)
            .setCategory(if (w.part == -1) NotificationCompat.CATEGORY_SERVICE else NotificationCompat.CATEGORY_PROGRESS)
            // A short transfer is over before Android shows this at all.
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_DEFERRED)
            .apply { if (w.part != -1 && w.part != WAITS) setProgress(100, w.part.coerceAtLeast(0), w.part < 0) }.build()
    }

    companion object {
        private const val NOTE = 31
        private const val WAITS = -3
        private const val STUCK = 120_000L
        const val STOP = "dev.syncpad.app.STOP_STAYING"
        const val STOP_MOVING = "dev.syncpad.app.STOP_MOVING"
        /** The one that runs. */
        var now: PeerService? = null; private set

        /**
         * From Android 12 on this is refused unless SyncPad is in front, was a moment ago, or the phone has just started. Then
         * nothing is lost: the transfer goes on the next time SyncPad is open.
         */
        fun start(ctx: Context) { runCatching { ContextCompat.startForegroundService(ctx, Intent(ctx, PeerService::class.java)) } }
    }
}

/** After a restart of the phone or an update of SyncPad. Switched off unless the person wants to be reachable, so it costs others nothing. */
class PeerBoot : BroadcastReceiver() {
    override fun onReceive(ctx: Context, i: Intent) {
        if (i.action == Intent.ACTION_BOOT_COMPLETED || i.action == Intent.ACTION_MY_PACKAGE_REPLACED) (ctx.applicationContext as App).hub.phones.settle()
    }

    companion object {
        fun enable(ctx: Context, on: Boolean) = runCatching {
            ctx.packageManager.setComponentEnabledSetting(ComponentName(ctx, PeerBoot::class.java),
                if (on) PackageManager.COMPONENT_ENABLED_STATE_ENABLED else PackageManager.COMPONENT_ENABLED_STATE_DEFAULT, PackageManager.DONT_KILL_APP)
        }
    }
}
