package dev.syncpad.app.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.LockOpen
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/**
 * Unlocking the laptop: the first time, the person types the laptop's PIN or password and it is
 * saved encrypted on this phone; every time, the phone asks for a fingerprint or its screen lock
 * before it is read and typed on the laptop's lock screen.
 */
@Composable
fun Unlocker(shell: Shell, content: @Composable (start: () -> Unit) -> Unit) {
    val hub = shell.hub
    val host = hub.current.orEmpty()
    var asking by remember { mutableStateOf(false) }
    val start = {
        if (host.isEmpty()) hub.notice = "Pair with a laptop first"
        else if (!hub.vault.has(host)) asking = true
        else shell.confirm("Unlock ${hub.laptopName}") {
            val secret = hub.vault.read(host)
            if (secret == null) { hub.vault.forget(host); asking = true } else hub.unlock(secret)
        }
    }
    content(start)
    if (asking) {
        var secret by remember { mutableStateOf("") }
        AlertDialog(onDismissRequest = { asking = false }, shape = R24,
            title = { Text("Unlock ${hub.laptopName}") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Body("Type the laptop's PIN or password once. It is kept encrypted on this phone and is only used after your fingerprint or screen lock. The laptop never stores it.")
                    OutlinedTextField(secret, { secret = it.take(128) }, Modifier.fillMaxWidth(), singleLine = true, shape = R18,
                        label = { Text("PIN or password") }, visualTransformation = PasswordVisualTransformation(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
                }
            },
            confirmButton = {
                TextButton({
                    val s = secret
                    asking = false
                    shell.confirm("Save the PIN for ${hub.laptopName}") {
                        if (runCatching { hub.vault.save(host, s) }.isFailure) hub.notice = "Set a screen lock on this phone first"
                        else hub.unlock(s)
                    }
                }, enabled = secret.isNotEmpty()) { Text("Save and unlock") }
            },
            dismissButton = { TextButton({ asking = false }) { Text("Cancel", color = Dim) } })
    }
}

/** Shown over the pad while the laptop is locked. */
@Composable
fun LockedBar(shell: Shell) = Unlocker(shell) { start ->
    Row(Modifier.fillMaxWidth().clip(R18).background(S1).padding(start = 16.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Icon(Icons.Rounded.Lock, null, tint = Accent, modifier = Modifier.size(20.dp))
        Text("Laptop is locked", color = Ink, fontSize = 15.sp, fontWeight = FontWeight.Medium, modifier = Modifier.weight(1f))
        Action("Unlock", Modifier.width(120.dp), primary = true, icon = Icons.Rounded.LockOpen, onTap = start)
    }
}
