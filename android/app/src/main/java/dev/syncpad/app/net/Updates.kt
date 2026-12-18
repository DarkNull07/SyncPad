package dev.syncpad.app.net

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/** The newest SyncPad on GitHub, compared with this one. Pure JVM. */
object Updates {
    const val SITE = "https://syncpad-dark.vercel.app"
    private const val LATEST = "https://api.github.com/repos/DarkNull07/SyncPad/releases/latest"

    fun parse(v: String): List<Int>? = v.trim().removePrefix("v").split('.').take(3).map { it.toIntOrNull() ?: return null }.takeIf { it.isNotEmpty() }

    fun newer(latest: String, current: String): Boolean {
        val a = parse(latest) ?: return false
        val b = parse(current) ?: return false
        for (i in 0 until maxOf(a.size, b.size)) {
            val x = a.getOrElse(i) { 0 }
            val y = b.getOrElse(i) { 0 }
            if (x != y) return x > y
        }
        return false
    }

    /** A newer release: its version and where its app and checksums are. */
    data class Release(val version: String, val apk: String?, val sums: String?)

    /** The latest release, or null. Blocking. */
    fun release(current: String): Release? = runCatching {
        val c = URL(LATEST).openConnection() as HttpURLConnection
        c.connectTimeout = 8000
        c.readTimeout = 8000
        c.setRequestProperty("User-Agent", "SyncPad/$current")
        c.setRequestProperty("Accept", "application/vnd.github+json")
        val o = c.inputStream.use { JSONObject(it.reader().readText()) }
        if (o.optBoolean("draft") || o.optBoolean("prerelease")) return@runCatching null
        val assets = o.optJSONArray("assets")
        val url = { name: String -> (0 until (assets?.length() ?: 0)).map { assets!!.getJSONObject(it) }.firstOrNull { it.optString("name") == name }?.optString("browser_download_url") }
        Release(o.optString("tag_name").removePrefix("v").ifEmpty { return@runCatching null }, url("SyncPad.apk"), url("SHA256SUMS.txt"))
    }.getOrNull()

    /** The latest release's version, or null. Blocking. */
    fun latest(current: String): String? = runCatching {
        val c = URL(LATEST).openConnection() as HttpURLConnection
        c.connectTimeout = 8000
        c.readTimeout = 8000
        c.setRequestProperty("User-Agent", "SyncPad/$current")
        c.setRequestProperty("Accept", "application/vnd.github+json")
        c.inputStream.use { JSONObject(it.reader().readText()) }.let { o ->
            if (o.optBoolean("draft") || o.optBoolean("prerelease")) null else o.optString("tag_name").removePrefix("v").ifEmpty { null }
        }
    }.getOrNull()
}
