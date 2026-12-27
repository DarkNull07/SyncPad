package dev.syncpad.control

import android.app.Activity
import android.content.Intent
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowInsets
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import dev.syncpad.app.control.wire.AddonWire

/** What this app is, whether it is on, and how to turn it on or off. */
class MainActivity : Activity() {
    private lateinit var dot: View
    private lateinit var state: TextView
    private lateinit var about: TextView
    private lateinit var settings: Button
    private lateinit var back: Button
    private var help: View? = null
    private val main = android.os.Handler(android.os.Looper.getMainLooper())
    private var since = 0L              // when this page came to the front

    private fun dp(n: Int) = (n * resources.displayMetrics.density).toInt()

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        val page = column().apply { setPadding(dp(20), dp(28), dp(20), dp(28)) }
        page.add(words(R.string.name, 30f, R.color.ink, bold = true).apply { if (Build.VERSION.SDK_INT >= 28) isAccessibilityHeading = true })
        page.add(words(R.string.what, 17f, R.color.dim), 10)

        page.add(card {
            val row = LinearLayout(this@MainActivity).apply { gravity = Gravity.CENTER_VERTICAL }
            dot = View(this@MainActivity).apply { background = GradientDrawable().apply { shape = GradientDrawable.OVAL } }
            row.addView(dot, LinearLayout.LayoutParams(dp(12), dp(12)).apply { marginEnd = dp(10) })
            state = words(R.string.off, 20f, R.color.ink, bold = true)
            row.addView(state)
            add(row)
            about = words(R.string.off_about, 15f, R.color.dim)
            add(about, 8)
            settings = button(R.string.open_settings) { open(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }
            back = button(R.string.open_syncpad) { packageManager.getLaunchIntentForPackage(AddonWire.APP)?.let(::open) }
            add(back, 16)
            add(settings, 14)
        }, 24)

        if (Build.VERSION.SDK_INT >= 33) page.add(card {
            add(words(R.string.stuck, 17f, R.color.ink, bold = true))
            add(words(R.string.stuck_about, 15f, R.color.dim), 6)
            listOf(R.string.step1, R.string.step2, R.string.step3, R.string.step4).forEachIndexed { i, s -> add(line("${i + 1}.", s), 10) }
            add(button(R.string.open_info, quiet = true) { open(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))) }, 16)
            help = this
        }, 14)

        page.add(card {
            add(words(R.string.keep, 17f, R.color.ink, bold = true))
            add(words(R.string.keep_about, 15f, R.color.dim), 6)
            add(button(R.string.open_info, quiet = true) { open(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))) }, 16)
        }, 14)

        page.add(card {
            add(words(R.string.does, 17f, R.color.ink, bold = true))
            val seen = if (Build.VERSION.SDK_INT >= 33) R.string.does3_new else R.string.does3_old
            listOf(R.string.does1, R.string.does2, seen, R.string.does3).forEach { add(line("•", it), 8) }
            add(words(R.string.stop, 15f, R.color.dim), 14)
        }, 14)

        val scroll = ScrollView(this).apply { isFillViewport = true; clipToPadding = false; addView(page) }
        scroll.setOnApplyWindowInsetsListener { v, i ->
            if (Build.VERSION.SDK_INT >= 30) i.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout()).let { v.setPadding(it.left, it.top, it.right, it.bottom) }
            else @Suppress("DEPRECATION") v.setPadding(i.systemWindowInsetLeft, i.systemWindowInsetTop, i.systemWindowInsetRight, i.systemWindowInsetBottom)
            i
        }
        setContentView(scroll)
    }

    override fun onResume() { super.onResume(); since = android.os.SystemClock.elapsedRealtime(); ControlService.onShown = { main.post { show() } }; show(); main.postDelayed({ show() }, SOON + 100) }

    override fun onPause() { super.onPause(); ControlService.onShown = null; main.removeCallbacksAndMessages(null) }

    /** Coming back from Settings, Android may need a moment to start the service, so the setting is asked. */
    private fun show() {
        val on = isOn()
        val app = runCatching { packageManager.getPackageInfo(AddonWire.APP, 0) }.isSuccess
        val pair = app && BridgeService.sameKey(this)
        // Android marks a service whose app was ended as "Not working" and leaves it at that.
        val stopped = on && ControlService.live == null && android.os.SystemClock.elapsedRealtime() - since > SOON
        state.setText(if (stopped) R.string.stopped else if (on) R.string.on else R.string.off)
        about.setText(when { !app -> R.string.no_app; !pair -> R.string.other_app; stopped -> R.string.stopped_about; on -> R.string.on_about; else -> R.string.off_about })
        (dot.background as GradientDrawable).setColor(getColor(if (on && !stopped) R.color.good else R.color.dim))
        back.visibility = if (on && !stopped && pair) View.VISIBLE else View.GONE
        look(settings, quiet = on && !stopped || !pair)
        help?.visibility = if (on) View.GONE else View.VISIBLE
    }

    private fun isOn() = ControlService.live != null ||
        Settings.Secure.getString(contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES).orEmpty().split(':').any { it.startsWith("$packageName/") }

    private fun open(i: Intent) {
        runCatching { startActivity(i) }.onFailure { Toast.makeText(this, R.string.settings_missing, Toast.LENGTH_LONG).show() }
    }

    private companion object { const val SOON = 3000L }

    // ---- small pieces
    private fun column() = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
    private fun LinearLayout.add(v: View, top: Int = 0) = addView(v, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(top) })

    private fun card(fill: LinearLayout.() -> Unit) = column().apply {
        background = GradientDrawable().apply { cornerRadius = dp(24).toFloat(); setColor(getColor(R.color.card)) }
        setPadding(dp(20), dp(20), dp(20), dp(20))
        fill()
    }

    private fun words(text: Int, size: Float, color: Int, bold: Boolean = false) = TextView(this).apply {
        setText(text)
        textSize = size
        setTextColor(getColor(color))
        setLineSpacing(0f, 1.15f)
        if (bold) typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
    }

    private fun line(mark: String, text: Int) = LinearLayout(this).apply {
        addView(words(text, 15f, R.color.dim).apply { this.text = mark }, LinearLayout.LayoutParams(dp(22), WRAP_CONTENT))
        addView(words(text, 15f, R.color.ink), LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
    }

    private fun button(text: Int, quiet: Boolean = false, tap: () -> Unit) = Button(this).apply {
        setText(text)
        isAllCaps = false
        textSize = 16f
        minHeight = dp(52)
        stateListAnimator = null
        typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        look(this, quiet)
        setOnClickListener { tap() }
    }

    private fun look(b: Button, quiet: Boolean) {
        val shape = GradientDrawable().apply { cornerRadius = dp(16).toFloat(); setColor(getColor(if (quiet) R.color.quiet else R.color.lime)) }
        b.background = RippleDrawable(ColorStateList.valueOf(0x22808080), shape, null)
        b.setTextColor(getColor(if (quiet) R.color.ink else R.color.on_lime))
    }
}
