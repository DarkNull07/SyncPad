package dev.syncpad.app.send

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import dev.syncpad.app.Hub
import dev.syncpad.app.net.IrohNode
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/** [Codes] for the app: what the page shows, what was chosen, and staying alive while a code is good. */
class SendHub(private val ctx: Context, private val hub: Hub, node: IrohNode?, recall: (String) -> String?) {
    private val main = Handler(Looper.getMainLooper())
    private val work = Executors.newSingleThreadExecutor()
    private val told = AtomicBoolean()

    var codes: Codes? = node?.let { n -> Codes({ hub.phoneName },
        { key -> IrohNode({ key }, { if (it == "irohRelay") recall(it) else null }) },
        { id -> n.connect(id, null, emptyList(), SendCode.ALPN) }, DiskStore(File(ctx.filesDir, "codes"), Downloads.of(ctx)), ::changed, ::done) }
        internal set
    var views by mutableStateOf<List<CodeView>>(emptyList()); internal set
    /** The page is to be opened, with this one on top. */
    var wanted by mutableStateOf(false)
    var preparing by mutableStateOf(false); private set

    val live get() = views.any { it.live && it.state != CodeState.PAUSED }
    val moving get() = views.any { it.moving }
    val moved get() = views.sumOf { it.done }

    /** Several times a second while something moves: the page needs no more than four. */
    internal fun changed() { if (told.compareAndSet(false, true)) main.postDelayed({ told.set(false); show() }, 250) }
    internal fun show() {
        val was = live
        views = codes?.views.orEmpty()
        if (live != was) hub.phones.settle()
    }

    private fun done(v: CodeView) = main.post { show(); hub.notice = if (v.out) "${v.who} has ${v.name}" else "${v.name} is in Downloads, SyncPad" }

    private fun off(): Boolean {
        if (codes == null) hub.notice = "This does not work on this phone"
        return codes == null
    }

    private fun offer(find: () -> Pair<List<Source>, String?>) {
        if (off()) return
        preparing = true
        work.execute {
            val (l, title) = runCatching(find).getOrDefault(emptyList<Source>() to null)
            main.post {
                preparing = false
                if (l.size > Codes.MAX_FILES) hub.notice = "That is more than ${Codes.MAX_FILES} files"
                else if (codes?.offer(l, title ?: l.singleOrNull()?.path ?: "${l.size} files") == null) hub.notice = "None of it can be sent. Save it on this phone first"
                show()
            }
        }
    }

    fun files(uris: List<Uri>) { if (uris.isNotEmpty()) offer { Picked.files(ctx, uris).let { (l, no) -> if (no > 0 && l.isNotEmpty()) main.post { hub.notice = "$no could not be read" }; l to null } } }
    fun folder(tree: Uri?) { if (tree != null) offer { Picked.folder(ctx, tree) } }

    /** The code of a link somebody or some app opened. The page asks before anything goes out, since finding the sender tells them this phone's name. */
    var linked by mutableStateOf("")
    fun link(text: String): Boolean {
        val code = SendCode.read(text)
        if (code.isEmpty()) return false
        linked = code; wanted = true
        return true
    }

    /** Typed or scanned, or yes to a link. Nothing is fetched before the person says so on the page. */
    fun get(text: String): Boolean {
        if (SendCode.read(text).isEmpty()) return false
        wanted = true
        if (!off() && codes?.get(text) == null) hub.notice = "That is this phone's own code"
        show()
        return true
    }
    fun accept(id: String) { codes?.accept(id) }
    fun again(id: String) { codes?.again(id); show() }
    fun stop(id: String) { codes?.stop(id); show() }
    fun stopAll() { codes?.stopAll(); show() }
    fun set(id: String, once: Boolean, how: Int) { codes?.set(id, once, how); show() }
}
