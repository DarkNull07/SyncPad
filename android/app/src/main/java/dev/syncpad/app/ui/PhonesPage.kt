package dev.syncpad.app.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.syncpad.app.Hub
import dev.syncpad.app.p2p.Item
import dev.syncpad.app.p2p.Other
import dev.syncpad.app.p2p.P2p
import dev.syncpad.app.p2p.P2pWire
import dev.syncpad.app.peer.Peer
import dev.syncpad.app.peer.Radio
import dev.syncpad.app.peer.Way

/** How the other phone is reached, in plain words. */
fun wayWords(w: Way, radio: Boolean = false) = when (w) {
    Way.NEARBY -> if (radio) "Direct" else "Same Wi-Fi"
    Way.DIRECT -> "Direct"
    Way.RELAY -> "Internet relay, slower for big files"
    Way.NONE -> "Not there now"
}

/** Photos, files and copied text to another phone: straight to one that is paired with this phone, and to those the laptop knows. */
@Composable
fun PhonesPage(shell: Shell) {
    val hub = shell.hub
    val phones = hub.phones
    val p = hub.p2p
    val others = p.others.orEmpty()
    val shared = p.pending
    // A page of its own while something waits for a phone: it starts at the top, wherever the other one was.
    key(shared != null) { Page {
        if (shared != null) SendTo(hub, shared, others)
        val to = phones.current
        if (to == null) { if (shared == null || others.isEmpty()) First(shell) }
        else if (shared == null) {
            if (phones.all.size > 1) Picker(hub, to)
            key(to.id) { Phone(shell, to) }
        }
        RadioRow(shell, to)
        Transfers(hub)
        if (shared == null && others.isNotEmpty()) {
            Section("Through your laptop")
            LaptopPhones(hub, others)
        }
        if (to != null && shared == null) Card {
            var adding by rememberSaveable { mutableStateOf(false) }
            Opens("Pair another phone", null, Icons.Rounded.Add, adding) { adding = !adding }
            Folds(adding) {
                Row(Modifier.fillMaxWidth().padding(start = 18.dp, end = 18.dp, top = 4.dp, bottom = 12.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Action("Show my code", Modifier.weight(1f)) { adding = false; phones.pairing.show() }
                    Action("Scan a code", Modifier.weight(1f)) { adding = false; shell.scanPhone() }
                }
            }
            Toggle("Stay reachable", "Receives even while SyncPad is closed, for a little more battery.", phones.book.stay) { on ->
                if (on) shell.allow(noteRight) { phones.stay(true) } else phones.stay(false)
            }
            if (phones.book.stay) RowItem("Allow it in the background", "Some phones close apps to save power.", Icons.Rounded.BatterySaver, onTap = { shell.openBatterySettings() })
        }
    } }
}

private val noteRight = if (android.os.Build.VERSION.SDK_INT >= 33) listOf(android.Manifest.permission.POST_NOTIFICATIONS) else emptyList()

/** Nothing paired yet: two choices, one for each phone. */
@Composable
private fun First(shell: Shell) = Column(Modifier.fillMaxWidth().clip(R24).background(S1).padding(18.dp), horizontalAlignment = Alignment.CenterHorizontally) {
    val scale = LocalDensity.current.fontScale
    // Without height to spare, sideways or with large text, the two choices matter more than the drawing.
    if (LocalConfiguration.current.screenHeightDp / scale >= 480) { Gap(14); TwoPhones(false); Gap(20) }
    Text("Connect two phones", color = Ink, fontSize = 24.sp, lineHeight = 30.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-.4).sp, textAlign = TextAlign.Center)
    Gap(6)
    Text("Open SyncPad on both: one shows its code, the other scans it.", color = Dim, fontSize = 15.sp, lineHeight = 21.sp, textAlign = TextAlign.Center)
    Gap(22)
    val stacked = scale > 1.25f
    @Composable fun choices(m: Modifier) {
        Choice("Show my code", Icons.Rounded.QrCode2, true, stacked, m) { shell.hub.phones.pairing.show() }
        Choice("Scan a code", Icons.Rounded.QrCodeScanner, false, stacked, m) { shell.scanPhone() }
    }
    if (stacked) Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp)) { choices(Modifier.fillMaxWidth()) }
    else Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) { choices(Modifier.weight(1f)) }
}

@Composable
private fun Choice(label: String, icon: ImageVector, main: Boolean, flat: Boolean, modifier: Modifier, onTap: () -> Unit) {
    val box = modifier.tap(R18, color = if (main) Accent else S2, onTap = onTap).padding(18.dp)
    @Composable fun inside() {
        Icon(icon, null, tint = if (main) OnAccent else Accent, modifier = Modifier.size(34.dp))
        Gap(18)
        Text(label, color = if (main) OnAccent else Ink, fontSize = 18.sp, lineHeight = 23.sp, fontWeight = FontWeight.SemiBold)
    }
    if (flat) Row(box, verticalAlignment = Alignment.CenterVertically) { inside() } else Column(box) { inside() }
}

@Composable
private fun Picker(hub: Hub, now: Peer) = Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
    hub.phones.all.forEach { o ->
        val on = o.id == now.id
        val there = hub.phones.there(o.id)
        Row(Modifier.tap(CircleShape, color = if (on) S3 else S1) { hub.phones.picked = o.id }.heightIn(min = 48.dp).padding(horizontal = 16.dp)
            .semantics(mergeDescendants = true) { selected = on; stateDescription = if (there) "Connected" else "Not there now" },
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(9.dp)) {
            Box(Modifier.size(8.dp).clip(CircleShape).background(if (there) Accent else Dim.copy(alpha = .6f)))
            Text(o.name, color = if (on) Ink else Dim, fontSize = 15.sp, fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 200.dp))
        }
    }
}

/** One phone: how it is reached, what can go there, and, behind its name, its options. */
@Composable
private fun Phone(shell: Shell, o: Peer) {
    val phones = shell.hub.phones
    val way = phones.way(o.id)
    val there = way != Way.NONE
    var open by rememberSaveable { mutableStateOf(false) }
    var naming by rememberSaveable { mutableStateOf(false) }
    var leaving by rememberSaveable { mutableStateOf(false) }
    Card {
        Row(Modifier.tap(R18) { open = !open }.fillMaxWidth().padding(horizontal = 18.dp, vertical = 12.dp).semantics(mergeDescendants = true) { stateDescription = if (open) "Options open" else "Options closed" },
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
            Box(Modifier.size(54.dp).clip(R18).background(if (there) Accent.copy(alpha = .16f) else S2), contentAlignment = Alignment.Center) {
                Icon(Icons.Rounded.PhoneAndroid, null, tint = if (there) Accent else Dim, modifier = Modifier.size(28.dp))
            }
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(o.name, color = Ink, fontSize = 21.sp, lineHeight = 26.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-.3).sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Text(wayWords(way, phones.radio.stage == Radio.Stage.ON) + if (there) "" else ". It gets it when SyncPad is opened there", color = Dim, fontSize = 14.sp, lineHeight = 19.sp)
            }
            Turning(open)
        }
        Folds(open) {
            if (naming) Rename(o.name, { naming = false }) { phones.rename(o.id, it); naming = false }
            else RowItem("Rename", null, Icons.Rounded.Edit, onTap = { naming = true })
            Toggle("Always accept", "What it sends is saved here without asking.", o.auto) { phones.always(o.id, it) }
            RowItem("Forget this phone", null, Icons.Rounded.LinkOff, Warn, { leaving = true })
        }
    }
    val photos = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia()) { phones.chosen(it) }
    val files = rememberLauncherForActivityResult(ActivityResultContracts.GetMultipleContents()) { phones.chosen(it) }
    Tiles({ phones.choosing = o.id; photos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo)) },
        { phones.choosing = o.id; files.launch("*/*") }, { phones.share.sendClip(o) })
    if (leaving) AlertDialog(onDismissRequest = { leaving = false }, shape = R24, title = { Text("Forget ${o.name}?") },
        text = { Body("The two phones cannot reach each other any more until you pair them again. Files that arrived stay.") },
        confirmButton = { TextButton({ leaving = false; phones.forget(o.id) }) { Text("Forget", color = Warn) } },
        dismissButton = { TextButton({ leaving = false }) { Text("Cancel", color = Dim) } })
}

/** The name is only this phone's word for the other one. */
@Composable
private fun Rename(old: String, close: () -> Unit, save: (String) -> Unit) = Column(Modifier.fillMaxWidth().padding(horizontal = 18.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
    var name by rememberSaveable { mutableStateOf(old) }
    val done = { if (name.isNotBlank()) save(name) }
    OutlinedTextField(name, { name = it.take(40) }, Modifier.fillMaxWidth(), singleLine = true, shape = R18, label = { Text("Name on this phone") },
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done), keyboardActions = KeyboardActions { done() })
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Action("Cancel", Modifier.weight(1f), onTap = close)
        Action("Save", Modifier.weight(1f), primary = true, enabled = name.isNotBlank(), onTap = done)
    }
}

/** Three big ones side by side, or, where the words would not fit, one below the other. */
@Composable
private fun Tiles(photos: () -> Unit, files: () -> Unit, clip: () -> Unit) = BoxWithConstraints(Modifier.fillMaxWidth()) {
    val three = listOf(Triple("Photos", Icons.Rounded.PhotoLibrary, photos), Triple("Files", Icons.Rounded.FolderOpen, files), Triple("Clipboard", Icons.Rounded.ContentPaste, clip))
    if (maxWidth / 3 < 106.dp * LocalDensity.current.fontScale) Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        three.forEach { (label, icon, go) ->
            Row(Modifier.fillMaxWidth().tap(R18, color = Accent, onTap = go).heightIn(min = 60.dp).padding(horizontal = 18.dp).semantics(mergeDescendants = true) { contentDescription = "Send $label" },
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                Icon(icon, null, tint = OnAccent, modifier = Modifier.size(26.dp))
                Text(label, color = OnAccent, fontSize = 18.sp, fontWeight = FontWeight.SemiBold)
            }
        }
    } else Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        three.forEach { (label, icon, go) ->
            Column(Modifier.weight(1f).tap(R24, color = Accent, onTap = go).padding(16.dp).semantics(mergeDescendants = true) { contentDescription = "Send $label" }) {
                Icon(icon, null, tint = OnAccent, modifier = Modifier.size(30.dp))
                Gap(26)
                Text(label, color = OnAccent, fontSize = 17.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
            }
        }
    }
}

/** From Android's share sheet: tap the phone it is for. */
@Composable
private fun SendTo(hub: Hub, what: P2p.Pending, others: List<Other>) {
    val phones = hub.phones
    val words = if (what.text != null) "the text" else if (what.uris.size == 1) "1 file" else "${what.uris.size} files"
    val any = phones.all.isNotEmpty() || others.isNotEmpty()
    Row(Modifier.fillMaxWidth().padding(start = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(if (any) "Send $words to" else "Pair a phone to send $words", color = Ink, fontSize = 20.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
        TextButton({ hub.p2p.pending = null }) { Text("Cancel", color = Dim) }
    }
    if (!any) return
    @Composable fun line(name: String, note: String, there: Boolean, go: () -> Unit) = RowItem(name, note, Icons.Rounded.PhoneAndroid, if (there) Accent else Dim, { hub.p2p.pending = null; go() },
        { Icon(Icons.AutoMirrored.Rounded.Send, "Send", tint = Accent, modifier = Modifier.size(22.dp)) })
    Card {
        phones.all.forEach { o -> val w = phones.way(o.id); line(o.name, wayWords(w, phones.radio.stage == Radio.Stage.ON) + if (w == Way.NONE) ". It gets it when SyncPad is opened there" else "", w != Way.NONE) { phones.send(o, what) } }
        others.forEach { o -> line(o.name, "Through your laptop", o.live) { if (what.text != null) hub.p2p.sendText(o, what.text) else hub.p2p.send(o, what.uris) } }
    }
}

/** The older way: phones that only the laptop knows. Small, and each opens when it is tapped. */
@Composable
private fun LaptopPhones(hub: Hub, others: List<Other>) = Card {
    val p = hub.p2p
    var open by rememberSaveable { mutableStateOf("") }
    val files = rememberLauncherForActivityResult(ActivityResultContracts.GetMultipleContents()) { p.chosen(it) }
    val photos = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia()) { p.chosen(it) }
    others.forEach { o ->
        Opens(o.name, if (o.live) null else "Not there now. It gets it when SyncPad is opened there", Icons.Rounded.PhoneAndroid, open == o.handle, if (o.live) Accent else Dim) { open = if (open == o.handle) "" else o.handle }
        Folds(open == o.handle) {
            RowItem("Photos", null, Icons.Rounded.PhotoLibrary, onTap = { p.choosing = o; photos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo)) })
            RowItem("Files", null, Icons.Rounded.FolderOpen, onTap = { p.choosing = o; files.launch("*/*") })
            RowItem("Clipboard", null, Icons.Rounded.ContentPaste, onTap = { p.sendClip(o) })
            if (o.auto) Toggle("Always accept", "What it sends is saved here without asking.", true) { p.always(o, it) }
        }
    }
}

/** Two phones without any network between them. Quiet: most people never need it. */
@Composable
private fun RadioRow(shell: Shell, to: Peer?) {
    val phones = shell.hub.phones
    val r = phones.radio
    // It searches only while somebody looks at it.
    DisposableEffect(r) { onDispose { if (r.stage == Radio.Stage.SEARCHING || r.stage == Radio.Stage.CONNECTING) r.stop() } }
    if (!r.possible) return
    val off = r.stage == Radio.Stage.OFF
    if (off && if (to == null) phones.wifi else phones.there(to.id)) return
    val go = { shell.allow(r.missing()) { ok -> if (ok) r.start(shell.hub.phoneName) else shell.hub.notice = "Android needs your permission to find phones nearby" } }
    if (off) return Row(Modifier.fillMaxWidth().tap(R18, color = Bg, onTap = go).heightIn(min = 48.dp).padding(horizontal = 12.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Icon(Icons.Rounded.WifiOff, null, tint = Dim, modifier = Modifier.size(20.dp))
        Text("No Wi-Fi? Connect the phones directly", color = Dim, fontSize = 15.sp, fontWeight = FontWeight.Medium, modifier = Modifier.weight(1f))
    }
    val (title, note) = when (r.stage) {
        Radio.Stage.SEARCHING -> "Looking for the other phone" to "Tap the same there too, and keep the phones close."
        Radio.Stage.CONNECTING -> "Connecting the phones" to "If one of them asks, allow it."
        Radio.Stage.ON -> "The phones are connected directly" to "No Wi-Fi needed."
        else -> "That did not work" to "Keep the phones close and try again on both."
    }
    Column(Modifier.fillMaxWidth().clip(R24).background(S1).padding(vertical = 6.dp).semantics { liveRegion = LiveRegionMode.Polite }) {
        RowItem(title, r.why.ifEmpty { note }, if (r.stage == Radio.Stage.FAILED) Icons.Rounded.ErrorOutline else Icons.Rounded.WifiTethering,
            when (r.stage) { Radio.Stage.ON -> Accent; Radio.Stage.FAILED -> Warn; else -> Ink }) 
        Row(Modifier.fillMaxWidth().padding(start = 18.dp, end = 18.dp, top = 4.dp, bottom = 12.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            if (r.stage == Radio.Stage.FAILED) Action("Try again", Modifier.weight(1f)) { go() }
            Action(when (r.stage) { Radio.Stage.ON -> "Disconnect"; Radio.Stage.FAILED -> "Close"; else -> "Cancel" }, Modifier.weight(1f)) { r.stop() }
        }
    }
}

// ---- things that open where they are

@Composable
private fun Turning(open: Boolean) {
    val turn by animateFloatAsState(if (open) 180f else 0f, label = "turn")
    Icon(Icons.Rounded.ExpandMore, null, tint = Dim, modifier = Modifier.size(24.dp).graphicsLayer { rotationZ = turn })
}

@Composable
private fun Opens(title: String, note: String?, icon: ImageVector, open: Boolean, tint: androidx.compose.ui.graphics.Color = Ink, onTap: () -> Unit) =
    Box(Modifier.semantics { stateDescription = if (open) "Open" else "Closed" }) { RowItem(title, note, icon, tint, onTap) { Turning(open) } }

@Composable
private fun ColumnScope.Folds(open: Boolean, content: @Composable ColumnScope.() -> Unit) =
    AnimatedVisibility(open, enter = expandVertically() + fadeIn(), exit = shrinkVertically() + fadeOut()) { Column(content = content) }

// ---- transfers

/** A row and who takes care of it. */
private class Line(val row: P2p.Row, val direct: Boolean)

/** Both kinds in one list, the newest first. Each list keeps its own order. */
private fun lines(direct: List<P2p.Row>, laptop: List<P2p.Row>): List<Line> {
    val out = ArrayList<Line>(direct.size + laptop.size)
    var i = 0; var k = 0
    while (i < direct.size || k < laptop.size)
        out += if (k >= laptop.size || i < direct.size && direct[i].at >= laptop[k].at) Line(direct[i++], true) else Line(laptop[k++], false)
    return out
}

@Composable
private fun Transfers(hub: Hub) {
    val p = hub.p2p
    val s = hub.phones.share
    val all = lines(s.rows, p.rows)
    if (all.isEmpty()) return
    var whole by rememberSaveable { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.weight(1f)) { Section("On its way and recent") }
        if (all.any { it.row.item.over }) TextButton({ p.clear(); s.clear() }) { Text("Clear", color = Dim) }
    }
    Card {
        // What still goes on is always shown.
        val some = if (whole || all.size <= 6) all else all.filterIndexed { i, l -> i < 5 || !l.row.item.over }
        some.forEach { l -> key(l.row) { PhoneRow(hub, l) } }
        if (some.size < all.size) TextButton({ whole = true }, Modifier.align(Alignment.CenterHorizontally)) { Text("Show ${all.size - some.size} more", color = Dim) }
    }
    if (all.any { !it.row.item.out && !it.row.item.clip && it.row.item.state == Item.DONE }) Body("Received files are in Downloads/SyncPad.", modifier = Modifier.padding(horizontal = 4.dp))
}

/** What [P2pWire] says for both kinds, without the laptop where there is none. */
private fun directWords(i: Item, there: Boolean) = when {
    i.state == Item.ASKING && i.out && !there -> "It gets it when SyncPad is opened there"
    i.state == Item.FAILED && i.why == "restarted" -> "${i.who} does not have it any more"
    i.state == Item.FAILED && i.why == "full" -> "There is no free space left"
    else -> P2pWire.words(i, there, online = true)
}

/** Straight to the other phone there is one way only, not one to the laptop and one from it. */
private fun directPart(i: Item, moved: Long) =
    if (i.over || i.clip || i.size <= 0 || i.state != Item.ACCEPTED) null else (maxOf(moved, i.given).toFloat() / i.size).coerceIn(0f, 1f)

@Composable
private fun PhoneRow(hub: Hub, l: Line) {
    val r = l.row
    val p = hub.p2p
    val s = hub.phones.share
    val i = r.item
    val there = if (l.direct) hub.phones.thereByName(i.who) else p.others?.any { it.name == i.who && it.live } == true
    val online = l.direct || hub.online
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
            val part = if (l.direct) directPart(i, r.moved) else P2pWire.part(i, r.moved)
            if (part != null) Bar(part)
            val words = if (r.lost && !i.over) "Goes on when the connection is back" else if (r.uri != null) "Saved, tap to open"
                else (if (l.direct) directWords(i, there) else P2pWire.words(i, there, online)) + if (part != null && online) ", ${(part * 100).toInt()}%" else ""
            Text(words, color = if (bad) Warn else Dim, fontSize = 13.sp, lineHeight = 17.sp, style = Numbers)
        }
        when {
            asks -> TextButton({ if (l.direct) s.askAgain(i.batch) else p.askAgain(i.batch) }) { Text("Answer", color = Accent) }
            !i.over -> Box(Modifier.size(48.dp).tap(CircleShape) { if (l.direct) s.cancel(r) else p.cancel(r) }, contentAlignment = Alignment.Center) { Icon(Icons.Rounded.Close, "Cancel", tint = Dim, modifier = Modifier.size(20.dp)) }
            bad && r.canResend -> TextButton({ if (l.direct) s.resend(listOf(r)) else p.resend(listOf(r)) }) { Text("Try again", color = Accent) }
            else -> Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) {
                Icon(if (bad) Icons.Rounded.ErrorOutline else Icons.Rounded.CheckCircle, null, tint = if (bad) Dim else Accent, modifier = Modifier.size(22.dp))
            }
        }
    }
}

// ---- questions

/** Another phone wants to send something here, or the laptop's window asks for the clipboard. One dialog at a time. */
@Composable
fun PhoneQuestions(hub: Hub) {
    val p = hub.p2p
    val s = hub.phones.share
    if (hub.phones.pairing.step != null) return
    // The one on the screen stays there when another one comes: nobody should answer something else than what they read.
    var shown by remember { mutableStateOf<String?>(null) }
    val all = s.questions.map { it to true } + p.questions.map { it to false }
    val next = all.firstOrNull { (q, direct) -> q.batch == shown && q.batch == (if (direct) s.question else p.question)?.batch }
        ?: s.question?.let { it to true } ?: p.question?.let { it to false }
    SideEffect { shown = next?.first?.batch }
    if (next != null) {
        val (q, direct) = next
        key(q.batch) {
            Question(q, p.title(q), { ok, always -> if (direct) s.answer(q, ok, always) else p.answer(q, ok, always) }) { if (direct) s.putOff(q) else p.putOff(q) }
        }
        return
    }
    p.wantsClip?.let { o ->
        AlertDialog(onDismissRequest = { p.dropClip() }, shape = R24, title = { Text("Send the clipboard to ${o.name}?") },
            text = { Body("The text you copied last on this phone goes to ${o.name}, through the laptop.") },
            confirmButton = { TextButton({ p.sendClip(o) }) { Text("Send") } },
            dismissButton = { TextButton({ p.dropClip() }) { Text("Not now", color = Dim) } })
    }
}

@Composable
internal fun Question(q: P2p.Question, title: String, answer: (Boolean, Boolean) -> Unit, putOff: () -> Unit) {
    var always by remember { mutableStateOf(false) }
    AlertDialog(onDismissRequest = putOff, shape = R24, title = { Text(title) },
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
        confirmButton = { TextButton({ answer(true, always) }) { Text("Accept") } },
        dismissButton = { TextButton({ answer(false, false) }) { Text("Decline", color = Dim) } })
}
