package dev.syncpad.app

import org.junit.After
import org.junit.Assert.*
import org.junit.Test
import java.io.File
import java.net.InetAddress
import java.net.ServerSocket
import java.nio.file.Files
import java.security.MessageDigest
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.LinkedBlockingQueue
import kotlin.concurrent.thread
import kotlin.random.Random

/** The app's own update, from a server that behaves badly. */
class DownloadTest {
    private val data = Random(1).nextBytes(2_000_000)
    private val sum = MessageDigest.getInstance("SHA-256").digest(data).joinToString("") { "%02x".format(it) }
    /** What happens to each request for the app, in turn: how many bytes of the answer go out (-1: hangs up at once, -2: 503, -3: 404). After that all goes well. */
    private val plan = LinkedBlockingQueue<Int>()
    private val ranges = CopyOnWriteArrayList<String>()
    private var resumes = true
    private val server = ServerSocket(0, 20, InetAddress.getByName("127.0.0.1"))
    private val base = "http://127.0.0.1:${server.localPort}/"
    private val file = File(Files.createTempDirectory("upd").toFile(), "update.apk")

    init {
        SelfUpdate.pauses = longArrayOf(10, 10, 10)
        thread(isDaemon = true) { while (!server.isClosed) { val s = runCatching { server.accept() }.getOrNull() ?: break; thread(isDaemon = true) { runCatching { s.use(::serve) } } } }
    }
    @After fun down() { server.close(); SelfUpdate.pauses = longArrayOf(1000, 2000, 4000, 8000, 15000) }

    private fun serve(s: java.net.Socket) {
        val lines = s.getInputStream().bufferedReader().let { r -> generateSequence { r.readLine() }.takeWhile { it.isNotEmpty() }.toList() }
        val out = s.getOutputStream()
        fun head(code: String, n: Int, more: String = "") = out.write("HTTP/1.1 $code\r\nContent-Length: $n\r\nConnection: close\r\n$more\r\n".toByteArray())
        if ("SHA256SUMS" in lines[0]) { val b = "$sum  SyncPad.apk\n".toByteArray(); head("200 OK", b.size); out.write(b); return }
        val range = lines.firstOrNull { it.startsWith("Range:", true) }?.substringAfter("bytes=")?.trimEnd('-')
        ranges += range ?: "-"
        val how = plan.poll() ?: Int.MAX_VALUE
        if (how == -1) return
        if (how == -2) return head("503 Busy", 0)
        if (how == -3) return head("404 Not Found", 0)
        val at = if (resumes) range?.toInt() ?: 0 else 0
        if (at > 0) head("206 Partial", data.size - at, "Content-Range: bytes $at-${data.size - 1}/${data.size}\r\n") else head("200 OK", data.size)
        out.write(data, at, minOf(how, data.size - at))
    }
    private fun get(): Float { var last = 0f; SelfUpdate.download(file, base + "SyncPad.apk", base + "SHA256SUMS.txt") { last = it }; assertArrayEquals(data, file.readBytes()); return last }

    @Test fun goesOnWhereItBrokeOff() {
        plan += listOf(700_000, -1, 600_000, -2)
        assertEquals(1f, get(), .001f)
        assertEquals("-", ranges.first()); assertTrue(ranges.last().toInt() > 1_000_000)
    }
    @Test fun aServerThatCannotGoOnSendsAllAgain() { resumes = false; plan += 900_000; get() }
    @Test fun anOlderFileIsNoBeginning() { file.writeBytes(ByteArray(500_000)); get(); assertEquals(listOf("-"), ranges.toList()) }
    @Test fun itGivesUpInTheEnd() {
        plan += List(9) { -2 }
        assertTrue(runCatching { get() }.isFailure); assertEquals(4, ranges.size)
        ranges.clear(); plan.clear(); plan += -3
        assertTrue(runCatching { get() }.exceptionOrNull()!!.message!!.contains("404")); assertEquals(1, ranges.size)
    }
}
