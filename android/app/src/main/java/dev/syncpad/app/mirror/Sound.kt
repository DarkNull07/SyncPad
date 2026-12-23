package dev.syncpad.app.mirror

import org.json.JSONObject
import java.nio.ByteBuffer
import kotlin.math.abs

/** The sound messages of a screen channel (kind 6, type 0x15). */
object SoundWire {
    const val TYPE: Byte = 0x15
    const val HEAD = 11
    const val RATE = 48_000
    const val OPUS = 1
    const val AAC = 2
    /** The first after silence: nothing before it belongs to it. */
    const val START = 1
    /** Silence from here on. Carries no data. */
    const val END = 2

    fun packet(flags: Int, number: Int, codec: Int, ms: Long, data: ByteArray): ByteArray = ByteBuffer.allocate(HEAD + data.size)
        .put(TYPE).put(flags.toByte()).putInt(number).put(codec.toByte()).putInt(ms.toInt()).put(data).array()

    /** AAC as every decoder takes it without being told anything first: an ADTS header (LC, 48 kHz, stereo) before each packet. */
    fun adts(d: ByteArray): ByteArray {
        val n = d.size + 7
        return byteArrayOf(0xff.toByte(), 0xf1.toByte(), 0x4c, (0x80 or (n shr 11)).toByte(), (n shr 3).toByte(), ((n and 7 shl 5) or 0x1f).toByte(), 0xfc.toByte()) + d
    }
}

/**
 * Nothing is sent while nothing plays: Android then hands out zeros without end. The gate opens with the
 * first sound and closes once it was quiet for [hang] packets, so a pause in speech does not chop it.
 */
class SilenceGate(private val hang: Int = 25) {
    enum class Now { SHUT, FIRST, OPEN, LAST }
    private var open = false
    private var quiet = 0

    fun hear(peak: Int): Now {
        if (peak > QUIET) { quiet = 0; return if (open) Now.OPEN else Now.FIRST.also { open = true } }
        if (!open) return Now.SHUT
        if (++quiet < hang) return Now.OPEN
        open = false
        return Now.LAST
    }

    companion object {
        /** About -78 dB: rounding noise, never something a person hears. */
        const val QUIET = 4
        fun peak(pcm: ShortArray, n: Int = pcm.size): Int { var p = 0; for (i in 0 until n) p = maxOf(p, abs(pcm[i].toInt())); return p }
    }
}

/** Takes what the phone plays. Neither call blocks. */
interface Capture {
    /** Until [stop]. [emit] gets flags, ms since the start, codec and data, on a thread of its own; [broke] says it cannot go on. */
    fun start(far: Boolean, emit: (Int, Long, Int, ByteArray) -> Unit, broke: () -> Unit)
    fun stop()
}

/**
 * Decides when the phone's sound goes to the laptop: only while the laptop asks, the person here allows it, the
 * whole screen is shared, somebody looks and the phone is not locked. Pure JVM, safe from any thread.
 */
class SoundDesk(
    /** Null: this Android cannot do it. */
    private val capture: Capture?,
    /** The laptop asked, and the person here has not allowed it. */
    private val onAsk: () -> Unit = {},
) {
    interface Out {
        val far: Boolean
        fun sound(message: ByteArray)
        fun say(m: JSONObject)
    }

    private var out: Out? = null
    private var asked = false
    private var allowed = false
    private var refused = false
    private var partial = false
    private var paused = false
    private var locked = false
    private var broken = false
    private var said = ""
    private var running = false
    private var turn = 0                       // of the capture; what an older one still says is not heard
    private var number = 0
    private val under = ArrayDeque<Int>()      // sent, and the laptop has not said it got them
    var dropped = 0; private set

    val state: String @Synchronized get() = when {
        !asked -> "off"
        capture == null -> "old"
        !allowed -> if (refused) "denied" else "ask"
        partial -> "partial"
        broken -> "error"
        else -> "on"
    }

    private fun settle() {
        val o = out
        val s = state
        if (o != null && s != said) { said = s; o.say(JSONObject().put("t", "sound").put("s", s)) }
        val want = o != null && s == "on" && !paused && !locked
        if (want == running) return
        running = want
        val mine = ++turn
        if (want) capture!!.start(o!!.far, { flags, ms, codec, data -> emit(mine, flags, ms, codec, data) }, { broke(mine) })
        else capture!!.stop()
    }

    /** A channel to the laptop, which has not asked for anything on it yet. */
    @Synchronized fun open(o: Out) {
        close()
        out = o
        asked = false; refused = false; paused = false; broken = false
        said = "off"; number = 0; dropped = 0
        under.clear()
    }

    @Synchronized fun close() { out = null; settle() }

    fun asked(on: Boolean) {
        val ask = synchronized(this) {
            asked = on; refused = false; broken = false
            if (on) said = ""                  // answered every time
            settle()
            state == "ask"
        }
        if (ask) onAsk()
    }

    @Synchronized fun allow(yes: Boolean) { allowed = yes; if (yes) refused = false; settle() }
    @Synchronized fun refuse() { refused = true; settle() }
    @Synchronized fun partial(on: Boolean) { partial = on; settle() }
    @Synchronized fun pause(on: Boolean) { paused = on; settle() }
    @Synchronized fun lock(on: Boolean) { locked = on; settle() }
    @Synchronized private fun broke(of: Int) { if (of == turn && running) { broken = true; settle() } }

    /** The laptop has this packet and all before it. */
    @Synchronized fun got(n: Int) { while (under.isNotEmpty() && under.first() <= n) under.removeFirst() }

    /** A slow line gets less sound, never older sound. What is left out still takes its number, so the laptop can count it. */
    @Synchronized private fun emit(of: Int, flags: Int, ms: Long, codec: Int, data: ByteArray) {
        val o = out ?: return
        if (of != turn || !running) return
        number++
        if (under.size >= if (o.far) FAR else NEAR) { dropped++; return }
        under.addLast(number)
        o.sound(SoundWire.packet(flags, number, codec, ms, data))
    }

    companion object {
        /** Packets of 20 ms on the way. The laptop answers every fifth. */
        const val NEAR = 15
        const val FAR = 35
    }
}
