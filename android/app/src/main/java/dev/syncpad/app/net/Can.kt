package dev.syncpad.app.net

import org.json.JSONObject

/** What the laptop lets this phone do, from its welcome's "can" and later "can" messages. The laptop decides and checks; this is for showing it. */
data class Can(private val levels: Map<String, String> = emptyMap(), private val now: Set<String> = emptySet()) {
    fun may(key: String) = levels[key].let { it == null || it == "yes" || it == "ask" && key in now }
    /** The person at the laptop can be asked. */
    fun asks(key: String) = !may(key) && levels[key] == "ask"

    companion object {
        /** Laptops before 0.16 say nothing, and allow everything. */
        fun parse(m: JSONObject?): Can {
            if (m == null) return Can()
            val now = m.optJSONArray("now")
            return Can(listOf("control", "view", "files", "clip").filter { m.has(it) }.associateWith { m.optString(it) },
                (0 until (now?.length() ?: 0)).map { now!!.optString(it) }.toSet())
        }
    }
}
