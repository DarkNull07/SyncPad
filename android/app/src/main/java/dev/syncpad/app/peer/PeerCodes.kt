package dev.syncpad.app.peer

import dev.syncpad.app.net.Addrs
import dev.syncpad.app.p2p.P2pWire
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream
import java.util.Base64
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * The text in the QR code of a phone: syncpad://phone/ and base64url of
 * version(1) id(32) secret(16) until(u32, seconds) relay(u8 length, text) name(u8 length, UTF-8) count(1) and count times ip(4) port(2).
 * About 140 characters, so the squares stay big enough to scan at once.
 */
object PeerCodes {
    const val START = "syncpad://phone/"
    private const val VERSION = 1
    private const val RELAYS = ".relay.n0.iroh.link."       // how the usual relays end; left out as "*"

    /** What was scanned. */
    sealed interface Read {
        data class Phone(val code: PeerCode) : Read
        /** The code a laptop shows. */
        data object Laptop : Read
        /** Made by a newer SyncPad than this one. */
        data object Newer : Read
        data object Unknown : Read
    }

    fun text(c: PeerCode): String {
        val b = ByteArrayOutputStream()
        DataOutputStream(b).run {
            writeByte(VERSION)
            write(unhex(c.id, 32))
            write(unhex(c.secret, 16))
            writeInt((c.until / 1000).toInt())
            val r = c.relay.removePrefix("https://").removeSuffix("/").toByteArray().takeIf { it.size <= 80 }?.let { String(it) }.orEmpty()
            short(if (r.endsWith(RELAYS)) r.removeSuffix(RELAYS) + "*" else r)
            var n = P2pWire.line(c.name, 40)
            while (n.toByteArray().size > 48) n = n.substring(0, n.offsetByCodePoints(n.length, -1))
            short(n)
            val a = c.addrs.mapNotNull { Addrs.split(it) }.filter { it.first.address.size == 4 }.take(3)
            writeByte(a.size)
            a.forEach { (ip, port) -> write(ip.address); writeShort(port) }
        }
        return START + Base64.getUrlEncoder().withoutPadding().encodeToString(b.toByteArray())
    }

    private fun DataOutputStream.short(s: String) = s.toByteArray().let { writeByte(it.size); write(it) }

    fun read(text: String): Read {
        val s = text.trim()
        if (s.startsWith("syncpad://pair", ignoreCase = true)) return Read.Laptop
        if (!s.startsWith(START, ignoreCase = true) || s.length > 700) return Read.Unknown
        return runCatching {
            DataInputStream(Base64.getUrlDecoder().decode(s.substring(START.length)).inputStream()).run {
                val v = readUnsignedByte()
                if (v != VERSION) return if (v > VERSION) Read.Newer else Read.Unknown
                val id = hex(ByteArray(32).also(::readFully))
                val secret = hex(ByteArray(16).also(::readFully))
                val until = (readInt().toLong() and 0xffffffffL) * 1000
                fun short() = String(ByteArray(readUnsignedByte()).also(::readFully))
                val r = short()
                val name = P2pWire.line(short(), 40).ifEmpty { "Phone" }
                val addrs = List(readUnsignedByte().also { require(it <= 8) }) { hexIp(ByteArray(4).also(::readFully)) + ":" + readUnsignedShort() }
                val relay = if (r.isEmpty()) "" else "https://" + (if (r.endsWith("*")) r.dropLast(1) + RELAYS else r) + "/"
                Read.Phone(PeerCode(id, secret, name, relay, Addrs.clean(addrs), until))
            }
        }.getOrDefault(Read.Unknown)
    }

    private fun hexIp(b: ByteArray) = b.joinToString(".") { (it.toInt() and 0xff).toString() }

    /** Shows that whoever dials has seen the code, without saying what is in it. Bound to both phones, so it is worth nothing to a third. */
    fun proof(secret: String, shows: String, scans: String): String = Mac.getInstance("HmacSHA256").run {
        init(SecretKeySpec(unhex(secret, 16), "HmacSHA256"))
        hex(doFinal("syncpad-pair-phone/1 $shows $scans".toByteArray()))
    }

    fun hex(b: ByteArray) = b.joinToString("") { "%02x".format(it) }
    private fun unhex(s: String, n: Int): ByteArray {
        require(s.length == n * 2)
        return ByteArray(n) { s.substring(it * 2, it * 2 + 2).toInt(16).toByte() }
    }
}
