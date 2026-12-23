package dev.syncpad.app

import dev.syncpad.app.control.PhoneControl
import dev.syncpad.app.mirror.Cast
import dev.syncpad.app.mirror.Fit
import dev.syncpad.app.mirror.Flow
import dev.syncpad.app.mirror.Hands
import dev.syncpad.app.mirror.Heat
import dev.syncpad.app.mirror.Line
import dev.syncpad.app.mirror.MirrorWire
import dev.syncpad.app.mirror.Order
import dev.syncpad.app.mirror.Side
import dev.syncpad.app.mirror.Source
import dev.syncpad.app.mirror.Wish
import dev.syncpad.app.net.Channel
import dev.syncpad.app.net.Link
import dev.syncpad.app.net.Phase
import dev.syncpad.app.net.Wire
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Test
import java.nio.ByteBuffer
import java.util.concurrent.CopyOnWriteArrayList

class FakeControl(override val kind: String = "addon") : PhoneControl {
    @Volatile override var ready = true
    val did = CopyOnWriteArrayList<String>()
    override fun touch(action: Int, x: Float, y: Float, ms: Long) { did += "touch $action %.2f %.2f $ms".format(java.util.Locale.US, x, y) }
    override fun scroll(x: Float, y: Float, dx: Int, dy: Int) { did += "scroll $dx $dy" }
    override fun nav(action: String): Boolean { did += "nav $action"; return true }
    override fun text(s: String): Boolean { did += "text $s"; return true }
    override fun key(name: String, mods: Set<String>): Boolean { did += "key $name $mods"; return true }
    override fun release() { did += "release" }
}

/** Everything about sharing the screen that does not need a phone: the messages, the pace, who may touch, and a whole session. */
class MirrorTest {
    // ---- pace
    private var t = 0.0
    private fun flow(rate: Int, top: Int = Flow.HIGH) = Flow(rate, 60, top) { t }

    /** A line that carries [bps] with [delay] each way there and back; returns the rate after [seconds]. */
    private fun run(f: Flow, bps: Double, delay: Double, seconds: Double): Double {
        val end = t + seconds
        val due = ArrayDeque<Pair<Double, Int>>()
        var free = t
        var n = f.hashCode() and 0xffff
        while (t < end) {
            while (due.isNotEmpty() && due.first().first <= t) f.acked(due.removeFirst().second)
            f.judge()
            if (f.clear()) {
                val size = (f.rate / 60 / 8).toInt()
                f.sent(++n, size)
                free = maxOf(free, t) + size * 8 / bps
                due.addLast(free + delay to n)
            }
            t += 1 / 60.0
        }
        return f.rate
    }

    @Test fun rateGrowsWhileThereIsRoom() {
        val f = flow(2_000_000, top = 8_000_000)
        assertEquals(8_000_000.0, run(f, 100e6, .02, 12.0), 1.0)
    }

    /** Seen on a phone: one stall, then 1920, 1280, 960 and back for 17 seconds, since every new size makes pictures late again. */
    @Test fun aStallDoesNotMakeTheSizeJumpAbout() {
        val f = flow(10_000_000, top = 20_000_000)
        val side = Side { t }
        val sizes = mutableListOf(side.pick(f.rate, 1920))
        val due = ArrayDeque<Pair<Double, Int>>()
        var n = 0
        var stall = 0.0
        while (t < 40) {
            if (t in 5.0..5.01 || t in 20.0..20.01) stall = t + .8                // the laptop is busy for a moment
            while (due.isNotEmpty() && due.first().first <= t) f.acked(due.removeFirst().second)
            f.judge()
            val s = side.pick(f.rate, 1920)
            if (s != sizes.last()) { sizes += s; f.restart(); due.clear(); stall = t + .3 }     // the new decoder over there
            if (f.clear()) { f.sent(++n, (f.rate / 60 / 8 * .6).toInt()); due.addLast(maxOf(t + .02, stall) to n) }
            t += 1 / 60.0
        }
        assertEquals("sizes $sizes", listOf(1920), sizes)
        assertTrue("rate is ${f.rate}", f.rate > 5_000_000)
    }

    @Test fun aSlowLineStillGetsASmallerPicture() {
        val f = flow(2_500_000)
        val side = Side { t }
        assertEquals(1920, side.pick(f.rate, 1920))
        val end = t + 12
        while (t < end) { run(f, 350e3, .05, .1); side.pick(f.rate, 1920) }
        assertTrue("rate is ${f.rate}", side.pick(f.rate, 1920) <= 1280)
    }

    @Test fun aNewSizeIsTakenAtOnceWhenTheLaptopAsks() {
        val side = Side { t }
        assertEquals(1920, side.pick(5e6, 1920))
        assertEquals(1280, side.pick(5e6, 1280))
        assertEquals(1920, side.pick(5e6, 1920))
        assertEquals("a dip", 1920, side.pick(5e5, 1920))
        t += 1.0
        assertEquals(1920, side.pick(5e5, 1920))
        t += 1.0
        assertEquals("not a dip", 1280, side.pick(5e5, 1920))
    }

    @Test fun aNewEncoderIsNotASlowLine() {
        val f = flow(8_000_000)
        run(f, 100e6, .02, 3.0)
        val before = f.rate
        f.restart()
        f.sent(70_000, 60_000)
        repeat(20) { t += .02; f.judge() }
        f.acked(70_000)
        repeat(20) { t += .02; f.judge() }
        assertTrue("rate went from $before to ${f.rate}", f.rate >= before)
    }

    @Test fun rateFallsToWhatGetsThrough() {
        val f = flow(12_000_000)
        val r = run(f, 3e6, .03, 10.0)
        assertTrue("rate is $r", r in 1_000_000.0..5_000_000.0)
    }

    @Test fun nothingNewWhileTooMuchIsUnderWay() {
        val f = flow(5_000_000)
        assertTrue(f.clear())
        var n = 0
        while (f.clear() && n < 100) f.sent(++n, 1000)
        assertEquals("2 plus a tenth of a second's worth", 8, n)
        f.acked(n)
        assertTrue("one acknowledgement covers all before it", f.clear() && f.underWay == 0)
        f.sent(++n, 1000); t += 1
        assertFalse("an old one that is still out", f.clear())
        f.forget()
        assertTrue(f.clear())
    }

    @Test fun aPoorLinkGetsASmallerPictureAndNoFlicker() {
        assertEquals(1920, Flow.fitting(5e6, 1920))
        assertEquals(1280, Flow.fitting(8e5, 1920))
        assertEquals(960, Flow.fitting(3e5, 1920))
        assertEquals("not back up at once", 1280, Flow.fitting(1e6, 1920, 1280))
        assertEquals(1920, Flow.fitting(1.4e6, 1920, 1280))
        assertEquals(800, Flow.fitting(3e5, 800))
    }

    @Test fun heatEasesAtOnceAndComesBackSlowly() {
        val h = Heat(30.0) { t }
        assertFalse(h.feel(1)); assertEquals(60, h.fps(60)); assertEquals(1920, h.side(1920))
        assertTrue(h.feel(2)); assertEquals(30, h.fps(60)); assertEquals(1920, h.side(1920))
        assertTrue(h.feel(4)); assertEquals(30, h.fps(60)); assertEquals(1280, h.side(1920))
        assertFalse(h.feel(0)); t += 20; assertFalse(h.feel(0))
        assertFalse("hot again: the wait starts over", h.feel(3)); t += 20; assertFalse(h.feel(0)); t += 29; assertFalse(h.feel(0))
        t += 2; assertTrue(h.feel(0)); assertEquals("one step", 1920, h.side(1920)); assertEquals(30, h.fps(60))
        assertFalse(h.feel(0)); t += 31; assertTrue(h.feel(0)); assertEquals(60, h.fps(60))
    }

    // ---- messages
    @Test fun pictureMessage() {
        val m = MirrorWire.picture(7, true, 864, 1920, byteArrayOf(1, 2, 3))
        assertEquals("110100000007ffffffff0360078001010203", Wire.hex(m))
        assertEquals("110800000000ffffffff0360078001", Wire.hex(MirrorWire.alive(864, 1920)))
    }

    @Test fun ordersFromTheLaptop() {
        assertEquals(Order.Ack(9), MirrorWire.parse(Wire.unhex("1200000009")))
        assertEquals(Order.Touch(1, 0f, 1f, 4294967295L), MirrorWire.parse(Wire.unhex("13010000ffffffffffff")))
        val s = MirrorWire.parse(Wire.unhex("140000ffffff880078")) as Order.Scroll
        assertEquals(-120 to 120, s.dx to s.dy)
        assertEquals("nav", (MirrorWire.parse("""{"t":"nav","a":"home"}""".toByteArray()) as Order.Json).m.getString("t"))
        listOf("", "12", "1301", "13090000ffffffffffff", "14000000", "7b7b", "55").forEach { assertNull(it, MirrorWire.parse(Wire.unhex(it))) }
    }

    @Test fun keyPicturesStartWithTheirDescription() {
        val sps = Wire.unhex("0000000167aa"); val pps = Wire.unhex("0000000168bb"); val key = Wire.unhex("0000000165cc")
        assertArrayEquals(sps + pps + key, MirrorWire.whole(sps + pps, key))
        assertArrayEquals(sps + pps + key, MirrorWire.whole(sps + pps, sps + pps + key))
        assertArrayEquals("a delimiter in front is dropped", sps + pps + key, MirrorWire.whole(sps + pps, Wire.unhex("0000000109f0") + sps + pps + key))
        assertArrayEquals(sps + pps + Wire.unhex("00000165cc"), MirrorWire.whole(sps + pps, Wire.unhex("00000165cc")))
    }

    @Test fun pictureSizes() {
        Fit.of(1080, 2400, 1920, 16).let { assertEquals(864 to 1920, it.w to it.h); assertEquals(.25f, it.x(.25f), .001f) }
        Fit.of(2400, 1080, 1920, 16).let { assertEquals(1920 to 864, it.w to it.h) }
        for ((w, h) in listOf(1080 to 2340, 1440 to 3200, 1080 to 2412, 720 to 1600, 1812 to 2176)) for (step in listOf(8, 16)) {
            val f = Fit.of(w, h, 1920, step)
            assertTrue("$w x $h gives ${f.w} x ${f.h}", f.w % step == 0 && f.h % step == 0 && f.h <= 1920 && f.h >= minOf(h, 1920) * .9)
            assertEquals("$w x $h gives ${f.w} x ${f.h}", w.toDouble() / h, f.w.toDouble() / f.h, .008)
            assertEquals(.5f, f.x(.5f), .001f); assertEquals(0f, f.y(0f), .001f); assertEquals(1f, f.y(1f), .001f)
        }
        val edge = Fit(100, 100, 50, 100)            // black on both sides
        assertEquals(0f, edge.x(.25f), .001f); assertEquals(1f, edge.x(.75f), .001f); assertEquals(0f, edge.x(.1f), 0f); assertEquals(.3f, edge.y(.3f), .001f)
    }

    // ---- who may touch
    @Test fun nothingPassesWhileTheSwitchIsOff() {
        var on = false
        val c = FakeControl()
        val h = Hands({ on }, { c.takeIf { it.ready } })
        fun all() { h.touch(0, .5f, .5f, 1); h.scroll(0f, 0f, 0, 120); listOf("""{"t":"nav","a":"home"}""", """{"t":"text","s":"x"}""", """{"t":"key","k":"enter"}""").forEach { h.json(JSONObject(it)) } }
        assertEquals("off", h.value())
        all()
        assertTrue(c.did.isEmpty())
        on = true
        assertEquals("addon", h.value())
        h.touch(1, .5f, .5f, 1)
        assertTrue("a move without its start", c.did.isEmpty())
        all()
        assertEquals(listOf("touch 0 0.50 0.50 1", "scroll 0 120", "nav home", "text x", "key enter []"), c.did.toList())
        on = false
        h.check()
        assertEquals("let go at once", "release", c.did.last())
        val n = c.did.size
        all(); h.touch(2, .5f, .5f, 2)
        assertEquals(n, c.did.size)
        on = true; c.ready = false
        assertEquals("none", h.value())
        all()
        assertEquals(n, c.did.size)
    }

    /** A lock nobody announced: nothing begins any more, and what is held is let go. */
    @Test fun nothingBeginsWhileLocked() {
        var locked = false
        val c = FakeControl()
        val h = Hands({ true }, { c }, { locked })
        h.touch(0, .5f, .5f, 1); locked = true
        h.check(); assertEquals("release", c.did.last())
        c.did.clear()
        h.touch(1, .5f, .5f, 2); h.touch(2, .5f, .5f, 3); h.touch(0, .5f, .5f, 4); h.scroll(0f, 0f, 0, 120); h.json(JSONObject("""{"t":"text","s":"1234"}"""))
        assertTrue("${c.did}", c.did.all { it == "release" }); assertEquals("not the switch", "addon", h.value())
        locked = false; h.touch(0, .5f, .5f, 5); assertEquals("touch 0 0.50 0.50 5", c.did.last())
    }

    @Test fun onlyKnownKeysAndActions() {
        val c = FakeControl("shell")
        val h = Hands({ true }, { c })
        listOf("""{"t":"nav","a":"reboot"}""", """{"t":"key","k":"power"}""", """{"t":"text","s":""}""", """{"t":"what"}""").forEach { h.json(JSONObject(it)) }
        assertTrue(c.did.isEmpty())
        h.json(JSONObject("""{"t":"key","k":"c","m":["ctrl","win"]}"""))
        assertEquals(listOf("key c [ctrl]"), c.did.toList())
    }

    // ---- a whole session, over the real channel
    private class Pictures : Source {
        override var fit = Fit(864, 1920, 1080, 2400)
        @Volatile var out: Source.Out? = null
        val did = CopyOnWriteArrayList<String>()
        private var n = 0
        override fun open(wish: Wish) = true
        override fun begin(out: Source.Out, wish: Wish) { n = 0; this.out = out; out.geometry(fit.w, fit.h); picture(true) }
        fun picture(key: Boolean = false) { out!!.send(MirrorWire.picture(++n, key, fit.w, fit.h, ByteArray(50))) }
        override fun hush() { did += "hush"; out = null }
        override fun acked(number: Int) { did += "ack $number" }
        override fun key() { did += "key" }
        override fun pause(still: Boolean) { did += "pause $still" }
        override fun close() {}
    }

    private val laptop = FakeLaptop()
    private val link = Link("JUnit", discover = false)
    private val line = object : Line {
        override val turn get() = link.session
        override val via get() = link.status.via
        override val connected get() = link.status.phase == Phase.CONNECTED
        override fun open(): Channel? = link.openChannel(Wire.MIRROR)
    }
    @After fun down() { link.stop(); laptop.close() }

    private fun await(what: String, ms: Long = 5000, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + ms
        while (!ok()) { if (System.currentTimeMillis() > end) fail("timed out: $what"); Thread.sleep(10) }
    }

    private fun video(d: ByteArray) = d[0] == Wire.VIDEO

    @Test fun session() {
        link.start(laptop.laptop)
        await("connect") { link.status.phase == Phase.CONNECTED }
        assertEquals(1, laptop.hellos.last().getInt("mirror"))
        var on = false
        val c = FakeControl(); val p = Pictures(); val ends = CopyOnWriteArrayList<String>()
        val cast = Cast(line, p, Hands({ on }, { c }), Wish("0a0b0c0d"), onEnd = { ends += it }, onAsk = { ends += "asked" }).also { it.start() }
        val v = laptop.view()
        val first = JSONObject(String(v.got.take()))
        assertEquals(listOf("mirror", "0a0b0c0d", 864, 1920, "off"), listOf("t", "rid", "w", "h", "control").map { first.get(it) })
        assertEquals("geom", JSONObject(String(v.got.take())).getString("t"))
        v.got.take().let { assertTrue(video(it)); assertEquals(1, it[1].toInt()); assertEquals(1, ByteBuffer.wrap(it, 2, 4).int) }

        val touch = Wire.unhex("13007fffffff00000005")
        v.ch.send(touch); v.ch.send(Wire.unhex("1200000001")); v.json("""{"t":"sync"}"""); v.json("""{"t":"pause","v":true}""")
        await("orders") { "pause true" in p.did }
        assertTrue("ack 1" in p.did && "key" in p.did); assertTrue("the switch is off", c.did.isEmpty())
        v.json("""{"t":"ask"}"""); await("asked for control") { ends.remove("asked") }
        on = true; cast.poke()
        assertEquals("addon", v.said("control").getString("v"))
        v.ch.send(touch)
        await("touch") { c.did.isNotEmpty() }
        assertEquals("touch 0 0.50 1.00 5", c.did.first())
        cast.locked(true)
        assertTrue(v.said("locked").getBoolean("v")); await("lifted for the lock") { c.did.last() == "release" }
        val before = c.did.size
        v.ch.send(touch); v.json("""{"t":"nav","a":"home"}"""); v.json("""{"t":"ask"}"""); await("read") { ends.remove("asked") }
        assertEquals("a locked phone is not touched", before, c.did.size)
        cast.locked(false); assertFalse(v.said("locked").getBoolean("v"))
        v.ch.send(touch); await("touch again") { c.did.size > before }
        assertEquals("nothing changes, but it is there", 8, v.next("alive", 8000, ::video)[1].toInt())

        // The way there breaks with a finger down: the finger is lifted and the phone comes back, with a number that is used up.
        laptop.control!!.close(); v.ch.close()
        val again = laptop.view(10_000)
        await("let go") { c.did.last() == "release" }
        assertEquals("", again.said("mirror").getString("rid"))
        assertEquals("starts over", 1, ByteBuffer.wrap(again.next("picture", want = ::video), 2, 4).int)
        assertTrue(ends.isEmpty())

        // Asked for again while it runs: the same screen, without asking the person.
        cast.again(Wish("11111111"))
        val third = laptop.view()
        assertEquals("11111111", third.said("mirror").getString("rid"))
        cast.close("locked")
        assertEquals("locked", third.said("bye").getString("why"))
        await("closed") { third.ended }
        assertTrue(ends.isEmpty())
        assertNull(laptop.views.poll())
    }

    private fun cast(ends: MutableList<String>): Cast {
        link.start(laptop.laptop)
        await("connect") { link.status.phase == Phase.CONNECTED }
        return Cast(line, Pictures(), Hands({ false }, { null }), Wish(), onEnd = { ends += it }).also { it.start() }
    }

    @Test fun theLaptopStopsIt() {
        val ends = CopyOnWriteArrayList<String>()
        cast(ends)
        laptop.view().json("""{"t":"stop"}""")
        await("over") { ends.isNotEmpty() }
        assertEquals(listOf("user"), ends.toList())
    }

    /** Closed without a word while the link is fine: something else took its place, and the two must not fight. */
    @Test fun replacedIsNotOpenedAgain() {
        val ends = CopyOnWriteArrayList<String>()
        cast(ends)
        laptop.view().let { it.said("mirror"); it.ch.close() }
        await("over") { ends.isNotEmpty() }
        assertEquals(listOf("replaced"), ends.toList())
        assertNull(laptop.views.poll())
    }

    @Test fun anOldLaptopAppEndsIt() {
        laptop.knowsMirror = false
        val ends = CopyOnWriteArrayList<String>()
        cast(ends)
        await("over") { ends.isNotEmpty() }
        assertEquals(listOf("error"), ends.toList())
    }
}
