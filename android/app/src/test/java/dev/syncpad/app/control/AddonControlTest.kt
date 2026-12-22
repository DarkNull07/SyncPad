package dev.syncpad.app.control

import android.content.pm.PackageInstaller
import dev.syncpad.app.control.wire.AddonWire
import org.junit.Assert.*
import org.junit.Test

class AddonControlTest {
    @Test fun findsItselfInAndroidsList() {
        assertFalse(AddonControl.listed(null)); assertFalse(AddonControl.listed(""))
        assertFalse(AddonControl.listed("dev.syncpad.control.other/x:com.a/dev.syncpad.control"))
        assertTrue(AddonControl.listed("com.a/.B:dev.syncpad.control/dev.syncpad.control.ControlService"))
    }

    @Test fun longTextInPieces() {
        assertTrue(AddonControl.pieces("").isEmpty()); assertEquals(listOf("hi"), AddonControl.pieces("hi"))
        val s = "a" + "😀".repeat(3000)
        val p = AddonControl.pieces(s)
        assertEquals(s, p.joinToString("")); assertTrue(p.all { it.length <= AddonWire.TEXT_MAX && !it.last().isHighSurrogate() })
    }

    @Test fun saysPlainlyWhyItWasNotInstalled() {
        assertNull(AddonControl.whyNot(PackageInstaller.STATUS_SUCCESS, ""))
        for ((s, m) in listOf(PackageInstaller.STATUS_FAILURE_BLOCKED to "", PackageInstaller.STATUS_FAILURE_ABORTED to "INSTALL_FAILED_VERIFICATION_FAILURE"))
            AddonControl.whyNot(s, m)!!.let { assertTrue(it, "Play Protect did not allow" in it && AddonControl.CABLE in it) }
        assertTrue("not enough space" in AddonControl.whyNot(PackageInstaller.STATUS_FAILURE_STORAGE, "")!!)
    }

    @Test fun mods() { assertEquals(5, AddonWire.mods(setOf("ctrl", "alt"))); assertEquals(0, AddonWire.mods(emptySet())) }
}
