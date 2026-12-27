package dev.syncpad.app.net

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/** The newest SyncPad on GitHub, compared with this one. Pure JVM. */
object Updates {
    const val SITE = "https://syncpad-dark.vercel.app"
    private const val BASE = "https://github.com/DarkNull07/SyncPad/releases/"
    private const val PAGE = BASE + "latest"
    private const val API = "https://api.github.com/repos/DarkNull07/SyncPad/releases/latest"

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

    /** The version at the end of where [PAGE] leads, or null when it leads anywhere else, such as to a hotel's sign-in page. */
    fun named(location: String?): String? = Regex(Regex.escape(BASE) + "tag/v?(\\d+(?:\\.\\d+){1,3})").matchEntire(location.orEmpty())?.groupValues?.get(1)

    /**
     * The latest release, or null. Blocking. An address shares its 60 questions an hour to GitHub's API with everybody
     * behind it, so the ordinary page is asked first: where it leads names the version.
     */
    fun release(current: String): Release? = page(current) ?: page(current) ?: api(current)      // one connection may simply not come about

    private fun open(url: String, current: String) = (URL(url).openConnection() as HttpURLConnection).apply {
        connectTimeout = 8000
        readTimeout = 8000
        setRequestProperty("User-Agent", "SyncPad/$current")
    }

    internal fun page(current: String): Release? = runCatching {
        val c = open(PAGE, current)
        c.instanceFollowRedirects = false
        c.requestMethod = "HEAD"
        val v = try { c.responseCode; named(c.getHeaderField("Location")) } finally { c.disconnect() }
        v?.let { Release(it, "${BASE}download/v$it/SyncPad.apk", "${BASE}download/v$it/SHA256SUMS.txt") }
    }.getOrNull()

    private fun api(current: String): Release? = runCatching {
        val c = open(API, current)
        c.setRequestProperty("Accept", "application/vnd.github+json")
        val o = c.inputStream.use { JSONObject(it.reader().readText()) }
        if (o.optBoolean("draft") || o.optBoolean("prerelease")) return@runCatching null
        val assets = o.optJSONArray("assets")
        val url = { name: String -> (0 until (assets?.length() ?: 0)).map { assets!!.getJSONObject(it) }.firstOrNull { it.optString("name") == name }?.optString("browser_download_url") }
        Release(o.optString("tag_name").removePrefix("v").ifEmpty { return@runCatching null }, url("SyncPad.apk"), url("SHA256SUMS.txt"))
    }.getOrNull()
}
