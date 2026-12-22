package dev.syncpad.app.control

/**
 * Something that can touch and type on this phone for the laptop, while the screen is shared.
 * Two exist: the helper started over the cable ("shell") and the add-on app ("addon").
 *
 * Positions are fractions 0..1 of the screen as it is turned now. Calls come from one thread, in
 * order, and must return at once.
 */
interface PhoneControl {
    /** "shell" or "addon". */
    val kind: String

    /** Whether it would work right now. Cheap: asked often. */
    val ready: Boolean

    /** One finger. action: [DOWN], [MOVE], [UP] or [CANCEL]; ms: the laptop's clock, for speeds. */
    fun touch(action: Int, x: Float, y: Float, ms: Long)

    /** Wheel units, 120 per notch, at that place. Positive dy scrolls towards the top. */
    fun scroll(x: Float, y: Float, dx: Int, dy: Int)

    /** back, home, recents, notifications, quick, volup, voldown. False: it cannot. */
    fun nav(action: String): Boolean

    /** Types text into whatever has the focus. */
    fun text(s: String): Boolean

    /** enter, backspace, delete, tab, escape, left, right, up, down, home, end, pageup, pagedown, or a
     *  single letter with mods ("ctrl", "shift", "alt"). */
    fun key(name: String, mods: Set<String>): Boolean

    /** Lets go of everything: the laptop left or sharing stopped. */
    fun release()

    companion object {
        const val DOWN = 0
        const val MOVE = 1
        const val UP = 2
        const val CANCEL = 3
    }
}

/** The ways there are, best first. */
object Controls {
    @Volatile var all: List<PhoneControl> = emptyList()

    fun best(): PhoneControl? = all.firstOrNull { it.ready }
}
