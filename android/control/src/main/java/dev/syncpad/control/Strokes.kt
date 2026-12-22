package dev.syncpad.control

import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.roundToInt
import kotlin.math.roundToLong
import kotlin.math.sign

/**
 * One piece of a finger's way, as Android wants it: a straight line that takes [ms].
 * [first] puts the finger down, [last] lifts it; otherwise it stays down for the next piece.
 * [cancel]: do not go on from where the finger is, so Android cancels the touch. Nothing is tapped
 * and nothing is flung. Whole pixels, because the next piece must start exactly where this one ends.
 */
data class Seg(
    val id: Int, val x0: Int, val y0: Int, val x1: Int, val y1: Int, val delay: Long, val ms: Long,
    val first: Boolean, val last: Boolean, val cancel: Boolean = false,
)

/**
 * Turns the laptop's down, move, up and wheel into pieces for Android's dispatchGesture. Pure JVM.
 *
 * One piece is under way at a time. When it is done the next goes to the newest position, so a slow
 * phone falls behind by one piece at most. A finger that is held still gets no pieces: Android keeps
 * it down, which is what makes a long press. Not thread safe: everything comes from one thread, and
 * [now] is that phone's own clock in ms.
 */
class Strokes(private val out: Out) {
    interface Out {
        /** Starts a piece; the answer comes to [Strokes.done]. False: Android did not take it. */
        fun dispatch(s: Seg): Boolean
        /** Calls [Strokes.tick] in that many ms. A new call replaces the last. */
        fun wake(inMs: Long)
    }

    private enum class Mode { IDLE, TOUCH, LOST, SCROLL }
    private class Ev(val a: Int, val x: Int, val y: Int, val ms: Long, val speed: Double = 0.0, val still: Boolean = false)

    private var w = 1080
    private var h = 1920
    private var slop = 24
    private var perNotch = 160f

    private var mode = Mode.IDLE
    private var cur: Seg? = null            // under way
    private var busyUntil = 0L
    private var ids = 0
    private var px = 0                      // where the finger is, or will be when the piece ends
    private var py = 0

    // Touch
    private val queue = ArrayDeque<Ev>()
    private val trail = ArrayDeque<Ev>()    // the last moves, for the speed on release
    private var downX = 0
    private var downY = 0
    private var downAt = 0L
    private var drag = false
    private var sentMs = 0L                 // the laptop's time of the last position sent
    private var arrived = 0L                // when the finger last came to a stop
    private var upMs = -1L
    private var upAt = 0L
    private var lostAt = 0L
    private var tries = 0

    // Wheel
    private var remX = 0
    private var remY = 0
    private var fracX = 0f
    private var fracY = 0f
    private var ptrX = 0
    private var ptrY = 0
    private var vertical = true

    /** The screen in pixels as it is turned now, the touch slop, and how far one wheel notch goes. */
    fun screen(w: Int, h: Int, slop: Int, perNotch: Float, now: Long) {
        if (w < 1 || h < 1) return
        if ((w != this.w || h != this.h) && mode != Mode.IDLE) release(now)
        this.w = w; this.h = h; this.slop = slop; this.perNotch = perNotch
    }

    fun touch(action: Int, fx: Float, fy: Float, ms: Long, now: Long) {
        val x = at(fx, w)
        val y = at(fy, h)
        when (action) {
            DOWN -> { remX = 0; remY = 0; trail.clear(); trail.add(Ev(MOVE, x, y, ms)); queue.add(Ev(DOWN, x, y, ms)) }
            MOVE -> {
                note(x, y, ms)
                if (queue.lastOrNull()?.a == MOVE) queue.removeLast()
                queue.add(Ev(MOVE, x, y, ms))
            }
            UP -> {
                note(x, y, ms)
                val b = trail.lastOrNull()
                val a = trail.firstOrNull { b != null && b.ms - it.ms <= WINDOW }
                val still = b == null || ms - b.ms > STOP
                val speed = if (a == null || b == null || a === b) 0.0 else hypot((b.x - a.x).toDouble(), (b.y - a.y).toDouble()) / (b.ms - a.ms).coerceAtLeast(1)
                queue.add(Ev(UP, x, y, ms, speed, still))
                trail.clear()
            }
            CANCEL -> { trail.clear(); queue.add(Ev(CANCEL, x, y, ms)) }
        }
        pump(now)
    }

    private fun note(x: Int, y: Int, ms: Long) {
        val l = trail.lastOrNull()
        if (l != null && l.x == x && l.y == y) return
        trail.add(Ev(MOVE, x, y, ms))
        while (trail.size > 32) trail.removeFirst()
    }

    /** Wheel units, 120 per notch. Positive dy goes towards the top, positive dx towards the right. */
    fun scroll(fx: Float, fy: Float, dx: Int, dy: Int, now: Long) {
        if (mode == Mode.TOUCH || mode == Mode.LOST || queue.isNotEmpty()) return      // a finger is already down
        ptrX = at(fx, w); ptrY = at(fy, h)
        // The smaller direction of a touchpad's scroll is mostly a shaky hand.
        val useX = abs(dx) * 2 >= abs(dy)
        val useY = abs(dy) * 2 >= abs(dx)
        if (useX) { fracX -= dx * perNotch / 120f; val n = fracX.toInt(); fracX -= n; remX = add(remX, n, w) }
        if (useY) { fracY += dy * perNotch / 120f; val n = fracY.toInt(); fracY -= n; remY = add(remY, n, h) }
        pump(now)
    }

    /** Turning the wheel the other way counts at once, and a long spin does not go on for ever. */
    private fun add(rem: Int, n: Int, size: Int): Int = (if (rem.sign * n.sign < 0) n else rem + n).coerceIn(-2 * size, 2 * size)

    /** Lets go of everything without tapping anything. */
    fun release(now: Long) {
        queue.clear(); trail.clear()
        remX = 0; remY = 0; fracX = 0f; fracY = 0f
        if (mode != Mode.IDLE) queue.add(Ev(CANCEL, px, py, 0))
        pump(now)
    }

    /** Android finished or cancelled piece [id]. */
    fun done(id: Int, ok: Boolean, now: Long) {
        val s = cur?.takeIf { it.id == id } ?: return
        cur = null
        if (s.x0 != s.x1 || s.y0 != s.y1) arrived = now
        when {
            s.cancel -> mode = Mode.IDLE
            s.last -> { mode = Mode.IDLE; upAt = now }
            ok -> Unit
            mode == Mode.SCROLL -> { mode = Mode.IDLE; remX = 0; remY = 0 }
            else -> { mode = Mode.LOST; lostAt = now }
        }
        pump(now)
    }

    fun tick(now: Long) {
        val s = cur
        if (s == null) pump(now)
        else if (now >= busyUntil) done(s.id, false, now)       // the answer got lost
        else out.wake(busyUntil - now)
    }

    private fun pump(now: Long) {
        while (cur == null) {
            val more = when (mode) {
                Mode.IDLE -> begin(now)
                Mode.TOUCH -> go(now)
                Mode.LOST -> lost(now)
                Mode.SCROLL -> wheel(now)
            }
            if (!more) return
        }
    }

    // Each of these starts a piece, or changes the state and returns true to look again, or returns false to wait.

    private fun begin(now: Long): Boolean {
        val d = queue.removeFirstOrNull() ?: return beginWheel(now)
        if (d.a != DOWN) return true
        var to = d
        if (queue.firstOrNull()?.a == MOVE) to = queue.removeFirst()
        val end = queue.firstOrNull()
        if (end?.a == CANCEL) { queue.removeFirst(); return true }
        mode = Mode.TOUCH
        px = d.x; py = d.y; downX = d.x; downY = d.y
        drag = far(to)
        tries = 0
        // Two taps that arrive together still need the pause between them to count as a double tap.
        val wait = if (upMs < 0) 0 else ((d.ms - upMs).coerceIn(0, PAUSE) - (now - upAt)).coerceIn(0, PAUSE)
        downAt = now + wait
        arrived = downAt
        if (end?.a == UP && !(end.still && (drag || far(end)))) {      // all of it is known: one stroke
            queue.removeFirst()
            upMs = end.ms
            send(end.x, end.y, (end.ms - d.ms).coerceIn(PRESS, HOLD), now, first = true, last = true, delay = wait)
        } else {
            sentMs = to.ms
            send(to.x, to.y, if (to === d) 1 else (to.ms - d.ms).coerceIn(PIECE, PIECE_MAX), now, first = true, delay = wait)
        }
        return false
    }

    private fun go(now: Long): Boolean {
        var m: Ev? = null
        if (queue.firstOrNull()?.a == MOVE) m = queue.removeFirst()
        val n = queue.firstOrNull()
        when (n?.a) {
            null -> {
                if (m == null || (m.x == px && m.y == py)) return false
                if (far(m)) drag = true
                moveTo(m, now)
            }
            UP -> {
                if (far(n) || m != null && far(m)) drag = true
                val left = hypot((n.x - px).toDouble(), (n.y - py).toDouble())
                if (n.still && drag && left > 0) { moveTo(n, now); return false }     // get there first, then rest
                queue.removeFirst()
                upMs = n.ms
                val ms = when {
                    !drag -> PRESS - (now - downAt)
                    n.still -> STOP - (now - arrived)              // apps forget the speed after a short rest
                    left == 0.0 || n.speed <= 0 -> 1
                    else -> (left / n.speed).roundToLong().coerceIn(4, 24)
                }
                send(n.x, n.y, ms.coerceIn(1, STOP), now, last = true)
            }
            else -> {                                              // cancel, or a new down without an up
                if (n?.a == CANCEL) queue.removeFirst()
                cancel(now)
            }
        }
        return false
    }

    /** Someone touched the phone, or Android cancelled for its own reasons. The person holding the phone wins. */
    private fun lost(now: Long): Boolean {
        val m = if (queue.firstOrNull()?.a == MOVE) queue.removeFirst() else null
        when (queue.firstOrNull()?.a) {
            UP, CANCEL -> { queue.removeFirst(); mode = Mode.IDLE; return true }
            DOWN -> { mode = Mode.IDLE; return true }
        }
        if (m == null) return false
        if (now - lostAt < COOL || tries >= RETRIES) { px = m.x; py = m.y; return false }
        if (hypot((m.x - px).toDouble(), (m.y - py).toDouble()) <= slop) return false
        tries++
        mode = Mode.TOUCH
        downX = px; downY = py; downAt = now
        drag = true                                                // never a tap from here on
        sentMs = m.ms
        send(m.x, m.y, PIECE, now, first = true)
        return false
    }

    private fun beginWheel(now: Long): Boolean {
        if (remX == 0 && remY == 0) return false
        vertical = abs(remY) >= abs(remX)
        val dir = (if (vertical) remY else remX).sign
        px = ptrX.coerceIn(edge(w), w - 1 - edge(w))
        py = ptrY.coerceIn(edge(h), h - 1 - edge(h))
        // Room to move, also when the pointer is near the edge it scrolls to.
        if (vertical) py = room(py, h, dir) else px = room(px, w, dir)
        mode = Mode.SCROLL
        val step = step()
        take(step)
        // Apps ignore the first bit of a drag, so that much is added.
        slide(step + dir * (slop + 1), now, first = true)
        return false
    }

    private fun wheel(now: Long): Boolean {
        val rem = if (vertical) remY else remX
        val other = if (vertical) remX else remY
        when {
            queue.isNotEmpty() -> cancel(now)                      // a click waits for the finger
            rem == 0 && other != 0 -> cancel(now)
            rem == 0 -> {
                val rest = now - arrived
                if (rest >= WHEEL_REST) cancel(now) else out.wake(WHEEL_REST - rest)
            }
            else -> {
                val size = if (vertical) h else w
                val p = if (vertical) py else px
                val step = (p + step()).coerceIn(edge(size), size - 1 - edge(size)) - p
                if (step == 0 || step.sign != rem.sign) cancel(now)      // at the edge: lift and start again
                else { take(step); slide(step, now) }
            }
        }
        return false
    }

    private fun edge(size: Int) = size / 12                        // keeps clear of the back, home and status bar swipes
    private fun room(p: Int, size: Int, dir: Int): Int {
        val need = size / 4
        return if (dir > 0) minOf(p, size - 1 - edge(size) - need) else maxOf(p, edge(size) + need)
    }

    /** Most of the way at once, then slower: quick to answer and soft to stop. */
    private fun step(): Int {
        val rem = if (vertical) remY else remX
        val most = (if (vertical) h else w) / 8
        return rem.sign * minOf(abs(rem), maxOf(8, (abs(rem) * .4f).roundToInt()), most)
    }
    private fun take(step: Int) { if (vertical) remY -= step else remX -= step }
    private fun slide(by: Int, now: Long, first: Boolean = false) =
        send(if (vertical) px else (px + by).coerceIn(0, w - 1), if (vertical) (py + by).coerceIn(0, h - 1) else py, PIECE, now, first)

    private fun moveTo(m: Ev, now: Long) {
        val took = m.ms - sentMs
        sentMs = m.ms
        send(m.x, m.y, if (took in PIECE..PIECE_MAX) took else PIECE, now)
    }

    private fun cancel(now: Long) {
        // Any other place will do: a stroke that does not go on where the last one ended is cancelled.
        val x = if (px > w / 2) px - 40 else px + 40
        start(Seg(++ids, x, py, x, py, 0, 1, first = false, last = true, cancel = true), now)
    }

    private fun send(x: Int, y: Int, ms: Long, now: Long, first: Boolean = false, last: Boolean = false, delay: Long = 0) {
        val s = Seg(++ids, px, py, x, y, delay, ms, first, last)
        px = x; py = y
        start(s, now)
    }

    private fun start(s: Seg, now: Long) {
        cur = s
        busyUntil = now + s.delay + s.ms + LATE
        out.wake(s.delay + s.ms + LATE)
        if (!out.dispatch(s)) done(s.id, false, now)
    }

    private fun far(e: Ev) = hypot((e.x - downX).toDouble(), (e.y - downY).toDouble()) > slop
    private fun at(f: Float, size: Int) = if (f.isNaN()) 0 else (f * (size - 1)).roundToInt().coerceIn(0, size - 1)

    companion object {
        const val DOWN = 0
        const val MOVE = 1
        const val UP = 2
        const val CANCEL = 3

        const val PIECE = 16L          // one piece of a drag, ms
        const val PIECE_MAX = 30L
        const val PRESS = 30L          // the shortest press
        const val HOLD = 1500L         // the longest press sent in one go
        const val STOP = 45L           // Android forgets a finger's speed after 40 ms without moving
        const val PAUSE = 50L          // Android wants 40 ms between the taps of a double tap
        const val WINDOW = 80L         // speed is measured over this
        const val WHEEL_REST = 70L     // the wheel has stopped
        const val LATE = 1000L         // an answer this late is not coming
        const val COOL = 250L
        const val RETRIES = 2
    }
}
