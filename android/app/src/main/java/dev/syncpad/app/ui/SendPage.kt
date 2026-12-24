package dev.syncpad.app.ui

import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.os.PersistableBundle
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.syncpad.app.send.CodeState
import dev.syncpad.app.send.CodeView
import dev.syncpad.app.send.SendCode
import dev.syncpad.app.send.SendHub

private val Why = mapOf(
    "find" to "Nobody is there with this code. Check it, and that SyncPad is open on the other device.",
    "taken" to "This code was for one person, and somebody has used it.", "late" to "This code is not valid any more.", "stopped" to "The sender stopped it.",
    "version" to "Update SyncPad on this phone.", "gone" to "The other device is not there any more.", "space" to "There is not enough room on this phone.",
    "save" to "The files could not be saved on this phone.", "changed" to "The files changed on the other device.", "read" to "The other device could not read them.",
    "net" to "This phone is not online.")

fun sizeWords(n: Long): String { var v = n.toDouble(); var i = 0; while (v >= 1024 && i < 4) { v /= 1024; i++ }; return if (i == 0) "$n bytes" else (if (v < 100) "%.1f" else "%.0f").format(v) + " " + listOf("", "KB", "MB", "GB", "TB")[i] }
fun timeWords(s: Long) = when { s < 60 -> "less than a minute"; s < 5400 -> "${(s + 30) / 60} min"; s < 129_600 -> "${(s + 1800) / 3600} hours"; else -> "${(s + 43_200) / 86_400} days" }

/** Where a transfer stands, in one line. */
fun codeWords(v: CodeView): String {
    fun going() = "${sizeWords(v.done)} of ${sizeWords(v.size)}" + if (v.rate > 0) " · ${sizeWords(v.rate)}/s · ${timeWords((v.size - v.done) / v.rate)} left" else ""
    return if (v.out) when {
        v.state == CodeState.OPENING -> "Making a code"
        v.state == CodeState.DONE -> "${v.had.joinToString(", ")} has it"
        v.state == CodeState.OVER -> if (v.why == "stopped") "Stopped" else Why[v.why] ?: "Stopped"
        v.began && v.looking -> "${v.who}: ${going()}"
        v.began -> "${v.who} lost the connection. It goes on by itself"
        v.looking -> "${v.who} is looking at it"
        v.had.isNotEmpty() -> "${v.had.joinToString(", ")} has it. Waiting for more"
        else -> "Waiting for someone to use the code"
    } else when (v.state) {
        CodeState.FINDING, CodeState.OPENING -> "Looking for the sender"
        CodeState.OFFERED, CodeState.READY -> "Nothing is saved until you tap Download."
        CodeState.ACTIVE -> if (v.stalled) "Waiting for ${v.who} to come back. It goes on by itself" else going()
        CodeState.DONE -> "Saved in Downloads, SyncPad" + if (v.bad > 0) ". ${v.bad} could not be sent" else ""
        CodeState.PAUSED, CodeState.OVER -> Why[v.why] ?: "That did not work."
    }
}

/** Files of any size to and from somebody who is not paired: the one with the code gets them, straight from this phone. */
@Composable
fun SendPage(shell: Shell) = Page("Send with a code", "Any size, to anyone with SyncPad, wherever they are. Nothing is uploaded.") {
    val s = shell.hub.codes
    val files = rememberLauncherForActivityResult(ActivityResultContracts.GetMultipleContents()) { s.files(it) }
    val photos = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia()) { s.files(it) }
    val folder = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { s.folder(it) }
    if (s.linked.isNotEmpty()) Linked(s)
    s.views.filter { it.live }.forEach { v -> key(v.id) { if (v.out) Sending(shell, s, v) else Getting(shell, s, v) } }
    if (s.preparing) Body("Getting it ready…")
    Section("Send")
    Card {
        RowItem("Photos and videos", null, Icons.Rounded.PhotoLibrary, onTap = { photos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo)) })
        RowItem("Files", null, Icons.Rounded.UploadFile, onTap = { files.launch("*/*") })
        RowItem("A folder", null, Icons.Rounded.FolderOpen, onTap = { folder.launch(null) })
    }
    Section("Get")
    Type(shell, s)
    val past = s.views.filter { !it.live }
    if (past.isNotEmpty()) {
        Section("Before")
        Card { past.forEach { v -> RowItem(v.name.ifEmpty { SendCode.pretty(v.code) }, codeWords(v), if (v.out) Icons.Rounded.ArrowUpward else Icons.Rounded.ArrowDownward, if (v.state == CodeState.OVER && v.why != "stopped") Warn else Ink,
            trailing = { Small("Remove") { s.stop(v.id) } }) } }
    }
    Body("Keep SyncPad running on both devices until it is done.", modifier = Modifier.padding(horizontal = 4.dp))
}

/** A link was opened: ask first. */
@Composable
private fun Linked(s: SendHub) = Column(Modifier.fillMaxWidth().card().padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
    Text("Files for you", color = Ink, fontSize = 21.sp, lineHeight = 26.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-.4).sp)
    Body("Code ${SendCode.pretty(s.linked)}. See what it is first. The sender sees this phone's name, and nothing is saved yet.")
    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Action("No", Modifier.weight(1f)) { s.linked = "" }
        Action("Look", Modifier.weight(1f), primary = true) { val c = s.linked; s.linked = ""; s.get(c) }
    }
}

@Composable
private fun Type(shell: Shell, s: SendHub) = Column(Modifier.fillMaxWidth().card().padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
    var text by rememberSaveable { mutableStateOf("") }
    val code = SendCode.read(text)
    fun go() { if (code.isNotEmpty() && s.get(text)) text = "" }
    OutlinedTextField(text, { t -> text = if (t.length <= 14 && '/' !in t && '#' !in t) t.uppercase() else t.take(300) }, Modifier.fillMaxWidth(), label = { Text("Code or link") }, placeholder = { Text("XXXXX-XXXXX", color = Dim) }, singleLine = true, shape = R12,
        keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Characters, autoCorrectEnabled = false, keyboardType = KeyboardType.Ascii, imeAction = ImeAction.Go), keyboardActions = KeyboardActions(onGo = { go() }))
    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Action("Scan", Modifier.weight(1f), icon = Icons.Rounded.QrCodeScanner) { shell.scanCode() }
        Action("Look", Modifier.weight(1f), primary = true, enabled = code.isNotEmpty()) { go() }
    }
}

@Composable
private fun Top(v: CodeView) = Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
    Text(v.name.ifEmpty { "Looking for the sender" }, color = Ink, fontSize = 21.sp, lineHeight = 26.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-.4).sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
    if (v.count > 0) Body((if (v.count == 1) "" else "${v.count} files · ") + sizeWords(v.size) + if (!v.out) " from ${v.who}" else "")
}

@Composable
private fun Now(v: CodeView) = Column(Modifier.fillMaxWidth().clip(R12).background(S2).padding(14.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
    // Read out when it is another sentence, not for every number in it.
    Text(codeWords(v), color = Ink, fontSize = 15.sp, lineHeight = 20.sp, fontWeight = FontWeight.SemiBold, style = Numbers, modifier = if (v.moving) Modifier else Modifier.semantics { liveRegion = LiveRegionMode.Polite })
    if (v.size > 0 && (v.began || v.state == CodeState.ACTIVE || v.state == CodeState.PAUSED)) Bar(v.done.toFloat() / v.size)
    if (v.slow && v.moving) Body("No direct connection, so this goes through a slow free relay. The same Wi-Fi, or another network on one side, is much faster.", Warn)
}

@Composable
private fun Sending(shell: Shell, s: SendHub, v: CodeView) = Column(Modifier.fillMaxWidth().card().padding(18.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
    val ctx = LocalContext.current
    Top(v)
    if (v.state == CodeState.READY && !(v.once && v.began)) {
        Box(Modifier.align(Alignment.CenterHorizontally).size(210.dp).clip(R24).background(Color.White).padding(6.dp)) {
            val code = remember(v.code) { qr(SendCode.link(v.code)) }
            Image(code, "QR code with the link", Modifier.fillMaxSize(), filterQuality = FilterQuality.None)
        }
        Text(SendCode.pretty(v.code), color = Ink, fontSize = 30.sp, fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, textAlign = TextAlign.Center, maxLines = 1,
            modifier = Modifier.fillMaxWidth().semantics { contentDescription = "Code " + v.code.toList().joinToString(" ") })
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Action("Copy code", Modifier.weight(1f)) {
                (ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText("SyncPad code", SendCode.pretty(v.code)).apply {
                    description.extras = PersistableBundle().apply { putBoolean("android.content.extra.IS_SENSITIVE", true) } })
                shell.hub.notice = "Code copied"
            }
            Action("Share link", Modifier.weight(1f), primary = true) {
                val send = Intent(Intent.ACTION_SEND).setType(ClipDescription.MIMETYPE_TEXT_PLAIN).putExtra(Intent.EXTRA_TEXT, "${v.name} (${sizeWords(v.size)}), straight from my device with SyncPad: ${SendCode.link(v.code)}")
                runCatching { ctx.startActivity(Intent.createChooser(send, null)) }
            }
        }
    }
    Now(v)
    if (v.state == CodeState.READY && !v.began) {
        Segments(listOf("Just one person", "Anyone"), if (v.once) 0 else 1) { s.set(v.id, it == 0, v.how) }
        Segments(listOf("1 hour", "1 day", "Until I stop"), v.how) { s.set(v.id, v.once, it) }
        Body("Only give the code to people you want to have the files.")
    }
    Action("Stop sharing", Modifier.fillMaxWidth(), quiet = true) { s.stop(v.id) }
}

@Composable
private fun Getting(shell: Shell, s: SendHub, v: CodeView) = Column(Modifier.fillMaxWidth().card().padding(18.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
    Top(v)
    if (v.state == CodeState.OFFERED && v.items.size > 1) Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        v.items.take(6).forEach { (n, z) -> Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(n, color = Ink, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.StartEllipsis, modifier = Modifier.weight(1f)); Text(sizeWords(z), color = Dim, fontSize = 14.sp, style = Numbers) } }
        if (v.count > 6) Body("and ${v.count - 6} more")
    }
    Now(v)
    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Action(when (v.state) { CodeState.OFFERED -> "No thanks"; CodeState.ACTIVE -> "Stop"; CodeState.PAUSED -> "Give up"; else -> "Cancel" }, Modifier.weight(1f), quiet = true) { s.stop(v.id) }
        if (v.state == CodeState.OFFERED) Action(if (v.done > 0) "Go on" else "Download", Modifier.weight(1f), primary = true) { shell.allow(noteRight) { s.accept(v.id) } }
        if (v.state == CodeState.PAUSED) Action("Try again", Modifier.weight(1f), primary = true) { s.again(v.id) }
    }
}
