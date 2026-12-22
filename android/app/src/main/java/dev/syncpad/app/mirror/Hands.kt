package dev.syncpad.app.mirror

import dev.syncpad.app.control.Controls
import dev.syncpad.app.control.PhoneControl
import org.json.JSONObject

/**
 * The only way from the laptop to this phone's controls. Nothing passes while the switch on the
 * phone is off, and whatever was held is let go the moment that changes. For one thread.
 *
 * [locked] is asked whenever something begins: a lock without the screen going off is not announced.
 */
class Hands(private val allowed: () -> Boolean, private val best: () -> PhoneControl? = Controls::best, private val locked: () -> Boolean = { false }) {
    private var last: PhoneControl? = null
    private var down = false

    /** What the laptop is told: "shell", "addon", "off" or "none". */
    fun value(): String = if (!allowed()) "off" else best()?.kind ?: "none"

    private fun now(): PhoneControl? {
        val c = if (allowed()) best() else null
        if (c !== last) { release(); last = c }
        return c
    }

    private fun begin(): PhoneControl? = if (locked()) { release(); null } else now()

    /** Lets go if the switch went off, the way in use went away, or the phone was locked. */
    fun check() { if (down) begin() else now() }

    fun release() {
        val c = last
        last = null; down = false
        if (c != null) runCatching { c.release() }
    }

    fun touch(action: Int, x: Float, y: Float, ms: Long) {
        val c = (if (action == PhoneControl.DOWN) begin() else now()) ?: return
        if (action == PhoneControl.DOWN) down = true
        else if (!down) return                       // it began before control was allowed, or on another way
        else if (action != PhoneControl.MOVE) down = false
        runCatching { c.touch(action, x, y, ms) }
    }

    fun scroll(x: Float, y: Float, dx: Int, dy: Int) { begin()?.let { runCatching { it.scroll(x, y, dx, dy) } } }

    fun json(m: JSONObject) {
        val c = begin() ?: return
        runCatching {
            when (m.optString("t")) {
                "nav" -> m.optString("a").let { if (it in NAV) c.nav(it) }
                "text" -> m.optString("s").let { if (it.isNotEmpty()) c.text(it) }
                "key" -> {
                    val k = m.optString("k")
                    val mods = m.optJSONArray("m")?.let { a -> (0 until a.length()).map { a.optString(it) }.filter { it in MODS }.toSet() }.orEmpty()
                    if (k in KEYS || k.length == 1) c.key(k, mods)
                }
            }
        }
    }

    private companion object {
        val NAV = setOf("back", "home", "recents", "notifications", "quick", "volup", "voldown")
        val MODS = setOf("ctrl", "shift", "alt")
        val KEYS = setOf("enter", "backspace", "delete", "tab", "escape", "left", "right", "up", "down", "home", "end", "pageup", "pagedown")
    }
}
