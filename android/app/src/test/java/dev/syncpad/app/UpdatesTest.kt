package dev.syncpad.app

import dev.syncpad.app.net.Updates
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class UpdatesTest {
    @Test fun thePageNamesTheVersion() {
        val base = "https://github.com/DarkNull07/SyncPad/releases/"
        assertEquals("0.16.0", Updates.named(base + "tag/v0.16.0"))
        for (other in listOf(null, "", base, base + "tag/nightly", base + "tag/v1.2.3/x", "https://login.example/", "https://evil.example/releases/tag/v9.0.0")) assertNull(other, Updates.named(other))
    }

    @Test fun comparesVersions() {
        assertTrue(Updates.newer("v0.3.0", "0.2.1"))
        assertTrue(Updates.newer("0.10.0", "0.9.9"))
        assertTrue(Updates.newer("1.0", "0.9.9"))
        assertFalse(Updates.newer("0.2.1", "0.2.1"))
        assertFalse(Updates.newer("0.2.0", "0.2.1"))
        assertFalse(Updates.newer("nightly", "0.2.1"))
        assertFalse(Updates.newer("0.3.0", ""))
    }
}
