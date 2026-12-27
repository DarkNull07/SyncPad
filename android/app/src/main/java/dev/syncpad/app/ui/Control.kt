package dev.syncpad.app.ui

import androidx.compose.foundation.border
import android.content.Context
import android.content.res.Configuration
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Handler
import android.os.HandlerThread
import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectVerticalDragGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.ArrowForward
import androidx.compose.material.icons.automirrored.rounded.KeyboardReturn
import androidx.compose.material.icons.automirrored.rounded.VolumeOff
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import dev.syncpad.app.Hub
import dev.syncpad.app.input.AirMouse
import kotlinx.coroutines.delay

// Outer corners follow the pad, inner corners are tight, so the row reads as one part.
private val Lead = RoundedCornerShape(24.dp, 8.dp, 8.dp, 24.dp)
private val Mid = RoundedCornerShape(8.dp)
private val Trail = RoundedCornerShape(8.dp, 24.dp, 24.dp, 8.dp)

/** The phone's keyboard and the extra keys, the same wherever they are offered. */
private class Typing(val shell: Shell, keyboard: MutableState<Boolean>, extras: MutableState<Boolean>, before: MutableState<Boolean>) {
    var keyboard by keyboard; private set
    var extras by extras; private set
    private var extrasBefore by before
    val mods = mutableStateListOf<String>()
    var catcher: KeyCatcher? = null

    fun press(k: String) {
        if (mods.isEmpty()) shell.hub.combo(k) else { shell.hub.combo(*(mods + k).toTypedArray()); mods.clear() }
    }

    fun type(s: String) {
        if (mods.isNotEmpty() && s.length == 1) press(s.lowercase()) else shell.hub.text(s)
    }

    fun toggleExtras() {
        shell.haptic(8)
        extras = !extras
        extrasBefore = extras
    }

    fun toggleKeyboard() {
        shell.haptic(8)
        if (keyboard) closed() else { keyboard = true; extrasBefore = extras; extras = true }
        catcher?.show(keyboard)
    }

    /** The extra keys come up with the keyboard, and go back to how they were after it. */
    fun closed() { keyboard = false; extras = extrasBefore }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun rememberTyping(shell: Shell): Typing {
    val keyboard = rememberSaveable { mutableStateOf(false) }
    val extras = rememberSaveable { mutableStateOf(false) }
    val before = rememberSaveable { mutableStateOf(false) }
    val t = remember { Typing(shell, keyboard, extras, before) }
    val ime = WindowInsets.isImeVisible
    var wasUp by remember { mutableStateOf(false) }
    // Back closes the phone keyboard without telling us, so follow it.
    LaunchedEffect(ime) { if (wasUp && !ime && t.keyboard) t.closed(); wasUp = ime }
    DisposableEffect(Unit) { onDispose { t.catcher?.show(false) } }
    return t
}

/** Takes what is typed on the phone's keyboard. Nothing to see. */
@Composable
private fun Catcher(t: Typing) = AndroidView({ c -> KeyCatcher(c, t::type, t::press).also { t.catcher = it } }, Modifier.size(1.dp))

/** Why this phone may not do that on the laptop, and what helps. */
internal fun canWords(hub: Hub, key: String): String {
    val what = when (key) { "view" -> "see its screen"; "files" -> "open its files"; "clip" -> "use its clipboard"; else -> "control it" }
    return if (hub.can.asks(key)) "${hub.laptopName} asks before this phone may $what." else "${hub.laptopName} does not let this phone $what. To change it, open SyncPad there and choose Phones."
}

/** Above a page that needs a right this phone does not have on the laptop. */
@Composable
internal fun CanBar(hub: Hub, key: String) = Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp).card(R18, S2).padding(start = 16.dp, end = 8.dp, top = 8.dp, bottom = 8.dp),
    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
    Body(canWords(hub, key), Ink, Modifier.weight(1f).padding(vertical = 6.dp))
    if (hub.can.asks(key)) Action("Ask", primary = true) { hub.askFor(key) }
}

private val Grow = expandVertically(tween(160)) + fadeIn(tween(160))
private val Shrink = shrinkVertically(tween(120)) + fadeOut(tween(90))

@Composable
fun PadPage(shell: Shell) {
    val hub = shell.hub
    val t = rememberTyping(shell)
    Column(Modifier.fillMaxSize().padding(horizontal = 12.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        AnimatedVisibility(hub.laptopLocked && !t.keyboard, enter = expandVertically(tween(180)) + fadeIn(tween(180)), exit = shrinkVertically(tween(140)) + fadeOut(tween(100))) {
            LockedBar(shell)
        }
        Box(Modifier.weight(1f).fillMaxWidth().stage(RoundedCornerShape(24.dp))) {
            PadSurface(shell, Modifier.fillMaxSize())
            Catcher(t)
            androidx.compose.animation.AnimatedVisibility(hub.padHint, Modifier.align(Alignment.Center), enter = fadeIn(), exit = fadeOut()) {
                Text("Swipe to move. Tap to click.\nTwo fingers scroll.\nTap, then drag to select.", color = HeroDim, fontSize = 16.sp,
                    lineHeight = 25.sp, textAlign = TextAlign.Center)
            }
        }
        AnimatedVisibility(t.extras, enter = Grow, exit = Shrink) { KeyRows(t.mods, t::press) }
        Row(Modifier.fillMaxWidth().height(if (t.keyboard) 54.dp else 72.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            MouseKey(shell, "Left click", 0, Modifier.weight(1.5f), Lead)
            MouseKey(shell, "Middle click", 2, Modifier.weight(.55f), Mid)
            MouseKey(shell, "Right click", 1, Modifier.weight(1.5f), Mid)
            Key("Extra keys", Modifier.weight(.8f).fillMaxHeight(), text = "Keys", lit = t.extras, shape = Mid, size = 14) { t.toggleExtras() }
            Key("Keyboard", Modifier.weight(.8f).fillMaxHeight(), Icons.Rounded.Keyboard, lit = t.keyboard, shape = Trail) { t.toggleKeyboard() }
        }
    }
}

/** Where the finger is the pointer: black in both themes, like the stages on the laptop. */
private fun Modifier.stage(shape: RoundedCornerShape) = clip(shape).background(Hero).border(1.dp, HeroLine, shape)

@Composable
private fun PadSurface(shell: Shell, modifier: Modifier) {
    val hub = shell.hub
    AndroidView({ c -> PadView(c, hub, shell::haptic).also { v -> v.onTouch = { if (hub.padHint) hub.padHint = false } } }, modifier)
}

/** The same pad with its mouse buttons, for pages that have room for one. */
@Composable
fun MiniPad(shell: Shell, modifier: Modifier) = Column(modifier, verticalArrangement = Arrangement.spacedBy(8.dp)) {
    Box(Modifier.weight(1f).fillMaxWidth().stage(RoundedCornerShape(24.dp)).semantics { contentDescription = "Mouse pad" }) {
        PadSurface(shell, Modifier.fillMaxSize())
    }
    Row(Modifier.fillMaxWidth().height(60.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        MouseKey(shell, "Left click", 0, Modifier.weight(1.5f), Lead)
        MouseKey(shell, "Middle click", 2, Modifier.weight(.6f), Mid)
        MouseKey(shell, "Right click", 1, Modifier.weight(1.5f), Trail)
    }
}

@Composable
private fun MouseKey(shell: Shell, label: String, b: Int, modifier: Modifier, shape: RoundedCornerShape) =
    Box(modifier.fillMaxHeight()) {
        Key(label, Modifier.fillMaxSize(), size = 0, shape = shape, onUp = { shell.hub.button(b, false) }) { shell.haptic(9); shell.hub.button(b, true) }
        // A notch instead of words: which side is which needs no label.
        Box(Modifier.align(Alignment.Center).size(if (b == 2) 5.dp else 26.dp, if (b == 2) 18.dp else 5.dp).clip(CircleShape).background(Dim.copy(alpha = .35f)))
    }

private val More = listOf("home" to "Home", "end" to "End", "pageup" to "PgUp", "pagedown" to "PgDn", "insert" to "Ins", "delete" to "Del",
    "printscreen" to "PrtSc", "menu" to "Menu")

@Composable
private fun KeyRows(mods: MutableList<String>, press: (String) -> Unit) {
    var fn by rememberSaveable { mutableStateOf(false) }
    val h = Modifier.height(44.dp)
    val gap = Arrangement.spacedBy(5.dp)
    Column(verticalArrangement = gap) {
        Row(Modifier.clip(R12).horizontalScroll(rememberScrollState()), horizontalArrangement = gap) {
            val keys = if (fn) (1..12).map { "f$it" to "F$it" } else More
            keys.forEach { (k, l) ->
                Box(Modifier.tap(R12, color = S1) { press(k) }.border(1.dp, Edge, R12).height(44.dp).widthIn(min = 56.dp).padding(horizontal = 12.dp), contentAlignment = Alignment.Center) {
                    Text(l, color = Ink, fontSize = 14.sp, fontWeight = FontWeight.Medium)
                }
            }
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = gap) {
            Key("Esc", h.weight(1f), size = 14, shape = R12) { press("esc") }
            Key("Tab", h.weight(1f), size = 14, shape = R12) { press("tab") }
            listOf("ctrl" to "Ctrl", "alt" to "Alt", "shift" to "Shift", "win" to "Win").forEach { (k, l) ->
                Key(l, h.weight(1.1f), lit = k in mods, size = 14, shape = R12) { if (!mods.remove(k)) mods.add(k) }
            }
            Key("Fn", h.weight(.9f), lit = fn, size = 14, shape = R12) { fn = !fn }
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = gap) {
            Key("Left arrow", h.weight(1f), Icons.AutoMirrored.Rounded.ArrowBack, shape = R12, iconSize = 20, repeat = true) { press("left") }
            Key("Up arrow", h.weight(1f), Icons.Rounded.ArrowUpward, shape = R12, iconSize = 20, repeat = true) { press("up") }
            Key("Down arrow", h.weight(1f), Icons.Rounded.ArrowDownward, shape = R12, iconSize = 20, repeat = true) { press("down") }
            Key("Right arrow", h.weight(1f), Icons.AutoMirrored.Rounded.ArrowForward, shape = R12, iconSize = 20, repeat = true) { press("right") }
            Key("Enter", h.weight(1.4f), Icons.AutoMirrored.Rounded.KeyboardReturn, shape = R12, iconSize = 20) { press("enter") }
        }
    }
}

private val Arrows = listOf(Triple("left", "Left arrow", Icons.AutoMirrored.Rounded.ArrowBack), Triple("up", "Up arrow", Icons.Rounded.ArrowUpward),
    Triple("down", "Down arrow", Icons.Rounded.ArrowDownward), Triple("right", "Right arrow", Icons.AutoMirrored.Rounded.ArrowForward))

/** The same keys in one low row, for a phone held sideways: the rest slide in from the side. */
@Composable
private fun KeyStrip(t: Typing, modifier: Modifier) = Row(modifier.fillMaxWidth().padding(vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(5.dp)) {
    val gap = Arrangement.spacedBy(5.dp)
    Row(Modifier.weight(1f).clip(R12).horizontalScroll(rememberScrollState()), horizontalArrangement = gap) {
        @Composable fun tapKey(label: String, lit: Boolean = false, onTap: () -> Unit) =
            Box(Modifier.tap(R12, color = if (lit) Accent else S1, onTap = onTap).height(42.dp).widthIn(min = 48.dp).padding(horizontal = 10.dp)
                .semantics { contentDescription = label; selected = lit }, contentAlignment = Alignment.Center) {
                Text(label, color = if (lit) OnAccent else Ink, fontSize = 14.sp, fontWeight = FontWeight.Medium)
            }
        tapKey("Esc") { t.press("esc") }
        tapKey("Tab") { t.press("tab") }
        listOf("ctrl" to "Ctrl", "alt" to "Alt", "shift" to "Shift", "win" to "Win").forEach { (k, l) -> tapKey(l, k in t.mods) { if (!t.mods.remove(k)) t.mods.add(k) } }
        Arrows.forEach { (k, l, i) ->
            Box(Modifier.tap(R12) { t.press(k) }.size(46.dp, 42.dp).semantics { contentDescription = l }, contentAlignment = Alignment.Center) { Icon(i, null, tint = Ink, modifier = Modifier.size(20.dp)) }
        }
        tapKey("Enter") { t.press("enter") }
        (More + (1..12).map { "f$it" to "F$it" }).forEach { (k, l) -> tapKey(l) { t.press(k) } }
    }
    // With the keyboard up the tools are gone, so the way to close it is here.
    if (t.keyboard) Key("Keyboard", Modifier.size(52.dp, 42.dp), Icons.Rounded.KeyboardHide, lit = true, shape = R12) { t.toggleKeyboard() }
}

// ---- air mouse and slides

@Composable
fun AirPage(shell: Shell) {
    val hub = shell.hub
    val ctx = LocalContext.current
    val air = remember { AirMouse(hub) }
    var aiming by remember { mutableStateOf(false) }
    var mode by rememberSaveable { mutableIntStateOf(0) }
    val sm = remember { ctx.getSystemService(Context.SENSOR_SERVICE) as SensorManager }
    val gyro = remember { sm.getDefaultSensor(Sensor.TYPE_GYROSCOPE) }
    air.speed = hub.airSpeed

    DisposableEffect(aiming) {
        if (!aiming || gyro == null) return@DisposableEffect onDispose {}
        val t = HandlerThread("syncpad-air", android.os.Process.THREAD_PRIORITY_URGENT_DISPLAY).apply { start() }
        val l = object : SensorEventListener {
            override fun onSensorChanged(e: SensorEvent) {
                if (e.sensor.type == Sensor.TYPE_GYROSCOPE) air.gyro(e.values[0], e.values[1], e.values[2], e.timestamp)
                else air.gravity(e.values[0], e.values[1], e.values[2])
            }
            override fun onAccuracyChanged(s: Sensor?, a: Int) {}
        }
        air.reset()
        val h = Handler(t.looper)
        val g = sm.getDefaultSensor(Sensor.TYPE_GRAVITY) ?: sm.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
        if (g != null) sm.registerListener(l, g, 10_000, 0, h)
        sm.registerListener(l, gyro, 5_000, 0, h)
        onDispose { sm.unregisterListener(l); t.quitSafely() }
    }

    Column(Modifier.fillMaxSize().padding(horizontal = 12.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Segments(listOf("Pointer", "Slides"), mode) { mode = it }
        if (mode == 0) Pointer(shell, gyro != null, aiming) { aiming = it } else Slides(shell, gyro != null, aiming) { aiming = it }
    }
}

@Composable
private fun ColumnScope.Pointer(shell: Shell, works: Boolean, aiming: Boolean, aim: (Boolean) -> Unit) {
    Row(Modifier.weight(1f).fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Box(Modifier.weight(1f).fillMaxHeight(), contentAlignment = Alignment.Center) { AimButton(shell, works, aiming, Modifier.fillMaxSize(), aim) }
        ScrollStrip(shell, Modifier.width(60.dp).fillMaxHeight())
    }
    Row(Modifier.fillMaxWidth().height(104.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        MouseKey(shell, "Left click", 0, Modifier.weight(1f), Lead)
        MouseKey(shell, "Right click", 1, Modifier.weight(1f), Trail)
    }
}

/** Hold to steer. Rings spread while it is live, so it is clear the phone is being read. */
@Composable
private fun AimButton(shell: Shell, works: Boolean, aiming: Boolean, modifier: Modifier, aim: (Boolean) -> Unit) {
    val live by animateFloatAsState(if (aiming) 1f else 0f, tween(180), label = "aim")
    Box(modifier.stage(RoundedCornerShape(24.dp)), contentAlignment = Alignment.Center) {
        Canvas(Modifier.fillMaxSize()) {
            val r = minOf(size.width, size.height) / 2
            val w = 2.dp.toPx()
            for (i in 0..2) drawCircle(if (aiming) Accent.copy(alpha = .5f - .14f * i) else Deep3.copy(alpha = 1f - .25f * i), r * (.56f + i * .14f + live * .02f * i), Offset(center.x, center.y), style = Stroke(w))
        }
        BoxWithConstraints {
            val d = minOf(maxWidth, maxHeight) * .5f
            Key(if (works) "Hold to point" else "No gyroscope on this phone", Modifier.size(d), Icons.Rounded.ControlCamera, shape = CircleShape, iconSize = 40,
                lit = aiming, caption = if (!works) "No gyroscope" else if (aiming) "Move the phone" else "Hold to point",
                onUp = { aim(false) }) { shell.haptic(12); if (works) aim(true) }
        }
    }
}

@Composable
private fun ScrollStrip(shell: Shell, modifier: Modifier) {
    val hub = shell.hub
    Box(
        modifier.stage(RoundedCornerShape(22.dp)).semantics { contentDescription = "Scroll strip" }.pointerInput(Unit) {
            detectVerticalDragGestures(onDragStart = { shell.haptic(6) }) { c, dy ->
                c.consume()
                hub.scroll(0f, dy * 1.5f * hub.scrollSpeed * if (hub.natural) 1 else -1)
            }
        },
        contentAlignment = Alignment.Center,
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(10.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Icon(Icons.Rounded.KeyboardArrowUp, null, tint = HeroDim, modifier = Modifier.size(22.dp))
            repeat(7) { i -> Box(Modifier.size(if (i == 3) 22.dp else if (i == 2 || i == 4) 18.dp else 12.dp, 3.dp).clip(CircleShape).background(Deep3)) }
            Icon(Icons.Rounded.KeyboardArrowDown, null, tint = HeroDim, modifier = Modifier.size(22.dp))
        }
    }
}

@Composable
private fun ColumnScope.Slides(shell: Shell, works: Boolean, aiming: Boolean, aim: (Boolean) -> Unit) {
    val hub = shell.hub
    var started by rememberSaveable { mutableLongStateOf(0L) }
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(started) { while (started != 0L) { now = System.currentTimeMillis(); delay(500) } }
    val s = if (started == 0L) 0 else ((now - started) / 1000).coerceAtLeast(0)
    Row(Modifier.tap(R24, color = S1) { started = if (started == 0L) System.currentTimeMillis().also { now = it } else 0L }.border(1.dp, Edge, R24).fillMaxWidth().padding(horizontal = 20.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Text("%d:%02d".format(s / 60, s % 60), color = if (started == 0L) Dim else Ink, fontSize = 40.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-1.4).sp, style = Numbers, modifier = Modifier.weight(1f))
        Text(if (started == 0L) "Start timer" else "Reset", color = Dim, fontSize = 14.sp)
    }
    Row(Modifier.fillMaxWidth().weight(1f), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Key("Previous slide", Modifier.weight(1f).fillMaxHeight(), Icons.AutoMirrored.Rounded.ArrowBack, shape = R24, iconSize = 30, caption = "Back") { shell.haptic(16); hub.combo("left") }
        Key("Next slide", Modifier.weight(1.9f).fillMaxHeight(), Icons.AutoMirrored.Rounded.ArrowForward, shape = R24, iconSize = 48, accent = true, caption = "Next slide") { shell.haptic(16); hub.combo("right") }
    }
    if (works) Key("Hold to point", Modifier.fillMaxWidth().height(64.dp), lit = aiming, onUp = { aim(false) }) { shell.haptic(12); aim(true) }
    Row(Modifier.fillMaxWidth().height(60.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Key("Start", Modifier.weight(1f).fillMaxHeight()) { hub.combo("f5"); if (started == 0L) { started = System.currentTimeMillis(); now = started } }
        Key("Laser", Modifier.weight(1f).fillMaxHeight()) { hub.combo("ctrl", "l") }
        Key("Blank", Modifier.weight(1f).fillMaxHeight()) { hub.combo("b") }
        Key("End", Modifier.weight(1f).fillMaxHeight()) { hub.combo("esc") }
    }
}

// ---- laptop screen

/**
 * The laptop's screen. [full] means every bar is gone and the picture has the whole display; the tools then
 * float over it, and can be folded away into a small handle.
 */
@Composable
fun ScreenPage(shell: Shell, full: Boolean = false, keep: ScreenKeeper = remember { ScreenKeeper() }, leaving: Boolean = false, setFull: (Boolean) -> Unit = {}) {
    val hub = shell.hub
    LaunchedEffect(leaving) { if (leaving) keep.view?.keepPicture() }
    val t = rememberTyping(shell)
    val sideways = LocalConfiguration.current.orientation == Configuration.ORIENTATION_LANDSCAPE
    var monitors by remember { mutableIntStateOf(keep.view?.monitors ?: 1) }
    var monitor by remember { mutableIntStateOf(keep.view?.monitor ?: 0) }
    var hint by rememberSaveable { mutableStateOf(true) }
    var wide by rememberSaveable { mutableStateOf(false) }
    var folded by rememberSaveable { mutableStateOf(false) }
    DisposableEffect(wide) { shell.landscape(wide); onDispose { shell.landscape(false) } }
    BackHandler(full || wide) { if (wide) wide = false else setFull(false) }

    val side = awayFromCamera()
    val tools = buildList<@Composable (Modifier) -> Unit> {
        if (full) add { Key("Hide tools", it, if (!sideways) Icons.Rounded.ExpandMore else if (side == Alignment.CenterEnd) Icons.Rounded.ChevronRight else Icons.Rounded.ChevronLeft, shape = R12) { shell.haptic(8); folded = true } }
        add { Key(if (full) "Show bars" else "Full screen", it, if (full) Icons.Rounded.FullscreenExit else Icons.Rounded.Fullscreen, lit = full, shape = R12) { shell.haptic(8); folded = false; setFull(!full) } }
        add { Key("Rotate", it, Icons.Rounded.ScreenRotation, lit = wide, shape = R12) { shell.haptic(8); wide = !wide } }
        add { Key("Keyboard", it, Icons.Rounded.Keyboard, lit = t.keyboard, shape = R12) { t.toggleKeyboard() } }
        add { Key("Extra keys", it, text = "Keys", lit = t.extras, shape = R12, size = 14) { t.toggleExtras() } }
        add { Key("Sharper picture", it, Icons.Rounded.HighQuality, lit = hub.sharp, shape = R12) { shell.haptic(8); hub.sharp = !hub.sharp; hub.notice = if (hub.sharp) "Sharper picture: uses more data" else "Normal picture" } }
        if (monitors > 1) add { Key("Monitor ${monitor + 1}", it, text = "${monitor + 1}/$monitors", shape = R12, size = 14) { shell.haptic(8); monitor = (monitor + 1) % monitors; keep.view?.monitor = monitor } }
    }
    val bar: @Composable (Modifier) -> Unit = { m ->
        Row(m.widthIn(max = 440.dp).fillMaxWidth().clip(R18).background(S1.copy(alpha = if (full) .86f else 0f)).padding(6.dp), horizontalArrangement = Arrangement.spacedBy(5.dp)) {
            tools.forEach { it(Modifier.weight(1f).height(46.dp)) }
        }
    }
    val floating = full && !t.keyboard
    Column(Modifier.fillMaxSize()) {
        // Black around the picture in both themes: it is a stage, like the pad.
        Box(Modifier.weight(1f).fillMaxWidth().background(Hero)) {
            AndroidView({ c ->
                keep.take { ScreenView(c, hub, shell::haptic) }.also { v -> v.onMonitors = { monitors = it }; v.onTouch = { hint = false } }
            }, Modifier.fillMaxSize().clip(if (full) RectangleShape else R24), update = {
                it.fillWidth = sideways && t.keyboard
                it.quality = if (hub.sharp) 85 else 60
            })
            Catcher(t)
            androidx.compose.animation.AnimatedVisibility(hint && !sideways && hub.can.may("view"), Modifier.align(Alignment.TopCenter), enter = fadeIn(), exit = fadeOut()) {
                Text("Tap to click. Two-finger tap to right click.\nHold, then drag. Pinch to zoom.", color = HeroDim, fontSize = 14.sp, lineHeight = 21.sp,
                    textAlign = TextAlign.Center, modifier = Modifier.padding(top = 46.dp, start = 24.dp, end = 24.dp))
            }
            if (hub.online && !hub.can.may("view")) Column(Modifier.fillMaxSize().background(Hero).padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(14.dp, Alignment.CenterVertically)) {
                Text(canWords(hub, "view"), color = HeroDim, fontSize = 16.sp, lineHeight = 24.sp, textAlign = TextAlign.Center)
                if (hub.can.asks("view")) Action("Ask", primary = true) { hub.askFor("view") }
            }
            if (full && folded && !t.keyboard) Handle(sideways, side) { shell.haptic(8); folded = false }
            else if (sideways) {
                // Beside the picture: a laptop's screen is less wide than a phone on its side, so this covers little or nothing.
                if (!t.keyboard) Column(Modifier.align(side).padding(horizontal = 6.dp).clip(R18).background(S1.copy(alpha = .86f)).padding(6.dp),
                    verticalArrangement = Arrangement.spacedBy(5.dp)) { tools.forEach { it(Modifier.weight(1f, false).size(52.dp, 46.dp)) } }
            } else if (floating) bar(Modifier.align(Alignment.BottomCenter).padding(12.dp))
        }
        AnimatedVisibility(t.extras, enter = Grow, exit = Shrink) {
            if (sideways) KeyStrip(t, Modifier.background(Bg).windowInsetsPadding(WindowInsets.displayCutout.only(WindowInsetsSides.Horizontal)).padding(horizontal = 8.dp))
            else Box(Modifier.background(Bg).padding(horizontal = 12.dp, vertical = 4.dp)) { KeyRows(t.mods, t::press) }
        }
        if (!sideways && !floating) bar(Modifier.align(Alignment.CenterHorizontally).padding(horizontal = 12.dp, vertical = 8.dp))
    }
}

/** Holds on to the screen view while other pages are open, so that coming back does not start over. */
class ScreenKeeper {
    var view: ScreenView? = null; private set

    fun take(make: () -> ScreenView): ScreenView {
        val v = view ?: make().also { view = it }
        (v.parent as? android.view.ViewGroup)?.removeView(v)
        return v
    }

    fun release() { view?.release(); view = null }
}

/** The long side of a sideways phone without the camera, so the tools never sit under it. */
@Composable
private fun awayFromCamera(): Alignment {
    val d = LocalDensity.current
    val cut = WindowInsets.displayCutout
    return if (cut.getRight(d, LayoutDirection.Ltr) > cut.getLeft(d, LayoutDirection.Ltr)) Alignment.CenterStart else Alignment.CenterEnd
}

/** What is left of folded tools: small, see-through, at the edge. */
@Composable
private fun BoxScope.Handle(sideways: Boolean, side: Alignment, open: () -> Unit) =
    Box(Modifier.align(if (sideways) side else Alignment.BottomEnd).padding(6.dp).size(44.dp).tap(CircleShape, color = S1.copy(alpha = .7f), onTap = open)
        .semantics { contentDescription = "Show tools" }, contentAlignment = Alignment.Center) {
        Icon(if (!sideways) Icons.Rounded.ExpandLess else if (side == Alignment.CenterEnd) Icons.Rounded.ChevronLeft else Icons.Rounded.ChevronRight, null, tint = Ink, modifier = Modifier.size(24.dp))
    }

// ---- media

@Composable
fun MediaPage(shell: Shell) = Column(Modifier.fillMaxSize().padding(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
    val hub = shell.hub
    Row(Modifier.weight(1f).fillMaxWidth().stage(RoundedCornerShape(24.dp)), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceEvenly) {
        Key("Previous", Modifier.size(76.dp), Icons.Rounded.SkipPrevious, shape = CircleShape, iconSize = 34) { hub.combo("prev") }
        Key("Play or pause", Modifier.size(116.dp), Icons.Rounded.PlayArrow, shape = CircleShape, iconSize = 56, accent = true) { hub.combo("play_pause") }
        Key("Next", Modifier.size(76.dp), Icons.Rounded.SkipNext, shape = CircleShape, iconSize = 34) { hub.combo("next") }
    }
    Row(Modifier.fillMaxWidth().height(76.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        Key("Volume down", Modifier.weight(1.3f).fillMaxHeight(), Icons.Rounded.Remove, shape = Lead, iconSize = 28, repeat = true) { hub.combo("vol_down") }
        Key("Mute", Modifier.weight(1f).fillMaxHeight(), Icons.AutoMirrored.Rounded.VolumeOff, shape = Mid) { hub.combo("mute") }
        Key("Volume up", Modifier.weight(1.3f).fillMaxHeight(), Icons.Rounded.Add, shape = Trail, iconSize = 28, repeat = true) { hub.combo("vol_up") }
    }
    Row(Modifier.fillMaxWidth().height(68.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        Key("Back", Modifier.weight(1f).fillMaxHeight(), Icons.Rounded.FastRewind, shape = Lead, repeat = true) { hub.combo("left") }
        Key("Full screen", Modifier.weight(1f).fillMaxHeight(), Icons.Rounded.Fullscreen, shape = Mid) { hub.combo("f") }
        Key("Forward", Modifier.weight(1f).fillMaxHeight(), Icons.Rounded.FastForward, shape = Trail, repeat = true) { hub.combo("right") }
    }
    Section("Laptop")
    if (!hub.online) Body("Power controls need Wi-Fi or USB.")
    else {
        var confirm by remember { mutableStateOf(false) }
        Row(Modifier.fillMaxWidth().height(84.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Power("Lock", Icons.Rounded.Lock) { hub.system("lock") }
            Unlocker(shell) { start -> Power("Unlock", Icons.Rounded.LockOpen, start) }
            Power("Screen off", Icons.Rounded.DesktopAccessDisabled) { hub.system("monitor_off") }
            Power("Sleep", Icons.Rounded.Bedtime) { confirm = true }
        }
        if (confirm) AlertDialog(onDismissRequest = { confirm = false }, shape = R24, title = { Text("Put the laptop to sleep?") },
            text = { Body("You will need to wake it by hand.") },
            confirmButton = { Yes("Sleep") { confirm = false; hub.system("sleep") } },
            dismissButton = { No("Cancel") { confirm = false } })
    }
    Gap(4)
}

@Composable
private fun RowScope.Power(label: String, icon: androidx.compose.ui.graphics.vector.ImageVector, onTap: () -> Unit) = Column(
    Modifier.weight(1f).fillMaxHeight().tap(R18, onTap = onTap).border(1.dp, Edge, R18), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterVertically),
) {
    Icon(icon, null, tint = Ink, modifier = Modifier.size(24.dp))
    Text(label, color = Dim, fontSize = 13.sp)
}

// ---- gamepad

@Composable
fun GamepadPage(shell: Shell, close: () -> Unit) {
    DisposableEffect(Unit) { shell.landscape(true); onDispose { shell.landscape(false) } }
    Box(Modifier.fillMaxSize()) {
        AndroidView({ GamepadView(it, shell.hub, shell::haptic) }, Modifier.fillMaxSize())
        Box(Modifier.align(Alignment.TopCenter).size(44.dp).tap(CircleShape, color = Hero, held = Deep3, onTap = close), contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Close, "Close gamepad", tint = HeroDim, modifier = Modifier.size(20.dp))
        }
    }
}
