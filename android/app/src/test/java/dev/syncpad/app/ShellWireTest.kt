package dev.syncpad.app

import dev.syncpad.app.control.PhoneControl
import dev.syncpad.app.control.ShellFinger
import dev.syncpad.app.control.ShellMsg
import dev.syncpad.app.control.ShellQueue
import dev.syncpad.app.control.ShellReason
import dev.syncpad.app.control.ShellWire
import org.junit.Assert.*
import org.junit.Test

class ShellWireTest {
    private fun down(x: Float = .5f, ms: Long = 0) = ShellMsg.Touch(PhoneControl.DOWN, x, .5f, ms)
    private fun move(x: Float, ms: Long = 0) = ShellMsg.Touch(PhoneControl.MOVE, x, .5f, ms)
    private fun up(ms: Long = 0) = ShellMsg.Touch(PhoneControl.UP, .5f, .5f, ms)
    private fun ShellQueue.all() = generateSequence { poll() }.toList()

    @Test fun everyMessageComesBackTheSame() {
        for (m in listOf(ShellMsg.Touch(2, 0f, 1f, 4_294_967_295), ShellMsg.Scroll(.25f, .5f, -120, 37), ShellMsg.Text("héllo 😀\n"),
            ShellMsg.Text(""), ShellMsg.Key("backspace", setOf()), ShellMsg.Key("c", setOf("ctrl", "alt")), ShellMsg.Release, ShellMsg.Ping, ShellMsg.Free(true), ShellMsg.Free(false))
            + ShellWire.NAV.map { ShellMsg.Nav(it) }) assertEquals(m, ShellWire.decode(ShellWire.encode(m)))
    }

    @Test fun nonsenseIsNotRead() {
        for (b in listOf(byteArrayOf(), byteArrayOf(0), byteArrayOf(9), byteArrayOf(1, 0), byteArrayOf(3, 99), byteArrayOf(3, -1),
            byteArrayOf(6, 1), byteArrayOf(8), byteArrayOf(8, 2), byteArrayOf(5, 0), ShellWire.encode(ShellMsg.Touch(7, 0f, 0f, 0)), ShellWire.encode(down()) + 0))
            assertNull(ShellWire.decode(b))
        val wild = ShellWire.decode(ShellWire.encode(ShellMsg.Touch(0, Float.NaN, 9f, 0))) as ShellMsg.Touch
        assertEquals(0f, wild.x); assertEquals(1f, wild.y)
    }

    @Test fun placesStayOnTheScreen() {
        assertEquals(0f, ShellWire.pixel(-1f, 1080)); assertEquals(1079f, ShellWire.pixel(1f, 1080)); assertEquals(540f, ShellWire.pixel(.5f, 1080))
        assertEquals(0f, ShellWire.pixel(.5f, 0))
    }

    @Test fun keysAndText() {
        assertEquals(29, ShellWire.keyCode("a")); assertEquals(54, ShellWire.keyCode("Z")); assertEquals(7, ShellWire.keyCode("0"))
        assertEquals(67, ShellWire.keyCode("backspace")); assertEquals(0, ShellWire.keyCode("power")); assertEquals(0, ShellWire.keyCode(""))
        assertEquals(0x3000, ShellWire.meta(setOf("ctrl"))); assertEquals(0, ShellWire.meta(setOf("other")))
        assertTrue(ShellWire.typeable("Hi there!\n")); assertFalse(ShellWire.typeable("नमस्ते")); assertFalse(ShellWire.typeable("a".repeat(500)))
    }

    @Test fun movesAreMergedWhenBehindButPressesAreKept() {
        val q = ShellQueue()
        q.put(down()); for (i in 1..50) q.put(move(i / 100f)); q.put(up())
        q.put(down()); q.put(move(.9f)); q.put(up())
        assertEquals(listOf(down(), move(.5f), up(), down(), move(.9f), up()), q.all())
    }

    @Test fun wheelTurnsAddUp() {
        val q = ShellQueue()
        q.put(ShellMsg.Scroll(.1f, .1f, 0, 120)); q.put(ShellMsg.Scroll(.2f, .2f, 5, -40))
        assertEquals(listOf(ShellMsg.Scroll(.2f, .2f, 5, 80)), q.all())
    }

    @Test fun aFingerThatIsNotDownDoesNothing() {
        val q = ShellQueue()
        assertFalse(q.put(move(.1f))); assertFalse(q.put(up())); assertTrue(q.all().isEmpty())
    }

    @Test fun lettingGoDropsWhatWaits() {
        val q = ShellQueue()
        q.put(down()); q.put(move(.2f)); q.put(ShellMsg.Text("x")); q.put(ShellMsg.Free(true)); q.put(ShellMsg.Release)
        assertFalse(q.put(move(.3f)))
        assertEquals("Android's setting is not about touching", listOf(ShellMsg.Free(true), ShellMsg.Release), q.all())
    }

    @Test fun aFullQueueStillTakesTheLift() {
        val q = ShellQueue(3)
        q.put(down()); q.put(ShellMsg.Nav("back")); q.put(ShellMsg.Nav("back"))
        assertFalse(q.put(ShellMsg.Nav("back")))
        assertTrue(q.put(up())); assertFalse(q.put(down())); assertFalse(q.put(move(.1f)))
        assertEquals(up(), q.all().last())
    }

    @Test fun flingsKeepTheirSpeed() {
        val f = ShellFinger()
        val size = { 1000 to 2000 }
        val d = f.next(down(ms = 4_294_967_290), 10_000, size).single()
        assertEquals(500f, d.x); assertEquals(1000f, d.y); assertEquals(10_000L, d.at)
        // Three moves arrive together, 30 ms later; the laptop's clock wraps in between.
        assertEquals(listOf(10_010L, 10_020L, 10_030L), listOf(4L, 14L, 24L).map { f.next(move(.6f, it), 10_030, size).single().at })
        // Never in the future, never backwards, never far behind.
        assertEquals(10_031L, f.next(move(.6f, 5000), 10_031, size).single().at)
        assertEquals(10_031L, f.next(move(.6f, 1), 10_040, size).single().at)
        val u = f.next(up(25), 11_000, size).single()
        assertEquals(10_800L, u.at); assertEquals(10_000L, u.downAt)
        assertFalse(f.held); assertTrue(f.lift(12_000).isEmpty()); assertTrue(f.next(move(.1f), 12_000, size).isEmpty())
    }

    @Test fun aHeldFingerIsCancelledWhereItWas() {
        val f = ShellFinger()
        f.next(down(.2f), 100) { 100 to 100 }
        f.next(move(.4f, 5), 105) { error("asked again") }
        val c = f.lift(200).single()
        assertEquals(PhoneControl.CANCEL, c.action); assertEquals(40f, c.x)
        // A second press without a lift ends the first one.
        f.next(down(.2f), 300) { 100 to 100 }
        assertEquals(listOf(PhoneControl.CANCEL, PhoneControl.DOWN), f.next(down(.3f), 400) { 100 to 100 }.map { it.action })
    }

    @Test fun reasons() {
        assertEquals(ShellReason.NEVER, ShellReason.absent(-1, -1, 19, 4))
        assertEquals(ShellReason.RESTARTED, ShellReason.absent(19, 3, 19, 4))
        assertEquals(ShellReason.UPDATED, ShellReason.absent(18, 4, 19, 4))
        assertEquals(ShellReason.STOPPED, ShellReason.absent(19, 4, 19, 4))
    }
}
