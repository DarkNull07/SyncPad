package dev.syncpad.app.p2p

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.OpenableColumns
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import dev.syncpad.app.Hub
import dev.syncpad.app.net.Channel
import dev.syncpad.app.net.Wire
import org.json.JSONObject
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

/**
 * Files and clipboard text to and from the other phones of this laptop. Everything goes through the laptop, which
 * keeps it until the other phone took it. Either way goes on where it was after a dropout.
 * State is only written on the main thread; the work is on threads of its own.
 */
class P2p(private val ctx: Context, private val hub: Hub) {
    /** One line in the list. [peer]: the phone's own id, when it is paired directly (see peer/PeerShare). */
    class Row(item: Item, val src: Uri? = null, val text: String? = null, to: Other? = null, val secret: Boolean = false, val peer: String = "") {
        var to = to; internal set
        var item by mutableStateOf(item)
        var moved by mutableStateOf(0L)
        var uri by mutableStateOf<Uri?>(null)       // received, and can be opened
        var lost by mutableStateOf(false)           // given up for now; goes on with the next connection
        @Volatile var stop = false
        @Volatile var line: AutoCloseable? = null
        var working = false                         // on a thread, or in line for one
        @Volatile var toldAt = 0L
        val at = SystemClock.elapsedRealtime()      // when it came, to sort it among those of phones paired directly
        var born = 0L
        val canResend get() = item.out && (src != null || text != null)
    }

    class Question(val batch: String, val who: String, val clip: Boolean, val count: Int, val name: String, val size: Long)
    class Pending(val uris: List<Uri>, val text: String?)

    /** The direct way to some of the same phones (peer/PeerShare). All on the main thread. */
    internal interface Direct {
        /** Batch [d] comes through the laptop now, so it does not come directly. What the person here said to it: a state of [Item], [LATER], or "". */
        fun came(d: String, from: String): String
        /** What failed on the way through the laptop, once more. */
        fun resend(list: List<Row>): Boolean
        /** The laptop said who there is. */
        fun listed()
    }

    private class Refused(message: String) : Exception(message)
    private class Failed(val why: String) : Exception(why)

    /** Null until the laptop said who there is. */
    var others by mutableStateOf<List<Other>?>(null); private set
    var on by mutableStateOf(true); private set
    val rows = mutableStateListOf<Row>()
    /** From Android's share sheet, waiting for a phone to be chosen. */
    var pending by mutableStateOf<Pending?>(null)
    /** The laptop's window asks for this phone's clipboard for that phone. */
    var wantsClip by mutableStateOf<Other?>(null); private set
    /** Whom the files are for that are being picked right now. The page may be drawn anew, or the connection gone, before they are. */
    var choosing: Other? = null
    private var noted: String? = null                               // the question the notification was about
    private val later = mutableStateMapOf<String, Boolean>()        // questions put off or already answered

    private val main = Handler(Looper.getMainLooper())
    private val talk = Executors.newSingleThreadExecutor()
    private val up = Executors.newSingleThreadExecutor()
    private val down = Executors.newSingleThreadExecutor()
    private val jobs = AtomicInteger()
    private val done = HashSet<String>()                            // saved here, whether or not the laptop heard it
    @Volatile private var laptop: String? = null                    // whose phones and transfers these are
    internal var patience = 60_000L
    internal var direct: Direct? = null
    internal var save: (String, (OutputStream) -> Unit) -> Uri? = hub::saveTo

    /** Something is on its way, so the connection has to stay. */
    val busy get() = jobs.get() > 0

    val questions: List<Question> get() = questions(rows)
    /** The one to show as a dialog. */
    val question get() = questions.firstOrNull { it.batch !in later }

    // ---- from the hub
    fun told(m: JSONObject) {
        if (laptop != hub.current) moved()
        if (m.optString("t") == "phones") {
            val (allowed, list) = P2pWire.phones(m) ?: return
            on = allowed; others = list
            if (wantsClip != null && list.none { it.handle == wantsClip?.handle }) wantsClip = null
            direct?.listed()
            return
        }
        when (m.optString("a")) {
            "items" -> {
                P2pWire.ids(m)?.let(::again)
                P2pWire.items(m).forEach(::update)
                trim()
                ask()
            }
            "again" -> m.optJSONArray("ids")?.let { a ->
                val ids = (0 until minOf(a.length(), P2pWire.MAX_FILES)).map { a.optString(it) }
                val mine = rows.filter { it.item.id in ids }
                if (mine.isEmpty() || mine.any { !it.canResend }) hub.notice = "Choose the files here again to send them" else resend(mine)
            }
            "wantclip" -> others?.firstOrNull { it.handle == m.optString("h") }?.let {
                wantsClip = it
                if (!hub.inFront) P2pNotes.ask(ctx, "Send the clipboard to ${it.name}?")
            }
        }
    }

    /** The connection came or went. */
    fun linked(online: Boolean) { if (!online) { others = null; if (wantsClip != null) { wantsClip = null; resumed() } } }

    /** SyncPad is in front: the dialog asks now. */
    fun resumed() { noted = null; P2pNotes.unask(ctx) }

    /** Another laptop is in use now. It knows nothing of these. */
    fun moved() {
        if (laptop == hub.current && laptop != null) return
        rows.forEach { halt(it) }
        rows.clear(); later.clear(); done.clear()
        others = null; on = true; wantsClip = null; choosing = null
        resumed()
        laptop = hub.current
    }

    /** The first word after connecting: what the laptop does not know any more is gone. Questions are asked again. */
    private fun again(known: Set<String>) {
        later.clear()
        rows.forEach { r ->
            if (r.item.id.isNotEmpty() && !r.item.over && r.item.id !in known) { r.item = r.item.copy(state = Item.FAILED, why = "restarted"); halt(r) }
            r.lost = false
        }
    }

    private fun update(i: Item) {
        val r = rows.firstOrNull { it.item.id == i.id } ?: Row(i).also { rows.add(0, it) }
        // It ended here while the laptop could not hear it.
        if (r.stop && r.item.over && !i.over) return hub.link.json(P2pWire.cancel(i.id, r.item.why.takeIf { r.item.state == Item.FAILED }.orEmpty()))
        // The name that was picked here is nicer than the one that was made safe for the wire.
        r.item = i.copy(name = if (r.src != null) r.item.name else i.name, way = r.item.way.ifEmpty { i.way })
        if (!i.out && i.d.isNotEmpty() && !i.over && i.batch !in later) when (direct?.came(i.d, i.from)) {      // the person here may have answered already
            Item.ACCEPTED -> if (i.state == Item.ASKING) { later[i.batch] = true; hub.link.json(P2pWire.answer(i.batch, ok = true, always = false)) }
            Item.DECLINED -> { later[i.batch] = true; if (i.state == Item.ASKING) hub.link.json(P2pWire.answer(i.batch, ok = false, always = false)) else return cancel(r) }
            LATER -> later[i.batch] = true
        }
        if (i.over) return halt(r)
        if (!i.out && i.state == Item.ACCEPTED) take(r)
        if (i.out && !i.full && r.src != null) give(listOf(r))
    }

    private fun halt(r: Row) { r.stop = true; r.line?.close() }

    /** The other phone was not reached directly: [list], its batch [d], goes through the laptop. [back] when the laptop does not take it. */
    internal fun instead(to: Other, list: List<Row>, d: String, back: () -> Unit) {
        list.forEach { it.to = to; it.item = it.item.copy(id = "", batch = "", way = Item.MOVED) }
        rows.addAll(0, list)
        val key = UUID.randomUUID().toString().take(32)
        val one = list[0]
        announce(list, back) { if (one.text != null) P2pWire.clip(key, to.handle, one.text, one.secret, d) else P2pWire.send(key, to.handle, list.map { it.item.name to it.item.size }, d) }
    }

    private fun trim() { while (rows.size > 200) rows.remove(rows.lastOrNull { it.item.over } ?: return) }

    private fun ask() {
        val q = question
        if (q == null) { if (noted != null) resumed() }
        else if (!hub.inFront && noted != q.batch) { noted = q.batch; P2pNotes.ask(ctx, title(q)) }        // once, not with every bit of progress
    }

    fun title(q: Question) = when {
        q.clip -> "${q.who} wants to send you copied text"
        q.count == 1 -> "${q.who} wants to send you a file"
        else -> "${q.who} wants to send you ${q.count} files"
    }

    // ---- what the person does
    fun answer(q: Question, ok: Boolean, always: Boolean = false) {
        later[q.batch] = true
        hub.link.json(P2pWire.answer(q.batch, ok, always))
        ask()
    }

    /** Neither yes nor no: it stays in the list. */
    fun putOff(q: Question) { later[q.batch] = true }
    fun askAgain(batch: String) { later.remove(batch) }
    fun always(o: Other, on: Boolean) = hub.link.json(P2pWire.always(o.handle, on))
    fun dropClip() { wantsClip = null }

    fun cancel(r: Row) {
        halt(r)
        if (r.item.id.isNotEmpty()) hub.link.json(P2pWire.cancel(r.item.id))
        r.item = r.item.copy(state = Item.CANCELLED, why = if (r.item.out) "sender" else "receiver")
    }

    fun clear() { rows.removeAll { it.item.over } }

    /** What failed, once more: to the same phone, which may have a new handle since. */
    fun resend(list: List<Row>) {
        val old = list.firstOrNull { it.canResend } ?: return
        val to = others?.firstOrNull { it.handle == old.to?.handle } ?: others?.firstOrNull { it.name == old.item.who }
        if (old.peer.isNotEmpty() && direct?.resend(list) == true) { rows.removeAll(list.filter { it.item.over }); return }
        if (to == null) { hub.notice = "${old.item.who} is not in the list any more"; return }
        rows.removeAll(list.filter { it.item.over })
        if (old.text != null) sendText(to, old.text, old.secret) else send(to, list.mapNotNull { it.src })
    }

    fun sendClip(to: Other) {
        val s = hub.clipNow(); val secret = hub.clipSecret
        wantsClip = null
        if (s.isEmpty()) { hub.notice = "Nothing to send: the clipboard has no text"; return }
        sendText(to, s, secret)
    }

    fun sendText(to: Other, s: String, secret: Boolean = false) {
        if (s.length > P2pWire.MAX_TEXT) { hub.notice = "That is too much text. Send it as a file"; return }
        val r = Row(Item("", "", out = true, clip = true, name = "", size = s.length.toLong(), who = to.name), text = s, to = to, secret = secret)
        rows.add(0, r)
        val key = UUID.randomUUID().toString().take(32)
        announce(listOf(r)) { P2pWire.clip(key, to.handle, s, secret) }
    }

    /** What was picked: to the phone it was picked for, or, when that is not known any more, the page asks. */
    fun chosen(uris: List<Uri>) {
        val to = choosing
        choosing = null
        if (uris.isEmpty()) return
        if (to != null) send(to, uris) else pending = Pending(uris, null)
    }

    fun send(to: Other, uris: List<Uri>) {
        if (uris.isEmpty()) return
        if (uris.size > P2pWire.MAX_FILES) hub.notice = "Sending the first ${P2pWire.MAX_FILES}. Send the others after that"
        val take = uris.take(P2pWire.MAX_FILES)
        val host = laptop
        job(talk) {
            val new = take.map { u -> val (n, s) = about(ctx, u); Row(Item("", "", out = true, clip = false, name = P2pWire.fileName(n), size = s, who = to.name), src = u, to = to) }
            main.post {
                if (host != laptop) return@post
                rows.addAll(0, new)
                val key = UUID.randomUUID().toString().take(32)
                announce(new) { P2pWire.send(key, to.handle, new.map { it.item.name to it.item.size }) }
            }
        }
    }

    // ---- the work
    private fun job(on: java.util.concurrent.Executor, run: () -> Unit) {
        jobs.incrementAndGet()
        on.execute { try { run() } finally { main.post { jobs.decrementAndGet(); hub.mirrorEnded() } } }        // then the link may rest
    }

    /** Tells the laptop what comes, so the other phone is asked at once. The key makes saying it twice harmless. */
    private fun announce(new: List<Row>, back: (() -> Unit)? = null, message: () -> JSONObject) {
        val host = laptop
        job(talk) {
            var err = ""
            val ids = try {
                keepTrying({ new.all { it.stop } }) {
                    val ch = line(host)
                    try {
                        ch.send(message().toString().toByteArray())
                        val a = JSONObject(String(ch.recv()))
                        if (a.optString("t") != "ok") throw Refused(a.optString("s", "The laptop refused it"))
                        val l = a.getJSONArray("ids")
                        List(l.length()) { l.getString(it) }
                    } finally { ch.close() }
                }
            } catch (e: Refused) { err = P2pWire.line(e.message.orEmpty(), 200); null } catch (_: Exception) { null }
            main.post {
                if (host != laptop) return@post
                if (ids == null || ids.size != new.size) {
                    if (new.all { it.item.over }) return@post                            // cancelled here before the laptop heard of it
                    if (err.isNotEmpty() && back != null) { rows.removeAll(new.filter { !it.item.over }); return@post back() }
                    if (err.isNotEmpty()) hub.notice = err
                    new.forEach { if (!it.item.over) it.item = it.item.copy(state = Item.FAILED, why = "dropped") }
                    return@post
                }
                new.zip(ids).forEach { (r, id) ->
                    val heard = rows.firstOrNull { it.item.id == id && it !== r }        // the control connection was quicker
                    if (r.item.over) { hub.link.json(P2pWire.cancel(id)); r.item = r.item.copy(id = id) }
                    else r.item = heard?.item?.copy(name = r.item.name, way = r.item.way) ?: r.item.copy(id = id)
                    if (heard != null) rows.remove(heard)
                }
                give(new.filter { it.src != null && !it.item.over && !it.item.full })
            }
        }
    }

    private fun give(list: List<Row>) = list.forEach { r ->
        if (r.working || r.stop) return@forEach
        r.working = true
        val host = laptop
        job(up) {
            val why = runCatching { push(r, host) }.exceptionOrNull()
            main.post {
                r.working = false
                if (why is Failed) { hub.link.json(P2pWire.cancel(r.item.id, why.why)); if (!r.item.over) r.item = r.item.copy(state = Item.FAILED, why = why.why) }
                else if (why != null && why !is Refused && !r.item.over) r.lost = true
            }
        }
    }

    private fun take(r: Row) {
        if (r.item.id in done) return hub.link.json(P2pWire.saved(r.item.id))
        if (r.working || r.stop) return
        r.working = true; r.moved = 0
        val host = laptop
        job(if (r.item.clip) talk else down) {                      // text does not wait behind a big file
            val i = r.item
            val result = runCatching { if (i.clip) pullText(r, host) else pull(r, host) }
            main.post {
                r.working = false
                if (host != laptop) return@post
                val e = result.exceptionOrNull()
                if (e == null) {
                    done += i.id
                    r.uri = result.getOrNull() as? Uri
                    if (!r.item.over) r.item = r.item.copy(state = Item.DONE)
                    hub.link.json(P2pWire.saved(i.id))
                    if (!i.clip && rows.none { it !== r && it.item.batch == i.batch && !it.item.over }) hub.notice = "Saved in Downloads/SyncPad"
                } else if (e is Failed) {
                    hub.link.json(P2pWire.cancel(i.id, e.why))
                    if (!r.item.over) r.item = r.item.copy(state = Item.FAILED, why = e.why)
                } else if (e !is Refused && !r.item.over) r.lost = true
            }
        }
    }

    /** A file connection to the laptop these transfers belong to, and to no other. */
    private fun line(host: String?): Channel {
        if (host == null || hub.link.laptop?.hostId != host) throw IOException("another laptop")
        return hub.link.openChannel(Wire.FILE) ?: throw IOException("not connected")
    }

    /** Runs [step] until it succeeds, is refused, or nothing got through for [patience]. [step] calls the passed function when it moves on. */
    private fun <T> keepTrying(stopped: () -> Boolean, step: (moved: () -> Unit) -> T): T {
        var last = SystemClock.elapsedRealtime()
        while (true) {
            if (stopped()) throw Refused("stopped")
            try { return step { last = SystemClock.elapsedRealtime() } }
            catch (e: Refused) { throw e }
            catch (e: Failed) { throw e }
            catch (e: Exception) { if (SystemClock.elapsedRealtime() - last > patience) throw e }
            Thread.sleep(300)
        }
    }

    private fun <T> onLine(r: Row, host: String?, use: (Channel) -> T): T {
        val ch = line(host)
        r.line = AutoCloseable { ch.close() }
        try { if (r.stop) throw Refused("stopped"); return use(ch) } finally { r.line = null; ch.close() }
    }

    private fun json(d: ByteArray): JSONObject = JSONObject(String(d)).also { if (it.optString("t") == "err") throw Refused(it.optString("s")) }

    /** The upload. The laptop says how much of it is there already. */
    private fun push(r: Row, host: String?) = keepTrying({ r.stop }) { moved ->
        onLine(r, host) { ch ->
            val i = r.item
            ch.send(P2pWire.put(i.id).toString().toByteArray())
            val go = json(ch.recv())
            var at = go.optLong("at")
            if (!go.optBoolean("full")) {
                reading { ctx.contentResolver.openInputStream(r.src!!) ?: throw IOException("gone") }.use { src ->
                    val buf = ByteArray(256 * 1024 + 1)
                    buf[0] = Wire.DATA
                    skip(src, at, buf)
                    while (true) {
                        val n = reading { src.read(buf, 1, buf.size - 1) }
                        if (n < 0) break
                        if (n == 0) continue
                        if (i.size >= 0 && at + n > i.size) throw Failed("changed")
                        ch.send(buf, 0, n + 1)
                        at += n
                        moved(); progress(r, at, i.size)
                    }
                    if (i.size < 0) ch.send("{}".toByteArray()) else if (at != i.size) throw Failed("changed")
                }
            }
            json(ch.recv())
            Unit
        }
    }

    private fun <T> reading(f: () -> T): T = try { f() } catch (e: Exception) { throw Failed("read") }

    private fun skip(src: InputStream, count: Long, buf: ByteArray) {
        var left = count
        while (left > 0) {
            val n = reading { src.read(buf, 1, minOf(left, buf.size - 1L).toInt()) }
            if (n < 0) throw Failed("changed")
            left -= n
        }
    }

    /** The download, into one file however often the connection drops. */
    private fun pull(r: Row, host: String?): Uri? = try {
        save(r.item.name) { out ->
            var at = 0L
            keepTrying({ r.stop }) { moved ->
                onLine(r, host) { ch ->
                    ch.send(P2pWire.get(r.item.id, at).toString().toByteArray())
                    val head = json(ch.recv())
                    if (head.optString("t") != "go" || head.optLong("at", -1) != at) throw IOException("not from there")
                    while (true) {
                        val d = ch.recv()
                        if (d.isEmpty() || d[0] != Wire.DATA) {
                            if (json(d).getLong("size") != at) throw IOException("short file")
                            break
                        }
                        try { out.write(d, 1, d.size - 1) } catch (e: IOException) { throw Failed(if (ctx.filesDir.usableSpace < 32 shl 20) "space" else "save") }
                        at += d.size - 1
                        if (r.stop) throw Refused("stopped")
                        moved(); progress(r, at, r.item.size)
                    }
                }
            }
        }
    } catch (e: Refused) { throw e } catch (e: Failed) { throw e } catch (e: IOException) { throw e } catch (e: Exception) { throw Failed("save") }

    private fun pullText(r: Row, host: String?) = keepTrying({ r.stop }) {
        onLine(r, host) { ch ->
            ch.send(P2pWire.get(r.item.id, 0).toString().toByteArray())
            val m = json(ch.recv())
            val s = m.optString("s").take(P2pWire.MAX_TEXT)
            main.post { if (host == laptop) { hub.clipFromPhone(s, m.optBoolean("secret")); hub.notice = "Copied from ${r.item.who}" } }
            null
        }
    }

    private fun progress(r: Row, n: Long, size: Long) {
        val now = SystemClock.uptimeMillis()
        if (now - r.toldAt < 120 && n != size) return
        r.toldAt = now
        main.post { r.moved = n }
    }

    companion object {
        internal const val LATER = "later"

        internal fun questions(rows: List<Row>) = rows.filter { !it.item.out && it.item.state == Item.ASKING }.groupBy { it.item.batch }.map { (b, r) ->
            val i = r.map { it.item }
            Question(b, i[0].who, i[0].clip, i.size, i[0].name, if (i.any { it.size < 0 }) -1 else i.sumOf { it.size })
        }

        /** Name and size, -1 if nobody says. */
        internal fun about(ctx: Context, u: Uri): Pair<String, Long> {
            var name = u.lastPathSegment ?: "file"
            var size = -1L
            runCatching {
                ctx.contentResolver.query(u, null, null, null, null)?.use { c ->
                    if (c.moveToFirst()) {
                        c.getColumnIndex(OpenableColumns.DISPLAY_NAME).takeIf { it >= 0 }?.let { name = c.getString(it) ?: name }
                        c.getColumnIndex(OpenableColumns.SIZE).takeIf { it >= 0 && !c.isNull(it) }?.let { size = c.getLong(it) }
                    }
                }
            }
            return name to size
        }
    }
}
