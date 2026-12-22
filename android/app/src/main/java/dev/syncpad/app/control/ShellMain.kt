package dev.syncpad.app.control

import android.annotation.SuppressLint
import android.app.ActivityManager
import android.content.AttributionSource
import android.content.ClipData
import android.content.ClipDescription
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.os.Binder
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.os.Looper
import android.os.Parcel
import android.os.PersistableBundle
import android.os.Process
import android.os.SystemClock
import android.view.InputDevice
import android.view.InputEvent
import android.view.KeyCharacterMap
import android.view.KeyEvent
import android.view.MotionEvent
import java.io.File
import java.lang.reflect.InvocationTargetException
import java.lang.reflect.Method
import kotlin.system.exitProcess

/**
 * The helper. The laptop starts it over the cable (host/syncpad/phonehelper.py) with Android's
 * app_process, so it runs as the shell user and may touch the screen. It is not part of the app's
 * process: it hands the app a binder and then only does what the app asks. Whoever else calls is
 * not answered, and it ends when SyncPad is updated or removed.
 */
object ShellMain {
    /** The laptop reads this to say how it went. */
    private val note = File("/data/local/tmp/syncpad-control.txt")

    internal fun note(s: String) { runCatching { note.writeText(s.replace('\n', ' ') + "\n") } }

    @JvmStatic fun main(args: Array<String>) {
        try {
            check(Process.myUid() == 2000 || Process.myUid() == 0) { "Not started by adb" }
            @Suppress("DEPRECATION") if (Looper.myLooper() == null) Looper.prepareMainLooper()
            ShellHelper().run()
        } catch (t: Throwable) {
            note("error $t")
        }
        exitProcess(0)
    }
}

/** Android's own services, by the names they have from Android 9 to 16. */
@SuppressLint("PrivateApi", "DiscouragedPrivateApi", "BlockedPrivateApi", "SoonBlockedPrivateApi")
private object Sys {
    const val SHELL = "com.android.shell"
    val user: Int by lazy { runCatching { ActivityManager::class.java.getMethod("getCurrentUser").invoke(null) as Int }.getOrDefault(0) }

    fun binder(name: String) = Class.forName("android.os.ServiceManager").getMethod("getService", String::class.java)
        .invoke(null, name) as IBinder? ?: error("No service $name")

    fun stub(iface: String, b: IBinder): Any =
        Class.forName("$iface\$Stub").getMethod("asInterface", IBinder::class.java).invoke(null, b)!!

    val activity: Any by lazy { stub("android.app.IActivityManager", binder("activity")) }
    val packages: Any by lazy { stub("android.content.pm.IPackageManager", binder("package")) }

    /** Runs it and lets the real exception out. */
    fun Method.on(target: Any?, vararg args: Any?): Any? =
        try { isAccessible = true; invoke(target, *args) } catch (e: InvocationTargetException) { throw e.targetException }

    /** The public methods of that name, most parameters first: Android adds to them over the years. */
    fun named(target: Any, name: String) = target.javaClass.methods.filter { it.name == name }.sortedByDescending { it.parameterCount }

    fun packageInfo(): PackageInfo? {
        val m = named(packages, "getPackageInfo").first { it.parameterCount == 3 }
        val flags = PackageManager.GET_SIGNING_CERTIFICATES
        return m.on(packages, ShellWire.PACKAGE, if (m.parameterTypes[1] == Long::class.java) flags.toLong() else flags, user) as PackageInfo?
    }

    fun allowed(permission: String): Boolean = runCatching {
        activity.javaClass.getMethod("checkPermission", String::class.java, Int::class.java, Int::class.java)
            .on(activity, permission, Process.myPid(), Process.myUid()) == PackageManager.PERMISSION_GRANTED
    }.getOrDefault(true)

    fun running(uid: Int): Boolean =
        (activity.javaClass.getMethod("getRunningAppProcesses").on(activity) as List<*>?).orEmpty()
            .any { (it as? ActivityManager.RunningAppProcessInfo)?.uid == uid }
}

private class ShellHelper {
    /** The app this was started from. */
    private class App(val uid: Int, val version: Long, val apk: String, val installed: Long, val signers: Set<String>)

    private val app = read() ?: error("SyncPad is not installed")
    private val hands = ShellHands()
    private val wake = Object()
    private var woken = false
    @Volatile private var linked = false

    private fun read(): App? {
        val p = Sys.packageInfo() ?: return null
        val a = p.applicationInfo ?: return null
        return App(a.uid, p.longVersionCode, a.sourceDir, p.lastUpdateTime,
            p.signingInfo?.apkContentsSigners.orEmpty().map { it.toCharsString() }.toSet())
    }

    /** The app on the phone is still exactly the one whose code runs here. */
    private fun same(): Boolean {
        val n = read() ?: return false
        return n.uid == app.uid && n.version == app.version && n.apk == app.apk && n.installed == app.installed && n.signers == app.signers
    }

    fun run() {
        // Its code must come from the installed app itself, whose signature Android has checked.
        check(app.signers.isNotEmpty() && System.getProperty("java.class.path") == app.apk) { "Not started from SyncPad" }
        Sys.binder("activity").linkToDeath({ exitProcess(0) }, 0)       // Android itself restarts
        val watching = runCatching { watch() }.isSuccess
        val longest = if (watching) 300_000L else 30_000L
        var pause = 500L
        while (same()) {
            if (linked) {
                sleep(600_000)
                pause = 500
                continue
            }
            // Only ever offered to an app that runs: this must not be what starts it.
            val open = runCatching { Sys.running(app.uid) }.getOrDefault(false)
            val e = if (open) runCatching { offer() }.exceptionOrNull() else null
            if (linked) {
                ShellMain.note(hands.denied()?.let { "refused ${app.version} $it" } ?: "ready ${app.version}")
                continue
            }
            ShellMain.note(if (e == null) "waiting ${app.version}" else "error $e")
            pause = if (sleep(pause)) 500 else minOf(pause * 2, longest)
        }
        hands.release()
        ShellMain.note("gone")
    }

    /** True when woken before the time was over. */
    private fun sleep(ms: Long): Boolean = synchronized(wake) {
        if (!woken) wake.wait(ms)
        woken.also { woken = false }
    }

    private fun wake() = synchronized(wake) { woken = true; wake.notifyAll() }

    /**
     * Android tells about processes that come to the front, start or end. The calls differ between
     * versions, but each begins with the process and its user, which is enough: SyncPad did something.
     */
    private fun watch() {
        val name = "android.app.IProcessObserver"
        val ear = object : Binder() {
            override fun onTransact(code: Int, data: Parcel, reply: Parcel?, flags: Int): Boolean {
                if (code !in FIRST_CALL_TRANSACTION..LAST_CALL_TRANSACTION) return super.onTransact(code, data, reply, flags)
                if (getCallingUid() != Process.SYSTEM_UID) return false
                data.enforceInterface(name)
                data.readInt()
                if (data.readInt() == app.uid && !linked) wake()
                return true
            }
        }
        with(Sys) {
            activity.javaClass.getMethod("registerProcessObserver", Class.forName(name)).on(activity, stub(name, ear))
        }
    }

    private val token = Binder()

    /** Hands the binder to the app's ShellDoor. */
    private fun offer() = with(Sys) {
        val get = named(activity, "getContentProviderExternal").first()
        val holder = if (get.parameterCount == 4) get.on(activity, ShellWire.AUTHORITY, user, token, "syncpad")
        else get.on(activity, ShellWire.AUTHORITY, user, token)
        holder ?: error("SyncPad has no door")
        try {
            val door = holder.javaClass.getField("provider").get(holder) ?: error("SyncPad did not answer")
            val b = Bundle().apply {
                putBinder(ShellWire.HELPER, calls)
                putLong(ShellWire.VERSION, app.version)
                putString(ShellWire.REFUSED, hands.denied())
            }
            val answer = (call(door, b) ?: error("SyncPad did not take it")).getBinder(ShellWire.APP) ?: error("SyncPad did not take it")
            linked = true
            try {
                answer.linkToDeath({ linked = false; hands.release(); wake() }, 0)
            } catch (e: Exception) {
                linked = false
                throw e
            }
        } finally {
            // Otherwise the app would be held in memory for as long as this runs.
            runCatching {
                if (Build.VERSION.SDK_INT >= 29) activity.javaClass.getMethod("removeContentProviderExternalAsUser",
                    String::class.java, IBinder::class.java, Int::class.java).on(activity, ShellWire.AUTHORITY, token, user)
                else activity.javaClass.getMethod("removeContentProviderExternal", String::class.java, IBinder::class.java)
                    .on(activity, ShellWire.AUTHORITY, token)
            }
        }
    }

    private fun call(door: Any, b: Bundle): Bundle? = with(Sys) {
        val s = String::class.java
        val t = Class.forName("android.content.IContentProvider")
        val me = if (Process.myUid() == 2000) SHELL else null
        when {
            Build.VERSION.SDK_INT >= 31 -> t.getMethod("call", AttributionSource::class.java, s, s, s, Bundle::class.java)
                .on(door, AttributionSource.Builder(Process.myUid()).setPackageName(me).build(), ShellWire.AUTHORITY, ShellWire.OFFER, null, b)
            Build.VERSION.SDK_INT == 30 -> t.getMethod("call", s, s, s, s, s, Bundle::class.java)
                .on(door, me, null, ShellWire.AUTHORITY, ShellWire.OFFER, null, b)
            Build.VERSION.SDK_INT == 29 -> t.getMethod("call", s, s, s, s, Bundle::class.java)
                .on(door, me, ShellWire.AUTHORITY, ShellWire.OFFER, null, b)
            else -> t.getMethod("call", s, s, s, Bundle::class.java).on(door, me, ShellWire.OFFER, null, b)
        } as Bundle?
    }

    /** What the app holds. Android says who calls; only SyncPad itself gets anywhere. */
    private val calls = object : Binder() {
        override fun onTransact(code: Int, data: Parcel, reply: Parcel?, flags: Int): Boolean {
            if (code != ShellWire.CALL) return super.onTransact(code, data, reply, flags)
            if (getCallingUid() != app.uid) return false
            data.enforceInterface(ShellWire.INTERFACE)
            val m = data.createByteArray()?.let(ShellWire::decode)
            // From here on it is this helper that acts, not the app that called.
            val caller = clearCallingIdentity()
            if (m is ShellMsg.Free) {                       // has nothing to do with touching, so it has an answer of its own
                val why = try { hands.free(m.on) } catch (t: Throwable) { t.toString() } finally { restoreCallingIdentity(caller) }
                reply?.writeInt(if (why == null) ShellWire.OK else ShellWire.FAILED)
                reply?.writeString(why)
                return true
            }
            val r = try { if (m != null && hands.act(m)) ShellWire.OK else ShellWire.FAILED }
            catch (_: Throwable) { ShellWire.FAILED }
            finally { restoreCallingIdentity(caller) }
            val no = hands.lastDenied
            reply?.writeInt(if (no != null) ShellWire.DENIED else r)
            reply?.writeString(no)
            return true
        }
    }
}

/** Does it: touches, keys and text, the way Android's own `input` command does. */
@SuppressLint("PrivateApi", "DiscouragedPrivateApi", "BlockedPrivateApi", "SoonBlockedPrivateApi")
private class ShellHands {
    private val finger = ShellFinger()
    private var sure = Build.VERSION.SDK_INT >= 33      // newer ones always say so when touches are not allowed
    private var refusal: String? = null

    /** Why Android does not let us, as of the last call. */
    @Volatile var lastDenied: String? = null; private set

    /** Phone makers take the permission away from adb until a switch in Developer options is on. */
    fun denied(): String? = (refusal ?: if (Sys.allowed("android.permission.INJECT_EVENTS")) null
        else "USB debugging may not touch the screen").also { lastDenied = it }

    private val injector: Pair<Any, Method> by lazy {
        listOf("android.hardware.input.InputManagerGlobal", "android.hardware.input.InputManager").firstNotNullOfOrNull { n ->
            runCatching {
                val c = Class.forName(n)
                c.getMethod("getInstance").invoke(null)!! to c.getMethod("injectInputEvent", InputEvent::class.java, Int::class.java)
            }.getOrNull()
        } ?: Sys.stub("android.hardware.input.IInputManager", Sys.binder("input")).let {
            it to it.javaClass.getMethod("injectInputEvent", InputEvent::class.java, Int::class.java)
        }
    }

    @Synchronized fun act(m: ShellMsg): Boolean {
        val now = SystemClock.uptimeMillis()
        if (m == ShellMsg.Ping) refusal = null          // the setting may have been changed since: look afresh
        // Asked when something begins, not for every move.
        if (!(m is ShellMsg.Touch && m.action != PhoneControl.DOWN) && m != ShellMsg.Release && denied() != null) return false
        return when (m) {
            is ShellMsg.Touch -> finger.next(m, now, ::size).map(::touch).all { it }
            is ShellMsg.Scroll -> !finger.held && scroll(m, now)
            is ShellMsg.Nav -> nav(m.action)
            is ShellMsg.Text -> text(m.s)
            is ShellMsg.Key -> ShellWire.keyCode(m.name).let { it != 0 && press(it, ShellWire.meta(m.mods)) }
            ShellMsg.Release -> { release(); true }
            ShellMsg.Ping -> true
            is ShellMsg.Free -> false
        }
    }

    @Synchronized fun release() { runCatching { finger.lift(SystemClock.uptimeMillis()).forEach(::touch) } }

    /** Of the main screen, the way it is turned now. */
    private fun size(): Pair<Int, Int> {
        val c = Class.forName("android.hardware.display.DisplayManagerGlobal")
        val info = c.getMethod("getDisplayInfo", Int::class.java).invoke(c.getMethod("getInstance").invoke(null), 0) ?: error("No screen")
        fun of(n: String) = info.javaClass.getField(n).getInt(info)
        return of("logicalWidth") to of("logicalHeight")
    }

    private fun inject(e: InputEvent): Boolean {
        // 0: do not wait. 1: wait for the verdict, until one event was let through.
        val mode = if (sure) 0 else 1
        val (target, method) = injector
        return try {
            (method.invoke(target, e, mode) as Boolean).also { if (it) sure = true }
        } catch (x: InvocationTargetException) {
            val why = x.targetException
            if (why is SecurityException) {
                refusal = (why.message ?: "not allowed").lineSequence().first().take(200)
                lastDenied = refusal
                ShellMain.note("refused 0 $refusal")
            }
            false
        }
    }

    private fun motion(downAt: Long, at: Long, action: Int, source: Int, tool: Int, c: MotionEvent.PointerCoords): Boolean {
        val p = MotionEvent.PointerProperties().apply { id = 0; toolType = tool }
        val e = MotionEvent.obtain(downAt, at, action, 1, arrayOf(p), arrayOf(c), 0, 0, 1f, 1f, 0, 0, source, 0)
        return try { inject(e) } finally { e.recycle() }
    }

    private fun touch(t: ShellFinger.Event): Boolean {
        val action = when (t.action) {
            PhoneControl.DOWN -> MotionEvent.ACTION_DOWN
            PhoneControl.MOVE -> MotionEvent.ACTION_MOVE
            PhoneControl.UP -> MotionEvent.ACTION_UP
            else -> MotionEvent.ACTION_CANCEL
        }
        val c = MotionEvent.PointerCoords().apply {
            x = t.x; y = t.y; size = 1f
            pressure = if (t.action == PhoneControl.DOWN || t.action == PhoneControl.MOVE) 1f else 0f
        }
        return motion(t.downAt, t.at, action, InputDevice.SOURCE_TOUCHSCREEN, MotionEvent.TOOL_TYPE_FINGER, c)
    }

    private fun scroll(m: ShellMsg.Scroll, now: Long): Boolean {
        val (w, h) = size()
        val c = MotionEvent.PointerCoords().apply {
            x = ShellWire.pixel(m.x, w); y = ShellWire.pixel(m.y, h)
            setAxisValue(MotionEvent.AXIS_VSCROLL, m.dy / 120f)
            setAxisValue(MotionEvent.AXIS_HSCROLL, m.dx / 120f)
        }
        return motion(now, now, MotionEvent.ACTION_SCROLL, InputDevice.SOURCE_MOUSE, MotionEvent.TOOL_TYPE_MOUSE, c)
    }

    private fun press(code: Int, meta: Int = 0): Boolean {
        val t = SystemClock.uptimeMillis()
        fun key(action: Int) = inject(KeyEvent(t, SystemClock.uptimeMillis(), action, code, 0, meta,
            KeyCharacterMap.VIRTUAL_KEYBOARD, 0, 0, InputDevice.SOURCE_KEYBOARD))
        val down = key(KeyEvent.ACTION_DOWN)
        return key(KeyEvent.ACTION_UP) && down
    }

    private fun nav(a: String) = when (a) {
        "back" -> press(KeyEvent.KEYCODE_BACK)
        "home" -> press(KeyEvent.KEYCODE_HOME)
        "recents" -> press(KeyEvent.KEYCODE_APP_SWITCH)
        "volup" -> press(KeyEvent.KEYCODE_VOLUME_UP)
        "voldown" -> press(KeyEvent.KEYCODE_VOLUME_DOWN)
        "notifications" -> panel("expandNotificationsPanel", "expand-notifications")
        "quick" -> panel("expandSettingsPanel", "expand-settings")
        else -> false
    }

    /** Whether Android asks before the screen is shown. Null when it was changed, else why not. */
    fun free(on: Boolean): String? {
        val p = ProcessBuilder("/system/bin/cmd", "appops", "set", ShellWire.PACKAGE, "PROJECT_MEDIA", if (on) "allow" else "default")
            .redirectErrorStream(true).start()
        p.outputStream.close()
        if (!p.waitFor(5, java.util.concurrent.TimeUnit.SECONDS)) { p.destroy(); return "Android did not answer" }
        val lines = p.inputStream.bufferedReader().use { it.readLines() }.map { it.trim() }.filter { it.isNotEmpty() }
        val said = (lines.firstOrNull { "Exception:" in it } ?: lines.firstOrNull()).orEmpty().take(200)
        return if (p.exitValue() == 0 && said.isEmpty()) null else said.ifEmpty { "error ${p.exitValue()}" }
    }

    private fun panel(method: String, command: String): Boolean = runCatching {
        val bar = Sys.stub("com.android.internal.statusbar.IStatusBarService", Sys.binder("statusbar"))
        val m = Sys.named(bar, method).first()
        with(Sys) { m.on(bar, *arrayOfNulls<Any?>(m.parameterCount)) }
    }.isSuccess || runCatching {
        ProcessBuilder("cmd", "statusbar", command).redirectErrorStream(true).redirectOutput(File("/dev/null")).start()
    }.isSuccess

    private val keys by lazy { KeyCharacterMap.load(KeyCharacterMap.VIRTUAL_KEYBOARD) }

    private fun text(raw: String): Boolean {
        val s = raw.replace("\r\n", "\n").replace('\r', '\n')
        if (s.isEmpty()) return true
        if (!ShellWire.typeable(s)) return paste(s)
        // All of it or nothing: a text that is half typed cannot be pasted any more.
        val events = s.map { c ->
            when (c) {
                '\n' -> null
                '\t' -> null
                else -> keys.getEvents(charArrayOf(c)) ?: return paste(s)
            }
        }
        var ok = true
        for ((c, list) in s.toList().zip(events)) {
            if (list == null) ok = press(if (c == '\n') KeyEvent.KEYCODE_ENTER else KeyEvent.KEYCODE_TAB) && ok
            else for (e in list) ok = inject(KeyEvent.changeTimeRepeat(e, SystemClock.uptimeMillis(), 0)) && ok
        }
        return ok
    }

    /** What the key map cannot type (other scripts, emoji) goes through the phone's clipboard. */
    private fun paste(s: String): Boolean {
        val clip = ClipData.newPlainText("SyncPad", s)
        // Keeps Android 13+ from showing the text in a bubble.
        clip.description.extras = PersistableBundle().apply {
            putBoolean(if (Build.VERSION.SDK_INT >= 33) ClipDescription.EXTRA_IS_SENSITIVE else "android.content.extra.IS_SENSITIVE", true)
        }
        val board = Sys.stub("android.content.IClipboard", Sys.binder("clipboard"))
        val m = Sys.named(board, "setPrimaryClip").first()
        // (clip, package, [attribution tag,] [user, [device]]), depending on the version.
        var strings = 0
        var ints = 0
        val args = m.parameterTypes.map { t ->
            when (t) {
                ClipData::class.java -> clip
                String::class.java -> if (strings++ == 0) Sys.SHELL else null
                Int::class.java -> if (ints++ == 0) Sys.user else 0
                Boolean::class.java -> false
                else -> null
            }
        }
        with(Sys) { m.on(board, *args.toTypedArray()) }
        return press(KeyEvent.KEYCODE_PASTE)
    }
}
