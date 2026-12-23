package dev.syncpad.app.mirror

import android.content.Context
import android.graphics.Point
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaCodecInfo.CodecProfileLevel
import android.media.MediaFormat
import android.media.projection.MediaProjection
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.PowerManager
import android.os.Process
import android.view.Display
import android.view.Surface
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * This phone's screen as H.264. One virtual display for the whole session: when the phone is turned, or
 * the network asks for a smaller picture, it is resized and only the encoder is made anew, so Android
 * does not have to ask the person again. Everything happens on one thread of its own.
 */
class ScreenSource(private val ctx: Context, private val projection: MediaProjection, private val onBroken: () -> Unit) : Source {
    private val thread = HandlerThread("syncpad-encoder", Process.THREAD_PRIORITY_DISPLAY).apply { start() }
    private val handler = Handler(thread.looper)
    private val displays = ctx.getSystemService(Context.DISPLAY_SERVICE) as DisplayManager
    private val power = ctx.getSystemService(Context.POWER_SERVICE) as PowerManager

    private var glass: Glass? = null
    private var display: VirtualDisplay? = null
    private var codec: MediaCodec? = null
    private var codecInput: Surface? = null
    private var config = ByteArray(0)
    private var wish = Wish()
    private val side = Side()
    private var asked = 0                    // the longest side the encoder was made for
    private var rates: android.util.Range<Int>? = null

    private var out: Source.Out? = null
    private var flow = Flow(NEAR, 60)
    private val heat = Heat()
    private var number = 0
    private var paused = false
    private var closed = false
    private var seen = false                 // Android gave a picture
    private var dirty = false                // something to send that has not been sent
    private var fresh = false                // the laptop has nothing to build on: the next picture must stand alone
    private var waiting = false              // for that picture to come out of the encoder
    private var missed = 0
    private var inside = 0                   // pictures in the encoder
    private var drawn = 0                    // pictures this encoder was given
    private var changedAt = 0.0
    private var drawnAt = 0.0
    private var settled = 0                  // pictures sent since the last change
    private var hold = 0.0                   // just resized: the picture may still have the old shape
    private val broke = ArrayDeque<Double>()

    @Volatile override var fit = Fit(16, 16, 16, 16); private set
    /** One app's size, when the person picked an app instead of the whole screen. */
    private var app: Point? = null
    /** Only one app is shared, so places in the picture are not places on the screen. */
    @Volatile var partial = false; private set

    private fun now() = System.nanoTime() / 1e9
    private fun on(f: () -> Unit) { handler.post { if (!closed) runCatching(f).onFailure { failed() } } }

    private val turned = object : DisplayManager.DisplayListener {
        override fun onDisplayAdded(id: Int) {}
        override fun onDisplayRemoved(id: Int) {}
        override fun onDisplayChanged(id: Int) { if (id == Display.DEFAULT_DISPLAY && !closed && codec != null) runCatching { reshape() }.onFailure { failed() } }
    }

    // ---- setting up
    override fun open(wish: Wish): Boolean {
        val done = CountDownLatch(1)
        var ok = false
        handler.post {
            if (!closed) runCatching {
                this.wish = wish
                val g = Glass()
                glass = g
                g.screen.setOnFrameAvailableListener({ arrived() }, handler)
                make(limit())
                val f = fit
                g.screen.setDefaultBufferSize(f.w, f.h)
                display = projection.createVirtualDisplay("SyncPad", f.w, f.h, ctx.resources.displayMetrics.densityDpi,
                    DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, g.input, null, handler)
                displays.registerDisplayListener(turned, handler)
                handler.postDelayed(tick, 1000)
                ok = display != null
            }
            done.countDown()
        }
        return done.await(8, TimeUnit.SECONDS) && ok
    }

    @Suppress("DEPRECATION")
    private fun screen(): Point = app ?: Point().also { displays.getDisplay(Display.DEFAULT_DISPLAY).getRealSize(it) }

    /** Android says how large the shared thing is: the screen, or one app if that was picked. */
    fun content(w: Int, h: Int) = on {
        if (w <= 0 || h <= 0) return@on
        val was = app
        app = null
        val s = screen()
        partial = setOf(w, h) != setOf(s.x, s.y)
        if (partial) app = Point(w, h)
        if (app != was && codec != null) reshape()
    }

    private var shape = Point()

    /** The longest side now, by what was asked, the network and the heat. */
    private fun limit(): Int = heat.side(side.pick(flow.rate, wish.width))

    private fun reshape() {
        val s = screen()
        if (s == shape && limit() == asked) return
        make(limit())
        val f = fit
        glass!!.screen.setDefaultBufferSize(f.w, f.h)
        display?.resize(f.w, f.h, ctx.resources.displayMetrics.densityDpi)
        hold = now() + .08
        flow.restart()
        out?.geometry(f.w, f.h)
        restart()
    }

    private fun restart() { fresh = true; dirty = true; settled = 0; changedAt = now(); pump() }

    /** A new encoder for the screen as it is now. Simpler and then smaller if the phone's encoder refuses. */
    private fun make(side: Int) {
        unmake()
        val s = screen()
        shape = Point(s)
        asked = side
        var why: Exception? = null
        for (most in listOf(side, 1600, 1280, 960, 640).filter { it <= side }.distinct()) for (plain in 0..2) {
            val c = try { MediaCodec.createEncoderByType(MIME) } catch (e: Exception) { why = e; continue }
            try {
                val can = c.codecInfo.getCapabilitiesForType(MIME)
                val v = can.videoCapabilities
                val f = Fit.of(s.x, s.y, most, maxOf(8, v?.widthAlignment ?: 16, v?.heightAlignment ?: 16))
                if (v != null && !v.isSizeSupported(f.w, f.h)) { c.release(); break }
                rates = v?.bitrateRange
                c.setCallback(Pictures(), handler)
                c.configure(format(can, f, plain), null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
                val input = c.createInputSurface()
                codecInput = input
                c.start()
                codec = c
                glass!!.aim(input)
                config = ByteArray(0)
                inside = 0; drawn = 0; missed = 0; waiting = false
                fit = f
                return
            } catch (e: Exception) {
                why = e
                codec = null
                runCatching { glass?.aim(null) }
                c.release()
                codecInput?.release(); codecInput = null
            }
        }
        throw why ?: IllegalStateException("no encoder for this screen")
    }

    private fun format(can: MediaCodecInfo.CodecCapabilities, f: Fit, plain: Int) = MediaFormat.createVideoFormat(MIME, f.w, f.h).apply {
        setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface)
        setInteger(MediaFormat.KEY_BIT_RATE, bits(flow.rate.toInt()))
        setInteger(MediaFormat.KEY_FRAME_RATE, wish.fps)
        setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 3600)           // key pictures only when asked for
        if (plain == 2) return@apply
        setInteger(MediaFormat.KEY_PRIORITY, 0)
        setInteger(MediaFormat.KEY_LATENCY, 1)
        if (Build.VERSION.SDK_INT >= 29) setInteger(MediaFormat.KEY_MAX_B_FRAMES, 0)
        if (can.encoderCapabilities?.isBitrateModeSupported(MediaCodecInfo.EncoderCapabilities.BITRATE_MODE_CBR) == true)
            setInteger(MediaFormat.KEY_BITRATE_MODE, MediaCodecInfo.EncoderCapabilities.BITRATE_MODE_CBR)
        setInteger(MediaFormat.KEY_COLOR_STANDARD, MediaFormat.COLOR_STANDARD_BT709)
        setInteger(MediaFormat.KEY_COLOR_RANGE, MediaFormat.COLOR_RANGE_LIMITED)
        setInteger(MediaFormat.KEY_COLOR_TRANSFER, MediaFormat.COLOR_TRANSFER_SDR_VIDEO)
        if (plain == 1) return@apply
        setInteger(MediaFormat.KEY_OPERATING_RATE, maxOf(60, wish.fps))
        // Constrained high has no B pictures, so nothing is held back. Plain baseline is what encoders do unasked.
        can.profileLevels.filter { it.profile == CodecProfileLevel.AVCProfileConstrainedHigh }.maxByOrNull { it.level }?.let {
            setInteger(MediaFormat.KEY_PROFILE, it.profile)
            setInteger(MediaFormat.KEY_LEVEL, it.level)
        }
    }

    private fun bits(rate: Int) = rates?.clamp(rate) ?: rate

    private fun unmake() {
        val c = codec
        codec = null
        runCatching { glass?.aim(null) }
        if (c != null) { runCatching { c.stop() }; runCatching { c.release() } }
        codecInput?.release(); codecInput = null
    }

    private fun tell(key: String, v: Int) { runCatching { codec?.setParameters(Bundle().apply { putInt(key, v) }) } }

    // ---- what the laptop and the network want
    override fun begin(out: Source.Out, wish: Wish) = on {
        this.out = out
        this.wish = wish
        flow = Flow(if (wish.far) FAR else NEAR, wish.fps, if (wish.far) FAR_TOP else NEAR_TOP)
        number = 0
        paused = false
        val before = fit
        reshape()
        if (fit === before) { tell(MediaCodec.PARAMETER_KEY_VIDEO_BITRATE, bits(flow.rate.toInt())); out.geometry(fit.w, fit.h) }
        flow.restart()
        restart()
    }

    override fun hush() { handler.post { out = null; paused = false } }
    override fun acked(number: Int) = on { flow.acked(number); pump() }
    override fun key() = on { flow.forget(); restart() }
    /** After a pause the laptop asks for a key picture itself, so this alone sends nothing. */
    override fun pause(still: Boolean) = on { if (paused != still) { paused = still; flow.forget(); dirty = true } }

    override fun close() {
        handler.post {
            closed = true
            out = null
            handler.removeCallbacksAndMessages(null)
            runCatching { displays.unregisterDisplayListener(turned) }
            runCatching { display?.release() }
            unmake()
            runCatching { glass?.close() }
            thread.quitSafely()
        }
    }

    // ---- pictures
    private fun arrived() {
        if (closed) return
        runCatching { glass!!.take() }.onFailure { return failed() }
        seen = true; dirty = true; settled = 0; changedAt = now()
        pump()
    }

    private val again = Runnable { pump() }
    private fun later(s: Double) { handler.postDelayed(again, (s * 1000).toLong().coerceIn(1, 1000)) }

    private val tick = object : Runnable {
        override fun run() {
            if (closed) return
            handler.postDelayed(this, 1000)
            val status = if (Build.VERSION.SDK_INT >= 29) runCatching { power.currentThermalStatus }.getOrDefault(0) else 0
            heat.feel(status)
            if (waiting && now() - drawnAt > .4) dirty = true            // the encoder swallowed it
            pump()
        }
    }

    /** Sends what is due and comes back when the next thing is. */
    private fun pump() {
        handler.removeCallbacks(again)
        if (closed || paused || out == null || codec == null) return
        try {
            flow.judge()?.let { tell(MediaCodec.PARAMETER_KEY_VIDEO_BITRATE, bits(it)) }
            if (limit() != asked) return reshape()
            if (!seen) return
            val now = now()
            if (now < hold) return later(hold - now)
            if (inside >= MOST_INSIDE && now - drawnAt < .25) return later(.01)
            if (dirty || fresh) {
                val wait = drawnAt + .9 / heat.fps(wish.fps) - now
                if (wait > 0) later(wait) else if (!flow.clear()) later(.01) else draw(now)
            } else if (settled < SETTLE_MOST) {
                // Nothing moves any more: a few more pictures of the same make it sharp.
                val wait = maxOf(changedAt + SETTLE_AFTER, drawnAt + SETTLE_EVERY) - now
                if (wait > 0) later(wait) else if (!flow.clear()) later(.02) else { settled++; draw(now); later(SETTLE_EVERY) }
            }
        } catch (_: Exception) { failed() }
    }

    private fun draw(now: Double) {
        if (inside >= MOST_INSIDE) inside = 0          // it gave nothing for a while; those pictures are not coming
        if (fresh) {
            if (drawn > 0) tell(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0)      // an encoder's first picture stands alone anyway
            fresh = false; waiting = true; missed = 0
        }
        val f = fit
        glass!!.draw(f.w, f.h)
        inside++; drawn++
        dirty = false
        drawnAt = now
    }

    private inner class Pictures : MediaCodec.Callback() {
        override fun onInputBufferAvailable(c: MediaCodec, i: Int) {}

        override fun onOutputFormatChanged(c: MediaCodec, f: MediaFormat) {
            if (c !== codec) return
            fun part(k: String) = f.getByteBuffer(k)?.duplicate()?.let { b -> ByteArray(b.remaining()).also { b.get(it) } } ?: ByteArray(0)
            val got = part("csd-0") + part("csd-1")
            if (got.isNotEmpty()) config = got
        }

        override fun onOutputBufferAvailable(c: MediaCodec, i: Int, info: MediaCodec.BufferInfo) {
            if (c !== codec) return
            try {
                val d = ByteArray(info.size)
                if (info.size > 0) c.getOutputBuffer(i)?.let { it.position(info.offset); it.get(d) }
                c.releaseOutputBuffer(i, false)
                if (d.isEmpty()) return
                if (info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG != 0) { config = d; return }
                inside = maxOf(0, inside - 1)
                coded(d, info.flags and MediaCodec.BUFFER_FLAG_KEY_FRAME != 0)
            } catch (_: Exception) { failed() }
        }

        override fun onError(c: MediaCodec, e: MediaCodec.CodecException) { if (c === codec) failed() }
    }

    private fun coded(d: ByteArray, key: Boolean) {
        val o = out ?: return
        if (waiting && !key) {                  // made before the key picture was asked for; the laptop cannot use it
            if (++missed > 6) { asked = 0; return reshape() }          // it does not take the hint: a new encoder will
            dirty = true
            return pump()
        }
        waiting = false
        val f = fit
        val m = MirrorWire.picture(++number, key, f.w, f.h, if (key) MirrorWire.whole(config, d) else d)
        flow.sent(number, m.size)
        o.send(m)
        pump()
    }

    /** An encoder hiccup: start over, unless that keeps happening. */
    private fun failed() {
        if (closed) return
        val t = now()
        while (broke.isNotEmpty() && broke.first() < t - 10) broke.removeFirst()
        broke.addLast(t)
        if (broke.size > 3) { unmake(); onBroken(); return }
        asked = 0
        runCatching { reshape() }.onFailure { unmake(); onBroken() }
    }

    private companion object {
        const val MIME = "video/avc"
        const val NEAR = 10_000_000
        const val NEAR_TOP = 20_000_000
        const val FAR = 2_500_000
        const val FAR_TOP = 8_000_000
        const val MOST_INSIDE = 3
        const val SETTLE_AFTER = .12
        const val SETTLE_EVERY = 1 / 15.0
        const val SETTLE_MOST = 20
    }
}
