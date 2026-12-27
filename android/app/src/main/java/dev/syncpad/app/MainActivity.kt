package dev.syncpad.app

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.ActivityInfo
import android.media.projection.MediaProjectionConfig
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.VibrationEffect
import android.os.Vibrator
import android.view.KeyEvent
import android.view.WindowManager
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.IntentCompat
import androidx.core.content.pm.ShortcutManagerCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import dev.syncpad.app.net.Laptop
import dev.syncpad.app.peer.PeerCodes
import dev.syncpad.app.peer.Phones
import dev.syncpad.app.ui.Root
import dev.syncpad.app.ui.Shell

class MainActivity : FragmentActivity(), Shell {
    override val hub: Hub by lazy { (application as App).hub }

    @Suppress("DEPRECATION")
    private val vibrator by lazy { getSystemService(Context.VIBRATOR_SERVICE) as Vibrator }

    private val scanner = registerForActivityResult(ScanContract()) { r ->
        hub.scanned(r.contents ?: return@registerForActivityResult)
    }
    private val btPermission = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { r ->
        if (r.values.all { it }) enableBluetooth() else hub.notice = "Bluetooth needs the Nearby devices permission"
    }
    private val btOn = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { if (it.resultCode == RESULT_OK) hub.hidLink.start() }
    private val visible = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {}

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val bars = SystemBarStyle.dark(0)
        enableEdgeToEdge(bars, bars)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        hub.shellForUpdate = this
        hub.care.faced()
        setContent { Root(this) }
        if (savedInstanceState == null) incoming(intent)
    }

    override fun allowInstalls() {
        runCatching { startActivity(Intent(android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, android.net.Uri.parse("package:$packageName"))) }
    }

    override fun confirm(reason: String, then: () -> Unit) {
        val who = if (Build.VERSION.SDK_INT >= 30) BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL
            else BiometricManager.Authenticators.BIOMETRIC_WEAK or BiometricManager.Authenticators.DEVICE_CREDENTIAL
        if (BiometricManager.from(this).canAuthenticate(who) != BiometricManager.BIOMETRIC_SUCCESS) {
            hub.notice = "Set a screen lock on this phone first"
            return
        }
        val prompt = BiometricPrompt(this, ContextCompat.getMainExecutor(this), object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) = then()
        })
        prompt.authenticate(BiometricPrompt.PromptInfo.Builder().setTitle(reason).setAllowedAuthenticators(who).build())
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        incoming(intent)
    }

    private fun incoming(i: Intent) {
        when (i.action) {
            // Any app can open this link, so it only ever asks.
            Intent.ACTION_VIEW -> i.dataString?.let { s -> if (hub.codes.link(s)) return; (PeerCodes.read(s) as? PeerCodes.Read.Phone)?.let { hub.phones.pairing.offered(it.code) } ?: run { hub.pendingPair = Laptop.parse(s) } }
            dev.syncpad.app.notes.PhoneNotes.OPEN -> hub.notes.wantsPage = true
            Phones.OPEN -> { hub.phones.byShareId(i.getStringExtra(Phones.PHONE))?.let { hub.phones.picked = it.id }; hub.phones.wanted = true }
            Intent.ACTION_SEND -> if (forPhone(i)) toPhone(i) else {
                val u = IntentCompat.getParcelableExtra(i, Intent.EXTRA_STREAM, Uri::class.java)
                if (u != null) share(listOf(u)) else i.getStringExtra(Intent.EXTRA_TEXT)?.let { t ->
                    hub.link.json(org.json.JSONObject().put("t", "clip").put("s", t.take(12_000)))
                    hub.notice = if (hub.connected) "Copied to the laptop" else "Laptop not connected"
                }
            }
            Intent.ACTION_SEND_MULTIPLE -> if (forPhone(i)) toPhone(i) else share(IntentCompat.getParcelableArrayListExtra(i, Intent.EXTRA_STREAM, Uri::class.java).orEmpty())
        }
    }

    /** "Send to another phone" in Android's share sheet is a second name for this activity (see the manifest). */
    private fun forPhone(i: Intent) = i.component?.className == "dev.syncpad.app.ToPhone" || i.hasExtra(ShortcutManagerCompat.EXTRA_SHORTCUT_ID)

    private fun toPhone(i: Intent) {
        val uris = if (i.action == Intent.ACTION_SEND) listOfNotNull(IntentCompat.getParcelableExtra(i, Intent.EXTRA_STREAM, Uri::class.java))
            else IntentCompat.getParcelableArrayListExtra(i, Intent.EXTRA_STREAM, Uri::class.java).orEmpty()
        val ok = shareable(uris)
        val text = i.getStringExtra(Intent.EXTRA_TEXT)?.takeIf { uris.isEmpty() && it.isNotEmpty() }
        if (ok.isEmpty() && text == null) return
        val what = dev.syncpad.app.p2p.P2p.Pending(ok, text)
        // One of the paired phones was tapped in the share sheet itself. Otherwise the page asks which.
        val to = hub.phones.byShareId(i.getStringExtra(ShortcutManagerCompat.EXTRA_SHORTCUT_ID))
        if (to == null) hub.p2p.pending = what else { hub.phones.send(to, what); hub.phones.wanted = true; hub.notice = "Sending to ${to.name}" }
    }

    /** Only content a real app shared: never a path into this app's own private files. */
    private fun shareable(uris: List<Uri>) = uris.filter { it.scheme == "content" && it.authority?.startsWith(packageName) != true }

    private fun share(uris: List<Uri>) {
        val ok = shareable(uris)
        if (ok.isNotEmpty()) { hub.upload(ok); hub.notice = "Sending to the laptop" }
    }

    override fun onStart() { super.onStart(); hub.foreground() }
    override fun onStop() { super.onStop(); hub.background() }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) hub.offerClip() else hub.releaseHeld()
    }

    override fun dispatchTouchEvent(e: android.view.MotionEvent): Boolean {
        when (e.actionMasked) {
            android.view.MotionEvent.ACTION_DOWN -> hub.care.touch(true)
            android.view.MotionEvent.ACTION_UP, android.view.MotionEvent.ACTION_CANCEL -> hub.care.touch(false)
        }
        return super.dispatchTouchEvent(e)
    }

    override fun stayOn(on: Boolean) { if (on) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) }

    override fun dim(on: Boolean) {
        // Never brighter than it is: at night the screen may be darker than this already.
        val now = runCatching { android.provider.Settings.System.getInt(contentResolver, android.provider.Settings.System.SCREEN_BRIGHTNESS) }.getOrDefault(255)
        val to = if (on && now > 20) .04f else WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE
        window.attributes = window.attributes.apply { screenBrightness = to }
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        hub.care.pulse()
        val k = when (event.keyCode) { KeyEvent.KEYCODE_VOLUME_UP -> "vol_up"; KeyEvent.KEYCODE_VOLUME_DOWN -> "vol_down"; else -> null }
        if (k == null || !hub.volumeKeys || !hub.connected) return super.dispatchKeyEvent(event)
        if (event.action == KeyEvent.ACTION_DOWN) hub.combo(k)
        return true
    }

    // ---- Shell
    override fun haptic(ms: Int) {
        if (hub.haptics) runCatching { vibrator.vibrate(VibrationEffect.createOneShot(ms.toLong(), VibrationEffect.DEFAULT_AMPLITUDE)) }
    }

    override fun scan() = scan("Point at the code in the SyncPad window")
    override fun scanPhone() = scan("Point at the code on the other phone")
    override fun scanCode() = scan("Point at the code on the other device")
    private fun scan(prompt: String) = scanner.launch(ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE).setBeepEnabled(false)
        .setOrientationLocked(false).setPrompt(prompt))

    private var allowed: ((Boolean) -> Unit)? = null
    private val permissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { r -> allowed?.invoke(r.values.all { it }); allowed = null }

    override fun allow(needed: List<String>, then: (Boolean) -> Unit) {
        val missing = needed.filter { checkSelfPermission(it) != android.content.pm.PackageManager.PERMISSION_GRANTED }
        if (missing.isEmpty()) return then(true)
        allowed = then
        permissions.launch(missing.toTypedArray())
    }

    override fun paste() {
        val text = (getSystemService(CLIPBOARD_SERVICE) as ClipboardManager).primaryClip?.getItemAt(0)?.coerceToText(this)?.toString().orEmpty()
        val l = Laptop.parse(text)
        if (l == null) hub.notice = "Copy the link from the laptop first" else hub.pair(l)
    }

    override fun landscape(on: Boolean) {
        requestedOrientation = if (on) ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE else ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
    }

    override fun immersive(on: Boolean) {
        val bars = WindowCompat.getInsetsController(window, window.decorView)
        bars.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        if (on) bars.hide(WindowInsetsCompat.Type.systemBars()) else bars.show(WindowInsetsCompat.Type.systemBars())
    }

    // ---- sharing the screen
    private val askNotes = registerForActivityResult(ActivityResultContracts.RequestPermission()) { screenDialog() }       // works without, only less visible
    private val screenAnswer = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { hub.mirror.answered(it.resultCode, it.data) }

    override fun askScreen() {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED)
            askNotes.launch(Manifest.permission.POST_NOTIFICATIONS)
        else screenDialog()
    }

    private fun screenDialog() {
        if (hub.mirror.stage != dev.syncpad.app.mirror.Mirror.Stage.ASKING) return hub.mirror.answered(RESULT_CANCELED, null)
        val m = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        // The whole screen: with a single app the laptop could not control the phone.
        val ask = if (Build.VERSION.SDK_INT >= 34) m.createScreenCaptureIntent(MediaProjectionConfig.createConfigForDefaultDisplay()) else m.createScreenCaptureIntent()
        runCatching { screenAnswer.launch(ask) }.onFailure { hub.mirror.answered(RESULT_CANCELED, null) }
    }

    private var soundAsked = 0L
    private val soundAnswer = registerForActivityResult(ActivityResultContracts.RequestPermission()) { yes ->
        hub.mirror.soundAnswered()
        // Answered before anyone could: Android does not ask any more, and only its own page can change that.
        if (!yes && android.os.SystemClock.elapsedRealtime() - soundAsked < 400) {
            hub.notice = "In Permissions, Microphone, choose Allow only while using the app"
            runCatching { startActivity(Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))) }
        }
    }

    override fun askSound() { soundAsked = android.os.SystemClock.elapsedRealtime(); soundAnswer.launch(Manifest.permission.RECORD_AUDIO) }

    override fun installAddon() {
        if (!hub.addon.mayInstall) { hub.notice = "Allow SyncPad to install apps, then tap Get it again"; return allowInstalls() }
        hub.addon.install { why -> hub.notice = why ?: "SyncPad Control is installed. Now switch it on" }
    }

    override fun openAddonSettings() { if (!hub.addon.openSetup(this)) hub.addon.openSettings(this) }

    /** Android's list of battery exceptions, or App info, which every phone has. */
    override fun openBatterySettings() {
        runCatching { startActivity(Intent(android.provider.Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
            .onFailure { runCatching { startActivity(Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))) } }
    }

    private val storage = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {}

    override fun allowNotes() {
        dev.syncpad.app.notes.NoteListener.enable(this, true)          // Android lists it only then
        val all = Intent(android.provider.Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
        val own = if (Build.VERSION.SDK_INT >= 30) Intent(android.provider.Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS)
            .putExtra(android.provider.Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME, android.content.ComponentName(this, dev.syncpad.app.notes.NoteListener::class.java).flattenToString()) else all
        runCatching { startActivity(own) }.onFailure { runCatching { startActivity(all) } }
    }

    override fun allowFiles() {
        if (Build.VERSION.SDK_INT < 30) return storage.launch(arrayOf(Manifest.permission.READ_EXTERNAL_STORAGE, Manifest.permission.WRITE_EXTERNAL_STORAGE))
        runCatching {
            startActivity(Intent(android.provider.Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:$packageName")))
        }.onFailure { runCatching { startActivity(Intent(android.provider.Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION)) } }
    }

    private fun permitted(): Boolean {
        if (Build.VERSION.SDK_INT < 31) return true
        val need = arrayOf(Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.BLUETOOTH_ADVERTISE)
        if (need.all { checkSelfPermission(it) == android.content.pm.PackageManager.PERMISSION_GRANTED }) return true
        btPermission.launch(need)
        return false
    }

    override fun enableBluetooth() {
        hub.hidOn = true
        if (!permitted()) return
        val a = (getSystemService(BLUETOOTH_SERVICE) as? android.bluetooth.BluetoothManager)?.adapter
        if (a != null && !a.isEnabled) btOn.launch(Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE)) else hub.hidLink.start()
    }

    @SuppressLint("MissingPermission")
    override fun discoverable() {
        if (permitted()) visible.launch(Intent(BluetoothAdapter.ACTION_REQUEST_DISCOVERABLE).putExtra(BluetoothAdapter.EXTRA_DISCOVERABLE_DURATION, 180))
    }
}
