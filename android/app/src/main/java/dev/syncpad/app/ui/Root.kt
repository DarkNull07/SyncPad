package dev.syncpad.app.ui

import androidx.compose.material.icons.rounded.LightMode
import androidx.compose.material.icons.rounded.DarkMode
import androidx.compose.material.icons.rounded.Search
import androidx.compose.ui.graphics.Color
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.border
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.animateColorAsState
import android.content.res.Configuration
import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.AutoMode
import androidx.compose.material.icons.rounded.Bluetooth
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ControlCamera
import androidx.compose.material.icons.rounded.DesktopWindows
import androidx.compose.material.icons.rounded.GridView
import androidx.compose.material.icons.rounded.MoreHoriz
import androidx.compose.material.icons.rounded.TouchApp
import androidx.compose.material.icons.rounded.Usb
import androidx.compose.material.icons.rounded.Wifi
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.syncpad.app.Hub
import dev.syncpad.app.net.HidPhase
import dev.syncpad.app.net.Mode
import dev.syncpad.app.net.Phase
import kotlinx.coroutines.delay

/** What the screens need from the activity. */
interface Shell : dev.syncpad.app.Care.Face {
    val hub: Hub
    fun haptic(ms: Int)
    fun scan()
    /** The same scanner, opened to pair another phone. */
    fun scanPhone() {}
    /** And for a code that gives files. */
    fun scanCode() {}
    /** Asks for the Android permissions of [needed] that are missing, then goes on. */
    fun allow(needed: List<String>, then: (Boolean) -> Unit) = then(true)
    fun paste()
    fun landscape(on: Boolean)
    fun enableBluetooth()
    fun discoverable()
    fun allowFiles()
    /** Runs [then] once the person proved it is them (fingerprint or screen lock). */
    fun confirm(reason: String, then: () -> Unit) {}
    /** Opens Android's page for letting SyncPad install its own updates. */
    fun allowInstalls() {}
    /** Shows Android's own question about sharing the screen. The answer goes to hub.mirror. */
    fun askScreen() {}
    /** Shows Android's own question for hearing other apps. Ends in hub.mirror.soundAnswered. */
    fun askSound() {}
    /** Gets the add-on app that lets the laptop control this phone. */
    fun installAddon() {}
    /** Opens the place where Android lets the person switch the add-on on. */
    fun openAddonSettings() {}
    /** Opens Android's page where the person can let SyncPad run in the background. */
    fun openBatterySettings() {}
    /** Opens Android's page where the person can let SyncPad see the notifications. */
    fun allowNotes() {}
    /** Hides Android's status and navigation bars; a swipe from the edge shows them for a moment. */
    fun immersive(on: Boolean) {}
}

enum class Tab(val label: String, val icon: ImageVector) {
    PAD("Pad", Icons.Rounded.TouchApp), AIR("Air", Icons.Rounded.ControlCamera), SCREEN("Screen", Icons.Rounded.DesktopWindows),
    DECK("Deck", Icons.Rounded.GridView), MORE("More", Icons.Rounded.MoreHoriz)
}

private val Titles = mapOf("remote" to "Media", "files" to "Share", "browse" to "Laptop files", "connect" to "Connection", "settings" to "Settings", "speed" to "Internet speed", "mirror" to "Share screen", "p2p" to "Phones", "send" to "Send with a code", "clips" to "Clipboard history", "notes" to "On the laptop")

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun Root(shell: Shell, start: Tab = Tab.PAD, startSub: String? = null) = Theme(shell.hub.theme) {
    var tab by rememberSaveable { mutableStateOf(start) }
    var sub by rememberSaveable { mutableStateOf(startSub) }
    val hub = shell.hub
    val keep = remember { ScreenKeeper() }
    DisposableEffect(Unit) { onDispose { keep.release() } }
    val paired = hub.laptops.isNotEmpty() || hub.hid.phase == HidPhase.CONNECTED || hub.mode == Mode.BT
    val full = sub == "gamepad"
    var choosing by remember { mutableStateOf(false) }
    var finding by remember { mutableStateOf(false) }
    val bar = remember { BarState() }
    val target = remember { Target() }
    val ime = WindowInsets.isImeVisible
    // The laptop's screen can have the whole display. Sideways it does from the start: there is no height to spare.
    val sideways = LocalConfiguration.current.orientation == Configuration.ORIENTATION_LANDSCAPE
    var fullTall by rememberSaveable { mutableStateOf(false) }
    var fullWide by rememberSaveable { mutableStateOf(true) }
    val fullScreen = if (sideways) fullWide else fullTall
    val bare = tab == Tab.SCREEN && sub == null && paired && (fullScreen || sideways && ime)
    // Pages for the fingers may be dimmed when none touches them.
    val fingers = sub == null && (tab == Tab.PAD || tab == Tab.DECK) && paired
    DisposableEffect(fingers) { hub.care.pad = fingers; onDispose { hub.care.pad = false } }
    val inHand = sub == null && tab == Tab.AIR && paired
    DisposableEffect(inHand) { hub.care.hand = inHand; onDispose { hub.care.hand = false } }
    DisposableEffect(bare) { shell.immersive(bare); onDispose { if (bare) shell.immersive(false) } }
    // Once per connection, and only if it lasts: a passing hiccup is not news.
    LaunchedEffect(hub.status.phase, hub.status.unsteady, hub.usingBt) {
        if (hub.status.phase == Phase.CONNECTED && hub.status.unsteady && !hub.usingBt && !hub.toldUnsteady) {
            delay(4000)
            hub.toldUnsteady = true
            hub.notice = "This Wi-Fi keeps pausing. USB or Bluetooth will be smoother."
        }
    }
    LaunchedEffect(hub.notice) { if (hub.notice != null) { delay(2600); hub.notice = null } }

    // Before the pages, so a page with its own back handling is asked first.
    if (sub != null) BackHandler { sub = null }
    CompositionLocalProvider(LocalBar provides bar, LocalTarget provides target) { Box(Modifier.fillMaxSize().background(if (bare || full) Hero else Bg)) {
        // While two phones are being paired, TalkBack sees only that.
        Column(Modifier.fillMaxSize().then(if (full || bare) Modifier.systemBarsPadding() else Modifier.windowInsetsPadding(WindowInsets.systemBars.only(WindowInsetsSides.Horizontal)))
            .then(if (ime) Modifier.imePadding() else Modifier).then(if (hub.phones.pairing.step != null || finding) Modifier.clearAndSetSemantics {} else Modifier)) {
            if (!full) AnimatedVisibility(!bare, enter = expandVertically(tween(160)) + fadeIn(tween(160)), exit = shrinkVertically(tween(160)) + fadeOut(tween(90))) {
                Header(hub, sub?.let { Titles[it] }, bar.owner == null || bar.past, sub != "p2p" && sub != "send", if (tab == Tab.MORE && sub == null) ({ finding = true }) else null, { sub = null }) { choosing = true }
            }
            val needs = when {
                sub == "browse" -> "files"
                sub == "clips" -> "clip"
                sub == "remote" || sub == "gamepad" || sub == null && tab in setOf(Tab.PAD, Tab.AIR, Tab.DECK) || sub == null && tab == Tab.SCREEN && hub.can.may("view") -> "control"
                else -> null
            }
            if (!bare && paired && needs != null && hub.online && !(needs == "control" && hub.usingBt) && !hub.can.may(needs)) CanBar(hub, needs)
            // The full screen has no room for the bar, but touches that do nothing need a word.
            val mute = bare && hub.online && !hub.usingBt && hub.can.may("view") && !hub.can.may("control")
            LaunchedEffect(mute) { if (mute) hub.notice = canWords(hub, "control") }
            // Keyed on what is shown. Fades are short: switching must feel instant.
            AnimatedContent(sub ?: if (!paired && tab != Tab.MORE) "welcome" else tab.name, Modifier.weight(1f).fillMaxWidth(),
                transitionSpec = { (fadeIn(tween(150)) + slideInVertically(tween(320, easing = Ease)) { it / 60 }) togetherWith fadeOut(tween(70)) }, label = "page") { page ->
                when (page) {
                    "welcome" -> Welcome(shell, { tab = Tab.MORE; sub = "p2p" }) { tab = Tab.MORE; sub = "connect" }
                    "remote" -> MediaPage(shell)
                    "gamepad" -> GamepadPage(shell) { sub = null }
                    "files" -> SharePage(shell)
                    "browse" -> FilesPage(hub)
                    "connect" -> ConnectPage(shell)
                    "settings" -> SettingsPage(shell)
                    "speed" -> SpeedPage(hub)
                    "mirror" -> MirrorPage(shell)
                    "p2p" -> PhonesPage(shell)
                    "notes" -> NotesPage(shell)
                    "clips" -> ClipsPage(shell)
                    "send" -> SendPage(shell)
                    Tab.PAD.name -> PadPage(shell)
                    Tab.AIR.name -> AirPage(shell)
                    Tab.SCREEN.name -> ScreenPage(shell, fullScreen, keep, transition.targetState == androidx.compose.animation.EnterExitState.PostExit) { if (sideways) fullWide = it else fullTall = it }
                    Tab.DECK.name -> DeckPage(shell)
                    else -> MorePage(shell, Ways({ sub = it }, { choosing = true }, { finding = true }))
                }
            }
            if (!full && !ime) AnimatedVisibility(!bare, enter = expandVertically(tween(160)) + fadeIn(tween(160)), exit = shrinkVertically(tween(160)) + fadeOut(tween(90))) {
                Dock(tab) { tab = it; sub = null }
            }
        }
        AnimatedVisibility(choosing, enter = fadeIn(tween(120)), exit = fadeOut(tween(100))) {
            Box(Modifier.fillMaxSize().background(Scrim).clickable(remember { MutableInteractionSource() }, null) { choosing = false })
        }
        AnimatedVisibility(choosing, Modifier.align(Alignment.BottomCenter), enter = slideInVertically(tween(320, easing = Ease)) { it }, exit = slideOutVertically(tween(120)) { it }) {
            ModeSheet(shell, { choosing = false }) { choosing = false; tab = Tab.MORE; sub = "connect" }
        }
        if (choosing) BackHandler { choosing = false }
        PairSheet(shell)
        AnimatedVisibility(finding, enter = fadeIn(tween(120)) + slideInVertically(tween(300, easing = Ease)) { it / 30 }, exit = fadeOut(tween(100))) {
            val all = remember { places(shell, { tab = it; sub = null }, { tab = Tab.MORE; sub = it }) { tab = Tab.MORE; sub = "settings"; target.name = it } }
            Finder(all) { finding = false }
        }
        var shown by remember { mutableStateOf("") }
        hub.notice?.let { shown = it }
        AnimatedVisibility(hub.notice != null, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().imePadding().padding(bottom = 92.dp, start = 24.dp, end = 24.dp),
            enter = fadeIn() + slideInVertically { it / 2 }, exit = fadeOut() + slideOutVertically { it / 2 }) {
            Text(shown, color = Bg, fontSize = 15.sp, fontWeight = FontWeight.SemiBold,
                modifier = Modifier.clip(R24).background(Ink).padding(horizontal = 18.dp, vertical = 12.dp))
        }
    } }
    LaunchedEffect(hub.p2p.pending) { if (hub.p2p.pending != null) { tab = Tab.MORE; sub = "p2p" } }       // from the share sheet
    LaunchedEffect(hub.phones.wanted) { if (hub.phones.wanted) { tab = Tab.MORE; sub = "p2p"; hub.phones.wanted = false } }
    LaunchedEffect(hub.notes.wantsPage) { if (hub.notes.wantsPage) { tab = Tab.MORE; sub = "notes"; hub.notes.wantsPage = false } }
    LaunchedEffect(hub.codes.wanted) { if (hub.codes.wanted) { tab = Tab.MORE; sub = "send"; hub.codes.wanted = false } }
    PhoneQuestions(hub)
    if (hub.mirror.wantsStart) AlertDialog(onDismissRequest = { hub.mirror.allowStart(false) }, shape = R24,
        title = { Text("Show this screen on ${hub.laptopName}?") },
        text = { Body("The laptop sees everything on this screen until you stop it.") },
        confirmButton = { Yes("Start") { hub.mirror.allowStart(true) } },
        dismissButton = { No("Not now") { hub.mirror.allowStart(false) } })
    if (hub.mirror.wantsControl) AlertDialog(onDismissRequest = { hub.mirror.allowControl(false) }, shape = R24,
        title = { Text("Let ${hub.laptopName} control this phone?") },
        text = { Body("While the screen is shared, it can tap, type and open anything here, as if it held the phone. You can turn this off under More, Share screen.") },
        confirmButton = { Yes("Allow") { hub.mirror.allowControl(true) } },
        dismissButton = { No("Not now") { hub.mirror.allowControl(false) } })
    if (hub.mirror.wantsSound) AlertDialog(onDismissRequest = { hub.mirror.allowSound(false) }, shape = R24,
        title = { Text("Play this phone's sound on ${hub.laptopName}?") },
        text = { Body(SoundWhy) },
        confirmButton = { Yes("Allow") { hub.mirror.allowSound(true) } },
        dismissButton = { No("Not now") { hub.mirror.allowSound(false) } })
    hub.pendingPair?.let { l ->
        AlertDialog(onDismissRequest = { hub.pendingPair = null }, shape = R24,
            title = { Text("Pair with ${l.name}?") },
            text = {
                val again = hub.laptops.firstOrNull { it.hostId == l.hostId }
                Body((if (again != null) "This replaces ${again.name}, which is already paired. " else "") +
                    "Only pair with a laptop that is showing this code right now. What you type and share in SyncPad will be sent to it.", if (again != null) Warn else Dim)
            },
            confirmButton = { Yes("Pair") { hub.pair(l) } },
            dismissButton = { No("Cancel") { hub.pendingPair = null } })
    }
}

/**
 * Black, like the title bar on the laptop. [title]: the page that is open, shown once its own heading is out of sight
 * ([small]). [find]: there is a search, as on the laptop.
 */
@Composable
private fun Header(hub: Hub, title: String?, small: Boolean, laptop: Boolean, find: (() -> Unit)?, back: () -> Unit, open: () -> Unit) {
    val s = hub.status
    val name = hub.laptops.firstOrNull { it.hostId == hub.current }?.name ?: "Laptop"
    val (icon, text) = when {
        hub.usingBt -> Icons.Rounded.Bluetooth to "Bluetooth"
        s.phase == Phase.CONNECTED -> (if (s.via == "USB") Icons.Rounded.Usb else Icons.Rounded.Wifi) to if (s.rtt >= 0) "${s.rtt} ms" else s.via
        s.phase == Phase.SEARCHING -> null to when (hub.mode) { Mode.USB -> "Finding USB"; Mode.WIFI -> "Finding Wi-Fi"; else -> "Searching" }
        else -> null to "Offline"
    }
    val here = if (hub.usingBt) hub.hid.name else if (hub.laptops.isEmpty()) "SyncPad" else name
    val low = LocalConfiguration.current.screenHeightDp < 480            // sideways: no height for a second row
    Column(Modifier.fillMaxWidth().background(Deep).statusBarsPadding()) {
        Row(Modifier.fillMaxWidth().height(58.dp).padding(start = if (title != null) 4.dp else 20.dp, end = 14.dp), verticalAlignment = Alignment.CenterVertically) {
            if (title != null) Box(Modifier.size(48.dp).tap(CircleShape, color = Deep, held = Deep3, onTap = back), contentAlignment = Alignment.Center) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, "Back", tint = Color.White, modifier = Modifier.size(24.dp))
            } else { Logo(); Gap(12) }
            AnimatedContent(if (title != null && small) title else here, Modifier.weight(1f), transitionSpec = { (fadeIn(tween(180)) + slideInVertically(tween(300, easing = Ease)) { it / 3 }) togetherWith fadeOut(tween(90)) }, label = "bar") {
                Text(it, color = Color.White, fontSize = 18.sp, fontWeight = FontWeight.Bold, letterSpacing = (-.2).sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            Gap(10)
            if (find != null && low) Box(Modifier.size(48.dp).tap(CircleShape, color = Deep, held = Deep3, onTap = find), contentAlignment = Alignment.Center) { Icon(Icons.Rounded.Search, "Search", tint = BarInk, modifier = Modifier.size(22.dp)) }
            // How the laptop is connected says nothing about phones.
            if (laptop) Row(Modifier.tap(Pill, color = Deep2, held = Deep3, onTap = open).height(40.dp).padding(horizontal = 14.dp).semantics(mergeDescendants = true) {},
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                val shaky = s.unsteady && !hub.usingBt
                if (icon != null) Icon(icon, if (hub.usingBt) "Bluetooth" else if (shaky) "${s.via}, unsteady" else s.via, tint = if (shaky) Color(0xFFFFB454) else Accent, modifier = Modifier.size(17.dp))
                else Dot(s.phase == Phase.SEARCHING)
                Text(text, color = if (icon != null) Color.White else BarInk, fontSize = 14.sp, fontWeight = FontWeight.SemiBold, style = Numbers)
            }
        }
        if (find != null && !low) Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 10.dp, bottom = 12.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(Modifier.weight(1f).tap(R12, color = Deep2, held = Deep3, onTap = find).height(44.dp).padding(horizontal = 14.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(11.dp)) {
                Icon(Icons.Rounded.Search, null, tint = BarInk, modifier = Modifier.size(20.dp))
                Text("Search", color = BarInk, fontSize = 15.sp)
            }
            val dark = look.dark
            val turn by animateFloatAsState(if (dark) 0f else 1f, spring(.6f, 300f), label = "theme")
            Box(Modifier.size(48.dp).tap(CircleShape, color = Deep, held = Deep3) { hub.theme = if (dark) 1 else 2 }, contentAlignment = Alignment.Center) {
                Icon(if (turn < .5f) Icons.Rounded.DarkMode else Icons.Rounded.LightMode, if (dark) "Switch to the light theme" else "Switch to the dark theme", tint = BarInk,
                    modifier = Modifier.size(21.dp).graphicsLayer { rotationZ = turn * 90f })
            }
        }
        Box(Modifier.fillMaxWidth().height(1.dp).background(BarLine))
    }
}

@Composable
private fun Logo() { val a = Accent; Canvas(Modifier.size(24.dp, 18.dp)) { val r = size.height / 2; drawCircle(Color.White, r * .78f, Offset(size.width - r * .78f, r)); drawCircle(a, r, Offset(r, r)) } }

internal val Scrim get() = if (look.dark) Color.Black.copy(alpha = .6f) else Color(0xFF0E0F0C).copy(alpha = .42f)

/** Where each way of connecting stands, in a few words. */
fun modeNote(hub: Hub, m: Mode): String {
    val s = hub.status
    val here = s.phase == Phase.CONNECTED
    return when (m) {
        Mode.AUTO -> if (hub.remote) "USB first, then Wi-Fi, then the internet when you are away" else "USB first, then Wi-Fi"
        Mode.USB -> if (here && s.via == "USB") "Connected" else if (hub.mode == Mode.USB) "No cable link found yet" else "Smoothest. Needs the cable"
        Mode.WIFI -> if (here && s.via == "Wi-Fi") (if (s.unsteady) "Connected, but unsteady" else "Connected") else if (hub.mode == Mode.WIFI) "Laptop not found on this network yet" else "No cable. Everything works"
        Mode.BT -> when (hub.hid.phase) {
            HidPhase.CONNECTED -> if (here) "Connected. Files still use ${s.via}" else "Connected. No files or screen"
            HidPhase.READY -> "Ready, not connected to a laptop"
            HidPhase.UNAVAILABLE -> "Not available on this phone"
            HidPhase.NO_PERMISSION -> "Needs the Nearby devices permission"
            HidPhase.OFF -> "Off"
        }
    }
}

fun modeIcon(m: Mode) = when (m) { Mode.AUTO -> Icons.Rounded.AutoMode; Mode.USB -> Icons.Rounded.Usb; Mode.WIFI -> Icons.Rounded.Wifi; Mode.BT -> Icons.Rounded.Bluetooth }

fun pickMode(shell: Shell, m: Mode) {
    shell.hub.mode = m
    if (m == Mode.BT && shell.hub.hid.phase != HidPhase.CONNECTED) shell.enableBluetooth()
}

/** One tap from anywhere to change how the phone is connected. */
@Composable
private fun ModeSheet(shell: Shell, close: () -> Unit, more: () -> Unit) {
    val hub = shell.hub
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp)).background(Menu)
        .clickable(remember { MutableInteractionSource() }, null) {}.navigationBarsPadding().padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Grip()
        Text("Connect with", color = Ink, fontSize = 24.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-.6).sp, modifier = Modifier.padding(start = 10.dp, top = 8.dp, bottom = 8.dp))
        Mode.entries.forEach { m ->
            val on = hub.mode == m
            Row(Modifier.fillMaxWidth().tap(R18, color = if (on) Accent else Menu, held = if (on) Accent.copy(alpha = .8f) else S3) { pickMode(shell, m); if (m != Mode.BT || hub.hid.phase == HidPhase.CONNECTED) close() }
                .heightIn(min = 66.dp).padding(horizontal = 14.dp, vertical = 8.dp).semantics { selected = on },
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                Icon(modeIcon(m), null, tint = if (on) OnAccent else Ink, modifier = Modifier.size(24.dp))
                Column(Modifier.weight(1f)) {
                    Text(m.label, color = if (on) OnAccent else Ink, fontSize = 17.sp, fontWeight = FontWeight.SemiBold)
                    Text(modeNote(hub, m), color = if (on) OnAccent.copy(alpha = .75f) else Dim, fontSize = 13.sp, lineHeight = 17.sp)
                }
                if (on) Icon(Icons.Rounded.Check, "Selected", tint = OnAccent, modifier = Modifier.size(22.dp))
            }
        }
        Action("Connection settings", Modifier.fillMaxWidth().padding(top = 6.dp), onTap = more)
    }
}

/** The little bar at the top of a sheet. */
@Composable
internal fun ColumnScope.Grip() = Box(Modifier.align(Alignment.CenterHorizontally).size(38.dp, 4.dp).clip(CircleShape).background(S3))

@Composable
private fun Dot(searching: Boolean) {
    if (!searching) { Box(Modifier.size(8.dp).clip(CircleShape).background(BarInk)); return }
    val a = rememberRounds(650, 15, back = true)
    Box(Modifier.size(8.dp).graphicsLayer { alpha = 1f - .75f * a.value }.clip(CircleShape).background(Color(0xFFFFB454)))
}

/** The bar of the laptop's window, at the thumb's end: black, with a lime pill that springs to the page in use. */
@Composable
private fun Dock(tab: Tab, pick: (Tab) -> Unit) = Column(Modifier.fillMaxWidth().background(Deep).navigationBarsPadding()) {
    Box(Modifier.fillMaxWidth().height(1.dp).background(BarLine))
    // Sideways there is little height: the word goes beside its icon.
    val low = LocalConfiguration.current.screenHeightDp < 480
    BoxWithConstraints(Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = if (low) 4.dp else 7.dp).height(if (low) 44.dp else 56.dp)) {
        val w = maxWidth / Tab.entries.size
        val x by animateDpAsState(w * tab.ordinal, spring(.72f, 420f), label = "dock")
        val fill = Accent
        Box(Modifier.offset { IntOffset(x.roundToPx(), 0) }.width(w).fillMaxHeight().padding(horizontal = 3.dp).clip(Pill).background(fill))
        Row {
            Tab.entries.forEach { t ->
                val on = t == tab
                val src = remember { MutableInteractionSource() }
                val held by src.collectIsPressedAsState()
                val scale by animateFloatAsState(if (held) .92f else 1f, spring(.6f, 900f), label = "tab")
                val ink by animateColorAsState(if (on) OnAccent else BarInk, tween(160), label = "ink")
                val inside = Modifier.weight(1f).fillMaxHeight().clickable(src, null, role = Role.Tab) { pick(t) }.semantics { selected = on }.graphicsLayer { scaleX = scale; scaleY = scale }
                @Composable fun both() {
                    Icon(t.icon, null, tint = ink, modifier = Modifier.size(22.dp))
                    Text(t.label, color = ink, fontSize = if (low) 13.sp else 11.5.sp, lineHeight = 15.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
                }
                if (low) Row(inside, verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally)) { both() }
                else Column(inside, horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(1.dp, Alignment.CenterVertically)) { both() }
            }
        }
    }
}

@Composable
private fun Welcome(shell: Shell, phones: () -> Unit, bluetooth: () -> Unit) = Column(Modifier.fillMaxSize().padding(horizontal = 20.dp)) {
    BoxWithConstraints(Modifier.weight(1f).fillMaxWidth().padding(top = 16.dp), contentAlignment = Alignment.Center) {
        if (maxHeight > 210.dp) Box(Modifier.fillMaxSize().clip(R24).background(Hero).border(1.dp, HeroLine, R24), contentAlignment = Alignment.Center) { Illustration() }
    }
    Gap(22)
    Text("Your phone,\nin control.", color = Ink, fontSize = 42.sp, lineHeight = 43.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-1.6).sp)
    Gap(10)
    Body("Open SyncPad on your laptop and scan its code. You only do this once.")
    Gap(24)
    Action("Scan the code", Modifier.fillMaxWidth(), primary = true) { shell.scan() }
    Gap(10)
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Action("Paste link", Modifier.weight(1f)) { shell.paste() }
        Action("Bluetooth", Modifier.weight(1f), onTap = bluetooth)
    }
    Gap(14)
    Body("On a cable? Press Pair over USB on the laptop.")
    Gap(4)
    Row(Modifier.fillMaxWidth().tap(R12, color = Bg, onTap = phones).heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
        Text("No laptop? Connect two phones", color = Mark, fontSize = 14.sp, lineHeight = 20.sp, fontWeight = FontWeight.SemiBold)
    }
    Gap(4)
}

/** A phone steering a cursor on a laptop, drawn with the same shapes the app uses. */
@Composable
private fun Illustration() {
    val round = rememberRounds(1900, 4, back = true)
    Canvas(Modifier.size(280.dp, 190.dp)) {
        val u = size.width / 280f
        fun box(x: Float, y: Float, w: Float, h: Float, r: Float, c: androidx.compose.ui.graphics.Color) =
            drawRoundRect(c, Offset(x * u, y * u), Size(w * u, h * u), CornerRadius(r * u))
        box(74f, 8f, 200f, 128f, 14f, Deep3); box(77f, 11f, 194f, 122f, 11f, Hero); box(82f, 16f, 184f, 112f, 7f, Deep2)
        box(56f, 140f, 224f, 12f, 6f, Deep3)
        box(0f, 62f, 66f, 124f, 16f, Hero); box(4f, 66f, 58f, 116f, 13f, Accent); box(7f, 69f, 52f, 110f, 10f, Hero); box(11f, 73f, 44f, 102f, 7f, Deep2)
        val t = round.value
        val e = t * t * (3 - 2 * t)
        val fx = 21f + 24f * e; val fy = 148f - 44f * e
        drawCircle(Accent.copy(alpha = .22f), 13f * u, Offset(fx * u, fy * u))
        drawCircle(Accent, 5.5f * u, Offset(fx * u, fy * u))
        val cx = 112f + 112f * e; val cy = 104f - 60f * e
        val p = androidx.compose.ui.graphics.Path().apply {
            moveTo(cx * u, cy * u); lineTo(cx * u, (cy + 19) * u); lineTo((cx + 4.6f) * u, (cy + 14.8f) * u)
            lineTo((cx + 8f) * u, (cy + 21.6f) * u); lineTo((cx + 11.4f) * u, (cy + 20f) * u); lineTo((cx + 8.2f) * u, (cy + 13.4f) * u)
            lineTo((cx + 14f) * u, (cy + 13f) * u); close()
        }
        drawPath(p, HeroInk)
    }
}
