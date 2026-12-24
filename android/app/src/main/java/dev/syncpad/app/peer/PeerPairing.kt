package dev.syncpad.app.peer

import computer.iroh.Connection
import dev.syncpad.app.net.Addrs
import dev.syncpad.app.net.IrohNode
import dev.syncpad.app.p2p.P2pWire
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.cancelChildren
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import kotlin.concurrent.thread

/**
 * Pairing by a scanned code. iroh proves to the one who scans that it reached the phone whose code it was; the secret
 * proves to the one who shows that the other has seen the code; and its person says yes. See docs/PROTOCOL.md.
 *
 * `why`: "" it worked, "late" nobody came or answered in time, "declined" the other person said no or stopped,
 * "unreachable", "used" somebody was faster or the code is not shown any more, "self" one's own code, "old" too old or replaced by a newer one.
 * Whoever calls [cancel] hears nothing more.
 */
internal class PeerPairing(
    private val scope: CoroutineScope, private val node: IrohNode, private val name: () -> String,
    private val detours: (List<String>) -> List<Detour>, private val call: () -> Unit, private val store: (Peer) -> Unit, private val life: Long = 120_000,
) {
    @Volatile private var shown: Invite? = null
    @Volatile private var joining: Job? = null
    @Volatile private var scanned: PeerCode? = null
    /** Where the phone that shows the scanned code was found nearby; the addresses in the code may be older than the network. */
    private val near = MutableStateFlow<Set<String>>(emptySet())
    /** The other end of a link of just two phones, "" if there is none or it is not known. */
    @Volatile var link = ""
        set(v) { field = v; scanned?.let { linked(it) } }

    private fun linked(c: PeerCode) { val l = link; if (l.isNotEmpty()) near.update { it + c.addrs.mapNotNull { a -> Addrs.split(a)?.second }.distinct().map { p -> "$l:$p" } } }

    /** For [Nearby]: the two do not know each other's id yet, or only one does, but both know the secret. */
    fun pairs(): List<Nearby.Pair> = listOfNotNull(shown?.code?.let { Nearby.Pair(it.id, it.secret) }, scanned?.let { Nearby.Pair(it.secret, it.id) })

    /** True if this was about pairing. */
    fun found(who: String, addr: String): Boolean {
        val c = scanned
        if (c != null && who == c.id) { if (Addrs.clean(listOf(addr)).isNotEmpty() && near.value.size < 6) near.update { it + addr }; return true }
        return who == shown?.code?.secret
    }

    @Synchronized fun invite(ask: (String, (Boolean) -> Unit) -> Unit, done: (Peer?, String) -> Unit): PeerCode? {
        cancel()
        val me = node.id.ifEmpty { return null }
        val secret = PeerCodes.hex(ByteArray(16).also { SecureRandom().nextBytes(it) })
        val code = PeerCode(me, secret, P2pWire.line(name(), 40).ifEmpty { "Phone" }, node.relay, node.locals().take(3), System.currentTimeMillis() + life)
        val i = Invite(code, ask, done)
        shown = i
        node.serve(ALPN, i)
        i.timer = scope.launch {
            // Only this phone knows where the other end of their link is, so it is the one to call, until the code was scanned.
            launch { while (true) { if (link.isNotEmpty()) call(); delay(6000) } }
            delay(life)
            i.end(null, "late")
        }
        return code
    }

    @Synchronized fun cancel() {
        shown?.cancel()
        joining?.cancel()
        joining = null
        scanned = null
    }

    private fun tell(done: (Peer?, String) -> Unit, p: Peer?, why: String) { thread(isDaemon = true, name = "syncpad-paired") { done(p, why) } }

    private fun mine(t: String) = JSONObject().put("t", t).put("name", P2pWire.line(name(), 40)).put("relay", node.relay).put("addrs", JSONArray(node.locals()))

    /** The other phone as it described itself. The id is the one iroh proved. */
    private fun peer(id: String, m: JSONObject) = where(m).let { (relay, addrs) -> Peer(id, P2pWire.line(m.optString("name"), 40).ifEmpty { "Phone" }, relay = relay, addrs = addrs, seen = System.currentTimeMillis()) }

    private inner class Invite(val code: PeerCode, val ask: (String, (Boolean) -> Unit) -> Unit, val done: (Peer?, String) -> Unit) : IrohNode.Door {
        var timer: Job? = null
        private val over = AtomicBoolean()
        private val taken = AtomicBoolean()
        private val wrong = AtomicInteger()
        private val inside = AtomicInteger()
        private val said = CompletableDeferred<String>()

        fun end(p: Peer?, why: String) { if (close()) tell(done, p, why) }
        fun cancel() { if (close()) said.complete("declined") }

        private fun close(): Boolean {
            if (!over.compareAndSet(false, true)) return false
            timer?.cancel()
            synchronized(this@PeerPairing) { if (shown === this) { shown = null; node.serve(ALPN, null) } }
            return true
        }

        override fun allowed(id: String) = !over.get() && inside.get() < 4

        override suspend fun enter(id: String, c: Connection) {
            inside.incrementAndGet()
            try {
                val f = withTimeoutOrNull(HELLO) { Frames(c.acceptBi()) } ?: return
                try { greet(id, c, f) } finally { f.free() }
            } finally { inside.decrementAndGet() }
        }

        private suspend fun greet(id: String, c: Connection, f: Frames) {
            val m = withTimeoutOrNull(HELLO) { f.json() } ?: return
            if (!MessageDigest.isEqual(m.optString("proof").toByteArray(), PeerCodes.proof(code.secret, code.id, id).toByteArray())) {
                if (wrong.incrementAndGet() >= TRIES) end(null, "old")
                return no(c, f, "old")
            }
            if (over.get() || !taken.compareAndSet(false, true)) return no(c, f, "used")
            timer?.cancel()                                   // it was scanned in time; now the person has a moment
            val left = scope.launch { val why = runCatching { c.closed() }.getOrDefault(""); said.complete(if (STOPPED in why) "declined" else "unreachable") }
            val who = peer(id, m)
            thread(isDaemon = true, name = "syncpad-ask") { ask(who.name) { yes -> said.complete(if (yes) "" else "declined") } }
            val why = withTimeoutOrNull(maxOf(code.until - System.currentTimeMillis(), ANSWER)) { said.await() } ?: "late"
            left.cancel()
            if (why.isNotEmpty() || over.get()) {
                end(null, why)
                return no(c, f, why.ifEmpty { "declined" })
            }
            // Kept once the other has kept it, so that not only one of them believes in it.
            val kept = withTimeoutOrNull(HELLO) { runCatching { f.json(mine("paired")); f.json().optString("t") == "saved" }.getOrDefault(false) } ?: false
            if (kept) store(who)
            end(who.takeIf { kept }, if (kept) "" else "unreachable")
        }

        private suspend fun no(c: Connection, f: Frames, why: String) {
            runCatching { f.json(JSONObject().put("t", "no").put("why", why)); f.finish() }
            withTimeoutOrNull(3000) { runCatching { c.closed() } }        // it hangs up once it has read that
        }
    }

    @Synchronized fun join(code: PeerCode, done: (Peer?, String) -> Unit) {
        cancel()
        // The other phone knows best whether the code is still good; clocks can differ by minutes.
        if (System.currentTimeMillis() > code.until + 600_000) return tell(done, null, "old")
        if (code.id == node.id) return tell(done, null, "self")
        near.value = emptySet()
        scanned = code
        linked(code)
        joining = scope.launch {
            val (p, why) = runCatching { join(code) }.getOrElse { ensureActive(); null to "unreachable" }
            ensureActive()
            if (scanned === code) scanned = null
            if (p != null) store(p)
            tell(done, p, why)
        }
    }

    private suspend fun join(code: PeerCode): Pair<Peer?, String> {
        node.bound()
        if (code.id == node.id) return null to "self"
        val r = dial(code)
        val here = r.getOrNull() ?: return null to if (r.isSuccess) "unreachable" else if (System.currentTimeMillis() > code.until) "old" else "used"
        val ways = here.ways
        val c = here.c
        try {
            val f = Frames(c.openBi())
            try {
                f.json(mine("join").put("proof", PeerCodes.proof(code.secret, code.id, node.id)))
                val m = withTimeoutOrNull(maxOf(code.until - System.currentTimeMillis(), ANSWER) + 20_000) { f.json() } ?: return null to "late"
                if (m.optString("t") != "paired") return null to m.optString("why").takeIf { it in WHY }.orEmpty().ifEmpty { "declined" }
                val p = peer(code.id, m)
                f.json(JSONObject().put("t", "saved"))
                f.finish()
                withTimeoutOrNull(3000) { runCatching { c.closed() } }
                return p to ""
            } catch (e: java.io.IOException) {
                return null to if (IrohNode.STRANGER in runCatching { c.closeReason() }.getOrNull().orEmpty()) "used" else "unreachable"
            } finally { f.free() }
        } finally {
            withContext(NonCancellable) {
                // Seen by the other side as "stopped" only if it is still asking.
                runCatching { c.close(0, STOPPED.toByteArray()) }
                c.destroy()
                ways.forEach { it.close() }
            }
        }
    }

    private class Reached(val c: Connection, val ways: List<Detour>)
    private class Refused : Exception()

    /** Tries what the code says, and beside that every address found meanwhile. Null: not reached. A failure: it is there, but does not show a code. */
    private suspend fun dial(code: PeerCode): Result<Reached?> {
        val got = CompletableDeferred<Reached?>()
        val r = runCatching { withTimeoutOrNull(REACH) { coroutineScope {
            suspend fun attempt(addrs: List<String>) {
                while (true) {
                    val ways = detours(addrs)
                    try {
                        val c = node.connect(code.id, relayOf(code.relay), addrs + ways.map { it.addr }, ALPN)
                        if (!got.complete(Reached(c, ways))) { c.close(0, "enough".toByteArray()); c.destroy(); ways.forEach { it.close() } }
                        return
                    } catch (e: Exception) {
                        ways.forEach { it.close() }
                        ensureActive()
                        if ("known protocol" in e.toString()) { got.completeExceptionally(Refused()); return }
                    }
                    call()
                    delay(1000)
                }
            }
            call()
            launch { attempt((code.addrs + near.value).distinct()) }
            launch { var seen = near.value; near.collect { s -> val new = s - seen; seen = seen + new; if (new.isNotEmpty()) launch { attempt(new.toList()) } } }
            // Nobody hears a call while the other phone's SyncPad is only just opening, or before the link carries anything.
            launch { repeat(2) { delay(6500); call() } }
            try { got.await() } finally { coroutineContext.cancelChildren() }
        } } }
        if (r.exceptionOrNull() is Refused) return Result.failure(r.exceptionOrNull()!!)
        // Stopped by the person at the very moment it was reached: nobody would close it.
        if (!currentCoroutineContext().isActive || r.getOrNull() == null) { if (!got.complete(null)) runCatching { got.await() }.getOrNull()?.let { it.c.close(0, STOPPED.toByteArray()); it.c.destroy(); it.ways.forEach { w -> w.close() } } }
        currentCoroutineContext().ensureActive()
        return r
    }

    companion object {
        const val ALPN = "syncpad-pair-phone/1"
        private const val STOPPED = "stopped"
        private const val TRIES = 5
        private const val HELLO = 10_000L
        private const val REACH = 20_000L
        private const val ANSWER = 60_000L
        private val WHY = setOf("late", "declined", "used", "old")

        /** The relay another phone names, if it is one of the known ones. */
        fun relayOf(s: String): String? = s.takeIf { it in IrohNode.relays() }

        /** Relay and addresses out of a message. Bounded: they come from another phone. */
        fun where(m: JSONObject): Pair<String, List<String>> {
            val a = m.optJSONArray("addrs") ?: JSONArray()
            return relayOf(m.optString("relay")).orEmpty() to Addrs.clean((0 until minOf(a.length(), 20)).map { a.optString(it) })
        }
    }
}
