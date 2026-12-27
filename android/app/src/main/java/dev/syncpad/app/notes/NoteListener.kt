package dev.syncpad.app.notes

import android.app.NotificationManager
import android.content.ComponentName
import android.content.Context
import android.content.pm.PackageManager
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import dev.syncpad.app.App

/**
 * Android tells this what notifications there are, after the person allowed it in Android's own settings. It is part of the
 * app only while the switch for a laptop is on; until then Android does not even list it. It keeps nothing: see PhoneNotes.
 */
class NoteListener : NotificationListenerService() {
    private val notes get() = (application as App).hub.notes

    override fun onListenerConnected() { live = this; notes.changed() }
    override fun onListenerDisconnected() { if (live === this) live = null; notes.changed() }
    override fun onDestroy() { if (live === this) live = null; super.onDestroy() }
    override fun onNotificationPosted(n: StatusBarNotification?, r: RankingMap?) { n?.let { notes.posted(it, loud(it, r)) } }
    override fun onNotificationRemoved(n: StatusBarNotification?) { n?.let { notes.removed(it.key) } }

    private fun loud(n: StatusBarNotification, r: RankingMap?): Boolean {
        val k = Ranking()
        return r?.getRanking(n.key, k) == true && k.importance >= NotificationManager.IMPORTANCE_DEFAULT
    }

    companion object {
        @Volatile var live: NoteListener? = null; private set

        /** Asked of Android each time: AndroidX's helper can go on saying yes after it was taken away. */
        fun granted(ctx: Context) = runCatching { ctx.getSystemService(NotificationManager::class.java).isNotificationListenerAccessGranted(ComponentName(ctx, NoteListener::class.java)) }.getOrDefault(false)

        fun enable(ctx: Context, on: Boolean) = runCatching {
            ctx.packageManager.setComponentEnabledSetting(ComponentName(ctx, NoteListener::class.java),
                if (on) PackageManager.COMPONENT_ENABLED_STATE_ENABLED else PackageManager.COMPONENT_ENABLED_STATE_DEFAULT, PackageManager.DONT_KILL_APP)
        }
    }
}
