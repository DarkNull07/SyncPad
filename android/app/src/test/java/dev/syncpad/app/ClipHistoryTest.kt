package dev.syncpad.app

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** The laptop's clipboard history as it comes in: pages, whole texts in parts, and messages that make no sense. */
class ClipHistoryTest {
    private val p = ClipPages()
    private fun id(n: Int) = "%016x".format(n)
    private fun item(n: Int, o: JSONObject.() -> Unit = {}) = JSONObject().put("id", id(n)).put("k", "text").put("s", "text $n").put("n", "text $n".length).put("src", "Pixel 8").put("st", "phone").put("ago", n).put("pin", false).apply(o)
    private fun page(q: JSONObject, total: Int, items: List<JSONObject>) = JSONObject().put("t", "hist").put("op", "list").put("on", true).put("r", q.getInt("r")).put("from", q.getInt("from")).put("total", total).put("items", JSONArray(items))
    /** A laptop with entries 0 until [n]. */
    private fun answer(q: JSONObject, n: Int, first: Int = 0) = p.page(page(q, n - first, (first until n).drop(q.getInt("from")).take(q.getInt("n")).map { item(it) }), 1000)
    private val ids get() = p.clips!!.map { it.id.toInt(16) }

    @Test fun pagesUntilTheEnd() {
        val q = p.first()
        assertEquals("list", q.getString("op")); assertEquals(0, q.getInt("from"))
        assertNull("one question at a time", p.further())
        assertTrue(answer(q, 70)); assertEquals(30, p.clips!!.size); assertTrue(p.more)
        val b = p.further()!!; assertEquals(30, b.getInt("from")); assertTrue(answer(b, 70))
        val c = p.further()!!; assertEquals(60, c.getInt("from")); assertTrue(answer(c, 70))
        assertEquals((0 until 70).toList(), ids); assertFalse(p.more); assertNull(p.further())
        assertEquals(Clip(id(5), "text", "text 5", 6, 0, 0, "Pixel 8", "phone", 995, false), p.clips!![5])
        assertTrue(p.clips!![5].whole)
    }

    @Test fun onlyTheNewestQuestionCounts() {
        val old = p.first(); val new = p.first("words")
        assertEquals("words", new.getString("q"))
        assertFalse(answer(old, 5)); assertNull(p.clips)
        assertTrue(answer(new, 3)); assertEquals(3, p.clips!!.size)
        assertFalse("twice", answer(new, 9)); assertEquals(3, p.clips!!.size)
    }

    @Test fun aChangeWhileReadingFurtherDownKeepsThePlace() {
        answer(p.first(), 100); answer(p.further()!!, 100)
        assertEquals(60, p.clips!!.size)
        val q = p.first()
        assertEquals("still there while asking", 60, p.clips!!.size)
        p.page(page(q, 101, listOf(item(500)) + (0 until 29).map { item(it) }), 1000)
        assertEquals(listOf(500) + (0 until 60), ids)
        assertEquals(61, p.further()!!.getInt("from"))
    }

    @Test fun aClearedHistoryIsClearedHereToo() {
        answer(p.first(), 100); answer(p.further()!!, 100)
        assertTrue(answer(p.first(), 1)); assertEquals(listOf(0), ids)
        assertTrue(answer(p.first(), 0)); assertEquals(emptyList<Int>(), ids); assertFalse(p.more)
    }

    @Test fun itemsThatMovedAreNotShownTwice() {
        answer(p.first(), 40)
        val q = p.further()!!
        p.page(page(q, 40, (28 until 38).map { item(it) }), 1000)
        assertEquals((0 until 38).toList(), ids)
    }

    @Test fun offIsOffUntilItIsNot() {
        answer(p.first(), 4)
        assertTrue(p.page(JSONObject().put("op", "list").put("on", false), 0))
        assertTrue(p.off); assertNull(p.clips); assertNull(p.further())
        answer(p.first(), 2); assertFalse(p.off); assertEquals(2, p.clips!!.size)
    }

    @Test fun silence() {
        p.first(); val n = p.question
        assertTrue(p.giveUp(n)); assertFalse(p.giveUp(n))
        val q = p.first(); assertFalse("an older one", p.giveUp(n)); answer(q, 1); assertFalse(p.giveUp(p.question))
    }

    @Test fun oddEntriesAreLeftOut() {
        val q = p.first()
        val a = JSONArray(listOf(item(1), item(1), item(2) { put("id", "../../x") }, item(3) { put("k", "script") }, item(4) { put("s", 5) }, item(5) { remove("id") },
            item(6) { put("k", "picture").put("w", -4).put("h", Int.MAX_VALUE) }, item(7) { put("s", "x".repeat(5000)).put("n", -1).put("ago", -50).put("src", "\u202eev\nil" + "y".repeat(99)).put("pin", "yes") }))
        a.put(JSONObject.NULL).put(7).put("x")
        assertTrue(p.page(JSONObject().put("op", "list").put("on", true).put("r", q.getInt("r")).put("total", Int.MAX_VALUE).put("items", a), 1000))
        assertEquals(listOf(1, 6, 7), ids)
        val (_, pic, long) = p.clips!!
        assertEquals("", pic.text); assertEquals(0, pic.width); assertEquals(100_000, pic.height); assertFalse(pic.whole)
        assertEquals(240, long.text.length); assertEquals(240, long.length); assertEquals(1000, long.at); assertFalse(long.pinned)
        assertEquals(40, long.from.length); assertTrue(long.from.startsWith("evil"))
        assertEquals(200, p.total)
    }

    @Test fun noItemsAtAll() {
        val q = p.first()
        assertTrue(p.page(JSONObject().put("on", true).put("r", q.getInt("r")).put("total", 9), 0))
        assertEquals(0, p.clips!!.size); assertFalse("no endless asking", p.more)
        assertTrue(p.page(JSONObject().put("on", true).put("r", p.first().getInt("r")).put("total", 5000).put("items", JSONArray(List(500) { item(it) })), 0))
        assertEquals(30, p.clips!!.size)
    }

    private fun part(i: Int, of: Int, s: Any?, n: Int = 1) = JSONObject().put("op", "text").put("id", id(n)).put("i", i).put("of", of).put("s", s)

    @Test fun aWholeTextInParts() {
        assertNull(p.text(part(0, 3, "a"))); assertNull(p.text(part(1, 3, "b"))); assertEquals("abc", p.text(part(2, 3, "c")))
        assertEquals("x", p.text(part(0, 1, "x")))
        p.text(part(0, 2, "old")); assertNull(p.text(part(0, 2, "new", 2))); assertEquals("newer", p.text(part(1, 2, "er", 2)))
    }

    @Test fun partsThatDoNotFit() {
        assertNull(p.text(part(1, 2, "b")))
        p.text(part(0, 3, "a")); assertNull(p.text(part(2, 3, "c"))); assertNull("and nothing is left of it", p.text(part(1, 3, "b")))
        p.text(part(0, 2, "a")); assertNull(p.text(part(1, 2, "b", 2)))
        assertNull(p.text(part(0, 1, 5))); assertNull(p.text(part(0, 0, "a"))); assertNull(p.text(part(0, 51, "a")))
        assertNull(p.text(part(0, 1, "x".repeat(100_001)))); assertEquals(100_000, p.text(part(0, 1, "x".repeat(100_000)))!!.length)
        assertNull(p.text(JSONObject()))
    }

    @Test fun times() {
        assertEquals("Just now", dev.syncpad.app.ui.ago(5, 0)); assertEquals("2 min ago", dev.syncpad.app.ui.ago(125, 0)); assertEquals("3 h ago", dev.syncpad.app.ui.ago(3 * 3600 + 5, 0))
    }
}
