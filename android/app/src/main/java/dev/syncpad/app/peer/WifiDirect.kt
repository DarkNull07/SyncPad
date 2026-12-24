package dev.syncpad.app.peer

import android.Manifest
import android.annotation.SuppressLint
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.location.LocationManager
import android.net.NetworkInfo
import android.net.wifi.WifiManager
import android.net.wifi.WpsInfo
import android.net.wifi.p2p.WifiP2pConfig
import android.net.wifi.p2p.WifiP2pGroup
import android.net.wifi.p2p.WifiP2pInfo
import android.net.wifi.p2p.WifiP2pManager
import android.net.wifi.p2p.nsd.WifiP2pDnsSdServiceInfo
import android.net.wifi.p2p.nsd.WifiP2pDnsSdServiceRequest
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.annotation.RequiresApi
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import androidx.core.content.IntentCompat
import dev.syncpad.app.peer.RadioLogic.Do
import dev.syncpad.app.peer.RadioLogic.Event
import dev.syncpad.app.peer.RadioLogic.No
import dev.syncpad.app.peer.RadioLogic.Task
import java.net.Inet4Address
import java.net.NetworkInterface
import java.security.SecureRandom

/**
 * A link between two phones over Wi-Fi Direct, without a network. RadioLogic.kt decides; this only talks to Android.
 * Others nearby see that somebody searches with SyncPad and a random word, no name or model of ours. (Android itself shows the phone's Wi-Fi Direct name.)
 * The normal Wi-Fi connection is not touched. Search only while the page is open: it takes power. Main thread; [start] and [stop] may come from any.
 */
class WifiDirect(ctx: Context) : Radio {
    private val ctx = ctx.applicationContext
    private val p2p = this.ctx.getSystemService(Context.WIFI_P2P_SERVICE) as? WifiP2pManager
    private val ui = Handler(Looper.getMainLooper())
    /** New with every start of SyncPad, so it cannot be followed around. */
    private val word = ByteArray(8).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }
    private var run: Run? = null

    override var stage by mutableStateOf(Radio.Stage.OFF); private set
    /** The reason after a failure, or what the person should do now. */
    override var why by mutableStateOf(""); private set
    override val possible get() = p2p != null && ctx.packageManager.hasSystemFeature(PackageManager.FEATURE_WIFI_DIRECT)
    /** Main thread. The group's owner may get a second call, once Android tells it the other's address (15 and newer); before that it is null, and the other phone has to call. */
    override var onLink: (mine: String, other: String?) -> Unit = { _, _ -> }

    override fun missing(): List<String> = when {
        Build.VERSION.SDK_INT >= 33 -> listOf(Manifest.permission.NEARBY_WIFI_DEVICES).filterNot(::has)
        has(Manifest.permission.ACCESS_FINE_LOCATION) -> emptyList()
        // Android 12 ignores a request for the precise one alone.
        Build.VERSION.SDK_INT >= 31 -> listOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)
        else -> listOf(Manifest.permission.ACCESS_FINE_LOCATION)
    }
    private fun has(p: String) = ContextCompat.checkSelfPermission(ctx, p) == PackageManager.PERMISSION_GRANTED

    /** [name] is not used: nobody nearby needs to know it, and the phones tell each other once iroh has connected them. */
    override fun start(name: String) = onMain {
        if (run?.logic?.over == false) return@onMain
        run = Run()
        run?.begin()
    }

    override fun stop() = onMain { run?.stop(); run = null }

    private fun onMain(f: () -> Unit) { if (Looper.myLooper() == ui.looper) f() else ui.post(f) }

    private fun phone() = RadioLogic.Phone(
        able = possible,
        allowed = missing().isEmpty(),
        wifi = (ctx.getSystemService(Context.WIFI_SERVICE) as? WifiManager)?.isWifiEnabled == true,
        location = (ctx.getSystemService(Context.LOCATION_SERVICE) as? LocationManager)?.isLocationEnabled == true,
        old = Build.VERSION.SDK_INT < 33,
    )

    /** One search with its own channel, so nothing late from the last one reaches the next. */
    @SuppressLint("MissingPermission")          // checked in start; a SecurityException is caught in act
    private inner class Run {
        val logic = RadioLogic(word, Build.VERSION.SDK_INT >= 29, SystemClock::elapsedRealtime)
        private var channel: WifiP2pManager.Channel? = null
        private val todo = ArrayDeque<Do>()
        private var working = false
        private var listening = false

        private val receiver = object : BroadcastReceiver() {
            override fun onReceive(c: Context, i: Intent) {
                if (isInitialStickyBroadcast) return          // old news; begin asks for the group itself
                when (i.action) {
                    WifiP2pManager.WIFI_P2P_STATE_CHANGED_ACTION ->
                        if (i.getIntExtra(WifiP2pManager.EXTRA_WIFI_STATE, 0) == WifiP2pManager.WIFI_P2P_STATE_DISABLED) feed(Event.RadioOff)
                    WifiP2pManager.WIFI_P2P_CONNECTION_CHANGED_ACTION -> {
                        @Suppress("DEPRECATION")
                        val net = IntentCompat.getParcelableExtra(i, WifiP2pManager.EXTRA_NETWORK_INFO, NetworkInfo::class.java)
                        @Suppress("DEPRECATION")
                        if (net?.detailedState == NetworkInfo.DetailedState.FAILED) feed(Event.Failed) else work(listOf(Do.Look))
                    }
                }
            }
        }

        fun begin() = work(logic.start(phone()))
        fun stop() = work(logic.stop())
        private fun feed(e: Event) = work(logic.on(e))

        /** In order, also when doing one thing brings the next event. */
        private fun work(l: List<Do>) {
            todo += l
            show()
            if (working) return
            working = true
            try {
                while (true) {
                    val d = todo.removeFirstOrNull() ?: break
                    if (d is Do.End) end(d.leave) else if (logic.over) continue else if (d is Do.Linked) onLink(d.mine, d.other) else act(d)
                }
            } finally { working = false }
        }

        private fun show() { if (run == null || run === this) { stage = logic.stage; why = logic.why } }

        private fun act(d: Do) {
            try { doIt(d) }
            catch (e: SecurityException) { feed(Event.NotAllowed) }        // the permission was taken back
            catch (e: RuntimeException) { feed(Event.CutOff) }             // some phones throw from inside Android
        }

        private fun doIt(d: Do) {
            if (d is Do.Wait) { ui.postDelayed({ feed(Event.Ring(d.id)) }, this, d.ms); return }
            val m = p2p ?: return
            val c = channel ?: open(m) ?: return feed(Event.CutOff)
            when (d) {
                Do.Look -> look(m, c)
                is Do.Show -> {
                    m.clearLocalServices(c, null)
                    m.addLocalService(c, WifiP2pDnsSdServiceInfo.newInstance(NAME, TYPE, mapOf("w" to d.word, "q" to if (d.quick) "1" else "0")), answer(Task.SHOW))
                }
                Do.Search -> {
                    m.clearServiceRequests(c, null)
                    m.addServiceRequest(c, WifiP2pDnsSdServiceRequest.newInstance(NAME, TYPE), null)       // only the text record, only ours
                    m.discoverServices(c, answer(Task.SEARCH))
                }
                Do.StopSearch -> { m.stopPeerDiscovery(c, null); m.clearServiceRequests(c, null) }
                Do.Hide -> m.clearLocalServices(c, null)
                is Do.Host -> if (Build.VERSION.SDK_INT >= 29) m.createGroup(c, network(d.name, d.pass), answer(Task.HOST, d.turn))
                is Do.Join -> if (Build.VERSION.SDK_INT >= 29) m.connect(c, network(d.name, d.pass), answer(Task.JOIN, d.turn))
                is Do.Dial -> m.connect(c, WifiP2pConfig().apply { deviceAddress = d.address; wps.setup = WpsInfo.PBC; groupOwnerIntent = 0 }, answer(Task.DIAL, d.turn))
                Do.Leave -> { m.cancelConnect(c, null); m.removeGroup(c, null) }
                else -> {}
            }
        }

        private fun open(m: WifiP2pManager): WifiP2pManager.Channel? {
            val c = m.initialize(ctx, ui.looper) { feed(Event.CutOff) } ?: return null
            channel = c
            m.setDnsSdResponseListeners(c, null) { domain, text, from ->
                if (domain.orEmpty().startsWith("$NAME.$TYPE", ignoreCase = true) && text != null && from != null)
                    feed(Event.Seen(text["w"].orEmpty(), from.deviceAddress.orEmpty(), text["q"] == "1"))
            }
            // Only Android itself can send these two.
            val f = IntentFilter(WifiP2pManager.WIFI_P2P_CONNECTION_CHANGED_ACTION).apply { addAction(WifiP2pManager.WIFI_P2P_STATE_CHANGED_ACTION) }
            if (Build.VERSION.SDK_INT >= 33) ctx.registerReceiver(receiver, f, Context.RECEIVER_NOT_EXPORTED) else ctx.registerReceiver(receiver, f)
            listening = true
            return c
        }

        private fun answer(t: Task, turn: Int = 0) = object : WifiP2pManager.ActionListener {
            override fun onSuccess() { if (t == Task.SEARCH) feed(Event.Searching) }
            override fun onFailure(reason: Int) = feed(Event.Refused(t, when (reason) {
                WifiP2pManager.P2P_UNSUPPORTED -> No.UNABLE
                WifiP2pManager.BUSY -> No.BUSY
                else -> No.ERROR
            }, turn))
        }

        private fun look(m: WifiP2pManager, c: WifiP2pManager.Channel) =
            m.requestConnectionInfo(c) { info -> if (!logic.over) runCatching { m.requestGroupInfo(c) { g -> feed(Event.Group(g?.let { net(info, it) })) } }.onFailure { feed(Event.NotAllowed) } }

        private fun end(leave: Boolean) {
            ui.removeCallbacksAndMessages(this)
            if (listening) { listening = false; runCatching { ctx.unregisterReceiver(receiver) } }
            val m = p2p ?: return
            val c = channel ?: return
            // Each on its own: one that fails must not keep the others from happening.
            runCatching { m.setDnsSdResponseListeners(c, null, null) }
            runCatching { m.stopPeerDiscovery(c, null) }
            runCatching { m.clearServiceRequests(c, null) }
            runCatching { m.clearLocalServices(c, null) }
            if (leave) leave(m, c, 4) else ui.postDelayed({ close() }, 1000)
        }

        /** Android refuses to remove a group that is just coming up, so look again whether one is left. */
        private fun leave(m: WifiP2pManager, c: WifiP2pManager.Channel, more: Int) {
            runCatching { m.cancelConnect(c, null) }
            runCatching { m.removeGroup(c, null) }
            ui.postDelayed({
                // A new search cleans up by itself, and its own group must stay.
                if (more == 0 || run != null && run !== this) close()
                else runCatching { m.requestGroupInfo(c) { g -> if (g == null) close() else if (run == null || run === this) leave(m, c, more - 1) else close() } }.onFailure { close() }
            }, 1500)
        }

        private fun close() { runCatching { channel?.close() }; channel = null }
    }

    companion object {
        private const val NAME = "syncpad"          // small letters: some phones change the others
        private const val TYPE = "_syncpad._udp"

        @RequiresApi(29)
        private fun network(name: String, pass: String) = WifiP2pConfig.Builder().setNetworkName(name).setPassphrase(pass).build()

        private fun net(i: WifiP2pInfo?, g: WifiP2pGroup): RadioLogic.Net {
            val owner = i?.groupOwnerAddress?.hostAddress.orEmpty()
            val clients = g.clientList.orEmpty()
            return RadioLogic.Net(
                owner = g.isGroupOwner,
                name = g.networkName.orEmpty(),
                mine = if (g.isGroupOwner) owner else address(g.`interface`),
                ownerIp = owner,
                clients = clients.size,
                other = if (g.isGroupOwner && Build.VERSION.SDK_INT >= 35) clients.singleOrNull()?.ipAddress?.hostAddress else null,
            )
        }

        /** This phone's own address on the link; Android tells only the owner's. "" until it has one. */
        internal var address: (String?) -> String = { name ->
            runCatching { NetworkInterface.getByName(name)?.inetAddresses?.asSequence()?.firstOrNull { it is Inet4Address }?.hostAddress }.getOrNull().orEmpty()
        }
    }
}
