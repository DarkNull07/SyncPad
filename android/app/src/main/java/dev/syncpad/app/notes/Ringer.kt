package dev.syncpad.app.notes

import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import dev.syncpad.app.MainActivity
import dev.syncpad.app.R

/** Finds a phone that lies somewhere: rings like an alarm, also when it is silent, and stops by itself. Main thread. */
class Ringer(private val ctx: Context, private val say: (Boolean) -> Unit) {
    private val main = Handler(Looper.getMainLooper())
    private val audio = ctx.getSystemService(AudioManager::class.java)
    private var player: MediaPlayer? = null
    private var loudness = -1
    private val enough = Runnable { stop() }
    private val cpu by lazy { ctx.getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "SyncPad:ring").apply { setReferenceCounted(false) } }
    val on get() = player != null

    private val tapped = object : BroadcastReceiver() { override fun onReceive(c: Context?, i: Intent?) = stop() }

    @SuppressLint("MissingPermission")
    fun start(laptop: String) {
        if (on) return
        val sound = RingtoneManager.getActualDefaultRingtoneUri(ctx, RingtoneManager.TYPE_ALARM) ?: RingtoneManager.getActualDefaultRingtoneUri(ctx, RingtoneManager.TYPE_RINGTONE)
        val p = MediaPlayer()
        val ok = sound != null && runCatching {
            p.setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build())
            p.setDataSource(ctx, sound); p.isLooping = true; p.prepare()
            loudness = audio.getStreamVolume(AudioManager.STREAM_ALARM)
            runCatching { audio.setStreamVolume(AudioManager.STREAM_ALARM, audio.getStreamMaxVolume(AudioManager.STREAM_ALARM), 0) }
            p.start()
        }.isSuccess
        if (!ok) { p.release(); if (loudness >= 0) runCatching { audio.setStreamVolume(AudioManager.STREAM_ALARM, loudness, 0) }; loudness = -1; say(false); return }
        player = p
        runCatching { cpu.acquire(LONG + 5000) }
        ContextCompat.registerReceiver(ctx, tapped, IntentFilter(STOP), ContextCompat.RECEIVER_NOT_EXPORTED)
        ctx.getSystemService(NotificationManager::class.java).createNotificationChannel(NotificationChannel("ring", "Finding this phone", NotificationManager.IMPORTANCE_HIGH).apply { setSound(null, null); setShowBadge(false) })
        val stop = PendingIntent.getBroadcast(ctx, 52, Intent(STOP).setPackage(ctx.packageName), PendingIntent.FLAG_IMMUTABLE)
        val open = PendingIntent.getActivity(ctx, 52, Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        val n = NotificationCompat.Builder(ctx, "ring").setSmallIcon(R.drawable.ic_note).setContentTitle("$laptop is looking for this phone").setContentText("Tap to stop the sound")
            .setContentIntent(open).setDeleteIntent(stop).addAction(0, "Stop", stop).setAutoCancel(true).setVisibility(NotificationCompat.VISIBILITY_PUBLIC).setPriority(NotificationCompat.PRIORITY_HIGH).build()
        runCatching { NotificationManagerCompat.from(ctx).notify(52, n) }
        main.postDelayed(enough, LONG)
        say(true)
    }

    fun stop() {
        val p = player ?: return
        player = null
        main.removeCallbacks(enough)
        runCatching { p.stop() }; p.release()
        if (loudness >= 0) runCatching { audio.setStreamVolume(AudioManager.STREAM_ALARM, loudness, 0) }
        runCatching { ctx.unregisterReceiver(tapped) }
        runCatching { NotificationManagerCompat.from(ctx).cancel(52) }
        runCatching { if (cpu.isHeld) cpu.release() }
        say(false)
    }

    companion object { private const val STOP = "dev.syncpad.app.RING_STOP"; const val LONG = 45_000L }
}
