package dev.syncpad.app.control

import java.nio.ByteBuffer

/** One thing the app asks of the helper that was started over the cable. */
sealed class ShellMsg {
    data class Touch(val action: Int, val x: Float, val y: Float, val ms: Long) : ShellMsg()
    data class Scroll(val x: Float, val y: Float, val dx: Int, val dy: Int) : ShellMsg()
    data class Nav(val action: String) : ShellMsg()
    data class Text(val s: String) : ShellMsg()
    data class Key(val name: String, val mods: Set<String>) : ShellMsg()
    /** Lift whatever is still held. */
    object Release : ShellMsg()
    /** Does nothing; the answer says whether touches are allowed. */
    object Ping : ShellMsg()
    /** Whether Android lets SyncPad show the screen without asking each time, also through a lock. */
    data class Free(val on: Boolean) : ShellMsg()
}

/** What the app and its helper say to each other. No Android in here, so it can be tested anywhere. */
object ShellWire {
    const val PACKAGE = "dev.syncpad.app"
    const val AUTHORITY = "$PACKAGE.control"          // ShellDoor in the manifest
    const val INTERFACE = "$PACKAGE.control.Shell"    // written in front of every call
    const val CALL = 1                                // IBinder.FIRST_CALL_TRANSACTION
    const val OFFER = "offer"                         // the one thing ShellDoor understands

    // Keys of the offer and of its answer.
    const val HELPER = "helper"
    const val VERSION = "version"
    const val REFUSED = "refused"
    const val APP = "app"

    // Answers to a call.
    const val OK = 0
    const val FAILED = 1
    const val DENIED = 2                              // Android does not let the helper touch at all

    const val MAX_TEXT = 20_000

    val NAV = listOf("back", "home", "recents", "notifications", "quick", "volup", "voldown")
    val MODS = listOf("ctrl", "shift", "alt")

    /** Android's numbers (KeyEvent.KEYCODE_...). */
    private val KEYS = mapOf(
        "enter" to 66, "backspace" to 67, "delete" to 112, "tab" to 61, "escape" to 111, "left" to 21, "right" to 22,
        "up" to 19, "down" to 20, "home" to 122, "end" to 123, "pageup" to 92, "pagedown" to 93, "space" to 62, " " to 62)

    /** The Android key for a name, or 0. */
    fun keyCode(name: String): Int = KEYS[name] ?: name.singleOrNull()?.let {
        when (it) {
            in 'a'..'z' -> 29 + (it - 'a')
            in 'A'..'Z' -> 29 + (it - 'A')
            in '0'..'9' -> 7 + (it - '0')
            else -> 0
        }
    } ?: 0

    /** KeyEvent.META_..._ON together with its left key. */
    fun meta(mods: Set<String>): Int =
        (if ("ctrl" in mods) 0x1000 or 0x2000 else 0) or (if ("shift" in mods) 0x1 or 0x40 else 0) or
            (if ("alt" in mods) 0x2 or 0x10 else 0)

    /** Text that the phone's plain key map can type; anything else has to be pasted. */
    fun typeable(s: String) = s.length <= 400 && s.all { it in ' '..'~' || it == '\n' || it == '\t' }

    private fun fraction(v: Float) = if (v.isNaN()) 0f else v.coerceIn(0f, 1f)

    /** A fraction of the screen as a place on it, never outside. */
    fun pixel(v: Float, size: Int): Float = (fraction(v) * size).coerceIn(0f, maxOf(0, size - 1).toFloat())

    fun encode(m: ShellMsg): ByteArray = when (m) {
        is ShellMsg.Touch -> ByteBuffer.allocate(18).put(1).put(m.action.toByte()).putFloat(m.x).putFloat(m.y).putLong(m.ms)
        is ShellMsg.Scroll -> ByteBuffer.allocate(17).put(2).putFloat(m.x).putFloat(m.y).putInt(m.dx).putInt(m.dy)
        is ShellMsg.Nav -> ByteBuffer.allocate(2).put(3).put(NAV.indexOf(m.action).toByte())
        is ShellMsg.Text -> m.s.toByteArray().let { ByteBuffer.allocate(1 + it.size).put(4).put(it) }
        is ShellMsg.Key -> m.name.toByteArray().let { b ->
            ByteBuffer.allocate(2 + b.size).put(5).put(MODS.indices.sumOf { if (MODS[it] in m.mods) 1 shl it else 0 }.toByte()).put(b)
        }
        ShellMsg.Release -> ByteBuffer.allocate(1).put(6)
        ShellMsg.Ping -> ByteBuffer.allocate(1).put(7)
        is ShellMsg.Free -> ByteBuffer.allocate(2).put(8).put(if (m.on) 1 else 0)
    }.array()

    /** Null for anything that is not exactly one message. */
    fun decode(data: ByteArray): ShellMsg? {
        val b = ByteBuffer.wrap(data)
        if (!b.hasRemaining()) return null
        val kind = b.get().toInt()
        val left = b.remaining()
        fun rest() = String(data, b.position(), b.remaining())
        return when {
            kind == 1 && left == 17 -> ShellMsg.Touch(b.get().toInt(), fraction(b.getFloat()), fraction(b.getFloat()), b.getLong())
                .takeIf { it.action in PhoneControl.DOWN..PhoneControl.CANCEL }
            kind == 2 && left == 16 -> ShellMsg.Scroll(fraction(b.getFloat()), fraction(b.getFloat()), b.getInt(), b.getInt())
            kind == 3 && left == 1 -> NAV.getOrNull(b.get().toInt())?.let { ShellMsg.Nav(it) }
            kind == 4 -> ShellMsg.Text(rest())
            kind == 5 && left in 2..16 -> {
                val bits = b.get().toInt()
                ShellMsg.Key(rest(), MODS.filterIndexedTo(LinkedHashSet()) { i, _ -> bits and (1 shl i) != 0 })
            }
            kind == 6 && left == 0 -> ShellMsg.Release
            kind == 7 && left == 0 -> ShellMsg.Ping
            kind == 8 && left == 1 -> when (b.get().toInt()) { 0 -> ShellMsg.Free(false); 1 -> ShellMsg.Free(true); else -> null }
            else -> null
        }
    }
}

/**
 * What still has to go to the helper. When it is behind, moves of the finger become one move and
 * wheel turns one turn, so it never lags; presses and lifts are always kept, and in order.
 */
class ShellQueue(private val max: Int = 200) {
    private val lock = Object()
    private val q = ArrayDeque<ShellMsg>()
    private var down = false

    /** False when it was not taken: too much is waiting, or a move without a finger down. */
    fun put(m: ShellMsg): Boolean = synchronized(lock) {
        val last = q.lastOrNull()
        when (m) {
            is ShellMsg.Touch -> when (m.action) {
                PhoneControl.DOWN -> {
                    if (q.size >= max) return false
                    down = true
                }
                PhoneControl.MOVE -> {
                    if (!down) return false
                    if (last is ShellMsg.Touch && last.action == PhoneControl.MOVE) q.removeLast()
                }
                else -> {
                    if (!down) return false
                    down = false
                }
            }
            is ShellMsg.Scroll -> if (last is ShellMsg.Scroll) {
                q.removeLast()
                q.addLast(m.copy(dx = last.dx + m.dx, dy = last.dy + m.dy))
                return true
            } else if (q.size >= max) return false
            ShellMsg.Release -> {                     // nothing that still waits may happen any more
                q.retainAll { it is ShellMsg.Free }   // that is not about touching
                down = false
            }
            else -> if (q.size >= max) return false
        }
        q.addLast(m)
        lock.notifyAll()
        true
    }

    /** The next one; waits for it. */
    fun take(): ShellMsg = synchronized(lock) {
        while (q.isEmpty()) lock.wait()
        q.removeFirst()
    }

    fun poll(): ShellMsg? = synchronized(lock) { q.removeFirstOrNull() }

    fun clear() = synchronized(lock) { q.clear(); down = false }
}

/**
 * The finger as Android sees it: which event to make of a message, and when it happened. Times
 * follow the laptop's clock, so a fling keeps its speed when the network delivers in bursts.
 */
class ShellFinger {
    class Event(val action: Int, val x: Float, val y: Float, val downAt: Long, val at: Long, val w: Int, val h: Int)

    var held = false; private set
    private var downAt = 0L
    private var laptopAt = 0L
    private var last = 0L
    private var x = 0f
    private var y = 0f
    private var w = 0
    private var h = 0

    /** size is asked once per touch: a screen that turns under the finger ends that touch anyway. */
    fun next(m: ShellMsg.Touch, now: Long, size: () -> Pair<Int, Int>): List<Event> {
        if (m.action == PhoneControl.DOWN) {
            val before = lift(now)
            size().let { w = it.first; h = it.second }
            held = true; downAt = now; last = now; laptopAt = m.ms
            return before + event(m)
        }
        if (!held) return emptyList()
        // The laptop's clock is 32 bits and may wrap.
        val at = downAt + (m.ms - laptopAt).toInt()
        last = at.coerceIn(maxOf(last, now - 200), maxOf(last, now))
        if (m.action != PhoneControl.MOVE) held = false
        return listOf(event(m))
    }

    /** Ends a touch that is still held, without it counting as a tap. */
    fun lift(now: Long): List<Event> {
        if (!held) return emptyList()
        held = false
        last = maxOf(last, now)
        return listOf(Event(PhoneControl.CANCEL, x, y, downAt, last, w, h))
    }

    private fun event(m: ShellMsg.Touch): Event {
        x = ShellWire.pixel(m.x, w); y = ShellWire.pixel(m.y, h)
        return Event(m.action, x, y, downAt, last, w, h)
    }
}

/** Why the helper is not there, in words for the person. */
object ShellReason {
    const val NEVER = "Connect the phone to your laptop with the USB cable once"
    const val RESTARTED = "Connect the cable once after a restart"
    const val UPDATED = "SyncPad was updated: connect the cable once"
    const val STOPPED = "The helper was stopped: connect the cable once"
    const val OLD = "Started from an older version: connect the cable once"
    fun denied(why: String) = "The phone refused touches: $why"

    /** knownVersion and knownBoot: when the helper last answered, or -1. */
    fun absent(knownVersion: Long, knownBoot: Int, version: Long, boot: Int) = when {
        knownVersion < 0 -> NEVER
        knownBoot != boot -> RESTARTED
        knownVersion != version -> UPDATED
        else -> STOPPED
    }
}
