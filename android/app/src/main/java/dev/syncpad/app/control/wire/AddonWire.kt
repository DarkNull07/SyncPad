package dev.syncpad.app.control.wire

/**
 * What SyncPad and the add-on "SyncPad Control" say to each other over a Binder. Both apps are
 * built from this one file. Every call is one-way, so neither ever waits for the other.
 */
object AddonWire {
    const val VERSION = 1
    const val APP = "dev.syncpad.app"
    const val ADDON = "dev.syncpad.control"
    const val SERVICE = "dev.syncpad.control.BridgeService"
    const val SETUP = "dev.syncpad.control.MainActivity"
    /** Declared by the add-on, signature level: only apps signed with the same key get it. */
    const val PERMISSION = "dev.syncpad.control.permission.DRIVE"
    const val NAME = "dev.syncpad.control.Bridge"

    // SyncPad -> add-on. The numbers are Binder transaction codes.
    const val HELLO = 1          // int version, binder for the answers
    const val TOUCH = 2          // int action, float x, float y, long ms
    const val SCROLL = 3         // float x, float y, int dx, int dy
    const val NAV = 4            // string
    const val TEXT = 5           // string, at most TEXT_MAX
    const val KEY = 6            // string name, int mods
    const val RELEASE = 7

    // Add-on -> SyncPad, on the binder given in HELLO.
    const val STATE = 1          // int version, int 1 when it is turned on in Accessibility settings

    const val TEXT_MAX = 2000
    const val CTRL = 1
    const val SHIFT = 2
    const val ALT = 4

    fun mods(names: Set<String>) = (if ("ctrl" in names) CTRL else 0) or (if ("shift" in names) SHIFT else 0) or (if ("alt" in names) ALT else 0)
}
