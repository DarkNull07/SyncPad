package dev.syncpad.app

import dev.syncpad.app.net.Laptop
import dev.syncpad.app.net.Link
import dev.syncpad.app.net.Phase
import dev.syncpad.app.net.Wire
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread

/** The phone's real networking code against the real Windows host, in dry-run mode. */
class LinkTest {
    private val host = File(System.getProperty("syncpad.host")!!)
    private val python = File(host, ".venv/Scripts/python.exe")
    private val cfg = Files.createTempDirectory("syncpad").toFile()
    private val port = freePort()
    private val out = CopyOnWriteArrayList<String>()
    private var proc: Process? = null
    private val link = Link("JUnit", discover = false)

    private fun startHost(): String {
        val p = ProcessBuilder(python.path, "-u", "syncpad_host.py", "--console", "--dry-run", "--local-only", "--port", "$port", "--config", cfg.path)
            .directory(host).redirectErrorStream(true).start()
        proc = p
        val r = p.inputStream.bufferedReader()
        val first = r.readLine() ?: error("host did not start")
        thread(isDaemon = true) { runCatching { r.forEachLine { out += it } } }
        return first
    }

    private fun await(what: String, ms: Long = 6000, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + ms
        while (!ok()) { if (System.currentTimeMillis() > end) fail("timed out: $what\nstatus ${link.status}\n${out.takeLast(15).joinToString("\n")}"); Thread.sleep(10) }
    }

    private fun moved(): Pair<Int, Int> {
        var x = 0; var y = 0
        out.filter { it.startsWith("[dry-run] move ") }.forEach { l -> l.split(' ').let { x += it[2].toInt(); y += it[3].toInt() } }
        return x to y
    }

    @Before fun up() {
        org.junit.Assume.assumeTrue("needs the host virtualenv", python.exists())
        Link.udpOnLoopback = true
    }

    @After fun down() { link.stop(); proc?.destroyForcibly(); cfg.deleteRecursively(); Link.udpOnLoopback = false }

    /** SyncPad is closed: nothing is sent any more, the laptop does not mind, and what it sends still arrives. */
    @Test fun aRestingPhoneStaysConnected() {
        val got = CopyOnWriteArrayList<JSONObject>(); link.onMessage = { got += it }
        link.start(Laptop.parse(startHost())!!)
        await("connect") { link.status.phase == Phase.CONNECTED }
        assertTrue(link.rests); val s = link.session
        link.rest(true); Thread.sleep(9000)                        // twice what the laptop allows a phone that is awake
        assertEquals(Phase.CONNECTED, link.status.phase); assertEquals("the same connection", s, link.session)
        link.json(JSONObject().put("t", "combo").put("keys", org.json.JSONArray(listOf("no such key")))); await("still heard") { got.any { it.optString("t") == "notice" } }
        link.check(); Thread.sleep(5000); assertEquals("it answered", s, link.session)
        link.rest(false); await("awake") { link.status.udp }; Thread.sleep(4500); assertEquals(s, link.session)
    }

    /** The laptop goes away and comes back: not searched for meanwhile, found at once when told. */
    @Test fun aRestingPhoneComesBackWhenItIsCalled() {
        val at = Laptop.parse(startHost())!!
        link.start(at); await("connect") { link.status.phase == Phase.CONNECTED }
        link.rest(true); Thread.sleep(300)
        proc!!.destroyForcibly(); proc!!.waitFor()
        await("lost") { link.status.phase == Phase.SEARCHING }; await("gives up", 15_000) { link.idle }
        startHost(); Thread.sleep(1500); assertEquals(Phase.SEARCHING, link.status.phase)
        link.nudge(); await("back") { link.status.phase == Phase.CONNECTED }
        link.park(); await("parked") { link.idle }; Thread.sleep(1000); assertEquals(Phase.SEARCHING, link.status.phase)
        link.nudge(); await("back again") { link.status.phase == Phase.CONNECTED }
    }

    @Test fun aKnockIsHeard() {
        val p = java.net.DatagramSocket(0).use { it.localPort }; val ids = CopyOnWriteArrayList<String>()
        dev.syncpad.app.net.Knocks(p) { ids += it.hostId }.use {
            java.net.DatagramSocket().use { s -> for (t in listOf("nonsense", "SPD!{\"h\":\"0011\",\"p\":1}")) t.toByteArray().let { b -> s.send(java.net.DatagramPacket(b, b.size, java.net.InetAddress.getLoopbackAddress(), p)) } }
            await("knock") { ids.size == 1 }
        }
        assertEquals("0011", ids.single())
    }

    @Test fun fullSession() {
        link.start(Laptop.parse(startHost())!!)
        await("connect") { link.status.phase == Phase.CONNECTED }
        await("udp") { link.status.udp }
        repeat(400) { link.move(1.25f, -0.5f); Thread.sleep(1) }
        link.button(0, true); link.button(0, false)
        await("click") { out.any { it.contains("button 0 False") } }
        assertEquals(500 to -200, moved())
        assertTrue(out.any { it == "[dry-run] button 0 True (1000, 300)" })
        link.scroll(0f, 45.5f); link.scroll(0f, 74.5f)
        await("scroll") { out.filter { it.contains(" wheel ") }.sumOf { it.substringAfterLast(' ').toInt() } == 120 }
        link.json(JSONObject().put("t", "text").put("s", "hello"))
        await("text") { out.any { it == "[dry-run] text hello" } }
    }

    /** The laptop's real video, taken apart the way the decoder needs it. Says "novideo" where there is no encoder. */
    @Test fun screenAsVideo() {
        link.start(Laptop.parse(startHost())!!)
        await("connect") { link.status.phase == Phase.CONNECTED }
        val ch = link.openChannel(Wire.SCREEN)!!
        assertEquals(2, ch.welcome.getInt("video"))
        ch.send(JSONObject().put("t", "stream").put("w", 1280).put("m", 0).toString().toByteArray())
        var last = 0
        while (last < 4) {
            val d = ch.recv()
            if (d[0] == '{'.code.toByte()) { assertEquals("novideo", JSONObject(String(d)).getString("t")); return }
            assertEquals(Wire.VIDEO, d[0])
            val number = java.nio.ByteBuffer.wrap(d, 2, 4).int
            if (number == 0) { if (d[1].toInt() and 2 != 0) return; continue }       // locked: a picture instead
            assertEquals(last + 1, number)
            if (number == 1) {
                assertEquals(1, d[1].toInt() and 1)
                assertEquals(1280, java.nio.ByteBuffer.wrap(d, 10, 2).short.toInt())
                listOf(7, 8, 5).forEach { assertNotNull("unit $it", dev.syncpad.app.ui.H264.unit(d, 15, it)) }
            }
            last = number
            ch.send(java.nio.ByteBuffer.allocate(5).put(Wire.ACK).putInt(number).array())
        }
        // Another tab and back: silence, then a picture that stands alone.
        ch.send("""{"t":"pause"}""".toByteArray())
        ch.send(JSONObject().put("t", "resume").toString().toByteArray())
        while (true) {
            val d = ch.recv()
            if (d[0] != Wire.VIDEO || java.nio.ByteBuffer.wrap(d, 2, 4).int == 0) continue
            ch.send(java.nio.ByteBuffer.allocate(5).put(Wire.ACK).put(d, 2, 4).array())
            if (d[1].toInt() and 1 != 0) { listOf(7, 8, 5).forEach { assertNotNull("unit $it", dev.syncpad.app.ui.H264.unit(d, 15, it)) }; break }
        }
        ch.close()
    }

    @Test fun videoUnits() {
        val d = byteArrayOf(9, 9, 0, 0, 0, 1, 0x67, 1, 2, 0, 0, 0, 1, 0x68, 3, 0, 0, 1, 0x65, 4)
        val unit = { t: Int -> dev.syncpad.app.ui.H264.unit(d, 2, t)?.toList() }
        assertEquals(listOf<Byte>(0, 0, 0, 1, 0x67, 1, 2), unit(7))
        assertEquals(listOf<Byte>(0, 0, 0, 1, 0x68, 3), unit(8))
        assertEquals(listOf<Byte>(0, 0, 0, 1, 0x65, 4), unit(5))
        assertNull(unit(1))
    }

    /** Pings slow down when nobody touches the phone, and the link must survive that and wake at once. */
    @Test fun restsAndWakes() {
        link.start(Laptop.parse(startHost())!!)
        await("udp") { link.status.udp }
        Thread.sleep(13_000)
        assertEquals(Phase.CONNECTED, link.status.phase); assertTrue(link.status.udp)
        link.move(10f, 0f)
        await("move after rest", 500) { moved() == 10 to 0 }
    }

    @Test fun tcpOnlyLikeACable() {
        Link.udpOnLoopback = false
        link.start(Laptop.parse(startHost())!!)
        await("connect") { link.status.phase == Phase.CONNECTED && link.status.rtt >= 0 }
        assertEquals("USB", link.status.via); assertFalse(link.status.udp)
        repeat(300) { link.move(2f, 1f); if (it % 10 == 0) Thread.sleep(1) }
        link.button(1, true); link.button(1, false)
        await("click") { out.any { it.contains("button 1 False") } }
        assertEquals(600 to 300, moved())
    }

    @Test fun reconnectsAfterHostRestartAndReleasesKeys() {
        val l = Laptop.parse(startHost())!!
        link.start(l)
        await("connect") { link.status.phase == Phase.CONNECTED }
        link.json(JSONObject().put("t", "key").put("k", "w").put("d", 1))
        await("held") { out.any { it == "[dry-run] key w True" } }
        link.stop()
        await("released") { out.any { it == "[dry-run] key w False" } }
        link.start(l)
        await("connect again") { link.status.phase == Phase.CONNECTED }
        proc!!.destroyForcibly().waitFor()
        await("noticed") { link.status.phase != Phase.CONNECTED }
        startHost()
        val t = System.currentTimeMillis()
        await("reconnect", 10_000) { link.status.phase == Phase.CONNECTED }
        println("reconnected ${System.currentTimeMillis() - t} ms after host start")
        out.clear()
        link.move(10f, 0f)
        await("moves after reconnect") { moved() == (10 to 0) }
    }

    /** Found on a real phone: earlier movement was replayed as one jump after reconnecting. */
    @Test fun reconnectDoesNotReplayOldMovement() {
        val l = Laptop.parse(startHost())!!
        link.start(l)
        await("connect") { link.status.phase == Phase.CONNECTED }
        repeat(50) { link.move(8f, -6f); Thread.sleep(1) }
        await("first moves") { moved() == (400 to -300) }
        repeat(2) {
            link.stop()
            Thread.sleep(300)
            out.clear()                 // before reconnecting: the jump happens on connect
            link.start(l)
            await("connect again") { link.status.phase == Phase.CONNECTED }
            Thread.sleep(300)
            assertEquals("nothing moves by itself", 0 to 0, moved())
            link.move(5f, 0f)
            link.button(1, true); link.button(1, false)
            await("click") { out.any { it.contains("button 1 False") } }
            assertEquals(5 to 0, moved())
        }
    }

    @Test fun filesAndScreenChannels() {
        link.start(Laptop.parse(startHost())!!)
        await("connect") { link.status.phase == Phase.CONNECTED }
        val ch = link.openChannel(Wire.SCREEN)!!
        // Windows gives no picture while this computer is locked; the host then answers with an empty
        // frame and the phone asks again. So does this, until a real one comes.
        val end = System.nanoTime() + 30_000_000_000L
        var f: ByteArray
        do {
            ch.send("""{"t":"next","w":640,"q":50}""".toByteArray())
            f = ch.recv()
        } while (f.size <= 10 && System.nanoTime() < end)
        assertTrue("no picture in 30 s: is this computer locked?", f.size > 10)
        assertEquals(0x10, f[0].toInt()); assertEquals(0xFF.toByte(), f[10]); assertEquals(0xD8.toByte(), f[11])
        ch.close()
        val up = link.openChannel(Wire.FILE)!!
        up.send("""{"t":"put","name":"x.bin","size":1}""".toByteArray())
        assertEquals("go", JSONObject(String(up.recv())).getString("t"))
        up.close()                              // abandoned: the host must discard it
    }

    /** Loopback counts as the cable here, so Wi-Fi mode must refuse it. */
    @Test fun modeDecidesWhichWayIsUsed() {
        val l = Laptop.parse(startHost())!!.copy(ips = emptyList())
        link.mode = dev.syncpad.app.net.Mode.WIFI
        link.start(l)
        Thread.sleep(2500)
        assertNotEquals(Phase.CONNECTED, link.status.phase)
        link.mode = dev.syncpad.app.net.Mode.USB
        await("usb", 4000) { link.status.phase == Phase.CONNECTED && link.status.via == "USB" }
        link.json(JSONObject().put("t", "key").put("k", "shift").put("d", 1))
        await("held") { out.any { it == "[dry-run] key shift True" } }
        link.mode = dev.syncpad.app.net.Mode.WIFI
        await("dropped", 3000) { link.status.phase != Phase.CONNECTED }
        await("released") { out.any { it == "[dry-run] key shift False" } }
        Thread.sleep(1500)
        assertNotEquals(Phase.CONNECTED, link.status.phase)
        link.mode = dev.syncpad.app.net.Mode.BT                // Bluetooth still keeps the link, for files
        await("back", 4000) { link.status.phase == Phase.CONNECTED }
        link.mode = dev.syncpad.app.net.Mode.AUTO
        Thread.sleep(800)
        assertEquals(Phase.CONNECTED, link.status.phase)       // an allowed link is left alone
    }

    @Test fun wrongKeyNeverConnects() {
        val l = Laptop.parse(startHost())!!
        link.start(l.copy(key = "00".repeat(32)))
        Thread.sleep(2500)
        assertNotEquals(Phase.CONNECTED, link.status.phase)
        assertTrue(out.isEmpty())
    }

    @Test fun latency() {
        link.start(Laptop.parse(startHost())!!)
        await("udp") { link.status.udp }
        val got = ArrayList<Double>()
        repeat(60) {
            val n = out.size
            val t = System.nanoTime()
            link.move(1f, 0f)
            while (out.size == n && System.nanoTime() - t < 500_000_000) Thread.onSpinWait()
            got += (System.nanoTime() - t) / 1e6
            Thread.sleep(12)
        }
        got.sort()
        println("touch to injection on this machine: median %.2f ms, p95 %.2f ms".format(got[30], got[56]))
        assertTrue(got[30] < 10)
    }
}
