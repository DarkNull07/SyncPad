package dev.syncpad.app.control

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Binder
import android.os.Bundle
import android.os.IBinder
import android.os.Parcel
import android.os.RemoteException
import android.provider.Settings
import androidx.core.content.edit
import kotlin.concurrent.thread

/** The helper that offered itself, if it is alive. One for the whole app. */
internal object ShellLink {
    class Helper(val binder: IBinder, val version: Long, @Volatile var denied: String?)

    /** Only so that the helper notices when this app is gone. */
    val app = Binder()

    @Volatile var now: Helper? = null; private set
    @Volatile var changed: () -> Unit = {}

    fun offered(binder: IBinder, version: Long, denied: String?) {
        val h = Helper(binder, version, denied)
        try { binder.linkToDeath({ lost(h) }, 0) } catch (_: RemoteException) { return }
        now = h
        changed()
    }

    fun lost(h: Helper) {
        synchronized(this) { if (now !== h) return; now = null }
        changed()
    }

    fun denied(h: Helper, why: String?) {
        if (h.denied == why) return
        h.denied = why
        changed()
    }
}

/**
 * Where the helper hands in its binder. It is started by the laptop over the cable as Android's
 * shell user, so nobody else is listened to, and there is nothing else to get here.
 */
class ShellDoor : ContentProvider() {
    override fun onCreate() = true

    override fun call(method: String, arg: String?, extras: Bundle?): Bundle? {
        val uid = Binder.getCallingUid()
        if (uid != 2000 && uid != 0) throw SecurityException("Not for apps")
        val helper = extras?.getBinder(ShellWire.HELPER)
        if (method != ShellWire.OFFER || helper == null) return null
        ShellLink.offered(helper, extras.getLong(ShellWire.VERSION), extras.getString(ShellWire.REFUSED))
        return Bundle().apply { putBinder(ShellWire.APP, ShellLink.app) }
    }

    override fun query(uri: Uri, p: Array<String>?, s: String?, a: Array<String>?, o: String?) = null
    override fun getType(uri: Uri): String? = null
    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, s: String?, a: Array<String>?) = 0
    override fun update(uri: Uri, values: ContentValues?, s: String?, a: Array<String>?) = 0
}

/** Touches and types through the helper that the laptop started over the cable. Make one, and keep it. */
class ShellControl(ctx: Context) : PhoneControl {
    override val kind = "shell"

    private val prefs = ctx.applicationContext.getSharedPreferences("shellcontrol", Context.MODE_PRIVATE)
    private val version = ctx.packageManager.getPackageInfo(ctx.packageName, 0).longVersionCode
    private val boot = Settings.Global.getInt(ctx.contentResolver, Settings.Global.BOOT_COUNT, 0)
    private val queue = ShellQueue()
    @Volatile private var askedAt = System.nanoTime() - ASK

    /** Called on any thread when [ready] or [reason] may have changed. */
    @Volatile var onChange: () -> Unit = {}

    init {
        ShellLink.changed = ::changed
        changed()
        thread(isDaemon = true, name = "shell-control") { while (true) send(queue.take()) }
    }

    override val ready: Boolean get() {
        val h = ShellLink.now ?: return false
        if (h.version != version) return false
        if (h.denied == null) return true
        // The person may have changed the setting since: ask again now and then.
        val t = System.nanoTime()
        if (t - askedAt >= ASK) { askedAt = t; queue.put(ShellMsg.Ping) }
        return false
    }

    /** Why it is not [ready]; empty when it is. */
    val reason: String get() {
        val h = ShellLink.now
            ?: return ShellReason.absent(prefs.getLong("version", -1), prefs.getInt("boot", -1), version, boot)
        if (h.version != version) return ShellReason.OLD
        return h.denied?.let(ShellReason::denied) ?: ""
    }

    /** The helper that was told, and what: not again at once, but later, as the person may have changed a setting since. */
    private var told: Pair<ShellLink.Helper, Boolean>? = null
    @Volatile private var toldAt = 0L
    /** The helper was told and has not answered yet. */
    @Volatile var freeing = false; private set
    /** Why it did not work the last time, as Android put it; empty when it did or nothing was said. */
    @Volatile var freeWhy = ""; private set

    /** Has the helper set whether Android asks before the screen is shown. False without a helper. [onChange] follows once it tried. */
    fun free(on: Boolean): Boolean {
        val h = ShellLink.now?.takeIf { it.version == version } ?: return false
        val t = System.nanoTime()
        if (told != h to on || !freeing && t - toldAt > ASK) {
            freeing = true
            if (queue.put(ShellMsg.Free(on))) { told = h to on; toldAt = t } else freeing = false
        }
        return true
    }

    private fun changed() {
        val h = ShellLink.now
        if (h == null) { queue.clear(); freeing = false }
        else if (h.version == version) prefs.edit { putLong("version", version); putInt("boot", boot) }
        onChange()
    }

    private fun put(m: ShellMsg) = ready && queue.put(m)

    override fun touch(action: Int, x: Float, y: Float, ms: Long) { put(ShellMsg.Touch(action, x, y, ms)) }

    override fun scroll(x: Float, y: Float, dx: Int, dy: Int) { put(ShellMsg.Scroll(x, y, dx, dy)) }

    override fun nav(action: String) = action in ShellWire.NAV && put(ShellMsg.Nav(action))

    override fun text(s: String) = s.length <= ShellWire.MAX_TEXT && (s.isEmpty() || put(ShellMsg.Text(s)))

    override fun key(name: String, mods: Set<String>) =
        ShellWire.keyCode(name) != 0 && put(ShellMsg.Key(name, mods))

    override fun release() { if (ShellLink.now != null) queue.put(ShellMsg.Release) else queue.clear() }

    private fun send(m: ShellMsg) {
        val h = ShellLink.now ?: return
        var said = "the helper did not answer"
        if (h.version != version) return
        val d = Parcel.obtain()
        val r = Parcel.obtain()
        try {
            d.writeInterfaceToken(ShellWire.INTERFACE)
            d.writeByteArray(ShellWire.encode(m))
            if (!h.binder.transact(ShellWire.CALL, d, r, 0)) return
            val how = r.readInt()
            val why = r.readString().orEmpty()
            if (m is ShellMsg.Free) said = why              // says nothing about touching
            else if (how == ShellWire.OK) ShellLink.denied(h, null)
            else if (how == ShellWire.DENIED) ShellLink.denied(h, why)
        } catch (_: RemoteException) {
            ShellLink.lost(h)
        } catch (_: RuntimeException) {               // one thing that did not work must not end the thread
        } finally {
            d.recycle(); r.recycle()
            if (m is ShellMsg.Free) { freeWhy = said; toldAt = System.nanoTime(); freeing = false; onChange() }
        }
    }

    private companion object { const val ASK = 3_000_000_000L }
}
