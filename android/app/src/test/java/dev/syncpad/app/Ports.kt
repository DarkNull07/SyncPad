package dev.syncpad.app

import java.net.DatagramSocket
import java.net.ServerSocket

/** A port the laptop app can use for both TCP and UDP: Windows keeps whole ranges of UDP ports for itself. */
fun freePort(): Int {
    repeat(200) {
        val p = ServerSocket(0).use { it.localPort }
        if (runCatching { DatagramSocket(p).close() }.isSuccess) return p
    }
    error("no free port")
}
