package dev.syncpad.app.mirror

import android.os.SystemClock
import android.app.Activity
import android.app.KeyguardManager
import android.content.Context
import android.content.Intent
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import dev.syncpad.app.Hub
import dev.syncpad.app.control.Controls
import dev.syncpad.app.net.Phase
import dev.syncpad.app.net.Wire
import org.json.JSONObject
import kotlin.concurrent.thread

/**
 * Showing this phone's screen on the laptop: who asked, what the person answered, and everything that
 * has to start and stop with it. Main thread only.
 */
class Mirror(private val ctx: Context, private val hub: Hub) {
    enum class Stage { OFF, ASKING, STARTING, LIVE }

    var stage by mutableStateOf(Stage.OFF); private set
    /** Why it ended last, for the page: "", "denied", "locked", "user", "replaced" or "error". */
    var ended by mutableStateOf(""); private set
    /** The person picked one app instead of the whole screen. */
    var partial by mutableStateOf(false); private set
    val sharing get() = stage == Stage.STARTING || stage == Stage.LIVE
    /** Asking or sharing: the link must stay. Safe from any thread. */
    @Volatile var busy = false; private set

    private val main = Handler(Looper.getMainLooper())
    private var wish = Wish()
    @Volatile private var host: String? = null    // the laptop it is shown to
    private var dialog = false                    // Android's own is on the screen
    private var service: MirrorService? = null
    private var projection: MediaProjection? = null
    private var source: ScreenSource? = null
    private var cast: Cast? = null

    private fun stage(s: Stage) { stage = s; busy = s != Stage.OFF }

    private val line = object : Line {
        override val turn get() = hub.link.session
        override val via get() = hub.link.status.via.substringBefore(',')
        override val connected get() = hub.link.status.phase == Phase.CONNECTED
        // Only ever to the laptop the person agreed to.
        override fun open() = if (hub.link.laptop?.hostId == host) hub.link.openChannel(Wire.MIRROR) else null
    }

    private fun tell(state: String, why: String? = null) =
        hub.link.json(JSONObject().put("t", "mirror").put("state", state).put("rid", wish.rid).apply { if (why != null) put("why", why) })

    // ---- control
    /** The laptop asks to control this phone; the person has not answered yet. */
    var wantsControl by mutableStateOf(false); private set
    private var refusedAt = 0L

    private fun askControl() {
        if (hub.mirrorControl || wantsControl || SystemClock.elapsedRealtime() - refusedAt < 10_000) return
        wantsControl = true
        if (!hub.inFront) Notes.control(ctx, hub.laptopName)
    }

    /** The person's answer, from the question in SyncPad or the one in the notification. */
    fun allowControl(yes: Boolean) {
        if (!wantsControl) return
        wantsControl = false
        Notes.uncontrol(ctx)
        if (yes) hub.mirrorControl = true else refusedAt = SystemClock.elapsedRealtime()
    }

    // ---- asking
    /** From the laptop, on the control channel. */
    fun told(m: JSONObject) {
        when (m.optString("a")) {
            "start" -> {
                val w = Wish(m.optString("rid").take(32), m.optInt("w", 1920).coerceIn(320, 3840), m.optInt("fps", 60).coerceIn(5, 120),
                    m.optBoolean("far", line.via == "Internet"))
                if (sharing && host == hub.current) { wish = w; cast?.again(w) } else ask(w)
            }
            "stop" -> stop("user")
        }
    }

    /** From the button on this phone. */
    fun start() { if (!busy) ask(Wish(far = line.via == "Internet")) }

    private fun ask(w: Wish) {
        wish = w
        host = hub.current
        ended = ""
        stage(Stage.ASKING)
        tell("asking")
        show()
    }

    private val tooLate = Runnable { if (stage == Stage.ASKING && !dialog) refuse() }

    private fun show() {
        main.removeCallbacks(tooLate)
        if (dialog) return
        val shell = hub.shellForUpdate
        if (hub.inFront && shell != null) { dialog = true; Notes.unask(ctx); shell.askScreen() }
        else { Notes.ask(ctx, hub.laptopName); main.postDelayed(tooLate, 60_000) }
    }

    /** SyncPad came to the front: a question may be waiting, and what the laptop may do may have changed in Settings. */
    fun resumed() { if (stage == Stage.ASKING) show(); poke() }

    /** Android's dialog was answered. */
    fun answered(code: Int, data: Intent?) {
        dialog = false
        if (stage != Stage.ASKING) return             // the laptop gave up meanwhile
        if (code != Activity.RESULT_OK || data == null) return refuse()
        stage(Stage.STARTING)
        runCatching { MirrorService.start(ctx, code, data) }.onFailure { stop("error") }
    }

    private fun refuse() {
        Notes.unask(ctx)
        tell("denied", "user")
        ended = "denied"
        stage(Stage.OFF)
        hub.mirrorEnded()
    }

    // ---- sharing
    /** The service is in front, so Android lets the projection start. */
    fun begin(s: MirrorService, code: Int, data: Intent) {
        check(stage == Stage.STARTING && projection == null) { "not asked" }
        service = s
        val p = (ctx.getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager).getMediaProjection(code, data) ?: error("no projection")
        projection = p
        val from = ScreenSource(ctx, p) { main.post { if (projection === p) stop("error") } }
        source = from
        p.registerCallback(object : MediaProjection.Callback() {
            override fun onStop() { if (projection === p) stop(if (locked()) "locked" else "user") }
            override fun onCapturedContentResize(width: Int, height: Int) {
                from.content(width, height)
                main.postDelayed({ if (projection === p) { partial = from.partial; poke() } }, 300)
            }
        }, main)
        // Places in a single app's picture are not places on the screen, so nothing may be touched then.
        val hands = Hands({ hub.mirrorControl }, { if (from.partial) null else Controls.best() })
        cast = Cast(line, from, hands, wish,
            onLive = { on -> main.post { if (projection === p) stage(if (on) Stage.LIVE else Stage.STARTING) } },
            onEnd = { why -> main.post { if (projection === p) stop(why) } },
            onAsk = { main.post { if (projection === p) askControl() } }).also { it.start() }
        awake.run()
    }

    private fun locked(): Boolean = runCatching {
        (ctx.getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager).isKeyguardLocked || !power.isInteractive
    }.getOrDefault(false)

    private val power by lazy { ctx.getSystemService(Context.POWER_SERVICE) as PowerManager }
    /** The screen must stay on to be shown. Always with an end, so nothing is left behind if this dies. */
    @Suppress("DEPRECATION")
    private val wake by lazy { power.newWakeLock(PowerManager.SCREEN_DIM_WAKE_LOCK or PowerManager.ON_AFTER_RELEASE, "SyncPad:screen").apply { setReferenceCounted(false) } }
    private val awake = object : Runnable {
        override fun run() {
            main.removeCallbacks(this)
            if (!sharing) return
            runCatching { wake.acquire(60_000) }
            main.postDelayed(this, 20_000)
        }
    }

    /** The control switch or a way to control changed. */
    fun poke() { cast?.poke() }

    /** Ends asking or sharing, whoever wants that: "user", "locked", "replaced" or "error". */
    fun stop(why: String) {
        if (!busy) return
        val c = cast; val p = projection; val from = source; val s = service
        cast = null; projection = null; source = null; service = null
        partial = false
        ended = if (stage == Stage.ASKING) "" else why
        stage(Stage.OFF)
        main.removeCallbacks(tooLate); main.removeCallbacks(awake)
        Notes.unask(ctx)
        wantsControl = false; Notes.uncontrol(ctx)
        tell(if (why == "error") "error" else "stopped", why)
        runCatching { if (wake.isHeld) wake.release() }
        if (why == "error") hub.notice = "Screen sharing stopped"
        thread(name = "syncpad-mirror-end") {
            // The goodbye first, then the picture.
            runCatching { c?.close(why) }
            runCatching { from?.close() }
            runCatching { p?.stop() }
            main.post { s?.finish(); hub.mirrorEnded() }
        }
    }

    /** Android ended the service. */
    fun gone(s: MirrorService) { if (service === s) stop("user") }
}
