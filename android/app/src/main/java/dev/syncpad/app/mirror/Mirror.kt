package dev.syncpad.app.mirror

import android.os.SystemClock
import android.app.Activity
import android.app.AppOpsManager
import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.Process
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import dev.syncpad.app.Hub
import dev.syncpad.app.control.Controls
import dev.syncpad.app.control.ShellControl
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

    // ---- without asking
    /** Android lets SyncPad show the screen without its question, and go on while the phone is locked. */
    var free by mutableStateOf(false); private set
    /** What came of having the cable's helper change that to what the switch says. */
    enum class Free { DONE, NO_HELPER, TRYING, FAILED }
    var freeing by mutableStateOf(Free.DONE); private set
    /** What Android said when it failed; may be empty. */
    var freeWhy by mutableStateOf(""); private set
    /** Android would not ask, but the person here wants to be asked: SyncPad does. */
    var wantsStart by mutableStateOf(false); private set

    @Suppress("DEPRECATION")
    private fun allowedToShow() = runCatching {
        (ctx.getSystemService(Context.APP_OPS_SERVICE) as AppOpsManager)
            .checkOpNoThrow("android:project_media", Process.myUid(), ctx.packageName) == AppOpsManager.MODE_ALLOWED
    }.getOrDefault(false)

    /** Makes what Android allows match the switch, as soon as the cable's helper can do that. */
    fun settle() {
        free = allowedToShow()
        val cable = Controls.all.filterIsInstance<ShellControl>().firstOrNull()
        freeing = when {
            free == hub.mirrorFree -> Free.DONE
            cable?.free(hub.mirrorFree) != true -> Free.NO_HELPER
            cable.freeing -> Free.TRYING
            else -> Free.FAILED
        }
        freeWhy = if (freeing == Free.FAILED) cable?.freeWhy.orEmpty() else ""
    }

    /** The person's answer to SyncPad's own question. */
    fun allowStart(yes: Boolean) {
        if (!wantsStart) return
        wantsStart = false
        val shell = hub.shellForUpdate
        if (yes && shell != null) { dialog = true; shell.askScreen() } else refuse()
    }

    // ---- control
    /** The laptop asks to control this phone; the person has not answered yet. */
    var wantsControl by mutableStateOf(false); private set
    private var refusedAt = 0L

    private fun askControl() {
        if (hub.mirrorControl || SystemClock.elapsedRealtime() - refusedAt < 10_000) return
        wantsControl = true
        if (!hub.inFront) Notes.control(ctx, hub.laptopName)       // again too: the first may have been swiped away
    }

    /** The person's answer, from the question in SyncPad or the one in the notification. */
    fun allowControl(yes: Boolean) {
        if (!wantsControl) return
        wantsControl = false
        Notes.uncontrol(ctx)
        if (yes) hub.mirrorControl = true else refusedAt = SystemClock.elapsedRealtime()
    }

    // ---- sound
    /** Android 10 and later let apps hear what others play. */
    val soundPossible = Build.VERSION.SDK_INT >= 29
    /** The laptop asks for the sound, or the switch here was turned on: SyncPad says what it is about before Android asks. */
    var wantsSound by mutableStateOf(false); private set
    /** Android's own permission, which it calls the microphone. */
    var soundGranted by mutableStateOf(false); private set
    private var desk: SoundDesk? = null

    /** Whether the laptop in use may hear this phone, by the person's switch and by Android. */
    fun maySound() = soundPossible && soundGranted && (if (sharing) host else hub.current) in hub.maySound

    /** The switch or Android's permission may have changed. */
    fun settleSound() {
        soundGranted = ctx.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == android.content.pm.PackageManager.PERMISSION_GRANTED
        val may = maySound()
        if (may) service?.front(true)
        desk?.allow(may)
    }

    private fun askSound() {
        settleSound()
        if (maySound()) return
        wantsSound = true
        if (!hub.inFront) Notes.sound(ctx, hub.laptopName)
    }

    /** The switch on this phone. */
    fun switchSound(on: Boolean) {
        if (!on) { desk?.refuse(); hub.mirrorSound = false } else if (soundGranted) hub.mirrorSound = true else wantsSound = true
    }

    /** The person's answer to SyncPad's own question. */
    fun allowSound(yes: Boolean) {
        if (!wantsSound) return
        wantsSound = false
        Notes.unsound(ctx)
        if (!yes) { desk?.refuse(); return }
        (if (sharing) host else hub.current)?.let { hub.maySound.put(it, true) }
        if (!soundGranted) hub.shellForUpdate?.askSound() ?: desk?.refuse()
    }

    /** Android's question was answered. */
    fun soundAnswered() { settleSound(); if (!soundGranted) desk?.refuse() }

    // ---- asking
    /** From the laptop, on the control channel. */
    fun told(m: JSONObject) {
        when (m.optString("a")) {
            "start" -> {
                val w = Wish(m.optString("rid").take(32), m.optInt("w", 1920).coerceIn(320, 3840), m.optInt("fps", 60).coerceIn(5, 120),
                    m.optBoolean("far", line.via == "Internet"))
                if (sharing && host == hub.current) { wish = w; cast?.again(w) } else { mine = false; ask(w) }
            }
            "stop" -> stop("user")
        }
    }

    /** From the button on this phone. */
    fun start() { if (!busy) { mine = true; ask(Wish(far = line.via == "Internet")) } }
    private var mine = false

    private fun ask(w: Wish) {
        wish = w
        host = hub.current
        ended = ""
        stage(Stage.ASKING)
        tell("asking")
        show()
    }

    private val tooLate = Runnable { if (stage == Stage.ASKING) refuse() }

    /** SyncPad is not in front any more. A question left open must not keep the link for ever. */
    fun left() { if (stage == Stage.ASKING) { main.removeCallbacks(tooLate); main.postDelayed(tooLate, 60_000) } }

    private fun show() {
        main.removeCallbacks(tooLate)
        if (dialog || wantsStart) return
        val shell = hub.shellForUpdate
        if (hub.inFront && shell != null) {
            Notes.unask(ctx)
            if (mine || hub.mirrorFree || !allowedToShow()) { dialog = true; shell.askScreen() } else wantsStart = true
        }
        else { Notes.ask(ctx, hub.laptopName); main.postDelayed(tooLate, 60_000) }
    }

    /** SyncPad came to the front: a question may be waiting, and what the laptop may do may have changed in Settings. */
    fun resumed() { settle(); settleSound(); if (stage == Stage.ASKING) show(); poke() }

    /** Android's dialog was answered. */
    fun answered(code: Int, data: Intent?) {
        dialog = false
        if (stage != Stage.ASKING) return             // the laptop gave up meanwhile
        if (code != Activity.RESULT_OK || data == null) return refuse()
        stage(Stage.STARTING)
        runCatching { MirrorService.start(ctx, code, data) }.onFailure { stop("error") }
    }

    private fun refuse() {
        main.removeCallbacks(tooLate)
        wantsStart = false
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
                main.postDelayed({ if (projection === p) { partial = from.partial; desk?.partial(partial); poke() } }, 300)
            }
        }, main)
        // Places in a single app's picture are not places on the screen, so nothing may be touched then.
        val laptop = host
        val hands = Hands({ laptop in hub.mayControl }, { if (from.partial) null else Controls.best() }, ::locked)
        asleep = false
        val ears = SoundDesk(if (soundPossible) SoundCapture(p) else null) { main.post { if (projection === p) askSound() } }
        desk = ears
        settleSound()
        cast = Cast(line, from, hands, wish,
            onLive = { on -> main.post { if (projection === p) stage(if (on) Stage.LIVE else Stage.STARTING) } },
            onEnd = { why -> main.post { if (projection === p) stop(why) } },
            onAsk = { main.post { if (projection === p) askControl() } }, sound = ears).also { it.start() }
        awake.run()
        ContextCompat.registerReceiver(ctx, lockWatch, IntentFilter(Intent.ACTION_SCREEN_OFF).apply { addAction(Intent.ACTION_SCREEN_ON); addAction(Intent.ACTION_USER_PRESENT) },
            ContextCompat.RECEIVER_NOT_EXPORTED)
        watching = true
        sawLock()
    }

    // ---- while the phone is locked: only where Android lets sharing go on
    private var asleep = false
    private var watching = false
    private val again = Runnable { sawLock() }
    private val lockWatch = object : BroadcastReceiver() {
        // Android's lock is a little behind these.
        override fun onReceive(c: Context?, i: Intent?) { sawLock(); main.removeCallbacks(again); main.postDelayed(again, 500) }
    }
    /** Locked for good, probably put away: an open line would only cost battery. */
    private val away = Runnable { if (asleep) stop("locked") }
    /** Keeps the line to the laptop while the screen is off. */
    private val cpu by lazy { power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "SyncPad:locked").apply { setReferenceCounted(false) } }

    private fun sawLock() {
        if (!sharing) return
        val l = locked()
        if (l == asleep) return
        asleep = l
        cast?.locked(l)
        main.removeCallbacks(away)
        if (l) {
            runCatching { if (wake.isHeld) wake.release(); cpu.acquire(LOCKED + 5_000) }
            main.postDelayed(away, LOCKED)
        } else {
            runCatching { if (cpu.isHeld) cpu.release() }
            awake.run()
        }
    }

    private companion object { const val LOCKED = 10 * 60_000L }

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
            sawLock()
            if (!asleep) runCatching { wake.acquire(60_000) }
            main.postDelayed(this, 20_000)
        }
    }

    /** The control switch or a way to control changed. */
    fun poke() { cast?.poke() }

    /** Ends asking or sharing, whoever wants that: "user", "locked", "replaced" or "error". */
    fun stop(why: String) {
        if (!busy) return
        val c = cast; val p = projection; val from = source; val s = service
        desk?.close()
        cast = null; projection = null; source = null; service = null; desk = null
        partial = false
        ended = if (stage == Stage.ASKING) "" else why
        stage(Stage.OFF)
        main.removeCallbacks(tooLate); main.removeCallbacks(awake); main.removeCallbacks(away); main.removeCallbacks(again)
        if (watching) { watching = false; runCatching { ctx.unregisterReceiver(lockWatch) } }
        runCatching { if (cpu.isHeld) cpu.release() }
        wantsStart = false
        Notes.unask(ctx)
        wantsControl = false; Notes.uncontrol(ctx)
        wantsSound = false; Notes.unsound(ctx)
        tell(if (why == "error") "error" else "stopped", why)
        runCatching { if (wake.isHeld) wake.release() }
        if (why == "error") hub.notice = "Screen sharing stopped"
        thread(name = "syncpad-mirror-end") {
            // The goodbye first, then the picture.
            runCatching { c?.close(why) }
            runCatching { from?.close() }
            runCatching { p?.stop() }
            // Started again meanwhile: Android gave the new one this same service, so it has to stay.
            main.post { if (!sharing) s?.finish(); hub.mirrorEnded() }
        }
    }

    /** Android ended the service. */
    fun gone(s: MirrorService) { if (service === s) stop("user") }
}
