package dev.syncpad.app

import dev.syncpad.app.net.Channel
import dev.syncpad.app.net.Laptop
import dev.syncpad.app.net.SessionKeys
import dev.syncpad.app.net.Wire
import org.json.JSONObject
import java.io.DataInputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** Just enough of the laptop app to be paired with and to be shown a phone's screen. */
class FakeLaptop : AutoCloseable {
    /** One screen channel, seen from the laptop. */
    class View(val ch: Channel) {
        val got = LinkedBlockingQueue<ByteArray>()
        @Volatile var ended = false
        fun json(s: String) = ch.send(s.toByteArray())
        /** The next message for which [want] holds; others are passed over. */
        fun next(what: String, ms: Long = 5000, want: (ByteArray) -> Boolean): ByteArray {
            val end = System.nanoTime() + ms * 1_000_000
            while (true) {
                val d = got.poll(maxOf(0, end - System.nanoTime()), TimeUnit.NANOSECONDS) ?: error("no $what")
                if (want(d)) return d
            }
        }
        fun said(t: String, ms: Long = 5000) = JSONObject(String(next(t, ms) { it[0] == '{'.code.toByte() && JSONObject(String(it)).optString("t") == t }))
    }

    private val server = ServerSocket(0, 20, InetAddress.getByName("127.0.0.1"))
    val laptop = Laptop("0011223344556677", "8899aabbccddeeff", "ab".repeat(32), "MY-PC", server.localPort, emptyList())
    val hellos = CopyOnWriteArrayList<JSONObject>()
    /** Everything said on the control channel except pings. */
    val told = LinkedBlockingQueue<JSONObject>()
    val views = LinkedBlockingQueue<View>()
    @Volatile var control: Channel? = null
    @Volatile var knowsMirror = true
    @Volatile var knowsHist = false
    @Volatile var knowsRest = false
    @Volatile var can: JSONObject? = null

    init { thread(isDaemon = true) { while (!server.isClosed) { val s = runCatching { server.accept() }.getOrNull() ?: break; thread(isDaemon = true) { runCatching { serve(s) }; runCatching { s.close() } } } } }

    private fun serve(s: Socket) {
        val head = ByteArray(29)
        DataInputStream(s.getInputStream()).readFully(head)
        val mine = ByteArray(16) { it.toByte() }
        s.getOutputStream().write(Wire.MAGIC + mine)
        val k = SessionKeys(Wire.unhex(laptop.key), head.copyOfRange(13, 29), mine)
        val ch = Channel(s, k.s2c, k.c2s)
        hellos += JSONObject(String(ch.recv()))
        if (head[4].toInt() == Wire.CONTROL) {
            ch.send(JSONObject().put("t", "welcome").put("h", laptop.hostId).put("sid", 1).put("udp", 9).put("name", "MY-PC").apply { if (knowsHist) put("hist", 1); if (knowsRest) put("rest", 1); can?.let { put("can", it) } }.toString().toByteArray())
            control = ch
            while (true) {
                val d = ch.recv()
                if (d[0] != '{'.code.toByte()) continue
                val m = JSONObject(String(d))
                if (m.optString("t") == "ping") ch.send(m.put("t", "pong").toString().toByteArray()) else { if (m.optString("t") == "rest") ch.send(m.toString().toByteArray()); told += m }
            }
        }
        ch.send(JSONObject().put("t", "welcome").apply { if (knowsMirror) put("mirror", 1) }.toString().toByteArray())
        val v = View(ch)
        views += v
        try { while (true) v.got += ch.recv() } finally { v.ended = true }
    }

    fun view(ms: Long = 6000): View = views.poll(ms, TimeUnit.MILLISECONDS) ?: error("the phone opened no screen channel")
    fun toldState(ms: Long = 5000): JSONObject {
        val end = System.nanoTime() + ms * 1_000_000
        while (true) { val m = told.poll(maxOf(0, end - System.nanoTime()), TimeUnit.NANOSECONDS) ?: error("nothing said about the screen"); if (m.optString("t") == "mirror") return m }
    }
    override fun close() { server.close(); control?.close() }
}
