package dev.syncpad.app.peer

import dev.syncpad.app.peer.Radio.Stage
import java.security.MessageDigest

/**
 * Everything the direct radio link decides, without any Android class. WifiDirect.kt tells it what happened ([on]) and does what it answers.
 * One object is one search, from [start] to its end; the next search gets a new one. One thread.
 *
 * Both phones show a random word ([me]) while they search. The phone with the smaller word opens the group, the other one goes in, so neither has to ask.
 *  - Android 10 and newer ([quick]): both make the same network name and password out of the two words. Android then asks nobody anything.
 *    Whoever listens could work them out too: this is no more than an open network, and iroh proves and encrypts everything on it.
 *  - Otherwise the phone with the larger word calls the other one, and Android asks there whether that is all right.
 */
class RadioLogic(private val me: String, private var quick: Boolean, private val now: () -> Long) {
    /** What has to be right before anything starts. [old]: before Android 13, where finding phones counts as location. */
    data class Phone(val able: Boolean = true, val allowed: Boolean = true, val wifi: Boolean = true, val location: Boolean = true, val old: Boolean = false)

    /** The group this phone is in. [other]: the only client's address, where Android tells it. */
    data class Net(val owner: Boolean, val name: String, val mine: String, val ownerIp: String, val clients: Int = 0, val other: String? = null)

    enum class Task { SHOW, SEARCH, HOST, JOIN, DIAL }
    enum class No { BUSY, ERROR, UNABLE }

    sealed interface Event {
        /** The group as it is now, null for none. */
        data class Group(val net: Net?) : Event
        data class Seen(val word: String, val address: String, val quick: Boolean) : Event
        /** Android took the search on. */
        data object Searching : Event
        /** Android would not even begin with it. */
        data class Refused(val task: Task, val no: No, val turn: Int = 0) : Event
        /** It began to connect, and that came to nothing. */
        data object Failed : Event
        data class Ring(val id: Int) : Event
        data object RadioOff : Event
        data object NotAllowed : Event
        /** Android dropped its connection to SyncPad. */
        data object CutOff : Event
    }

    sealed interface Do {
        /** Ask which group there is; answered with [Event.Group]. */
        data object Look : Do
        data class Show(val word: String, val quick: Boolean) : Do
        data object Search : Do
        data object StopSearch : Do
        data object Hide : Do
        data class Host(val name: String, val pass: String, val turn: Int) : Do
        data class Join(val name: String, val pass: String, val turn: Int) : Do
        data class Dial(val address: String, val turn: Int) : Do
        data object Leave : Do
        data class Wait(val id: Int, val ms: Long) : Do
        data class Linked(val mine: String, val other: String?) : Do
        /** Clean everything up. [leave]: also the group, which is ours. */
        data class End(val leave: Boolean) : Do
    }

    private enum class At { NEW, CHECK, SEARCH, HOST, JOIN, DIAL, ANSWER, ON, END }
    private enum class Clock { ALL, STEP, ROUND }
    private class Other(val word: String, val address: String, val quick: Boolean, val at: Long)

    var stage = Stage.OFF; private set
    var why = ""; private set
    val over get() = at == At.END

    private var at = At.NEW
    private val seen = LinkedHashMap<String, Other>()
    private val clocks = HashMap<Clock, Int>()
    private var ids = 0
    private var turn = 0
    private var fails = 0          // how often the quick way came to nothing
    private var misses = 0         // searches refused in a row
    private var hidden = 0         // how often Android refused to show the word
    private var show = false       // it still has to be shown
    private var ours = false       // a group may be up that this search made or went into
    private var calls = 0
    private var hosted = false     // the group of this turn was up
    private var late = false       // the time is up; only what is running may still finish
    private var linked: Pair<String, String?>? = null
    private var out = ArrayList<Do>()

    fun start(p: Phone): List<Do> = doing {
        check(at == At.NEW)
        val no = when {
            !p.able -> UNABLE
            !p.allowed -> if (p.old) ALLOW_OLD else ALLOW
            !p.wifi -> WIFI_OFF
            p.old && !p.location -> LOCATION_OFF
            else -> null
        }
        if (no != null) fail(no) else {
            at = At.CHECK; stage = Stage.SEARCHING
            wait(Clock.ALL, ALL_MS); wait(Clock.STEP, CHECK_MS)
            out += Do.Look
        }
    }

    /** At any moment, also after a failure. */
    fun stop(): List<Do> = doing { if (!over) end(); stage = Stage.OFF; why = "" }

    fun on(e: Event): List<Do> = doing {
        if (over || at == At.NEW) return@doing
        when (e) {
            is Event.Group -> group(e.net)
            is Event.Seen -> saw(e)
            is Event.Searching -> misses = 0
            is Event.Refused -> refused(e)
            is Event.Failed -> when (at) {
                At.HOST, At.JOIN, At.ANSWER -> again()
                At.DIAL -> unanswered()
                else -> {}
            }
            is Event.Ring -> clocks.entries.firstOrNull { it.value == e.id }?.key?.let { clocks.remove(it); ring(it) }
            is Event.RadioOff -> fail(RADIO_OFF)
            is Event.NotAllowed -> fail(NOT_ALLOWED)
            is Event.CutOff -> fail(BUSY)
        }
    }

    private fun ring(c: Clock) {
        when (c) {
            Clock.ALL -> when (at) {
                At.CHECK, At.SEARCH -> fail(when { fresh().size > 1 -> MANY; turn > 0 -> NO_LINK; else -> NOBODY })
                At.ON -> {}
                else -> late = true
            }
            Clock.STEP -> when (at) {
                At.CHECK -> begin()
                At.SEARCH -> decide()
                At.HOST, At.JOIN, At.ANSWER -> again()
                At.DIAL -> unanswered()
                else -> {}
            }
            Clock.ROUND -> when (at) {
                At.SEARCH -> { if (show) show(); out += Do.Search; wait(Clock.ROUND, ROUND_MS); if (Clock.STEP !in clocks) decide() }
                // A broadcast may be missed, and the address comes a moment after the group.
                At.HOST, At.JOIN, At.DIAL, At.ANSWER -> { out += Do.Look; wait(Clock.ROUND, LOOK_MS) }
                else -> {}
            }
        }
    }

    private fun begin() { show(); search() }
    private fun show() { show = false; out += Do.Show(me, quick) }

    private fun search() {
        at = At.SEARCH; stage = Stage.SEARCHING; why = ""
        clocks.remove(Clock.STEP)
        out += Do.Search
        wait(Clock.ROUND, ROUND_MS)
        if (fresh().isNotEmpty()) wait(Clock.STEP, AGAIN_MS)
    }

    private fun saw(e: Event.Seen) {
        if (e.word == me || !WORD.matches(e.word) || e.address.isEmpty() || e.address.length > 17) return
        seen.values.removeAll { it.word == e.word || it.address == e.address }     // the same phone with a new word: SyncPad was restarted there
        if (seen.size >= 16) seen.remove(seen.keys.first())
        seen[e.word] = Other(e.word, e.address, e.quick, now())
        // Not at once: a third phone may show up, and the other one needs a moment to see this one.
        if (at == At.SEARCH && Clock.STEP !in clocks) wait(Clock.STEP, SETTLE_MS)
    }

    private fun fresh() = seen.values.filter { now() - it.at < FRESH_MS }

    private fun decide() {
        val all = fresh()
        // With three phones nobody can tell which two belong together. It goes on by itself once one of them stops.
        why = if (all.size > 1) MANY else ""
        if (all.size == 1) connect(all[0])
    }

    private fun connect(o: Other) {
        val first = me < o.word
        turn++; ours = true; hosted = false
        stage = Stage.CONNECTING
        wait(Clock.ROUND, LOOK_MS)
        if (quick && o.quick) {
            val (name, pass) = network(me, o.word)
            out += Do.StopSearch
            at = if (first) At.HOST else At.JOIN
            out += if (first) Do.Host(name, pass, turn) else Do.Join(name, pass, turn)
            wait(Clock.STEP, if (first) HOST_MS else JOIN_MS)
        } else if (first) {
            at = At.ANSWER; why = ASKED_HERE              // the search goes on: only a phone that searches can be called
            wait(Clock.STEP, ANSWER_MS)
        } else {
            at = At.DIAL; why = ASKED_THERE
            out += Do.StopSearch
            out += Do.Dial(o.address, turn)
            wait(Clock.STEP, DIAL_MS)
        }
    }

    /** This turn came to nothing: search a little, so that both can see each other again, and try once more. */
    private fun again(weight: Int = 1) {
        out += Do.Leave
        if (late) return fail(NO_LINK)
        fails += weight
        if (quick && fails >= 3) { quick = false; show() }        // some phones cannot do it although their Android could
        if (at == At.HOST) seen.clear()                                              // it did not come: it may be gone
        search()
    }

    /** A glitch looks the same as a No, so the other person is asked once more, not again and again. */
    private fun unanswered() { if (++calls >= 2) fail(DECLINED) else again() }

    private fun refused(e: Event.Refused) {
        val current = when (e.task) {
            Task.SHOW, Task.SEARCH -> at == At.SEARCH || e.no == No.UNABLE
            Task.HOST -> at == At.HOST && e.turn == turn
            Task.JOIN -> at == At.JOIN && e.turn == turn
            Task.DIAL -> at == At.DIAL && e.turn == turn
        }
        if (!current) return
        if (e.no == No.UNABLE) return fail(UNABLE)
        when (e.task) {
            Task.SHOW -> if (++hidden >= 4) fail(BUSY) else { show = true; wait(Clock.ROUND, RETRY_MS) }
            Task.SEARCH -> if (++misses >= 6) fail(BUSY) else wait(Clock.ROUND, RETRY_MS)
            else -> again(if (e.no == No.ERROR) 2 else 1)
        }
    }

    private fun group(n: Net?) {
        when (at) {
            At.CHECK -> when {
                n == null -> begin()
                mine(n.name) -> { ours = true; out += Do.Leave; begin() }      // left over from a SyncPad that was ended
                else -> fail(TAKEN)
            }
            // An older phone called before this one had seen it, and the person said yes.
            At.SEARCH -> if (n != null && !mine(n.name) && up(n)) { ours = true; link(n) }
            At.HOST -> when {
                n == null -> if (hosted) again()
                n.owner -> { hosted = true; if (up(n)) link(n) }
            }
            At.JOIN -> if (n != null && !n.owner && up(n)) link(n)
            At.DIAL, At.ANSWER -> if (n != null && up(n)) link(n)
            At.ON -> if (n == null || n.owner && n.clients == 0) fail(GONE) else if (up(n)) link(n)
            else -> {}
        }
    }

    private fun up(n: Net) = n.mine.isNotEmpty() && if (n.owner) n.clients > 0 else n.ownerIp.isNotEmpty()

    /** Also called when the owner learns the other's address later. */
    private fun link(n: Net) {
        val l = n.mine to if (n.owner) n.other else n.ownerIp
        if (at != At.ON) {
            at = At.ON; stage = Stage.ON; why = ""
            clocks.clear(); seen.clear()
            out += Do.StopSearch; out += Do.Hide
        } else if (l == linked || l.second == null) return
        linked = l
        out += Do.Linked(l.first, l.second)
    }

    private fun wait(c: Clock, ms: Long) { clocks[c] = ++ids; out += Do.Wait(ids, ms) }
    private fun fail(text: String) { end(); stage = Stage.FAILED; why = text }
    private fun end() { at = At.END; clocks.clear(); seen.clear(); out += Do.End(ours) }
    private inline fun doing(f: () -> Unit): List<Do> { out = ArrayList(); f(); return out }

    companion object {
        const val ALL_MS = 120_000L       // Android ends a search after two minutes anyway
        const val CHECK_MS = 4_000L
        const val SETTLE_MS = 3_000L
        const val ROUND_MS = 10_000L      // a phone answers once per search, so it is asked again
        const val FRESH_MS = 30_000L
        const val AGAIN_MS = 5_000L
        const val RETRY_MS = 2_000L
        const val LOOK_MS = 3_000L
        const val HOST_MS = 40_000L       // long enough for the other one to try three times
        const val JOIN_MS = 25_000L
        const val DIAL_MS = 45_000L       // somebody has to read and answer a question
        const val ANSWER_MS = 50_000L

        const val UNABLE = "This phone cannot make a direct link."
        const val ALLOW = "SyncPad may not look for nearby phones. Allow “Nearby devices” for it."
        const val ALLOW_OLD = "SyncPad may not look for nearby phones. On this Android version that needs the precise location permission."
        const val NOT_ALLOWED = "Android did not let SyncPad look for nearby phones. Check its permissions."
        const val WIFI_OFF = "Turn on Wi-Fi first. It does not have to be connected to anything."
        const val LOCATION_OFF = "Turn on location first. This Android version needs it to find nearby phones."
        const val RADIO_OFF = "The direct link was turned off. Keep Wi-Fi on and the hotspot off, then try again."
        const val TAKEN = "Wi-Fi Direct is in use, perhaps by a screen cast or a printer. End that first."
        const val BUSY = "Wi-Fi Direct does not answer. Turn Wi-Fi off and on, then try again."
        const val NOBODY = "No other phone found. Press the button on both phones and keep them close together."
        const val MANY = "More than one other phone is searching nearby. Only two can search at a time."
        const val NO_LINK = "The other phone was found, but the link did not come up. Keep them close together and try again."
        const val DECLINED = "The link was not accepted in time. Press the button on both phones again."
        const val ASKED_THERE = "Accept the question on the other phone."
        const val ASKED_HERE = "Accept the question that Android shows here."
        const val GONE = "The other phone is gone."

        private val WORD = Regex("[0-9a-f]{16}")

        /** Network name and password, the same on both phones. */
        fun network(a: String, b: String): Pair<String, String> {
            val h = MessageDigest.getInstance("SHA-256").digest("SyncPad radio|${minOf(a, b)}|${maxOf(a, b)}".toByteArray()).joinToString("") { "%02x".format(it) }
            return "DIRECT-${h.substring(0, 2)}-SyncPad-${h.substring(2, 8)}" to h.substring(8, 32)
        }
        private val NAME = Regex("DIRECT-[0-9a-f]{2}-SyncPad-[0-9a-f]{6}")
        fun mine(name: String) = NAME.matches(name)
    }
}
