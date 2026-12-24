package dev.syncpad.app.peer

import android.Manifest
import android.app.Application
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.LocationManager
import android.net.NetworkInfo
import android.net.wifi.WifiManager
import android.net.wifi.p2p.WifiP2pConfig
import android.net.wifi.p2p.WifiP2pDevice
import android.net.wifi.p2p.WifiP2pGroup
import android.net.wifi.p2p.WifiP2pInfo
import android.net.wifi.p2p.WifiP2pManager
import android.net.wifi.p2p.nsd.WifiP2pServiceInfo
import android.net.wifi.p2p.nsd.WifiP2pServiceRequest
import android.os.Looper
import dev.syncpad.app.peer.Radio.Stage
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.shadows.ShadowWifiP2pManager
import org.robolectric.util.ReflectionHelpers
import org.robolectric.util.ReflectionHelpers.ClassParameter
import java.net.InetAddress
import java.time.Duration

/** Robolectric's own shadow knows only groups; this one also takes the search, the service and the calls, and writes them down. */
@Implements(WifiP2pManager::class)
class ShadowRadio : ShadowWifiP2pManager() {
    companion object {
        val calls = ArrayList<String>(); val fail = HashMap<String, Int>()
        var text: WifiP2pManager.DnsSdTxtRecordListener? = null
        var config: WifiP2pConfig? = null; var group: WifiP2pGroup? = null; var info = WifiP2pInfo(); var denied = false; var record = ""
        fun clear() { calls.clear(); fail.clear(); text = null; config = null; group = null; info = WifiP2pInfo(); denied = false; record = "" }
        private fun did(what: String, l: WifiP2pManager.ActionListener?) {
            if (denied) throw SecurityException("no")
            calls += what
            android.os.Handler(Looper.getMainLooper()).post { fail[what]?.let { l?.onFailure(it) } ?: l?.onSuccess() }
        }
    }
    @Implementation fun setDnsSdResponseListeners(c: WifiP2pManager.Channel, s: WifiP2pManager.DnsSdServiceResponseListener?, t: WifiP2pManager.DnsSdTxtRecordListener?) { text = t }
    @Implementation fun addLocalService(c: WifiP2pManager.Channel, i: WifiP2pServiceInfo, l: WifiP2pManager.ActionListener?) {
        record = ReflectionHelpers.callInstanceMethod<List<String>>(i, "getSupplicantQueryList").joinToString("\n"); did("show", l) }
    @Implementation fun clearLocalServices(c: WifiP2pManager.Channel, l: WifiP2pManager.ActionListener?) = did("hide", l)
    @Implementation fun addServiceRequest(c: WifiP2pManager.Channel, r: WifiP2pServiceRequest, l: WifiP2pManager.ActionListener?) = did("ask", l)
    @Implementation fun clearServiceRequests(c: WifiP2pManager.Channel, l: WifiP2pManager.ActionListener?) = did("unask", l)
    @Implementation fun discoverServices(c: WifiP2pManager.Channel, l: WifiP2pManager.ActionListener?) = did("search", l)
    @Implementation fun stopPeerDiscovery(c: WifiP2pManager.Channel, l: WifiP2pManager.ActionListener?) = did("quiet", l)
    @Implementation fun connect(c: WifiP2pManager.Channel, w: WifiP2pConfig, l: WifiP2pManager.ActionListener?) { config = w; did("connect", l) }
    @Implementation fun createGroup(c: WifiP2pManager.Channel, w: WifiP2pConfig?, l: WifiP2pManager.ActionListener?) { config = w; did("create", l) }
    @Implementation fun cancelConnect(c: WifiP2pManager.Channel, l: WifiP2pManager.ActionListener?) = did("cancel", l)
    @Implementation override fun removeGroup(c: WifiP2pManager.Channel, l: WifiP2pManager.ActionListener?) { did("remove", l); if ("remove" !in fail) group = null }
    @Implementation fun requestConnectionInfo(c: WifiP2pManager.Channel, l: WifiP2pManager.ConnectionInfoListener) = l.onConnectionInfoAvailable(info)
    @Implementation override fun requestGroupInfo(c: WifiP2pManager.Channel, l: WifiP2pManager.GroupInfoListener) = l.onGroupInfoAvailable(group)
}

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], shadows = [ShadowRadio::class], application = Application::class)
class WifiDirectTest {
    private val app = RuntimeEnvironment.getApplication()
    private val links = ArrayList<Pair<String, String?>>()
    private val radio by lazy { WifiDirect(app).also { it.onLink = { a, b -> links += a to b } } }
    private val own = WifiDirect.address
    private val calls get() = ShadowRadio.calls

    @Before fun ready() {
        ShadowRadio.clear()
        shadowOf(app.packageManager).setSystemFeature(PackageManager.FEATURE_WIFI_DIRECT, true)
        shadowOf(app).grantPermissions(Manifest.permission.NEARBY_WIFI_DEVICES, Manifest.permission.ACCESS_FINE_LOCATION)
        wifi(true); location(true)
        WifiDirect.address = { "192.168.49.23" }
    }
    @After fun away() { radio.stop(); pass(10_000); WifiDirect.address = own }

    private fun wifi(on: Boolean) { @Suppress("DEPRECATION") (app.getSystemService(Context.WIFI_SERVICE) as WifiManager).isWifiEnabled = on }
    private fun location(on: Boolean) = shadowOf(app.getSystemService(Context.LOCATION_SERVICE) as LocationManager).setLocationEnabled(on)
    private fun idle() = shadowOf(Looper.getMainLooper()).idle()
    private fun pass(ms: Long) = shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(ms))
    private fun start() { radio.start("nobody's business"); idle() }
    private fun listeners() = shadowOf(app).registeredReceivers.count { it.intentFilter.hasAction(WifiP2pManager.WIFI_P2P_CONNECTION_CHANGED_ACTION) }
    private fun saw(word: String, quick: String? = "1") {
        val d = WifiP2pDevice().apply { deviceAddress = "02:00:00:00:00:05"; deviceName = "A Phone" }
        ShadowRadio.text!!.onDnsSdTxtRecordAvailable("syncpad._syncpad._udp.local.", mapOf("w" to word, "q" to quick), d); idle()
    }
    private fun group(owner: Boolean, clients: Int = 1, name: String = "x") {
        ShadowRadio.info = WifiP2pInfo().apply { groupFormed = true; isGroupOwner = owner; groupOwnerAddress = InetAddress.getByAddress(byteArrayOf(192.toByte(), 168.toByte(), 49, 1)) }
        ShadowRadio.group = WifiP2pGroup().also { g ->
            ReflectionHelpers.callInstanceMethod<Any?>(g, "setIsGroupOwner", ClassParameter.from(Boolean::class.javaPrimitiveType, owner))
            ReflectionHelpers.callInstanceMethod<Any?>(g, "setNetworkName", ClassParameter.from(String::class.java, name))
            ReflectionHelpers.callInstanceMethod<Any?>(g, "setInterface", ClassParameter.from(String::class.java, "p2p-wlan0-0"))
            repeat(clients) { n -> ReflectionHelpers.callInstanceMethod<Any?>(g, "addClient", ClassParameter.from(WifiP2pDevice::class.java, WifiP2pDevice().apply { deviceAddress = "02:00:00:00:00:0$n" })) }
        }
    }
    private fun changed(state: NetworkInfo.DetailedState = NetworkInfo.DetailedState.CONNECTED) {
        val n = org.robolectric.shadows.ShadowNetworkInfo.newInstance(state, 13, 0, true, NetworkInfo.State.UNKNOWN)
        app.sendBroadcast(Intent(WifiP2pManager.WIFI_P2P_CONNECTION_CHANGED_ACTION).putExtra(WifiP2pManager.EXTRA_NETWORK_INFO, n)); idle()
    }
    private fun cleaned() { assertEquals(0, listeners()); assertNull(ShadowRadio.text); assertTrue(calls.takeLast(6).containsAll(listOf("quiet", "unask", "hide"))) }

    @Test fun saysWhatIsMissing() {
        wifi(false); start(); assertEquals(Stage.FAILED, radio.stage); assertEquals(RadioLogic.WIFI_OFF, radio.why); assertTrue(calls.isEmpty())
        wifi(true); shadowOf(app).denyPermissions(Manifest.permission.NEARBY_WIFI_DEVICES)
        assertEquals(listOf(Manifest.permission.NEARBY_WIFI_DEVICES), radio.missing())
        start(); assertEquals(RadioLogic.ALLOW, radio.why)
        shadowOf(app.packageManager).setSystemFeature(PackageManager.FEATURE_WIFI_DIRECT, false)
        assertFalse(radio.possible); start(); assertEquals(RadioLogic.UNABLE, radio.why); assertEquals(0, listeners())
        radio.stop(); assertEquals(Stage.OFF, radio.stage); assertEquals("", radio.why)
    }

    @Test @Config(sdk = [30]) fun olderAndroidNeedsLocation() {
        shadowOf(app).denyPermissions(Manifest.permission.ACCESS_FINE_LOCATION)
        assertEquals(listOf(Manifest.permission.ACCESS_FINE_LOCATION), radio.missing()); start(); assertEquals(RadioLogic.ALLOW_OLD, radio.why)
        shadowOf(app).grantPermissions(Manifest.permission.ACCESS_FINE_LOCATION); location(false)
        assertTrue(radio.missing().isEmpty()); start(); assertEquals(RadioLogic.LOCATION_OFF, radio.why)
        location(true); start(); assertEquals(radio.why, Stage.SEARCHING, radio.stage)
    }

    @Test fun asOwner() {
        start(); assertEquals(Stage.SEARCHING, radio.stage); assertEquals(1, listeners())
        assertTrue(calls.containsAll(listOf("show", "ask", "search")))
        assertFalse(ShadowRadio.record.contains("nobody", true)); radio.start("again"); idle(); assertEquals(1, listeners())
        saw("f".repeat(16)); pass(3000); assertEquals(Stage.CONNECTING, radio.stage); assertEquals("create", calls.last())
        assertTrue(RadioLogic.mine(ShadowRadio.config!!.networkName!!)); assertEquals(24, ShadowRadio.config!!.passphrase!!.length)
        group(true, 0); changed(); assertEquals(Stage.CONNECTING, radio.stage)
        group(true); changed(); assertEquals(Stage.ON, radio.stage); assertEquals(listOf("192.168.49.1" to null), links)
        assertEquals("hide", calls.last())
        group(true, 0); changed(); assertEquals(Stage.FAILED, radio.stage); assertEquals(RadioLogic.GONE, radio.why); cleaned(); assertTrue("remove" in calls)
        // And once more on the same object, after a failure.
        pass(10_000); ShadowRadio.info = WifiP2pInfo(); start(); assertEquals(Stage.SEARCHING, radio.stage); assertEquals(1, listeners())
    }

    @Test fun asClient() {
        start(); saw("0".repeat(16)); pass(3000); assertEquals("connect", calls.last()); assertTrue(RadioLogic.mine(ShadowRadio.config!!.networkName!!))
        changed(NetworkInfo.DetailedState.FAILED); assertEquals(Stage.SEARCHING, radio.stage); assertTrue("cancel" in calls)
        saw("0".repeat(16)); pass(5000); assertEquals(2, calls.count { it == "connect" })
        group(false); changed(); assertEquals(listOf<Pair<String, String?>>("192.168.49.23" to "192.168.49.1"), links); assertEquals(Stage.ON, radio.stage)
        radio.stop(); assertEquals(Stage.OFF, radio.stage); cleaned(); assertTrue("remove" in calls)
    }

    @Test fun callsAnOlderPhone() {
        start(); saw("0".repeat(16), "0"); pass(3000); assertEquals("02:00:00:00:00:05", ShadowRadio.config!!.deviceAddress); assertEquals(0, ShadowRadio.config!!.groupOwnerIntent)
        assertEquals(RadioLogic.ASKED_THERE, radio.why); assertEquals("", ShadowRadio.config!!.networkName.orEmpty())
        // The broadcast is missed; it looks by itself.
        group(false); pass(3000); assertEquals(Stage.ON, radio.stage)
    }

    @Test @Config(sdk = [35]) fun theOwnerLearnsTheOthersAddress() {
        start(); saw("f".repeat(16)); pass(3000); group(true); changed(); assertNull(links.last().second)
        val c = ShadowRadio.group!!.clientList.first()
        ReflectionHelpers.setField(c, "mIpAddress", InetAddress.getByAddress(byteArrayOf(192.toByte(), 168.toByte(), 49, 77)))
        changed(); assertEquals("192.168.49.1" to "192.168.49.77", links.last()); assertEquals(2, links.size)
    }

    @Test fun aGroupOfSomebodyElseStays() {
        group(true, name = "DIRECT-ab-Printer"); start(); pass(10_000)
        assertEquals(RadioLogic.TAKEN, radio.why); assertFalse("remove" in calls); assertFalse("cancel" in calls); assertNotNull(ShadowRadio.group); cleaned()
    }

    @Test fun refusedAndCutOff() {
        ShadowRadio.denied = true; start(); idle(); assertEquals(RadioLogic.NOT_ALLOWED, radio.why); assertEquals(0, listeners()); ShadowRadio.denied = false
        ShadowRadio.fail["search"] = WifiP2pManager.P2P_UNSUPPORTED; start(); assertEquals(RadioLogic.UNABLE, radio.why)
        ShadowRadio.fail["search"] = WifiP2pManager.BUSY; start(); pass(60_000); assertEquals(RadioLogic.BUSY, radio.why); ShadowRadio.fail.clear()
        start(); app.sendBroadcast(Intent(WifiP2pManager.WIFI_P2P_STATE_CHANGED_ACTION).putExtra(WifiP2pManager.EXTRA_WIFI_STATE, WifiP2pManager.WIFI_P2P_STATE_DISABLED)); idle()
        assertEquals(RadioLogic.RADIO_OFF, radio.why); assertEquals(0, listeners())
    }

    /** Android does not remove a group that is just coming up: it is tried again until none is left. */
    @Test fun stoppedWhileTheGroupComesUp() {
        start(); saw("f".repeat(16)); pass(3000); ShadowRadio.fail["remove"] = WifiP2pManager.BUSY
        radio.stop(); idle(); group(true, 0); pass(2000); assertNotNull(ShadowRadio.group)
        ShadowRadio.fail.clear(); pass(2000); assertNull(ShadowRadio.group); val n = calls.size
        pass(60_000); assertEquals(n, calls.size); assertEquals(Stage.OFF, radio.stage)
    }

    @Test fun nobodyThere() {
        start(); pass(121_000); assertEquals(Stage.FAILED, radio.stage); assertEquals(RadioLogic.NOBODY, radio.why); cleaned(); val n = calls.size
        pass(600_000); assertEquals(n, calls.size)
    }

    /** The real manifest: from Android 13 on "never for location"; the location permissions end with Android 12. */
    @Test @Config(sdk = [30]) fun permissionsOnOlderAndroid() = assertEquals(true, asked().containsAll(listOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.CHANGE_WIFI_STATE)))
    @Test fun permissionsInTheManifest() {
        assertTrue(asked().containsAll(listOf(Manifest.permission.NEARBY_WIFI_DEVICES, Manifest.permission.CHANGE_WIFI_STATE, Manifest.permission.ACCESS_WIFI_STATE)))
        @Suppress("DEPRECATION") val p = app.packageManager.getPackageInfo(app.packageName, PackageManager.GET_PERMISSIONS)
        val i = p.requestedPermissions!!.indexOf(Manifest.permission.NEARBY_WIFI_DEVICES)
        assertTrue(p.requestedPermissionsFlags!![i] and android.content.pm.PackageInfo.REQUESTED_PERMISSION_NEVER_FOR_LOCATION != 0)
    }
    @Suppress("DEPRECATION") private fun asked() = app.packageManager.getPackageInfo(app.packageName, PackageManager.GET_PERMISSIONS).requestedPermissions!!.toList()
}
