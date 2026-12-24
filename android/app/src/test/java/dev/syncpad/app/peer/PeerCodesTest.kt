package dev.syncpad.app.peer

import dev.syncpad.app.net.Addrs
import dev.syncpad.app.net.IrohNode
import org.junit.Assert.*
import org.junit.Test

class PeerCodesTest {
    private val code = PeerCode("ab".repeat(32), "0f".repeat(16), "Žofie's phone 📱", "https://aps1-1.relay.n0.iroh.link./", listOf("192.168.43.1:51820", "10.0.0.7:65535"), 1_800_000_000_000)

    @Test fun roundTrip() {
        val t = PeerCodes.text(code)
        assertTrue("${t.length}", t.length <= 160)
        assertEquals(PeerCodes.Read.Phone(code), PeerCodes.read(" $t\n"))
        assertEquals(PeerCodes.Read.Phone(code.copy(relay = "", addrs = emptyList())), PeerCodes.read(PeerCodes.text(code.copy(relay = "", addrs = emptyList()))))
        val other = code.copy(relay = "https://relay.example.org:8443/")
        assertEquals(PeerCodes.Read.Phone(other), PeerCodes.read(PeerCodes.text(other)))
        // However long a name is, the code stays small.
        assertTrue(PeerCodes.text(code.copy(name = "📱".repeat(100))).length < 210)
    }

    @Test fun otherCodes() {
        assertEquals(PeerCodes.Read.Laptop, PeerCodes.read("syncpad://pair?h=00&k=11"))
        for (s in listOf("", "hello", "https://example.org", "syncpad://phone/", "syncpad://phone/AQ", "syncpad://phone/%%%", PeerCodes.text(code).dropLast(9), "syncpad://phone/" + "A".repeat(5000)))
            assertEquals(s.take(40), PeerCodes.Read.Unknown, PeerCodes.read(s))
        assertEquals(PeerCodes.Read.Newer, PeerCodes.read("syncpad://phone/Ag" + "A".repeat(100)))
        // An address nobody else can have is left out.
        assertEquals(listOf("192.168.1.2:9"), (PeerCodes.read(PeerCodes.text(code.copy(addrs = listOf("127.0.0.1:80", "192.168.1.2:9")))) as PeerCodes.Read.Phone).code.addrs)
    }

    @Test fun proofIsBoundToBoth() {
        val a = "aa".repeat(32); val b = "bb".repeat(32)
        val p = PeerCodes.proof(code.secret, a, b)
        assertEquals(64, p.length)
        assertNotEquals(p, PeerCodes.proof(code.secret, b, a))
        assertNotEquals(p, PeerCodes.proof("00".repeat(16), a, b))
    }

    @Test fun addresses() {
        assertNotNull(Addrs.split("10.1.2.3:4")); assertNotNull(Addrs.split("[fd00::1]:4"))
        for (s in listOf("10.1.2.3", "10.1.2.3:0", "10.1.2.3:70000", "10.1.2.300:5", "example.org:80", ":5", "")) assertNull(s, Addrs.split(s))
        assertEquals(6, Addrs.clean((1..50).map { "10.0.0.$it:5" }).size)
        assertTrue(Addrs.near(Addrs.ip("192.168.49.1")!!)); assertFalse(Addrs.near(Addrs.ip("8.8.8.8")!!))
    }

    @Test fun nearestRelay() {
        val t = mapOf("a" to 0.2, "b" to 0.05)
        assertEquals("b", IrohNode.pickRelay(t, null)); assertEquals("b", IrohNode.pickRelay(t, "a")); assertEquals("b", IrohNode.pickRelay(t, "gone"))
        assertEquals("a", IrohNode.pickRelay(mapOf("a" to 0.06, "b" to 0.05), "a"))       // not worth a change
        assertEquals("a", IrohNode.pickRelay(emptyMap(), "a"))
    }
}
