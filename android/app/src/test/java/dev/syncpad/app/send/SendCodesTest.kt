package dev.syncpad.app.send

import dev.syncpad.app.net.IrohNode
import org.junit.After
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayInputStream
import java.io.File
import java.util.concurrent.ConcurrentHashMap
import kotlin.random.Random

/** Files with a code between two sides on this computer, over real iroh, and with the real laptop code. */
class SendCodesTest {
    @get:Rule val tmp = TemporaryFolder()
    private val where = ConcurrentHashMap<String, () -> Int>()
    private val nodes = ArrayList<IrohNode>()

    inner class Side(val name: String, val dir: File = tmp.newFolder(name), val notes: File = tmp.newFolder("$name notes")) {
        val node = IrohNode({ Random.nextBytes(32) }, local = true).also { nodes += it; it.start() }
        val done = java.util.concurrent.CopyOnWriteArrayList<CodeView>()
        val codes = Codes({ name }, { k -> IrohNode({ k }, local = true).also { n -> nodes += n; where[IrohIds.of(k)] = { n.port } } },
            { id -> node.connect(id, null, listOf("127.0.0.1:${where[id]?.invoke() ?: 9}"), SendCode.ALPN) }, DiskStore(notes, PlainFiles(dir)), onDone = { done += it })
        fun view(id: String) = codes.views.first { it.id == id }
        fun offer(vararg s: Source): CodeView = codes.offer(s.toList(), s[0].path.substringBefore('/'))!!.let { id -> await("ready") { view(id).state == CodeState.READY }; view(id) }
        fun look(code: String): String = codes.get(SendCode.pretty(code))!!.also { id -> await("offered") { view(id).state.let { s -> s != CodeState.FINDING } }; assertEquals(view(id).why, CodeState.OFFERED, view(id).state) }
    }

    @After fun down() { nodes.forEach { it.shutdown() }; Codes.FIND = 45; Codes.SPARE = 200L shl 20 }
    private fun await(what: String, ms: Long = 40_000, ok: () -> Boolean) { val end = System.currentTimeMillis() + ms; while (!ok()) { check(System.currentTimeMillis() < end) { "timed out: $what" }; Thread.sleep(10) } }
    private fun src(path: String, d: ByteArray, slow: Long = 0) = Source(path, d.size.toLong(), 5, { d.size.toLong() to 5L }) { at ->
        object : ByteArrayInputStream(d, at.toInt(), d.size - at.toInt()) { override fun read(b: ByteArray, o: Int, l: Int): Int { if (slow > 0) Thread.sleep(slow); return super.read(b, o, l) } } }

    @Test fun codesAndKeysAreThoseOfTheLaptop() {
        assertEquals("25ae4a6f6e7a36f31773896c9237d10d6c7a0982317d46c66d0ef0193da5ccba", SendCode.hex(SendCode.key("ABCDEFGHJK")))
        val c = SendCode.new(); val p = SendCode.pretty(c)
        for (t in listOf(c, p, p.lowercase(), " $p ", SendCode.link(c), "syncpad://get/$p", "Here: ${SendCode.link(c)} bye")) assertEquals(t, c, SendCode.read(t))
        for (t in listOf("", "ABCDE", "https://x.app/get", "syncpad://pair?v=1&h=ABCDEFGHJK", "syncpad://phone/ABCDEFGHJK", "ABCDEFGHJKL")) assertEquals(t, "", SendCode.read(t))
        assertEquals(listOf("a", "b.txt"), Codes.clean("../../a/b.txt")); assertEquals(listOf("file"), Codes.clean("../..")); assertEquals(listOf("C_", "x"), Codes.clean("C:\\x"))
    }

    @Test fun aFolderThereAndNothingBeforeTheYes() {
        val a = Side("Ada"); val b = Side("Ben")
        val big = Random(1).nextBytes(20_000_000)
        val v = a.offer(src("Trip/big.bin", big), src("Trip/in/é.txt", "x".toByteArray()), src("Trip/empty", ByteArray(0)))
        val id = b.look(v.code)
        assertEquals("Ada", b.view(id).who); assertEquals(3, b.view(id).count); assertEquals("Trip", b.view(id).name); assertEquals(0, b.dir.list()!!.size)
        await("seen") { a.view(v.id).looking && a.view(v.id).who == "Ben" }; assertFalse(a.view(v.id).began)
        val t = System.nanoTime()
        b.codes.accept(id)
        await("done") { b.view(id).state == CodeState.DONE }
        println("SEND 20 MB in ${(System.nanoTime() - t) / 1_000_000} ms")
        assertArrayEquals(big, File(b.dir, "Trip/big.bin").readBytes()); assertEquals("x", File(b.dir, "Trip/in/é.txt").readText()); assertTrue(File(b.dir, "Trip/empty").exists())
        await("used up") { a.view(v.id).state == CodeState.DONE }; assertEquals(listOf("Ben"), a.view(v.id).had); assertEquals(1, a.done.size); assertEquals(1, b.done.size); assertEquals(0, b.notes.list()!!.size)
    }

    @Test fun onePersonStopAndTimeUp() {
        val a = Side("Ada"); val b = Side("Ben"); val c = Side("Cem")
        repeat(8) {                                                  // what is left behind depends on the moment
            val v = a.offer(src("f", ByteArray(9_000_000), slow = 20))
            val x = b.look(v.code); val y = c.look(v.code)
            b.codes.accept(x); await("b began") { a.view(v.id).began }
            c.codes.accept(y); await("c is told") { c.view(y).state == CodeState.OVER }; assertEquals("taken", c.view(y).why); assertEquals(0, c.dir.list()!!.size)
            a.codes.stop(v.id); await("b is told") { b.view(x).state == CodeState.OVER }; assertEquals("stopped", b.view(x).why); assertEquals(0, b.dir.list()!!.size)
        }
        Codes.FIND = 2
        val z = b.codes.get("ABCDEFGHJK")!!; await("nobody") { b.view(z).state == CodeState.OVER }; assertEquals("find", b.view(z).why)
        assertNull(b.codes.get("nonsense")); val w = a.offer(src("f", ByteArray(5))); assertNull("its own", a.codes.get(w.code))
    }

    @Test fun goesOnAfterADropoutAndAfterARestart() {
        val a = Side("Ada"); var b = Side("Ben")
        val d = Random(2).nextBytes(40_000_000)
        val v = a.offer(src("d/f", d, slow = 25), src("d/s", "s".toByteArray()))
        var id = b.look(v.code); b.codes.accept(id)
        await("moving") { b.view(id).done > 6_000_000 }
        b.node.shutdown()                                             // gone in the middle, with everything it knew
        val had = b.view(id).done
        b = Side("Ben2", b.dir, b.notes)
        a.codes.set(v.id, once = false, how = 1)
        id = b.look(v.code)
        assertTrue("${b.view(id).done} of $had", b.view(id).done in had - 3_000_000..had + 3_000_000)
        b.codes.accept(id); await("done") { b.view(id).state == CodeState.DONE }
        assertArrayEquals(d, File(b.dir, "d/f").readBytes()); assertEquals(setOf("f", "s"), File(b.dir, "d").list()!!.toSet())
    }

    @Test fun changedFilesNoRoomAndTheSameName() {
        val a = Side("Ada"); val b = Side("Ben")
        File(b.dir, "z").writeText("mine")
        val gone = Source("y", 3, 5, { throw java.io.IOException() }) { throw java.io.IOException() }
        val v = a.offer(src("z", "new".toByteArray()), gone)
        a.codes.set(v.id, once = false, how = 2)
        Codes.SPARE = 1L shl 60
        var id = b.look(v.code); b.codes.accept(id); await("no room") { b.view(id).state == CodeState.OVER }; assertEquals("space", b.view(id).why)
        Codes.SPARE = 0
        id = b.look(v.code); b.codes.accept(id); await("done") { b.view(id).state == CodeState.DONE }
        assertEquals(1, b.view(id).bad); assertEquals("mine", File(b.dir, "z").readText()); assertEquals("new", File(b.dir, "z (1)").readText()); assertEquals(2, b.dir.list()!!.size)
        assertEquals(CodeState.READY, a.view(v.id).state); assertEquals(0L, a.view(v.id).until)
    }

    @Test fun thousandsOfSmallFiles() {
        val a = Side("Ada"); val b = Side("Ben")
        val v = a.offer(*Array(3000) { src("many/a rather long name for a file, number $it.txt", "$it".toByteArray()) })
        val id = b.look(v.code); val t = System.nanoTime(); b.codes.accept(id)
        await("done", 120_000) { b.view(id).state == CodeState.DONE }
        println("SEND 3000 files in ${(System.nanoTime() - t) / 1_000_000} ms"); assertEquals(3000, File(b.dir, "many").list()!!.size)
    }

    @Test fun withTheRealLaptop() {
        val host = File(System.getProperty("syncpad.host")!!)
        val python = generateSequence(host) { it.parentFile }.map { File(it, "host/.venv/Scripts/python.exe") }.firstOrNull { it.exists() }
        org.junit.Assume.assumeTrue("no Python environment", python != null)
        val there = File(tmp.root, "laptop"); val p = ProcessBuilder(python!!.path, "-u", "tests/sendcode_peer.py", there.path).directory(host).redirectErrorStream(true).start()
        try {
            val out = p.inputStream.bufferedReader(); val put = p.outputStream.bufferedWriter()
            fun hear(w: String): List<String> { while (true) { val l = out.readLine() ?: error("the laptop ended"); if (l.startsWith("$w ") || l == w) return l.split(" "); println("laptop: $l") } }
            fun say(s: String) { put.write(s + "\n"); put.flush() }
            hear("ready")
            val a = Side("Ada"); val big = Random(3).nextBytes(12_000_000)
            // laptop to phone
            val folder = tmp.newFolder("Work"); File(folder, "in").mkdir(); File(folder, "in/big.bin").writeBytes(big); File(folder, "note.txt").writeText("hi")
            say("offer ${folder.path}")
            hear("offered").let { (_, code, id, port) -> assertEquals(id, IrohIds.of(SendCode.key(code))); where[id] = { port.toInt() }
                val g = a.look(code); assertEquals("Studio", a.view(g).who); a.codes.accept(g); await("from the laptop") { a.view(g).state == CodeState.DONE } }
            assertArrayEquals(big, File(a.dir, "Work/in/big.bin").readBytes()); assertEquals("done", hear("state")[1])
            // phone to laptop
            val v = a.offer(src("Pics/big.bin", big), src("Pics/deep/x", "y".toByteArray())); val id = IrohIds.of(SendCode.key(v.code))
            say("get ${v.code} $id ${where[id]!!()}")
            assertEquals("done", hear("state")[1]); await("used up") { a.view(v.id).state == CodeState.DONE }
            assertArrayEquals(big, File(there, "Pics/big.bin").readBytes()); assertEquals("y", File(there, "Pics/deep/x").readText())
        } finally { p.destroyForcibly() }
    }
}
