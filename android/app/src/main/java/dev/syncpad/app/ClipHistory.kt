package dev.syncpad.app

import android.graphics.BitmapFactory
import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import org.json.JSONObject
import java.util.Base64

/** One entry of the laptop's clipboard history. [text] is only its beginning when [length] is more. */
data class Clip(val id: String, val kind: String, val text: String, val length: Int, val width: Int, val height: Int,
                val from: String, val type: String, val at: Long, val pinned: Boolean) {
    val whole get() = kind != "picture" && text.length == length
}

/**
 * The laptop's list as it comes in, page by page, without any Android in it. Everything in these
 * messages was written on another device: what does not fit is left out, and every size has an end.
 */
class ClipPages {
    var clips: List<Clip>? = null; private set
    var total = 0; private set
    /** The laptop's owner turned the history off. */
    var off = false; private set
    var query = ""; private set
    private var asked = 0            // number of the newest question; older answers are ignored
    private var next = 0             // how far down the laptop's list we are
    private var top = true           // the newest question was for the first page
    var waiting = false; private set
    val more get() = !waiting && !off && clips != null && next < total

    fun reset() { clips = null; total = 0; off = false; query = ""; next = 0; waiting = false; asked++; drop() }

    /** The question for the first page (again, or for other words). */
    fun first(words: String = query): JSONObject {
        if (words != query) { query = words.take(100); clips = null }
        return ask(0, true)
    }

    /** The question for the next page, or null when there is none or one is on its way. */
    fun further(): JSONObject? = if (more) ask(next, false) else null

    private fun ask(from: Int, first: Boolean): JSONObject {
        waiting = true; top = first; asked++
        return JSONObject().put("t", "hist").put("op", "list").put("r", asked).put("from", from).put("n", PAGE).put("q", query)
    }

    /** No answer came. True when one was still expected. */
    fun giveUp(question: Int): Boolean = (waiting && question == asked).also { if (it) waiting = false }
    val question get() = asked

    /** An answer. True when it changed what is shown. [now]: seconds. */
    fun page(m: JSONObject, now: Long): Boolean {
        if (m.opt("on") == false) { clips = null; total = 0; next = 0; off = true; waiting = false; return true }
        if (m.optInt("r") != asked || !waiting) return false
        waiting = false; off = false
        val a = m.optJSONArray("items")
        val got = List(minOf(a?.length() ?: 0, PAGE)) { read(a!!.optJSONObject(it), now) }.filterNotNull().distinctBy { it.id }
        total = m.optInt("total").coerceIn(0, MOST)
        val old = clips.orEmpty(); val ids = got.mapTo(HashSet()) { it.id }
        if (top) {
            // A change while someone reads further down: the new ones go on top and the place is kept.
            val rest = if (old.size > got.size && total >= old.size) old.filter { it.id !in ids } else emptyList()
            clips = (got + rest).take(total); next = if (rest.isEmpty()) PAGE else got.size + rest.size
        } else {
            val had = old.mapTo(HashSet()) { it.id }
            clips = (old + got.filter { it.id !in had }).take(MOST); next += PAGE
        }
        if (got.isEmpty()) next = total
        return true
    }

    fun remove(id: String) { clips = clips?.filter { it.id != id } }

    // ---- a whole text, in parts
    private var textId = ""
    private val text = StringBuilder()
    private var part = 0
    private fun drop() { textId = ""; text.setLength(0); part = 0 }

    /** One part. The whole text when it was the last one. */
    fun text(m: JSONObject): String? {
        val id = m.optString("id"); val i = m.optInt("i", -1); val of = m.optInt("of"); val s = m.opt("s") as? String
        if (i == 0) { drop(); textId = id }
        if (s == null || id != textId || i != part || of !in 1..PARTS || text.length + s.length > LONGEST) { drop(); return null }
        text.append(s); part++
        return if (part == of) text.toString().also { drop() } else null
    }

    companion object {
        const val PAGE = 30
        const val MOST = 200
        const val PARTS = 50
        const val LONGEST = 100_000
        private val ID = Regex("[0-9a-f]{16}")

        fun name(s: String) = s.filter { it.isSurrogate() || it.category.code[0] != 'C' }.trim().take(40)

        private fun read(o: JSONObject?, now: Long): Clip? {
            val id = o?.optString("id").orEmpty(); val kind = o?.optString("k").orEmpty()
            if (o == null || !ID.matches(id) || kind !in setOf("text", "link", "picture")) return null
            val s = if (kind == "picture") "" else (o.opt("s") as? String ?: return null).take(240)
            return Clip(id, kind, s, o.optInt("n").coerceAtLeast(s.length), o.optInt("w").coerceIn(0, 100_000), o.optInt("h").coerceIn(0, 100_000),
                name(o.optString("src")).ifEmpty { "Another device" }, o.optString("st"), now - o.optLong("ago").coerceIn(0, 10L * 365 * 86_400), o.opt("pin") == true)
        }
    }
}

/** The laptop's clipboard history on this phone: asked for while its page is open, kept nowhere. Main thread only. */
class ClipHistory(private val hub: Hub) {
    enum class Stage { AWAY, OLD, OFF, LOADING, SILENT, READY }

    private val pages = ClipPages()
    private val main = Handler(Looper.getMainLooper())
    private var shown = false
    private var words = ""                // what the page searches for; outlives a dropout, as the search box does
    private var silent by mutableStateOf(false)
    private var loaded by mutableStateOf(false)
    private var off by mutableStateOf(false)
    var clips by mutableStateOf(emptyList<Clip>()); private set
    /** The entry whose whole text is on its way. */
    var fetching by mutableStateOf<String?>(null); private set
    val thumbs = mutableStateMapOf<String, ImageBitmap>()
    private val askedThumbs = LinkedHashSet<String>()

    val stage get() = when {
        !hub.online -> Stage.AWAY
        !hub.link.hist -> Stage.OLD
        off -> Stage.OFF
        silent -> Stage.SILENT
        !loaded -> Stage.LOADING
        else -> Stage.READY
    }

    fun open() { shown = true; words = ""; pages.reset(); show(); refresh() }

    fun close() {
        shown = false
        if (can) say("close")
        pages.reset(); show(); thumbs.clear(); askedThumbs.clear(); fetching = null
    }

    private val can get() = hub.online && hub.link.hist
    private fun say(op: String, id: String? = null) = hub.link.json(JSONObject().put("t", "hist").put("op", op).apply { if (id != null) put("id", id) })
    private fun show() { clips = pages.clips.orEmpty(); loaded = pages.clips != null; off = pages.off }

    private fun ask(m: JSONObject) {
        hub.link.json(m)
        silent = false
        val q = pages.question
        main.postDelayed({ if (pages.giveUp(q) && shown) silent = true }, 8000)
    }

    fun refresh() { if (shown && can) { ask(pages.first(words)); show() } }
    fun find(what: String) { words = what.trim().take(100); if (shown && can && words != pages.query) { ask(pages.first(words)); show() } }
    fun more() { if (shown && can) pages.further()?.let(::ask) }

    /** Copies the entry to this phone's clipboard, asking for the rest of a longer one first. */
    fun copy(c: Clip) {
        if (c.kind == "picture") { hub.notice = "Pictures can be copied on the laptop"; return }
        if (c.whole) hub.takeClip(c.text) else if (can && fetching == null) {
            fetching = c.id
            say("get", c.id)
            main.postDelayed({ if (fetching == c.id) { fetching = null; if (shown) hub.notice = "The laptop did not answer. Try again" } }, 10_000)
        }
    }

    fun thumb(id: String) {
        if (!can || id in thumbs || !askedThumbs.add(id)) return
        say("thumb", id)
        main.postDelayed({ if (id !in thumbs) askedThumbs -= id }, 8000)       // the laptop skips some when many are asked for at once
    }

    /** The connection came or went. */
    fun linked(on: Boolean) {
        fetching = null; askedThumbs.clear(); silent = false
        if (on) refresh() else { pages.reset(); show() }
    }

    fun told(m: JSONObject) {
        when (m.optString("op")) {
            "list" -> if (shown && pages.page(m, System.currentTimeMillis() / 1000)) { silent = false; show() }
            "changed" -> if (shown) { if (m.opt("on") == false) { pages.page(m, 0); show() } else refresh() }
            "text" -> pages.text(m)?.let { s ->
                // Sent from the laptop's page, or the answer to a tap here. Nothing else may touch this phone's clipboard.
                if (m.opt("put") == true) hub.takeClip(s, sent = true)
                else if (fetching == m.optString("id")) { fetching = null; hub.takeClip(s, cut = m.opt("cut") == true) }
            }
            "gone" -> { val id = m.optString("id"); if (fetching == id) { fetching = null; hub.notice = "It is no longer in the history" }; pages.remove(id); show() }
            "thumb" -> if (shown) picture(m.optString("d"))?.let { p ->
                if (thumbs.size >= 60) { thumbs.clear(); askedThumbs.clear() }          // the ones on screen are asked for again
                thumbs[m.optString("id").take(16)] = p
            }
        }
    }

    private fun picture(d: String): ImageBitmap? = runCatching {
        require(d.length in 1..120_000)
        val b = Base64.getDecoder().decode(d)
        val o = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(b, 0, b.size, o)
        require(o.outWidth in 1..800 && o.outHeight in 1..800)
        BitmapFactory.decodeByteArray(b, 0, b.size).asImageBitmap()
    }.getOrNull()
}
