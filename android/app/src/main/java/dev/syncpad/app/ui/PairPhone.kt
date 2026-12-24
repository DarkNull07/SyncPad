package dev.syncpad.app.ui

import androidx.compose.foundation.border
import android.graphics.Bitmap
import android.os.SystemClock
import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.paneTitle
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.google.zxing.BarcodeFormat
import com.google.zxing.EncodeHintType
import com.google.zxing.qrcode.QRCodeWriter
import dev.syncpad.app.peer.Pairing
import dev.syncpad.app.peer.Pairing.Step
import kotlinx.coroutines.delay

/** What went wrong while pairing, in one sentence, and what the button says. [showing]: this phone showed the code. */
fun pairWords(why: String, name: String, showing: Boolean): Pair<String, String> {
    val who = name.ifEmpty { "the other phone" }
    val again = if (showing) "Show a new code" else "Scan again"
    return when (why) {
        "late" -> (if (showing) "It took too long, so the code ran out." else "Nobody tapped Pair on $who in time.") to again
        "declined" -> (if (showing) "It was called off on $who." else "It was not accepted on $who.") to again
        "unreachable" -> "The phones cannot reach each other. Put both on the same Wi-Fi." to again
        "used" -> "That code was used already. Show a new one on $who and scan it." to again
        "self" -> "That is this phone's own code. Scan the one on the other phone." to "Scan again"
        "old" -> (if (showing) "That code does not work any more." else "That code is not valid any more. Scan the new one on $who.") to again
        Pairing.NO_START -> "This phone's connection could not start." to "Try again"
        else -> "That did not work. Please try it once more." to "Try again"
    }
}

/** Pairing two phones, over whatever page is open. One step at a time, each with one thing to do. */
@Composable
fun BoxScope.PairSheet(shell: Shell) {
    val pairing = shell.hub.phones.pairing
    val step = pairing.step
    var last by remember { mutableStateOf<Step?>(null) }           // still there while the sheet leaves
    if (step != null) last = step
    if (step != null) BackHandler { pairing.close() }
    AnimatedVisibility(step != null, enter = fadeIn(tween(120)), exit = fadeOut(tween(100))) {
        Box(Modifier.fillMaxSize().background(Scrim).clickable(remember { MutableInteractionSource() }, null) { pairing.close() }.clearAndSetSemantics {})
    }
    AnimatedVisibility(step != null, Modifier.align(Alignment.BottomCenter), enter = slideInVertically(tween(320, easing = Ease)) { it }, exit = slideOutVertically(tween(130)) { it }) {
        BoxWithConstraints(contentAlignment = Alignment.BottomCenter) {
            val wide = maxWidth > maxHeight && maxHeight < 520.dp
            val tall = maxHeight
            Box(Modifier.widthIn(max = if (wide) 760.dp else 520.dp).fillMaxWidth().padding(top = 8.dp).clip(RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp)).background(Menu)
                .clickable(remember { MutableInteractionSource() }, null) {}.semantics { paneTitle = "Pair a phone" }) {
                AnimatedContent(last, contentKey = { it?.let { s -> s::class } }, transitionSpec = { fadeIn(tween(150)) togetherWith fadeOut(tween(80)) }, label = "pair") { s ->
                    Box(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().padding(start = 20.dp, end = 20.dp, top = 28.dp, bottom = 20.dp)) {
                        when (s) {
                            is Step.Showing -> Code(shell.hub.phoneName, s, wide, (tall - 330.dp).coerceIn(190.dp, 290.dp),
                                // Without any network the two could not hear each other: the direct link comes first, then the code.
                                if (shell.hub.phones.offersRadio && !shell.hub.phones.wifi) ({ pairing.close(); shell.hub.phones.wanted = true; radio(shell) }) else null)
                            is Step.Asking -> Ask("Pair with ${s.name}?", "Only if it is the phone that has just scanned this code.", "Pair", { pairing.answer(true) }, "Not now", { pairing.answer(false) }) { TwoPhones(false) }
                            is Step.Finishing -> Ask("Pairing with ${s.name}", "This takes a moment.") { TwoPhones(true) }
                            is Step.Offered -> Ask("Pair with ${s.code.name}?", "Only if you have just scanned the code on that phone.", "Pair", { pairing.join(s.code) }, "Not now", { pairing.close() }) { TwoPhones(false) }
                            is Step.Joining -> Ask("Tap Pair on ${s.name}", "It asks there now.", other = "Cancel", onOther = { pairing.close() }) { TwoPhones(true) }
                            is Step.Done -> Ask("${s.peer.name} is paired", "Photos, files and copied text now go straight between the two.") { Tick() }
                            is Step.Failed -> {
                                val (words, button) = pairWords(s.why, s.name, s.showing)
                                Ask("Not paired", words, button, {
                                    if (s.showing) pairing.show() else { pairing.close(); shell.scanPhone() }
                                }) { Box(Modifier.size(72.dp).clip(CircleShape).background(S2), contentAlignment = Alignment.Center) { Icon(Icons.Rounded.ErrorOutline, null, tint = Warn, modifier = Modifier.size(34.dp)) } }
                            }
                            null -> {}
                        }
                    }
                }
                if (last !is Step.Done) Box(Modifier.align(Alignment.TopEnd).padding(8.dp).size(48.dp).tap(CircleShape, color = Menu) { pairing.close() }, contentAlignment = Alignment.Center) {
                    Icon(Icons.Rounded.Close, "Close", tint = Dim, modifier = Modifier.size(22.dp))
                }
            }
        }
    }
}

@Composable
private fun Title(text: String) = Text(text, color = Ink, fontSize = 25.sp, lineHeight = 29.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-.7).sp, textAlign = TextAlign.Center,
    modifier = Modifier.padding(horizontal = 32.dp).semantics { heading(); liveRegion = LiveRegionMode.Polite })

@Composable
private fun Ask(title: String, note: String, main: String? = null, onMain: () -> Unit = {}, other: String? = null, onOther: () -> Unit = {}, art: @Composable () -> Unit) =
    Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
        Box(Modifier.heightIn(min = 104.dp), contentAlignment = Alignment.Center) { art() }
        Gap(18)
        Title(title)
        Gap(6)
        Text(note, color = Dim, fontSize = 15.sp, lineHeight = 21.sp, textAlign = TextAlign.Center, modifier = Modifier.padding(horizontal = 12.dp))
        Gap(24)
        if (main != null) Action(main, Modifier.fillMaxWidth(), primary = true, onTap = onMain)
        if (main != null && other != null) Gap(10)
        if (other != null) Action(other, Modifier.fillMaxWidth(), quiet = true, onTap = onOther)
    }

@Composable
private fun Code(me: String, s: Step.Showing, wide: Boolean, side: androidx.compose.ui.unit.Dp, noWifi: (() -> Unit)?) {
    @Composable fun words(modifier: Modifier) = Column(modifier, horizontalAlignment = Alignment.CenterHorizontally) {
        Title("Scan this with the other phone")
        Gap(6)
        Text("There, open SyncPad, then More, Phones, Scan a code.", color = Dim, fontSize = 15.sp, lineHeight = 21.sp, textAlign = TextAlign.Center)
    }
    @Composable fun picture(size: androidx.compose.ui.unit.Dp) = Box(Modifier.size(size).clip(R24).background(Color.White).padding(6.dp), contentAlignment = Alignment.Center) {
        val code = remember(s.link) { s.link?.let(::qr) }
        if (code != null) Image(code, "The code for the other phone", Modifier.fillMaxSize(), filterQuality = FilterQuality.None)
    }
    @Composable fun foot() = Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(3.dp)) {
        Text(me, color = Ink, fontSize = 16.sp, fontWeight = FontWeight.Medium, textAlign = TextAlign.Center)
        Countdown(s.until)
        if (noWifi != null) TextButton(noWifi) { Text("No Wi-Fi? Connect the phones directly first", color = Dim, textAlign = TextAlign.Center) }
    }
    if (wide) Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(20.dp)) {
        picture(side)
        Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally) { words(Modifier); Gap(18); foot() }
    } else Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
        words(Modifier.fillMaxWidth()); Gap(20); picture(side); Gap(16); foot(); Gap(8)
    }
}

@Composable
private fun Countdown(until: Long) {
    var left by remember(until) { mutableLongStateOf(until - SystemClock.elapsedRealtime()) }
    LaunchedEffect(until) { while (until > 0 && left > 0) { delay(left % 1000 + 20); left = until - SystemClock.elapsedRealtime() } }
    val s = ((left + 999) / 1000).coerceIn(0, 120)
    // Read out once, not every second.
    Text(if (until == 0L) "Making a code" else "New code in %d:%02d".format(s / 60, s % 60), color = Dim, fontSize = 13.sp, style = Numbers,
        modifier = Modifier.clearAndSetSemantics { contentDescription = "A new code comes by itself every two minutes" })
}

internal fun qr(text: String): ImageBitmap {
    val m = QRCodeWriter().encode(text, BarcodeFormat.QR_CODE, 0, 0, mapOf(EncodeHintType.MARGIN to 2, EncodeHintType.CHARACTER_SET to "UTF-8"))
    val px = IntArray(m.width * m.height) { if (m[it % m.width, it / m.width]) 0xFF000000.toInt() else -1 }
    return Bitmap.createBitmap(px, m.width, m.height, Bitmap.Config.ARGB_8888).asImageBitmap()
}

/** Two phones with something between them, drawn as on the map of the devices. */
@Composable
internal fun TwoPhones(moving: Boolean, modifier: Modifier = Modifier) {
    val t = if (moving) rememberInfiniteTransition(label = "two").animateFloat(0f, 1f, infiniteRepeatable(tween(1300), RepeatMode.Restart), label = "two") else null
    Canvas(modifier.clip(R24).background(Hero).border(1.dp, HeroLine, R24).padding(horizontal = 32.dp, vertical = 18.dp).size(178.dp, 96.dp)) {
        val u = size.width / 178f
        fun box(x: Float, y: Float, w: Float, h: Float, r: Float, c: Color) = drawRoundRect(c, Offset(x * u, y * u), Size(w * u, h * u), CornerRadius(r * u))
        for (x in listOf(0f, 126f)) { box(x, 0f, 52f, 96f, 13f, Accent); box(x + 2.2f, 2.2f, 47.6f, 91.6f, 11f, Hero); box(x + 5, 5f, 42f, 86f, 8.5f, Deep2); box(x + 19, 9f, 14f, 3f, 1.5f, Deep3) }
        val at = t?.value
        for (i in 0..4) {
            // Without motion (or with it switched off in Android) the dots simply lead across.
            val near = if (at == null) 1f else 1f - (kotlin.math.abs(at * 6 - 1 - i)).coerceAtMost(1.6f) / 1.6f
            drawCircle(androidx.compose.ui.graphics.lerp(Deep3, Accent, near), (2.6f + 1.4f * near) * u, Offset((65f + i * 12f) * u, 48f * u))
        }
    }
}

@Composable
private fun Tick() {
    var on by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { on = true }
    val f by animateFloatAsState(if (on) 1f else .4f, spring(.55f, Spring.StiffnessMediumLow), label = "tick")
    Box(Modifier.size(88.dp).graphicsLayer { scaleX = f; scaleY = f; alpha = ((f - .4f) * 2.5f).coerceIn(0f, 1f) }.clip(CircleShape).background(Accent), contentAlignment = Alignment.Center) {
        Icon(Icons.Rounded.Check, null, tint = OnAccent, modifier = Modifier.size(46.dp))
    }
}
