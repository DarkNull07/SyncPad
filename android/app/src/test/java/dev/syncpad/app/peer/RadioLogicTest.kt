package dev.syncpad.app.peer

import dev.syncpad.app.peer.Radio.Stage
import dev.syncpad.app.peer.RadioLogic.*
import org.junit.Assert.*
import org.junit.Test
import java.util.PriorityQueue
import kotlin.random.Random

/** The decisions of the direct radio link, first one phone at a time, then two and three of them in made-up air. */
class RadioLogicTest {
    private val low = "0".repeat(16)
    private val high = "f".repeat(16)

    /** One phone and its clock; events are given by hand. */
    private inner class One(me: String, quick: Boolean = true) {
        var t = 0L
        val l = RadioLogic(me, quick) { t }
        val did = ArrayList<Do>()
        private val rings = ArrayList<Pair<Long, Int>>()
        fun take(d: List<Do>): List<Do> { did += d; d.filterIsInstance<Do.Wait>().forEach { rings += t + it.ms to it.id }; return d }
        fun start(p: Phone = Phone()) = take(l.start(p))
        fun on(e: Event) = take(l.on(e))
        fun stop() = take(l.stop())
        fun pass(ms: Long): List<Do> {
            val end = t + ms; val all = ArrayList<Do>()
            while (true) { val n = rings.filter { it.first <= end }.minByOrNull { it.first } ?: break; rings -= n; t = n.first; all += on(Event.Ring(n.second)) }
            t = end; return all
        }
        fun searching() = apply { start(); on(Event.Group(null)) }
        fun saw(w: String, quick: Boolean = true, a: String = "02:00:00:00:00:0" + w[0]) = on(Event.Seen(w, a, quick))
        fun to(w: String, quick: Boolean = true) = searching().apply { saw(w, quick); pass(RadioLogic.SETTLE_MS) }
        inline fun <reified T> last() = did.filterIsInstance<T>().last()
    }
    private fun net(owner: Boolean, clients: Int = 1, other: String? = null, name: String = "x", mine: String = if (owner) "10.0.0.1" else "10.0.0.7") = Event.Group(Net(owner, name, mine, "10.0.0.1", clients, other))
    private fun One.failed(why: String, leave: Boolean) {
        assertEquals(Stage.FAILED, l.stage); assertEquals(why, l.why); assertTrue(l.over)
        assertEquals(Do.End(leave), did.last()); assertEquals(1, did.count { it is Do.End })
    }

    @Test fun whatIsMissingIsSaidFirst() {
        fun no(p: Phone) = One(low).run { assertEquals(listOf(Do.End(false)), start(p)); l.why }
        assertEquals(RadioLogic.UNABLE, no(Phone(able = false, allowed = false, wifi = false)))
        assertEquals(RadioLogic.ALLOW, no(Phone(allowed = false)))
        assertEquals(RadioLogic.ALLOW_OLD, no(Phone(allowed = false, old = true)))
        assertEquals(RadioLogic.WIFI_OFF, no(Phone(wifi = false)))
        assertEquals(RadioLogic.LOCATION_OFF, no(Phone(location = false, old = true)))
        One(low).run { start(Phone(location = false)); assertEquals(Stage.SEARCHING, l.stage) }      // Android 13 does not need it
    }

    @Test fun theSmallerWordOpensTheGroup() {
        val a = One(low).to(high); val b = One(high).to(low)
        val h = a.last<Do.Host>(); val j = b.last<Do.Join>()
        assertEquals(h.name to h.pass, j.name to j.pass)
        assertEquals(Stage.CONNECTING, a.l.stage); assertEquals(Stage.CONNECTING, b.l.stage)
        assertTrue(h.name.toByteArray().size <= 32 && h.name.matches(Regex("DIRECT-[a-zA-Z0-9]{2}.*")) && h.pass.length in 8..63)
        assertFalse(h.name.contains(low) || h.pass == RadioLogic.network(low, "1".repeat(16)).second)
        a.on(net(true, 0)); assertEquals(Stage.CONNECTING, a.l.stage)                                // up, but nobody is in it yet
        a.on(net(true)); assertEquals(Do.Linked("10.0.0.1", null), a.did.last()); assertEquals(Stage.ON, a.l.stage)
        a.on(net(true)); assertEquals(1, a.did.count { it is Do.Linked })
        a.on(net(true, other = "10.0.0.7")); assertEquals(Do.Linked("10.0.0.1", "10.0.0.7"), a.did.last())
        a.on(net(true)); assertEquals(2, a.did.count { it is Do.Linked })                            // an address once known is not taken back
        b.on(net(false, mine = "")); assertEquals(Stage.CONNECTING, b.l.stage)                       // no address yet
        b.on(net(false)); assertEquals(Do.Linked("10.0.0.7", "10.0.0.1"), b.did.last())
        assertTrue(b.did.contains(Do.Hide) && b.did.contains(Do.StopSearch))
        assertTrue(a.pass(1_000_000).isEmpty())                                                      // nothing ticks while it is up
    }

    @Test fun anOlderPhoneIsCalledOrCalls() {
        val a = One(low, quick = false).to(high); val b = One(high).to(low, quick = false)
        assertEquals(RadioLogic.ASKED_HERE, a.l.why); assertEquals(RadioLogic.ASKED_THERE, b.l.why)
        assertEquals("02:00:00:00:00:00", b.last<Do.Dial>().address)
        assertTrue(a.did.none { it is Do.Host || it is Do.Dial } && b.did.none { it is Do.Join })
        a.on(net(true)); b.on(net(false)); assertEquals(Stage.ON, a.l.stage); assertEquals(Stage.ON, b.l.stage); assertEquals("", a.l.why)
        val c = One(high).to(low, quick = false); c.on(Event.Failed); assertEquals(Stage.SEARCHING, c.l.stage)
        c.saw(low, false); c.pass(RadioLogic.AGAIN_MS); assertEquals(2, c.did.count { it is Do.Dial }); c.on(Event.Failed); c.failed(RadioLogic.DECLINED, true)          // asked twice at most
        val d = One(low).to(high, quick = false); d.pass(RadioLogic.ANSWER_MS); assertEquals(Stage.SEARCHING, d.l.stage); d.pass(RadioLogic.ALL_MS); d.failed(RadioLogic.NO_LINK, true)
        // Called before this phone had seen the other one.
        val e = One(low).searching(); e.on(net(true)); assertEquals(Stage.ON, e.l.stage); assertEquals(Do.End(true), e.stop().last())
    }

    @Test fun groupsThatAreAlreadyThere() {
        val a = One(low); a.start(); a.on(net(true, 1, name = "DIRECT-ab-Printer")); a.failed(RadioLogic.TAKEN, false)          // never removed: it is not ours
        val b = One(low); b.start(); val d = b.on(net(true, 0, name = RadioLogic.network(low, high).first))
        assertTrue(d.indexOf(Do.Leave) in 0 until d.indexOf(Do.Search)); assertEquals(Stage.SEARCHING, b.l.stage)
        val c = One(low); c.start(); assertTrue(c.pass(RadioLogic.CHECK_MS).contains(Do.Search))     // no answer at all
    }

    @Test fun nobodyThere() {
        val a = One(low).searching(); a.pass(RadioLogic.ALL_MS); a.failed(RadioLogic.NOBODY, false)
        assertTrue(a.did.count { it is Do.Search } in 5..15)
    }

    @Test fun threePhones() {
        val a = One(low).searching(); a.saw(high); a.saw("a".repeat(16)); a.pass(RadioLogic.SETTLE_MS)
        assertEquals(RadioLogic.MANY, a.l.why); assertEquals(Stage.SEARCHING, a.l.stage)
        repeat(4) { a.pass(9_000); a.saw(high) }                                                     // the third one stopped
        assertEquals(high to true, high to a.did.any { it is Do.Host })
        assertEquals(RadioLogic.network(low, high).first, a.last<Do.Host>().name)
        val b = One(low).searching(); repeat(13) { b.saw(high); b.saw("a".repeat(16)); b.pass(10_000) }; b.failed(RadioLogic.MANY, false)
        // The same phone with a new word is one phone.
        val c = One(low).searching(); c.saw("a".repeat(16), a = "x"); c.saw(high, a = "x"); c.pass(RadioLogic.SETTLE_MS)
        assertEquals(RadioLogic.network(low, high).first, c.last<Do.Host>().name)
    }

    @Test fun nonsenseFromTheAir() {
        val a = One(low).searching()
        for (w in listOf("", low, "F".repeat(16), "f".repeat(15), "f".repeat(17), "é".repeat(16), "f".repeat(100_000))) a.on(Event.Seen(w, "x", true))
        a.on(Event.Seen(high, "", true)); a.on(Event.Seen(high, "x".repeat(100), true))
        a.pass(20_000); assertTrue(a.did.none { it is Do.Host }); assertEquals("", a.l.why)
        repeat(1000) { a.on(Event.Seen("%016x".format(it + 1), "a$it", true)) }                       // bounded, and only one thing comes of it
        a.pass(RadioLogic.SETTLE_MS); assertEquals(RadioLogic.MANY, a.l.why)
    }

    @Test fun refusals() {
        val a = One(low).searching(); repeat(6) { a.on(Event.Refused(Task.SEARCH, No.BUSY)); a.pass(RadioLogic.RETRY_MS) }; a.failed(RadioLogic.BUSY, false)
        val b = One(low).searching(); repeat(20) { b.on(Event.Refused(Task.SEARCH, No.BUSY)); b.pass(RadioLogic.RETRY_MS); b.on(Event.Searching) }; assertEquals(Stage.SEARCHING, b.l.stage)
        val c = One(low).searching(); c.on(Event.Refused(Task.SHOW, No.UNABLE)); c.failed(RadioLogic.UNABLE, false)
        val s = One(low).searching(); s.on(Event.Refused(Task.SHOW, No.ERROR)); assertTrue(s.pass(RadioLogic.RETRY_MS).any { it is Do.Show })
        repeat(3) { s.on(Event.Refused(Task.SHOW, No.ERROR)); s.on(Event.Searching) }; s.failed(RadioLogic.BUSY, false)
        // A phone whose radio cannot do the quick way says so after two errors, and is called instead.
        val d = One(low).to(high); d.on(Event.Refused(Task.HOST, No.ERROR, 99)); assertEquals(Stage.CONNECTING, d.l.stage)      // an answer to something older
        d.on(Event.Refused(Task.HOST, No.ERROR, 1)); assertEquals(Stage.SEARCHING, d.l.stage); assertTrue(d.did.contains(Do.Leave))
        d.saw(high); d.pass(RadioLogic.AGAIN_MS); d.on(Event.Refused(Task.HOST, No.ERROR, 2))
        assertEquals(Do.Show(low, false), d.last<Do.Show>())
        d.saw(high); d.pass(RadioLogic.AGAIN_MS); assertEquals(RadioLogic.ASKED_HERE, d.l.why)
        for ((e, why) in listOf(Event.RadioOff to RadioLogic.RADIO_OFF, Event.NotAllowed to RadioLogic.NOT_ALLOWED, Event.CutOff to RadioLogic.BUSY)) {
            One(low).searching().run { on(e); failed(why, false) }
            One(low).to(high).run { on(e); failed(why, true) }
            One(high).to(low).run { on(net(false)); on(e); failed(why, true) }
        }
    }

    @Test fun joiningIsTriedAgain() {
        val a = One(high).to(low)
        a.on(Event.Failed); assertTrue(a.did.takeLast(5).contains(Do.Search)); a.saw(low); a.pass(RadioLogic.AGAIN_MS)
        assertEquals(2, a.did.count { it is Do.Join }); assertEquals(2, a.last<Do.Join>().turn)
        a.pass(RadioLogic.ALL_MS); a.pass(RadioLogic.JOIN_MS); a.failed(RadioLogic.NO_LINK, true)
        // The time runs out during an attempt: that one may still come up.
        val b = One(high).searching(); b.pass(RadioLogic.ALL_MS - 5_000); b.saw(low); b.pass(10_000)
        assertEquals(Stage.CONNECTING, b.l.stage); b.on(net(false)); assertEquals(Stage.ON, b.l.stage)
        val c = One(high).searching(); c.pass(RadioLogic.ALL_MS - 5_000); c.saw(low); c.pass(10_000); c.on(Event.Failed); c.failed(RadioLogic.NO_LINK, true)
    }

    @Test fun theOtherOneVanishes() {
        One(low).to(high).run { on(net(true)); on(net(true, 0)); failed(RadioLogic.GONE, true) }
        One(high).to(low).run { on(net(false)); on(Event.Group(null)); failed(RadioLogic.GONE, true) }
        One(low).to(high).run { on(Event.Group(null)); assertEquals(Stage.CONNECTING, l.stage); on(net(true, 0)); on(Event.Group(null)); assertEquals(Stage.SEARCHING, l.stage) }
    }

    /** Any events in any order: it never throws, ends once, cleans up once, and is silent afterwards. */
    @Test fun anyOrderOfEvents() {
        repeat(20_000) { n ->
            val r = Random(n); val o = One(if (r.nextBoolean()) low else high, r.nextBoolean()); val him = if (o.l.start(Phone()).let { o.take(it); r.nextInt(5) } == 0) "7".repeat(16) else if (r.nextBoolean()) low else high
            var ended = false
            repeat(60) {
                val before = o.did.size
                val was = o.l.stage
                when (r.nextInt(14)) {
                    0, 1 -> o.on(Event.Group(null))
                    2, 3 -> o.on(net(r.nextBoolean(), r.nextInt(3), if (r.nextBoolean()) "10.0.0.7" else null, if (r.nextInt(4) == 0) RadioLogic.network(low, high).first else "x", if (r.nextInt(4) == 0) "" else "10.0.0.1"))
                    4, 5, 6 -> o.saw(him, r.nextInt(4) > 0)
                    7 -> o.on(Event.Refused(Task.entries.random(r), No.entries[r.nextInt(20).let { if (it == 0) 2 else it % 2 }], r.nextInt(4)))
                    8 -> o.on(Event.Failed)
                    9 -> o.on(Event.Searching)
                    10 -> if (r.nextInt(20) == 0) o.on(listOf(Event.RadioOff, Event.NotAllowed, Event.CutOff).random(r))
                    11 -> if (r.nextInt(20) == 0) { o.stop(); assertEquals(Stage.OFF, o.l.stage); assertEquals("", o.l.why) }
                    else -> o.pass(r.nextLong(20_000))
                }
                if (ended) assertEquals(before, o.did.size)
                if (o.l.over && !ended) { ended = true; assertTrue(o.did.last() is Do.End) }
                if (o.l.stage == Stage.FAILED) assertTrue(o.l.why.isNotEmpty())
                if (o.l.stage == Stage.ON && was != Stage.ON) assertTrue(o.did.last() is Do.Linked)
            }
            o.stop()
            assertEquals(1, o.did.count { it is Do.End })
            if (o.did.any { it is Do.Host || it is Do.Join || it is Do.Dial || it is Do.Linked }) assertEquals(Do.End(true), o.did.last { it is Do.End })
        }
    }

    // ---- made-up air ----

    /** What Android and the radio do, roughly: slow, lossy, and with a person who answers its question. [deaf]: the quick way fails here although Android is new enough. */
    private inner class Air(seed: Int, private val loss: Double) {
        val r = Random(seed); var t = 0L; private var n = 0
        private val due = PriorityQueue<Triple<Long, Int, () -> Unit>>(compareBy({ it.first }, { it.second }))
        val phones = ArrayList<P>()
        fun later(ms: Long, f: () -> Unit) { due += Triple(t + ms, n++, f) }
        fun until(end: Long) { while (due.isNotEmpty() && due.peek()!!.first <= end) { val d = due.poll()!!; t = d.first; d.third() }; t = end }

        inner class G(val name: String, val owner: P) { val ins = ArrayList<P>(); var ip = false }
        inner class P(val word: String, val new: Boolean, val deaf: Boolean = false, val accepts: Boolean = true) {
            val addr = "02:" + word.take(8); var l = RadioLogic(word, new) { t }
            var shown: Do.Show? = null; var searching = false; var g: G? = null; var busy = false; var ends = 0; var job = 0; val links = ArrayList<Do.Linked>(); var asked = 0
            init { phones += this }
            fun go(): Unit = act(l.start(Phone()))
            fun stop(): Unit = act(l.stop())
            fun on(e: Event): Unit = act(l.on(e))
            private fun state(): Net? { val g = g ?: return null; val me = g.owner === this
                return Net(me, g.name, if (me) "o" else if (g.ip) word else "", if (me || g.ip) "o" else "", g.ins.size) }
            fun news(): Unit = later(r.nextLong(300)) { on(Event.Group(state())) }
            fun leave() { busy = false; job++; val g = g ?: return; this.g = null
                if (g.owner === this) g.ins.toList().forEach { it.g = null; it.news() } else { g.ins -= this; val o = g.owner; if (g.ins.isEmpty() && !RadioLogic.mine(g.name)) o.g = null; o.news() }     // Android ends such a group itself
                news() }
            fun enter(g: G) { this.g = g; g.ins += this; g.owner.news(); news(); later(500 + r.nextLong(2500)) { g.ip = true; news() } }
            fun act(l: List<Do>): Unit = l.forEach { d -> when (d) {
                Do.Look -> news()
                is Do.Show -> shown = d
                Do.Hide -> shown = null
                Do.StopSearch -> searching = false
                Do.Search -> if (busy) later(50) { on(Event.Refused(Task.SEARCH, No.BUSY)) } else { searching = true; later(50) { on(Event.Searching) }
                    phones.filter { it !== this }.forEach { o -> later(500 + r.nextLong(6000)) {
                        // Heard only by a phone that searches or runs a group, and not always.
                        if (searching && (o.searching || o.g?.owner === o) && r.nextDouble() > loss) o.shown?.let { on(Event.Seen(it.word, o.addr, it.quick)) }
                    } } }
                is Do.Wait -> later(d.ms) { on(Event.Ring(d.id)) }
                is Do.Host -> if (deaf) later(50) { on(Event.Refused(Task.HOST, No.ERROR, d.turn)) } else { busy = true; val j = ++job
                    later(300 + r.nextLong(2000)) { if (j == job) { busy = false; g = G(d.name, this); news() } } }
                is Do.Join -> if (deaf) later(50) { on(Event.Refused(Task.JOIN, No.ERROR, d.turn)) } else { busy = true
                    val j = ++job
                    fun scan(more: Int) { later(1000 + r.nextLong(2000)) { if (j == job) {
                        val o = phones.firstOrNull { it.g?.name == d.name && it.g?.owner === it }
                        if (o != null && r.nextDouble() > loss) { busy = false; enter(o.g!!) } else if (more > 0) scan(more - 1) else { busy = false; on(Event.Failed) }
                    } } }
                    scan(3) }
                is Do.Dial -> { busy = true; val j = ++job; later(1000) {
                    val o = phones.first { it.addr == d.address }
                    if (j == job && (o.searching || o.g?.owner === o) && r.nextDouble() > loss) { o.asked++; later(1000 + r.nextLong(8000)) { if (j == job) { busy = false
                        // Into the group that is there, or a new one.
                        if (o.accepts && !o.l.over && (o.g == null || o.g?.owner === o)) { val g = o.g ?: G("DIRECT-xx-Phone", o); o.g = g; enter(g) } else on(Event.Failed) } } }
                    else later(8000) { if (j == job) { busy = false; on(Event.Failed) } } } }
                Do.Leave -> leave()
                is Do.Linked -> links += d
                is Do.End -> { ends++; shown = null; searching = false; if (d.leave) leave() }
            } }
        }
    }
    private fun word(r: Random) = "%016x".format(r.nextLong())

    @Test fun twoPhonesFindEachOther() {
        for ((what, a, b) in listOf(Triple("new and new", true to false, true to false), Triple("old and new", false to false, true to false), Triple("old and old", false to false, false to false),
            Triple("one cannot do it the quick way", true to true, true to false), Triple("neither can", true to true, true to true))) {
            var on = 0; var time = 0L; var worst = 0L
            repeat(2000) { seed ->
                val air = Air(seed, 0.15); val r = Random(seed)
                val x = air.P(word(r), a.first, a.second); val y = air.P(word(r), b.first, b.second)
                x.go(); air.later(r.nextLong(20_000)) { y.go() }
                var took = 0L
                while (air.t < 200_000 && took == 0L) { air.until(air.t + 500); if (x.l.stage == Stage.ON && y.l.stage == Stage.ON) took = air.t }
                if (took > 0) {
                    on++; time += took; worst = maxOf(worst, took)
                    assertSame(x.g, y.g); val o = x.g!!.owner; assertSame(minOf(x.word, y.word), o.word)
                    val c = if (o === x) y else x
                    assertEquals("o", c.links.last().other); assertEquals("o", o.links.last().mine)
                    if (seed % 2 == 0) { x.stop(); air.until(air.t + 5000); assertEquals(Stage.FAILED, y.l.stage); assertEquals(RadioLogic.GONE, y.l.why) } else x.stop()
                    y.stop()
                } else {
                    air.until(400_000)
                    for (p in listOf(x, y)) { assertTrue("$what $seed ${p.l.stage}", p.l.stage == Stage.FAILED); p.stop() }
                }
                air.until(air.t + 60_000)
                for (p in listOf(x, y)) { assertEquals(1, p.ends); assertNull("$what $seed", p.g); assertNull(p.shown); assertFalse(p.searching) }
            }
            println("$what: $on of 2000 linked, ${time / maxOf(on, 1) / 1000} s on average, ${worst / 1000} s at worst")
            assertTrue("$what: $on", on > if (what == "new and new") 1980 else 1500)
        }
    }

    @Test fun stoppedAtAnyMoment() = repeat(3000) { seed ->
        val air = Air(seed, 0.2); val r = Random(seed)
        val x = air.P(word(r), r.nextInt(4) > 0); val y = air.P(word(r), r.nextInt(4) > 0, accepts = r.nextBoolean())
        x.go(); y.go(); air.until(r.nextLong(60_000)); x.stop(); assertEquals(Stage.OFF, x.l.stage)
        air.until(500_000); assertTrue(y.l.over || y.l.stage == Stage.ON); y.stop(); air.until(600_000)
        for (p in listOf(x, y)) { assertEquals(1, p.ends); assertNull("$seed", p.g); assertFalse(p.searching); assertNull(p.shown) }
    }

    @Test fun theThirdOneStops() {
        var on = 0
        repeat(1000) { seed ->
            val air = Air(seed, 0.1); val r = Random(seed)
            val (x, y, z) = List(3) { air.P(word(r), true) }
            x.go(); y.go(); z.go(); air.until(25_000); z.stop(); air.until(200_000)
            if (x.l.stage == Stage.ON && y.l.stage == Stage.ON) { on++; assertSame(x.g, y.g) }
            assertTrue(listOf(x, y).all { it.l.stage == Stage.ON || it.l.over })
        }
        println("three phones, one stops: $on of 1000 of the other two linked"); assertTrue("$on", on > 700)
    }
}
