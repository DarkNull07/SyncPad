package dev.syncpad.app.peer

import dev.syncpad.app.p2p.Item
import dev.syncpad.app.p2p.P2pWire
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** What another phone says is untrusted: bounded, cleaned, and never a crash. */
class PeerWireTest {
    private fun item(name: String = "a.txt", state: String = Item.ASKING, out: Boolean = true, way: String = Item.DIRECT, why: String = "", size: Long = 100) =
        Item("ab".repeat(16), "b", out, false, name, size, "Second phone", state, why, way = way)

    @Test fun offers() {
        val name = "{[[[[[[[[[\"\\K\u00e4se \uD83E\uDDC0.txt"
        val m = PeerWire.json(PeerWire.offer("cd".repeat(16), listOf(item(name))).toString().toByteArray())!!
        val o = PeerWire.offer(m, "My name for it") { "here $it" }!!
        assertEquals("cd".repeat(16), o.batch)
        o.items.single().let { assertEquals("K\u00e4se \uD83E\uDDC0.txt", it.name); assertEquals("My name for it", it.who); assertEquals("here ${o.batch}", it.batch); assertTrue(!it.out && it.way == Item.DIRECT && it.state == Item.ASKING) }
        assertNotNull(PeerWire.json(PeerWire.offer("cd".repeat(16), List(50) { item("\u0001\u20ac".repeat(60)).copy(id = "%08x".format(it)) }).toString().toByteArray()))
        fun bad(s: String) = PeerWire.json(s.toByteArray())?.let { PeerWire.offer(it, "x") { it } }
        assertNull(bad("""{"b":"abcdef01","items":[{"id":"abcdef01","kind":"clip","size":200001}]}"""))
        assertNull(bad("""{"b":"abcdef01","items":[{"id":"abcdef01","kind":"clip","size":2},{"id":"abcdef02","size":2}]}"""))
        assertNull(bad("""{"b":"abcdef01","items":[5]}""")); assertNull(bad("""{"b":"abcdef01","items":7}"""))
        assertNotNull(bad("""{"b":"abcdef01","items":[{"id":"abcdef01"}]}"""))
    }

    @Test fun nonsense() {
        for (s in listOf("", "x", "[]", "{", "{\"a\":" + "[".repeat(9), " {}")) assertNull(s, PeerWire.json(s.toByteArray()))
        assertNull(PeerWire.json(ByteArray(200_000) { '{'.code.toByte() }))
        assertEquals("1", PeerWire.json("""{"a":"1"}""".toByteArray())!!.getString("a"))
        assertTrue(PeerWire.states(JSONObject("""{"items":"x"}""")).isEmpty())
        PeerWire.states(JSONObject("""{"items":[4,{"id":"1","state":"failed","why":"<b>"},{"id":"2","state":"failed","why":"space"}]}""")).let { assertEquals(listOf("", "space"), it.map { s -> s.why }) }
    }

    /** The laptop makes the same one, see test_phones.py. */
    @Test fun hint() = assertEquals("52e7e3ae66ac74e4", PeerWire.hint("0123456789abcdef".repeat(4)))

    @Test fun words() {
        fun w(i: Item, there: Boolean = true, online: Boolean = false) = P2pWire.words(i, there, online)
        assertEquals("Sending", w(item(state = Item.ACCEPTED)))
        assertEquals("Goes on when SyncPad is opened on Second phone", w(item(state = Item.ACCEPTED, out = false), there = false))
        assertEquals("Saved", w(item(state = Item.DONE, out = false)))
        assertEquals("Second phone has no free space left", w(item(state = Item.FAILED, why = "space")))
        val every = Item.STATES.flatMap { s -> listOf("", "sender", "receiver", "read", "changed", "space", "save", "hash", "expired", "unpaired", "restarted", "full", "old", "dropped").flatMap { y -> listOf(true, false).map { item(state = s, out = it, why = y) } } }
        for (i in every) for (t in listOf(true, false)) assertFalse("${i.state} ${i.why}", "laptop" in w(i, t))
        assertEquals("Goes through the laptop. Waiting for an answer on Second phone", w(item(way = Item.MOVED), online = true))
        assertEquals("Sending through the laptop", w(item(way = Item.MOVED, state = Item.ACCEPTED), online = true))
        assertEquals(.5f, P2pWire.part(item(state = Item.ACCEPTED), 50)!!, .001f)
        assertNull(P2pWire.part(item(), 0))
    }
}
