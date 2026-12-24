package dev.syncpad.app.p2p

import dev.syncpad.app.PhoneFiles
import org.json.JSONArray
import org.json.JSONObject

/** Another phone of the same laptop. [handle] is the laptop's word for it on this phone only. [r] tells a phone that is also paired directly (PeerWire.hint). */
data class Other(val handle: String, val name: String, val live: Boolean, val auto: Boolean, val r: String = "")

/**
 * One file, or one piece of clipboard text, as the laptop or the other phone last told it.
 * [way]: "" through the laptop, [DIRECT], or [MOVED] when it should have gone directly. Then [d] is its batch there, and [from] tells the sender.
 */
data class Item(
    val id: String, val batch: String, val out: Boolean, val clip: Boolean, val name: String, val size: Long, val who: String,
    val state: String = ASKING, val why: String = "", val full: Boolean = false, val given: Long = 0,
    val way: String = "", val d: String = "", val from: String = "",
) {
    val over get() = state != ASKING && state != ACCEPTED

    companion object {
        const val ASKING = "asking"
        const val ACCEPTED = "accepted"
        const val DONE = "done"
        const val DECLINED = "declined"
        const val CANCELLED = "cancelled"
        const val FAILED = "failed"
        const val DIRECT = "direct"
        const val MOVED = "moved"
        val STATES = setOf(ASKING, ACCEPTED, DONE, DECLINED, CANCELLED, FAILED)
    }
}

/** What goes over the wire for phone to phone. Everything from the laptop is bounded here. See docs/PROTOCOL.md. */
object P2pWire {
    const val MAX_FILES = 50
    const val MAX_TEXT = 200_000
    private const val MAX_ITEMS = 400
    private fun hex(s: String) = if (s.length <= 32 && s.all { it in '0'..'9' || it in 'a'..'f' }) s else ""

    /** Without characters that hide or reorder text; one line. */
    fun line(s: String, max: Int): String {
        val b = StringBuilder()
        var i = 0
        while (i < s.length && b.length < max * 2) {
            val c = s.codePointAt(i)
            i += Character.charCount(c)
            when (Character.getType(c).toByte()) {
                Character.FORMAT, Character.SURROGATE -> {}
                Character.CONTROL, Character.LINE_SEPARATOR, Character.PARAGRAPH_SEPARATOR -> b.append(' ')
                else -> b.appendCodePoint(c)
            }
        }
        return b.toString().replace(Regex("\\s+"), " ").trim().let { t -> if (t.length <= max) t else t.take(if (t[max - 1].isHighSurrogate()) max - 1 else max) }
    }

    fun fileName(s: String) = PhoneFiles.clean(line(s, 200))

    /** Whether the owner allows it at all, and the other phones. Null if it makes no sense. */
    fun phones(m: JSONObject): Pair<Boolean, List<Other>>? {
        val a = m.optJSONArray("list") ?: return null
        val list = (0 until minOf(a.length(), 40)).mapNotNull { i ->
            val o = a.optJSONObject(i) ?: return@mapNotNull null
            val h = o.optString("h")
            if (h.isEmpty() || h.length > 32) null else Other(h, line(o.optString("name"), 40).ifEmpty { "Phone" }, o.optBoolean("live"), o.optBoolean("auto"), hex(o.optString("r")))
        }
        return m.optBoolean("on") to list.distinctBy { it.handle }
    }

    private fun item(o: JSONObject): Item? {
        val id = o.optString("id")
        val state = o.optString("state")
        val dir = o.optString("dir")
        if (id.isEmpty() || id.length > 32 || state !in Item.STATES || dir != "in" && dir != "out") return null
        val d = hex(o.optString("d"))
        return Item(id, o.optString("b").take(32), dir == "out", o.optString("kind") == "clip", fileName(o.optString("name")), o.optLong("size", -1).coerceAtLeast(-1),
            line(o.optString("who"), 40).ifEmpty { "Phone" }, state, o.optString("why").take(20), o.optBoolean("full"), o.optLong("given").coerceAtLeast(0),
            if (d.isEmpty()) "" else Item.MOVED, d, hex(o.optString("r")))
    }

    fun items(m: JSONObject): List<Item> {
        val a = m.optJSONArray("items") ?: return emptyList()
        return (0 until minOf(a.length(), MAX_ITEMS)).mapNotNull { a.optJSONObject(it)?.let(::item) }
    }

    /** The ids the laptop still knows. Null unless this is the first message after connecting. */
    fun ids(m: JSONObject): Set<String>? {
        val a = m.optJSONArray("ids") ?: return null
        return (0 until minOf(a.length(), 2000)).map { a.optString(it) }.toSet()
    }

    /** [d]: the batch as the other phone may know it already, directly. The laptop passes it on, so nobody is asked twice. */
    fun send(key: String, to: String, files: List<Pair<String, Long>>, d: String = ""): JSONObject = JSONObject().put("t", "p2p").put("a", "send").put("key", key).put("to", to)
        .put("files", JSONArray().apply { files.forEach { (n, s) -> put(JSONObject().put("name", n).put("size", s)) } }).apply { if (d.isNotEmpty()) put("d", d) }

    fun clip(key: String, to: String, text: String, secret: Boolean = false, d: String = ""): JSONObject = JSONObject().put("t", "p2p").put("a", "clip").put("key", key).put("to", to).put("s", text)
        .apply { if (secret) put("secret", true); if (d.isNotEmpty()) put("d", d) }
    fun put(id: String): JSONObject = JSONObject().put("t", "p2p").put("a", "put").put("id", id)
    fun get(id: String, at: Long): JSONObject = JSONObject().put("t", "p2p").put("a", "get").put("id", id).put("at", at)
    fun saved(id: String): JSONObject = JSONObject().put("t", "p2p").put("a", "saved").put("id", id)
    fun answer(batch: String, ok: Boolean, always: Boolean): JSONObject = JSONObject().put("t", "p2p").put("a", "answer").put("b", batch).put("ok", ok).put("always", always)
    fun cancel(id: String, why: String = ""): JSONObject = JSONObject().put("t", "p2p").put("a", "cancel").put("id", id).apply { if (why.isNotEmpty()) put("why", why) }
    fun always(handle: String, on: Boolean): JSONObject = JSONObject().put("t", "p2p").put("a", "always").put("h", handle).put("v", on)

    /** How it stands, in plain words. [there]: the other phone is connected. [online]: the laptop is; it does not matter for what goes directly. */
    fun words(i: Item, there: Boolean, online: Boolean): String = if (i.way == Item.DIRECT) direct(i, there) else when (i.state) {
        Item.ASKING -> if (!i.out) "Waiting for your answer" else if (i.way == Item.MOVED) "Goes through the laptop. " +
                (if (!online) "It has to be connected" else if (there) "Waiting for an answer on ${i.who}" else "Waits until SyncPad is opened on ${i.who}")
            else if (!online) "Goes on once the laptop is connected"
            else if (there) "Waiting for an answer on ${i.who}" else "Waits until SyncPad is opened on ${i.who}"
        Item.ACCEPTED -> if (!online) "Goes on once the laptop is connected" else if (i.out && !there) "Goes on when SyncPad is opened on ${i.who}" else (if (i.out) "Sending" else "Receiving") + if (i.way == Item.MOVED) " through the laptop" else ""
        Item.DONE -> if (i.out) "Arrived" else if (i.clip) "Copied" else "Saved"
        Item.DECLINED -> if (i.out) "Declined on ${i.who}" else "You declined it"
        Item.CANCELLED -> when (i.why) {
            "laptop" -> "Cancelled on the laptop"
            "off" -> "Stopped: turned off on the laptop"
            "sender" -> if (i.out) "Cancelled" else "Cancelled on ${i.who}"
            "receiver" -> if (i.out) "Cancelled on ${i.who}" else "Cancelled"
            else -> "Cancelled"
        }
        else -> when (i.why) {
            "full" -> "The laptop has no free space left"
            "space" -> if (i.out) "${i.who} has no free space left" else "This phone has no free space left"
            "save" -> if (i.out) "${i.who} could not save it" else "It could not be saved"
            "read" -> if (i.out) "This file could not be read" else "${i.who} could not read the file"
            "changed" -> "The file changed while it was sent"
            "expired" -> "Nobody answered for a day"
            "unpaired" -> "The other phone is not paired any more"
            "old" -> if (i.out) "${i.who} needs the newest SyncPad" else "This phone needs the newest SyncPad"
            "restarted" -> "The laptop does not have it any more"
            "refused" -> "The laptop may not read files here"
            else -> "The connection was lost for too long"
        }
    }

    /** The same between two phones that need no laptop. */
    private fun direct(i: Item, there: Boolean): String = when {
        i.state == Item.ASKING -> if (!i.out) "Waiting for your answer" else if (there) "Waiting for an answer on ${i.who}" else "Waits until SyncPad is opened on ${i.who}"
        i.state == Item.ACCEPTED -> if (!there) "Goes on when SyncPad is opened on ${i.who}" else if (i.out) "Sending" else "Receiving"
        i.why == "unpaired" -> "The other phone is not paired any more"
        i.why == "full" -> "Too much is waiting on ${i.who} already"
        i.why == "restarted" -> "SyncPad was restarted on ${i.who}. Send it again there"
        i.why == "hash" -> "It did not arrive whole. Send it again"
        i.why == "old" -> "${i.who} could not take it. Update SyncPad on both phones"
        else -> words(i.copy(way = ""), there, true)
    }

    /** 0..1, or null when there is nothing to show. Through the laptop, sending counts both ways: to the laptop, and on to the other phone. */
    fun part(i: Item, moved: Long): Float? = when {
        i.over || i.clip || i.size <= 0 -> null
        !i.out || i.way == Item.DIRECT -> if (i.state == Item.ACCEPTED) (moved.toFloat() / i.size).coerceIn(0f, 1f) else null
        i.state == Item.ASKING && i.full -> null
        else -> (((if (i.full) i.size else minOf(moved, i.size)) + minOf(i.given, i.size)).toFloat() / (2f * i.size)).coerceIn(0f, 1f)
    }
}
