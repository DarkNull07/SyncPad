package dev.syncpad.app

import dev.syncpad.app.mirror.Capture
import dev.syncpad.app.mirror.Cast
import dev.syncpad.app.mirror.Fit
import dev.syncpad.app.mirror.Hands
import dev.syncpad.app.mirror.Line
import dev.syncpad.app.mirror.SilenceGate
import dev.syncpad.app.mirror.SoundDesk
import dev.syncpad.app.mirror.SoundWire
import dev.syncpad.app.mirror.Source
import dev.syncpad.app.mirror.Wish
import dev.syncpad.app.net.Link
import dev.syncpad.app.net.Phase
import dev.syncpad.app.net.Wire
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.nio.ByteBuffer
import java.util.concurrent.CopyOnWriteArrayList

/** The phone's sound as far as it goes without a phone: the packets, silence, who may hear it, and when it stops. */
class SoundTest {
    @Test fun packets() {
        assertEquals("150100000007010000008c0a0b", Wire.hex(SoundWire.packet(SoundWire.START, 7, SoundWire.OPUS, 140, byteArrayOf(10, 11))))
        assertEquals("the clock may pass two billion ms", "1502ffffffff02fffffff0", Wire.hex(SoundWire.packet(SoundWire.END, -1, SoundWire.AAC, 0xfffffff0L, ByteArray(0))))
        // What a browser's own encoder writes in front of a packet of 341 bytes, apart from the fill level, which nobody reads.
        assertEquals("fff14c802b9ffc", Wire.hex(SoundWire.adts(ByteArray(341)).copyOf(7)))
        assertEquals(348, SoundWire.adts(ByteArray(341)).size)
    }

    @Test fun silenceIsNotSent() {
        val g = SilenceGate(3)
        val heard = listOf(0, 3, 900, 0, 0, 900, 0, 0, 0, 0, 0, 5).map { g.hear(it) }
        val (S, F, O, L) = listOf(SilenceGate.Now.SHUT, SilenceGate.Now.FIRST, SilenceGate.Now.OPEN, SilenceGate.Now.LAST)
        assertEquals(listOf(S, S, F, O, O, O, O, O, L, S, S, F), heard)
        assertEquals(32768, SilenceGate.peak(shortArrayOf(1, -32768, 5)))
        assertEquals("only as far as it was filled", 1, SilenceGate.peak(shortArrayOf(1, -32768, 5), 1))
    }

    private class Ear : Capture {
        val did = CopyOnWriteArrayList<String>()
        var emit: ((Int, Long, Int, ByteArray) -> Unit)? = null
        var broke: (() -> Unit)? = null
        override fun start(far: Boolean, emit: (Int, Long, Int, ByteArray) -> Unit, broke: () -> Unit) { did += if (far) "start far" else "start"; this.emit = emit; this.broke = broke }
        override fun stop() { did += "stop" }
        fun play(n: Int = 1) = repeat(n) { emit!!(0, 0, SoundWire.OPUS, byteArrayOf(1)) }
    }
    private class Way(override val far: Boolean = false) : SoundDesk.Out {
        val said = ArrayList<String>(); val got = ArrayList<Int>()
        override fun sound(message: ByteArray) { got += ByteBuffer.wrap(message, 2, 4).int }
        override fun say(m: JSONObject) { assertEquals("sound", m.getString("t")); said += m.getString("s") }
    }

    /** Listening begins only when everything is right, and one thing going wrong is enough to end it. */
    @Test fun allOfItIsNeeded() {
        val ear = Ear(); val way = Way(); var asks = 0
        val d = SoundDesk(ear) { asks++ }
        d.allow(true); d.open(way)
        assertTrue("nobody asked", ear.did.isEmpty() && way.said.isEmpty())
        d.asked(true)
        assertEquals(listOf("on"), way.said); assertEquals(listOf("start"), ear.did); assertEquals(0, asks)
        for ((name, set) in listOf<Pair<String, (Boolean) -> Unit>>("lock" to d::lock, "pause" to d::pause, "one app" to d::partial, "not allowed" to { d.allow(!it) })) {
            ear.did.clear(); set(true); assertEquals(name, listOf("stop"), ear.did)
            set(false); assertEquals(name, listOf("stop", "start"), ear.did)
        }
        assertEquals(listOf("on", "partial", "on", "ask", "on"), way.said)
        ear.did.clear(); d.asked(false); assertEquals(listOf("stop"), ear.did); assertEquals("off", way.said.last())
        d.asked(true); d.close(); assertEquals("stop", ear.did.last())
        ear.did.clear(); d.open(Way()); assertTrue("a new channel asks again", ear.did.isEmpty())
    }

    @Test fun askingThePerson() {
        val ear = Ear(); val way = Way(); var asks = 0
        val d = SoundDesk(ear) { asks++ }
        d.open(way); d.asked(true)
        assertEquals(1, asks); assertEquals(listOf("ask"), way.said)
        d.refuse(); assertEquals("denied", way.said.last())
        d.asked(true); assertEquals("asked anew", 2, asks); assertEquals("ask", way.said.last())
        d.refuse(); d.allow(true); assertEquals("changed on the phone", "on", way.said.last()); assertEquals(listOf("start"), ear.did)
        d.asked(true); assertEquals("answered each time", listOf("on", "on"), way.said.takeLast(2)); assertEquals("but not begun twice", listOf("start"), ear.did)
        way.said.clear(); d.refuse(); d.allow(false); assertEquals("switched off on the phone: nobody is asked there", listOf("denied"), way.said); assertEquals("stop", ear.did.last())
        val old = Way(); SoundDesk(null) { fail("an old Android has nothing to ask") }.apply { open(old); allow(true); asked(true) }
        assertEquals(listOf("old"), old.said)
    }

    @Test fun aSlowLineGetsLessAndNothingOld() {
        val ear = Ear(); val way = Way()
        val d = SoundDesk(ear); d.allow(true); d.open(way); d.asked(true)
        ear.play(40)
        assertEquals((1..SoundDesk.NEAR).toList(), way.got); assertEquals(40 - SoundDesk.NEAR, d.dropped)
        d.got(5); ear.play(6)
        assertEquals("the numbers left out show", (41..45).toList(), way.got.takeLast(5)); assertEquals(SoundDesk.NEAR + 5, way.got.size)
        val stale = ear.emit!!
        d.lock(true); d.lock(false); d.got(100)
        val n = way.got.size
        stale(0, 0, 1, ByteArray(1)); assertEquals("an ended capture is not heard", n, way.got.size)
        ear.play(); assertEquals(n + 1, way.got.size)
        val far = Way(far = true); d.open(far); d.asked(true); ear.play(60)
        assertEquals("start far", ear.did.last()); assertEquals((1..SoundDesk.FAR).toList(), far.got)
    }

    @Test fun aBrokenCaptureIsSaidAndCanBeTriedAgain() {
        val ear = Ear(); val way = Way()
        val d = SoundDesk(ear); d.allow(true); d.open(way); d.asked(true)
        val first = ear.broke!!
        first(); assertEquals("error", way.said.last()); assertEquals("stop", ear.did.last())
        d.asked(true); assertEquals("on", way.said.last())
        first(); assertEquals("news of the old one", "on", way.said.last())
    }

    /** Over a real channel, next to the pictures. */
    @Test fun overTheLine() {
        FakeLaptop().use { pc ->
            val link = Link("JUnit", discover = false)
            fun await(what: String, ok: () -> Boolean) { val end = System.currentTimeMillis() + 5000; while (!ok()) { if (System.currentTimeMillis() > end) fail("timed out: $what"); Thread.sleep(10) } }
            val line = object : Line {
                override val turn get() = link.session
                override val via get() = link.status.via
                override val connected get() = link.status.phase == Phase.CONNECTED
                override fun open() = link.openChannel(Wire.MIRROR)
            }
            val picture = object : Source {
                override fun open(wish: Wish) = true
                override val fit = Fit(864, 1920, 1080, 2400)
                override fun begin(out: Source.Out, wish: Wish) {}
                override fun hush() {}
                override fun acked(number: Int) {}
                override fun key() {}
                override fun pause(still: Boolean) {}
                override fun close() {}
            }
            try {
                link.start(pc.laptop); await("connect") { link.status.phase == Phase.CONNECTED }
                assertEquals(1, pc.hellos.last().getInt("sound"))
                val ear = Ear(); val asks = CopyOnWriteArrayList<Int>()
                val desk = SoundDesk(ear) { asks += 1 }
                val cast = Cast(line, picture, Hands({ false }, { null }), Wish(), sound = desk).also { it.start() }
                val v = pc.view(); v.said("mirror")
                v.json("""{"t":"sound","v":true}""")
                assertEquals("ask", v.said("sound").getString("s")); await("asked") { asks.size == 1 }
                desk.allow(true); assertEquals("on", v.said("sound").getString("s"))
                ear.play(SoundDesk.NEAR + 1)
                repeat(SoundDesk.NEAR) { i -> assertEquals(i + 1, ByteBuffer.wrap(v.next("sound") { it[0] == SoundWire.TYPE }, 2, 4).int) }
                v.json("""{"t":"sound","n":${SoundDesk.NEAR}}"""); v.json("""{"t":"pause","v":true}"""); await("paused") { ear.did.last() == "stop" }
                v.json("""{"t":"pause","v":false}"""); await("goes on") { ear.did.last() == "start" }
                ear.play(); assertEquals(SoundDesk.NEAR + 2, ByteBuffer.wrap(v.next("sound") { it[0] == SoundWire.TYPE }, 2, 4).int)
                cast.locked(true); await("locked") { ear.did.last() == "stop" }
                cast.locked(false); await("unlocked") { ear.did.last() == "start" }
                cast.close("user"); assertEquals("stop", ear.did.last())
            } finally { link.stop() }
        }
    }
}
