package dev.syncpad.control

import org.junit.Assert.*
import org.junit.Test
import kotlin.math.abs
import kotlin.math.hypot

/** A pretend Android: takes one piece at a time and answers when its time is up. */
private class Phone(val turn: Long = 4) : Strokes.Out {
    val s = Strokes(this)
    var now = 1000L
    val sent = ArrayList<Pair<Long, Seg>>()
    var cancelNext = 0                       // cancels that many pieces, as a finger on the glass does
    var refuse = false
    var silent = false
    private var due: Pair<Long, Seg>? = null
    private var wakeAt = -1L
    var down = false; private set
    private var x = 0
    private var y = 0
    var taps = 0; var cancels = 0; var ups = 0
    private var from = 0 to 0

    init { s.screen(1001, 2001, 24, 160f, now) }

    override fun dispatch(s: Seg): Boolean {
        if (refuse) return false
        assertNull("one piece at a time", due)
        assertTrue(s.ms >= 1)
        assertTrue(s.x0 in 0..1000 && s.x1 in 0..1000 && s.y0 in 0..2000 && s.y1 in 0..2000)
        when {
            s.cancel -> { assertTrue(down); assertFalse("must not match, or it goes on", s.x0 == x && s.y0 == y) }
            s.first -> { assertFalse("already down", down); from = s.x0 to s.y0 }
            else -> { assertTrue("no finger to go on with", down); assertEquals("starts where the last ended", x to y, s.x0 to s.y0) }
        }
        sent.add(now to s)
        x = s.x1; y = s.y1; down = true
        if (!silent) due = now + s.delay + s.ms + turn to s
        return true
    }
    override fun wake(inMs: Long) { wakeAt = now + inMs }

    fun run(ms: Long) {
        val end = now + ms
        while (now < end) {
            now++
            due?.takeIf { now >= it.first }?.let { (_, g) ->
                due = null
                val bad = g.cancel || cancelNext > 0
                if (!g.cancel && cancelNext > 0) cancelNext--
                if (bad) { down = false; cancels++ }
                else if (g.last) { down = false; ups++; if (hypot((g.x1 - from.first).toDouble(), (g.y1 - from.second).toDouble()) < 24) taps++ }
                s.done(g.id, !bad, now)
            }
            if (wakeAt in 0..now) { wakeAt = -1; s.tick(now) }
        }
    }
    fun touch(a: Int, x: Int, y: Int, ms: Long = now) = s.touch(a, x / 1000f, y / 2000f, ms, now)
    val segs get() = sent.map { it.second }
}

class StrokesTest {
    @Test fun tapThatArrivesTogetherIsOneShortStroke() {
        val p = Phone(); p.silent = true
        // A piece is under way, so down and up wait together.
        p.touch(0, 10, 10); val id = p.segs[0].id
        p.touch(2, 10, 10, p.now + 40); p.touch(0, 500, 600, p.now + 400); p.touch(2, 500, 600, p.now + 480)
        p.silent = false
        p.s.done(id, true, p.now); p.run(600)
        val tap = p.segs.last()
        assertTrue(tap.first && tap.last); assertEquals(80, tap.ms); assertEquals(500 to 600, tap.x1 to tap.y1)
        assertEquals(3, p.segs.size); assertFalse(p.down)
    }

    @Test fun clickIsPressedAtOnceAndLongEnough() {
        val p = Phone()
        p.touch(0, 300, 300); assertEquals(1, p.segs.size); assertTrue(p.segs[0].first); assertFalse(p.segs[0].last)
        p.run(2); p.touch(2, 300, 300); p.run(100)
        assertEquals(1, p.taps); assertFalse(p.down)
        assertTrue(p.sent.last().first + p.segs.last().ms - p.sent[0].first >= 28)
    }

    @Test fun doubleClickKeepsItsPause() {
        val p = Phone()
        p.touch(0, 300, 300); p.run(3); p.touch(2, 300, 300, p.now + 60); p.touch(0, 300, 300, p.now + 160); p.touch(2, 300, 300, p.now + 220)
        p.run(400)
        assertEquals(2, p.taps)
        val second = p.segs.last { it.first }
        assertTrue(second.delay in 40..50)
    }

    @Test fun holdingStillStaysDownWithNothingToSend() {
        val p = Phone()
        p.touch(0, 300, 300); p.run(900)
        assertTrue(p.down); assertEquals(1, p.segs.size)
        p.touch(2, 300, 300); p.run(50)
        assertFalse(p.down); assertEquals(2, p.segs.size)
    }

    @Test fun dragGoesToTheNewestPlaceOnly() {
        val p = Phone(turn = 10)
        p.touch(0, 100, 500)
        for (i in 1..50) { p.run(4); p.touch(1, 100 + i * 10, 500) }
        p.run(100)
        assertEquals(600, p.segs.last().x1)
        assertTrue("merged: ${p.segs.size}", p.segs.size < 15)
        assertTrue(p.segs.drop(1).all { it.ms in 16..30 })
        assertTrue(p.down)
    }

    @Test fun quickReleaseKeepsItsSpeed() {
        val p = Phone()
        p.touch(0, 500, 1800)
        for (i in 1..12) { p.run(8); p.touch(1, 500, 1800 - i * 24) }           // 3 px per ms
        p.touch(2, 500, 1800 - 12 * 24); p.run(200)
        val last = p.sent.last(); val before = p.sent[p.sent.size - 2]
        assertTrue(last.second.last); assertEquals(1512, last.second.y1)
        assertTrue("no rest before the end", last.first - (before.first + before.second.ms) < 40 && last.second.ms <= 24)
        val far = abs(last.second.y1 - last.second.y0)
        if (far > 12) assertEquals(3.0, far.toDouble() / last.second.ms, 1.5)
        assertEquals(1, p.ups); assertEquals(0, p.taps)
    }

    @Test fun releaseAfterARestDoesNotFling() {
        val p = Phone()
        p.touch(0, 500, 1800)
        for (i in 1..10) { p.run(8); p.touch(1, 500, 1800 - i * 30) }
        val t = p.now
        // The up comes at once, but the laptop says the finger rested for 200 ms.
        p.touch(2, 500, 1500, t + 200); p.run(300)
        val last = p.segs.last()
        assertTrue(last.last); assertEquals(last.y0, last.y1); assertTrue("rests ${last.ms}", last.ms >= 40)
        assertEquals(1500, last.y1)
    }

    @Test fun wholeSwipeInOneGo() {
        val p = Phone(); val t = p.now
        p.silent = true; p.touch(0, 10, 10); val id = p.segs[0].id; p.touch(3, 10, 10)
        p.touch(0, 500, 1500, t + 100); p.touch(1, 500, 1000, t + 180); p.touch(2, 500, 700, t + 200)
        p.silent = false; p.s.done(id, true, p.now); p.run(400)
        val g = p.segs.last()
        assertTrue(g.first && g.last); assertEquals(100, g.ms); assertEquals(700, g.y1)
    }

    @Test fun cancelLeavesNoTap() {
        val p = Phone()
        p.touch(0, 300, 300); p.run(30); p.touch(3, 300, 300); p.run(50)
        assertTrue(p.segs.last().cancel); assertFalse(p.down); assertEquals(0, p.ups)
        p.touch(0, 400, 400); p.run(50); p.touch(2, 400, 400); p.run(50)
        assertEquals(1, p.taps)
    }

    @Test fun releaseLetsGo() {
        val p = Phone()
        p.touch(0, 300, 300); p.run(30); p.touch(1, 400, 400); p.s.release(p.now); p.run(60)
        assertFalse(p.down); assertEquals(0, p.ups)
        val n = p.segs.size
        p.touch(1, 500, 500); p.touch(2, 500, 500); p.run(50)
        assertEquals("a move without a down does nothing", n, p.segs.size)
        p.s.release(p.now); p.run(50); assertEquals(n, p.segs.size)
    }

    @Test fun dragGoesOnAfterAndroidCancelledIt() {
        val p = Phone()
        p.touch(0, 100, 500); p.run(10)
        p.cancelNext = 1
        p.touch(1, 200, 500); p.run(30); assertFalse(p.down)
        p.touch(1, 260, 500); p.run(20); assertFalse("the person's own finger goes first", p.down)
        p.run(300); p.touch(1, 320, 500); p.run(30)
        assertTrue(p.down); assertEquals(260 to 320, p.segs.last().let { it.x0 to it.x1 })
        p.touch(2, 320, 500); p.run(60); assertFalse(p.down)
    }

    @Test fun cancelledTapIsNotRepeated() {
        val p = Phone(); p.cancelNext = 1
        p.touch(0, 100, 500); p.run(400); p.touch(1, 101, 500); p.touch(2, 101, 500); p.run(100)
        assertEquals(1, p.segs.size)
        p.touch(0, 100, 500); p.run(50); p.touch(2, 100, 500); p.run(50); assertEquals(1, p.taps)
    }

    @Test fun refusedAndLostAnswersDoNotBlock() {
        val p = Phone(); p.refuse = true
        p.touch(0, 100, 500); p.touch(2, 100, 500); p.refuse = false
        p.touch(0, 100, 500); p.run(50); p.touch(2, 100, 500); p.run(50); assertEquals(1, p.taps)
        p.silent = true; p.touch(0, 100, 500); p.touch(2, 100, 500); p.run(1200)
        val n = p.segs.size
        p.silent = false
        assertEquals(n, p.segs.size)
    }

    @Test fun turningThePhoneLetsGo() {
        val p = Phone()
        p.touch(0, 300, 300); p.run(30); p.s.screen(2001, 1001, 24, 160f, p.now); p.run(30)
        assertFalse(p.down); assertEquals(1, p.cancels)
    }

    @Test fun wheelMovesOneNotchWithoutTapOrFling() {
        val p = Phone()
        p.s.scroll(.5f, .5f, 0, 120, p.now); p.run(600)
        assertFalse(p.down); assertEquals(0, p.ups); assertEquals(1, p.cancels)
        val moves = p.segs.filter { !it.cancel }
        assertTrue(moves.all { it.y1 > it.y0 && it.x0 == it.x1 })                  // towards the top: the finger goes down
        assertEquals(160 + 25, moves.last().y1 - moves[0].y0)
        assertTrue(p.sent.last().first - p.sent[p.sent.size - 2].first >= 70)      // still before it lets go
    }

    @Test fun wheelMergesAndTurnsRound() {
        val p = Phone()
        repeat(5) { p.s.scroll(.5f, .5f, 0, 60, p.now); p.run(10) }
        assertEquals(1, p.segs.count { it.first })
        p.s.scroll(.5f, .5f, 0, -120, p.now); p.run(25)
        assertTrue(p.segs.last().y1 < p.segs.last().y0)
        p.run(500); assertFalse(p.down)
    }

    @Test fun longScrollLiftsAtTheEdgeAndGoesOn() {
        val p = Phone()
        p.s.scroll(.5f, .95f, 0, 120 * 12, p.now); p.run(3000)
        assertTrue(p.segs.count { it.first } >= 2); assertEquals(0, p.ups); assertFalse(p.down)
        val moved = p.segs.filter { !it.cancel }.sumOf { it.y1 - it.y0 } - 25 * p.segs.count { it.first }
        assertEquals(160 * 12, moved)
        assertTrue(p.segs.all { it.y0 in 160..1840 })
    }

    @Test fun sidewaysWheelAndShakyHand() {
        val p = Phone()
        p.s.scroll(.5f, .5f, 120, 10, p.now); p.run(500)
        assertTrue(p.segs.filter { !it.cancel }.all { it.x1 < it.x0 && it.y0 == it.y1 })
        assertEquals(1, p.segs.count { it.first })
    }

    @Test fun tinyWheelStepsAddUp() {
        val p = Phone()
        repeat(120) { p.s.scroll(.5f, .5f, 0, 1, p.now); p.run(5) }
        p.run(500)
        assertEquals(160.0, (p.segs.filter { !it.cancel }.sumOf { it.y1 - it.y0 } - 25 * p.segs.count { it.first }).toDouble(), 2.0)
    }

    @Test fun clickDuringAScrollComesAfterIt() {
        val p = Phone()
        p.s.scroll(.5f, .5f, 0, 240, p.now); p.run(20)
        p.touch(0, 200, 200); p.run(60); p.touch(2, 200, 200); p.run(100)
        assertEquals(1, p.taps); assertEquals(1, p.cancels); assertFalse(p.down)
        p.touch(0, 200, 200); p.run(10); p.s.scroll(.5f, .5f, 0, 240, p.now); p.run(50)
        assertEquals("no wheel while a finger is down", 200, p.segs.last().x1)
    }
}
