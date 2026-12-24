package dev.syncpad.app.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp

/**
 * The look of the window on the laptop (host/syncpad/webui/app.css), with the same names and values: warm paper or
 * warm charcoal, bars that are black in both, and lime as a fill that means live, selected or the main action.
 */
class Palette(
    val dark: Boolean, val bg: Color, val ink: Color, val dim: Color, val acc: Color, val accInk: Color, val mark: Color,
    val card: Color, val line: Color, val surf: Color, val press: Color, val menu: Color,
    val deep2: Color, val deep3: Color, val barInk: Color, val barLine: Color,
    val hero: Color, val heroLine: Color, val heroInk: Color, val heroDim: Color, val btn: Color, val btnInk: Color,
    val track: Color, val trackOn: Color, val knobOn: Color, val warn: Color, val warnBg: Color, val bad: Color, val tints: List<Color>,
)

val Light = Palette(false, Color(0xFFF4F2EC), Color(0xFF0E0F0C), Color(0xFF6A6C63), Color(0xFFC8F250), Color(0xFF0E0F0C), Color(0xFF4A6A00),
    Color.White, Color(0xFFE2DFD6), Color(0xFFF4F2EC), Color(0xFFE9E6DD), Color.White,
    Color(0xFF22231F), Color(0xFF33352F), Color(0xFFB5B7AD), Color.Transparent,
    Color(0xFF0E0F0C), Color.Transparent, Color.White, Color(0xFF9A9C92), Color(0xFF0E0F0C), Color.White,
    Color(0xFFD5D2C8), Color(0xFF0E0F0C), Color(0xFFC8F250), Color(0xFF955400), Color(0xFFFFF1DC), Color(0xFFC42B1C),
    listOf(Color(0xFF3559C7), Color(0xFF0E7A5F), Color(0xFFBF4128), Color(0xFF8038B0), Color(0xFF8A5C00), Color(0xFF56616A)))

val Dark = Palette(true, Color(0xFF1A1916), Color(0xFFF2EFE6), Color(0xFFA9A497), Color(0xFFB9DE4C), Color(0xFF12150A), Color(0xFFB9DE4C),
    Color(0xFF211F1B), Color(0xFF34312B), Color(0xFF2A2823), Color(0xFF3A3731), Color(0xFF262420),
    Color(0xFF1E1D19), Color(0xFF2E2B26), Color(0xFFB5B0A3), Color(0xFF2B2823),
    Color(0xFF0D0C0A), Color(0xFF34312B), Color(0xFFF2EFE6), Color(0xFF9C978A), Color(0xFF34312B), Color(0xFFF2EFE6),
    Color(0xFF3A3731), Color(0xFFB9DE4C), Color(0xFF12150A), Color(0xFFF2B35A), Color(0xFF2F2516), Color(0xFFFF7B6B),
    listOf(Color(0xFF9DB8FF), Color(0xFF7FE0C3), Color(0xFFFF9E8A), Color(0xFFE3B7FF), Color(0xFFFFD27A), Color(0xFFB9C2C9)))

/** The palette in use. The names below read it, so whatever is drawn with them follows a change. */
var look by mutableStateOf(Dark); private set

val Bg get() = look.bg
/** Cards. */
val S1 get() = look.card
/** Quiet things on a card. */
val S2 get() = look.surf
/** Pressed, and tracks. */
val S3 get() = look.press
val Edge get() = look.line
val Menu get() = look.menu
val Ink get() = look.ink
val Dim get() = look.dim
/** Lime as a fill. On paper it cannot be read as text or a thin icon: that is what [Mark] is for. */
val Accent get() = look.acc
val OnAccent get() = look.accInk
val Mark get() = look.mark
val Warn get() = look.warn
val WarnBg get() = look.warnBg
val Bad get() = look.bad

/** The bars at the top and bottom, and the stages the pad and the devices are on. Black in both themes. */
val Deep = Color(0xFF090908)
val Deep2 get() = look.deep2
val Deep3 get() = look.deep3
val BarInk get() = look.barInk
val BarLine get() = look.barLine
val Hero get() = look.hero
val HeroLine get() = look.heroLine
val HeroInk get() = look.heroInk
val HeroDim get() = look.heroDim

/** Tints for deck keys. Muted, so they sort keys without competing with the accent. */
val Tints get() = look.tints

val Themes = listOf("System", "Light", "Dark")

/** [pick]: a place in [Themes]. */
@Composable
fun Theme(pick: Int = 0, content: @Composable () -> Unit) {
    val p = if (if (pick == 0) isSystemInDarkTheme() else pick == 2) Dark else Light
    if (look !== p) look = p                  // before anything reads it, so that no frame has the other one
    val scheme = if (p.dark) darkColorScheme() else lightColorScheme()
    MaterialTheme(
        scheme.copy(primary = p.mark, onPrimary = if (p.dark) p.accInk else Color.White, background = p.bg, onBackground = p.ink, surface = p.card, onSurface = p.ink, onSurfaceVariant = p.dim,
            surfaceContainerHigh = p.menu, surfaceContainer = p.menu, surfaceContainerHighest = p.surf, outline = p.line, secondaryContainer = p.press, onSecondaryContainer = p.ink),
        typography = Typography(bodyLarge = TextStyle(fontSize = 16.sp, letterSpacing = 0.sp), bodyMedium = TextStyle(fontSize = 14.sp, letterSpacing = 0.sp), headlineSmall = TextStyle(fontSize = 22.sp, lineHeight = 28.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-.02).em)),
        content = content,
    )
}
