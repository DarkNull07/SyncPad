package dev.syncpad.app.send

import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.ParcelFileDescriptor
import android.os.StatFs
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.provider.OpenableColumns
import java.io.Closeable
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.IOException
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.channels.FileChannel

/** Where the bytes go. A file has a name of our choosing ([create]'s answer) and is seen by others only once it is published. */
interface Files {
    fun free(): Long
    fun create(path: List<String>): String
    /** The file, and what has to be closed with it. */
    fun open(ref: String): Pair<FileChannel, Closeable>
    fun publish(ref: String)
    fun delete(ref: String)
}

/** Keeps in [notes], beside the files, which of them belong to which code, so that it goes on after SyncPad was closed. */
class DiskStore(private val notes: File, private val files: Files) : Store {
    override fun free() = files.free()
    override fun stage(key: String): Store.Stage = Notes(File(notes, key))

    private inner class Notes(val dir: File) : Store.Stage {
        private val what get() = File(dir, "what")
        private fun lines(name: String): Map<Int, String> = File(dir, name).takeIf { it.isFile }?.readLines().orEmpty()
            .mapNotNull { l -> l.substringBefore(' ').toIntOrNull()?.let { it to l.substringAfter(' ', "") } }.filter { it.second.isNotEmpty() }.toMap()
        @Synchronized private fun add(name: String, n: Int, ref: String) = File(dir, name).appendText("$n $ref\n")

        override fun recall(print: String, sizes: List<Long>): Pair<Set<Int>, Map<Int, Long>> {
            if (runCatching { what.readText() }.getOrNull() != print) { if (dir.exists()) drop(); return emptySet<Int>() to emptyMap() }
            val done = lines("done").keys.filter { it < sizes.size }.toSet()
            val part = lines("open").filterKeys { it !in done && it < sizes.size }.mapNotNull { (n, ref) ->
                runCatching { files.open(ref).let { (c, x) -> x.use { val at = (minOf(c.size(), sizes[n]) - BACK).coerceAtLeast(0); c.truncate(at); n to at } } }.getOrNull()
            }.toMap()
            return done to part
        }

        override fun begin(print: String) {
            dir.mkdirs()
            what.writeText(print)
            // What nobody came back for.
            notes.listFiles()?.filter { it != dir && System.currentTimeMillis() - it.lastModified() > STALE }?.forEach { Notes(it).drop() }
        }

        override fun open(n: Int, path: List<String>): Store.Slot {
            var ref = lines("open")[n]
            var f = ref?.let { runCatching { files.open(it) }.getOrNull() }
            if (f == null) { ref = files.create(path).also { add("open", n, it) }; f = files.open(ref) }
            val (c, x) = f
            c.position(c.size())
            return object : Store.Slot {
                override val at get() = c.position()
                override fun write(d: ByteArray, off: Int, len: Int) { val b = ByteBuffer.wrap(d, off, len); while (b.hasRemaining()) c.write(b) }
                override fun restart() { c.truncate(0); c.position(0) }
                override fun keep() { x.close(); files.publish(ref!!); add("done", n, ref) }
                override fun discard() { x.close(); files.delete(ref!!) }
                override fun close() = x.close()
            }
        }

        override fun finish() { dir.deleteRecursively() }
        override fun drop() {
            (lines("open").values + lines("done").values).distinct().forEach { runCatching { files.delete(it) } }
            dir.deleteRecursively()
        }
    }

    companion object {
        /** After a restart it goes on this much before the end of a file: the end may not have reached the disk. */
        const val BACK = 1L shl 20
        private const val STALE = 3 * 86_400_000L
    }
}

/** Plain files: Android 9, and tests. */
class PlainFiles(private val root: File) : Files {
    override fun free() = root.apply { mkdirs() }.usableSpace
    override fun create(path: List<String>): String {
        val dir = path.dropLast(1).fold(root) { d, p -> File(d, p) }.apply { mkdirs() }
        val name = path.last(); val stem = name.substringBeforeLast('.').ifEmpty { name }; val ext = if (stem == name) "" else "." + name.substringAfterLast('.')
        var i = 0
        while (true) { val f = File(dir, if (i == 0) name else "$stem ($i)$ext"); if (!File("$f.part").exists() && f.createNewFile()) { return f.path }; if (++i > 9999) throw IOException("names") }
    }
    override fun open(ref: String): Pair<FileChannel, Closeable> { if (!File(ref).isFile) throw IOException("gone"); return RandomAccessFile(ref, "rw").let { it.channel to it } }
    override fun publish(ref: String) {}
    override fun delete(ref: String) { File(ref).delete(); var d = File(ref).parentFile; while (d != null && d != root && d.list()?.isEmpty() == true) { d.delete(); d = d.parentFile } }
}

/** Downloads/SyncPad, on the phone. Pending until it is complete, so no other app sees half a file. */
class Downloads(private val ctx: Context) : Files {
    private val cr get() = ctx.contentResolver
    override fun free() = StatFs(Environment.getExternalStorageDirectory().path).availableBytes
    override fun create(path: List<String>): String = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, ContentValues().apply {
        put(MediaStore.MediaColumns.DISPLAY_NAME, path.last())
        put(MediaStore.MediaColumns.RELATIVE_PATH, (listOf(Environment.DIRECTORY_DOWNLOADS, "SyncPad") + path.dropLast(1)).joinToString("/"))
        put(MediaStore.MediaColumns.IS_PENDING, 1)
    })?.toString() ?: throw IOException("Cannot write to Downloads")

    override fun open(ref: String): Pair<FileChannel, Closeable> {
        val p = try { cr.openFileDescriptor(Uri.parse(ref), "rw") } catch (e: Exception) { throw IOException(e) } ?: throw IOException("gone")
        val out = FileOutputStream(p.fileDescriptor)
        return out.channel to Closeable { out.close(); p.close() }
    }
    override fun publish(ref: String) { runCatching { cr.update(Uri.parse(ref), ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null) }.getOrElse { throw IOException(it) } }
    override fun delete(ref: String) { cr.delete(Uri.parse(ref), null, null) }

    companion object { fun of(ctx: Context): Files = if (Build.VERSION.SDK_INT >= 29) Downloads(ctx) else PlainFiles(ctx.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS) ?: ctx.filesDir) }
}

/** What the person chose, as things to send. Not on the main thread: a cloud app may take its time. */
object Picked {
    /** The files that can be sent, and how many cannot because their app does not say how large they are. */
    fun files(ctx: Context, uris: List<Uri>): Pair<List<Source>, Int> { val l = uris.take(Codes.MAX_FILES.toInt()).map { one(ctx, it, "") }; return l.filterNotNull() to l.count { it == null } }

    /** A folder with everything in it, and its name. */
    fun folder(ctx: Context, tree: Uri): Pair<List<Source>, String> {
        val top = name(ctx, DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))) ?: "Folder"
        val out = ArrayList<Source>()
        val todo = ArrayDeque(listOf(DocumentsContract.getTreeDocumentId(tree) to top))
        while (todo.isNotEmpty() && out.size <= Codes.MAX_FILES) {
            val (id, path) = todo.removeFirst()
            runCatching {
                ctx.contentResolver.query(DocumentsContract.buildChildDocumentsUriUsingTree(tree, id), arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                    DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE), null, null, null)?.use { c ->
                    while (c.moveToNext()) {
                        val here = c.getString(0); val n = c.getString(1) ?: continue
                        if (c.getString(2) == DocumentsContract.Document.MIME_TYPE_DIR) todo += here to "$path/$n"
                        else one(ctx, DocumentsContract.buildDocumentUriUsingTree(tree, here), "$path/")?.let { out += it }
                    }
                }
            }
        }
        return out to top
    }

    private fun name(ctx: Context, u: Uri) = runCatching { ctx.contentResolver.query(u, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null } }.getOrNull()

    private fun one(ctx: Context, u: Uri, folder: String): Source? {
        val cr = ctx.contentResolver
        val pfd: () -> ParcelFileDescriptor = { cr.openFileDescriptor(u, "r") ?: throw IOException("gone") }
        fun now(): Pair<Long, Long> {
            var time = 0L
            runCatching { cr.query(u, null, null, null, null)?.use { c -> if (c.moveToFirst()) {
                val i = c.getColumnIndex(DocumentsContract.Document.COLUMN_LAST_MODIFIED); val j = c.getColumnIndex(MediaStore.MediaColumns.DATE_MODIFIED)
                time = if (i >= 0) c.getLong(i) else if (j >= 0) c.getLong(j) * 1000 else 0
            } } }
            return pfd().use { it.statSize } to time
        }
        val (size, time) = runCatching { now() }.getOrNull() ?: return null
        if (size < 0) return null                                     // made while it is read: nobody could go on in the middle of it
        val name = name(ctx, u) ?: u.lastPathSegment?.substringAfterLast('/') ?: "file"
        return Source(folder + name.replace('/', '_'), size, time, ::now) { at -> pfd().let { p -> ParcelFileDescriptor.AutoCloseInputStream(p).also { (it as FileInputStream).channel.position(at) } } }
    }
}
