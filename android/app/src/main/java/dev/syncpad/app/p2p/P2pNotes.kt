package dev.syncpad.app.p2p

import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import dev.syncpad.app.MainActivity
import dev.syncpad.app.R

/** Another phone would like to send something, and SyncPad is not in front. Tapping it opens SyncPad, which asks. */
object P2pNotes {
    private const val ASK = 21

    @SuppressLint("MissingPermission")
    fun ask(ctx: Context, title: String) {
        ctx.getSystemService(NotificationManager::class.java)
            .createNotificationChannel(NotificationChannel("phones", "Another phone wants to send", NotificationManager.IMPORTANCE_HIGH).apply { setShowBadge(false) })
        val open = PendingIntent.getActivity(ctx, 0, Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        val n = NotificationCompat.Builder(ctx, "phones").setSmallIcon(R.drawable.ic_note).setContentTitle(title).setContentText("Tap to choose")
            .setContentIntent(open).setAutoCancel(true).setPriority(NotificationCompat.PRIORITY_HIGH).build()
        runCatching { NotificationManagerCompat.from(ctx).notify(ASK, n) }
    }

    fun unask(ctx: Context) { runCatching { NotificationManagerCompat.from(ctx).cancel(ASK) } }
}
