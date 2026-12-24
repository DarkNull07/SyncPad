package dev.syncpad.app

import dev.syncpad.app.peer.Line
import dev.syncpad.app.peer.Peer
import dev.syncpad.app.peer.PeerCode
import dev.syncpad.app.peer.PeerNet
import dev.syncpad.app.peer.Radio
import dev.syncpad.app.peer.Way
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.util.concurrent.CopyOnWriteArrayList

/** Another phone, made up: does what the test says. */
class FakeNet : PeerNet {
    val did = CopyOnWriteArrayList<String>()
    @Volatile var ready = true
    @Volatile var ask: ((String, (Boolean) -> Unit) -> Unit)? = null
    @Volatile var done: ((Peer?, String) -> Unit)? = null
    @Volatile var codes = 0

    override val me = "a".repeat(64)
    override fun open(peer: String, timeoutMs: Long): Line? = null
    override fun way(peer: String) = Way.NONE
    override fun greet() { did += "greet" }
    override fun drop(peer: String) { did += "drop ${peer.take(1)}" }
    override var onLine: (String, Line) -> Unit = { _, l -> l.close() }
    override var onWay: (String, Way) -> Unit = { _, _ -> }
    override fun invite(ask: (String, (Boolean) -> Unit) -> Unit, done: (Peer?, String) -> Unit): PeerCode? {
        if (!ready) return null
        this.ask = ask; this.done = done
        codes++
        return PeerCode(me, "s3cret_${codes}_" + "x".repeat(24), "Käthe's phone", "https://relay.example.org./", listOf("192.168.1.23:41230", "[2001:db8::7]:41231"), System.currentTimeMillis() + 120_000)
    }
    override fun join(code: PeerCode, done: (Peer?, String) -> Unit) { did += "join ${code.name}"; this.done = done }
    override fun cancelPairing() { did += "cancel" }
}

class FakeRadio : Radio {
    override var stage by mutableStateOf(Radio.Stage.OFF)
    override var why by mutableStateOf("")
    override var possible = true
    var need = emptyList<String>()
    override fun missing() = need
    override fun start(name: String) { stage = Radio.Stage.SEARCHING }
    override fun stop() { stage = Radio.Stage.OFF }
    override var onLink: (String, String?) -> Unit = { _, _ -> }
}
