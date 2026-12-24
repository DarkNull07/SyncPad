package dev.syncpad.app.send

import java.security.MessageDigest
import java.security.SecureRandom
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** The code of "Send with a code", as on the laptop (sendcode.py). It gives both sides the same key, and nobody gets from the key's id to the code. */
object SendCode {
    const val ALPN = "syncpad-send/1"
    const val LEN = 10
    const val SITE = "https://syncpad-dark.vercel.app"
    private const val ABC = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    private val LINK = Regex("""(?:/get/?#|syncpad://get/)([A-Za-z0-9-]{10,14})(?:$|[^A-Za-z0-9-])""")

    fun new(): String = SecureRandom().let { r -> String(CharArray(LEN) { ABC[r.nextInt(ABC.length)] }) }
    fun pretty(c: String) = c.take(LEN / 2) + "-" + c.drop(LEN / 2)
    /** After the #, so that the website is never told the code. */
    fun link(c: String) = "$SITE/get#${pretty(c)}"
    fun clean(s: String) = s.uppercase().filter { it in ABC }

    /** The code in what somebody typed, pasted or scanned, or "". */
    fun read(text: String): String {
        val t = text.take(300).trim()
        val m = LINK.find(t)
        val c = clean(m?.groupValues?.get(1) ?: t)
        return if (c.length == LEN && (m != null || t.length <= 16)) c else ""
    }

    fun key(code: String): ByteArray = scrypt(code.toByteArray(), ALPN.toByteArray(), 1 shl 15, 8, 32)
    fun hex(b: ByteArray) = b.joinToString("") { "%02x".format(it) }
    fun sha(b: ByteArray): ByteArray = MessageDigest.getInstance("SHA-256").digest(b)

    // ---- scrypt (RFC 7914) with p = 1; Android has none
    private fun pbkdf2(pass: ByteArray, salt: ByteArray, len: Int): ByteArray {
        val mac = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(pass, "HmacSHA256")) }
        val out = ByteArray(len)
        var at = 0
        var i = 1
        while (at < len) {
            mac.update(salt)
            val t = mac.doFinal(byteArrayOf((i ushr 24).toByte(), (i ushr 16).toByte(), (i ushr 8).toByte(), i.toByte()))
            t.copyInto(out, at, 0, minOf(t.size, len - at))
            at += t.size; i++
        }
        return out
    }

    internal fun scrypt(pass: ByteArray, salt: ByteArray, n: Int, r: Int, len: Int): ByteArray {
        val words = 32 * r
        val b = pbkdf2(pass, salt, words * 4)
        val x = IntArray(words) { i -> (b[i * 4].toInt() and 255) or (b[i * 4 + 1].toInt() and 255 shl 8) or (b[i * 4 + 2].toInt() and 255 shl 16) or (b[i * 4 + 3].toInt() shl 24) }
        val v = IntArray(words * n)
        val y = IntArray(words)
        val t = IntArray(16)
        for (i in 0 until n) { x.copyInto(v, i * words); mix(x, y, t, r) }
        repeat(n) {
            val j = (x[words - 16] and (n - 1)) * words
            for (k in 0 until words) x[k] = x[k] xor v[j + k]
            mix(x, y, t, r)
        }
        for (i in 0 until words) for (k in 0..3) b[i * 4 + k] = (x[i] ushr 8 * k).toByte()
        return pbkdf2(pass, b, len)
    }

    private fun mix(b: IntArray, y: IntArray, x: IntArray, r: Int) {
        b.copyInto(x, 0, (2 * r - 1) * 16, 2 * r * 16)
        for (i in 0 until 2 * r) {
            for (k in 0..15) x[k] = x[k] xor b[i * 16 + k]
            salsa(x)
            x.copyInto(y, (if (i and 1 == 0) i / 2 else r + i / 2) * 16)
        }
        y.copyInto(b)
    }

    private fun salsa(b: IntArray) {
        var x0 = b[0]; var x1 = b[1]; var x2 = b[2]; var x3 = b[3]; var x4 = b[4]; var x5 = b[5]; var x6 = b[6]; var x7 = b[7]
        var x8 = b[8]; var x9 = b[9]; var x10 = b[10]; var x11 = b[11]; var x12 = b[12]; var x13 = b[13]; var x14 = b[14]; var x15 = b[15]
        repeat(4) {
            x4 = x4 xor (x0 + x12).rotateLeft(7); x8 = x8 xor (x4 + x0).rotateLeft(9); x12 = x12 xor (x8 + x4).rotateLeft(13); x0 = x0 xor (x12 + x8).rotateLeft(18)
            x9 = x9 xor (x5 + x1).rotateLeft(7); x13 = x13 xor (x9 + x5).rotateLeft(9); x1 = x1 xor (x13 + x9).rotateLeft(13); x5 = x5 xor (x1 + x13).rotateLeft(18)
            x14 = x14 xor (x10 + x6).rotateLeft(7); x2 = x2 xor (x14 + x10).rotateLeft(9); x6 = x6 xor (x2 + x14).rotateLeft(13); x10 = x10 xor (x6 + x2).rotateLeft(18)
            x3 = x3 xor (x15 + x11).rotateLeft(7); x7 = x7 xor (x3 + x15).rotateLeft(9); x11 = x11 xor (x7 + x3).rotateLeft(13); x15 = x15 xor (x11 + x7).rotateLeft(18)
            x1 = x1 xor (x0 + x3).rotateLeft(7); x2 = x2 xor (x1 + x0).rotateLeft(9); x3 = x3 xor (x2 + x1).rotateLeft(13); x0 = x0 xor (x3 + x2).rotateLeft(18)
            x6 = x6 xor (x5 + x4).rotateLeft(7); x7 = x7 xor (x6 + x5).rotateLeft(9); x4 = x4 xor (x7 + x6).rotateLeft(13); x5 = x5 xor (x4 + x7).rotateLeft(18)
            x11 = x11 xor (x10 + x9).rotateLeft(7); x8 = x8 xor (x11 + x10).rotateLeft(9); x9 = x9 xor (x8 + x11).rotateLeft(13); x10 = x10 xor (x9 + x8).rotateLeft(18)
            x12 = x12 xor (x15 + x14).rotateLeft(7); x13 = x13 xor (x12 + x15).rotateLeft(9); x14 = x14 xor (x13 + x12).rotateLeft(13); x15 = x15 xor (x14 + x13).rotateLeft(18)
        }
        b[0] += x0; b[1] += x1; b[2] += x2; b[3] += x3; b[4] += x4; b[5] += x5; b[6] += x6; b[7] += x7
        b[8] += x8; b[9] += x9; b[10] += x10; b[11] += x11; b[12] += x12; b[13] += x13; b[14] += x14; b[15] += x15
    }
}
