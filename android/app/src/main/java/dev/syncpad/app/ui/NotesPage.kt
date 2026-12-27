package dev.syncpad.app.ui

import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import dev.syncpad.app.notes.PhoneNotes

/** What the laptop shows of this phone beside its Start menu. Each laptop has its own switches. */
@Composable
fun NotesPage(shell: Shell) {
    val hub = shell.hub
    val n = hub.notes
    Page("On the laptop") {
        if (hub.laptops.isEmpty() || hub.current == null) { Body("Pair a laptop first. Then it can show this phone beside its Start menu."); return@Page }
        Body("Open the Start menu on ${hub.laptopName}, and this phone is right beside it. Choose what it shows.", modifier = Modifier.padding(horizontal = 4.dp))
        val on = hub.current in hub.mayNotes
        Card {
            Toggle("Notifications", "Read messages and answer them there, and see who calls. Works with every app that shows notifications.", on) { v ->
                hub.current?.let { hub.mayNotes.put(it, v) }
                if (v && !n.granted) shell.allowNotes()
            }
            if (on && !n.granted) RowItem("Allow notification access", "Android needs your permission: choose SyncPad there and switch it on.", Icons.Rounded.Lock, Warn, { shell.allowNotes() })
            val pics = hub.current in hub.mayPhotos
            Toggle("Newest photos", "The last ones you took, small. One click there opens or keeps the original.", pics) { v ->
                hub.current?.let { id -> if (!v) hub.mayPhotos.put(id, false) else if (n.photosGranted) hub.mayPhotos.put(id, true) else shell.allow(listOf(PhoneNotes.photoRight)) { ok -> n.look(); if (ok || n.photosGranted) hub.mayPhotos.put(id, true) else hub.notice = "Android did not allow the photos" } }
            }
            if (pics && !n.photosGranted) RowItem("Allow access to photos", "Android does not let SyncPad see them now. Choose Allow all.", Icons.Rounded.Lock, Warn, { shell.allow(listOf(PhoneNotes.photoRight)) { n.look() } })
        }
        if (on && !n.granted) Body("If Android says \"Restricted setting\": open App info for SyncPad, tap the three dots at the top, then \"Allow restricted settings\", and try again.", modifier = Modifier.padding(horizontal = 4.dp))
        if (hub.online && !hub.link.notes) Body("Update SyncPad on the laptop first.", Warn, Modifier.padding(horizontal = 4.dp))
        Body("They go straight to your laptop, encrypted, and stay only in its memory until SyncPad closes there. Anyone who uses that laptop can read them. Calls are answered here: their sound stays on this phone.", modifier = Modifier.padding(horizontal = 4.dp))
    }
}
