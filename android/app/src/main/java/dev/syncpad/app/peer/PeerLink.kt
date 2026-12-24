package dev.syncpad.app.peer

import dev.syncpad.app.p2p.P2pWire
import java.net.URI
import java.net.URLDecoder
import java.net.URLEncoder

/** Stands in for PeerCodes.kt until that is merged: what a [PeerCode] looks like inside the QR code. Anyone can make such a code, so everything in it is bounded here. */
object PeerLink {
    private val HEX = Regex("[0-9a-f]{64}")
    private val SECRET = Regex("[A-Za-z0-9_-]{8,128}")
    private val ADDR = Regex("[0-9A-Fa-f.:\\[\\]]{3,64}")

    fun encode(c: PeerCode): String {
        fun e(s: String) = URLEncoder.encode(s, "UTF-8")
        return "syncpad://phone?v=1&i=${c.id}&s=${c.secret}&n=${e(c.name)}&r=${e(c.relay)}&a=${e(c.addrs.joinToString(","))}&e=${c.until}"
    }

    fun parse(link: String): PeerCode? = runCatching {
        require(link.length <= 2000)
        val u = URI(link.trim())
        require(u.scheme == "syncpad" && u.host == "phone")
        val q = u.rawQuery.split('&').associate { it.substringBefore('=') to URLDecoder.decode(it.substringAfter('=', ""), "UTF-8") }
        require(q["v"] == "1")
        val id = q.getValue("i"); val s = q.getValue("s")
        require(HEX.matches(id) && SECRET.matches(s))
        PeerCode(id, s, P2pWire.line(q["n"].orEmpty(), 40).ifEmpty { "Phone" }, q["r"].orEmpty().takeIf { it.length <= 200 && it.startsWith("https://") }.orEmpty(),
            q["a"].orEmpty().split(',').filter { ADDR.matches(it) }.take(12), q["e"]?.toLongOrNull()?.coerceAtLeast(0) ?: 0)
    }.getOrNull()
}
