package dev.syncpad.app.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Notes
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.syncpad.app.Clip
import dev.syncpad.app.ClipHistory
import dev.syncpad.app.ClipHistory.Stage
import kotlinx.coroutines.delay
import java.text.DateFormat
import java.util.Date

/** What the laptop remembers of its clipboard. The texts are other people's words: shown as plain text, never opened. */
@Composable
fun ClipsPage(shell: Shell) {
    val hub = shell.hub
    val clips = hub.clips
    DisposableEffect(Unit) { clips.open(); onDispose { clips.close() } }
    val may = hub.can.may("clip")
    var kept by remember { mutableStateOf(false) }
    LaunchedEffect(may) { if (!may) kept = true else if (kept) { kept = false; clips.refresh() } }       // allowed just now: look again
    if (hub.online && !may) return                     // the bar above says why
    val stage = clips.stage
    var words by remember { mutableStateOf("") }
    LaunchedEffect(words) { delay(250); clips.find(words) }
    Column(Modifier.fillMaxSize().padding(start = 12.dp, end = 12.dp, top = 12.dp)) {
        if (stage == Stage.READY || stage == Stage.LOADING) Row(Modifier.fillMaxWidth().padding(top = 4.dp, bottom = 10.dp), verticalAlignment = Alignment.CenterVertically) { Search(words) { words = it } }
        Box(Modifier.weight(1f).fillMaxWidth()) {
            when (stage) {
                Stage.AWAY -> Told(Icons.Rounded.LinkOff, "Not connected", "Connect to your laptop over Wi-Fi, USB or the internet to see its clipboard history.")
                Stage.OLD -> Told(Icons.Rounded.SystemUpdate, "Update SyncPad on the laptop", "Its version is older and has no clipboard history yet. Open SyncPad there, then Settings, then Check now.")
                Stage.OFF -> Told(Icons.Rounded.HistoryToggleOff, "History is off on the laptop", "To use it, open Clipboard history in the SyncPad window on the laptop and press Turn on.")
                Stage.SILENT -> Told(Icons.Rounded.HourglassEmpty, "The laptop did not answer", null, "Try again") { clips.refresh() }
                Stage.LOADING -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(28.dp).semantics { contentDescription = "Loading" }, color = Mark, strokeWidth = 3.dp) }
                Stage.READY -> when {
                    clips.clips.isNotEmpty() -> Clips(clips, shell)
                    words.isNotBlank() -> Told(Icons.Rounded.SearchOff, "Nothing found", "Try fewer or other words.")
                    else -> Told(Icons.Rounded.ContentPaste, "Nothing copied yet", "Copy something on the laptop, or press Send to laptop to add what you copied here.")
                }
            }
        }
        if (stage != Stage.AWAY) Action("Send to laptop", Modifier.fillMaxWidth().padding(vertical = 10.dp), icon = Icons.Rounded.ArrowUpward) { hub.sendClip() }
    }
}

@Composable
private fun RowScope.Search(value: String, set: (String) -> Unit) {
    val focus = LocalFocusManager.current
    Row(Modifier.weight(1f).clip(R18).background(S1).heightIn(min = 48.dp).padding(start = 16.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Icon(Icons.Rounded.Search, null, tint = Dim, modifier = Modifier.size(20.dp))
        Box(Modifier.weight(1f)) {
            if (value.isEmpty()) Text("Search", color = Dim, fontSize = 16.sp)
            BasicTextField(value, { set(it.take(100)) }, Modifier.fillMaxWidth().semantics { contentDescription = "Search the clipboard history" }, textStyle = TextStyle(color = Ink, fontSize = 16.sp),
                cursorBrush = SolidColor(Mark), singleLine = true, keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search), keyboardActions = KeyboardActions(onSearch = { focus.clearFocus() }))
        }
        if (value.isNotEmpty()) Box(Modifier.size(44.dp).tap(R12, color = androidx.compose.ui.graphics.Color.Transparent) { set("") }, contentAlignment = Alignment.Center) { Icon(Icons.Rounded.Close, "Clear the search", tint = Dim, modifier = Modifier.size(20.dp)) }
    }
}

@Composable
private fun Clips(history: ClipHistory, shell: Shell) {
    val list = history.clips
    val state = rememberLazyListState()
    // The next page is asked for a little before its place comes into view.
    val end by remember { derivedStateOf { (state.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: 0) >= state.layoutInfo.totalItemsCount - 8 } }
    LaunchedEffect(end, list.size) { if (end) history.more() }
    var now by remember { mutableLongStateOf(System.currentTimeMillis() / 1000) }
    LaunchedEffect(list) { while (true) { now = System.currentTimeMillis() / 1000; delay(30_000) } }
    LazyColumn(Modifier.fillMaxSize(), state, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        items(list, key = { it.id }) { c -> ClipRow(c, now, history.thumbs[c.id], history.fetching == c.id, { history.thumb(c.id) }) { shell.haptic(8); history.copy(c) } }
    }
}

@Composable
private fun ClipRow(c: Clip, now: Long, thumb: androidx.compose.ui.graphics.ImageBitmap?, busy: Boolean, wantThumb: () -> Unit, onTap: () -> Unit) {
    if (c.kind == "picture" && thumb == null) LaunchedEffect(c.id) { wantThumb() }
    Row(Modifier.fillMaxWidth().tap(R18, onTap = onTap).semantics(mergeDescendants = true) {}.heightIn(min = 68.dp).padding(horizontal = 14.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
        if (thumb != null) Image(thumb, null, Modifier.size(84.dp, 56.dp).clip(R12), contentScale = ContentScale.Crop)
        else Box(Modifier.size(40.dp).clip(R12).background(S2), contentAlignment = Alignment.Center) {
            Icon(when (c.kind) { "link" -> Icons.Rounded.Link; "picture" -> Icons.Rounded.Image; else -> Icons.AutoMirrored.Rounded.Notes }, null, tint = Dim, modifier = Modifier.size(21.dp))
        }
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(if (c.kind == "picture") "Picture" else c.text, color = Ink, fontSize = 15.sp, lineHeight = 20.sp, fontWeight = FontWeight.Medium, maxLines = 3, overflow = TextOverflow.Ellipsis)
            Text(listOfNotNull(if (c.type == "this") "Laptop" else c.from, ago(now - c.at, c.at), if (c.kind == "picture") "${c.width} × ${c.height}" else if (c.length > 240) "%,d characters".format(java.util.Locale.US, c.length) else null).joinToString(" · "),
                color = Dim, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        if (busy) CircularProgressIndicator(Modifier.size(20.dp), color = Mark, strokeWidth = 2.dp)
        else if (c.pinned) Icon(Icons.Rounded.PushPin, "Pinned", tint = Mark, modifier = Modifier.size(18.dp))
    }
}

/** [s] seconds ago, in the fewest words. */
internal fun ago(s: Long, at: Long): String = when {
    s < 60 -> "Just now"
    s < 3600 -> "${s / 60} min ago"
    s < 86_400 -> "${s / 3600} h ago"
    else -> DateFormat.getDateInstance(DateFormat.MEDIUM).format(Date(at * 1000))
}

/** A page with nothing on it says why, and what to do. */
@Composable
internal fun Told(icon: ImageVector, title: String, text: String?, action: String? = null, onTap: () -> Unit = {}) = Column(
    Modifier.fillMaxSize().padding(horizontal = 28.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center,
) {
    Box(Modifier.size(76.dp).clip(R24).background(Accent), contentAlignment = Alignment.Center) { Icon(icon, null, tint = OnAccent, modifier = Modifier.size(34.dp)) }
    Gap(18)
    Text(title, color = Ink, fontSize = 24.sp, lineHeight = 28.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = (-.6).sp, textAlign = TextAlign.Center)
    if (text != null) { Gap(8); Text(text, color = Dim, fontSize = 15.sp, lineHeight = 22.sp, textAlign = TextAlign.Center) }
    if (action != null) { Gap(18); Action(action, onTap = onTap) }
}
