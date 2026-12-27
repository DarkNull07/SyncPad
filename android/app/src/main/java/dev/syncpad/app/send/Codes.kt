package dev.syncpad.app.send

import computer.iroh.Connection
import dev.syncpad.app.net.IrohNode
import dev.syncpad.app.peer.Frames
import dev.syncpad.app.peer.PeerWire
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.io.InputStream
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicInteger

/** A file to send. [path]: its name, with the folders it goes in. [open]: from that byte on; throws if it cannot be read. */
class Source(val path: String, val size: Long, val time: Long, val now: () -> Pair<Long, Long>, val open: (Long) -> InputStream)

/** Where received files go. What is here of [key] from before stays, if it was the same list ([print]). */
interface Store {
    fun free(): Long
    fun stage(key: String): Stage
    interface Stage {
        /** Numbers that are saved, and how far the others are, if it is the same list as before. Otherwise it starts anew. */
        fun recall(print: String, sizes: List<Long>): Pair<Set<Int>, Map<Int, Long>>
        fun begin(print: String)
        fun open(n: Int, path: List<String>): Slot
        /** Everything is there. */
        fun finish()
        /** Throws away what is not complete. */
        fun drop()
    }
    interface Slot : AutoCloseable {
        val at: Long
        fun write(d: ByteArray, off: Int, len: Int)
        fun restart()
        /** It will not come. */
        fun discard()
        /** Complete: the person sees it from now on. */
        fun keep()
    }
}

enum class CodeState { OPENING, READY, FINDING, OFFERED, ACTIVE, PAUSED, DONE, OVER }

/** One transfer, as the page shows it. */
data class CodeView(
    val id: String, val out: Boolean, val code: String, val name: String, val count: Int, val size: Long, val state: CodeState, val why: String,
    val who: String = "", val done: Long = 0, val rate: Long = 0, val stalled: Boolean = false, val slow: Boolean = false, val bad: Int = 0,
    val items: List<Pair<String, Long>> = emptyList(), val once: Boolean = true, val how: Int = 1, val until: Long = 0,
    /** Sending: somebody looks at it, has begun, or has it all. */
    val looking: Boolean = false, val began: Boolean = false, val had: List<String> = emptyList(),
) {
    val live get() = state != CodeState.DONE && state != CodeState.OVER
    val moving get() = !stalled && (if (out) began && looking else state == CodeState.ACTIVE)
}

/**
 * Send with a code: files of any size to and from somebody who is not paired. See docs/PROTOCOL.md; the laptop's side is
 * sendcode.py. Pure JVM. [host] makes an endpoint for a key, [dial] connects to an id. [onChange] comes from any thread.
 */
class Codes(
    private val name: () -> String,
    private val host: (ByteArray) -> IrohNode,
    private val dial: suspend (String) -> Connection,
    private val store: Store,
    private val onChange: () -> Unit = {},
    private val onDone: (CodeView) -> Unit = {},
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO + CoroutineExceptionHandler { _, _ -> })
    private val all = CopyOnWriteArrayList<Thing>()                 // newest first
    val views: List<CodeView> get() = all.map { it.view() }

    internal class Over(val why: String) : Exception(why)
    private class Bad : IOException("nonsense")
    private class Refused(val why: String) : Exception(why)

    private abstract inner class Thing(val code: String) {
        val id = SendCode.hex(ByteArray(6).also { SecureRandom().nextBytes(it) })
        @Volatile var state = CodeState.OPENING
        @Volatile var why = ""
        var job: Job? = null
        val live get() = state != CodeState.DONE && state != CodeState.OVER
        protected val rate = Rate()
        abstract suspend fun run()
        abstract fun view(): CodeView
        abstract suspend fun stop()
    }

    /** Over a second or more, so that the time left does not jump. */
    class Rate {
        private var t = 0L; private var n = 0L; private var v = 0.0
        @Synchronized fun at(done: Long): Long {
            val now = System.nanoTime()
            if (t == 0L || done < n) { t = now; n = done } else if (now - t >= 1_000_000_000L) {
                val r = (done - n) * 1e9 / (now - t); v = if (v == 0.0) r else v * .6 + r * .4; t = now; n = done
            }
            return v.toLong()
        }
    }

    // ================================================================ sending
    private inner class Guest(val id: String, @Volatile var name: String) {
        @Volatile var c: Connection? = null
        @Volatile var talk: Frames? = null
        @Volatile var done = 0L
        @Volatile var began = false
        @Volatile var finished = false
    }

    private inner class Share(val files: List<Source>, val title: String) : Thing(SendCode.new()), IrohNode.Door {
        val size = files.sumOf { it.size }
        @Volatile var once = true
        @Volatile var how = 1
        @Volatile var until = System.currentTimeMillis() + DAY
        val guests = ConcurrentHashMap<String, Guest>()
        @Volatile var owner: String? = null
        @Volatile var node: IrohNode? = null
        private val claim = Any()

        fun set(once: Boolean, how: Int) {
            synchronized(claim) { this.once = once; owner = if (once) guests.values.firstOrNull { it.began }?.id else null }
            if (how != this.how) { this.how = how; until = when (how) { 0 -> System.currentTimeMillis() + DAY / 24; 1 -> System.currentTimeMillis() + DAY; else -> 0 } }
            onChange()
        }

        override suspend fun run() {
            try {
                val n = host(SendCode.key(code)).also { node = it }
                n.serve(SendCode.ALPN, this)
                n.online(25_000)
            } catch (e: CancellationException) { throw e } catch (_: Exception) { return end("net") }
            if (!live) return
            state = CodeState.READY; onChange()
            while (live) {
                delay(1000)
                if (until != 0L && System.currentTimeMillis() > until && guests.values.none { it.c != null && it.began && !it.finished }) end("late")
            }
        }

        override fun allowed(id: String) = live && (guests.size < MOST || guests.containsKey(id))

        override suspend fun enter(id: String, c: Connection) {
            val f = Frames(withTimeout(15_000) { c.acceptBi() })
            val m = withTimeout(15_000) { f.msg() }
            if (m.optString("a") != "hello") return
            val no = when {
                m.optInt("v") != 1 -> "version"
                owner.let { it != null && it != id } -> "taken"
                !live || until != 0L && System.currentTimeMillis() > until && !guests.containsKey(id) -> "late"
                else -> ""
            }
            if (no.isNotEmpty()) { f.json(JSONObject().put("a", "no").put("why", no)); f.finish(); delay(1000); return }
            val g = guests.getOrPut(id) { Guest(id, "") }
            g.name = who(m.optString("name"))
            val old = g.c
            g.c = c; g.talk = f
            old?.let { runCatching { it.close(0, ByteArray(0)) } }
            try {
                pages().forEach { f.json(JSONObject().put("a", "list").put("from", name()).put("count", files.size).put("size", size).put("items", it)) }
                onChange()
                coroutineScope {
                    val ear = launch { while (true) { val s = Frames(c.acceptBi()); launch { runCatching { ask(c, g, s) }; s.finish(); s.free() } } }
                    try {
                        while (true) {
                            val a = f.msg()
                            when (a.optString("a")) {
                                "at" -> { g.done = a.long("n", 0, size) }
                                "done" -> if (g.began) {
                                    g.done = size; g.finished = true
                                    f.json(JSONObject().put("a", "ok"))
                                    onDone(view().copy(who = g.name))
                                    if (once) scope.launch { delay(1000); end("", CodeState.DONE) }      // the other side hangs up first
                                }
                            }
                            onChange()
                        }
                    } finally { ear.cancel() }
                }
            } finally {
                if (g.c === c) { g.c = null; g.talk = null; onChange() }
            }
        }

        /** In frames of less than 100 KB. */
        private fun pages(): List<JSONArray> {
            val out = ArrayList<JSONArray>()
            var part = JSONArray(); var n = 0
            for (s in files) {
                val more = s.path.toByteArray().size + 60
                if (part.length() > 0 && n + more > 90_000) { out += part; part = JSONArray(); n = 0 }
                part.put(JSONArray().put(s.path.take(1500)).put(s.size).put(s.time)); n += more
            }
            return out.apply { add(part) }
        }

        /** One stream: any number of "get", one after the other. This is all a guest can do. */
        private suspend fun ask(c: Connection, g: Guest, f: Frames) {
            while (true) {
                val m = f.msg()
                if (m.optString("a") != "get") return
                val n = m.long("n", 0, files.size - 1L).toInt(); val at = m.long("at", 0, files[n].size)
                val taken = synchronized(claim) { if (owner != null && owner != g.id) true else { if (once) owner = g.id; false } }
                if (taken || !live) { f.json(JSONObject().put("a", "no").put("why", if (live) "taken" else "stopped")); continue }
                if (!g.began) { g.began = true; onChange() }
                file(c, f, files[n], at)
            }
        }

        private suspend fun file(c: Connection, f: Frames, s: Source, at: Long) {
            suspend fun no(why: String) = f.json(JSONObject().put("a", "no").put("why", why))
            fun same() = runCatching { s.now() == s.size to s.time }.getOrDefault(false)
            if (!same()) return no("changed")
            val ins = try { s.open(at) } catch (_: Exception) { return no("read") }
            ins.use {
                f.json(JSONObject().put("a", "go").put("size", s.size).put("at", at))
                val sum = MessageDigest.getInstance("SHA-256")
                var left = s.size - at
                val buf = ByteArray(FRAME + 1).also { b -> b[0] = PeerWire.DATA }
                while (left > 0) {
                    val want = minOf(left, (if (relayed(c)) SLOW else FRAME).toLong()).toInt()
                    var have = 0
                    try { while (have < want) { val r = ins.read(buf, 1 + have, want - have); if (r < 0) break; have += r } } catch (_: IOException) { return no("read") }
                    if (have != want) return no("changed")
                    sum.update(buf, 1, want)
                    f.write(buf, 0, want + 1)
                    left -= want
                }
                if (same()) f.json(JSONObject().put("a", "end").put("sha", SendCode.hex(sum.digest()))) else no("changed")
            }
        }

        suspend fun end(why: String, to: CodeState = CodeState.OVER) {
            if (!live) return
            state = to; this.why = why; onChange()
            guests.values.forEach { g -> withTimeoutOrNull(1000) { runCatching { g.talk?.json(JSONObject().put("a", "over").put("why", why.ifEmpty { "stopped" })) } } }
            delay(300)
            node?.shutdown()
            job?.cancel()
        }

        override suspend fun stop() = end("stopped")

        override fun view(): CodeView {
            val g = guests.values.firstOrNull { it.began && !it.finished } ?: guests.values.firstOrNull { it.c != null && !it.finished }
            return CodeView(id, true, code, title, files.size, size, state, why, g?.name.orEmpty(), g?.done ?: 0, if (g?.began == true && g.c != null) rate.at(g.done) else 0,
                stalled = g != null && g.began && g.c == null, slow = g?.c?.let(::relayed) == true, once = once, how = how, until = until,
                looking = g?.c != null, began = g?.began == true, had = guests.values.filter { it.finished }.map { it.name })
        }
    }

    // ================================================================ getting
    private inner class Fetch(code: String) : Thing(code) {
        init { state = CodeState.FINDING }
        @Volatile var who = ""
        @Volatile var title = ""
        @Volatile var size = 0L
        @Volatile var items: List<Pair<List<String>, Long>> = emptyList()
        private var print = ""
        val have: MutableSet<Int> = ConcurrentHashMap.newKeySet()
        val bad = ConcurrentHashMap<Int, String>()
        val part = ConcurrentHashMap<Int, Long>()
        @Volatile var stalled = false
        @Volatile var c: Connection? = null
        val yes = CompletableDeferred<Unit>()
        private val stage = store.stage(SendCode.hex(SendCode.sha("${SendCode.ALPN} $code".toByteArray())).take(16))
        val done get() = have.sumOf { items[it].second } + part.values.sum()

        override suspend fun run() {
            var lost = System.nanoTime(); var wait = 700L
            try {
                val to = IrohIds.of(SendCode.key(code))
                while (true) {
                    try {
                        c = withTimeout(20_000) { dial(to) }
                        stalled = false; onChange()
                        visit(c!!)
                        state = CodeState.DONE; onChange()
                        onDone(view())
                        return
                    } catch (e: Over) { throw e } catch (e: Bad) { throw Over("bad") } catch (e: Exception) {
                        if (e is CancellationException && job?.isActive == false) throw e
                        if (c != null) { lost = System.nanoTime(); wait = 700 }
                        hangUp()
                    }
                    if (who.isNotEmpty()) stalled = true
                    onChange()
                    if (System.nanoTime() - lost > (if (who.isEmpty()) FIND else KEEP) * 1_000_000_000L) throw Over(if (who.isEmpty()) "find" else "gone")
                    delay(wait); wait = minOf(wait * 8 / 5, 8000)
                }
            } catch (e: Over) {
                why = e.why
                val rest = why == "gone" && yes.isCompleted
                if (!rest) runCatching { stage.drop() }
                state = if (rest) CodeState.PAUSED else CodeState.OVER
            } finally { stalled = false; hangUp(); onChange() }
        }

        private fun hangUp() { c?.let { runCatching { it.close(0, ByteArray(0)) } }; c = null }

        private suspend fun visit(c: Connection) {
            val f = Frames(c.openBi())
            f.json(JSONObject().put("a", "hello").put("v", 1).put("name", name()))
            val l = ArrayList<Triple<String, Long, Long>>(); var sum = 0L; var count: Int
            var from: String
            do {
                val m = withTimeout(30_000) { f.msg() }
                if (m.optString("a") == "no" || m.optString("a") == "over") throw Over(known(m.optString("why")))
                val a = m.optJSONArray("items")
                if (m.optString("a") != "list" || a == null || a.length() == 0) throw Bad()
                count = m.long("count", 1, MAX_FILES).toInt(); from = who(m.optString("from"))
                for (i in 0 until a.length()) {
                    val e = a.optJSONArray(i) ?: throw Bad()
                    val n = (e.opt(1) as? Number)?.toLong() ?: throw Bad()
                    if (n !in 0..MAX_SIZE) throw Bad()
                    l += Triple(e.optString(0).take(2000), n, e.optLong(2)); sum += n
                }
                if (l.size > count || sum > MAX_SIZE) throw Bad()
            } while (l.size < count)
            val same = SendCode.hex(MessageDigest.getInstance("SHA-256").apply { l.forEach { update("${it.first}\n${it.second}\n${it.third}\n".toByteArray()) } }.digest())
            if (print.isNotEmpty() && print != same) throw Over("changed")
            if (print.isEmpty()) {
                print = same; size = sum; items = l.map { clean(it.first) to it.second }
                val tops = items.map { it.first[0] }.distinct()
                title = tops.singleOrNull() ?: "$count files"
                disk { stage.recall(same, l.map { it.second }) }.let { (h, p) -> have += h; part += p }
                who = from
                state = CodeState.OFFERED; onChange()
            }
            coroutineScope {
                val work = this
                var saved = false
                val ear = launch {
                    try {
                        while (true) { val m = f.msg(); if (m.optString("a") == "ok") return@launch; if (m.optString("a") == "over") throw Over(known(m.optString("why"))) }
                    } catch (e: Exception) { if (!saved) throw e }
                }
                yes.await()
                if (state != CodeState.ACTIVE) {
                    if (store.free() < size - done + SPARE) throw Over("space")
                    disk { stage.begin(print) }
                    state = CodeState.ACTIVE; onChange()
                }
                val tell = work.launch { while (true) { f.json(JSONObject().put("a", "at").put("n", done).put("files", have.size)); onChange(); delay(1000) } }
                val next = AtomicInteger()
                coroutineScope { repeat(AT_ONCE) { launch {
                    val s = Frames(c.openBi())
                    try { while (true) { val n = next.getAndIncrement(); if (n >= items.size) break; if (n !in have && !bad.containsKey(n)) one(s, n) } } finally { s.finish(); s.free() }
                } } }
                tell.cancelAndJoin()
                saved = true
                disk { stage.finish() }
                // It is all here, whether the sender hears it or not.
                withTimeoutOrNull(5000) { runCatching { f.json(JSONObject().put("a", "done")); ear.join() } }
                ear.cancel()
            }
        }

        private suspend fun one(f: Frames, n: Int) {
            val (path, size) = items[n]
            val slot = disk { stage.open(n, path) }
            try {
                var at = minOf(slot.at, size)
                if (size > 0) {
                    part[n] = at
                    f.json(JSONObject().put("a", "get").put("n", n).put("at", at))
                    val m = f.msg()
                    if (m.optString("a") == "no") throw Refused(m.optString("why"))
                    if (m.optString("a") != "go" || m.optLong("size", -1) != size || m.optLong("at", -1) != at) throw Bad()
                    val sum = MessageDigest.getInstance("SHA-256")
                    while (true) {
                        val d = f.read(MAX_FRAME)
                        if (d.isEmpty()) throw Bad()
                        if (d[0] == PeerWire.DATA) {
                            if (at + d.size - 1 > size) throw Bad()
                            disk { slot.write(d, 1, d.size - 1) }
                            sum.update(d, 1, d.size - 1)
                            at += d.size - 1; part[n] = at
                            continue
                        }
                        val e = PeerWire.json(d) ?: throw Bad()
                        if (e.optString("a") == "no") throw Refused(e.optString("why"))
                        if (e.optString("a") != "end" || at != size || e.optString("sha") != SendCode.hex(sum.digest())) { disk { slot.restart() }; throw Bad() }
                        break
                    }
                }
                disk { slot.keep() }
                have += n; part.remove(n)
            } catch (e: Refused) {
                if (e.why != "read" && e.why != "changed") throw Over(known(e.why))
                disk { slot.discard() }
                bad[n] = e.why; part.remove(n)                       // the others are still worth having
                if (bad.size == items.size) throw Over(e.why)
            } finally { runCatching { slot.close() } }
        }

        override suspend fun stop() {
            job?.cancelAndJoin()
            if (state != CodeState.DONE) runCatching { stage.drop() }
        }

        override fun view(): CodeView {
            val n = done
            return CodeView(id, false, code, title, items.size, size, state, why, who, n, if (state == CodeState.ACTIVE && !stalled) rate.at(n) else 0, stalled, c?.let(::relayed) == true, bad.size,
                items.take(200).map { it.first.joinToString("/") to it.second })
        }
    }

    // ================================================================ what the page asks
    private fun start(t: Thing): String {
        all.add(0, t)
        all.filterIndexed { i, x -> i >= 20 && !x.live }.forEach { all.remove(it) }
        t.job = scope.launch { t.run() }
        onChange()
        return t.id
    }

    /** Null if there is nothing in it to send. */
    fun offer(files: List<Source>, title: String): String? = if (files.isEmpty() || files.size > MAX_FILES) null else start(Share(files, title))
    fun set(id: String, once: Boolean, how: Int) { (find(id) as? Share)?.takeIf { it.live }?.set(once, how) }

    /** Null if it is no code or this phone's own. */
    fun get(text: String): String? {
        val code = SendCode.read(text).ifEmpty { return null }
        all.firstOrNull { it.code == code && it.live }?.let { return if (it is Share) null else it.id }
        // An earlier try has the same files here: taking its row off the list later would delete them under the new one.
        all.filter { it is Fetch && it.code == code && !it.live }.forEach { all.remove(it) }
        return start(Fetch(code))
    }
    fun accept(id: String) { (find(id) as? Fetch)?.yes?.complete(Unit) }
    /** Goes on with one that lost the sender. */
    fun again(id: String) { (find(id) as? Fetch)?.takeIf { it.state == CodeState.PAUSED }?.let { it.state = CodeState.ACTIVE; it.why = ""; it.job = scope.launch { it.run() }; onChange() } }
    /** Ends it, or takes one that is over off the list. */
    fun stop(id: String) {
        val t = find(id) ?: return
        if (t !is Share || !t.live) all.remove(t)
        scope.launch { t.stop() }
        onChange()
    }
    fun stopAll() = all.filter { it.live }.forEach { stop(it.id) }
    private fun find(id: String) = all.firstOrNull { it.id == id }

    private inline fun <T> disk(f: () -> T): T = try { f() } catch (e: IOException) { throw Over(if (store.free() < SPARE / 4) "space" else "save") }
    private fun relayed(c: Connection) = runCatching { c.paths().firstOrNull { it.isSelected }?.isRelay }.getOrNull() == true

    companion object {
        const val FRAME = 256 * 1024 - 1
        const val SLOW = 16 * 1024 - 1
        const val MAX_FILES = 20_000L
        const val MAX_SIZE = 1L shl 45
        private const val MAX_FRAME = 1 shl 20
        private const val AT_ONCE = 4
        private const val MOST = 20
        private const val DAY = 86_400_000L
        internal var SPARE = 200L shl 20
        internal var FIND = 45L
        internal var KEEP = 15 * 60L
        private val WHY = setOf("taken", "late", "stopped", "version", "changed", "read")
        fun known(w: String) = if (w in WHY) w else "bad"

        private suspend fun Frames.msg(): JSONObject = PeerWire.json(read(MAX_FRAME)) ?: throw Bad()
        private fun JSONObject.long(k: String, lo: Long, hi: Long): Long {
            val v = opt(k)
            if (v !is Int && v !is Long) throw Bad()
            return (v as Number).toLong().also { if (it !in lo..hi) throw Bad() }
        }
        private fun who(s: String) = s.filter { !it.isISOControl() && it.category != CharCategory.FORMAT }.trim().take(40).ifEmpty { "Somebody" }

        /** The parts of a name from the other side, each safe on its own; nothing leads out of the folder it is put in. */
        fun clean(p: String): List<String> = p.replace('\\', '/').split('/').map { x -> x.replace(Regex("""[:*?"<>|\u0000-\u001f\u007f]"""), "_").trim('.', ' ').take(120) }
            .filter { it.isNotEmpty() }.take(32).ifEmpty { listOf("file") }
    }
}

/** The public id of an iroh key. */
object IrohIds {
    fun of(key: ByteArray): String = computer.iroh.SecretKey.fromBytes(key).use { k -> k.public().use { it.toString() } }
}
