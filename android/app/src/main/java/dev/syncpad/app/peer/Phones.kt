package dev.syncpad.app.peer

import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.pm.ShortcutInfoCompat
import androidx.core.content.pm.ShortcutManagerCompat
import androidx.core.graphics.drawable.IconCompat
import dev.syncpad.app.Hub
import dev.syncpad.app.MainActivity
import dev.syncpad.app.p2p.P2p
import dev.syncpad.app.p2p.P2pWire
import java.security.MessageDigest
import java.util.concurrent.Executors

/**
 * The phones paired directly, for the screens and the service: who there is, how each is reached, pairing, and when the
 * connections may rest. The connections are [PeerNet]'s, the transfers are [PeerShare]'s. Main thread.
 */
class Phones(private val ctx: Context, private val hub: Hub, private val prefs: SharedPreferences, val book: PeerBook, net: PeerNet, radio: Radio) {
    private val main = Handler(Looper.getMainLooper())
    private val work = Executors.newSingleThreadExecutor()          // so that nothing here waits for a connection
    private val ways = mutableStateMapOf<String, Way>()

    lateinit var net: PeerNet; private set
    lateinit var radio: Radio; private set
    lateinit var share: PeerShare; private set
    lateinit var pairing: Pairing; private set

    /** The phone the page is about, when there are several. */
    var picked by mutableStateOf("")
    /** Something outside the page (a shortcut, a new phone) wants it opened. */
    var wanted by mutableStateOf(false)
    /** This phone is on some Wi-Fi. Without, the page offers the radio link. */
    var wifi by mutableStateOf(true); private set
    /** Whom the files are for that are being picked right now. */
    var choosing: String? = null

    init { use(net, radio) }

    /** Also the way for tests to put others in. */
    internal fun use(net: PeerNet, radio: Radio) {
        this.net = net; this.radio = radio
        ways.clear()
        share = PeerShare(ctx, hub, net, book)
        pairing = Pairing(work, net, ::paired)
        // PeerShare may listen too, and it was first.
        val way = net.onWay
        net.onWay = { p, w -> way(p, w); main.post { ways[p] = w; settle() } }
        val line = net.onLine
        net.onLine = { p, l -> main.post { settle(true) }; line(p, l) }
        // Once the radio link is up the phones can find each other there.
        radio.onLink = { mine, other -> linked = true; hint(mine, other); greet() }
        told = null
    }

    // For the real PeerNet, which wants to know more than its interface says. Set where it is made (Hub.kt).
    /** This phone's and the other's address on the radio link. "" once it is gone: IrohPeers.hint. */
    var hint: (mine: String, other: String?) -> Unit = { _, _ -> }
    /** Whether SyncPad is in front, and if not, whether others may still reach it: IrohPeers.state. */
    var tell: (front: Boolean, keep: Boolean) -> Unit = { _, _ -> }
    private var told: Pair<Boolean, Boolean>? = null
    private fun tellNet() { val now = hub.inFront to reach; if (now != told) { told = now; work.execute { tell(now.first, now.second) } } }

    // ---- the radio link
    val offersRadio get() = radio.possible && radio.stage == Radio.Stage.OFF
    private var linked = false
    fun radioOff() { radio.stop(); unlinked() }
    /** The link can also end by itself, when the other phone goes. */
    private fun unlinked() { if (linked && radio.stage != Radio.Stage.ON) { linked = false; hint("", null) } }
    /** Searching takes power, so it ends when nobody looks. A link that is up stays. */
    fun stopSearch() { if (radio.stage == Radio.Stage.SEARCHING || radio.stage == Radio.Stage.CONNECTING) radio.stop() }

    // ---- the phones
    val all get() = book.all
    fun way(id: String) = ways[id] ?: Way.NONE
    fun there(id: String) = way(id) != Way.NONE
    val current get() = book[picked] ?: all.firstOrNull()

    /** Paired once more: what the person set stays. */
    fun keep(p: Peer) { val old = book[p.id]; book.put(p.copy(name = old?.name ?: p.name, auto = old?.auto ?: p.auto)) }

    /** The other phone does not know this one any more. Nothing would ever arrive there. */
    fun forgottenBy(id: String) { val p = book[id] ?: return; forget(id); hub.notice = "${p.name} is not paired with this phone any more" }

    private fun paired(p: Peer) {
        keep(p)
        picked = p.id
        wanted = true
        shortcuts(); settle()
        greet()
    }

    fun rename(id: String, name: String) {
        val n = P2pWire.line(name, 40)
        if (n.isNotEmpty()) { book.edit(id) { it.copy(name = n) }; shortcuts() }
    }

    fun always(id: String, on: Boolean) = book.edit(id) { it.copy(auto = on) }

    fun forget(id: String) {
        share.forgot(id)
        book.forget(id)
        ways.remove(id)
        if (picked == id) picked = ""
        work.execute { net.drop(id) }
        shortcuts(gone = id); settle()
    }

    // ---- sending
    /** What was picked, to the phone it was picked for. When that is gone meanwhile, the page asks. */
    fun chosen(uris: List<Uri>) {
        val to = choosing?.let { book[it] }
        choosing = null
        if (uris.isEmpty()) return
        if (to != null) share.send(to, uris) else hub.p2p.pending = P2p.Pending(uris, null)
    }

    fun send(to: Peer, what: P2p.Pending) {
        picked = to.id
        if (what.text != null) share.sendText(to, what.text) else share.send(to, what.uris)
    }

    /** Ends everything that is moving now. What waits for an answer stays. */
    fun stopMoving() { moving.forEach { share.cancel(it) }; hub.codes.stopAll() }
    val moving get() = share.rows.filter { it.item.state == dev.syncpad.app.p2p.Item.ACCEPTED }

    // ---- when the connections may rest
    val staying get() = book.stay && all.isNotEmpty()
    /** The service is needed: for these phones, or for the laptop. */
    val needed get() = reach || hub.back.on || hub.moving && !hub.inFront && !hub.mirror.busy
    /** Other phones may reach this one: the person wants that, or left while something is on its way. */
    val reach get() = staying || (share.busy || hub.codes.live) && !hub.inFront

    fun stay(on: Boolean) {
        book.stay(on)
        hub.back.settle()
        if (!on && !hub.inFront) hub.rested()
    }

    /** Starts the service if it is needed and tells one that runs to look again. */
    fun settle(coming: Boolean = false) {
        tellNet(); unlinked()
        val s = PeerService.now
        if (s != null) s.look(coming) else if (needed) PeerService.start(ctx)
    }

    fun came() {
        share.resumed()
        pairing.back()
        greet()
        settle(); shortcuts()
    }

    fun left() {
        pairing.left()
        stopSearch()
        settle()
    }

    /** SyncPad is not in front. Nothing is held open that nobody needs. */
    fun rest() {
        settle()
        if (reach) return
        if (choosing != null) return                               // only looking for a photo to send
        val ids = all.map { it.id }
        if (radio.stage != Radio.Stage.OFF) radioOff()
        work.execute { ids.forEach { if (!hub.inFront && !reach) net.drop(it) } }
    }

    private fun greet() { if (all.isNotEmpty()) work.execute { net.greet() } }

    private val again = Runnable { if (hub.inFront || staying) greet() }
    /** This phone joined or left a network. Several of these come at once. */
    fun network(wifi: Boolean) {
        this.wifi = wifi
        main.removeCallbacks(again); main.postDelayed(again, 1000)
    }

    // ---- each phone as a target in Android's share sheet
    /** Not the phone's id: another app that knew this could send in the person's name. */
    fun shareId(id: String): String {
        val salt = prefs.getString("shareSalt", null) ?: ByteArray(16).also { java.security.SecureRandom().nextBytes(it) }
            .joinToString("") { "%02x".format(it) }.also { prefs.edit().putString("shareSalt", it).apply() }
        return "phone-" + MessageDigest.getInstance("SHA-256").digest("$salt $id".toByteArray()).take(16).joinToString("") { "%02x".format(it) }
    }

    fun byShareId(s: String?) = if (s == null) null else all.firstOrNull { shareId(it.id) == s }

    private var shown: List<Pair<String, String>>? = null
    private fun shortcuts(gone: String? = null) {
        val list = all.take(4).map { shareId(it.id) to it.name }        // Android shows no more
        val old = gone?.let(::shareId)
        if (list == shown && old == null) return
        shown = list
        work.execute {
            runCatching {
                ShortcutManagerCompat.setDynamicShortcuts(ctx, list.mapIndexed { i, (id, name) ->
                    ShortcutInfoCompat.Builder(ctx, id).setShortLabel(name).setLongLived(true).setRank(i).setCategories(setOf(CATEGORY)).setIcon(icon(name))
                        .setIntent(Intent(ctx, MainActivity::class.java).setAction(OPEN).putExtra(PHONE, id)).build()
                })
                // The share sheet remembers the ones it has shown, so a forgotten phone is taken out of there too.
                if (old != null) ShortcutManagerCompat.removeLongLivedShortcuts(ctx, listOf(old))
            }
        }
    }

    private fun icon(name: String): IconCompat {
        val b = Bitmap.createBitmap(216, 216, Bitmap.Config.ARGB_8888)
        Canvas(b).apply {
            drawColor(0xFFC8F250.toInt())
            val p = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xFF12150A.toInt(); textSize = 84f; textAlign = Paint.Align.CENTER; isFakeBoldText = true }
            val first = name.firstOrNull { it.isLetterOrDigit() }?.uppercase() ?: "?"
            drawText(first, 108f, 108f - (p.ascent() + p.descent()) / 2, p)
        }
        return IconCompat.createWithAdaptiveBitmap(b)
    }

    companion object {
        const val CATEGORY = "dev.syncpad.app.category.PHONE"
        const val OPEN = "dev.syncpad.app.OPEN_PHONE"
        const val PHONE = "phone"
    }
}

/** Pairing two phones, one step at a time. Null: nothing is going on. Main thread; PeerNet answers from its own. */
class Pairing(private val work: java.util.concurrent.Executor, private val net: PeerNet, private val save: (Peer) -> Unit) {
    sealed interface Step {
        /** The code is on the screen until [until] (elapsed time). Null while it is being made. */
        data class Showing(val link: String?, val until: Long) : Step
        /** The other phone scanned it. */
        data class Asking(val name: String) : Step
        /** Said yes; the phones are shaking hands. */
        data class Finishing(val name: String) : Step
        /** A link was opened, which any app can do: asks first. */
        data class Offered(val code: PeerCode) : Step
        /** This phone scanned a code. */
        data class Joining(val name: String) : Step
        data class Done(val peer: Peer) : Step
        /** [why]: see PeerNet and [NO_START]; may be a word this version does not know. */
        data class Failed(val why: String, val name: String, val showing: Boolean) : Step
    }

    var step by mutableStateOf<Step?>(null); private set
    private val main = Handler(Looper.getMainLooper())
    private var turn = 0                            // answers to an earlier try are ignored
    private var answer: ((Boolean) -> Unit)? = null
    private var shownAt = 0L
    private var away = false
    private val renew = Runnable { if (step is Step.Showing) invite() }

    private fun next(s: Step?): Int { main.removeCallbacks(renew); answer = null; step = s; return ++turn }

    fun show() = invite()

    private fun invite() {
        val n = next(Step.Showing(null, 0))
        work.execute {
            net.cancelPairing()
            val code = runCatching { net.invite({ name, yes -> main.post { asked(n, name, yes) } }, { p, why -> main.post { ended(n, p, why) } }) }.getOrNull()
            main.post {
                if (n != turn || step !is Step.Showing) return@post
                if (code == null) { fail(NO_START); return@post }
                shownAt = SystemClock.elapsedRealtime()
                step = Step.Showing(PeerCodes.text(code), shownAt + LIFE)
                main.postDelayed(renew, LIFE)
            }
        }
    }

    private fun asked(n: Int, name: String, yes: (Boolean) -> Unit) {
        if (n != turn || step !is Step.Showing) return yes(false)
        main.removeCallbacks(renew)
        answer = yes
        step = Step.Asking(P2pWire.line(name, 40).ifEmpty { "Phone" })
    }

    fun answer(ok: Boolean) {
        val s = step as? Step.Asking ?: return
        val a = answer
        answer = null
        if (ok) { step = Step.Finishing(s.name); a?.invoke(true) } else { a?.invoke(false); close() }
    }

    /** From the scanner: the person means it. */
    fun join(code: PeerCode) {
        if (code.id == net.me) { next(Step.Failed("self", code.name, false)); return }
        val n = next(Step.Joining(code.name))
        work.execute {
            net.cancelPairing()
            runCatching { net.join(code) { p, why -> main.post { ended(n, p, why) } } }.onFailure { main.post { ended(n, null, "failed") } }
        }
    }

    fun offered(code: PeerCode) { next(Step.Offered(code)) }

    private fun ended(n: Int, p: Peer?, why: String) {
        if (n != turn) return
        if (p != null) {
            val m = next(Step.Done(p))
            save(p)
            main.postDelayed({ if (m == turn) step = null }, 2600)
        } else if (step is Step.Showing && (why == "late" || why == "old" || why.isEmpty()) && SystemClock.elapsedRealtime() - shownAt > 5000) invite()      // simply a new one
        else if (why.isEmpty() && step !is Step.Showing) next(null)                 // called off
        else fail(why)
    }

    private fun fail(why: String) {
        val s = step
        val name = when (s) { is Step.Asking -> s.name; is Step.Finishing -> s.name; is Step.Joining -> s.name; else -> "" }
        next(Step.Failed(why, name, s !is Step.Joining))
    }

    fun close() {
        val running = step != null && step !is Step.Done && step !is Step.Failed && step !is Step.Offered
        answer?.invoke(false)
        next(null)
        if (running) work.execute { net.cancelPairing() }
    }

    /** SyncPad was left: a code nobody sees is taken back. Returning shows a new one. */
    fun left() { if (step is Step.Showing) { away = true; next(Step.Showing(null, 0)); work.execute { net.cancelPairing() } } }
    fun back() { if (away) { away = false; if (step is Step.Showing) invite() } }

    companion object {
        const val LIFE = 120_000L
        /** This phone's own connection could not start. The other reasons are PeerNet's: late, declined, unreachable, used, self, old. */
        const val NO_START = "start"
    }
}

/** Until there is a real one, and where its library cannot load. */
object NoNet : PeerNet {
    override val me = ""
    override fun open(peer: String, timeoutMs: Long): Line? = null
    override fun way(peer: String) = Way.NONE
    override fun greet() {}
    override fun drop(peer: String) {}
    override var onLine: (String, Line) -> Unit = { _, l -> l.close() }
    override var onWay: (String, Way) -> Unit = { _, _ -> }
    override fun invite(ask: (String, (Boolean) -> Unit) -> Unit, done: (Peer?, String) -> Unit): PeerCode? = null
    override fun join(code: PeerCode, done: (Peer?, String) -> Unit) = done(null, Pairing.NO_START)
    override fun cancelPairing() {}
}

object NoRadio : Radio {
    override val stage = Radio.Stage.OFF
    override val why = ""
    override val possible = false
    override fun missing() = emptyList<String>()
    override fun start(name: String) {}
    override fun stop() {}
    override var onLink: (String, String?) -> Unit = { _, _ -> }
}
