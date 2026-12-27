package dev.syncpad.app

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.content.pm.Signature
import android.os.Build
import android.os.Handler
import android.os.Looper
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/**
 * Installs a new version of this app from its GitHub release, from inside the app.
 *
 * The APK is downloaded, checked against the release's SHA256SUMS.txt, and handed to
 * Android's own installer as an update of this app. Android keeps all of SyncPad's data
 * (paired laptops, keys, settings), and only accepts the file if it is signed with the
 * same key as the installed app. The first time, Android asks to let SyncPad install apps
 * and may ask to confirm; from Android 12 on, later updates by the app that installed
 * itself need no tap at all.
 *
 * The add-on "SyncPad Control" is downloaded, checked and installed the same way (control/AddonControl.kt).
 */
object SelfUpdate {
    /** Blocking. Reports progress 0..1; returns the verified file, or throws with a reason a person can read. */
    fun download(file: File, apkUrl: String, sumsUrl: String, name: String = "SyncPad.apk", progress: (Float) -> Unit): File {
        var want: String? = null
        patiently({ 0L }) {
            want = get(sumsUrl).inputStream.use { it.readBytes() }.toString(Charsets.UTF_8).lines()
                .firstOrNull { it.trim().endsWith("  $name") }?.substringBefore(' ')?.lowercase()
        }
        if (want == null) throw java.io.IOException("The release has no checksum for the app")
        file.delete()                                       // whatever was there is not known to be a beginning of this one
        patiently({ file.length() }) { piece(file, apkUrl, progress) }
        val md = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { ins -> val buf = ByteArray(1 shl 16); while (true) { val n = ins.read(buf); if (n < 0) break; md.update(buf, 0, n) } }
        val got = md.digest().joinToString("") { "%02x".format(it) }
        if (got != want) { file.delete(); throw java.io.IOException("The download did not match its checksum, so it was not installed") }
        return file
    }

    /** Between tries that brought nothing, in milliseconds; after the last one it has failed. */
    internal var pauses = longArrayOf(1000, 2000, 4000, 8000, 15000)

    /** Again until it works: a connection that breaks is no reason to give up. Only tries after which [done] is no further count. */
    private fun patiently(done: () -> Long, work: () -> Unit) {
        var fails = 0
        while (true) {
            val before = done()
            try { return work() } catch (e: java.io.IOException) {
                if (done() - before > 65536) fails = 0 else fails++
                if (fails > pauses.size || e is Refused) throw e
                Thread.sleep(pauses[maxOf(0, fails - 1)])
            }
        }
    }

    /** One connection: goes on behind what is there. */
    private fun piece(file: File, url: String, progress: (Float) -> Unit) {
        val have = file.length()
        val c = get(url, have)
        val on = c.responseCode == 206 && c.getHeaderField("Content-Range").orEmpty().startsWith("bytes $have-")
        var done = if (on) have else 0L                     // else it sends everything again
        val total = if (c.contentLengthLong > 0) done + c.contentLengthLong else -1L
        c.inputStream.use { ins ->
            java.io.FileOutputStream(file, on).use { out ->
                val buf = ByteArray(1 shl 16)
                while (true) {
                    val n = ins.read(buf)
                    if (n < 0) break
                    out.write(buf, 0, n); done += n
                    if (total > 0) progress(done.toFloat() / total)
                }
            }
        }
        if (total > 0 && done < total) throw java.io.IOException("The connection broke")
    }

    /** The server says no, and would again. */
    private class Refused(code: Int) : java.io.IOException("Download failed ($code)")

    private fun get(url: String, from: Long = 0): HttpURLConnection = (URL(url).openConnection() as HttpURLConnection).apply {
        connectTimeout = 6_000; readTimeout = 20_000          // short: Android then tries the next of the addresses behind the name
        instanceFollowRedirects = true
        setRequestProperty("User-Agent", "SyncPad")
        setRequestProperty("Accept-Encoding", "identity")
        if (from > 0) setRequestProperty("Range", "bytes=$from-")
        val code = responseCode
        if (code in 200..299) return@apply
        disconnect()
        throw if (code in setOf(401, 403, 404, 410, 451)) Refused(code) else java.io.IOException("Download failed ($code)")
    }

    /** Whether the file is app [pkg], signed with the key SyncPad itself is signed with. */
    fun ours(ctx: Context, apk: File, pkg: String): Boolean = runCatching {
        val pm = ctx.packageManager
        val mine = keys(pm.getPackageInfo(ctx.packageName, PackageManager.GET_SIGNING_CERTIFICATES))
        @Suppress("DEPRECATION")          // Android 9 leaves out the new kind of answer for files
        val info = pm.getPackageArchiveInfo(apk.path, PackageManager.GET_SIGNING_CERTIFICATES)?.takeIf { it.signingInfo != null }
            ?: pm.getPackageArchiveInfo(apk.path, PackageManager.GET_SIGNATURES)
        info?.packageName == pkg && mine.isNotEmpty() && keys(info) == mine
    }.getOrDefault(false)

    @Suppress("DEPRECATION")
    private fun keys(i: PackageInfo): Set<Signature> = (i.signingInfo?.apkContentsSigners ?: i.signatures).orEmpty().toSet()

    /** Told how installing the add-on went: Android's status and message. */
    @Volatile var onAddon: ((Int, String) -> Unit)? = null

    /** Hands the file to Android's installer, for this app or for app [pkg]. The answer arrives in [Done]. */
    fun install(ctx: Context, apk: File, pkg: String = ctx.packageName) {
        val self = pkg == ctx.packageName
        val pi = ctx.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(pkg)
            setSize(apk.length())
            if (Build.VERSION.SDK_INT >= 31) setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
            if (Build.VERSION.SDK_INT >= 34) setRequestUpdateOwnership(true)
            // Said as it is: Android may then restrict the add-on's accessibility setting until the person allows it.
            if (!self && Build.VERSION.SDK_INT >= 33) setPackageSource(PackageInstaller.PACKAGE_SOURCE_DOWNLOADED_FILE)
        }
        val id = pi.createSession(params)
        pi.openSession(id).use { s ->
            s.openWrite("app.apk", 0, apk.length()).use { out -> apk.inputStream().use { it.copyTo(out) }; s.fsync(out) }
            val flags = PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
            val done = PendingIntent.getBroadcast(ctx, id, Intent(ctx, Done::class.java).setPackage(ctx.packageName).putExtra("addon", !self), flags)
            s.commit(done.intentSender)
        }
    }

    /** Android's answer: ask the person when it must, or say why it did not work. */
    class Done : BroadcastReceiver() {
        override fun onReceive(ctx: Context, intent: Intent) {
            val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
            if (status != PackageInstaller.STATUS_PENDING_USER_ACTION && intent.getBooleanExtra("addon", false)) {
                onAddon?.invoke(status, intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE).orEmpty())
                return
            }
            val hub = (ctx.applicationContext as App).hub
            when (status) {
                PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                    @Suppress("DEPRECATION")
                    val confirm = intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT) ?: return
                    ctx.startActivity(confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                }
                PackageInstaller.STATUS_SUCCESS -> Unit          // Android restarts the app as the new version
                else -> {
                    val why = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE).orEmpty()
                    Handler(Looper.getMainLooper()).post { hub.updateFailed(if (why.isBlank()) "The update was not installed" else "The update was not installed: $why") }
                }
            }
        }
    }
}
