package dev.syncpad.app.peer

import android.content.SharedPreferences
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import dev.syncpad.app.p2p.P2pWire
import org.json.JSONArray
import org.json.JSONObject
import java.io.Closeable

/**
 * Another phone, paired with this one directly: no laptop is needed.
 * [id] is its iroh id (64 hex digits). iroh proves it on every connection, so it is all the identity there is.
 * [relay] and [addrs] say where it was last; they are only hints and prove nothing.
 */
data class Peer(val id: String, val name: String, val auto: Boolean = false, val relay: String = "", val addrs: List<String> = emptyList(), val seen: Long = 0)

/** How the other phone is reached now. */
enum class Way { NONE, NEARBY, DIRECT, RELAY }

/** One stream to the other phone. Every message is a frame of at most [MAX] bytes. Blocking; throws IOException once it is gone. */
interface Line : Closeable {
    fun send(d: ByteArray, off: Int = 0, len: Int = d.size)
    fun recv(): ByteArray

    companion object { const val MAX = 1 shl 20 }
}

/** The way to other phones (IrohPeers.kt). Callbacks come on threads of their own. */
interface PeerNet {
    /** This phone's own id, "" until it is known. */
    val me: String

    /** A new stream to a paired phone, connecting first if needed. Blocking. Null when it was not reached in time. */
    fun open(peer: String, timeoutMs: Long = 9000): Line?
    fun way(peer: String): Way

    /** Says hello to every paired phone in the background, so both know that the other is there. */
    fun greet()
    fun drop(peer: String)

    /** A paired phone opened a stream. The callee closes it. */
    var onLine: (peer: String, line: Line) -> Unit
    var onWay: (peer: String, way: Way) -> Unit

    /** Shows a code: one use, two minutes. [ask] is called with the name of the phone that scanned it, and answered by the person. */
    fun invite(ask: (name: String, answer: (Boolean) -> Unit) -> Unit, done: (Peer?, why: String) -> Unit): PeerCode?
    /** Another phone's code was scanned. */
    fun join(code: PeerCode, done: (Peer?, why: String) -> Unit)
    fun cancelPairing()
}

/** What the QR code holds. The secret is worth nothing after one use or two minutes. */
data class PeerCode(val id: String, val secret: String, val name: String, val relay: String, val addrs: List<String>, val until: Long)

/** The paired phones, kept on this phone. Main thread. */
class PeerBook(private val prefs: SharedPreferences) {
    var all by mutableStateOf(load()); private set
    /** Reachable while SyncPad is closed too, with a notification. */
    var stay by mutableStateOf(prefs.getBoolean("peersStay", false)); private set

    operator fun get(id: String) = all.firstOrNull { it.id == id }

    fun put(p: Peer) = store(listOf(p.copy(name = P2pWire.line(p.name, 40).ifEmpty { "Phone" })) + all.filter { it.id != p.id })
    /** Changes one that is still paired. */
    fun edit(id: String, change: (Peer) -> Peer) { if (get(id) != null) store(all.map { if (it.id == id) change(it).copy(id = id) else it }) }
    fun forget(id: String) = store(all.filter { it.id != id })
    fun stay(on: Boolean) { stay = on; prefs.edit().putBoolean("peersStay", on).apply() }

    private fun store(list: List<Peer>) {
        all = list
        val a = JSONArray()
        list.forEach { a.put(JSONObject().put("id", it.id).put("n", it.name).put("auto", it.auto).put("r", it.relay).put("a", JSONArray(it.addrs)).put("seen", it.seen)) }
        prefs.edit().putString("peers", a.toString()).apply()
    }

    private fun load(): List<Peer> = runCatching {
        val a = JSONArray(prefs.getString("peers", "[]"))
        List(a.length()) { i -> a.getJSONObject(i).let { o ->
            val l = o.optJSONArray("a") ?: JSONArray()
            Peer(o.getString("id"), o.getString("n"), o.optBoolean("auto"), o.optString("r"), List(l.length()) { l.getString(it) }, o.optLong("seen"))
        } }
    }.getOrDefault(emptyList())
}

/** A direct radio link for when there is no network at all (WifiDirect.kt). It only brings addresses; PeerNet does the rest. */
interface Radio {
    enum class Stage { OFF, SEARCHING, CONNECTING, ON, FAILED }
    val stage: Stage
    val why: String
    /** False when this phone cannot. */
    val possible: Boolean
    /** The Android permissions still missing for it. */
    fun missing(): List<String>
    /** Both phones press it. */
    fun start(name: String)
    fun stop()
    /** This phone's and the other's address on the link, once it is up. */
    var onLink: (mine: String, other: String?) -> Unit
}
