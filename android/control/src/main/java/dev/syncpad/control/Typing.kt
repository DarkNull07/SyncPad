package dev.syncpad.control

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.InputMethod
import android.os.Bundle
import android.os.SystemClock
import android.view.KeyCharacterMap
import android.view.KeyEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.inputmethod.EditorInfo
import androidx.annotation.RequiresApi
import dev.syncpad.app.control.wire.AddonWire

/** Types into whatever has the focus. False: nothing there takes text. */
interface Typing {
    fun text(s: String): Boolean
    fun key(name: String, mods: Int): Boolean
}

/** Android 13 and newer: the way a keyboard types. Nothing on the screen is read. */
@RequiresApi(33)
class KeyboardTyping(private val service: AccessibilityService) : Typing {
    private val field: InputMethod.AccessibilityInputConnection?
        get() = service.inputMethod?.takeIf { it.currentInputStarted }?.currentInputConnection

    override fun text(s: String): Boolean { (field ?: return false).commitText(s, 1, null); return true }

    override fun key(name: String, mods: Int): Boolean {
        val f = field ?: return false
        if (mods and AddonWire.CTRL != 0) menu(name, mods)?.let { f.performContextMenuAction(it); return true }
        if (name == "enter" && mods == 0) {
            // Search, Go, Send and Next where the field has one; a new line otherwise.
            val o = service.inputMethod?.currentInputEditorInfo?.imeOptions ?: 0
            val action = o and EditorInfo.IME_MASK_ACTION
            if (o and EditorInfo.IME_FLAG_NO_ENTER_ACTION == 0 && action != EditorInfo.IME_ACTION_NONE && action != EditorInfo.IME_ACTION_UNSPECIFIED) {
                f.performEditorAction(action)
                return true
            }
        }
        val code = CODES[name] ?: name.singleOrNull()?.let { KeyCharacterMap.load(KeyCharacterMap.VIRTUAL_KEYBOARD).getEvents(charArrayOf(it.lowercaseChar()))?.firstOrNull()?.keyCode } ?: return false
        val meta = (if (mods and AddonWire.CTRL != 0) KeyEvent.META_CTRL_ON or KeyEvent.META_CTRL_LEFT_ON else 0) or
            (if (mods and AddonWire.SHIFT != 0) KeyEvent.META_SHIFT_ON or KeyEvent.META_SHIFT_LEFT_ON else 0) or
            (if (mods and AddonWire.ALT != 0) KeyEvent.META_ALT_ON or KeyEvent.META_ALT_LEFT_ON else 0)
        val t = SystemClock.uptimeMillis()
        for (a in intArrayOf(KeyEvent.ACTION_DOWN, KeyEvent.ACTION_UP))
            f.sendKeyEvent(KeyEvent(t, t, a, code, 0, meta, KeyCharacterMap.VIRTUAL_KEYBOARD, 0, KeyEvent.FLAG_SOFT_KEYBOARD or KeyEvent.FLAG_KEEP_TOUCH_MODE))
        return true
    }

    private fun menu(name: String, mods: Int): Int? = when (name.lowercase()) {
        "a" -> android.R.id.selectAll
        "c" -> android.R.id.copy
        "x" -> android.R.id.cut
        "v" -> android.R.id.paste
        "y" -> android.R.id.redo
        "z" -> if (mods and AddonWire.SHIFT != 0) android.R.id.redo else android.R.id.undo
        else -> null
    }

    private companion object {
        val CODES = mapOf(
            "enter" to KeyEvent.KEYCODE_ENTER, "backspace" to KeyEvent.KEYCODE_DEL, "delete" to KeyEvent.KEYCODE_FORWARD_DEL, "tab" to KeyEvent.KEYCODE_TAB,
            "left" to KeyEvent.KEYCODE_DPAD_LEFT, "right" to KeyEvent.KEYCODE_DPAD_RIGHT, "up" to KeyEvent.KEYCODE_DPAD_UP, "down" to KeyEvent.KEYCODE_DPAD_DOWN,
            "home" to KeyEvent.KEYCODE_MOVE_HOME, "end" to KeyEvent.KEYCODE_MOVE_END, "pageup" to KeyEvent.KEYCODE_PAGE_UP, "pagedown" to KeyEvent.KEYCODE_PAGE_DOWN,
        )
    }
}

/**
 * Android 12 and older: changes the text of the focused field around its cursor. The text is held only
 * for the length of one change. Password fields show dots instead of their text, so changing one would
 * ruin it: they are left alone.
 */
class FieldTyping(private val service: AccessibilityService) : Typing {
    private fun field(): AccessibilityNodeInfo? = service.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)?.takeIf { it.refresh() && it.isEditable && !it.isPassword }

    private fun read(n: AccessibilityNodeInfo) = TextEdit.of(if (n.isShowingHintText) "" else n.text?.toString().orEmpty(), n.textSelectionStart, n.textSelectionEnd)

    private fun select(n: AccessibilityNodeInfo, e: TextEdit) = n.performAction(AccessibilityNodeInfo.ACTION_SET_SELECTION, Bundle().apply {
        putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_START_INT, e.from)
        putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_END_INT, e.to)
    })

    private fun change(f: (TextEdit) -> TextEdit): Boolean {
        val n = field() ?: return false
        val was = read(n)
        val now = f(was)
        if (now.text != was.text) {
            val ok = n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, Bundle().apply { putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, now.text) })
            if (!ok) return false
            n.refresh()
        }
        select(n, now)
        return true
    }

    override fun text(s: String) = change { it.insert(s) }

    override fun key(name: String, mods: Int): Boolean {
        if (mods and AddonWire.CTRL != 0) return when (name.lowercase()) {
            "a" -> change { it.all() }
            "c" -> field()?.performAction(AccessibilityNodeInfo.ACTION_COPY) ?: false
            "x" -> field()?.performAction(AccessibilityNodeInfo.ACTION_CUT) ?: false
            "v" -> field()?.performAction(AccessibilityNodeInfo.ACTION_PASTE) ?: false
            else -> false
        }
        return when (name) {
            "enter" -> {
                val n = field() ?: return false
                if (n.isMultiLine) change { it.insert("\n") }
                else android.os.Build.VERSION.SDK_INT >= 30 && n.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)
            }
            "backspace" -> change { it.backspace() }
            "delete" -> change { it.delete() }
            "left" -> change { it.left() }
            "right" -> change { it.right() }
            "home" -> change { it.home() }
            "end" -> change { it.end() }
            "up" -> line(AccessibilityNodeInfo.ACTION_PREVIOUS_AT_MOVEMENT_GRANULARITY)
            "down" -> line(AccessibilityNodeInfo.ACTION_NEXT_AT_MOVEMENT_GRANULARITY)
            else -> false
        }
    }

    private fun line(action: Int): Boolean = field()?.performAction(action, Bundle().apply {
        putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_MOVEMENT_GRANULARITY_INT, AccessibilityNodeInfo.MOVEMENT_GRANULARITY_LINE)
        putBoolean(AccessibilityNodeInfo.ACTION_ARGUMENT_EXTEND_SELECTION_BOOLEAN, false)
    }) ?: false
}
