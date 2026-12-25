package dev.syncpad.app

import android.os.Looper
import androidx.test.core.app.ApplicationProvider
import dev.syncpad.app.ui.Shell
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.time.Duration

/** The screen and Wi-Fi rest when nobody does anything, and are back with the next touch. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class CareTest {
    private val hub = ApplicationProvider.getApplicationContext<App>().hub
    private val care get() = hub.care
    private val pc = FakeLaptop()
    private var on = true
    private var dim = false
    private val shell = object : Shell {
        override val hub get() = this@CareTest.hub
        override fun haptic(ms: Int) {}
        override fun scan() {}
        override fun paste() {}
        override fun landscape(on: Boolean) {}
        override fun enableBluetooth() {}
        override fun discoverable() {}
        override fun allowFiles() {}
        override fun stayOn(on: Boolean) { this@CareTest.on = on }
        override fun dim(on: Boolean) { dim = on }
    }

    private fun pass(s: Long) = shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(s))
    private fun tap() { care.touch(true); care.touch(false) }

    @Before fun open() {
        hub.shellForUpdate = shell; hub.pair(pc.laptop); hub.foreground()
        val end = System.currentTimeMillis() + 8000
        while (!hub.online) { shadowOf(Looper.getMainLooper()).idle(); check(System.currentTimeMillis() < end); Thread.sleep(10) }
        care.pad = true; care.faced(); tap()
    }
    @After fun close() { hub.stayLinked = false; hub.saver = true; care.watching = false; care.hand = false; hub.background(); hub.link.stop(); pc.close() }

    @Test fun restsStepByStepAndComesBackAtOnce() {
        assertTrue(on && !dim && care.fast)
        pass(25); assertTrue(on && !dim); assertFalse("Wi-Fi may save power", care.fast)
        pass(40); assertTrue(on && dim)
        tap(); assertTrue(on && !dim && care.fast)
        pass(65); assertTrue(dim); pass(560); assertFalse("the phone may sleep", on)
        tap(); assertTrue(on && !dim && care.fast)
    }

    @Test fun aFingerThatStaysCounts() { care.touch(true); pass(1200); assertTrue(on && !dim && care.fast); care.touch(false); pass(65); assertTrue(dim) }

    @Test fun typingCounts() { repeat(30) { pass(30); hub.text("a") }; assertTrue(on && !dim) }

    @Test fun watchingAndSlidesNeedNoTouch() {
        care.watching = true; pass(3600); assertTrue(on && !dim && care.fast)
        care.watching = false; care.pad = false; care.hand = true; pass(3600); assertTrue(on && !dim && care.fast)
    }

    @Test fun pagesForReadingAreNotDimmed() { care.pad = false; pass(300); assertTrue(on && !dim); care.pad = true; assertTrue(dim) }

    @Test fun switchedOffNothingRests() { hub.saver = false; pass(7200); assertTrue(on && !dim && care.fast) }

    @Test fun leavingLetsWifiGo() { hub.background(); assertFalse(care.fast) }

    /** Wi-Fi that saves power answers late. That is no reason for a warning. */
    @Test fun theCalmPhoneStillKnowsItsLaptop() { pass(700); Thread.sleep(300); assertTrue(hub.online); assertFalse(hub.status.unsteady) }
}
