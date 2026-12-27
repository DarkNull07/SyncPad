package dev.syncpad.app.ui

import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.VolumeOff
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.syncpad.app.Hub
import dev.syncpad.app.net.Mode
import dev.syncpad.app.net.Phase
import dev.syncpad.app.peer.Way

/** Where the pages of the More tab lead. */
class Ways(val open: (String) -> Unit, val modes: () -> Unit, val find: () -> Unit)

@Composable
fun MorePage(shell: Shell, ways: Ways) = Page {
    val hub = shell.hub
    UpdateCard(shell)
    Devices(hub, ways)
    Quick(shell, ways.open)
    val open = ways.open
    val tiles = listOf(
        Place("Laptop files", "Browse, preview, save", Icons.Rounded.FolderOpen) { open("browse") },
        Place("Share", "Send files and clipboard", Icons.Rounded.SwapVert) { open("files") },
        Place("Media", "Playback and power", Icons.Rounded.PlayCircle) { open("remote") },
        Place("Gamepad", if (hub.usingBt) "Real controller" else "Sends keyboard keys", Icons.Rounded.SportsEsports) { open("gamepad") },
        Place("Share screen", if (hub.mirror.sharing) "Your laptop sees it now" else "This phone on the laptop", Icons.Rounded.MobileScreenShare, hub.mirror.sharing) { open("mirror") },
        Place("Phones", if (hub.phones.all.isEmpty()) "Send to another phone" else hub.phones.all.joinToString(", ") { it.name }, Icons.Rounded.SendToMobile) { open("p2p") },
        Place("Send with a code", if (hub.codes.live) "Going on now" else "Any size, to anyone", Icons.Rounded.QrCode2, hub.codes.live) { open("send") },
        Place("Clipboard history", "What you copied", Icons.Rounded.ContentPasteSearch) { open("clips") },
        Place("On the laptop", if (hub.current in hub.mayNotes) "Notifications are shown there" else "Notifications and photos", Icons.Rounded.NotificationsActive) { open("notes") },
        Place("Internet speed", hub.netSpeed.down?.let { "Last: %.0f Mbit/s".format(it) } ?: "Download, upload, ping", Icons.Rounded.Speed) { open("speed") },
    )
    tiles.chunked(2).forEach { two ->
        Row(Modifier.fillMaxWidth().height(IntrinsicSize.Max), horizontalArrangement = Arrangement.spacedBy(12.dp)) { two.forEach { Tile(it, Modifier.weight(1f).fillMaxHeight()) } }
    }
    val recent = hub.transfers.filter { it.running } + hub.transfers.filter { !it.running }
    if (recent.isNotEmpty()) {
        Section("Recent files")
        Card { recent.take(3).forEach { TransferRow(hub, it) } }
    }
    Card {
        RowItem("Connection", when { hub.usingBt -> "Bluetooth"; hub.status.phase == Phase.CONNECTED -> "Connected over ${hub.status.via}"; else -> "Wi-Fi, USB and Bluetooth" }, Icons.Rounded.Cable, onTap = { open("connect") })
        RowItem("Settings", "Look, pointer, scrolling, gestures", Icons.Rounded.Tune, onTap = { open("settings") })
    }
}

private class Place(val title: String, val note: String, val icon: ImageVector, val live: Boolean = false, val go: () -> Unit)

@Composable
private fun Tile(p: Place, modifier: Modifier) = Column(modifier.tap(R24, onTap = p.go).border(1.dp, Edge, R24).padding(14.dp), verticalArrangement = Arrangement.SpaceBetween) {
    Badge(p.icon, if (p.live) Accent else Ink)
    Column(Modifier.padding(top = 14.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(p.title, color = Ink, fontSize = 17.sp, lineHeight = 21.sp, fontWeight = FontWeight.Bold, letterSpacing = (-.2).sp)
        Text(p.note, color = Dim, fontSize = 13.sp, lineHeight = 17.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
private fun UpdateCard(shell: Shell) {
    val hub = shell.hub
    val v = hub.update ?: return
    val p = hub.updating
    Column(Modifier.fillMaxWidth().tap(R24, enabled = p == null, color = Accent, held = Accent.copy(alpha = .82f)) { hub.installUpdate(shell) }.padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            Icon(Icons.Rounded.SystemUpdate, null, tint = OnAccent, modifier = Modifier.size(26.dp))
            Column(Modifier.weight(1f)) {
                Text(if (p == null) "SyncPad $v is out" else "Updating to $v", color = OnAccent, fontSize = 17.sp, fontWeight = FontWeight.Bold)
                Text(when {
                    p == null -> "Tap to update. Your laptops and settings stay."
                    p > 1f -> "Installing"
                    else -> "Downloading, ${(p * 100).toInt()}%"
                }, color = OnAccent.copy(alpha = .75f), fontSize = 13.sp, style = Numbers)
            }
        }
        if (p != null) Box(Modifier.fillMaxWidth().height(4.dp).clip(CircleShape).background(OnAccent.copy(alpha = .2f))) {
            Box(Modifier.fillMaxWidth(p.coerceIn(0f, 1f)).fillMaxHeight().clip(CircleShape).background(OnAccent))
        }
    }
}

// ---- the devices, as on the laptop's Overview

private enum class Wire { CABLE, AIR, NET, AWAY }

/** A device beside this phone. [x], [y]: where its middle is, as parts of the stage. */
private class Node(val name: String, val note: String, val laptop: Boolean, val wire: Wire, val tag: String?, val slow: Boolean, val go: () -> Unit) { var x = 0f; var y = 0f }

@Composable
private fun Devices(hub: Hub, ways: Ways) {
    val s = hub.status
    val nodes = buildList {
        if (hub.usingBt) add(Node(hub.hid.name, "Connected", true, Wire.AIR, "Bluetooth", false, ways.modes))
        hub.laptops.sortedByDescending { it.hostId == hub.current }.forEach { l ->
            val here = l.hostId == hub.current
            if (here && hub.usingBt && s.phase != Phase.CONNECTED) return@forEach
            if (here && s.phase == Phase.CONNECTED) add(Node(l.name, "Connected", true, when { s.via == "USB" -> Wire.CABLE; s.via.startsWith("Internet") -> Wire.NET; else -> Wire.AIR },
                s.via.substringBefore(',').substringBefore(" ") + if (s.rtt >= 0) " · ${s.rtt} ms" else "", s.unsteady, ways.modes))
            else add(Node(l.name, if (!here) "Tap to use" else if (s.phase == Phase.SEARCHING) "Searching" else "Not connected", true, Wire.AWAY, null, false) { if (here) ways.modes() else hub.select(l) })
        }
        hub.phones.all.forEach { p ->
            val w = hub.phones.way(p.id)
            add(Node(p.name, if (w == Way.NONE) "Not there now" else "Connected", false, when (w) { Way.NONE -> Wire.AWAY; Way.RELAY -> Wire.NET; else -> Wire.AIR }, null, false) { hub.phones.picked = p.id; ways.open("p2p") })
        }
    }.sortedBy { it.wire == Wire.AWAY }.take(4)
    if (nodes.isEmpty()) return
    val me = when (nodes.size) { 1 -> .77f to .4f; 2 -> .5f to .4f; else -> .5f to .44f }
    listOf(listOf(.25f to .4f), listOf(.18f to .4f, .82f to .4f), listOf(.18f to .19f, .82f to .19f, .18f to .67f), listOf(.18f to .19f, .82f to .19f, .18f to .67f, .82f to .67f))[nodes.size - 1]
        .forEachIndexed { i, (x, y) -> nodes[i].x = x; nodes[i].y = y }
    val scale = LocalDensity.current.fontScale.coerceIn(1f, 1.4f)
    val live = nodes.any { it.wire != Wire.AWAY }
    val phase = if (live) rememberRounds(1500, 8, nodes.map { it.name to it.wire }) else null
    Column(Modifier.fillMaxWidth().clip(R24).background(Hero).border(1.dp, HeroLine, R24)) {
        BoxWithConstraints(Modifier.fillMaxWidth().height((if (nodes.size > 2) 290.dp else 172.dp) * scale)) {
            val w = maxWidth; val h = maxHeight
            // Beside one laptop there is room on the wire; otherwise the way and its delay take the place of "Connected".
            val roomy = nodes.size == 1 && w / LocalDensity.current.fontScale > 320.dp
            val acc = Accent; val ink = HeroInk; val away = Deep3
            Canvas(Modifier.fillMaxSize()) {
                val dot = Color.White.copy(alpha = .055f); val step = 22.dp.toPx()
                var gy = step / 2; while (gy < size.height) { var gx = step / 2; while (gx < size.width) { drawCircle(dot, 1.dp.toPx(), Offset(gx, gy)); gx += step }; gy += step }
                nodes.forEach { n ->
                    val a = Offset(n.x * size.width, n.y * size.height); val b = Offset(me.first * size.width, me.second * size.height)
                    val path = Path().apply { moveTo(a.x, a.y); val m = (a.x + b.x) / 2; cubicTo(m, a.y, m, b.y, b.x, b.y) }
                    val dash = when (n.wire) { Wire.CABLE -> null; Wire.AIR -> PathEffect.dashPathEffect(floatArrayOf(9.dp.toPx(), 7.dp.toPx())); Wire.NET -> PathEffect.dashPathEffect(floatArrayOf(1f, 8.dp.toPx())); Wire.AWAY -> PathEffect.dashPathEffect(floatArrayOf(3.dp.toPx(), 8.dp.toPx())) }
                    drawPath(path, if (n.wire == Wire.AWAY) away else acc, style = Stroke((if (n.wire == Wire.NET) 3.5.dp else 2.5.dp).toPx(), cap = StrokeCap.Round, pathEffect = dash))
                    if (n.wire != Wire.AWAY && phase != null) { val gap = 35.dp.toPx()
                        drawPath(path, ink, style = Stroke(6.dp.toPx(), cap = StrokeCap.Round, pathEffect = PathEffect.dashPathEffect(floatArrayOf(1f, gap - 1f), phase.value * gap))) }
                }
            }
            nodes.forEach { n -> Device(n.name, if (roomy) n.note else n.tag ?: n.note, n.laptop, n.wire != Wire.AWAY, false, w * n.x, h * n.y, (w * if (nodes.size == 1) .44f else .34f).coerceAtMost(170.dp), n.go) }
            Device("This phone", null, false, true, true, w * me.first, h * me.second, (w * if (nodes.size == 1) .42f else .3f).coerceAtMost(150.dp), null) { if (hub.battery in 0..100) Battery(hub.battery, hub.charging) }
            nodes.forEach { n -> if (n.tag != null && roomy) Box(Modifier.centre(w * ((n.x + me.first) / 2), h * ((n.y + me.second) / 2))) {
                Text(n.tag, color = if (n.slow) Color(0xFFFFB454) else HeroInk, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, style = Numbers, maxLines = 1,
                    modifier = Modifier.clip(Pill).background(Hero).padding(4.dp).clip(Pill).background(Deep2).padding(horizontal = 11.dp, vertical = 5.dp))
            } }
        }
        Row(Modifier.fillMaxWidth().padding(start = 18.dp, end = 12.dp, bottom = 12.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            val (a, b) = when {
                hub.usingBt -> "Connected" to "A mouse and keyboard. No files or screen."
                s.phase == Phase.CONNECTED && s.unsteady -> "This Wi-Fi keeps pausing" to "A cable or Bluetooth is smoother."
                s.phase == Phase.CONNECTED -> "Connected" to when { s.via == "USB" -> "By cable, the smoothest way."; s.via.startsWith("Internet") -> "Over the internet."; else -> "On the same Wi-Fi." }
                hub.laptops.isEmpty() -> "No laptop yet" to "Scan the code in SyncPad on the laptop."
                s.phase == Phase.SEARCHING -> "Looking for ${hub.laptopName}" to "Open SyncPad there, on the same Wi-Fi or a cable."
                else -> "Not connected" to "Choose how to connect."
            }
            Column(Modifier.weight(1f)) {
                Text(a, color = HeroInk, fontSize = 17.sp, lineHeight = 21.sp, fontWeight = FontWeight.Bold, letterSpacing = (-.2).sp)
                Text(b, color = HeroDim, fontSize = 13.sp, lineHeight = 17.sp)
            }
            Box(Modifier.tap(Pill, color = Accent, held = Accent.copy(alpha = .8f)) { if (hub.laptops.isEmpty()) ways.open("connect") else ways.modes() }.heightIn(min = 44.dp).padding(horizontal = 18.dp), contentAlignment = Alignment.Center) {
                Text(if (hub.laptops.isEmpty()) "Connect" else "Change", color = OnAccent, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
            }
        }
    }
}

/** Puts the middle of something at a point, or with [down] what is that far below its top. */
private fun Modifier.centre(x: Dp, y: Dp, down: Dp? = null) = layout { m, c ->
    val p = m.measure(c.copy(minWidth = 0, minHeight = 0))
    layout(p.width, p.height) { p.place(x.roundToPx() - p.width / 2, y.roundToPx() - (down?.roundToPx() ?: (p.height / 2))) }
}

@Composable
private fun Device(name: String, note: String?, laptop: Boolean, live: Boolean, own: Boolean, x: Dp, y: Dp, width: Dp, go: (() -> Unit)?, more: @Composable () -> Unit = {}) {
    val acc = Accent; val line = Deep3; val fill = Hero; val inner = Deep2
    Column(Modifier.centre(x, y, 41.dp).width(width).then(if (go != null) Modifier.tap(R18, color = Color.Transparent, held = Deep2, onTap = go) else Modifier).padding(vertical = 8.dp, horizontal = 4.dp).semantics(mergeDescendants = true) {},
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(3.dp)) {
        Canvas(Modifier.size(if (laptop) 92.dp else 44.dp, 66.dp)) { if (laptop) laptop(if (live) acc else line, inner, fill) else phone(if (own || live) acc else line, inner, fill) }
        Gap(3)
        Text(name, color = if (live) HeroInk else HeroDim, fontSize = 13.5.sp, lineHeight = 17.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
        if (note != null) Text(note, color = HeroDim, fontSize = 12.sp, lineHeight = 15.sp, maxLines = 1, textAlign = TextAlign.Center)
        more()
    }
}

private fun DrawScope.framed(at: Offset, s: Size, r: Float, line: Color, inner: Color, fill: Color) {
    val w = 2.dp.toPx(); val g = 3.5.dp.toPx()
    drawRoundRect(fill, at, s, CornerRadius(r))
    drawRoundRect(line, at + Offset(w / 2, w / 2), Size(s.width - w, s.height - w), CornerRadius(r), style = Stroke(w))
    drawRoundRect(inner, at + Offset(g, g), Size(s.width - 2 * g, s.height - 2 * g), CornerRadius((r - g / 2).coerceAtLeast(2f)))
}

private fun DrawScope.laptop(line: Color, inner: Color, fill: Color) {
    val lid = Size(size.width * .8f, size.height * .84f)
    framed(Offset((size.width - lid.width) / 2, 0f), lid, 7.dp.toPx(), line, inner, fill)
    drawRoundRect(line, Offset(0f, lid.height + 3.dp.toPx()), Size(size.width, 5.dp.toPx()), CornerRadius(3.dp.toPx()))
}

private fun DrawScope.phone(line: Color, inner: Color, fill: Color) {
    val s = Size(size.height * .5f, size.height)
    framed(Offset((size.width - s.width) / 2, 0f), s, 8.dp.toPx(), line, inner, fill)
}

@Composable
private fun Battery(level: Int, charging: Boolean) = Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
    val c = if (charging) Accent else if (level <= 15) Color(0xFFFF8A7A) else HeroDim
    Canvas(Modifier.size(22.dp, 10.dp).semantics { contentDescription = if (charging) "Charging" else "Battery" }) {
        val w = 1.5.dp.toPx(); val body = Size(size.width - 3.dp.toPx(), size.height)
        drawRoundRect(c, Offset(w / 2, w / 2), Size(body.width - w, body.height - w), CornerRadius(3.dp.toPx()), style = Stroke(w))
        drawRoundRect(c, Offset(2 * w, 2 * w), Size((body.width - 4 * w) * level / 100f, body.height - 4 * w), CornerRadius(1.dp.toPx()))
        drawRoundRect(c, Offset(body.width + 1.dp.toPx(), size.height * .3f), Size(2.dp.toPx(), size.height * .4f), CornerRadius(1.dp.toPx()))
    }
    Text("$level%", color = c, fontSize = 12.sp, lineHeight = 15.sp, fontWeight = FontWeight.SemiBold, style = Numbers)
}

// ---- quick actions

/** One tap for what is done most. Only what works right now. */
@Composable
private fun Quick(shell: Shell, open: (String) -> Unit) {
    val hub = shell.hub
    if (!hub.online) return
    val photos = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia()) { if (it.isNotEmpty()) hub.upload(it) }
    val files = rememberLauncherForActivityResult(ActivityResultContracts.GetMultipleContents()) { if (it.isNotEmpty()) hub.upload(it) }
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        @Composable fun chip(label: String, icon: ImageVector, go: () -> Unit) = Row(Modifier.tap(Pill) { shell.haptic(8); go() }.border(1.dp, Edge, Pill).heightIn(min = 48.dp).padding(start = 14.dp, end = 18.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(9.dp)) {
            Icon(icon, null, tint = Ink, modifier = Modifier.size(19.dp))
            Text(label, color = Ink, fontSize = 14.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
        }
        chip("Send photos", Icons.Rounded.PhotoLibrary) { photos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo)) }
        chip("Send files", Icons.Rounded.UploadFile) { files.launch("*/*") }
        chip("Send clipboard", Icons.Rounded.ContentPaste) { hub.sendClip() }
        chip("Lock laptop", Icons.Rounded.Lock) { hub.system("lock") }
        if (hub.mirror.sharing) chip("Stop sharing", Icons.Rounded.StopScreenShare) { hub.mirror.stop("user") } else chip("Show my screen", Icons.Rounded.MobileScreenShare) { open("mirror"); hub.mirror.start() }
    }
}

// ---- search

/** One thing the search can find. [words]: what else people call it. */
internal class Found(val title: String, val group: String, val icon: ImageVector, val words: String = "", val go: () -> Unit)

/** The best first: the start of the name, then the start of a word in it, then anything else that has all the words. */
internal fun find(all: List<Found>, text: String): List<Found> {
    val parts = text.lowercase().split(' ').filter { it.isNotEmpty() }
    if (parts.isEmpty()) return all
    fun score(f: Found): Int {
        val t = f.title.lowercase(); val rest = "$t ${f.words} ${f.group}".lowercase()
        if (parts.any { it !in rest }) return 9
        return if (t.startsWith(parts[0])) 0 else if (t.contains(" " + parts[0])) 1 else if (parts[0] in t) 2 else 3
    }
    return all.map { it to score(it) }.filter { it.second < 9 }.sortedBy { it.second }.map { it.first }
}

/** Pages, switches and things to do on the laptop, found by name: the phone's Ctrl K. */
internal fun places(shell: Shell, tab: (Tab) -> Unit, sub: (String) -> Unit, setting: (String) -> Unit): List<Found> = buildList {
    val hub = shell.hub
    fun page(t: String, icon: ImageVector, words: String, go: () -> Unit) = add(Found(t, "Page", icon, words, go))
    page("Pad", Icons.Rounded.TouchApp, "trackpad mouse keyboard touchpad") { tab(Tab.PAD) }
    page("Air mouse", Icons.Rounded.ControlCamera, "pointer gyroscope slides presentation laser") { tab(Tab.AIR) }
    page("Laptop screen", Icons.Rounded.DesktopWindows, "view watch remote desktop monitor") { tab(Tab.SCREEN) }
    page("Deck", Icons.Rounded.GridView, "shortcuts keys macros buttons") { tab(Tab.DECK) }
    page("Laptop files", Icons.Rounded.FolderOpen, "browse download folder explorer") { sub("browse") }
    page("Share", Icons.Rounded.SwapVert, "send upload photos files clipboard transfer") { sub("files") }
    page("Media", Icons.Rounded.PlayCircle, "music volume play pause power sleep unlock") { sub("remote") }
    page("Gamepad", Icons.Rounded.SportsEsports, "controller games joystick") { sub("gamepad") }
    page("Share screen", Icons.Rounded.MobileScreenShare, "mirror cast show control this phone") { sub("mirror") }
    page("Phones", Icons.Rounded.SendToMobile, "pair another phone show my code scan nearby") { sub("p2p") }
    page("Send with a code", Icons.Rounded.QrCode2, "big large file link qr download get receive friend anyone") { sub("send") }
    page("Clipboard history", Icons.Rounded.ContentPasteSearch, "copied paste") { sub("clips") }
    page("On the laptop", Icons.Rounded.NotificationsActive, "notifications messages reply calls photos start menu panel phone link") { sub("notes") }
    page("Internet speed", Icons.Rounded.Speed, "speed test download upload ping") { sub("speed") }
    page("Connection", Icons.Rounded.Cable, "wifi usb bluetooth pair laptop scan code hotspot internet") { sub("connect") }
    page("Settings", Icons.Rounded.Tune, "options preferences gestures update version") { sub("settings") }
    if (hub.connected) {
        fun run(t: String, icon: ImageVector, words: String, go: () -> Unit) = add(Found(t, "On the laptop", icon, words, go))
        hub.deck.forEach { k -> run(k.label, deckIcon(k.type), "deck shortcut " + k.value.take(60)) { hub.run(k) } }
        run("Play or pause", Icons.Rounded.PlayArrow, "music media") { hub.combo("play_pause") }
        run("Mute", Icons.AutoMirrored.Rounded.VolumeOff, "sound volume") { hub.combo("mute") }
        run("Show the desktop", Icons.Rounded.DesktopWindows, "minimize windows") { hub.combo("win", "d") }
        if (hub.online) {
            run("Lock laptop", Icons.Rounded.Lock, "secure") { hub.system("lock") }
            run("Turn the laptop's screen off", Icons.Rounded.DesktopAccessDisabled, "monitor display") { hub.system("monitor_off") }
            run("Send clipboard", Icons.Rounded.ContentPaste, "copy paste text") { hub.sendClip() }
        }
    }
    hub.laptops.filter { it.hostId != hub.current }.forEach { l -> add(Found("Switch to ${l.name}", "Laptop", Icons.Rounded.Laptop, "use connect") { hub.select(l) }) }
    hub.phones.all.forEach { p -> add(Found(p.name, "Phone", Icons.Rounded.PhoneAndroid, "send") { hub.phones.picked = p.id; sub("p2p") }) }
    listOf("Theme" to "dark light appearance colour color look", "Speed" to "pointer cursor", "Acceleration" to "pointer", "Smoothing" to "jitter pointer", "Air mouse" to "speed pointer", "Bluetooth speed" to "pointer",
        "Game mode" to "raw motion", "Scroll speed" to "", "Natural scrolling" to "direction reverse", "Tap to click" to "", "Vibration" to "haptics", "Volume keys control the laptop" to "sound buttons",
        "Check for updates" to "version new").forEach { (t, w) -> add(Found(t, "Setting", Icons.Rounded.Tune, w) { setting(t) }) }
}

@Composable
internal fun Finder(all: List<Found>, close: () -> Unit) {
    var words by remember { mutableStateOf("") }
    val hits = remember(words, all) { find(all, words) }
    val at = remember { FocusRequester() }
    LaunchedEffect(Unit) { at.requestFocus() }
    BackHandler(onBack = close)
    fun go(f: Found) { close(); f.go() }
    Column(Modifier.fillMaxSize().background(Bg)) {
        Row(Modifier.fillMaxWidth().background(Deep).statusBarsPadding().height(64.dp).padding(start = 4.dp, end = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(48.dp).tap(CircleShape, color = Deep, held = Deep3, onTap = close), contentAlignment = Alignment.Center) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, "Back", tint = Color.White, modifier = Modifier.size(24.dp)) }
            Row(Modifier.weight(1f).height(44.dp).clip(R12).background(Deep2).padding(horizontal = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.weight(1f)) {
                    if (words.isEmpty()) Text("Pages, settings, shortcuts", color = BarInk, fontSize = 16.sp, maxLines = 1)
                    BasicTextField(words, { words = it.take(60) }, Modifier.fillMaxWidth().focusRequester(at).semantics { contentDescription = "Search SyncPad" }, singleLine = true, cursorBrush = SolidColor(Accent),
                        textStyle = TextStyle(color = Color.White, fontSize = 16.sp), keyboardOptions = KeyboardOptions(imeAction = ImeAction.Go), keyboardActions = KeyboardActions { hits.firstOrNull()?.let(::go) })
                }
                if (words.isNotEmpty()) Icon(Icons.Rounded.Close, "Clear", tint = BarInk, modifier = Modifier.clip(CircleShape).tap(CircleShape, color = Color.Transparent, held = Deep3) { words = "" }.padding(8.dp).size(18.dp))
            }
        }
        if (hits.isEmpty()) Body("Nothing found. Try another word.", modifier = Modifier.padding(24.dp))
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(12.dp)) {
            itemsIndexed(hits) { i, f ->
                // The first one is what Enter takes.
                val first = i == 0 && words.isNotBlank()
                Row(Modifier.fillMaxWidth().tap(R18, color = if (first) Accent else Bg, held = if (first) Accent.copy(alpha = .8f) else S3) { go(f) }.heightIn(min = 56.dp).padding(horizontal = 10.dp, vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                    Box(Modifier.size(38.dp).clip(R12).background(if (first) OnAccent.copy(alpha = .1f) else S1), contentAlignment = Alignment.Center) { Icon(f.icon, null, tint = if (first) OnAccent else Ink, modifier = Modifier.size(20.dp)) }
                    Text(f.title, color = if (first) OnAccent else Ink, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                    Text(f.group, color = if (first) OnAccent.copy(alpha = .7f) else Dim, fontSize = 13.sp)
                }
            }
        }
    }
}
