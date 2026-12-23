package dev.syncpad.app.peer

import android.content.Context
import android.net.Uri
import androidx.compose.runtime.mutableStateListOf
import dev.syncpad.app.Hub
import dev.syncpad.app.p2p.P2p

/**
 * Files and copied text to and from phones paired directly. The receiver fetches; a dropout goes on where it was.
 * Rows and questions are those of [P2p], so the page shows both kinds in one list.
 */
class PeerShare(private val ctx: Context, private val hub: Hub, private val net: PeerNet, private val book: PeerBook) {
    val rows = mutableStateListOf<P2p.Row>()
    val questions: List<P2p.Question> get() = emptyList()
    val question: P2p.Question? get() = questions.firstOrNull()
    val busy: Boolean get() = false

    fun send(to: Peer, uris: List<Uri>) {}
    fun sendText(to: Peer, s: String, secret: Boolean = false) {}
    fun sendClip(to: Peer) {}
    fun answer(q: P2p.Question, ok: Boolean, always: Boolean = false) {}
    fun putOff(q: P2p.Question) {}
    fun askAgain(batch: String) {}
    fun cancel(r: P2p.Row) {}
    fun resend(list: List<P2p.Row>) {}
    fun clear() {}
    /** SyncPad came to the front. */
    fun resumed() {}
    /** The phone was forgotten: what is on its way to or from it ends. */
    fun forgot(peer: String) {}
}
