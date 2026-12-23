package dev.syncpad.app.mirror

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import dev.syncpad.app.MainActivity
import dev.syncpad.app.R

/** The two notifications: while the screen is shared, and when the laptop asks while SyncPad is not in front. */
object Notes {
    const val LIVE = 1
    const val ASK = 2
    const val CONTROL = 3
    const val SOUND = 4

    private fun channel(ctx: Context, id: String, name: String, importance: Int) =
        ctx.getSystemService(NotificationManager::class.java).createNotificationChannel(NotificationChannel(id, name, importance).apply { setShowBadge(false) })

    private fun open(ctx: Context) = PendingIntent.getActivity(ctx, 0,
        Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)

    fun live(ctx: Context): Notification {
        channel(ctx, "sharing", "Screen sharing", NotificationManager.IMPORTANCE_LOW)
        val stop = PendingIntent.getService(ctx, 1, Intent(ctx, MirrorService::class.java).setAction(MirrorService.STOP), PendingIntent.FLAG_IMMUTABLE)
        return NotificationCompat.Builder(ctx, "sharing").setSmallIcon(R.drawable.ic_note)
            .setContentTitle("Your laptop can see this screen").setContentText("Tap to open SyncPad")
            .setContentIntent(open(ctx)).addAction(0, "Stop", stop).setOngoing(true).setSilent(true)
            .setCategory(NotificationCompat.CATEGORY_SERVICE).setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE).build()
    }

    /** Not shown if the person does not allow notifications; opening SyncPad then asks. */
    @SuppressLint("MissingPermission")
    fun ask(ctx: Context, laptop: String) {
        channel(ctx, "asking", "Laptop asks to see the screen", NotificationManager.IMPORTANCE_HIGH)
        val n = NotificationCompat.Builder(ctx, "asking").setSmallIcon(R.drawable.ic_note)
            .setContentTitle("$laptop wants to show this screen").setContentText("Tap to choose")
            .setContentIntent(open(ctx)).setAutoCancel(true).setPriority(NotificationCompat.PRIORITY_HIGH).build()
        runCatching { NotificationManagerCompat.from(ctx).notify(ASK, n) }
    }

    /** The laptop would like to touch and type here. */
    @SuppressLint("MissingPermission")
    fun control(ctx: Context, laptop: String) {
        channel(ctx, "asking", "Laptop asks to see the screen", NotificationManager.IMPORTANCE_HIGH)
        fun answer(code: Int, action: String) = PendingIntent.getService(ctx, code, Intent(ctx, MirrorService::class.java).setAction(action), PendingIntent.FLAG_IMMUTABLE)
        val b = NotificationCompat.Builder(ctx, "asking").setSmallIcon(R.drawable.ic_note)
            .setContentTitle("Let $laptop control this phone?").setContentText("It can tap, type and open anything while the screen is shared.")
            .setStyle(NotificationCompat.BigTextStyle().bigText("It can tap, type and open anything while the screen is shared."))
            .setContentIntent(open(ctx)).setAutoCancel(true).setPriority(NotificationCompat.PRIORITY_HIGH)
        // Before Android 12 a button here works on the lock screen for anyone. There, tapping the notification opens SyncPad, which asks.
        if (Build.VERSION.SDK_INT >= 31) b.addAction(NotificationCompat.Action.Builder(0, "Allow", answer(2, MirrorService.ALLOW)).setAuthenticationRequired(true).build())
        b.addAction(0, "Not now", answer(3, MirrorService.REFUSE))
        runCatching { NotificationManagerCompat.from(ctx).notify(CONTROL, b.build()) }
    }

    /** The laptop would like to hear this phone. Opening SyncPad asks. */
    @SuppressLint("MissingPermission")
    fun sound(ctx: Context, laptop: String) {
        channel(ctx, "asking", "Laptop asks to see the screen", NotificationManager.IMPORTANCE_HIGH)
        val n = NotificationCompat.Builder(ctx, "asking").setSmallIcon(R.drawable.ic_note)
            .setContentTitle("Play this phone's sound on $laptop?").setContentText("Tap to choose")
            .setContentIntent(open(ctx)).setAutoCancel(true).setPriority(NotificationCompat.PRIORITY_HIGH).build()
        runCatching { NotificationManagerCompat.from(ctx).notify(SOUND, n) }
    }

    fun unsound(ctx: Context) { runCatching { NotificationManagerCompat.from(ctx).cancel(SOUND) } }

    fun uncontrol(ctx: Context) { runCatching { NotificationManagerCompat.from(ctx).cancel(CONTROL) } }

    fun unask(ctx: Context) { runCatching { NotificationManagerCompat.from(ctx).cancel(ASK) } }
}
