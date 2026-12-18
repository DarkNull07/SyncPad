package dev.syncpad.app

import dev.syncpad.app.net.Updates
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files

/** Against the real GitHub release, so only when asked: -Pnet */
class SelfUpdateTest {
    @Test fun downloadsAndChecksTheLatestApp() {
        assumeTrue(System.getProperty("syncpad.net") == "true")
        val r = Updates.release("0.0.1")!!
        assertNotNull(r.apk); assertNotNull(r.sums)
        val f = File(Files.createTempDirectory("upd").toFile(), "update.apk")
        var last = 0f
        SelfUpdate.download(f, r.apk!!, r.sums!!) { last = it }
        assertTrue(f.length() > 1_000_000)
        assertEquals(1f, last, 0.001f)
        println("release ${r.version}: ${f.length()} bytes, checksum matches")
        // A file that does not match its checksum is refused and deleted.
        val wrong = runCatching { SelfUpdate.download(f, r.apk!!.replace("SyncPad.apk", "SHA256SUMS.txt"), r.sums!!) {} }
        assertTrue(wrong.isFailure); assertFalse(f.exists())
    }
}
