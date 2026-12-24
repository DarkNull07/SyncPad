package dev.syncpad.app.peer

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import dev.syncpad.app.Hub
import dev.syncpad.app.p2p.Item
import dev.syncpad.app.p2p.P2p
import dev.syncpad.app.p2p.P2pNotes
import dev.syncpad.app.p2p.P2pWire
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.security.MessageDigest
import java.util.TreeMap
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ExecutionException
import java.util.concurrent.Executor
import java.util.concurrent.FutureTask
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.ScheduledThreadPoolExecutor
import java.util.concurrent.SynchronousQueue
import java.util.concurrent.ThreadFactory
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicInteger

/**
 * Files and copied text to and from phones paired directly. The receiver fetches; a dropout goes on where it was.
 * Rows and questions are those of [P2p], so the page shows both kinds in one list.
 *
 * Everything is said on a short stream of its own and may be said twice. What the other phone has to hear waits in its
 * [Lane] until it is there. When it is not reached, but this phone's laptop is connected with it, what nobody answered
 * yet goes through the laptop instead ([consider]).
 * State is only written on the main thread; the work is on threads of its own, which end when there is none.
 */
class PeerShare internal constructor(private val ctx: Context, private val hub: Hub, private val net: PeerNet, private val book: PeerBook, private val p2p: P2p) {
    constructor(ctx: Context, hub: Hub, net: PeerNet, book: PeerBook) : this(ctx, hub, net, book, hub.p2p)

    val rows = mutableStateListOf<P2p.Row>()
    val questions: List<P2p.Question> get() = P2p.questions(rows)
    /** The one to show as a dialog. */
    val question: P2p.Question? get() = questions.firstOrNull { it.batch !in later }
    /** Something is on its way or was just offered, so the connection has to stay. */
    val busy: Boolean get() = jobs.get() > 0 || clock() < holdUntil || lanes.values.any { it.pulls.get() > 0 && !it.asleep }

    private class Refused : Exception()                                             // ended here meanwhile
    private class Moved : Exception()                                               // it comes through the laptop
    private class Failed(val why: String) : Exception(why)                          // here, and the other phone does not know
    private class Ended(val state: String, val why: String) : Exception(why)        // the other phone said so

    /** What was sent together. [id] is the only name for it that both phones know. */
    private class Batch(val id: String, val peer: String, val rows: List<P2p.Row>, val born: Long) {
        val ids = rows.map { it.item.id }
        var moved = false                           // it goes through the laptop
        var stuck = false                           // the laptop did not take it: not again
        var answered = false                        // the other phone's person said something, or it fetched: it stays here
        var heard = false                           // the other phone knows of it
        var saidAt = Long.MIN_VALUE / 2
        val open get() = rows.any { !it.item.over }
        val undecided get() = !moved && !stuck && !answered && open && rows.all { it.item.over || it.item.state == Item.ASKING }
    }

    private class Letter(val body: () -> JSONObject?, val heard: (JSONObject) -> Unit)

    /** Everything about one other phone. */
    private inner class Lane(val peer: String) {
        val mail = line(); val down = line(); val text = line()                     // text does not wait behind a big file
        val owed = LinkedHashMap<String, Letter>()
        var mailing = false
        var greeted = false
        var tries = 0
        val again = Runnable { post(this) }
        var since = 0L                              // not reached since then; 0: it was there last time
        val past = object : LinkedHashMap<String, Pair<String, String>>() { override fun removeEldestEntry(e: Map.Entry<String, Pair<String, String>>) = size > 1000 }
        val serving = AtomicInteger()
        val pulls = AtomicInteger()
        @Volatile var asleep = false                // what is being fetched waits for the other phone to come back
        @Volatile var gone = false
        private val bell = Object()
        @Volatile var rings = 0; private set
        fun ring() = synchronized(bell) { rings++; bell.notifyAll() }
        /** Until it rang since [seen], or for [ms]. */
        fun rest(seen: Int, ms: Long) { synchronized(bell) { if (rings == seen) bell.wait(ms) } }
    }

    private val main = Handler(Looper.getMainLooper())
    private val threads = ThreadFactory { r -> Thread(r, "syncpad-peer").apply { isDaemon = true } }
    private val pool = ThreadPoolExecutor(0, Int.MAX_VALUE, 15, TimeUnit.SECONDS, SynchronousQueue(), threads)
    private val timer = ScheduledThreadPoolExecutor(1, threads).apply { setKeepAliveTime(15, TimeUnit.SECONDS); allowCoreThreadTimeOut(true); removeOnCancelPolicy = true }
    private fun line() = ThreadPoolExecutor(1, 1, 15, TimeUnit.SECONDS, LinkedBlockingQueue(), threads).apply { allowCoreThreadTimeOut(true) }
    private val prepare = line()

    private val lanes = ConcurrentHashMap<String, Lane>()
    private val batches = LinkedHashMap<String, Batch>()                            // what this phone sent
    private val sources = ConcurrentHashMap<String, Source>()                       // item -> where it is read
    private val movedIn = object : LinkedHashMap<String, String>() { override fun removeEldestEntry(e: Map.Entry<String, String>) = size > 300 }       // batches that come through the laptop, and what the person here had said to them
    private val later = mutableStateMapOf<String, Boolean>()                        // questions put off
    private var noted: String? = null                                               // the question the notification was about
    private val jobs = AtomicInteger()
    @Volatile private var holdUntil = 0L

    internal var clock: () -> Long = SystemClock::elapsedRealtime
    internal var save: (String, (OutputStream) -> Unit) -> Uri? = hub::saveTo
    internal var copied: (String, Boolean) -> Unit = hub::clipFromPhone
    internal var free: () -> Long = { ctx.filesDir.usableSpace }
    internal var frame = PeerWire.FRAME
    internal var waits = WAITS

    init {
        net.onLine = { peer, line -> pool.execute { serve(peer, line) } }
        val before = net.onWay
        net.onWay = { peer, way -> before(peer, way); main.post { way(peer, way) } }
        p2p.direct = object : P2p.Direct {
            override fun came(d: String, from: String) = this@PeerShare.came(d, from)
            override fun resend(list: List<P2p.Row>) = again(list)
            override fun listed() = lanes.values.forEach(::consider)
        }
    }

    private fun lane(peer: String) = lanes.getOrPut(peer) { Lane(peer) }
    private fun job(on: Executor, run: () -> Unit) {
        jobs.incrementAndGet()
        on.execute { try { run() } finally { main.post { jobs.decrementAndGet(); hub.mirrorEnded() } } }        // then the connection may rest
    }

    /** [f] on the main thread. The answer is waited for; if that takes too long, it does not run any more. */
    private fun <T> onMain(f: () -> T): T {
        if (Looper.myLooper() == main.looper) return f()
        val t = FutureTask(f)
        main.post(t)
        try { return t.get(30, TimeUnit.SECONDS) }
        catch (e: ExecutionException) { throw IOException(e.cause) }
        catch (e: TimeoutException) { t.cancel(false); throw IOException("busy") }
    }

    // ================================================================ what the person does
    fun send(to: Peer, uris: List<Uri>) {
        if (uris.isEmpty()) return
        if (uris.size > P2pWire.MAX_FILES) hub.notice = "Sending the first ${P2pWire.MAX_FILES}. Send the others after that"
        val take = uris.take(P2pWire.MAX_FILES)
        job(prepare) {
            val new = take.map { u -> val (n, s) = P2p.about(ctx, u); P2p.Row(new(false, P2pWire.fileName(n), s, to), src = u, peer = to.id) }
            main.post { offer(to, new) }
        }
    }

    fun sendText(to: Peer, s: String, secret: Boolean = false) {
        if (s.isEmpty()) return
        if (s.length > P2pWire.MAX_TEXT) { hub.notice = "That is too much text. Send it as a file"; return }
        offer(to, listOf(P2p.Row(new(true, "", s.length.toLong(), to), text = s, peer = to.id, secret = secret)))
    }

    fun sendClip(to: Peer) {
        val s = hub.clipNow()
        if (s.isEmpty()) { hub.notice = "Nothing to send: the clipboard has no text"; return }
        sendText(to, s, hub.clipSecret)
    }

    private val random = java.security.SecureRandom()
    /** Nobody can guess it, so only the phone that was told a batch can say anything about it. */
    private fun word() = PeerWire.hex(ByteArray(16).also(random::nextBytes))
    private fun new(clip: Boolean, name: String, size: Long, to: Peer) = Item(word(), "", out = true, clip = clip, name = name, size = size, who = to.name, way = Item.DIRECT)

    private fun offer(to: Peer, new: List<P2p.Row>) {
        if (book[to.id] == null) { hub.notice = "${to.name} is not paired any more"; return }
        val b = Batch(word(), to.id, new, clock())
        new.forEach { it.born = b.born; it.item = it.item.copy(batch = key(to.id, b.id)) }
        batches[b.id] = b
        rows.addAll(0, new)
        trim(); hold()
        offer(b)
        main.postDelayed({ lanes[to.id]?.let(::consider) }, PATIENCE + 50)
        main.postDelayed(::expire, LIFE + 1000)
    }

    fun answer(q: P2p.Question, ok: Boolean, always: Boolean = false) {
        val r = rows.firstOrNull { it.item.batch == q.batch && !it.item.out } ?: return
        if (ok && always) book.edit(r.peer) { it.copy(auto = true) }
        val yes = rows.filter { !it.item.out && it.item.state == Item.ASKING && (it.item.batch == q.batch || ok && always && it.peer == r.peer) }
        yes.groupBy { it.item.batch }.forEach { (batch, list) ->
            later.remove(batch)
            list.forEach { if (ok) it.item = it.item.copy(state = Item.ACCEPTED) else finish(it, Item.DECLINED) }
            val b = batch.substringAfter(' ')
            owe(lane(r.peer), "answer $b", { PeerWire.answer(b, ok) }) { m ->
                if (m.optString("why") in setOf("gone", "unpaired")) rows.filter { it.item.batch == batch && !it.item.out }.forEach { finish(it, Item.FAILED, "restarted") }
            }
            if (ok) list.forEach(::take)                            // at once: fetching says yes as well
        }
        ask()
    }

    /** Neither yes nor no: it stays in the list. */
    fun putOff(q: P2p.Question) { later[q.batch] = true; ask() }
    fun askAgain(batch: String) { later.remove(batch) }

    fun cancel(r: P2p.Row) {
        if (r.item.over) return
        finish(r, Item.CANCELLED, if (r.item.out) "sender" else "receiver")
        tell(r)
        ask()
    }

    private fun tell(r: P2p.Row) {
        val id = r.item.id; val why = r.item.why.takeIf { r.item.state == Item.FAILED }.orEmpty()
        owe(lane(r.peer), "cancel $id", { PeerWire.cancel(id, why) }) {}
    }

    /** What failed, once more, to the same phone. */
    fun resend(list: List<P2p.Row>) { if (again(list)) rows.removeAll(list.filter { it.item.over }) }

    private fun again(list: List<P2p.Row>): Boolean {
        val old = list.firstOrNull { it.canResend } ?: return false
        val to = book[old.peer]
        if (to == null) { hub.notice = "${old.item.who} is not paired any more"; return false }
        if (old.text != null) sendText(to, old.text, old.secret) else send(to, list.mapNotNull { it.src })
        return true
    }

    fun clear() { rows.removeAll { it.item.over } }

    /** SyncPad came to the front: the dialog asks now, and what waits is tried again. */
    fun resumed() {
        noted = null; P2pNotes.unask(ctx, P2pNotes.DIRECT)
        expire()
        lanes.values.forEach { it.tries = 0; it.ring(); post(it) }
    }

    /** The phone was forgotten: what is on its way to or from it ends. */
    fun forgot(peer: String) {
        rows.filter { it.peer == peer }.forEach { finish(it, Item.CANCELLED, "unpaired") }
        lanes.remove(peer)?.let { it.gone = true; it.owed.clear(); it.ring() }
        batches.values.removeAll { it.peer == peer }
        ask()
    }

    // ================================================================ how it stands
    private fun key(peer: String, batch: String) = "${peer.take(16)} $batch"            // two phones cannot get into each other's questions

    private fun finish(r: P2p.Row, state: String, why: String = "") {
        if (r.item.over) return
        r.item = r.item.copy(state = state, why = why)
        r.lost = false
        if (r.item.out) sources.remove(r.item.id) else lane(r.peer).let { l -> l.past[r.item.id] = state to why }
        if (state != Item.DONE) halt(r)
        settle()
    }

    private fun halt(r: P2p.Row) { r.stop = true; r.line?.let { l -> pool.execute { runCatching { l.close() } } }; lanes[r.peer]?.ring() }

    private fun trim() {
        while (rows.size > 200) rows.remove(rows.lastOrNull { it.item.over } ?: break)
        while (batches.size > 300) batches.remove(batches.values.firstOrNull { it.moved || !it.open }?.id ?: break)
    }

    /** The other phone can only fetch while this one is there. So it stays for a while after each sign of life. */
    private fun hold() {
        holdUntil = clock() + HOLD
        main.removeCallbacks(let); main.postDelayed(let, HOLD + 50)
    }
    private val let = Runnable { hub.mirrorEnded() }
    private fun settle() { if (holdUntil != 0L && batches.values.none { !it.moved && it.open }) { holdUntil = 0; hub.mirrorEnded() } }

    private fun expire() {
        val now = clock()
        rows.filter { !it.item.over && it.item.state == Item.ASKING && now - it.born > if (it.item.out) LIFE else LIFE + 3600_000 }.forEach { finish(it, Item.FAILED, "expired"); if (it.item.out) tell(it) }
        ask()
    }

    private fun ask() {
        val q = question
        if (q == null) { if (noted != null) { noted = null; P2pNotes.unask(ctx, P2pNotes.DIRECT) } }
        else if (!hub.inFront && noted != q.batch) { noted = q.batch; P2pNotes.ask(ctx, p2p.title(q), P2pNotes.DIRECT) }
    }

    // ================================================================ the other phone comes and goes
    private fun way(peer: String, way: Way) {
        if (book[peer] == null) return
        val l = lanes[peer] ?: if (way == Way.NONE) return else lane(peer)
        if (way == Way.NONE) {
            if (l.since != 0L) return
            away(l)
            batches.values.filter { it.peer == peer && it.undecided }.forEach(::offer)       // is it really gone?
        } else {
            reached(l)
            if (!l.greeted) { l.greeted = true; owe(l, "hi", { PeerWire.hi() }) {} }        // the first time since SyncPad was started
            // It may have been restarted, or an answer got lost.
            again(l)
        }
    }

    /** What is not over is offered once more. */
    private fun again(l: Lane, now: Boolean = false) = batches.values.filter { it.peer == l.peer && !it.moved && it.open && (now || clock() - it.saidAt > 2000) }.forEach(::offer)

    private fun reached(l: Lane) { l.since = 0; l.tries = 0; l.ring(); post(l) }
    private fun away(l: Lane) { if (l.since == 0L) { l.since = clock(); main.postDelayed({ consider(l) }, PATIENCE + 50) } }

    /** Through the laptop, once, when the other phone is not reached but the laptop has it. Only what nobody answered yet. */
    private fun consider(l: Lane) {
        if (l.since == 0L || l.gone || !hub.online || !p2p.on) return
        val r = PeerWire.hint(l.peer)
        val to = p2p.others?.firstOrNull { it.live && it.r == r } ?: return
        val now = clock()
        batches.values.filter { it.peer == l.peer && it.undecided && now - maxOf(it.born, l.since) >= PATIENCE }.forEach { b ->
            val list = b.rows.filter { !it.item.over }
            val items = list.map { it.item }
            b.moved = true
            l.owed.remove("offer ${b.id}")
            rows.removeAll(list)
            p2p.instead(to, list, b.id) {
                // The laptop took nothing, so the other phone heard nothing: it waits here again.
                b.moved = false; b.stuck = true
                list.zip(items).forEach { (r, i) -> r.item = if (r.item.over) i.copy(state = r.item.state, why = r.item.why) else i }
                rows.addAll(0, list.filter { !it.item.over })
                if (b.open) offer(b)
            }
            settle()
        }
    }

    /** What comes through the laptop now is not asked about, shown or fetched here as well. */
    private fun came(d: String, from: String): String {
        val list = rows.filter { !it.item.out && it.item.batch.endsWith(" $d") }
        if (list.isEmpty()) return movedIn.getOrPut(d) { if (book.all.any { it.auto && PeerWire.hint(it.id) == from }) Item.ACCEPTED else "" }
        val states = list.map { it.item.state }
        val said = when {
            Item.ACCEPTED in states -> Item.ACCEPTED
            Item.ASKING in states -> if (list[0].item.batch in later) P2p.LATER else ""
            Item.FAILED in states -> ""
            else -> Item.DECLINED
        }
        movedIn[d] = said
        list.forEach(::halt)
        rows.removeAll(list)
        ask()
        return said
    }

    // ================================================================ short messages
    private fun offer(b: Batch) = owe(lane(b.peer), "offer ${b.id}", {
        val open = b.rows.filter { !it.item.over }
        if (b.moved || open.isEmpty()) null else { b.saidAt = clock(); PeerWire.offer(b.id, open.map { it.item }) }
    }) { m ->
        if (m.optString("a") != "answer") {
            val why = m.optString("why")
            b.rows.forEach { finish(it, Item.FAILED, if (why == "full" || why == "unpaired") why else "old") }
            return@owe
        }
        b.heard = true
        if (b.open) hold()
        PeerWire.states(m).forEach { s -> b.rows.firstOrNull { it.item.id == s.id && !it.item.over }?.let { r ->
            when (s.state) {
                Item.ASKING -> if (r.line == null) r.item = r.item.copy(state = Item.ASKING)       // also when it was restarted and asks again
                Item.ACCEPTED -> { b.answered = true; r.item = r.item.copy(state = Item.ACCEPTED) }
                Item.DECLINED, Item.DONE -> { b.answered = true; finish(r, s.state) }
                Item.CANCELLED, Item.FAILED -> ended(r, s.why)
            }
        } }
    }

    /** The receiving phone gave up on it. */
    private fun ended(r: P2p.Row, why: String) = if (why in PeerWire.RECEIVER) finish(r, Item.FAILED, why) else finish(r, Item.CANCELLED, "receiver")

    /** The other phone has to hear this, now or once it is there. */
    private fun owe(l: Lane, key: String, body: () -> JSONObject?, heard: (JSONObject) -> Unit) {
        if (book[l.peer] == null) return
        l.owed.remove(key)
        l.owed[key] = Letter(body, heard)
        while (l.owed.size > 600) l.owed.remove(l.owed.keys.first())
        l.tries = 0
        post(l)
    }

    private fun post(l: Lane) {
        main.removeCallbacks(l.again)
        if (l.mailing || l.owed.isEmpty() || l.gone) return
        l.mailing = true
        job(l.mail) {
            val ok = try { deliver(l); true } catch (_: Exception) { false }
            main.post {
                l.mailing = false
                if (l.owed.isEmpty()) return@post
                if (ok) return@post post(l)
                RETRY.getOrNull(l.tries++)?.let { main.postDelayed(l.again, it) }       // after these, only a sign of life
            }
        }
    }

    private fun deliver(l: Lane) {
        var t: Talk? = null
        try {
            while (true) {
                val (key, letter) = onMain { l.owed.entries.firstOrNull()?.let { away(l); it.key to it.value } } ?: return
                val on = t ?: Talk(net.open(l.peer) ?: throw IOException("not there"), 15_000).also { t = it }
                // Asked right before it leaves: it may have been cancelled, or gone to the laptop, while the phone was called.
                val body = onMain { if (l.owed[key] !== letter) null else letter.body().also { if (it == null) l.owed.remove(key) } } ?: continue
                on.say(body)
                val m = on.hear()
                onMain {
                    l.since = 0; l.tries = 0
                    if (l.owed[key] === letter) { l.owed.remove(key); letter.heard(m) }
                }
            }
        } finally { t?.close() }
    }

    /** A stream the other phone opened: one or more messages, each with its answer. The other phone hangs up. */
    private fun serve(peer: String, line: Line) {
        val l = runCatching { onMain { if (book[peer] == null) null else lane(peer) } }.getOrNull()
        if (l == null) { runCatching { line.close() }; return }
        if (l.serving.incrementAndGet() > 16) { l.serving.decrementAndGet(); runCatching { line.close() }; return }
        jobs.incrementAndGet()
        try {
            Talk(line, 20_000).use { t ->
                onMain { reached(l) }
                while (true) {
                    val m = t.hear()
                    if (m.optString("a") == "get") { if (!give(l, t, PeerWire.id(m.optString("id")), m.optLong("at", -1))) return }
                    else t.say(onMain { told(l, m) } ?: return)
                }
            }
        } catch (_: Exception) {                                    // it hung up, or the connection is gone
        } finally {
            l.serving.decrementAndGet()
            main.post { jobs.decrementAndGet(); hub.mirrorEnded() }
        }
    }

    private fun told(l: Lane, m: JSONObject): JSONObject? {
        if (l.gone) return PeerWire.no("unpaired")
        val id = PeerWire.id(m.optString("id"))
        when (m.optString("a")) {
            "hi" -> again(l, now = true)
            "offer" -> return offered(l, m)
            "answer" -> {
                val b = batches[m.optString("b")]?.takeIf { it.peer == l.peer } ?: return PeerWire.no("gone")
                if (b.moved) return PeerWire.no("moved")
                b.answered = true; b.heard = true
                val ok = m.opt("ok") == true
                b.rows.filter { it.item.state == Item.ASKING }.forEach { if (ok) it.item = it.item.copy(state = Item.ACCEPTED) else finish(it, Item.DECLINED) }
                if (ok) hold()
            }
            "saved" -> mine(l, id)?.let { if (it.item.full) finish(it, Item.DONE) }         // said again, because the stream ended right after the last byte
            "cancel" -> {
                mine(l, id)?.let { batch(it)?.answered = true; ended(it, m.optString("why")) }
                val r = rows.firstOrNull { !it.item.out && it.peer == l.peer && it.item.id == id }
                val why = m.optString("why")
                if (r != null) { if (why in PeerWire.SENDER) finish(r, Item.FAILED, why) else finish(r, Item.CANCELLED, "sender") }
                else if (id.isNotEmpty() && id !in l.past) l.past[id] = Item.CANCELLED to "sender"      // its offer may still be on the way
                ask()
            }
            else -> return null
        }
        return PeerWire.ok()
    }

    /** What this phone sends to that one, and nobody else's. */
    private fun mine(l: Lane, id: String) = batches.values.firstOrNull { it.peer == l.peer && !it.moved && id in it.ids }?.rows?.firstOrNull { it.item.id == id && !it.item.over }
    private fun batch(r: P2p.Row) = batches[r.item.batch.substringAfter(' ')]

    private fun offered(l: Lane, m: JSONObject): JSONObject {
        val p = book[l.peer] ?: return PeerWire.no("unpaired")
        val o = PeerWire.offer(m, p.name) { key(l.peer, it) } ?: return PeerWire.no("bad")
        if (o.batch in movedIn) return PeerWire.states(o.batch, o.items.map { PeerWire.State(it.id, Item.MOVED, "") })
        fun known(id: String) = rows.firstOrNull { !it.item.out && it.peer == l.peer && it.item.id == id }
        val new = o.items.filter { known(it.id) == null && it.id !in l.past }
        // A batch that somebody may have said yes to does not grow.
        if (new.size == o.items.size && rows.none { !it.item.out && it.item.batch == new[0].batch }) {
            if (rows.count { !it.item.out && it.peer == l.peer && !it.item.over } + new.size > MAX_WAITING) return PeerWire.no("full")
            rows.addAll(0, new.map { i -> P2p.Row(if (p.auto) i.copy(state = Item.ACCEPTED) else i, peer = l.peer).also { it.born = clock() } })
            trim()
        }
        ask()
        return PeerWire.states(o.batch, o.items.map { i ->
            val r = known(i.id)
            if (r?.item?.state == Item.ACCEPTED) take(r)
            val (state, why) = r?.item?.let { it.state to it.why } ?: l.past[i.id] ?: (Item.CANCELLED to "")
            PeerWire.State(i.id, state, why)
        })
    }

    // ================================================================ sending: the other phone fetches
    /** Where one file or text is read. Each dropout opens it again, and it must be the same then. */
    private inner class Source(val r: P2p.Row) {
        private var stamp: String? = null
        private val points = TreeMap<Long, MessageDigest>()         // the sum up to there, so that a dropout does not cost reading it all again
        val size: Long; private val text = r.text?.toByteArray()
        init { size = text?.size?.toLong() ?: r.item.size }

        private fun open(): InputStream = text?.let(::ByteArrayInputStream) ?: ctx.contentResolver.openInputStream(r.src!!) ?: throw IOException("gone")

        /** When it was changed last, "" if nobody says. */
        private fun stampNow(): String = if (text != null) "" else runCatching {
            ctx.contentResolver.query(r.src!!, null, null, null, null)?.use { c ->
                val at = c.getColumnIndex("last_modified").takeIf { it >= 0 } ?: c.getColumnIndex("date_modified")
                if (at >= 0 && c.moveToFirst() && !c.isNull(at)) c.getString(at) else ""
            }
        }.getOrNull().orEmpty()

        /** Reads from byte [at] to the end, a frame at a time. */
        @Synchronized fun read(at: Long, a: Ahead) {
            val now = stampNow()
            if (stamp != null && stamp != now) throw Failed("changed")
            stamp = now
            open().use { src ->
                val point = points.floorEntry(at)
                var sum = MessageDigest.getInstance("SHA-256")
                var pos = 0L
                val old = ByteArray(if (at > 0) 256 * 1024 else 0)
                fun over(to: Long) {
                    while (pos < to) {
                        if (a.closed) return
                        val n = src.read(old, 0, minOf(to - pos, old.size.toLong()).toInt())
                        if (n < 0) throw Failed("changed")
                        sum.update(old, 0, n); pos += n
                    }
                }
                if (point != null) {
                    if (now.isNotEmpty()) while (pos < point.key) {
                        val n = src.skip(point.key - pos)
                        if (n > 0) pos += n else if (src.read() < 0) throw Failed("changed") else pos++
                    } else {
                        // Nobody says whether it changed, so what went out already is looked at once more.
                        over(point.key)
                        if (!a.closed && !(sum.clone() as MessageDigest).digest().contentEquals((point.value.clone() as MessageDigest).digest())) throw Failed("changed")
                    }
                    sum = point.value.clone() as MessageDigest
                }
                over(at)
                while (true) {
                    val buf = a.empty()
                    if (a.closed) return
                    var n = 0
                    while (n < buf.size - 1) { val k = src.read(buf, 1 + n, buf.size - 1 - n); if (k < 0) break; n += k }
                    if (n == 0) break
                    sum.update(buf, 1, n)
                    val was = pos
                    pos += n
                    if (size >= 0 && pos > size) throw Failed("changed")
                    if (was / STEP != pos / STEP) runCatching { points[pos] = sum.clone() as MessageDigest; if (points.size > 2000) points.pollFirstEntry() }
                    a.put(Piece(buf, n))
                    if (n < buf.size - 1) break
                }
                if (size >= 0 && pos != size || stampNow() != now) throw Failed("changed")
                a.put(Piece(end = pos, sha = PeerWire.hex(sum.digest())))
            }
        }
    }

    private class Piece(val buf: ByteArray? = null, val len: Int = 0, val end: Long = 0, val sha: String = "", val why: String = "")

    /** Reads and adds up ahead of the network, on a thread of its own. */
    private inner class Ahead(src: Source, at: Long, size: Int) : AutoCloseable {
        val full = ArrayBlockingQueue<Piece>(DEPTH + 2)
        private val free = ArrayBlockingQueue<ByteArray>(DEPTH + 2)
        @Volatile var closed = false; private set
        private val length = size + 1
        init {
            repeat(DEPTH) { free.add(ByteArray(if (it == 0) length else 0)) }
            pool.execute { try { src.read(at, this) } catch (e: Failed) { full.offer(Piece(why = e.why)) } catch (_: Exception) { full.offer(Piece(why = "read")) } }
        }
        fun empty(): ByteArray = free.take().let { if (it.size == length) it else ByteArray(length) }        // a small file needs only one
        fun put(p: Piece) { full.offer(p) }
        fun back(b: ByteArray) { free.offer(b) }
        override fun close() { closed = true; free.offer(ByteArray(0)) }
    }

    /** One file or text to the phone that asks for it. True if the stream may be used for more. */
    private fun give(l: Lane, t: Talk, id: String, at: Long): Boolean {
        var no = "gone"
        val r = onMain {
            val b = batches.values.firstOrNull { it.peer == l.peer && id in it.ids }
            val r = b?.rows?.firstOrNull { it.item.id == id }
            when {
                b?.moved == true -> { no = "moved"; null }
                r == null -> null
                r.item.over -> { if (r.item.state == Item.CANCELLED) no = "cancelled" else if (r.item.why in PeerWire.SENDER) no = r.item.why; null }
                else -> {
                    b.answered = true                               // only its person could make it ask for this
                    r.item = r.item.copy(state = Item.ACCEPTED, full = false)
                    r.line?.let { old -> pool.execute { runCatching { old.close() } } }         // the newest one counts
                    r.line = t; r.lost = false; r.moved = at.coerceAtLeast(0)
                    hold()
                    r
                }
            }
        } ?: run { t.say(PeerWire.no(no)); return true }
        val src = sources.getOrPut(id) { Source(r) }
        val end = CountDownLatch(1)
        var said: JSONObject? = null                                // the last word of the other phone; null if the stream broke
        try {
            if (at < 0 || src.size in 0 until at) throw Failed("changed")
            t.say(PeerWire.go(src.size, at, r.secret))
            // It says how far it is, which is more honest than how much went into the pipe.
            pool.execute {
                try {
                    while (said == null) { val m = t.hear(); if (m.optString("a") == "at") progress(r, m.optLong("n").coerceIn(0, Long.MAX_VALUE)) else said = m }
                } catch (_: Exception) { t.close() } finally { end.countDown() }
            }
            t.quiet = 60_000
            Ahead(src, at, if (net.way(l.peer) == Way.RELAY) PeerWire.FRAME_SLOW else if (src.size in 0 until frame) maxOf(1, src.size.toInt()) else frame).use { a ->
                while (true) {
                    val p = a.full.poll(4, TimeUnit.SECONDS)
                    if (p == null) { t.send(EMPTY, 1); continue }               // a slow source: this side is still here
                    if (p.why.isNotEmpty()) throw Failed(p.why)
                    if (p.buf == null) {
                        onMain { if (!r.item.over) r.item = r.item.copy(full = true) }
                        t.say(PeerWire.end(p.end, p.sha))
                        break
                    }
                    p.buf[0] = PeerWire.DATA
                    t.send(p.buf, p.len + 1)
                    a.back(p.buf)
                }
            }
            t.quiet = 300_000                                       // what is still in the pipe has to get through a slow relay
            end.await()
            val m = said ?: throw IOException("gone")
            onMain { if (m.optString("a") == "saved") finish(r, Item.DONE) else if (m.optString("a") == "cancel") ended(r, m.optString("why")) }
            t.say(PeerWire.ok())
            t.quiet = 20_000
            return true
        } catch (e: Failed) {
            main.post { finish(r, Item.FAILED, e.why); tell(r) }
            runCatching { t.say(PeerWire.no(e.why)); t.quiet = 5000; end.await(5, TimeUnit.SECONDS) }
            return false
        } finally {
            main.post { if (r.line === t) { r.line = null; if (!r.item.over) { r.lost = true; hold() } } }
        }
    }

    // ================================================================ receiving
    private fun take(r: P2p.Row) {
        if (r.working || r.stop || r.item.over) return
        val l = lane(r.peer)
        r.working = true; r.moved = 0
        l.pulls.incrementAndGet()
        (if (r.item.clip) l.text else l.down).execute {
            val result = runCatching { if (r.stop) throw Refused(); if (r.item.clip) pullText(r, l) else pull(r, l) }
            l.pulls.decrementAndGet()
            main.post {
                r.working = false
                when (val e = result.exceptionOrNull()) {
                    null -> {
                        r.uri = result.getOrNull()
                        val over = r.item.over
                        finish(r, Item.DONE)
                        if (!over && !r.item.clip && rows.none { it !== r && it.item.batch == r.item.batch && !it.item.over }) hub.notice = "Saved in Downloads/SyncPad"
                    }
                    is Failed -> if (!r.item.over) { finish(r, Item.FAILED, e.why); tell(r) }
                    is Ended -> finish(r, e.state, e.why)
                    is Moved -> if (!r.item.over) r.lost = true      // the laptop brings it, or it is offered here once more
                    else -> {}
                }
                hub.mirrorEnded()
            }
        }
    }

    /** Into one file, however often the connection drops. It is only kept when size and sum are right. */
    private fun pull(r: P2p.Row, l: Lane): Uri? {
        if (r.item.size > 0 && r.item.size + SPARE > free()) throw Failed("space")
        var t: Talk? = null
        try {
            val uri = save(r.item.name) { out -> t = fetch(r, l, out, Long.MAX_VALUE).first }
            t?.let { confirm(r, l, it) }
            t = null
            return uri
        } catch (e: Exception) {
            throw if (e is Refused || e is Failed || e is Ended || e is Moved) e else Failed(if (free() < SPARE) "space" else "save")
        } finally { t?.close() }
    }

    private fun pullText(r: P2p.Row, l: Lane): Uri? {
        val out = ByteArrayOutputStream()
        val (t, secret) = fetch(r, l, out, PeerWire.TEXT_BYTES)
        try { onMain { if (!r.item.over) { copied(String(out.toByteArray()).take(P2pWire.MAX_TEXT), secret); hub.notice = "Copied from ${r.item.who}" } } }
        catch (e: Exception) { t.close(); throw Failed("save") }
        confirm(r, l, t)
        return null
    }

    /** Tells the sender that it is saved, while the next file is on its way already. */
    private fun confirm(r: P2p.Row, l: Lane, t: Talk) = job(pool) {
        val id = r.item.id
        try { t.say(PeerWire.saved(id)); t.hear() } catch (_: Exception) { main.post { owe(l, "saved $id", { PeerWire.saved(id) }) {} } }
        t.close()
    }

    /** Writes and adds up behind the network, on a thread of its own. */
    private inner class Sink(private val out: OutputStream) : AutoCloseable {
        private val q = ArrayBlockingQueue<ByteArray>(DEPTH)
        private val sum = MessageDigest.getInstance("SHA-256")
        private val end = CountDownLatch(1)
        private var ended = false
        @Volatile private var error = false
        var at = 0L; private set
        init {
            pool.execute {
                while (true) {
                    val d = q.take()
                    if (d.isEmpty()) break
                    if (!error) try { sum.update(d, 1, d.size - 1); out.write(d, 1, d.size - 1) } catch (_: Exception) { error = true }
                }
                end.countDown()
            }
        }
        private fun check() { if (error) throw Failed(if (free() < SPARE) "space" else "save") }
        fun put(d: ByteArray) { check(); q.put(d); at += d.size - 1 }
        /** Everything is written, and this is its sum. */
        fun sum(): String { close(); check(); return PeerWire.hex(sum.digest()) }
        override fun close() { if (!ended) { ended = true; q.put(ByteArray(0)) }; end.await() }
    }

    /** All of it, over as many connections as it takes. The stream it ended on is still open, to say that it is saved. */
    private fun fetch(r: P2p.Row, l: Lane, out: OutputStream, most: Long): Pair<Talk, Boolean> = Sink(out).use { sink ->
        var tries = 0
        var since = clock()
        while (true) {
            if (r.stop || l.gone) throw Refused()
            val seen = l.rings
            try { return@use attempt(r, l, sink, most) { tries = 0; since = clock() } }
            catch (e: IOException) { if (r.stop) throw Refused() }
            if (clock() - since > LIFE) throw Failed("dropped")
            val wait = waits.getOrNull(tries++)
            Thread.sleep(100)
            if (tries > 1) main.post { if (!r.item.over) r.lost = true }
            if (wait == null) { l.asleep = true; main.post { hub.mirrorEnded() } }      // nothing is held for it any more
            try { l.rest(seen, wait ?: (LIFE / 24)) } finally { l.asleep = false }
            if (l.rings != seen) tries = minOf(tries, 2)
        }
        @Suppress("UNREACHABLE_CODE") error("")
    }

    private fun attempt(r: P2p.Row, l: Lane, sink: Sink, most: Long, moved: () -> Unit): Pair<Talk, Boolean> {
        val i = r.item
        val t = Talk(net.open(l.peer) ?: throw IOException("not there"), 25_000)
        r.line = t
        var ok = false
        try {
            if (r.stop) throw Refused()
            t.say(PeerWire.get(i.id, sink.at))
            val head = heard(t.hear())
            if (head.optString("a") != "go" || head.optLong("at", -1) != sink.at) throw IOException("not from there")
            var told = System.nanoTime()
            while (true) {
                val d = t.recv()
                if (r.stop) throw Refused()
                if (d.isNotEmpty() && d[0] == PeerWire.DATA) {
                    if (d.size == 1) continue                       // it is only still there
                    if (sink.at + d.size - 1 > (if (i.clip || i.size < 0) most else i.size)) throw Failed("changed")
                    sink.put(d)
                    moved()
                    if (r.lost) main.post { r.lost = false }
                    progress(r, sink.at)
                    val now = System.nanoTime()
                    if (now - told > 300_000_000) { told = now; t.say(PeerWire.at(sink.at)) }
                } else {
                    val m = heard(PeerWire.json(d) ?: throw IOException("nonsense"))
                    val sum = sink.sum()
                    if (m.optString("a") != "end" || m.optLong("size", -1) != sink.at || !i.clip && i.size >= 0 && i.size != sink.at) throw Failed("changed")
                    if (m.optString("sha") != sum) throw Failed("hash")
                    ok = true
                    return t to head.optBoolean("secret")
                }
            }
        } finally { r.line = null; if (!ok) t.close() }
    }

    /** What the sender says, unless it is that there is nothing to have. */
    private fun heard(m: JSONObject): JSONObject {
        if (m.optString("a") != "no") return m
        val why = m.optString("why")
        throw when (why) {
            "moved" -> Moved()
            "cancelled" -> Ended(Item.CANCELLED, "sender")
            in PeerWire.SENDER, "unpaired" -> Ended(Item.FAILED, why)
            else -> Ended(Item.FAILED, "restarted")
        }
    }

    private fun progress(r: P2p.Row, n: Long) {
        val now = SystemClock.uptimeMillis()
        if (now - r.toldAt < 120 && n != r.item.size) return
        r.toldAt = now
        main.post { r.moved = n }
    }

    /** A stream that is closed when nothing moves on it for [quiet] ms, so nobody waits for ever for a phone that is gone. */
    private inner class Talk(private val line: Line, @Volatile var quiet: Long) : AutoCloseable {
        @Volatile private var last = System.nanoTime()
        @Volatile private var ended = false
        @Volatile private var task: ScheduledFuture<*> = timer.schedule(::look, 5, TimeUnit.SECONDS)
        private fun look() {
            if (ended) return
            if ((System.nanoTime() - last) / 1_000_000 >= quiet) pool.execute { close() } else task = timer.schedule(::look, 5, TimeUnit.SECONDS)
        }
        fun send(d: ByteArray, len: Int = d.size) { line.send(d, 0, len); last = System.nanoTime() }
        fun recv(): ByteArray = line.recv().also { last = System.nanoTime() }
        fun say(m: JSONObject) = send(m.toString().toByteArray())
        fun hear(): JSONObject = PeerWire.json(recv()) ?: throw IOException("nonsense")
        override fun close() { ended = true; task.cancel(false); runCatching { line.close() } }
    }

    internal companion object {
        const val PATIENCE = 8000L                                  // before the laptop is asked to help
        const val HOLD = 120_000L
        const val LIFE = 24 * 3600_000L
        const val MAX_WAITING = 200
        const val SPARE = 64L shl 20                                // of this phone's storage, stays free
        const val STEP = 16L shl 20
        const val DEPTH = 6
        val RETRY = listOf(3000L, 8000, 15_000, 30_000)
        val WAITS = listOf(200L, 1000, 2000, 4000, 8000, 15_000, 30_000)
        val EMPTY = byteArrayOf(PeerWire.DATA)
    }
}
