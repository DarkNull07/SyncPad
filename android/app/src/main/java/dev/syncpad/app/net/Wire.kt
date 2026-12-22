package dev.syncpad.app.net

import java.io.DataInputStream
import java.io.IOException
import java.io.OutputStream
import java.net.Socket
import java.net.URI
import java.net.URLDecoder
import java.nio.ByteBuffer
import java.security.GeneralSecurityException
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/** Framing and encryption. See docs/PROTOCOL.md. */
object Wire {
    const val PORT = 47800
    const val DISCOVERY_PORT = 47801
    const val CONTROL = 1
    const val SCREEN = 2
    const val FILE = 3
    /** This phone's screen, to the laptop. */
    const val MIRROR = 6
    const val STATE: Byte = 1
    const val BUTTON: Byte = 2
    const val UPING: Byte = 9
    const val DATA: Byte = 0x20
    const val VIDEO: Byte = 0x11
    const val ACK: Byte = 0x12
    const val TOUCH: Byte = 0x13
    const val SCROLL: Byte = 0x14
    const val TAG = 16
    const val MAX_FRAME = 4 * 1024 * 1024
    val MAGIC = "SPD1".toByteArray()

    fun hkdf(key: ByteArray, salt: ByteArray, info: ByteArray, length: Int = 32): ByteArray {
        fun mac(k: ByteArray, vararg parts: ByteArray): ByteArray = Mac.getInstance("HmacSHA256").run {
            init(SecretKeySpec(k, "HmacSHA256"))
            parts.forEach { update(it) }
            doFinal()
        }
        val prk = mac(salt, key)
        var out = ByteArray(0)
        var block = ByteArray(0)
        var i = 1
        while (out.size < length) {
            block = mac(prk, block, info, byteArrayOf(i++.toByte()))
            out += block
        }
        return out.copyOf(length)
    }

    fun hex(b: ByteArray) = b.joinToString("") { "%02x".format(it.toInt() and 0xff) }

    fun unhex(s: String): ByteArray {
        require(s.length % 2 == 0)
        return ByteArray(s.length / 2) { s.substring(it * 2, it * 2 + 2).toInt(16).toByte() }
    }
}

class SessionKeys(psk: ByteArray, clientNonce: ByteArray, hostNonce: ByteArray) {
    private val salt = clientNonce + hostNonce
    private val make = { label: String -> Wire.hkdf(psk, salt, "syncpad1 $label".toByteArray()) }
    val c2s = make("c2s")
    val s2c = make("s2c")
    val udpC2s = make("udp c2s")
    val udpS2c = make("udp s2c")
}

/** AES-GCM with a counter nonce. One instance per direction; not thread safe. */
class Gcm(key: ByteArray, private val mode: Int) {
    private val spec = SecretKeySpec(key, "AES")
    private val cipher = Cipher.getInstance("AES/GCM/NoPadding")

    fun run(counter: Long, data: ByteArray, off: Int, len: Int, aad: ByteArray): ByteArray {
        val nonce = ByteBuffer.allocate(12).putInt(0).putLong(counter).array()
        cipher.init(mode, spec, GCMParameterSpec(128, nonce))
        cipher.updateAAD(aad)
        return cipher.doFinal(data, off, len)
    }
}

/** An encrypted, framed TCP connection. send() is thread safe; recv() is for one thread. */
class Channel(val socket: Socket, sendKey: ByteArray, recvKey: ByteArray) {
    private val tx = Gcm(sendKey, Cipher.ENCRYPT_MODE)
    private val rx = Gcm(recvKey, Cipher.DECRYPT_MODE)
    private var txN = 0L
    private var rxN = 0L
    /** The laptop's first message on this channel: what it can do. */
    @Volatile var welcome = org.json.JSONObject()
    private val input = DataInputStream(socket.getInputStream().buffered(64 * 1024))
    private val output: OutputStream = socket.getOutputStream()

    @Synchronized
    fun send(data: ByteArray, off: Int = 0, len: Int = data.size) {
        val head = ByteBuffer.allocate(4).putInt(len + Wire.TAG).array()
        val body = tx.run(txN++, data, off, len, head)
        // One write per frame, so it leaves as one segment with TCP_NODELAY.
        output.write(head + body)
        output.flush()
    }

    fun recv(): ByteArray {
        val head = ByteArray(4)
        input.readFully(head)
        val n = ByteBuffer.wrap(head).int
        if (n < Wire.TAG || n > Wire.MAX_FRAME + Wire.TAG) throw IOException("bad frame length")
        val body = ByteArray(n)
        input.readFully(body)
        try {
            return rx.run(rxN++, body, 0, n, head)
        } catch (e: GeneralSecurityException) {
            throw IOException("authentication failed", e)
        }
    }

    fun close() = runCatching { socket.close() }.let { }
}

class UdpCrypto(private val sid: Int, sendKey: ByteArray, recvKey: ByteArray) {
    private val tx = Gcm(sendKey, Cipher.ENCRYPT_MODE)
    private val rx = Gcm(recvKey, Cipher.DECRYPT_MODE)
    private var seq = 0L
    private var seen = 0L

    fun seal(data: ByteArray): ByteArray {
        val head = ByteBuffer.allocate(12).putInt(sid).putLong(++seq).array()
        return head + tx.run(seq, data, 0, data.size, head)
    }

    fun open(p: ByteArray, len: Int): ByteArray? {
        if (len < 12 + Wire.TAG) return null
        val n = ByteBuffer.wrap(p, 4, 8).long
        if (n <= seen) return null
        return try {
            rx.run(n, p, 12, len - 12, p.copyOf(12)).also { seen = n }
        } catch (_: GeneralSecurityException) {
            null
        }
    }
}

/**
 * A laptop's answer to "SPD?". Newer hosts add `caps` (e.g. "link"), `fp` and `name`;
 * older ones send only `h`, so everything past it is optional.
 */
data class Beacon(val hostId: String, val caps: Set<String> = emptySet(), val fp: String = "", val name: String = "") {
    val link get() = "link" in caps
    companion object {
        fun parse(text: String): Beacon? = runCatching {
            require(text.startsWith("SPD!"))
            val o = org.json.JSONObject(text.drop(4))
            val caps = o.optJSONArray("caps")?.let { a -> (0 until a.length()).mapNotNull { a.optString(it).takeIf(String::isNotEmpty) }.toSet() }.orEmpty()
            Beacon(o.getString("h"), caps, o.optString("fp").lowercase().takeIf { it.matches(Regex("[0-9a-f]{16}")) }.orEmpty(), o.optString("name").take(40))
        }.getOrNull()
    }
}

/** Whom this laptop is Linked with, from the welcome's "link" and later "linkstate" messages. */
data class LinkState(val peer: String = "", val role: String = "idle") {
    /** "A ⇄ B · A controlling", or "" when there is no other laptop. */
    fun label(self: String): String = when {
        peer.isEmpty() -> ""
        role == "controller" -> "$self ⇄ $peer · $self controlling"
        role == "target" -> "$self ⇄ $peer · $peer controlling"
        else -> "$self ⇄ $peer"
    }
    companion object {
        fun parse(o: org.json.JSONObject?): LinkState? = o?.let {
            LinkState(it.optString("peer").take(40), it.optString("role", "idle").takeIf { r -> r in setOf("controller", "target", "idle") } ?: "idle")
        }
    }
}

/** What a pairing link carries, and what the phone remembers about a laptop. */
data class Laptop(
    val hostId: String, val deviceId: String, val key: String, val name: String, val port: Int,
    val ips: List<String>, val remote: String = "",
) {
    companion object {
        fun parse(link: String): Laptop? = runCatching {
            val u = URI(link.trim())
            require(u.scheme == "syncpad" && u.host == "pair")
            val q = u.rawQuery.split('&').associate {
                it.substringBefore('=') to URLDecoder.decode(it.substringAfter('=', ""), "UTF-8")
            }
            require(q["v"] == "1")
            val h = q.getValue("h"); val d = q.getValue("d"); val k = q.getValue("k")
            require(Wire.unhex(h).size == 8 && Wire.unhex(d).size == 8 && Wire.unhex(k).size == 32)
            Laptop(h, d, k, q["n"].orEmpty().ifBlank { "Laptop" }.take(40), q.getValue("p").toInt().also { require(it in 1..65535) },
                q["a"].orEmpty().split(',').filter { ip -> ip.matches(Regex("""\d{1,3}(\.\d{1,3}){3}""")) }.take(8),
                q["r"].orEmpty().lowercase().takeIf { it.matches(Regex("[0-9a-f]{64}")) }.orEmpty())
        }.getOrNull()
    }
}
