package dev.syncpad.control

/**
 * A text field's words and cursor, for Android 12 and older, where the whole text has to be set at
 * once. Pure JVM. Used for one change and thrown away.
 */
data class TextEdit(val text: String, val from: Int, val to: Int) {
    fun insert(s: String) = TextEdit(text.substring(0, from) + s + text.substring(to), from + s.length, from + s.length)

    fun backspace() = when {
        from != to -> insert("")
        from == 0 -> this
        else -> copy(from = text.offsetByCodePoints(from, -1)).insert("")
    }

    fun delete() = when {
        from != to -> insert("")
        to == text.length -> this
        else -> copy(to = text.offsetByCodePoints(to, 1)).insert("")
    }

    fun left() = at(if (from != to || from == 0) from else text.offsetByCodePoints(from, -1))
    fun right() = at(if (from != to || to == text.length) to else text.offsetByCodePoints(to, 1))
    fun home() = at(text.lastIndexOf('\n', from - 1) + 1)
    fun end() = at(text.indexOf('\n', to).let { if (it < 0) text.length else it })
    fun all() = copy(from = 0, to = text.length)
    private fun at(i: Int) = copy(from = i, to = i)

    companion object {
        /** Android's numbers can be -1, the wrong way round or past the end. */
        fun of(text: String, start: Int, end: Int): TextEdit {
            val a = if (start < 0) text.length else start.coerceAtMost(text.length)
            val b = if (end < 0) a else end.coerceAtMost(text.length)
            return TextEdit(text, minOf(a, b), maxOf(a, b))
        }
    }
}
