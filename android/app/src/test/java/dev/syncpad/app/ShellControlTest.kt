package dev.syncpad.app

import android.os.Binder
import android.os.Bundle
import android.os.Parcel
import dev.syncpad.app.control.PhoneControl
import dev.syncpad.app.control.ShellControl
import dev.syncpad.app.control.ShellDoor
import dev.syncpad.app.control.ShellMsg
import dev.syncpad.app.control.ShellReason
import dev.syncpad.app.control.ShellWire
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowBinder
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/** The app's side with a helper that only writes down what it is asked. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class ShellControlTest {
    private class Helper : Binder() {
        val got = LinkedBlockingQueue<ShellMsg>()
        @Volatile var answer = ShellWire.OK
        override fun onTransact(code: Int, data: Parcel, reply: Parcel?, flags: Int): Boolean {
            data.enforceInterface(ShellWire.INTERFACE)
            val m = ShellWire.decode(data.createByteArray()!!)!!
            reply!!.writeInt(answer); reply.writeString("no")
            got.put(m)
            return true
        }
        fun next() = got.poll(3, TimeUnit.SECONDS)
    }

    private val ctx = RuntimeEnvironment.getApplication()
    private val door = Robolectric.setupContentProvider(ShellDoor::class.java)
    private val version get() = ctx.packageManager.getPackageInfo(ctx.packageName, 0).longVersionCode

    private fun offer(h: Helper, v: Long = version, uid: Int = 2000): Bundle? {
        ShadowBinder.setCallingUid(uid)
        try {
            return door.call(ShellWire.OFFER, null, Bundle().apply { putBinder(ShellWire.HELPER, h); putLong(ShellWire.VERSION, v) })
        } finally { ShadowBinder.reset() }
    }

    private fun until(what: () -> Boolean) {
        val end = System.nanoTime() + 3_000_000_000
        while (!what() && System.nanoTime() < end) Thread.sleep(5)
        assertTrue(what())
    }

    @Test fun onlyTheShellMayOfferAndItsHelperIsUsed() {
        val c = ShellControl(ctx)
        val h = Helper()
        assertTrue(runCatching { offer(h, uid = 10_123) }.exceptionOrNull() is SecurityException)
        assertFalse(c.ready); assertFalse(c.nav("back"))

        assertNull(offer(h, version + 1)?.takeIf { c.ready })
        assertEquals(ShellReason.OLD, c.reason); assertFalse(c.text("x"))

        assertNotNull(offer(h)!!.getBinder(ShellWire.APP))
        assertTrue(c.ready); assertEquals("", c.reason)
        c.touch(PhoneControl.DOWN, .5f, .5f, 7)
        assertEquals(ShellMsg.Touch(PhoneControl.DOWN, .5f, .5f, 7), h.next())
        assertTrue(c.nav("home")); assertEquals(ShellMsg.Nav("home"), h.next())
        assertFalse(c.nav("reboot")); assertFalse(c.key("power", setOf()))
        assertTrue(c.key("a", setOf("ctrl"))); assertEquals(ShellMsg.Key("a", setOf("ctrl")), h.next())
        c.release(); assertEquals(ShellMsg.Release, h.next())

        // Whether Android asks before showing the screen: said once to a helper, again when it is wanted otherwise.
        val seen = java.util.concurrent.atomic.AtomicInteger(); c.onChange = { seen.incrementAndGet() }
        assertTrue(c.free(true)); assertTrue(c.free(true)); assertEquals(ShellMsg.Free(true), h.next())
        until { seen.get() == 1 }
        assertTrue(c.free(false)); assertEquals(ShellMsg.Free(false), h.next())

        until { !c.freeing }; assertEquals("no", c.freeWhy)          // what this helper always says
        h.answer = ShellWire.FAILED
        val n = seen.get()
        assertTrue(c.free(true)); assertEquals(ShellMsg.Free(true), h.next())
        until { seen.get() == n + 1 }
        assertFalse(c.freeing); assertTrue("says nothing about touches", c.ready)
        assertTrue(c.free(true)); assertFalse("not again at once", c.freeing)

        // The phone's maker says no, and later the person allows it.
        h.answer = ShellWire.DENIED
        c.text("hi"); assertEquals(ShellMsg.Text("hi"), h.next())
        until { c.reason == ShellReason.denied("no") }
        h.answer = ShellWire.OK
        until { c.ready }
        assertEquals(ShellMsg.Ping, h.next())
    }
}
