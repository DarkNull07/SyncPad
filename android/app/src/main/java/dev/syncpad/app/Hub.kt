package dev.syncpad.app

import dev.syncpad.app.control.AddonControl
import dev.syncpad.app.control.Controls
import dev.syncpad.app.control.ShellControl
import android.app.Application
import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.Uri
import android.net.wifi.WifiManager
import android.os.Build
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.os.Process
import android.provider.MediaStore
import android.provider.OpenableColumns
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import dev.syncpad.app.input.Keys
import dev.syncpad.app.input.PadConfig
import dev.syncpad.app.input.Sink
import dev.syncpad.app.net.Channel
import dev.syncpad.app.net.Entry
import dev.syncpad.app.net.FsClient
import dev.syncpad.app.net.HidLink
import dev.syncpad.app.net.HidPhase
import dev.syncpad.app.net.HidStatus
import dev.syncpad.app.net.IrohNode
import dev.syncpad.app.net.IrohTunnel
import dev.syncpad.app.net.Laptop
import dev.syncpad.app.net.Link
import dev.syncpad.app.net.Mode
import dev.syncpad.app.net.Phase
import dev.syncpad.app.net.SpeedTest
import dev.syncpad.app.net.Status
import dev.syncpad.app.net.Updates
import dev.syncpad.app.net.Wire
import dev.syncpad.app.peer.IrohPeers
import dev.syncpad.app.peer.NoNet
import dev.syncpad.app.peer.PeerBook
import dev.syncpad.app.peer.PeerCodes
import dev.syncpad.app.peer.PhoneAir
import dev.syncpad.app.peer.Phones
import dev.syncpad.app.peer.WifiDirect
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.InputStream
import java.io.OutputStream
import java.net.Inet4Address
import java.net.InetAddress
import java.util.concurrent.Executors

class App : Application() {
    lateinit var hub: Hub
    override fun onCreate() {
        super.onCreate()
        hub = Hub(this)
    }

    override fun onTrimMemory(level: Int) {
        super.onTrimMemory(level)
        if (level >= TRIM_MEMORY_UI_HIDDEN) dev.syncpad.app.ui.forgetPictures()      // read again when somebody looks
    }
}

class Transfer(val name: String, val size: Long, val up: Boolean, val offer: String = "") {
    var done by mutableStateOf(0L)
    var rate by mutableStateOf(0f)           // bytes per second
    var state by mutableStateOf("")          // "" while running
    var uri by mutableStateOf<Uri?>(null)    // a received file, once it can be opened
    val running get() = state.isEmpty()
    val failed get() = state.startsWith("Failed")
    @Volatile var cancelled = false
    @Volatile var channel: Channel? = null
    var markAt = 0L
    var markBytes = 0L
}

data class DeckKey(val label: String, val type: String, val value: String, val color: Int = 0)    // type: keys, open, text

/** Owns connections and app state. UI state is only written on the main thread. */
class Hub(private val ctx: Context) : Sink {
    private val main = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()
    private val files = Executors.newFixedThreadPool(4)      // small files spend their time waiting for answers, not on the line
    private val prefs = ctx.getSharedPreferences("syncpad", Context.MODE_PRIVATE)
    private val cm = ctx.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
    private val clipboard = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager

    // ---- observable state
    var status by mutableStateOf(Status(Phase.OFF)); private set
    var hid by mutableStateOf(HidStatus(HidPhase.OFF)); private set
    var laptops by mutableStateOf(loadLaptops()); private set
    var current by mutableStateOf(prefs.getString("current", null)); private set
    var notice by mutableStateOf<String?>(null)
    var pendingPair by mutableStateOf<Laptop?>(null)
    /** Paired laptops that said they can Link with another laptop (from discovery). */
    var linkable by mutableStateOf(emptySet<String>()); private set
    /** Host id -> whom that laptop is Linked with, as it last said. */
    var linkStates by mutableStateOf(emptyMap<String, dev.syncpad.app.net.LinkState>()); private set
    val transfers = mutableStateListOf<Transfer>()
    var clipText by mutableStateOf(""); private set
    var clipFromLaptop by mutableStateOf(false); private set
    var deck by mutableStateOf(loadDeck()); private set
    var recording by mutableStateOf(false); private set
    var filesAllowed by mutableStateOf(false); private set
    var recorded by mutableStateOf<List<String>?>(null)
    /** The laptop is on its lock screen (needs its lock-screen helper to know). */
    var laptopLocked by mutableStateOf(false); private set
    /** What the laptop lets this phone do. */
    @Volatile private var canNow = dev.syncpad.app.net.Can()
    var can by mutableStateOf(dev.syncpad.app.net.Can()); private set
    /** For other threads. */
    val maySee get() = canNow.may("view")
    /** The person at the laptop is asked; their answer comes by itself. */
    fun askFor(key: String) { link.json(JSONObject().put("t", "can").put("ask", key)); notice = "Now answer on $laptopName" }
    var shellForUpdate: dev.syncpad.app.ui.Shell? = null
    val vault = Vault(ctx)
    val laptopName get() = laptops.firstOrNull { it.hostId == current }?.name ?: "the laptop"
    /** A newer version on GitHub, if there is one. */
    var update by mutableStateOf<String?>(null); private set
    /** While updating: download progress 0..1, then 1.01 for "installing". */
    var updating by mutableStateOf<Float?>(null); private set
    /** For the version row in Settings: looking now, when GitHub last answered, and whether it could not. */
    var updateChecking by mutableStateOf(false); private set
    var updateChecked by mutableStateOf(prefs.getLong("answered", 0L)); private set
    var updateOffline by mutableStateOf(false); private set
    private var release: Updates.Release? = null
    private var installWhenAllowed = false

    // ---- how to connect
    private val modeState = mutableStateOf(runCatching { Mode.valueOf(prefs.getString("mode", null)!!) }
        .getOrDefault(if (prefs.getBoolean("bt", false)) Mode.BT else Mode.AUTO))

    var mode: Mode
        get() = modeState.value
        set(v) {
            releaseHeld()                       // nothing may stay pressed on the transport being left
            modeState.value = v
            prefs.edit().putString("mode", v.name).apply()
            link.mode = v
            if (v == Mode.BT) hidLink.start()
        }

    // ---- preferences
    private val themeState = mutableStateOf(prefs.getInt("theme", 0))
    /** 0 as Android has it, 1 light, 2 dark. */
    var theme: Int
        get() = themeState.value
        set(v) { themeState.value = v; prefs.edit().putInt("theme", v).apply(); nightForAndroid() }

    /** So that Android's own opening screen has the right colour too. */
    private fun nightForAndroid() {
        if (Build.VERSION.SDK_INT >= 31) runCatching {
            (ctx.getSystemService(Context.UI_MODE_SERVICE) as android.app.UiModeManager).setApplicationNightMode(
                when (theme) { 1 -> android.app.UiModeManager.MODE_NIGHT_NO; 2 -> android.app.UiModeManager.MODE_NIGHT_YES; else -> android.app.UiModeManager.MODE_NIGHT_AUTO })
        }
    }
    var speed: Float by pref("speed", 1f)
    var accel: Float by pref("accel", 1f)
    var scrollSpeed: Float by pref("scroll", 1f)
    var airSpeed: Float by pref("air", 1f)
    var smooth: Float by pref("smooth", 0f) { pushOptions() }
    var natural: Boolean by pref("natural", true)
    var tap: Boolean by pref("tap", true)
    var haptics: Boolean by pref("haptics", true)
    var gameMode: Boolean by pref("raw", false) { pushOptions() }
    var clipSync: Boolean by pref("clip", false) { pushOptions() }
    var volumeKeys: Boolean by pref("vol", true)
    var hidOn: Boolean by pref("hid", false)
    var padHint: Boolean by pref("hint", true)
    var shareFiles: Boolean by pref("phonefiles", false)
    var btSpeed: Float by pref("btspeed", 1f) { hidLink.speed = btSpeed }
    var checkUpdates: Boolean by pref("updates", true) { if (checkUpdates) checkForUpdate(force = true) else update = null }
    var remote: Boolean by pref("remote", true) { link.remote = remote; if (remote) link.tellRemote() }
    var sharp: Boolean by pref("sharp", false)
    /** Dims the pad and lets the phone rest when nothing is done here. */
    var saver: Boolean by pref("saver", true) { care.pulse() }
    /** The laptop stays connected while SyncPad is closed. */
    var stayLinked: Boolean by pref("staylinked", true) { pushOptions(); back.settle() }
    /** The laptops that may touch and type here while they see the screen. */
    val mayControl = Laptops("maycontrol") { mirror.poke() }
    /** The laptops that may show this phone's notifications, and those that may show its newest photos. */
    val mayNotes: Laptops = Laptops("notesfor") { notes.changed() }
    val mayPhotos: Laptops = Laptops("photosfor") { notes.changed() }
    /** The laptops whose Start is enough, without a question here each time. */
    val mayStart = Laptops("maystart") { mirror.settle() }
    /** The laptops that may play this phone's sound while they see the screen. */
    val maySound = Laptops("soundfor") { mirror.settleSound() }
    var mirrorSound: Boolean by maySound
    /** The same two for the laptop in use. */
    var mirrorControl: Boolean by mayControl
    var mirrorFree: Boolean by mayStart
    var toldUnsteady = false

    val version: String = runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName }.getOrNull().orEmpty()

    val padConfig get() = PadConfig(speed, accel, scrollSpeed, natural, tap)

    private fun <T : Any> pref(key: String, default: T, after: () -> Unit = {}): kotlin.properties.ReadWriteProperty<Any?, T> = object : kotlin.properties.ReadWriteProperty<Any?, T> {
        @Suppress("UNCHECKED_CAST")
        private val state = mutableStateOf(when (default) {
            is Boolean -> prefs.getBoolean(key, default)
            is Float -> prefs.getFloat(key, default)
            else -> error("type")
        } as T)

        override fun getValue(thisRef: Any?, property: kotlin.reflect.KProperty<*>) = state.value
        override fun setValue(thisRef: Any?, property: kotlin.reflect.KProperty<*>, value: T) {
            state.value = value
            prefs.edit().apply { if (value is Boolean) putBoolean(key, value) else putFloat(key, value as Float) }.apply()
            after()
        }
    }

    /** A permission each laptop has by itself; read and set as a switch, it is the one of the laptop in use. */
    inner class Laptops(private val key: String, private val after: () -> Unit) : kotlin.properties.ReadWriteProperty<Any?, Boolean> {
        private var ids by mutableStateOf(prefs.getStringSet(key, null).orEmpty().toSet())
        operator fun contains(hostId: String?) = hostId in ids
        fun put(hostId: String, on: Boolean) {
            ids = if (on) ids + hostId else ids - hostId
            prefs.edit().putStringSet(key, ids).apply()
            after()
        }
        override fun getValue(thisRef: Any?, property: kotlin.reflect.KProperty<*>) = current in this
        override fun setValue(thisRef: Any?, property: kotlin.reflect.KProperty<*>, value: Boolean) { current?.let { put(it, value) } }
    }

    // ---- transports
    /** Reaching the laptop from another network. Null where the native library cannot load (tests). */
    private val node: IrohNode? = runCatching {
        computer.iroh.IrohAndroid.installAndroidContext(ctx.applicationContext)
        IrohNode(::remoteKey, { prefs.getString(it, null) }, { k, v -> prefs.edit().putString(k, v).apply() })
    }.getOrNull()
    private val tunnel: IrohTunnel? = node?.let { IrohTunnel(it) }

    /** This phone's identity for that, kept so the laptop keeps recognising it. */
    private fun remoteKey(): ByteArray {
        prefs.getString("irohKey", null)?.let { k -> runCatching { return Wire.unhex(k) } }
        val k = ByteArray(32).also { java.security.SecureRandom().nextBytes(it) }
        prefs.edit().putString("irohKey", k.joinToString("") { "%02x".format(it) }).apply()
        return k
    }

    /** Stays the same when the app is installed again. Hashed, so a laptop never sees Android's own id. */
    private fun phoneId(): String = runCatching {
        val id = android.provider.Settings.Secure.getString(ctx.contentResolver, android.provider.Settings.Secure.ANDROID_ID)
        if (id.isNullOrEmpty()) "" else java.security.MessageDigest.getInstance("SHA-256")
            .digest("syncpad phone $id".toByteArray()).take(16).joinToString("") { "%02x".format(it) }
    }.getOrDefault("")

    private val model = listOf(Build.MANUFACTURER.replaceFirstChar { it.uppercase() }, Build.MODEL).distinct().joinToString(" ")
    val link = Link(
        model = model,
        bindTcp = { s, a -> networkFor(a)?.bindSocket(s) },
        bindUdp = { s, a -> networkFor(a)?.bindSocket(s) },
        extraHosts = ::gateways,
        urgent = { Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_DISPLAY) },
        tunnel = tunnel,
    )
    val fs = FsClient { link.openChannel(Wire.FILE) }
    val thumbs = FsClient { link.openChannel(Wire.FILE) }       // its own channel, so pictures never hold up browsing
    val phoneFiles = PhoneFiles(ctx, { shareFiles }, { openHere }) { link.openChannel(Wire.FILE) }
    val hidLink: HidLink = HidLink(ctx) { s -> main.post { hid = s } }.also { h ->
        h.lastHost = prefs.getString("hidHost", null)
        h.speed = btSpeed
        h.onHost = { prefs.edit().putString("hidHost", it).apply() }
    }

    /** This phone's screen on the laptop. */
    val mirror = dev.syncpad.app.mirror.Mirror(ctx, this)
    val addon = AddonControl(ctx)
    /** Files and clipboard to and from the other phones of this laptop. */
    val p2p = dev.syncpad.app.p2p.P2p(ctx, this)
    /** Phones paired directly, without a laptop. */
    val phones: Phones = run {
        val book = PeerBook(prefs)
        // The same endpoint as the way to the laptop: one identity and one relay for both.
        val net = node?.let { n -> IrohPeers(n, { phoneName }, { book.all },
            learned = { id, relay, addrs, seen -> main.post { book.edit(id) { it.copy(relay = relay, addrs = addrs, seen = seen) } } },
            paired = { p -> main.post { phones.keep(p) } }, air = PhoneAir(ctx)) }
        Phones(ctx, this, prefs, book, net ?: NoNet, WifiDirect(ctx)).also { ph ->
            if (net != null) { ph.hint = net::hint; ph.tell = net::state; net.onForgotten = { id -> main.post { ph.forgottenBy(id) } } }
        }
    }
    /** What the other phone calls this one: the name the person gave it, or the model. */
    val phoneName: String get() = dev.syncpad.app.p2p.P2pWire.line(runCatching { android.provider.Settings.Global.getString(ctx.contentResolver, android.provider.Settings.Global.DEVICE_NAME) }.getOrNull()
        .orEmpty(), 40).ifEmpty { model.take(40) }
    /** Files to and from somebody who is not paired, with a code. */
    val codes = dev.syncpad.app.send.SendHub(ctx, this, node) { prefs.getString(it, null) }
    /** The laptop, while SyncPad is closed. */
    val back = Background(ctx, this)
    /** What the laptop remembers of its clipboard, while its page is open. */
    val clips = ClipHistory(this)
    /** This phone beside the laptop's Start menu. */
    val notes: dev.syncpad.app.notes.PhoneNotes = dev.syncpad.app.notes.PhoneNotes(ctx, this)

    init {
        val cable = ShellControl(ctx)
        Controls.all = listOf(cable, addon)                    // the ways to control this phone, best first
        cable.onChange = { main.post { mirror.settle() } }
        main.post { mirror.settle() }
        link.uid = phoneId()
        link.sound = if (Build.VERSION.SDK_INT >= 29) 1 else 0
        link.mode = mode
        link.remote = remote
        tunnel?.onId = { link.tellRemote() }
        tunnel?.start()
        link.onCan = { c -> canNow = c; main.post { can = c } }
        link.onStatus = { s -> main.post {
            val joined = s.phase == Phase.CONNECTED && status.phase != Phase.CONNECTED
            status = s
            if (s.phase != Phase.CONNECTED) { recording = false; toldUnsteady = false; laptopLocked = false }
            p2p.linked(s.phase == Phase.CONNECTED)
            if (joined) offerClip()
            tellHealth(joined)
            back.told(s)
            if (joined || s.phase != Phase.CONNECTED) care.settle()
            // Without this the notification about what arrived cannot be shown. Asked once, when there is a laptop.
            if (joined && front && stayLinked && link.rests && !prefs.getBoolean("askedNotes", false)) shellForUpdate?.let { prefs.edit().putBoolean("askedNotes", true).apply(); it.allow(dev.syncpad.app.ui.noteRight) {} }
            if (joined || s.phase != Phase.CONNECTED) phones.settle()
            if (joined && back.away && !link.rests) { back.settle(); rest() }          // an older SyncPad there: it cannot be kept
            if (joined || s.phase != Phase.CONNECTED) clips.linked(joined)
            if (s.phase != Phase.CONNECTED) notes.linked(false)
        } }
        link.onMessage = ::message
        link.onIps = { l -> main.post { saveLaptop(l, makeCurrent = false) } }
        link.onLinkState = { h, st -> main.post { if (linkStates[h] != st) linkStates = linkStates + (h to st) } }
        link.onBeacon = { b -> main.post { val s = if (b.link) linkable + b.hostId else linkable - b.hostId; if (s != linkable) linkable = s } }
        pushOptions()
        watchBattery()
        runCatching {
            cm.registerNetworkCallback(NetworkRequest.Builder().removeCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).build(),
                object : ConnectivityManager.NetworkCallback() {
                    override fun onAvailable(network: Network) { link.check(moved = true); node?.netChanged(); main.post { phones.network(onWifi()) } }
                    override fun onLost(network: Network) { link.check(); node?.netChanged(); main.post { phones.network(onWifi()) } }
                })
        }
    }

    // ---- battery and delay, for the laptop's overview
    var battery by mutableStateOf(-1); private set
    var charging by mutableStateOf(false); private set
    private var toldHealth = ""
    private var toldRtt = -1
    private var toldAt = 0L

    /** Tells the laptop when the battery changed, or the delay did by enough to matter (then at most every 5 s). */
    private fun tellHealth(all: Boolean = false) {
        if (status.phase != Phase.CONNECTED) return
        val b = "$battery $charging"
        val now = android.os.SystemClock.elapsedRealtime()
        val rtt = status.rtt
        val moved = rtt >= 0 && now - toldAt >= 5000 && kotlin.math.abs(rtt - toldRtt) > maxOf(3, toldRtt / 4)
        if (!all && b == toldHealth && !moved) return
        val m = JSONObject().put("t", "health")
        if (battery in 0..100) m.put("battery", battery).put("charging", charging)
        if (rtt >= 0) { m.put("rtt", rtt); toldRtt = rtt; toldAt = now }
        if (m.length() > 1) link.json(m)
        toldHealth = b
    }

    private fun watchBattery() {
        val seen = object : android.content.BroadcastReceiver() {
            override fun onReceive(c: Context?, i: android.content.Intent?) {
                val level = i?.getIntExtra(android.os.BatteryManager.EXTRA_LEVEL, -1) ?: return
                val scale = i.getIntExtra(android.os.BatteryManager.EXTRA_SCALE, 100)
                battery = if (level < 0 || scale <= 0) -1 else level * 100 / scale
                charging = i.getIntExtra(android.os.BatteryManager.EXTRA_PLUGGED, 0) != 0
                tellHealth()
            }
        }
        runCatching { ctx.registerReceiver(seen, android.content.IntentFilter(android.content.Intent.ACTION_BATTERY_CHANGED)) }
    }

    private fun pushOptions() {
        link.options = JSONObject().put("t", "opt").put("pointer", if (gameMode) "raw" else "precise")
            .put("smooth", smooth.toDouble()).put("clipsync", clipSync).put("stay", stayLinked)
    }

    /** The network whose subnet holds [a], so a Wi-Fi without internet is still used. */
    @Suppress("DEPRECATION")
    private fun networkFor(a: InetAddress): Network? = cm.allNetworks.firstOrNull { n ->
        val caps = cm.getNetworkCapabilities(n) ?: return@firstOrNull false
        if (caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) || caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) return@firstOrNull false
        cm.getLinkProperties(n)?.routes?.any { !it.isDefaultRoute && it.matches(a) } == true
    }

    @Suppress("DEPRECATION")
    private fun onWifi() = runCatching { cm.allNetworks.any { n -> cm.getNetworkCapabilities(n)?.let { it.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) || it.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) } == true } }.getOrDefault(true)

    /** When the laptop runs the hotspot it is this phone's gateway. */
    @Suppress("DEPRECATION")
    private fun gateways(): List<String> = cm.allNetworks.flatMap { n ->
        if (cm.getNetworkCapabilities(n)?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) != true) emptyList()
        else cm.getLinkProperties(n)?.routes.orEmpty().filter { it.isDefaultRoute && it.gateway is Inet4Address }
            .mapNotNull { it.gateway?.hostAddress }
    }.distinct()

    @Suppress("DEPRECATION")
    private val wifiLock = (ctx.applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager)?.createWifiLock(
        if (Build.VERSION.SDK_INT >= 29) WifiManager.WIFI_MODE_FULL_LOW_LATENCY else WifiManager.WIFI_MODE_FULL_HIGH_PERF, "SyncPad")
        ?.apply { setReferenceCounted(false) }

    val care = Care(this, wifiLock)
    private var wantedAt = 0L
    /** Somebody is here and the laptop is missing: a look now, not when it is due. */
    internal fun wanted() {
        val now = android.os.SystemClock.elapsedRealtime()
        if (front && status.phase == Phase.SEARCHING && now - wantedAt > 5000) { wantedAt = now; link.nudge() }
    }

    @Volatile private var front = false
    val inFront get() = front

    fun foreground() {
        front = true
        back.came()
        notes.opened()
        node?.start()
        filesAllowed = runCatching { phoneFiles.allowed() }.getOrDefault(false)     // may have changed in Settings
        care.pulse()                              // also stops Wi-Fi power saving, the main source of jitter
        laptops.firstOrNull { it.hostId == current }?.let { l -> io.execute { link.start(l) } }
        link.nudge()
        mirror.resumed()
        p2p.resumed()
        phones.network(onWifi())
        phones.came()
        addon.refresh()                            // back from Android's settings or its installer
        addon.forgetInstall()
        if (hidOn || mode == Mode.BT) hidLink.start()
        checkForUpdate()
        // Back from Android's "install unknown apps" page: carry on with the update.
        if (installWhenAllowed && ctx.packageManager.canRequestPackageInstalls()) shellForUpdate?.let { installUpdate(it) }
    }

    // ---- internet speed
    private val speedTest = SpeedTest().also { t -> t.onChange = { s -> main.post { netSpeed = s } } }
    var netSpeed by mutableStateOf(SpeedTest.State()); private set
    val testing get() = netSpeed.phase in listOf("ping", "download", "upload")

    fun startSpeedTest() { if (!testing) { netSpeed = SpeedTest.State(phase = "ping"); files.execute { speedTest.run() } } }
    fun stopSpeedTest() = speedTest.cancel()

    /** Mobile data costs money, so the test says so before it starts. */
    val onMobileData: Boolean get() = runCatching { cm.getNetworkCapabilities(cm.activeNetwork)?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true }.getOrDefault(false)

    // ---- updates
    /** At most every six hours. Asks GitHub only for the newest version number. */
    fun checkForUpdate(force: Boolean = false) {
        if (!checkUpdates && !force) return          // automatic checks off; "Check now" still works
        val known = prefs.getString("latest", null)
        if (known != null && Updates.newer(known, version)) update = known
        if (!force && System.currentTimeMillis() - prefs.getLong("checked", 0) < 6 * 3600_000L) return
        prefs.edit().putLong("checked", System.currentTimeMillis()).apply()
        updateChecking = true
        files.execute {
            val r = Updates.release(version)
            if (r == null) { main.post { updateChecking = false; updateOffline = true }; return@execute }
            val now = System.currentTimeMillis()
            prefs.edit().putString("latest", r.version).putLong("answered", now).apply()
            main.post {
                updateChecking = false; updateOffline = false; updateChecked = now
                val fresh = Updates.newer(r.version, version)
                if (fresh) release = r
                if (fresh && update != r.version) notice = "SyncPad ${r.version} is out. Update under More."
                update = if (fresh) r.version else null
            }
        }
    }

    /**
     * Downloads, checks and installs the newer version, all in the app. Android asks once to let
     * SyncPad install apps; once allowed, this carries on by itself.
     */
    fun installUpdate(shell: dev.syncpad.app.ui.Shell) {
        if (updating != null) return
        val r = release
        if (r?.apk == null || r.sums == null) { files.execute { Updates.release(version)?.let { main.post { release = it; installUpdate(shell) } } }; return }
        if (!ctx.packageManager.canRequestPackageInstalls()) {
            installWhenAllowed = true
            notice = "Allow SyncPad to install updates, then come back"
            shell.allowInstalls()
            return
        }
        installWhenAllowed = false
        updating = 0f
        files.execute {
            try {
                val apk = SelfUpdate.download(java.io.File(ctx.cacheDir, "update.apk"), r.apk, r.sums) { p -> main.post { updating = p } }
                main.post { updating = 1.01f }
                SelfUpdate.install(ctx, apk)
            } catch (e: Exception) {
                main.post { updateFailed(e.message ?: "The update did not download") }
            }
        }
    }

    fun updateFailed(why: String) { updating = null; notice = why }

    fun background() {
        front = false
        releaseHeld()
        hidLink.stop()
        mirror.left()
        phones.left()
        rest()
    }

    /** Lets the laptop go once SyncPad is not in front and nothing needs it: no file on its way here or to another phone, no shared screen. */
    private fun rest() {
        if (front) return
        phones.rest()
        care.settle()
        if (mirror.busy) return
        if (back.on) { back.left(); return }
        if (transfers.none { it.running } && !p2p.busy) io.execute { if (!front && !mirror.busy && !p2p.busy) { link.stop(); tunnel?.close() } }
    }

    internal fun rested() = rest()

    /** Android started SyncPad again after a restart, or after it needed the memory: nobody has opened it. */
    internal fun restarted() {
        if (front || !back.on) return
        laptops.firstOrNull { it.hostId == current }?.let { l -> io.execute { if (!front) link.start(l) } }
        back.left()
    }

    /** Something is on its way to or from the laptop. */
    val moving get() = transfers.any { it.running } || p2p.busy || mirror.busy
    /** What the person allowed only while SyncPad is open: also while it is needed for something else. */
    private val openHere get() = front || moving
    internal fun napNode() { if (!front && !phones.reach) node?.napSoon() }

    /** A moment later, so the laptop still hears that it ended. */
    fun mirrorEnded() { main.postDelayed({ rest() }, 700) }

    // ---- laptops
    private fun loadLaptops(): List<Laptop> = runCatching {
        val a = JSONArray(prefs.getString("laptops", "[]"))
        List(a.length()) { i ->
            a.getJSONObject(i).let { o ->
                Laptop(o.getString("h"), o.getString("d"), o.getString("k"), o.getString("n"), o.getInt("p"), Link.strings(o.getJSONArray("a")), o.optString("r"))
            }
        }
    }.getOrDefault(emptyList())

    private fun store(list: List<Laptop>) {
        laptops = list
        val a = JSONArray()
        list.forEach { a.put(JSONObject().put("h", it.hostId).put("d", it.deviceId).put("k", it.key).put("n", it.name).put("p", it.port).put("a", JSONArray(it.ips)).put("r", it.remote)) }
        prefs.edit().putString("laptops", a.toString()).apply()
    }

    private fun saveLaptop(l: Laptop, makeCurrent: Boolean) {
        store(listOf(l) + laptops.filter { it.hostId != l.hostId })
        if (makeCurrent) select(l)
    }

    fun select(l: Laptop) {
        if (l.hostId != current) mirror.stop("user")          // the person agreed to show it to the other one
        current = l.hostId
        prefs.edit().putString("current", l.hostId).apply()
        mirror.settle()                                        // each laptop has its own permissions
        p2p.moved()
        back.settle()
        io.execute { link.stop(); link.start(l) }
    }

    /** What the scanner read. Both kinds of codes work wherever it was opened. */
    fun scanned(text: String) {
        if (codes.get(text)) return
        when (val r = PeerCodes.read(text)) {
            is PeerCodes.Read.Phone -> phones.pairing.join(r.code)
            PeerCodes.Read.Newer -> notice = "Update SyncPad on this phone first"
            else -> Laptop.parse(text).let { if (it != null) pair(it) else notice = "That is not a SyncPad code" }
        }
    }

    fun pair(l: Laptop) { pendingPair = null; saveLaptop(l, makeCurrent = true) }

    fun forget(l: Laptop) {
        store(laptops.filter { it.hostId != l.hostId })
        if (current == l.hostId) { mirror.stop("user"); current = null; prefs.edit().remove("current").apply(); p2p.moved(); back.settle(); io.execute { link.stop() } }
        mayControl.put(l.hostId, false); mayStart.put(l.hostId, false); maySound.put(l.hostId, false)
        mayNotes.put(l.hostId, false); mayPhotos.put(l.hostId, false)
    }

    // ---- Sink: goes to whichever transport is in use
    /** Automatic falls back to Bluetooth. A mode picked by hand is kept to. */
    val usingBt get() = hidLink.connected && (mode == Mode.BT || mode == Mode.AUTO && status.phase != Phase.CONNECTED)
    /** Files, screen and clipboard work, whatever is moving the pointer. */
    val online get() = status.phase == Phase.CONNECTED
    val connected get() = usingBt || status.phase == Phase.CONNECTED
    private val heldKeys = HashSet<String>()
    private val heldButtons = HashSet<Int>()

    override fun move(dx: Float, dy: Float) = if (usingBt) hidLink.move(dx, dy) else link.move(dx, dy)
    override fun scroll(dx: Float, dy: Float) = if (usingBt) hidLink.scroll(dx, dy) else link.scroll(dx, dy)

    private var zoomAcc = 0f
    override fun zoom(units: Float) {
        if (usingBt) return hidLink.zoom(units)
        zoomAcc += units
        val n = zoomAcc.toInt()
        if (n == 0) return
        zoomAcc -= n
        link.json(JSONObject().put("t", "zoom").put("d", n))
    }

    override fun button(b: Int, down: Boolean) {
        if (down) heldButtons.add(b) else heldButtons.remove(b)
        if (usingBt) hidLink.button(b, down) else link.button(b, down)
    }

    override fun key(k: String, down: Boolean) {
        care.pulse()
        if (down) heldKeys.add(k) else heldKeys.remove(k)
        if (usingBt) hidLink.key(k, down) else link.json(JSONObject().put("t", "key").put("k", k).put("d", if (down) 1 else 0))
    }

    override fun combo(vararg keys: String) {
        care.pulse()
        if (usingBt) hidLink.combo(*keys) else link.json(JSONObject().put("t", "combo").put("keys", JSONArray(keys.toList())))
    }

    override fun text(s: String) { care.pulse(); if (usingBt) hidLink.text(s) else link.json(JSONObject().put("t", "text").put("s", s)) }

    override fun pad(b: Int, lx: Float, ly: Float, rx: Float, ry: Float, lt: Float, rt: Float) =
        if (usingBt) hidLink.pad(b, lx, ly, rx, ry, lt, rt)
        else link.json(JSONObject().put("t", "pad").put("b", b).put("lx", lx.toDouble()).put("ly", ly.toDouble())
            .put("rx", rx.toDouble()).put("ry", ry.toDouble()).put("lt", lt.toDouble()).put("rt", rt.toDouble()))

    fun releaseHeld() {
        heldButtons.toList().forEach { button(it, false) }
        heldKeys.toList().forEach { key(it, false) }
    }

    fun absolute(x: Float, y: Float, monitor: Int) = link.json(JSONObject().put("t", "abs").put("m", monitor)
        .put("x", (x * 65535).toInt().coerceIn(0, 65535)).put("y", (y * 65535).toInt().coerceIn(0, 65535)))

    fun system(a: String) { if (allowed("control")) link.json(JSONObject().put("t", "sys").put("a", a)) }

    /** Types the PIN on the lock screen: through Bluetooth as a keyboard, or through the laptop app. */
    fun unlock(secret: String) {
        if (usingBt) files.execute {
            hidLink.combo("ctrl"); Thread.sleep(900)
            hidLink.combo("ctrl", "a"); hidLink.combo("backspace")
            hidLink.text(secret); hidLink.combo("enter")
        } else link.json(JSONObject().put("t", "unlock").put("s", secret))
    }
    fun openOnLaptop(v: String) = link.json(JSONObject().put("t", "open").put("v", v))

    // ---- messages from the laptop
    private fun message(m: JSONObject) {
        when (m.optString("t")) {
            "clip" -> main.post { receiveClip(m.optString("s"), m.optBoolean("asked"), m.optBoolean("secret")) }
            "offer" -> main.post { download(m.getString("id"), m.getString("name"), m.getLong("size")) }
            "notice" -> main.post { notice = m.optString("s") }
            "locked" -> main.post { laptopLocked = m.optBoolean("v") }
            "recorded" -> main.post {
                recording = false
                if (m.has("keys")) recorded = Link.strings(m.getJSONArray("keys")) else if (!cancelledRecording) notice = m.optString("err")
                cancelledRecording = false
            }
            "mirror" -> main.post { mirror.told(m) }
            "phones", "p2p" -> { val from = link.laptop?.hostId; main.post { if (from == current) p2p.told(m) } }       // not one that was left meanwhile
            "hist" -> main.post { clips.told(m) }
            "note" -> { val from = link.laptop?.hostId; main.post { if (from == current) notes.told(m) } }
            "ask" -> files.execute { phoneFiles.handle(m) }
        }
    }

    // ---- recording a shortcut on the laptop
    private var cancelledRecording = false

    fun record(on: Boolean) {
        if (on && !allowed("control")) return
        cancelledRecording = !on
        recording = on
        link.json(JSONObject().put("t", if (on) "record" else "recordstop"))
    }

    // ---- clipboard
    private val SENSITIVE = "android.content.extra.IS_SENSITIVE"         // ClipDescription has it from Android 13 on
    private var lastClip: String? = null
    private var lastClipStamp = 0L

    private fun receiveClip(s: String, asked: Boolean, secret: Boolean = false) {
        if (s.isEmpty()) { if (asked) notice = "The laptop clipboard has no text"; return }
        lastClip = s
        clipText = s.take(400); clipFromLaptop = true
        putClip(s, secret)
        if (asked) notice = "Copied from laptop"
    }

    /** An entry of the clipboard history, picked here or sent from the laptop's page. */
    fun takeClip(s: String, sent: Boolean = false, cut: Boolean = false) {
        receiveClip(s, asked = false)
        if (sent) back.copied()
        notice = if (sent) "Copied from the laptop" else if (cut) "Copied the first ${s.length} characters" else "Copied. Paste it in any app"
    }

    /** Android only lets the focused app read the clipboard, so this runs when SyncPad comes to front. */
    fun offerClip() {
        if (!clipSync || status.phase != Phase.CONNECTED) return
        val d = clipboard.primaryClipDescription ?: return
        if (d.timestamp == lastClipStamp) return
        if (Build.VERSION.SDK_INT >= 33 && d.extras?.getBoolean(ClipDescription.EXTRA_IS_SENSITIVE) == true) return
        if (d.label == "SyncPad") return
        if (sendClip(auto = true)) lastClipStamp = d.timestamp
    }

    /** False, and says why, when the laptop does not let this phone do that. */
    private fun allowed(key: String): Boolean {
        if (!online || can.may(key)) return true
        if (can.asks(key)) askFor(key) else notice = dev.syncpad.app.ui.canWords(this, key)
        return false
    }

    fun sendClip(auto: Boolean = false): Boolean {
        if (online && !can.may("clip")) { if (!auto) allowed("clip"); return false }
        val s = runCatching { clipboard.primaryClip?.getItemAt(0)?.coerceToText(ctx)?.toString() }.getOrNull().orEmpty()
        if (s.isEmpty()) { if (!auto) notice = "Nothing to send: the clipboard is empty"; return false }
        if (auto && s == lastClip) return true
        lastClip = s
        clipText = s.take(400); clipFromLaptop = false
        // What an app marked as sensitive, such as a password, may be sent by hand, but the laptop does not remember it.
        link.json(JSONObject().put("t", "clip").put("s", s.take(12_000)).apply { if (clipSecret) put("secret", true) })
        if (!auto) notice = "Sent to laptop"
        return true
    }

    /** For another phone: the whole text, read while SyncPad is in front. */
    internal fun clipNow() = runCatching { clipboard.primaryClip?.getItemAt(0)?.coerceToText(ctx)?.toString() }.getOrNull().orEmpty()
    internal fun clipFromPhone(s: String, secret: Boolean) = putClip(s, secret)
    /** The app it was copied in marked it as sensitive. */
    internal val clipSecret get() = runCatching { clipboard.primaryClipDescription?.extras?.getBoolean(SENSITIVE) }.getOrNull() == true

    /** A secret stays marked, or sending it on from here would make an ordinary copy of it. */
    private fun putClip(s: String, secret: Boolean) {
        val c = ClipData.newPlainText("SyncPad", s)
        if (secret) c.description.extras = android.os.PersistableBundle().apply { putBoolean(SENSITIVE, true) }
        runCatching { clipboard.setPrimaryClip(c) }
    }

    fun fetchClip() { if (allowed("clip")) link.json(JSONObject().put("t", "clipget")) }

    // ---- files
    fun upload(uris: List<Uri>) = send(uris, { JSONObject().put("t", "put") })

    /** A photo the laptop's person clicked there: it knows it by [id] and opens it when it is there. */
    internal fun uploadPhoto(uri: Uri, id: String) = send(listOf(uri), { JSONObject().put("t", "put").put("photo", id) })
    /** Work that takes a moment, off the main thread. */
    internal fun aside(work: () -> Unit) { files.execute { runCatching { work() } } }

    /** Into a chosen laptop folder. [after] runs once each file is there. */
    fun uploadTo(uris: List<Uri>, folder: String, after: () -> Unit) = send(uris, { FsClient.op("put", folder).put("t", "fs") }, after)

    private fun send(uris: List<Uri>, header: () -> JSONObject, after: () -> Unit = {}) {
        uris.forEach { uri ->
            var name = uri.lastPathSegment ?: "file"
            var size = -1L
            runCatching {
                ctx.contentResolver.query(uri, null, null, null, null)?.use { c ->
                    if (c.moveToFirst()) {
                        c.getColumnIndex(OpenableColumns.DISPLAY_NAME).takeIf { it >= 0 }?.let { name = c.getString(it) ?: name }
                        c.getColumnIndex(OpenableColumns.SIZE).takeIf { it >= 0 && !c.isNull(it) }?.let { size = c.getLong(it) }
                    }
                }
            }
            val t = Transfer(name, size, up = true)
            transfers.add(0, t)
            care.settle()
            files.execute {
                finish(t, runCatching {
                    val src = ctx.contentResolver.openInputStream(uri) ?: error("Cannot read this file")
                    src.use { send(t, header(), it) }
                })
                main.post { if (t.state == "Sent") after() }
            }
        }
    }

    fun cancel(t: Transfer) { t.cancelled = true; t.channel?.close() }

    fun clearFinished() { transfers.removeAll { !it.running } }

    fun open(t: Transfer) = t.uri?.let { openFile(it) } ?: Unit

    fun openFile(u: Uri) {
        runCatching {
            ctx.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(u, ctx.contentResolver.getType(u) ?: "*/*")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK))
        }.onFailure { notice = "No app can open this file" }
    }

    private fun channel(t: Transfer): Channel {
        repeat(40) {                    // a share can arrive before the link is up
            check(!t.cancelled) { "cancelled" }
            link.openChannel(Wire.FILE)?.let { t.channel = it; if (t.cancelled) it.close(); return it }
            Thread.sleep(250)
        }
        error("Laptop not connected")
    }

    private fun send(t: Transfer, header: JSONObject, src: InputStream) {
        val ch = channel(t)
        try {
            ch.send(header.put("name", t.name).put("size", t.size).toString().toByteArray())
            JSONObject(String(ch.recv())).let { if (it.optString("t") != "go") error(it.optString("s", "The laptop refused it")) }
            val buf = ByteArray(256 * 1024 + 1)
            buf[0] = Wire.DATA
            var total = 0L
            while (true) {
                val n = src.read(buf, 1, buf.size - 1)
                if (n < 0) break
                if (n == 0) continue
                ch.send(buf, 0, n + 1)
                total += n
                progress(t, total)
            }
            if (t.size < 0) ch.send("{}".toByteArray())
            else if (total != t.size) error("The file changed while sending")
            JSONObject(String(ch.recv())).getString("name")
        } finally { ch.close() }
    }

    private fun download(id: String, name: String, size: Long) {
        val safe = name.replace(Regex("""[\\/:*?"<>|\u0000-\u001f]"""), "_").trim('.', ' ').ifEmpty { "file" }.take(120)
        // The laptop repeats an offer until it is saved; one copy at a time is enough.
        if (transfers.any { it.offer == id && (it.running || it.uri != null || it.cancelled) }) return
        receive(Transfer(safe, size, up = false, offer = id), JSONObject().put("t", "get").put("id", id), thenOpen = false)
    }

    /** A laptop file or, as a zip, a whole folder. */
    fun fetch(e: Entry, thenOpen: Boolean = false) {
        val name = PhoneFiles.clean(if (e.dir) e.name + ".zip" else e.name)
        receive(Transfer(name, if (e.dir) -1 else e.size, up = false), FsClient.op("get", e.path).put("t", "fs"), thenOpen)
    }

    private fun receive(t: Transfer, request: JSONObject, thenOpen: Boolean) {
        val safe = t.name
        transfers.add(0, t)
        care.settle()
        if (!front) phones.settle(true)
        files.execute {
            finish(t, runCatching {
                val ch = channel(t)
                try {
                    ch.send(request.toString().toByteArray())
                    val first = JSONObject(String(ch.recv()))
                    if (first.optString("t") != "go") error(first.optString("s", "The laptop refused it"))
                    var expect = first.getLong("size")
                    val uri = saveTo(safe) { out ->
                        var total = 0L
                        while (true) {
                            val d = ch.recv()
                            if (d.isEmpty() || d[0] != Wire.DATA) {
                                if (expect < 0) expect = JSONObject(String(d)).getLong("size")
                                break
                            }
                            out.write(d, 1, d.size - 1)
                            total += d.size - 1
                            progress(t, total)
                        }
                        check(total == expect) { "the connection dropped" }
                    }
                    runCatching { ch.send("{\"t\":\"saved\"}".toByteArray()) }
                    main.post { t.uri = uri; if (thenOpen) open(t) else back.saved(safe, uri) }
                } finally { ch.close() }
            })
        }
    }

    internal fun saveTo(name: String, write: (OutputStream) -> Unit): Uri? {
        if (Build.VERSION.SDK_INT >= 29) {
            val cr = ctx.contentResolver
            val uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, ContentValues().apply {
                put(MediaStore.MediaColumns.DISPLAY_NAME, name)
                put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/SyncPad")
                put(MediaStore.MediaColumns.IS_PENDING, 1)
            }) ?: error("Cannot write to Downloads")
            try {
                cr.openOutputStream(uri)!!.use(write)
                cr.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
                return uri
            } catch (e: Throwable) {
                cr.delete(uri, null, null)
                throw e
            }
        } else {
            val dir = ctx.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS) ?: ctx.filesDir
            var f = File(dir, name)
            var i = 1
            while (f.exists()) f = File(dir, "${name.substringBeforeLast('.')} (${i++}).${name.substringAfterLast('.', "")}")
            try { f.outputStream().use(write) } catch (e: Throwable) { f.delete(); throw e }
            return null
        }
    }

    /** Runs on the transfer's own thread; only the result is posted. */
    private fun progress(t: Transfer, n: Long) {
        val now = android.os.SystemClock.uptimeMillis()
        if (t.markAt == 0L) { t.markAt = now; t.markBytes = n; return }
        val dt = now - t.markAt
        if (dt < 120 && n < t.size) return
        val r = (n - t.markBytes) * 1000f / dt.coerceAtLeast(1)
        t.markAt = now; t.markBytes = n
        main.post { t.done = n; t.rate = if (t.rate == 0f) r else t.rate * .7f + r * .3f }
    }

    private fun finish(t: Transfer, r: Result<*>) = main.post {
        t.channel = null
        t.state = when {
            r.isSuccess -> if (t.up) "Sent" else "Saved"
            t.cancelled -> "Cancelled"
            else -> "Failed: " + (r.exceptionOrNull()?.message ?: "connection lost")
        }
        rest()
    }

    // ---- deck
    private fun loadDeck(): List<DeckKey> = runCatching {
        val a = JSONArray(prefs.getString("deck", null))
        List(a.length()) { i -> a.getJSONObject(i).let { DeckKey(it.getString("l"), it.getString("t"), it.getString("v"), it.optInt("c")) } }
    }.getOrDefault(listOf(
        DeckKey("Screenshot", "keys", "win+shift+s", 0), DeckKey("Task view", "keys", "win+tab", 0),
        DeckKey("Task Manager", "keys", "ctrl+shift+esc", 0), DeckKey("Files", "keys", "win+e", 1),
        DeckKey("Emoji", "keys", "win+.", 1), DeckKey("Clipboard", "keys", "win+v", 1),
        DeckKey("YouTube", "open", "https://youtube.com", 2), DeckKey("Calculator", "open", "calc.exe", 3),
        DeckKey("Settings", "open", "ms-settings:", 3)))

    fun saveDeck(d: List<DeckKey>) {
        deck = d
        val a = JSONArray()
        d.forEach { a.put(JSONObject().put("l", it.label).put("t", it.type).put("v", it.value).put("c", it.color)) }
        prefs.edit().putString("deck", a.toString()).apply()
    }

    fun run(k: DeckKey) = when (k.type) {
        "open" -> if (!online) notice = "Opening things needs Wi-Fi or USB" else openOnLaptop(k.value)
        "text" -> text(k.value)
        else -> shortcut(k.value)
    }

    /** Steps are spaced out a little: programs need a moment to react to each one. */
    fun shortcut(value: String) = Keys.parse(value).forEachIndexed { i, step ->
        if (i == 0) combo(*step.toTypedArray()) else main.postDelayed({ combo(*step.toTypedArray()) }, 110L * i).let { }
    }
}
