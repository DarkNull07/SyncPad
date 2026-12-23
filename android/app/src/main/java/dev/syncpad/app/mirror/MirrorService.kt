package dev.syncpad.app.mirror

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import androidx.core.content.IntentCompat
import dev.syncpad.app.App

/**
 * Keeps the app going while the screen is shared, and shows that it is. Started only with the answer
 * of Android's own dialog. All the work is in [Mirror].
 */
class MirrorService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val mirror = (application as App).hub.mirror
        if (intent?.action == STOP) {
            mirror.stop("user")
            stopSelf()
            return START_NOT_STICKY
        }
        if (intent?.action == ALLOW || intent?.action == REFUSE) {
            mirror.allowControl(intent.action == ALLOW)
            if (!mirror.sharing) stopSelf()
            return START_NOT_STICKY
        }
        try {
            // Android 14 wants this order: the service in front with its type first, then the projection.
            front(mirror.maySound())
            val data = intent?.let { IntentCompat.getParcelableExtra(it, DATA, Intent::class.java) } ?: error("no answer")
            mirror.begin(this, intent.getIntExtra(CODE, 0), data)
        } catch (e: Exception) {
            if (mirror.sharing) mirror.stop("error")
            finish()
        }
        return START_NOT_STICKY
    }

    /**
     * In front as a projection. Android 11 hands out other apps' sound only to a service that is also of the microphone
     * type, though no microphone is involved; no other version wants that (see SoundCapture).
     */
    fun front(sound: Boolean) {
        val type = ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION
        if (shown == 0) ServiceCompat.startForeground(this, Notes.LIVE, Notes.live(this), type)
        shown = maxOf(shown, 1)
        if (Build.VERSION.SDK_INT != 30 || !sound || shown == 2) return
        runCatching { startForeground(Notes.LIVE, Notes.live(this), type or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE); shown = 2 }
    }
    private var shown = 0

    fun finish() {
        shown = 0
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        (application as App).hub.mirror.gone(this)
        super.onDestroy()
    }

    companion object {
        const val STOP = "dev.syncpad.app.STOP_SHARING"
        const val ALLOW = "dev.syncpad.app.ALLOW_CONTROL"
        const val REFUSE = "dev.syncpad.app.REFUSE_CONTROL"
        private const val CODE = "code"
        private const val DATA = "data"

        fun start(ctx: Context, code: Int, data: Intent) =
            ContextCompat.startForegroundService(ctx, Intent(ctx, MirrorService::class.java).putExtra(CODE, code).putExtra(DATA, data))
    }
}
