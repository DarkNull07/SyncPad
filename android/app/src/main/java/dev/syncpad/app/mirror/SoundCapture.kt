package dev.syncpad.app.mirror

import android.annotation.SuppressLint
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioPlaybackCaptureConfiguration
import android.media.AudioRecord
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.media.projection.MediaProjection
import android.os.Process
import androidx.annotation.RequiresApi
import java.nio.ByteOrder
import kotlin.concurrent.thread

/**
 * What apps play, as Opus in packets of 20 ms, or AAC where a phone has no Opus encoder. Never the microphone: an
 * AudioRecord with a playback capture config reads a copy of what players of these usages hand to Android's mixer
 * (source REMOTE_SUBMIX), and there is no other AudioRecord in SyncPad.
 *
 * What Android wants for that (AOSP, AudioPolicyInterfaceImpl.cpp, AudioPolicyService.cpp, ServiceUtilities.cpp):
 * the RECORD_AUDIO permission and this projection. In the background: 10 is content with any foreground service, and
 * 12 and later count it as RECORD_AUDIO_OUTPUT, which has no while-in-use rule. Only 11 treats it like the microphone
 * and wants that service type as well, see MirrorService.
 */
@RequiresApi(29)
class SoundCapture(private val projection: MediaProjection) : Capture {
    private var run: Run? = null

    @Synchronized override fun start(far: Boolean, emit: (Int, Long, Int, ByteArray) -> Unit, broke: () -> Unit) {
        run?.end()
        run = Run(far, emit, broke).also { thread(name = "syncpad-sound", isDaemon = true) { it.go() } }
    }

    @Synchronized override fun stop() { run?.end(); run = null }

    private inner class Run(private val far: Boolean, private val emit: (Int, Long, Int, ByteArray) -> Unit, private val broke: () -> Unit) {
        @Volatile private var over = false
        private var codec: MediaCodec? = null
        private var kind = SoundWire.OPUS
        private var first = false
        private val info = MediaCodec.BufferInfo()

        fun end() { over = true }

        fun go() {
            var record: AudioRecord? = null
            try {
                runCatching { Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO) }
                encoder()
                val frames = if (kind == SoundWire.OPUS) 960 else 1024
                record = open(frames) ?: return
                listen(record, frames)
            } catch (_: Throwable) {           // whatever it is: uncaught it would end the app, and the picture with it
                if (!over) broke()
            } finally {
                runCatching { record?.stop() }
                runCatching { record?.release() }
                runCatching { codec?.stop() }
                runCatching { codec?.release() }
            }
        }

        private fun encoder() {
            var why: Exception? = null
            for ((k, mime) in listOf(SoundWire.OPUS to MediaFormat.MIMETYPE_AUDIO_OPUS, SoundWire.AAC to MediaFormat.MIMETYPE_AUDIO_AAC)) {
                var c: MediaCodec? = null
                try {
                    c = MediaCodec.createEncoderByType(mime)
                    c.configure(MediaFormat.createAudioFormat(mime, SoundWire.RATE, 2).apply {
                        setInteger(MediaFormat.KEY_BIT_RATE, if (far) 96_000 else 128_000)
                        setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, 8192)
                        if (k == SoundWire.AAC) setInteger(MediaFormat.KEY_AAC_PROFILE, MediaCodecInfo.CodecProfileLevel.AACObjectLC)
                    }, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
                    c.start()
                    codec = c; kind = k
                    return
                } catch (e: Exception) { why = e; runCatching { c?.release() } }
            }
            throw why!!
        }

        /** Right after the service changed its type Android may still say no, so this asks a few times. Null: no longer wanted. */
        @SuppressLint("MissingPermission")
        private fun open(frames: Int): AudioRecord? {
            val what = AudioPlaybackCaptureConfiguration.Builder(projection).addMatchingUsage(AudioAttributes.USAGE_MEDIA)
                .addMatchingUsage(AudioAttributes.USAGE_GAME).addMatchingUsage(AudioAttributes.USAGE_UNKNOWN).build()
            val format = AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT).setSampleRate(SoundWire.RATE)
                .setChannelMask(AudioFormat.CHANNEL_IN_STEREO).build()
            val least = AudioRecord.getMinBufferSize(SoundWire.RATE, AudioFormat.CHANNEL_IN_STEREO, AudioFormat.ENCODING_PCM_16BIT)
            repeat(6) {
                if (over) return null
                var r: AudioRecord? = null
                try {
                    r = AudioRecord.Builder().setAudioFormat(format).setBufferSizeInBytes(maxOf(least, frames * 4 * 6)).setAudioPlaybackCaptureConfig(what).build()
                    r.startRecording()
                    if (r.recordingState == AudioRecord.RECORDSTATE_RECORDING) return r
                } catch (_: Exception) {}
                runCatching { r?.release() }
                Thread.sleep(300)
            }
            error("Android does not hand out the sound")
        }

        private fun listen(r: AudioRecord, frames: Int) {
            val pcm = ShortArray(frames * 2)
            val gate = SilenceGate()
            var at = 0L
            var had = 0
            var empty = 0
            while (!over) {
                val n = r.read(pcm, had, pcm.size - had, AudioRecord.READ_NON_BLOCKING)
                if (n < 0) error("read $n")
                if (n == 0) {                  // not blocking, so that stopping never waits for a phone that plays nothing
                    if (++empty > 1600) error("silent for ten seconds, not even zeros")
                    Thread.sleep(6)
                    continue
                }
                empty = 0
                had += n
                if (had < pcm.size) continue
                had = 0
                val now = gate.hear(SilenceGate.peak(pcm))
                if (now != SilenceGate.Now.SHUT) {
                    if (now == SilenceGate.Now.FIRST) first = true
                    feed(pcm, at * 1_000_000 / SoundWire.RATE)
                    drain(5_000)
                }
                if (now == SilenceGate.Now.LAST) {
                    drain(30_000)
                    emit(SoundWire.END, at * 1000 / SoundWire.RATE, kind, ByteArray(0))
                }
                at += frames
            }
        }

        private fun feed(pcm: ShortArray, us: Long) {
            val c = codec!!
            val i = c.dequeueInputBuffer(10_000)
            if (i < 0) return                  // it is behind: this packet is lost, not late
            c.getInputBuffer(i)!!.apply { clear() }.order(ByteOrder.nativeOrder()).asShortBuffer().put(pcm)
            c.queueInputBuffer(i, 0, pcm.size * 2, us, 0)
        }

        private fun drain(wait: Long) {
            val c = codec!!
            var us = wait
            while (true) {
                val i = c.dequeueOutputBuffer(info, us)
                if (i == MediaCodec.INFO_TRY_AGAIN_LATER) return
                if (i < 0) continue
                val d = ByteArray(info.size)
                if (d.isNotEmpty()) c.getOutputBuffer(i)!!.apply { position(info.offset) }.get(d)
                c.releaseOutputBuffer(i, false)
                if (d.isEmpty() || info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG != 0) continue
                us = 0
                emit(if (first) SoundWire.START else 0, info.presentationTimeUs / 1000, kind, if (kind == SoundWire.AAC) SoundWire.adts(d) else d)
                first = false
            }
        }
    }
}
