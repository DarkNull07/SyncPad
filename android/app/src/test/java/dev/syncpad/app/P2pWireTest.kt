package dev.syncpad.app

import dev.syncpad.app.p2p.Item
import dev.syncpad.app.p2p.P2pWire
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** What the laptop says about other phones is untrusted: bounded, cleaned, and never a crash. */
class P2pWireTest {
    private fun items(vararg o: String) = P2pWire.items(JSONObject().put("items", JSONArray("[${o.joinToString(",")}]")))
    private fun item(out: Boolean = true, state: String = Item.ASKING, why: String = "", size: Long = 100, full: Boolean = false, given: Long = 0, clip: Boolean = false) =
        Item("1", "b", out, clip, "a.txt", size, "Pixel 8", state, why, full, given)

    @Test fun phones() {
        val (on, l) = P2pWire.phones(JSONObject("""{"on":true,"list":[{"h":"0a","name":"Pixel\u202e 8\n","live":true},{"h":"0a","name":"twice"},{"h":""},5,{"h":"0b","auto":true}]}"""))!!
        assertTrue(on)
        assertEquals(listOf("Pixel 8", "Phone"), l.map { it.name })
        assertTrue(l[0].live && !l[0].auto && l[1].auto && !l[1].live)
        assertNull(P2pWire.phones(JSONObject("""{"on":true}""")))
        assertNull(P2pWire.phones(JSONObject("""{"on":true,"list":"x"}""")))
        assertEquals(40, P2pWire.phones(JSONObject().put("on", true).put("list", JSONArray(List(500) { JSONObject().put("h", "h$it").put("name", "n") })))!!.second.size)
    }

    @Test fun items() {
        val good = """{"id":"1","b":"b","dir":"in","kind":"file","name":"../../x/ph\u202eoto.jpg","size":5,"who":"Pixel 8","state":"asking","why":"","full":true,"given":-4}"""
        val i = items(good, """{"id":"2","dir":"in","state":"exploded"}""", """{"dir":"in","state":"asking"}""", "7", """{"id":"3","dir":"up","state":"asking"}""").single()
        assertEquals("photo.jpg", i.name)
        assertEquals(0L, i.given)
        assertTrue(!i.out && !i.clip && i.full && !i.over)
        assertEquals("file", items(good.replace("../../x/ph\\u202eoto.jpg", "..")).single().name)
        assertTrue(P2pWire.items(JSONObject()).isEmpty())
        assertNull(P2pWire.ids(JSONObject()))
        assertEquals(setOf("1", "2"), P2pWire.ids(JSONObject("""{"ids":["1","2"]}""")))
    }

    @Test fun names() {
        assertEquals("a b", P2pWire.line("  a\t\n b\u200b ", 40))
        assertEquals("x".repeat(40), P2pWire.line("x".repeat(9000), 40))
        assertFalse(P2pWire.line("🧀".repeat(30), 41).last().isHighSurrogate())
        assertEquals("Käse 🧀.txt", P2pWire.fileName("Käse 🧀.txt"))
        assertEquals("a_b_.txt", P2pWire.fileName("C:\\x\\a:b?.txt"))
        assertEquals("file", P2pWire.fileName(""))
    }

    @Test fun messages() {
        val m = P2pWire.send("k", "0a", listOf("a.txt" to 5L, "b" to -1L))
        assertEquals("p2p send k 0a", listOf(m["t"], m["a"], m["key"], m["to"]).joinToString(" "))
        assertEquals(-1L, m.getJSONArray("files").getJSONObject(1).getLong("size"))
        assertTrue(P2pWire.answer("b", ok = true, always = false).getBoolean("ok"))
        assertFalse(P2pWire.cancel("1").has("why"))
        assertEquals("read", P2pWire.cancel("1", "read").getString("why"))
    }

    @Test fun words() {
        assertEquals("Waiting for an answer on Pixel 8", P2pWire.words(item(), true, true))
        assertEquals("Waits until SyncPad is opened on Pixel 8", P2pWire.words(item(), false, true))
        assertEquals("Goes on once the laptop is connected", P2pWire.words(item(), true, false))
        assertEquals("Declined on Pixel 8", P2pWire.words(item(state = Item.DECLINED), true, true))
        assertEquals("You declined it", P2pWire.words(item(out = false, state = Item.DECLINED), true, true))
        assertEquals("Cancelled on Pixel 8", P2pWire.words(item(state = Item.CANCELLED, why = "receiver"), true, true))
        assertEquals("This phone has no free space left", P2pWire.words(item(out = false, state = Item.FAILED, why = "space"), true, true))
        assertEquals("The connection was lost for too long", P2pWire.words(item(state = Item.FAILED, why = "something new"), true, true))
    }

    @Test fun progress() {
        assertEquals(.25f, P2pWire.part(item(), 50)!!, .001f)                                          // half of the way to the laptop
        assertNull(P2pWire.part(item(full = true), 100))                                               // all there; only the answer is missing
        assertEquals(.75f, P2pWire.part(item(state = Item.ACCEPTED, full = true, given = 50), 0)!!, .001f)
        assertEquals(.5f, P2pWire.part(item(out = false, state = Item.ACCEPTED), 50)!!, .001f)
        assertNull(P2pWire.part(item(out = false), 0))
        assertNull(P2pWire.part(item(size = -1), 50))
        assertNull(P2pWire.part(item(state = Item.DONE), 100))
    }
}
