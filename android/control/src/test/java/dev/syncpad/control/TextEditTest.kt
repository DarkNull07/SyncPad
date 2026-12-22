package dev.syncpad.control

import org.junit.Assert.*
import org.junit.Test

class TextEditTest {
    private fun e(s: String): TextEdit {                     // | marks the cursor or both ends of a selection
        val a = s.indexOf('|'); val b = s.lastIndexOf('|')
        return TextEdit(s.replace("|", ""), a, if (a == b) a else b - 1)
    }
    @Test fun keepsTheTextAroundTheCursor() {
        assertEquals(e("ab|cd"), e("a|cd").insert("b"))
        assertEquals(e("aX|d"), e("a|bc|d").insert("X"))
    }
    @Test fun deletes() {
        assertEquals(e("|b"), e("a|b").backspace()); assertEquals(e("|ab"), e("|ab").backspace())
        assertEquals(e("a|"), e("a|b").delete()); assertEquals(e("a|"), e("a|").delete())
        assertEquals(e("a|d"), e("a|bc|d").backspace())
        assertEquals("a whole emoji", e("x|"), e("x😀|").backspace())
        assertEquals(e("|x"), e("|😀x").delete())
    }
    @Test fun moves() {
        assertEquals(e("a|b"), e("ab|").left()); assertEquals(e("ab|"), e("a|b").right())
        assertEquals(e("a|bc"), e("a|b|c").left()); assertEquals(e("ab|c"), e("a|b|c").right())
        assertEquals(e("x\n|ab\ny"), e("x\nab|\ny").home()); assertEquals(e("x\nab|\ny"), e("x\n|ab\ny").end())
        assertEquals(e("|ab"), e("a|b").home()); assertEquals(e("|\nab"), e("|\nab").home()); assertEquals(e("|ab|"), e("a|b").all())
    }
    @Test fun oddNumbersFromAndroid() {
        assertEquals(e("abc|"), TextEdit.of("abc", -1, -1)); assertEquals(e("a|b|c"), TextEdit.of("abc", 2, 1)); assertEquals(e("abc|"), TextEdit.of("abc", 9, 9))
    }
}
