package dev.syncpad.app.mirror

import dev.syncpad.app.net.Channel
import org.json.JSONObject
import java.io.EOFException
import java.io.IOException
import java.util.concurrent.Executors
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** What the laptop asked for: the longest side, pictures a second, and whether it is reached over the internet. */
data class Wish(val rid: String = "", val width: Int = 1920, val fps: Int = 60, val far: Boolean = false)

/** Where the pictures come from. Safe from any thread. */
interface Source {
    /** Gets ready, blocking. False: this phone cannot do it. */
    fun open(wish: Wish): Boolean
    /** How the screen sits in the pictures now. */
    val fit: Fit
    /** Starts sending to [out], numbered from 1, with a picture that stands alone. */
    fun begin(out: Out, wish: Wish)
    fun hush()
    fun acked(number: Int)
    fun key()
    fun pause(still: Boolean)
    fun close()

    interface Out {
        fun geometry(w: Int, h: Int)
        fun send(message: ByteArray)
    }
}

/** The way to the laptop, as far as this needs it. */
interface Line {
    /** Another number after every reconnect. */
    val turn: Int
    val via: String
    val connected: Boolean
    fun open(): Channel?
}

/**
 * One shared screen: keeps a channel to the laptop open, hands pictures to it and the laptop's touches
 * to [hands]. A dropped connection is opened again without asking the person again. Pure JVM.
 */
class Cast(
    private val line: Line, private val source: Source, private val hands: Hands,
    @Volatile var wish: Wish,
    private val onLive: (Boolean) -> Unit = {},
    /** Once, when it is over by itself: "user" (the laptop stopped it), "replaced" (it shows something else now) or "error". */
    private val onEnd: (String) -> Unit = {},
    private val patience: Double = 30.0,
    /** The laptop would like to control this phone, but may only look. */
    private val onAsk: () -> Unit = {},
    /** This phone's sound, when the laptop asks for it. */
    private val sound: SoundDesk? = null,
) {
    @Volatile private var over = false
    @Volatile private var moving = false
    @Volatile private var box: Outbox? = null
    /** Kept once it is over, for the goodbye. */
    @Volatile private var last: Outbox? = null
    /** Touches, and the look round once a second. */
    private val hand = Executors.newSingleThreadScheduledExecutor { Thread(it, "syncpad-hands").apply { isDaemon = true } }
    private var worker: Thread? = null
    private var used = ""

    fun start() {
        hand.scheduleWithFixedDelay({ runCatching { look() } }, 1, 1, TimeUnit.SECONDS)
        worker = thread(name = "syncpad-mirror", isDaemon = true) { run() }
    }

    private fun now() = System.nanoTime() / 1e9

    private fun run() {
        try {
            if (!source.open(wish)) return end("error")
            var since = now()
            var ever = false
            var quick = 0
            while (!over) {
                val turn = line.turn
                val via = line.via
                val ch = line.open()
                if (ch == null) {
                    if (now() - since > if (ever) patience else minOf(patience, 10.0)) return end("error")
                    Thread.sleep(400)
                    continue
                }
                if (ch.welcome.optInt("mirror") != 1) { ch.close(); return end("error") }
                ever = true
                moving = false
                val began = now()
                val closed = serve(ch, via)
                if (over) return
                since = now()
                if (moving) continue
                // Closed by the laptop, or did the connection as a whole go away?
                if (closed && !dropped(turn)) return end("replaced")
                quick = if (since - began < 3) quick + 1 else 0
                if (quick > 5) return end("error")
                Thread.sleep(300)
            }
        } catch (_: InterruptedException) {
        } catch (_: Exception) { end("error") }
    }

    private fun dropped(turn: Int): Boolean {
        repeat(12) { if (line.turn != turn || !line.connected) return true; Thread.sleep(100) }
        return false
    }

    /** True if the laptop closed the channel in good order. */
    private fun serve(ch: Channel, via: String): Boolean {
        val out = Outbox(ch, via)
        val f = source.fit
        // The laptop takes each of its numbers once; after that it is a session like one started here.
        val rid = wish.rid.takeIf { it != used }.orEmpty()
        used = wish.rid
        out.said = hands.value()
        out.json(JSONObject().put("t", "mirror").put("rid", rid).put("w", f.w).put("h", f.h).put("control", out.said))
        ch.socket.soTimeout = 0           // the laptop speaks only when it has something to say; the sender notices a dead line
        box = out
        if (over) { ch.close(); return false }
        out.start()
        source.begin(out, wish)
        sound?.open(out)
        if (locked) sayLocked(out, true)
        onLive(true)
        try {
            while (!over) when (val o = MirrorWire.parse(ch.recv())) {
                is Order.Ack -> if (o.number > 0) source.acked(o.number)
                is Order.Touch -> { val s = source.fit; act { if (!locked) hands.touch(o.action, s.x(o.x), s.y(o.y), o.ms) } }
                is Order.Scroll -> { val s = source.fit; act { if (!locked) hands.scroll(s.x(o.x), s.y(o.y), o.dx, o.dy) } }
                is Order.Json -> when (o.m.optString("t")) {
                    "sync" -> source.key()
                    "pause" -> { source.pause(o.m.optBoolean("v")); sound?.pause(o.m.optBoolean("v")) }
                    "sound" -> if (o.m.has("n")) sound?.got(o.m.optInt("n")) else sound?.asked(o.m.optBoolean("v"))
                    "stop" -> { end("user"); return true }
                    "ask" -> onAsk()
                    else -> act { if (!locked) hands.json(o.m) }
                }
                null -> {}
            }
        } catch (_: EOFException) { return true
        } catch (_: IOException) {
        } finally {
            source.hush()
            sound?.close()
            act { hands.release() }
            last = out
            box = null
            if (!over) { out.finish(); ch.close(); onLive(false) }        // else close() says goodbye first
        }
        return false
    }

    private fun act(f: () -> Unit) { runCatching { hand.execute { runCatching(f) } } }

    /** Asked for again while running: the same screen on a new channel. */
    fun again(w: Wish) { wish = w; move() }

    private fun move() { val b = box ?: return; moving = true; b.ch.close() }

    @Volatile private var locked = false

    /** The phone was locked or unlocked. Nobody touches a locked phone from the laptop. */
    fun locked(on: Boolean) = act {
        locked = on
        sound?.lock(on)
        if (on) hands.release()
        box?.let { sayLocked(it, on) }
        if (!on) source.key()
    }

    private fun sayLocked(b: Outbox, on: Boolean) = b.json(JSONObject().put("t", "locked").put("v", on))

    /** Tells the laptop at once if what it may do changed. */
    fun poke() = act { look() }

    private fun look() {
        hands.check()
        val b = box ?: return
        val c = hands.value()
        if (c != b.said) { b.said = c; b.json(JSONObject().put("t", "control").put("v", c)) }
        if (now() - b.lastAt >= 5) source.fit.let { b.send(MirrorWire.alive(it.w, it.h)) }
        // The link found a better way, such as a cable that was plugged in: follow it.
        if (line.connected && line.via.isNotEmpty() && line.via != b.via) move()
    }

    private fun end(why: String) { if (!over) { over = true; onEnd(why) } }

    /** Says goodbye and lets go of everything. Blocks for a moment. */
    fun close(why: String) {
        over = true
        sound?.close()
        val b = box ?: last
        if (b != null) {
            b.json(JSONObject().put("t", "bye").put("why", why))
            b.finish()
            b.join(800)
            b.ch.close()
        }
        worker?.interrupt()
        act { hands.release() }
        hand.shutdown()
        runCatching { hand.awaitTermination(500, TimeUnit.MILLISECONDS) }
    }

    /** Sends in order on its own thread, so a slow network never holds up the encoder. [Flow] keeps it short. */
    private inner class Outbox(val ch: Channel, val via: String) : Source.Out, SoundDesk.Out {
        private val queue = LinkedBlockingQueue<ByteArray>()
        private var tx: Thread? = null
        @Volatile var said = ""
        @Volatile var lastAt = now()

        override fun geometry(w: Int, h: Int) = json(JSONObject().put("t", "geom").put("w", w).put("h", h))
        override fun send(message: ByteArray) { lastAt = now(); queue.add(message) }
        override val far get() = via == "Internet"
        override fun sound(message: ByteArray) { queue.add(message) }
        override fun say(m: JSONObject) = json(m)
        fun json(m: JSONObject) { queue.add(m.toString().toByteArray()) }
        fun finish() { queue.add(END) }
        fun join(ms: Long) { tx?.join(ms) }

        fun start() {
            tx = thread(name = "syncpad-mirror-tx", isDaemon = true) {
                try { while (true) { val m = queue.take(); if (m === END) break; ch.send(m) } }
                catch (_: Exception) { ch.close() }        // the reader finds out
            }
        }
    }

    private companion object { val END = ByteArray(0) }
}
