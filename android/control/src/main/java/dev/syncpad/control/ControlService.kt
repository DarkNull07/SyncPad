package dev.syncpad.control

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.accessibilityservice.GestureDescription.StrokeDescription
import android.content.Intent
import android.graphics.Path
import android.graphics.Point
import android.hardware.display.DisplayManager
import android.media.AudioManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.os.SystemClock
import android.view.Display
import android.view.ViewConfiguration
import android.view.accessibility.AccessibilityEvent

/**
 * Performs the taps, swipes, buttons and typing that SyncPad passes on. It asks for no events, keeps
 * nothing, and does nothing on its own. Everything but typing on old Androids runs on the main thread.
 */
class ControlService : AccessibilityService(), Strokes.Out {
    private val main = Handler(Looper.getMainLooper())
    private val strokes = Strokes(this)
    private var stroke: StrokeDescription? = null
    private lateinit var typing: Typing
    private var worker: HandlerThread? = null
    private lateinit var typist: Handler
    private val tick = Runnable { strokes.tick(now()) }

    private fun now() = SystemClock.uptimeMillis()

    override fun onServiceConnected() {
        if (Build.VERSION.SDK_INT >= 33) { typing = KeyboardTyping(this); typist = main }
        else {
            // Changing a field waits for the app that shows it, so it must not hold up the finger.
            typing = FieldTyping(this)
            if (worker == null) worker = HandlerThread("typing").apply { start() }
            typist = Handler(worker!!.looper)
        }
        live = this
        onLive?.invoke(); onShown?.invoke()
    }

    override fun onUnbind(intent: Intent?): Boolean { gone(); return super.onUnbind(intent) }
    override fun onDestroy() { gone(); super.onDestroy() }

    private fun gone() {
        if (live === this) { live = null; onLive?.invoke(); onShown?.invoke() }
        main.removeCallbacks(tick)
        worker?.quitSafely(); worker = null
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) = Unit       // none are asked for
    override fun onInterrupt() = release()

    // ---- finger
    private fun measure() {
        val size = Point()
        @Suppress("DEPRECATION")
        (getSystemService(DisplayManager::class.java).getDisplay(Display.DEFAULT_DISPLAY) ?: return).getRealSize(size)
        strokes.screen(size.x, size.y, ViewConfiguration.get(this).scaledTouchSlop, 64 * resources.displayMetrics.density, now())
    }

    fun touch(action: Int, x: Float, y: Float, ms: Long) {
        if (action == Strokes.DOWN) measure()
        strokes.touch(action, x, y, ms, now())
    }

    fun scroll(x: Float, y: Float, dx: Int, dy: Int) { measure(); strokes.scroll(x, y, dx, dy, now()) }

    fun release() = strokes.release(now())

    override fun wake(inMs: Long) { main.removeCallbacks(tick); main.postDelayed(tick, inMs) }

    override fun dispatch(s: Seg): Boolean = runCatching {
        val path = Path().apply {
            moveTo(s.x0.toFloat(), s.y0.toFloat())
            if (s.x0 != s.x1 || s.y0 != s.y1) lineTo(s.x1.toFloat(), s.y1.toFloat())
        }
        val next = if (s.first) StrokeDescription(path, s.delay, s.ms, !s.last) else (stroke ?: return false).continueStroke(path, s.delay, s.ms, !s.last)
        stroke = next
        dispatchGesture(GestureDescription.Builder().addStroke(next).build(), object : GestureResultCallback() {
            override fun onCompleted(g: GestureDescription?) = strokes.done(s.id, true, now())
            override fun onCancelled(g: GestureDescription?) = strokes.done(s.id, false, now())
        }, main)
    }.getOrDefault(false)

    // ---- buttons
    fun nav(action: String) {
        when (action) {
            "back" -> performGlobalAction(GLOBAL_ACTION_BACK)
            "home" -> performGlobalAction(GLOBAL_ACTION_HOME)
            "recents" -> performGlobalAction(GLOBAL_ACTION_RECENTS)
            "notifications" -> performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS)
            "quick" -> performGlobalAction(GLOBAL_ACTION_QUICK_SETTINGS)
            "volup" -> volume(AudioManager.ADJUST_RAISE)
            "voldown" -> volume(AudioManager.ADJUST_LOWER)
        }
    }

    /** Do not disturb can forbid it. */
    private fun volume(way: Int) { runCatching { getSystemService(AudioManager::class.java).adjustVolume(way, AudioManager.FLAG_SHOW_UI) } }

    // ---- typing
    fun text(s: String) { typist.post { runCatching { typing.text(s) } } }

    fun key(name: String, mods: Int) {
        if (name == "escape") { performGlobalAction(GLOBAL_ACTION_BACK); return }
        typist.post {
            if (runCatching { typing.key(name, mods) }.getOrDefault(false) || mods != 0) return@post
            // No text field has the focus: these keys move the page instead.
            val notches = when (name) { "up" -> 1; "down" -> -1; "pageup" -> 6; "pagedown" -> -6; else -> return@post }
            main.post { if (live === this) scroll(.5f, .5f, 0, notches * 120) }
        }
    }

    companion object {
        /** The running service while it is turned on. Main thread only. */
        var live: ControlService? = null; private set
        var onLive: (() -> Unit)? = null
        /** For the add-on's own page, while it is open. */
        var onShown: (() -> Unit)? = null
    }
}
