package dev.syncpad.app.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.syncpad.app.Hub
import dev.syncpad.app.p2p.Item
import dev.syncpad.app.p2p.Other
import dev.syncpad.app.p2p.P2p
import dev.syncpad.app.p2p.P2pWire
import kotlinx.coroutines.delay

/** Files, photos and copied text to another phone of the same laptop. */
@Composable
fun PhonesPage(shell: Shell) {
    val hub = shell.hub
    val p = hub.p2p
    val others = p.others
    var picked by rememberSaveable { mutableStateOf("") }
    val to = others?.firstOrNull { it.handle == picked } ?: others?.singleOrNull()
    val files = rememberLauncherForActivityResult(ActivityResultContracts.GetMultipleContents()) { l -> to?.let { p.send(it, l) } }
    val photos = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia()) { l -> to?.let { p.send(it, l) } }
    // A laptop that knows this says so right after connecting. One that stays silent is too old.
    var silent by remember { mutableStateOf(false) }
    LaunchedEffect(hub.online, others == null) { silent = false; if (hub.online && others == null) { delay(2500); silent = true } }
    Page {
        when {
            !hub.online -> Say(Icons.Rounded.LinkOff, "Connect to the laptop first", "Everything goes through the laptop, so it has to be on and connected to this phone.", true)
            others == null && silent -> Say(Icons.Rounded.SystemUpdate, "Update SyncPad on the laptop", "This version of the laptop app cannot pass things on to another phone yet.", true)
            others == null -> Say(Icons.Rounded.PhoneAndroid, "Looking for your other phones")
            !p.on -> Say(Icons.Rounded.Block, "Turned off on the laptop", "To allow it, open SyncPad on the laptop, then More, Phone to phone.", true)
            others.isEmpty() -> Say(Icons.Rounded.AddCircleOutline, "No other phone yet", "Install SyncPad on the other phone and scan the code in the laptop's SyncPad window, as you did with this one.")
            else -> Ready(p, others, to, { picked = it.handle },
                { photos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo)) }, { files.launch("*/*") })
        }
        if (p.rows.isNotEmpty()) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.weight(1f)) { Section("On its way and recent") }
                if (p.rows.any { it.item.over }) TextButton({ p.clear() }) { Text("Clear", color = Dim) }
            }
            Card { p.rows.forEach { PhoneRow(hub, it) } }
            if (p.rows.any { !it.item.out && !it.item.clip && it.item.state == Item.DONE }) Body("Received files are in Downloads/SyncPad.", modifier = Modifier.padding(horizontal = 4.dp))
        }
    }
}

@Composable
private fun Ready(p: P2p, others: List<Other>, to: Other?, pick: (Other) -> Unit, photos: () -> Unit, files: () -> Unit) {
    val shared = p.pending
    if (shared != null) {
        val what = if (shared.text != null) "the text" else if (shared.uris.size == 1) "1 file" else "${shared.uris.size} files"
        Row(Modifier.fillMaxWidth().padding(start = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("Send $what to", color = Ink, fontSize = 20.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
            TextButton({ p.pending = null }) { Text("Cancel", color = Dim) }
        }
    }
    Card {
        others.forEach { o ->
            val on = shared == null && others.size > 1 && o == to
            Box(Modifier.semantics { selected = on }) {
                RowItem(o.name, if (o.live) "Connected" else "Not connected. It gets it when SyncPad is opened there", Icons.Rounded.PhoneAndroid, if (o.live) Accent else Dim,
                    onTap = if (shared == null && others.size == 1) null else ({
                        if (shared == null) pick(o)
                        else { p.pending = null; if (shared.text != null) p.sendText(o, shared.text) else p.send(o, shared.uris) }
                    }),
                    trailing = { if (shared != null) Icon(Icons.AutoMirrored.Rounded.Send, "Send", tint = Accent, modifier = Modifier.size(22.dp)) else if (on) Icon(Icons.Rounded.CheckCircle, "Selected", tint = Accent, modifier = Modifier.size(22.dp)) })
            }
        }
    }
    if (shared == null) {
        if (to == null) Body("Tap the phone to send to.", modifier = Modifier.padding(horizontal = 4.dp))
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            SendTile("Photos", Icons.Rounded.PhotoLibrary, to != null, photos)
            SendTile("Files", Icons.Rounded.FolderOpen, to != null, files)
        }
        Action("Send clipboard", Modifier.fillMaxWidth(), enabled = to != null, icon = Icons.Rounded.ContentPaste) { to?.let { p.sendClip(it) } }
        Body("It goes through the laptop, so the laptop has to be on. The other phone is asked first.", modifier = Modifier.padding(horizontal = 4.dp))
        val free = others.filter { it.auto }
        if (free.isNotEmpty()) Card { free.forEach { o -> Toggle("Always accept from ${o.name}", "What it sends is saved here without asking.", true) { p.always(o, it) } } }
    }
}

@Composable
private fun Say(icon: androidx.compose.ui.graphics.vector.ImageVector, title: String, note: String? = null, warn: Boolean = false) =
    Card { RowItem(title, note, icon, if (warn) Warn else Ink) }

@Composable
private fun PhoneRow(hub: Hub, r: P2p.Row) {
    val p = hub.p2p
    val i = r.item
    val there = p.others?.any { it.name == i.who && it.live } == true
    val bad = i.over && i.state != Item.DONE
    val asks = !i.out && i.state == Item.ASKING
    Row((if (r.uri != null) Modifier.tap(R18) { hub.openFile(r.uri!!) } else Modifier).fillMaxWidth().padding(start = 18.dp, end = 8.dp, top = 10.dp, bottom = 10.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
        Box(Modifier.size(42.dp).clip(R12).background(S2), contentAlignment = Alignment.Center) {
            Icon(if (i.clip) Icons.Rounded.ContentPaste else fileIcon(i.name), null, tint = if (bad) Warn else Ink, modifier = Modifier.size(22.dp))
        }
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(if (i.clip) "Copied text" else i.name, color = Ink, fontSize = 15.sp, fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.MiddleEllipsis)
            Text((if (i.out) "To " else "From ") + i.who + if (i.clip || i.size < 0) "" else ", ${fileSize(i.size)}", color = Dim, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis, style = Numbers)
            val part = P2pWire.part(i, r.moved)
            if (part != null) Bar(part)
            Text(if (r.lost && !i.over) "Goes on when the connection is back" else if (r.uri != null) "Saved, tap to open" else P2pWire.words(i, there, hub.online) + if (part != null && hub.online) ", ${(part * 100).toInt()}%" else "",
                color = if (bad) Warn else Dim, fontSize = 13.sp, lineHeight = 17.sp, style = Numbers)
        }
        when {
            asks -> TextButton({ p.askAgain(i.batch) }) { Text("Answer", color = Accent) }
            !i.over -> Box(Modifier.size(48.dp).tap(CircleShape) { p.cancel(r) }, contentAlignment = Alignment.Center) { Icon(Icons.Rounded.Close, "Cancel", tint = Dim, modifier = Modifier.size(20.dp)) }
            bad && r.canResend -> TextButton({ p.resend(listOf(r)) }) { Text("Try again", color = Accent) }
            else -> Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) {
                Icon(if (bad) Icons.Rounded.ErrorOutline else Icons.Rounded.CheckCircle, null, tint = if (bad) Dim else Accent, modifier = Modifier.size(22.dp))
            }
        }
    }
}

/** Another phone wants to send something here, or the laptop's window asks for the clipboard. */
@Composable
fun PhoneQuestions(hub: Hub) {
    val p = hub.p2p
    p.question?.let { q ->
        var always by remember(q.batch) { mutableStateOf(false) }
        AlertDialog(onDismissRequest = { p.putOff(q) }, shape = R24, title = { Text(p.title(q)) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    if (q.clip) Body("It replaces what you copied last on this phone.")
                    else {
                        Text(q.name + if (q.count > 1) " and ${q.count - 1} more" else "", color = Ink, fontSize = 15.sp, fontWeight = FontWeight.Medium, maxLines = 2, overflow = TextOverflow.MiddleEllipsis)
                        Body(listOf(fileSize(q.size), "saved in Downloads/SyncPad").filter { it.isNotEmpty() }.joinToString(", "))
                    }
                    Row(Modifier.fillMaxWidth().tap(R12, color = S1) { always = !always }, verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(always, { always = it }, colors = CheckboxDefaults.colors(checkedColor = Accent, checkmarkColor = OnAccent, uncheckedColor = Dim))
                        Text("Always accept from ${q.who}", color = Ink, fontSize = 14.sp)
                    }
                }
            },
            confirmButton = { TextButton({ p.answer(q, true, always) }) { Text("Accept") } },
            dismissButton = { TextButton({ p.answer(q, false) }) { Text("Decline", color = Dim) } })
    }
    p.wantsClip?.let { o ->
        AlertDialog(onDismissRequest = { p.dropClip() }, shape = R24, title = { Text("Send the clipboard to ${o.name}?") },
            text = { Body("The text you copied last on this phone goes to ${o.name}, through the laptop.") },
            confirmButton = { TextButton({ p.sendClip(o) }) { Text("Send") } },
            dismissButton = { TextButton({ p.dropClip() }) { Text("Not now", color = Dim) } })
    }
}
