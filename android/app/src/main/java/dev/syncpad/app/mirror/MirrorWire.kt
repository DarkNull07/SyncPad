package dev.syncpad.app.mirror

import dev.syncpad.app.net.Wire
import org.json.JSONObject
import java.nio.ByteBuffer
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/** What the laptop says while it shows this screen. */
sealed interface Order {
    data class Ack(val number: Int) : Order
    /** x and y are fractions of the picture. */
    data class Touch(val action: Int, val x: Float, val y: Float, val ms: Long) : Order
    data class Scroll(val x: Float, val y: Float, val dx: Int, val dy: Int) : Order
    class Json(val m: JSONObject) : Order
}

/** The messages of a screen channel (kind 6). */
object MirrorWire {
    const val HEAD = 15
    private const val KEY = 1
    private const val ALIVE = 8

    private fun message(flags: Int, number: Int, w: Int, h: Int, size: Int): ByteBuffer = ByteBuffer.allocate(HEAD + size)
        .put(Wire.VIDEO).put(flags.toByte()).putInt(number).putShort(-1).putShort(-1).putShort(w.toShort()).putShort(h.toShort()).put(1)

    fun picture(number: Int, key: Boolean, w: Int, h: Int, data: ByteArray): ByteArray =
        message(if (key) KEY else 0, number, w, h, data.size).put(data).array()

    fun alive(w: Int, h: Int): ByteArray = message(ALIVE, 0, w, h, 0).array()

    /** Null for anything malformed or unknown. */
    fun parse(d: ByteArray): Order? {
        if (d.isEmpty()) return null
        val b = ByteBuffer.wrap(d, 1, d.size - 1)
        fun part() = (b.short.toInt() and 0xffff) / 65535f
        return when (d[0]) {
            '{'.code.toByte() -> runCatching { Order.Json(JSONObject(String(d))) }.getOrNull()
            Wire.ACK -> if (d.size < 5) null else Order.Ack(b.int)
            Wire.TOUCH -> if (d.size < 10) null else {
                val a = b.get().toInt()
                if (a !in 0..3) null else Order.Touch(a, part(), part(), b.int.toLong() and 0xffffffffL)
            }
            Wire.SCROLL -> if (d.size < 9) null else Order.Scroll(part(), part(), b.short.toInt(), b.short.toInt())
            else -> null
        }
    }

    /** A key picture as the laptop needs it: the stream's description first. [config] is what the encoder said it is. */
    fun whole(config: ByteArray, d: ByteArray): ByteArray {
        val at = if (d.size > 3 && d[2].toInt() == 1) 3 else 4
        val type = if (d.size > at) d[at].toInt() and 31 else 0
        if (type == 7) return d
        if (type == 9) for (i in at + 1 until d.size - 3) if (d[i].toInt() == 0 && d[i + 1].toInt() == 0) return whole(config, d.copyOfRange(i, d.size))
        return config + d
    }
}

/** How a screen of [sw] by [sh] sits in a picture of [w] by [h]: whole, in the middle, with thin black edges if the shapes differ. */
class Fit(val w: Int, val h: Int, sw: Int, sh: Int) {
    private val scale = min(w.toFloat() / sw, h.toFloat() / sh)
    private val cw = sw * scale / w
    private val ch = sh * scale / h

    /** From a place in the picture to a place on the screen. */
    fun x(p: Float) = ((p - (1 - cw) / 2) / cw).coerceIn(0f, 1f)
    fun y(p: Float) = ((p - (1 - ch) / 2) / ch).coerceIn(0f, 1f)

    companion object {
        /** The best size with sides in steps of [step] and the long one at most [most]: large, and close to the screen's shape. */
        fun of(sw: Int, sh: Int, most: Int, step: Int): Fit {
            val long = max(sw, sh); val short = min(sw, sh)
            val limit = max(step, min(long, most) / step * step)
            val shape = short.toDouble() / long
            var best = limit to step
            var least = Double.MAX_VALUE
            var l = limit
            while (l >= step && l >= limit * .92) {
                val s = max(step, (l * shape / step).roundToInt() * step)
                val cost = abs(s / (l * shape) - 1) + (limit - l) * .1 / limit
                if (cost < least - 1e-9) { least = cost; best = l to s }
                l -= step
            }
            val (a, b) = best
            return if (sw >= sh) Fit(a, b, sw, sh) else Fit(b, a, sw, sh)
        }
    }
}
