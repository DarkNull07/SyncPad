package dev.syncpad.app.ui

import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.os.Build
import android.view.Surface
import java.nio.ByteBuffer
import kotlin.concurrent.thread

/** The pieces of an H.264 byte stream needed to set a decoder up. */
object H264 {
    /** The unit of [type] with its start code, or null. 7 and 8 describe the stream, 5 is a key picture. */
    fun unit(d: ByteArray, from: Int, type: Int): ByteArray? {
        var i = start(d, from)
        while (i >= 0) {
            val next = start(d, i + 3)
            if (i + 3 < d.size && d[i + 3].toInt() and 31 == type) {
                var end = if (next < 0) d.size else next
                while (end > i + 4 && d[end - 1].toInt() == 0) end--
                return byteArrayOf(0) + d.copyOfRange(i, end)
            }
            i = next
        }
        return null
    }

    private fun start(d: ByteArray, from: Int): Int {
        for (i in from until d.size - 2) if (d[i + 2].toInt() == 1 && d[i].toInt() == 0 && d[i + 1].toInt() == 0) return i
        return -1
    }
}

/** Decodes onto [surface] on the phone's video chip, showing each picture the moment it is ready. */
class Player(val surface: Surface, private val shown: () -> Unit) {
    /** Closed for good: its surface is gone, or it stopped working. */
    @Volatile var closed = false; private set
    private var codec: MediaCodec? = null
    private var out: Thread? = null
    @Volatile private var running = false
    private var w = 0
    private var h = 0
    private var mostW = 0
    private var mostH = 0
    /** Pictures put in since one last came out. A few are normal, many mean this decoder does not work here. */
    @Volatile var owed = 0; private set

    /** Blocks while the decoder is busy, which is what tells the laptop to slow down. */
    @Synchronized
    fun feed(d: ByteArray, at: Int, width: Int, height: Int, key: Boolean) {
        if (closed) return
        // Decoders that allow it take a new size in their stride, so the picture never blinks.
        if (key && (codec == null || (width != w || height != h) && (width > mostW || height > mostH))) open(d, at, width, height)
        else if (key) { w = width; h = height }
        val c = codec ?: return                            // nothing can be shown before a key picture
        val end = System.nanoTime() + 2_000_000_000L
        var i = c.dequeueInputBuffer(10_000)
        while (i < 0) {
            check(System.nanoTime() < end) { "the decoder is stuck" }
            i = c.dequeueInputBuffer(10_000)
        }
        val b = c.getInputBuffer(i)!!
        check(b.capacity() >= d.size - at) { "picture too large" }
        b.clear()
        b.put(d, at, d.size - at)
        owed++
        c.queueInputBuffer(i, 0, d.size - at, System.nanoTime() / 1000, if (key) MediaCodec.BUFFER_FLAG_KEY_FRAME else 0)
    }

    private fun open(d: ByteArray, at: Int, width: Int, height: Int) {
        stop()
        val sps = H264.unit(d, at, 7) ?: return
        val pps = H264.unit(d, at, 8) ?: return
        // With everything that asks for speed first; a decoder that dislikes one of them gets the plain form.
        val c = try { make(width, height, sps, pps, true) } catch (_: Exception) { make(width, height, sps, pps, false) }
        codec = c; w = width; h = height; owed = 0; running = true
        out = thread(name = "syncpad-video") {
            runCatching { android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_URGENT_DISPLAY) }
            val info = MediaCodec.BufferInfo()
            try {
                while (running) {
                    var i = c.dequeueOutputBuffer(info, 50_000)
                    if (i < 0) continue
                    // After a hiccup several can be waiting: only the newest is worth showing.
                    while (true) {
                        val next = c.dequeueOutputBuffer(info, 0)
                        if (next >= 0) { c.releaseOutputBuffer(i, false); i = next }
                        else if (next == MediaCodec.INFO_TRY_AGAIN_LATER) break
                    }
                    c.releaseOutputBuffer(i, true)
                    owed = 0
                    shown()
                }
            } catch (_: IllegalStateException) { owed = 1000 }      // closed, or it broke: the next feed finds out
        }
    }

    private fun make(width: Int, height: Int, sps: ByteArray, pps: ByteArray, fast: Boolean): MediaCodec {
        val c = MediaCodec.createDecoderByType(MIME)
        try {
            val f = MediaFormat.createVideoFormat(MIME, width, height)
            f.setByteBuffer("csd-0", ByteBuffer.wrap(sps))
            f.setByteBuffer("csd-1", ByteBuffer.wrap(pps))
            mostW = width; mostH = height
            val can = c.codecInfo.getCapabilitiesForType(MIME)
            if (fast && can.isFeatureSupported(MediaCodecInfo.CodecCapabilities.FEATURE_AdaptivePlayback)) {
                val tw = maxOf(width, 1920); val th = maxOf(height, 1200)
                if (can.videoCapabilities?.isSizeSupported(tw, th) == true) {
                    mostW = tw; mostH = th
                    f.setInteger(MediaFormat.KEY_MAX_WIDTH, tw)
                    f.setInteger(MediaFormat.KEY_MAX_HEIGHT, th)
                }
            }
            f.setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, maxOf(mostW * mostH, 1 shl 20))
            f.setInteger(MediaFormat.KEY_COLOR_STANDARD, MediaFormat.COLOR_STANDARD_BT709)
            f.setInteger(MediaFormat.KEY_COLOR_RANGE, MediaFormat.COLOR_RANGE_LIMITED)
            f.setInteger(MediaFormat.KEY_COLOR_TRANSFER, MediaFormat.COLOR_TRANSFER_SDR_VIDEO)
            if (fast) {
                f.setInteger(MediaFormat.KEY_PRIORITY, 0)
                f.setInteger(MediaFormat.KEY_OPERATING_RATE, 120)
                if (Build.VERSION.SDK_INT >= 30 && can.isFeatureSupported(MediaCodecInfo.CodecCapabilities.FEATURE_LowLatency))
                    f.setInteger(MediaFormat.KEY_LOW_LATENCY, 1)
                // Chip makers' own names for the same thing, from before Android had one. Unknown ones are ignored.
                listOf("vendor.qti-ext-dec-low-latency.enable", "vendor.low-latency.enable", "vendor.rtc-ext-dec-low-latency.enable", "vdec-lowlatency")
                    .forEach { f.setInteger(it, 1) }
            }
            c.configure(f, surface, null, 0)
            c.start()
            return c
        } catch (e: Exception) { c.release(); throw e }
    }

    @Synchronized
    fun close() {
        closed = true
        stop()
    }

    private fun stop() {
        running = false
        out?.join(500)
        out = null
        codec?.let { runCatching { it.stop() }; runCatching { it.release() } }
        codec = null
    }

    private companion object { const val MIME = "video/avc" }
}
