package dev.syncpad.app.ui

import androidx.compose.animation.core.CubicBezierEasing
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.ClipOp
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.addOutline
import androidx.compose.ui.graphics.drawOutline
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipPath
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.text
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay

val R12 = RoundedCornerShape(12.dp)
val R18 = RoundedCornerShape(16.dp)
val R24 = RoundedCornerShape(22.dp)
val Pill = CircleShape

val Numbers = TextStyle(fontFeatureSettings = "tnum")

private val Snap = spring<Float>(dampingRatio = .7f, stiffness = Spring.StiffnessHigh)

/** The ease of the laptop's window. */
val Ease = CubicBezierEasing(.23f, 1f, .32f, 1f)

/**
 * The rim that makes a key a key: a line around it and a darker lower edge that follows its corners, like the lime
 * buttons on the laptop.
 */
private fun Modifier.rim(shape: Shape, line: Color, edge: Color, held: Boolean) = drawWithCache {
    val o = shape.createOutline(size, layoutDirection, this)
    val p = Path().apply { addOutline(o) }
    val lifted = Path().apply { addPath(p, Offset(0f, -(if (held) 1 else 3).dp.toPx())) }
    onDrawBehind {
        clipPath(lifted, ClipOp.Difference) { drawPath(p, edge) }
        if (line != Color.Transparent) drawOutline(o, line, style = Stroke(2.dp.toPx()))           // half of it is clipped away
    }
}

/**
 * A key. Reports press and release so holding it holds it on the laptop, and
 * can repeat. The colour changes in the same frame as the touch: only the
 * spring back is animated.
 */
@Composable
fun Key(
    label: String, modifier: Modifier = Modifier, icon: ImageVector? = null, lit: Boolean = false, size: Int = 15, text: String = label,
    shape: Shape = R18, iconSize: Int = 24, repeat: Boolean = false, accent: Boolean = false, tint: Color = Ink, caption: String? = null,
    onUp: () -> Unit = {}, onDown: () -> Unit,
) {
    var held by remember { mutableStateOf(false) }
    val down by rememberUpdatedState(onDown)
    val up by rememberUpdatedState(onUp)
    val scale by animateFloatAsState(if (held) .955f else 1f, Snap, label = "key")
    if (repeat) LaunchedEffect(held) { if (held) { delay(360); while (true) { down(); delay(42) } } }
    DisposableEffect(Unit) { onDispose { if (held) up() } }
    val on = lit || accent
    Box(
        modifier.graphicsLayer { scaleX = scale; scaleY = scale }.clip(shape)
            .background(if (on) (if (held) Accent.copy(alpha = .82f) else Accent) else if (held) S3 else S1)
            .rim(shape, if (on) Color.Transparent else Edge, if (on) Color.Black.copy(alpha = .15f) else if (look.dark) Color.Black.copy(alpha = .28f) else Edge, held)
            .semantics { role = Role.Button; contentDescription = label; selected = lit; onClick { down(); up(); true } }
            .pointerInput(Unit) {
                awaitEachGesture {
                    awaitFirstDown().consume()
                    held = true; down()
                    try {
                        while (true) {
                            val e = awaitPointerEvent()
                            e.changes.forEach { it.consume() }
                            if (e.changes.none { it.pressed }) break
                        }
                    } finally { held = false; up() }
                }
            },
        contentAlignment = Alignment.Center,
    ) {
        val ink = if (on) OnAccent else tint
        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (icon != null) Icon(icon, null, tint = ink, modifier = Modifier.size(iconSize.dp))
            else Text(text, color = ink, fontSize = size.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
            if (caption != null) Text(caption, color = if (on) OnAccent.copy(alpha = .7f) else Dim, fontSize = 12.sp, maxLines = 1)
        }
    }
}

/** For things inside scrolling lists, where a touch may be the start of a scroll. */
@Composable
fun Modifier.tap(shape: Shape = R18, enabled: Boolean = true, color: Color = S1, held: Color = S3, onTap: () -> Unit): Modifier {
    val src = remember { MutableInteractionSource() }
    val pressed by src.collectIsPressedAsState()
    val scale by animateFloatAsState(if (pressed) .975f else 1f, Snap, label = "tap")
    return graphicsLayer { scaleX = scale; scaleY = scale }.clip(shape).background(if (pressed) held else color)
        .clickable(src, null, enabled, role = Role.Button, onClick = onTap)
}

/** The one kind of button: lime for the main thing to do, ink for the rest, only a line for the way out ([quiet]). */
@Composable
fun Action(label: String, modifier: Modifier = Modifier, primary: Boolean = false, enabled: Boolean = true, icon: ImageVector? = null, quiet: Boolean = false, onTap: () -> Unit) {
    val ink = if (!enabled) Dim.copy(alpha = .7f) else if (primary) OnAccent else if (quiet) Ink else look.btnInk
    val fill = if (!enabled) S3.copy(alpha = .6f) else if (primary) Accent else if (quiet) Color.Transparent else look.btn
    Row(
        modifier.tap(Pill, enabled, fill, if (primary) Accent.copy(alpha = .82f) else if (quiet) S3 else fill.copy(alpha = .8f), onTap)
            .then(if (quiet) Modifier.border(1.dp, Edge, Pill) else Modifier)
            .then(if (primary && enabled) Modifier.rim(Pill, Color.Transparent, Color.Black.copy(alpha = .15f), false) else Modifier).heightIn(min = 52.dp).padding(horizontal = 20.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(9.dp, Alignment.CenterHorizontally),
    ) {
        if (icon != null) Icon(icon, null, tint = ink, modifier = Modifier.size(19.dp))
        Text(label, color = ink, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** A small one at the end of a row or a heading. */
@Composable
fun Small(label: String, modifier: Modifier = Modifier, color: Color = Ink, enabled: Boolean = true, onTap: () -> Unit) =
    Box(modifier.heightIn(min = 48.dp).tap(Pill, enabled, Color.Transparent, S3, onTap).padding(vertical = 6.dp), contentAlignment = Alignment.Center) {
        Text(label, color = if (enabled) color else Dim, fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold, maxLines = 1,
            modifier = Modifier.border(1.dp, Edge, Pill).padding(horizontal = 14.dp, vertical = 8.dp))
    }

/** The two answers of a question. */
@Composable
fun Yes(label: String, bad: Boolean = false, enabled: Boolean = true, onTap: () -> Unit) = Answer(label, if (!enabled) S3 else if (bad) Bad else Accent, if (!enabled) Dim else if (bad) (if (look.dark) OnAccent else Color.White) else OnAccent, enabled, onTap)

@Composable
fun No(label: String, onTap: () -> Unit) = Answer(label, Color.Transparent, Ink, true, onTap)

@Composable
private fun Answer(label: String, fill: Color, ink: Color, enabled: Boolean, onTap: () -> Unit) =
    Box(Modifier.tap(Pill, enabled, fill, S3, onTap).heightIn(min = 48.dp).padding(horizontal = 22.dp), contentAlignment = Alignment.Center) { Text(label, color = ink, fontSize = 15.sp, fontWeight = FontWeight.SemiBold) }

/** Lets the bar show a page's name once its own heading is scrolled away. */
class BarState {
    var owner by mutableStateOf<Any?>(null)
    var past by mutableStateOf(false)
}
val LocalBar = compositionLocalOf { BarState() }

/** What the search is about to show: the switch or dial of this name comes into view and lights up. */
class Target { var name by mutableStateOf<String?>(null) }
val LocalTarget = compositionLocalOf { Target() }

@Composable
private fun Modifier.found(name: String): Modifier {
    val t = LocalTarget.current
    val here = t.name == name
    val glow by animateFloatAsState(if (here) 1f else 0f, tween(if (here) 150 else 700), label = "found")
    val at = remember { BringIntoViewRequester() }
    if (here) LaunchedEffect(Unit) { delay(180); at.bringIntoView(); delay(900); t.name = null }
    return bringIntoViewRequester(at).drawBehind { if (glow > 0f) drawRect(Accent, alpha = .35f * glow) }
}

/** A page that scrolls. [title] is its big heading, which moves into the bar when it leaves the screen. */
@Composable
fun Page(title: String? = null, sub: String? = null, content: @Composable ColumnScope.() -> Unit) {
    val scroll = rememberScrollState()
    if (title != null) {
        val bar = LocalBar.current
        val me = remember { Any() }
        val far = with(LocalDensity.current) { 52.dp.roundToPx() }
        val past by remember { derivedStateOf { scroll.value > far } }
        DisposableEffect(Unit) { bar.owner = me; onDispose { if (bar.owner === me) bar.owner = null } }
        LaunchedEffect(past) { bar.past = past }
    }
    Column(Modifier.fillMaxSize().verticalScroll(scroll).padding(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        if (title != null) Heading(title, sub)
        content()
    }
}

@Composable
fun Heading(title: String, sub: String? = null) = Column(Modifier.padding(start = 4.dp, end = 4.dp, top = 4.dp, bottom = 6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
    Text(title, color = Ink, style = Big, modifier = Modifier.semantics { heading() })
    if (sub != null) Body(sub)
}

val Big = TextStyle(fontSize = 36.sp, lineHeight = 38.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-.04).em)

/** Small capitals for the eye; the words as they are for TalkBack. */
@Composable
fun Section(title: String) = Text(title.uppercase(), color = Dim, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, letterSpacing = .08.em,
    modifier = Modifier.padding(start = 4.dp, top = 12.dp).clearAndSetSemantics { text = AnnotatedString(title); heading() })

@Composable
fun Body(text: String, color: Color = Dim, modifier: Modifier = Modifier) = Text(text, color = color, fontSize = 14.sp, lineHeight = 20.sp, modifier = modifier)

/** Groups rows on one surface. */
@Composable
fun Card(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) =
    Column(modifier.fillMaxWidth().card().padding(vertical = 6.dp), content = content)

fun Modifier.card(shape: Shape = R24, color: Color = S1) = clip(shape).background(color).border(1.dp, Edge, shape)

@Composable
fun RowItem(title: String, note: String? = null, icon: ImageVector? = null, tint: Color = Ink, onTap: (() -> Unit)? = null, trailing: @Composable (() -> Unit)? = null) = Row(
    (if (onTap != null) Modifier.tap(R18, onTap = onTap) else Modifier).fillMaxWidth().found(title).heightIn(min = 62.dp).padding(horizontal = 16.dp, vertical = 10.dp),
    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
) {
    if (icon != null) Badge(icon, tint)
    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(title, color = Ink, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
        if (note != null) Text(note, color = Dim, fontSize = 13.sp, lineHeight = 18.sp)
    }
    if (trailing != null) trailing() else if (onTap != null) Icon(Icons.Rounded.ChevronRight, null, tint = Dim, modifier = Modifier.size(22.dp))
}

/** The square before a row. Lime when the thing is live, amber when it needs somebody. */
@Composable
fun Badge(icon: ImageVector, tint: Color = Ink, size: Int = 40) {
    val live = tint == Accent
    val warn = tint == Warn
    Box(Modifier.size(size.dp).clip(R12).background(if (live) Accent else if (warn) WarnBg else S2).then(if (live || warn) Modifier else Modifier.border(1.dp, Edge, R12)), contentAlignment = Alignment.Center) {
        Icon(icon, null, tint = if (live) OnAccent else tint, modifier = Modifier.size((size * .52f).dp))
    }
}

/** The whole row switches. */
/**
 * 0 to 1 over and over, but only [rounds] times and then again when [key] changes: an animation that never ends keeps the
 * whole phone drawing a hundred times a second for as long as the page is open. Rests at 0.
 */
@Composable
internal fun rememberRounds(ms: Int, rounds: Int, key: Any? = Unit, back: Boolean = false): androidx.compose.runtime.State<Float> {
    val a = remember { androidx.compose.animation.core.Animatable(0f) }
    LaunchedEffect(key) {
        a.snapTo(0f)
        repeat(rounds) {
            a.animateTo(1f, tween(ms, easing = if (back) androidx.compose.animation.core.FastOutSlowInEasing else androidx.compose.animation.core.LinearEasing))
            if (back) a.animateTo(0f, tween(ms)) else a.snapTo(0f)
        }
    }
    return a.asState()
}

@Composable
fun Toggle(label: String, note: String? = null, value: Boolean, onChange: (Boolean) -> Unit) {
    val src = remember { MutableInteractionSource() }
    val pressed by src.collectIsPressedAsState()
    Box(Modifier.toggleable(value, src, null, role = Role.Switch, onValueChange = onChange)) { RowItem(label, note) { Knob(value, pressed) } }
}

/** It stretches while it is held and lands with a little bounce, like the one on the laptop. */
@Composable
private fun Knob(on: Boolean, pressed: Boolean) {
    val x by animateFloatAsState(if (on) 1f else 0f, spring(.62f, 480f), label = "knob")
    val long by animateFloatAsState(if (pressed) 1f else 0f, tween(150), label = "long")
    val o = look
    val c = lerp(o.track, o.trackOn, x.coerceIn(0f, 1f))
    val k = lerp(Color.White, o.knobOn, x.coerceIn(0f, 1f))
    Canvas(Modifier.size(50.dp, 30.dp)) {
        drawRoundRect(c, cornerRadius = CornerRadius(size.height / 2))
        val h = 22.dp.toPx(); val w = h + 5.dp.toPx() * long; val m = 4.dp.toPx()
        drawRoundRect(k, Offset(m + (size.width - 2 * m - w) * x, m), Size(w, h), CornerRadius(h / 2))
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun Dial(label: String, value: Float, range: ClosedFloatingPointRange<Float>, note: String? = null, onChange: (Float) -> Unit) = Column(
    Modifier.found(label).padding(horizontal = 16.dp, vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(2.dp),
) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, color = Ink, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
        Text("%.1f".format(value), color = Ink, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, style = Numbers)
    }
    if (note != null) Text(note, color = Dim, fontSize = 13.sp, lineHeight = 18.sp)
    val f = (value - range.start) / (range.endInclusive - range.start)
    Slider(value, onChange, Modifier.height(40.dp).semantics { contentDescription = label }, valueRange = range,
        thumb = { Box(Modifier.size(24.dp).clip(CircleShape).background(Ink), contentAlignment = Alignment.Center) { Box(Modifier.size(9.dp).clip(CircleShape).background(Accent)) } },
        track = {
            Box(Modifier.fillMaxWidth().height(6.dp).clip(CircleShape).background(S3)) {
                Box(Modifier.fillMaxWidth(f.coerceIn(0f, 1f)).fillMaxHeight().background(look.trackOn))
            }
        })
}

/** Two or three choices with a sliding highlight. */
@Composable
fun Segments(options: List<String>, picked: Int, modifier: Modifier = Modifier, onPick: (Int) -> Unit) = BoxWithConstraints(
    modifier.fillMaxWidth().height(48.dp).card(Pill, if (look.dark) S1 else S2).padding(4.dp),
) {
    val w = maxWidth / options.size
    val x by animateDpAsState(w * picked, spring(.78f, Spring.StiffnessMediumLow), label = "seg")
    Box(Modifier.offset { androidx.compose.ui.unit.IntOffset(x.roundToPx(), 0) }.width(w).fillMaxHeight().clip(Pill).background(Accent))
    Row {
        options.forEachIndexed { i, o ->
            Box(
                Modifier.weight(1f).fillMaxHeight().clickable(remember { MutableInteractionSource() }, null, role = Role.Tab) { onPick(i) }
                    .semantics { selected = i == picked },
                contentAlignment = Alignment.Center,
            ) { Text(o, color = if (i == picked) OnAccent else Dim, fontSize = 14.sp, fontWeight = FontWeight.SemiBold, maxLines = 1) }
        }
    }
}

@Composable
fun Bar(fraction: Float, modifier: Modifier = Modifier) {
    val f by animateFloatAsState(fraction.coerceIn(0f, 1f), label = "bar")
    Box(modifier.fillMaxWidth().height(5.dp).clip(CircleShape).background(S3)) {
        Box(Modifier.fillMaxWidth(f).fillMaxHeight().clip(CircleShape).background(look.trackOn))
    }
}

@Composable
fun Gap(n: Int) = Spacer(Modifier.size(n.dp))
