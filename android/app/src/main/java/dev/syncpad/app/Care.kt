package dev.syncpad.app

import android.net.wifi.WifiManager
import android.os.Handler
import android.os.Looper
import android.os.SystemClock

/**
 * What costs the most power while SyncPad is open: a bright screen that never goes off, and Wi-Fi that never rests. Both
 * are needed only while the person does something here or watches the laptop's screen. So after a while without a touch the pad
 * is dimmed, Wi-Fi may save power, and in the end the phone goes to sleep as it does in any other app. The touch that ends
 * this does its work like any other. Main thread.
 */
class Care(private val hub: Hub, private val wifi: WifiManager.WifiLock?) {
    /** The window, which can stay on and be dimmed. */
    interface Face { fun stayOn(on: Boolean) {} ; fun dim(on: Boolean) {} }

    private val main = Handler(Looper.getMainLooper())
    private var held = false
    private var at = SystemClock.elapsedRealtime()
    internal var lit = true; private set
    internal var dimmed = false; private set
    internal var fast = false; private set
    private val again = Runnable { settle() }

    /** The laptop's screen is shown here: watching needs no touch. */
    var watching = false; set(v) { if (field != v) { field = v; pulse() } }
    /** A page for the fingers, not for reading, so it may be dimmed. */
    var pad = false; set(v) { if (field != v) { field = v; settle() } }

    /** The pointer and the slides: held in the hand, and a talk can stay on one slide for long. */
    var hand = false; set(v) { if (field != v) { field = v; pulse() } }

    fun touch(down: Boolean) { held = down; pulse(); if (!down) settle() }          // from here on the time counts

    /** Something was done here. Called with every key, so it is nearly free as long as nothing rests. */
    fun pulse() {
        at = SystemClock.elapsedRealtime()
        if (!lit || dimmed || !fast) settle()
        hub.wanted()
    }

    fun settle() {
        main.removeCallbacks(again)
        val idle = if (held) 0 else SystemClock.elapsedRealtime() - at
        val front = hub.inFront; val save = hub.saver
        val watched = watching && hub.online || hand && hub.connected
        val stay = if (hub.connected) SLEEP else ALONE
        val on = !save || watched || idle < stay
        val dark = save && pad && hub.connected && !watched && idle >= DIM
        val quick = hub.moving || front && (!save || watched || idle < WIFI)
        if (quick != fast) { fast = quick; runCatching { if (quick) wifi?.acquire() else wifi?.release() } }
        val face = hub.shellForUpdate
        if (on != lit) { lit = on; face?.stayOn(on) }
        if (dark != dimmed) { dimmed = dark; face?.dim(dark) }
        // The next moment at which one of these can change by itself.
        val next = if (front && save && !held) listOf(WIFI, DIM, stay).filter { it > idle }.minOrNull()?.let { it - idle + 20 } else null
        if (hub.moving) main.postDelayed(again, minOf(next ?: BUSY, BUSY)) else if (next != null) main.postDelayed(again, next)
    }

    /** A new window: it has to be told again. */
    fun faced() { lit = true; dimmed = false; pulse() }

    companion object {
        const val WIFI = 20_000L
        const val DIM = 60_000L
        const val SLEEP = 10 * 60_000L
        /** Without a laptop there is little to keep the screen on for: a code that another phone scans. */
        const val ALONE = 3 * 60_000L
        /** Something is on its way: whether it still is. */
        const val BUSY = 10_000L
    }
}
