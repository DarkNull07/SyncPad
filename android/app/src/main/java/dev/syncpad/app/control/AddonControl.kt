package dev.syncpad.app.control

import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.ServiceConnection
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.os.Binder
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.Parcel
import android.os.SystemClock
import android.provider.Settings
import dev.syncpad.app.SelfUpdate
import dev.syncpad.app.net.Updates
import java.io.File
import java.io.IOException
import kotlin.concurrent.thread
import dev.syncpad.app.control.wire.AddonWire as Wire

/**
 * Touches and types through the add-on app "SyncPad Control", which holds the accessibility service so
 * that SyncPad itself never has to. Connects by itself while the add-on is installed; see [refresh].
 * Every call to the add-on is one-way, so nothing here waits for it.
 */
class AddonControl(context: Context) : PhoneControl {
    private val ctx = context.applicationContext
    private val main = Handler(Looper.getMainLooper())

    override val kind = "addon"

    /** Told on the main thread whenever [ready], [reason] or [progress] may have changed. */
    @Volatile var onChange: (() -> Unit)? = null

    /** The add-on is on this phone. */
    @Volatile var installed = false; private set
    @Volatile private var sameKey = false
    @Volatile private var far: IBinder? = null
    @Volatile private var on = false
    @Volatile private var version = 0           // of the wire, once the add-on has answered

    /** Not there, or too old for this SyncPad. */
    val needsInstall: Boolean get() = !installed || version in 1 until Wire.VERSION

    /** Turned on in Accessibility settings. */
    val enabled: Boolean get() = on || (installed && listed(Settings.Secure.getString(ctx.contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES)))

    override val ready: Boolean get() = on && far != null

    /** Why it is not ready, in words for a person; null when it is. */
    val reason: String? get() = when {
        ready -> null
        !installed -> "Install SyncPad Control first"
        !sameKey -> "This SyncPad Control is from another place. Uninstall it, then install it from here"
        version in 1 until Wire.VERSION -> "Update SyncPad Control"
        !enabled -> "Turn on SyncPad Control in Accessibility settings"
        !stopped -> "Waiting for SyncPad Control"
        else -> "This phone stopped SyncPad Control. In Accessibility settings, switch it off and on again. ${keep(Build.MANUFACTURER)}"
    }

    /** Switched on, but Android does not run it: the settings say "Not working". Only the person can start it again. */
    val stopped: Boolean get() = enabled && !ready && waiting > 0 && SystemClock.elapsedRealtime() - waiting > 5000
    @Volatile private var waiting = 0L          // since when it is switched on without answering

    // ---- the connection
    private var bound = false
    private var retry = 1000L

    private val answers = object : Binder() {
        override fun onTransact(code: Int, data: Parcel, reply: Parcel?, flags: Int): Boolean {
            if (code != Wire.STATE) return super.onTransact(code, data, reply, flags)
            data.enforceInterface(Wire.NAME)
            val v = data.readInt()
            val yes = data.readInt() == 1
            main.post { if (far != null) { version = v; on = yes && v >= Wire.VERSION; changed() } }
            return true
        }
    }

    private val link = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName, b: IBinder) {
            far = b
            retry = 1000
            send(Wire.HELLO) { writeInt(Wire.VERSION); writeStrongBinder(answers) }
            changed()
        }
        /** It stopped, for example while it is updated. Android connects again by itself. */
        override fun onServiceDisconnected(name: ComponentName) = lost()
        override fun onBindingDied(name: ComponentName) { unbind(); again() }
        override fun onNullBinding(name: ComponentName) = unbind()
    }

    private val packages = object : BroadcastReceiver() {
        override fun onReceive(c: Context, i: Intent) { if (i.data?.schemeSpecificPart == Wire.ADDON) refresh() }
    }

    init {
        val f = IntentFilter().apply {
            addAction(Intent.ACTION_PACKAGE_ADDED); addAction(Intent.ACTION_PACKAGE_REMOVED); addAction(Intent.ACTION_PACKAGE_REPLACED)
            addDataScheme("package")
        }
        if (Build.VERSION.SDK_INT >= 33) ctx.registerReceiver(packages, f, Context.RECEIVER_NOT_EXPORTED) else ctx.registerReceiver(packages, f)
        refresh()
    }

    /** Looks whether the add-on is there and connects. Cheap; call it when SyncPad comes to the front. */
    fun refresh() { main.post { look() } }

    private fun look() {
        val pm = ctx.packageManager
        installed = runCatching { pm.getPackageInfo(Wire.ADDON, 0) }.isSuccess
        // Typed text goes there, so another app that took the name gets nothing.
        sameKey = installed && pm.checkSignatures(ctx.packageName, Wire.ADDON) == PackageManager.SIGNATURE_MATCH
        if (!sameKey) unbind()
        else if (!bound) {
            val ok = runCatching { ctx.bindService(Intent().setClassName(Wire.ADDON, Wire.SERVICE), link, Context.BIND_AUTO_CREATE) }.getOrDefault(false)
            bound = true                        // even a refused bind has to be undone
            if (!ok) { unbind(); again() }
        }
        changed()
    }

    private val lookAgain = Runnable { look() }
    private fun again() {
        main.removeCallbacks(lookAgain)
        main.postDelayed(lookAgain, retry)
        retry = (retry * 2).coerceAtMost(60_000)
    }

    private fun unbind() {
        if (bound) runCatching { ctx.unbindService(link) }
        bound = false
        lost()
    }

    private fun lost() { far = null; on = false; version = 0; changed() }

    private fun changed() {
        if (ready || !sameKey || !enabled) waiting = 0 else if (waiting == 0L) waiting = SystemClock.elapsedRealtime()
        onChange?.invoke()
    }

    private inline fun send(code: Int, fill: Parcel.() -> Unit): Boolean {
        val b = far ?: return false
        val p = Parcel.obtain()
        return try {
            p.writeInterfaceToken(Wire.NAME)
            p.fill()
            b.transact(code, p, null, IBinder.FLAG_ONEWAY)
        } catch (_: Exception) { false }        // it is going away; onServiceDisconnected follows
        finally { p.recycle() }
    }

    // ---- PhoneControl
    override fun touch(action: Int, x: Float, y: Float, ms: Long) { send(Wire.TOUCH) { writeInt(action); writeFloat(x); writeFloat(y); writeLong(ms) } }
    override fun scroll(x: Float, y: Float, dx: Int, dy: Int) { send(Wire.SCROLL) { writeFloat(x); writeFloat(y); writeInt(dx); writeInt(dy) } }
    override fun nav(action: String) = ready && action in NAV && send(Wire.NAV) { writeString(action) }
    override fun text(s: String) = ready && pieces(s).all { t -> send(Wire.TEXT) { writeString(t) } }
    override fun key(name: String, mods: Set<String>) = ready && send(Wire.KEY) { writeString(name); writeInt(Wire.mods(mods)) }
    override fun release() { send(Wire.RELEASE) {} }

    // ---- setting it up
    /** The add-on's own page: what it does, whether it is on, and help when Android restricts it. */
    fun openSetup(from: Context): Boolean = start(from, Intent().setClassName(Wire.ADDON, Wire.SETUP))

    /** Android's list of accessibility services. */
    fun openSettings(from: Context): Boolean = start(from, Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))

    private fun start(from: Context, i: Intent) = runCatching { from.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }.isSuccess

    /** 0..1 while it downloads, above 1 while Android installs it, null otherwise. */
    @Volatile var progress: Float? = null; private set

    /** Android's "install unknown apps" switch for SyncPad. Without it, open that page first. */
    val mayInstall: Boolean get() = ctx.packageManager.canRequestPackageInstalls()

    /**
     * Downloads the add-on from SyncPad's latest release, checks it against the release's checksums and
     * SyncPad's own key, and gives it to Android's installer, which asks the person. [end] is called on
     * the main thread with null when it is installed, or with the reason why not.
     */
    fun install(end: (String?) -> Unit) {
        if (progress != null) return
        if (!mayInstall) { end("Allow SyncPad to install apps, then try again"); return }
        set(0f)
        val finish = { why: String? -> main.post { SelfUpdate.onAddon = null; set(null); refresh(); end(why) }; Unit }
        thread(name = "addon-install") {
            val file = File(ctx.cacheDir, FILE)
            try {
                val r = Updates.release("addon") ?: throw IOException("GitHub did not answer. Try again in a moment")
                val app = r.apk ?: throw IOException("The release has no app")
                val sums = r.sums ?: throw IOException("The release has no checksums")
                SelfUpdate.download(file, app.substringBeforeLast('/') + "/" + FILE, sums, FILE) { p -> main.post { if (progress != null) set(p) } }
                if (!SelfUpdate.ours(ctx, file, Wire.ADDON)) throw IOException("The download is not signed by SyncPad, so it was not installed")
                main.post { if (progress != null) set(1.01f) }
                SelfUpdate.onAddon = { status, message -> file.delete(); finish(whyNot(status, message)) }
                SelfUpdate.install(ctx, file, Wire.ADDON)
            } catch (e: Exception) {
                file.delete()
                finish(e.message ?: "SyncPad Control did not download")
            }
        }
    }

    /** The person left Android's question open and came back: lets them start again. */
    fun forgetInstall() { if ((progress ?: 0f) > 1f) { SelfUpdate.onAddon = null; set(null) } }

    private fun set(p: Float?) { progress = p; changed() }

    companion object {
        const val FILE = "SyncPad-Control.apk"
        const val CABLE = "You can still control this phone by setting it up over the cable"
        private val NAV = setOf("back", "home", "recents", "notifications", "quick", "volup", "voldown")

        /** So that it does not happen again. Phones of these makers end apps that have no leave to run in the background. */
        fun keep(maker: String) = when (maker.lowercase()) {
            "xiaomi", "redmi", "poco" -> "Then open App info of SyncPad Control, turn on Background autostart and set Battery saver to No restrictions"
            "oppo", "oneplus" -> "Then open App info of SyncPad Control, choose Battery usage and allow background activity and auto launch"
            "vivo", "iqoo", "huawei", "honor", "samsung" -> "Then open the battery settings of SyncPad Control and let it run in the background"
            else -> "Then open App info of SyncPad Control, and allow auto launch and background activity if this phone has them there or under Battery"
        }

        /** Whether Android's list of turned on accessibility services has the add-on's. */
        fun listed(setting: String?) = setting.orEmpty().split(':').any { it.startsWith(Wire.ADDON + "/") }

        /** Text in pieces the Binder can carry, never through the middle of an emoji. */
        fun pieces(s: String): List<String> {
            val out = ArrayList<String>()
            var i = 0
            while (i < s.length) {
                var e = minOf(i + Wire.TEXT_MAX, s.length)
                if (e < s.length && s[e - 1].isHighSurrogate()) e--
                out.add(s.substring(i, e))
                i = e
            }
            return out
        }

        /** Android's answer to the install, in words. Null: it is installed. */
        fun whyNot(status: Int, message: String): String? = when {
            status == PackageInstaller.STATUS_SUCCESS -> null
            status == PackageInstaller.STATUS_FAILURE_BLOCKED || "VERIFICATION" in message -> "Your phone or Play Protect did not allow SyncPad Control. $CABLE"
            status == PackageInstaller.STATUS_FAILURE_ABORTED -> "SyncPad Control was not installed. If Play Protect stopped it: $CABLE"
            status == PackageInstaller.STATUS_FAILURE_CONFLICT || status == PackageInstaller.STATUS_FAILURE_INCOMPATIBLE -> "Another SyncPad Control is in the way. Uninstall it and try again"
            status == PackageInstaller.STATUS_FAILURE_STORAGE -> "There is not enough space for SyncPad Control"
            else -> "SyncPad Control was not installed" + (if (message.isBlank()) "" else ": $message") + ". $CABLE"
        }
    }
}
