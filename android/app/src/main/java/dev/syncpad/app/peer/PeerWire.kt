package dev.syncpad.app.peer

import dev.syncpad.app.p2p.Item
import dev.syncpad.app.p2p.P2pWire
import org.json.JSONArray
import org.json.JSONObject
import java.security.MessageDigest

/** What two paired phones say to each other about files and copied text. Everything that comes in is bounded here. See docs/PROTOCOL.md. */
object PeerWire {
    const val DATA: Byte = 0x20
    /** File bytes in one frame. Small through a relay, so that a slow line still says something every second or two. */
    const val FRAME = 256 * 1024 - 1
    const val FRAME_SLOW = 32 * 1024 - 1
    /** Text goes as UTF-8, at most three bytes for each of its characters. */
    const val TEXT_BYTES = 3L * P2pWire.MAX_TEXT
    private const val MAX_JSON = 128 * 1024
    private const val MAX_SIZE = 1L shl 45
    private val ID = Regex("[0-9a-f]{8,32}")

    /** Why something ended, as far as each side may say so. */
    val SENDER = setOf("read", "changed")
    val RECEIVER = setOf("space", "save", "hash")

    /** The state of one file or text on the receiving phone. */
    class State(val id: String, val state: String, val why: String)
    class Offer(val batch: String, val items: List<Item>)

    fun id(s: String) = if (ID.matches(s)) s else ""

    /** How a laptop tells two phones that they know each other already, without telling either's id. */
    fun hint(id: String) = hex(MessageDigest.getInstance("SHA-256").digest("syncpad-phone $id".toByteArray())).take(16)
    fun hex(b: ByteArray) = b.joinToString("") { "%02x".format(it) }

    /** Null if it is no message. Deep nesting would exhaust the stack of the parser, so it is looked at first. */
    fun json(d: ByteArray): JSONObject? {
        if (d.isEmpty() || d.size > MAX_JSON || d[0] != '{'.code.toByte()) return null
        var deep = 0; var text = false; var skip = false
        for (b in d) when {
            skip -> skip = false
            text -> if (b == '\\'.code.toByte()) skip = true else if (b == '"'.code.toByte()) text = false
            b == '"'.code.toByte() -> text = true
            b == '{'.code.toByte() || b == '['.code.toByte() -> if (++deep > 8) return null
            b == '}'.code.toByte() || b == ']'.code.toByte() -> deep--
        }
        return runCatching { JSONObject(String(d)) }.getOrNull()
    }

    private fun msg(a: String) = JSONObject().put("a", a)

    // ---- the sending phone
    fun offer(batch: String, items: List<Item>): JSONObject = msg("offer").put("b", batch).put("items", JSONArray().apply {
        items.forEach { put(JSONObject().put("id", it.id).put("kind", if (it.clip) "clip" else "file").put("name", it.name).put("size", it.size)) } })
    fun go(size: Long, at: Long, secret: Boolean): JSONObject = msg("go").put("size", size).put("at", at).apply { if (secret) put("secret", true) }
    fun end(size: Long, sha: String): JSONObject = msg("end").put("size", size).put("sha", sha)

    // ---- the receiving phone
    fun states(batch: String, l: List<State>): JSONObject = msg("answer").put("b", batch).put("items", JSONArray().apply {
        l.forEach { put(JSONObject().put("id", it.id).put("state", it.state).apply { if (it.why.isNotEmpty()) put("why", it.why) }) } })
    fun answer(batch: String, ok: Boolean): JSONObject = msg("answer").put("b", batch).put("ok", ok)
    fun get(id: String, at: Long): JSONObject = msg("get").put("id", id).put("at", at)
    fun at(n: Long): JSONObject = msg("at").put("n", n)
    fun saved(id: String): JSONObject = msg("saved").put("id", id)

    // ---- both
    /** The first word since SyncPad was started: what it was offered before, it does not know any more. */
    fun hi(): JSONObject = msg("hi")
    fun cancel(id: String, why: String = ""): JSONObject = msg("cancel").put("id", id).apply { if (why.isNotEmpty()) put("why", why) }
    fun ok(): JSONObject = msg("ok")
    fun no(why: String): JSONObject = msg("no").put("why", why)

    /** What the other phone would like to send. Null if any of it makes no sense. [who]: its name here; [key]: what its batch is called here. */
    fun offer(m: JSONObject, who: String, key: (String) -> String): Offer? {
        val b = id(m.optString("b"))
        val a = m.optJSONArray("items") ?: return null
        if (b.isEmpty() || a.length() !in 1..P2pWire.MAX_FILES) return null
        val items = List(a.length()) { n ->
            val o = a.optJSONObject(n) ?: return null
            val i = id(o.optString("id"))
            val clip = o.optString("kind") == "clip"
            val size = o.optLong("size", -1)
            if (i.isEmpty() || size !in -1..MAX_SIZE || clip && (size !in 1..P2pWire.MAX_TEXT || a.length() != 1)) return null
            Item(i, key(b), out = false, clip = clip, name = if (clip) "" else P2pWire.fileName(o.optString("name")), size = size, who = who, way = Item.DIRECT)
        }
        return if (items.distinctBy { it.id }.size == items.size) Offer(b, items) else null
    }

    /** How the receiving phone has what it was offered. */
    fun states(m: JSONObject): List<State> {
        val a = m.optJSONArray("items") ?: return emptyList()
        return (0 until minOf(a.length(), P2pWire.MAX_FILES)).mapNotNull { a.optJSONObject(it) }.map { o ->
            val why = o.optString("why")
            State(o.optString("id"), o.optString("state"), if (why in RECEIVER) why else "")
        }
    }
}
