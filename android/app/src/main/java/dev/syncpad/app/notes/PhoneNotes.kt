package dev.syncpad.app.notes

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ContentUris
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.database.ContentObserver
import android.graphics.Bitmap
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.service.notification.StatusBarNotification
import android.util.Base64
import android.util.Size
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.RemoteInput
import androidx.core.graphics.drawable.toBitmap
import dev.syncpad.app.Hub
import dev.syncpad.app.MainActivity
import dev.syncpad.app.R
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.security.MessageDigest

/** One notification as the laptop gets it, and what its buttons do here. */
class Told(val app: String, val pkg: String, val title: String, val text: String, val kind: String, val at: Long, val lines: List<Pair<String, String>>, val acts: List<Act>, val reply: Notification.Action?) {
    class Act(val title: String, val go: PendingIntent)

    fun json(key: String, now: Long, fresh: Boolean, quiet: Boolean) = JSONObject().put("t", "note").put("op", "add").put("k", key).put("app", app).put("ic", hash(pkg)).put("ti", title).put("tx", text)
        .put("kind", kind).put("ago", ((now - at) / 1000).coerceAtLeast(0)).put("ac", JSONArray(acts.map { it.title }))
        .apply {
            if (reply != null) put("re", 1)
            if (fresh) put("new", 1)
            if (quiet) put("q", 1)
            if (lines.isNotEmpty()) put("li", JSONArray().apply { lines.forEach { put(JSONArray().put(it.first).put(it.second)) } })
        }

    /** What a change has to differ in to be told again. */
    val sign get() = listOf(title, text, kind, lines, acts.map { it.title }, reply != null)

    companion object {
        fun hash(s: String) = MessageDigest.getInstance("SHA-256").digest(s.toByteArray()).take(8).joinToString("") { "%02x".format(it) }

        /** Null: nothing to show elsewhere. That is what goes on in the background, the head of a group, music, and what its app calls secret. */
        fun of(ctx: Context, s: StatusBarNotification): Told? {
            val n = s.notification
            val x = n.extras ?: Bundle()
            val template = x.getString(Notification.EXTRA_TEMPLATE).orEmpty()
            val call = n.category == Notification.CATEGORY_CALL || template.endsWith("CallStyle")
            if (s.packageName == ctx.packageName || s.packageName == "android" || s.packageName == "com.android.systemui") return null
            if (n.flags and Notification.FLAG_GROUP_SUMMARY != 0 || n.visibility == Notification.VISIBILITY_SECRET) return null
            if (!call && (n.flags and (Notification.FLAG_ONGOING_EVENT or Notification.FLAG_FOREGROUND_SERVICE) != 0 || template.endsWith("MediaStyle") || n.category in setOf(Notification.CATEGORY_TRANSPORT, Notification.CATEGORY_PROGRESS, Notification.CATEGORY_SERVICE))) return null
            val talk = runCatching { NotificationCompat.MessagingStyle.extractMessagingStyleFromNotification(n) }.getOrNull()
            fun word(k: String) = x.getCharSequence(k)?.toString()?.trim().orEmpty()
            val title = (talk?.conversationTitle?.toString()?.takeIf { it.isNotBlank() } ?: word(Notification.EXTRA_TITLE).ifEmpty { word(Notification.EXTRA_TITLE_BIG) }).take(120)
            val inbox = x.getCharSequenceArray(Notification.EXTRA_TEXT_LINES)?.joinToString("\n").orEmpty()
            val text = word(Notification.EXTRA_BIG_TEXT).ifEmpty { inbox.ifEmpty { word(Notification.EXTRA_TEXT) } }.take(1500)
            val lines = talk?.messages.orEmpty().takeLast(8).mapNotNull { m -> m.text?.toString()?.takeIf { it.isNotBlank() }?.let { (m.person?.name?.toString() ?: "You").take(40) to it.take(600) } }
            if (title.isEmpty() && text.isEmpty() && lines.isEmpty()) return null
            val all = n.actions.orEmpty().toList()
            val reply = all.firstOrNull { a -> a.actionIntent != null && a.remoteInputs?.any { it.allowFreeFormInput } == true }
            val acts = all.filter { it.actionIntent != null && it.remoteInputs.isNullOrEmpty() && !it.title.isNullOrBlank() }.map { Act(it.title.toString().take(30), it.actionIntent) }.toMutableList()
            if (call && acts.isEmpty()) {               // from Android 12 on a call's buttons are not among its actions
                @Suppress("DEPRECATION")
                fun button(k: String, label: String) { (x.getParcelable<android.os.Parcelable>(k) as? PendingIntent)?.let { acts += Act(label, it) } }
                button("android.declineIntent", "Decline"); button("android.answerIntent", "Answer"); button("android.hangUpIntent", "Hang up")
            }
            val app = runCatching { ctx.packageManager.let { it.getApplicationLabel(it.getApplicationInfo(s.packageName, 0)).toString() } }.getOrDefault(s.packageName.substringAfterLast('.')).take(40)
            return Told(app, s.packageName, title, text, if (call) "call" else if (talk != null || n.category == Notification.CATEGORY_MESSAGE || reply != null) "msg" else "other",
                if (n.`when` in 1..System.currentTimeMillis()) n.`when` else s.postTime, lines, acts.take(3), reply)
        }
    }
}

/**
 * This phone's notifications and newest photos on the laptop, beside its Start menu. Each laptop has its own switches here, both
 * off from the start, and nothing is sent before the laptop asks for it. Main thread.
 */
class PhoneNotes(private val ctx: Context, private val hub: Hub) {
    private val main = Handler(Looper.getMainLooper())
    private var wanted = false
    private val shown = LinkedHashMap<String, Pair<StatusBarNotification, List<Any>>>()        // what the laptop has: key there -> what it was
    private val due = HashMap<String, Runnable>()
    private val pictures = HashMap<String, Uri>()
    private val ringer = Ringer(ctx) { on -> tell("ring") { put("on", on) } }
    /** Android's settings were seen last time to allow it. */
    var granted by mutableStateOf(false); private set
    var photosGranted by mutableStateOf(false); private set
    /** The laptop's person pressed Turn on: this page should open. */
    var wantsPage by mutableStateOf(false)

    /** While another laptop is chosen, the old connection may live on for a moment: what the new one may see is not for it. */
    private val here get() = hub.link.laptop?.hostId == hub.current
    private val may get() = here && hub.current in hub.mayNotes && granted
    private val mayPhotos get() = here && hub.current in hub.mayPhotos && photosGranted

    private fun tell(op: String, more: JSONObject.() -> Unit = {}) { if (hub.online) hub.link.json(JSONObject().put("t", "note").put("op", op).apply(more)) }

    /** Android's permissions may have changed while SyncPad was not in front. */
    fun look() {
        granted = NoteListener.granted(ctx)
        photosGranted = photosAllowed(ctx)
    }

    /** A switch, a permission or the laptop changed: it hears what it may show, and gets everything again. */
    fun changed() = main.post {
        look()
        NoteListener.enable(ctx, hub.laptops.any { it.hostId in hub.mayNotes })
        watchPhotos()
        if (wanted) begin()
    }.let { }

    fun linked(on: Boolean) { if (!on) { wanted = false; shown.clear(); due.values.forEach(main::removeCallbacks); due.clear(); ringer.stop(); watchPhotos() } }

    private fun begin() {
        shown.clear()
        tell("on") { put("on", may && NoteListener.live != null); put("photos", mayPhotos) }
        if (may) runCatching { NoteListener.live?.activeNotifications }.getOrNull().orEmpty().sortedBy { it.postTime }.takeLast(60).forEach { send(it, fresh = false, quiet = true) }
        if (mayPhotos) photos()
    }

    // ---- notifications
    fun posted(s: StatusBarNotification, loud: Boolean) {
        main.post {
            if (!wanted || !may) return@post
            if (hub.back.away) hub.link.onWork(3000)        // asleep, the phone would send it only when it wakes up next
            // Some apps change one several times a second; the last word is enough.
            due.remove(s.key)?.let(main::removeCallbacks)
            val run = Runnable { due.remove(s.key); send(s, fresh = true, quiet = !loud) }
            due[s.key] = run
            main.postDelayed(run, 250)
        }
    }

    private fun send(s: StatusBarNotification, fresh: Boolean, quiet: Boolean) {
        if (!wanted || !may) return                       // switched off a moment ago
        val key = Told.hash(s.key)
        val t = runCatching { Told.of(ctx, s) }.getOrNull()
        if (t == null) { if (shown.remove(key) != null) tell("gone") { put("k", key) }; return }
        val same = shown[key]?.second == t.sign
        shown[key] = s to t.sign
        if (!same) hub.link.json(t.json(key, System.currentTimeMillis(), fresh, quiet))
    }

    fun removed(k: String) {
        main.post {
            due.remove(k)?.let(main::removeCallbacks)
            if (hub.back.away && Told.hash(k) in shown) hub.link.onWork(2000)
            if (shown.remove(Told.hash(k)) != null) tell("gone") { put("k", Told.hash(k)) }
        }
    }

    // ---- from the laptop
    fun told(m: JSONObject) {
        val key = m.optString("k")
        when (m.optString("op")) {
            "want" -> { wanted = m.optBoolean("on"); if (wanted) { look(); watchPhotos(); begin() } else linked(false) }
            "ask" -> ask()
            "ring" -> if (m.optBoolean("on")) ringer.start(hub.laptopName) else ringer.stop()
            "photos" -> if (mayPhotos) photos()
            "thumb" -> thumb(m.optString("id"))
            "photo" -> if (mayPhotos) pictures[m.optString("id")]?.let { hub.uploadPhoto(it, m.optString("id")) }
            "icon" -> icon(m.optString("h"))
            "clear" -> if (may) shown.values.map { it.first }.filter { it.isClearable }.forEach { s -> runCatching { NoteListener.live?.cancelNotification(s.key) } }
            "dismiss" -> if (may) shown[key]?.first?.let { s -> runCatching { NoteListener.live?.cancelNotification(s.key) } }
            "act" -> if (may) shown[key]?.first?.let { s -> Told.of(ctx, s)?.acts?.getOrNull(m.optInt("i", -1))?.let { a -> fire(a.go, key) } }
            "reply" -> if (may) shown[key]?.first?.let { s -> Told.of(ctx, s)?.reply?.let { a -> answer(a, m.optString("s").take(2000), key) } }
        }
    }

    private fun fire(p: PendingIntent, key: String, with: Intent? = null) {
        val o = if (Build.VERSION.SDK_INT >= 34) android.app.ActivityOptions.makeBasic().setPendingIntentBackgroundActivityStartMode(android.app.ActivityOptions.MODE_BACKGROUND_ACTIVITY_START_ALLOWED).toBundle() else null
        runCatching { if (o != null) p.send(ctx, 0, with, null, null, null, o) else p.send(ctx, 0, with) }.onFailure { tell("failed") { put("k", key) } }
    }

    private fun answer(a: Notification.Action, s: String, key: String) {
        val inputs = a.remoteInputs ?: return
        if (s.isBlank()) return
        val i = Intent().addFlags(Intent.FLAG_RECEIVER_FOREGROUND)
        val b = Bundle().apply { inputs.filter { it.allowFreeFormInput }.forEach { putCharSequence(it.resultKey, s) } }
        android.app.RemoteInput.addResultsToIntent(inputs, i, b)
        fire(a.actionIntent, key, i)
    }

    /** The person at the laptop would like to see them there. Only this phone's person can say yes. */
    @SuppressLint("MissingPermission")
    private fun ask() {
        if (hub.inFront) { wantsPage = true; return }
        ctx.getSystemService(NotificationManager::class.java)
            .createNotificationChannel(NotificationChannel("asking", "Laptop asks to see the screen", NotificationManager.IMPORTANCE_HIGH).apply { setShowBadge(false) })
        val open = PendingIntent.getActivity(ctx, 51, Intent(ctx, MainActivity::class.java).setAction(OPEN).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        val n = NotificationCompat.Builder(ctx, "asking").setSmallIcon(R.drawable.ic_note).setContentTitle("Show your notifications on ${hub.laptopName}?")
            .setContentText("Tap to choose").setContentIntent(open).setAutoCancel(true).setPriority(NotificationCompat.PRIORITY_HIGH).build()
        runCatching { NotificationManagerCompat.from(ctx).notify(51, n) }
    }

    // ---- pictures
    private fun picture(b: Bitmap, png: Boolean) = ByteArrayOutputStream().also { b.compress(if (png) Bitmap.CompressFormat.PNG else Bitmap.CompressFormat.JPEG, 80, it) }.toByteArray().takeIf { it.size <= 40_000 }
        ?.let { Base64.encodeToString(it, Base64.NO_WRAP) }

    private fun icon(h: String) {
        val pkg = shown.values.map { it.first.packageName }.firstOrNull { Told.hash(it) == h } ?: return
        hub.aside {
            val d = runCatching { ctx.packageManager.getApplicationIcon(pkg).toBitmap(72, 72) }.getOrNull()?.let { picture(it, true) } ?: return@aside
            main.post { tell("icon") { put("h", h); put("d", d) } }
        }
    }

    private val seen = object : ContentObserver(main) { override fun onChange(self: Boolean) { main.removeCallbacks(again); main.postDelayed(again, 2500) } }
    private val again = Runnable { if (wanted && mayPhotos) photos() }
    private var watching = false
    private fun watchPhotos() {
        val on = wanted && mayPhotos
        if (on == watching) return
        watching = on
        runCatching { if (on) ctx.contentResolver.registerContentObserver(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, true, seen) else ctx.contentResolver.unregisterContentObserver(seen) }
    }

    private fun photos() = hub.aside {
        val out = ArrayList<Pair<Long, Long>>()
        runCatching {
            ctx.contentResolver.query(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, arrayOf(MediaStore.Images.Media._ID, MediaStore.Images.Media.DATE_ADDED), null, null, MediaStore.Images.Media.DATE_ADDED + " DESC")?.use { c ->
                while (out.size < 12 && c.moveToNext()) out += c.getLong(0) to c.getLong(1)
            }
        }
        val now = System.currentTimeMillis() / 1000
        main.post {
            if (!wanted || !mayPhotos) return@post
            pictures.clear()
            val l = JSONArray()
            out.forEach { (id, at) -> val u = ContentUris.withAppendedId(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, id); val h = Told.hash("photo $id"); pictures[h] = u; l.put(JSONObject().put("id", h).put("ago", (now - at).coerceAtLeast(0))) }
            tell("photos") { put("l", l) }
        }
    }

    private fun thumb(id: String) {
        val u = pictures[id] ?: return
        if (!mayPhotos) return
        hub.aside {
            val b = runCatching {
                @Suppress("DEPRECATION")
                if (Build.VERSION.SDK_INT >= 29) ctx.contentResolver.loadThumbnail(u, Size(192, 192), null)
                else MediaStore.Images.Thumbnails.getThumbnail(ctx.contentResolver, ContentUris.parseId(u), MediaStore.Images.Thumbnails.MINI_KIND, null)
            }.getOrNull() ?: return@aside
            val d = picture(b, false) ?: return@aside
            main.post { tell("thumb") { put("id", id); put("d", d) } }
        }
    }

    /** SyncPad was opened: whoever looked for the phone has found it. */
    fun opened() { ringer.stop(); val was = granted to photosGranted; look(); if (was != granted to photosGranted) changed() }

    companion object {
        const val OPEN = "dev.syncpad.app.OPEN_NOTES"
        val photoRight = if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_IMAGES else Manifest.permission.READ_EXTERNAL_STORAGE
        fun photosAllowed(ctx: Context) = ctx.checkSelfPermission(photoRight) == PackageManager.PERMISSION_GRANTED || Build.VERSION.SDK_INT >= 30 && runCatching { Environment.isExternalStorageManager() }.getOrDefault(false)
    }
}
