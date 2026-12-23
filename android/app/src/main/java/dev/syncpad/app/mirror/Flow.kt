package dev.syncpad.app.mirror

import kotlin.math.abs
import kotlin.math.ceil

/**
 * Decides how fast to send from how long each picture takes to be acknowledged. The same rules as
 * `Flow` in host/syncpad/video.py: pictures pile up in the network before they get lost, so a growing
 * delay is the first sign of sending too much. The rate then drops to what actually got through, and
 * creeps up again while there is room. While too much is under way nothing new is encoded, so what
 * does go out is always the newest picture. For one thread; times are in seconds.
 */
class Flow(rate: Int, private val fps: Int, private val top: Int = HIGH, private val clock: () -> Double = { System.nanoTime() / 1e9 }) {
    var rate = rate.toDouble(); private set
    private class Sent(val at: Double, val size: Int)
    private val out = LinkedHashMap<Int, Sent>()
    /** The quickest round trip lately: the link with nothing queued. */
    var base: Double? = null; private set
    private val bases = ArrayDeque<Pair<Double, Double>>()
    private val got = ArrayDeque<Pair<Double, Int>>()         // acknowledged in the last second
    private var late = 0.0
    private var judged = clock()
    private var busy = 0L
    private var restarted = false
    private var calm = 0.0                                    // until then lateness says nothing about the network
    private var good = 0.0                                    // what went through before the last drop
    val underWay get() = out.size

    fun sent(n: Int, size: Int) { out[n] = Sent(clock(), size); busy += size }

    fun acked(n: Int) {
        val now = clock()
        val all = out.entries.iterator()
        while (all.hasNext()) {
            val (k, s) = all.next()
            if (k > n) continue
            all.remove()
            got.addLast(now to s.size)
            if (k == n && restarted) { restarted = false; calm = minOf(calm, now + .4) }
            else if (k == n && now >= calm) {
                val took = now - s.at
                bases.addLast(now to took)
                while (bases.first().first < now - 10) bases.removeFirst()
                val b = bases.minOf { it.second }
                base = b
                late = late * .7 + (took - b) * .3
            }
        }
        while (got.isNotEmpty() && got.first().first < now - 1) got.removeFirst()
    }

    /** The laptop starts over, so nothing it was sent before will be acknowledged. */
    fun forget() = out.clear()

    /**
     * A new encoder here, and with it a new decoder there. Both take a moment, and that is not the network's fault:
     * seen as such it made the picture smaller, which took a new encoder, and so on, over and over.
     */
    fun restart() { out.clear(); late = 0.0; restarted = true; calm = clock() + 1.5 }

    /** Whether another picture may go out now. */
    fun clear(): Boolean {
        if (out.isEmpty()) return true
        val b = base ?: .1
        return out.size < 2 + ceil(b * fps).toInt() && oldest(clock()) < b + .12
    }

    private fun oldest(now: Double) = now - out.values.minOf { it.at }

    /** The new rate when it should change, else null. Call it often. */
    fun judge(): Int? {
        val now = clock()
        val span = now - judged
        if (span < .25) return null
        judged = now
        val used = busy * 8 / span
        busy = 0
        if (now < calm) return null
        val stuck = (if (out.isEmpty()) 0.0 else oldest(now)) - (base ?: .1)
        val behind = maxOf(late, stuck)
        val old = rate
        if (behind > .07) {
            good = rate
            val through = got.sumOf { it.second.toLong() } * 8.0
            rate = maxOf(LOW.toDouble(), minOf(rate * .75, maxOf(through * .9, rate * .4)))
            late *= .5                  // judged once; give the new rate a chance to show
        } else if (behind < .045 && used > rate * .4) rate = minOf(top.toDouble(), rate * (if (rate < good * .5) 1.3 else 1.1) + 50_000)
        return if (abs(rate - old) > old * .02) rate.toInt() else null
    }

    companion object {
        const val LOW = 250_000
        const val HIGH = 25_000_000
        private val STEPS = listOf(900_000 to (1 shl 16), 450_000 to 1280, 0 to 960)

        /**
         * The long side that still looks good at this rate. Text suffers more from being shrunk than from a
         * low rate, so only a really poor link gets less; and it grows again late, not to flicker between two.
         */
        fun fitting(rate: Double, want: Int, now: Int? = null): Int {
            var best = STEPS.first { rate >= it.first }.second
            if (now != null && minOf(best, want) > now) best = maxOf(STEPS.first { rate >= it.first * 1.5 }.second, now)
            return minOf(best, want)
        }
    }
}

/**
 * The long side of the picture for the rate there is now. Every change costs a new encoder, a new decoder and a whole
 * picture, so a short dip changes nothing: smaller only after [down] seconds of it, larger again after [up].
 */
class Side(private val down: Double = 1.5, private val up: Double = 4.0, private val clock: () -> Double = { System.nanoTime() / 1e9 }) {
    private var now = 0
    private var want = 0
    private var other = 0                    // -1: the rate asks for a smaller one, 1: for a larger one
    private var since = 0.0

    /** Ask as often as you like. */
    fun pick(rate: Double, want: Int): Int {
        if (now == 0 || want != this.want) { this.want = want; now = Flow.fitting(rate, want); other = 0 }
        val best = Flow.fitting(rate, want, now)
        val way = best.compareTo(now)
        val t = clock()
        if (way != other) { other = way; since = t }
        if (way != 0 && t - since >= (if (way < 0) down else up)) { now = best; other = 0 }
        return now
    }
}

/**
 * Turns Android's thermal status into limits. A hotter phone is eased at once; a cooler one gets the
 * full picture back only after it stayed cooler for a while, so it does not swing between the two.
 */
class Heat(private val calm: Double = 30.0, private val clock: () -> Double = { System.nanoTime() / 1e9 }) {
    private var level = 0
    private var cooler: Double? = null

    /** The status now (PowerManager.THERMAL_STATUS_*). True if the limits changed. Ask about once a second. */
    fun feel(status: Int): Boolean {
        val now = clock()
        val to = when { status >= 3 -> 2; status == 2 -> 1; else -> 0 }
        if (to >= level) { cooler = null; return (to != level).also { level = to } }
        val since = cooler ?: now.also { cooler = it }
        if (now - since < calm) return false
        cooler = null
        level--                          // one step at a time
        return true
    }

    fun fps(want: Int) = if (level >= 1) minOf(want, 30) else want
    fun side(want: Int) = if (level >= 2) minOf(want, 1280) else want
}
