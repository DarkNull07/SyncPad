package dev.syncpad.app.peer

import java.io.IOException
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.thread
import kotlin.concurrent.withLock

/** What is between two made-up phones. It can be cut, also after a number of bytes, and what is under way is lost then. */
class Ether {
    @Volatile var up = true; private set
    val lines = CopyOnWriteArrayList<Pipe>()
    val budget = AtomicLong(Long.MAX_VALUE)
    val bytes = AtomicLong()
    val cuts = AtomicInteger()
    /** What is done with every frame on its way; null loses the connection instead. */
    @Volatile var filter: (ByteArray) -> ByteArray? = { it }
    @Volatile var slow = 0L

    fun cut() { cuts.incrementAndGet(); lines.forEach { it.kill() }; lines.clear() }
    fun up(on: Boolean, vararg tell: FakeNet) { up = on; if (!on) cut(); tell.forEach { it.tell(if (on) Way.NEARBY else Way.NONE) } }
    fun pass(d: ByteArray): ByteArray {
        if (slow > 0) Thread.sleep(slow)
        val out = filter(d)
        if (out == null || budget.addAndGet(-d.size.toLong()) < 0) { budget.set(Long.MAX_VALUE); cut(); throw IOException("cut") }
        bytes.addAndGet(d.size.toLong())
        return out
    }
}

/** One direction, with room for a few MB. */
class Pipe {
    private val lock = ReentrantLock(); private val moved = lock.newCondition()
    private val q = ArrayDeque<ByteArray>(); private var size = 0L; private var dead = false
    fun kill() = lock.withLock { dead = true; q.clear(); moved.signalAll() }
    fun put(d: ByteArray) = lock.withLock { while (!dead && size > 2_000_000) moved.await(); if (dead) throw IOException("gone"); q += d; size += d.size; moved.signalAll() }
    fun take(): ByteArray = lock.withLock { while (!dead && q.isEmpty()) moved.await(); if (dead) throw IOException("gone"); q.removeFirst().also { size -= it.size; moved.signalAll() } }
}

/** One phone's end. Closing a stream loses what the other side did not read yet, which is the worst a real one may do. */
class FakeNet(override val me: String, private val air: Ether) : PeerNet {
    lateinit var other: FakeNet
    @Volatile var patience = 300L
    val opened = AtomicInteger()
    val calls = AtomicInteger()

    private inner class End(val to: Pipe, val from: Pipe) : Line {
        override fun send(d: ByteArray, off: Int, len: Int) { require(len <= Line.MAX); to.put(air.pass(d.copyOfRange(off, off + len))) }
        override fun recv() = from.take()
        override fun close() { to.kill(); from.kill(); air.lines.remove(to); air.lines.remove(from) }
    }

    override fun open(peer: String, timeoutMs: Long): Line? {
        calls.incrementAndGet()
        val end = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(minOf(patience, timeoutMs))
        while (!air.up || peer != other.me) { if (System.nanoTime() > end) return null; Thread.sleep(5) }
        opened.incrementAndGet()
        val a = Pipe(); val b = Pipe()
        air.lines += a; air.lines += b
        val theirs = End(b, a)
        thread(isDaemon = true) { other.onLine(me, theirs) }
        return End(a, b)
    }
    fun tell(w: Way) { val to = other.me; thread(isDaemon = true) { onWay(to, w) }.join() }
    override fun way(peer: String) = if (air.up) Way.NEARBY else Way.NONE
    override fun greet() {}
    override fun drop(peer: String) {}
    override var onLine: (String, Line) -> Unit = { _, l -> l.close() }
    override var onWay: (String, Way) -> Unit = { _, _ -> }
    override fun invite(ask: (String, (Boolean) -> Unit) -> Unit, done: (Peer?, String) -> Unit): PeerCode? = null
    override fun join(code: PeerCode, done: (Peer?, String) -> Unit) {}
    override fun cancelPairing() {}
}
