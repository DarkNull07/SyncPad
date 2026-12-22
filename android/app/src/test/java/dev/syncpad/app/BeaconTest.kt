package dev.syncpad.app

import dev.syncpad.app.net.Beacon
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@RunWith(RobolectricTestRunner::class)
class BeaconTest {
    @Test fun oldHost() {
        val b = Beacon.parse("""SPD!{"h":"0011223344556677","p":47800}""")!!
        assertEquals("0011223344556677", b.hostId); assertFalse(b.link); assertEquals("", b.fp)
    }

    @Test fun linkHost() {
        val b = Beacon.parse("""SPD!{"h":"aa","caps":["link"],"fp":"0123456789ABCDEF","name":"Desk"}""")!!
        assertTrue(b.link); assertEquals("0123456789abcdef", b.fp); assertEquals("Desk", b.name)
    }

    @Test fun junk() {
        assertNull(Beacon.parse("SPD?"))
        assertNull(Beacon.parse("SPD!{}"))
        assertFalse(Beacon.parse("""SPD!{"h":"aa","caps":"link","fp":"zz"}""")!!.link)
    }
}

@RunWith(RobolectricTestRunner::class)
class LinkStateTest {
    @Test fun labels() {
        val s = dev.syncpad.app.net.LinkState.parse(org.json.JSONObject("""{"peer":"Desk","role":"controller"}"""))!!
        assertEquals("Lap ⇄ Desk · Lap controlling", s.label("Lap"))
        assertEquals("Lap ⇄ Desk · Desk controlling", s.copy(role = "target").label("Lap"))
        assertEquals("Lap ⇄ Desk", s.copy(role = "idle").label("Lap"))
        assertEquals("", dev.syncpad.app.net.LinkState().label("Lap"))
        assertEquals("idle", dev.syncpad.app.net.LinkState.parse(org.json.JSONObject("""{"peer":"x","role":"boss"}"""))!!.role)
    }
}
