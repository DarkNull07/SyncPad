package dev.syncpad.control

import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.Signature
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Binder
import android.os.IBinder
import android.os.Looper
import android.os.Parcel
import android.view.View
import android.widget.TextView
import dev.syncpad.app.control.wire.AddonWire as Wire
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowBinder
import java.io.File

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w411dp-h891dp-xhdpi")
class AppTest {
    private val ctx get() = RuntimeEnvironment.getApplication()

    private fun shot(name: String): String {
        val a = Robolectric.buildActivity(MainActivity::class.java).setup().get()
        val v = a.window.decorView
        v.measure(View.MeasureSpec.makeMeasureSpec(822, View.MeasureSpec.EXACTLY), View.MeasureSpec.makeMeasureSpec(1782, View.MeasureSpec.EXACTLY))
        v.layout(0, 0, 822, 1782)
        val b = Bitmap.createBitmap(822, 1782, Bitmap.Config.ARGB_8888)
        v.draw(Canvas(b))
        val f = File(System.getProperty("syncpad.shots")!!, "$name.png"); f.parentFile!!.mkdirs()
        f.outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) }
        val views = ArrayList<View>(); a.window.decorView.let { fun walk(x: View) { views.add(x); (x as? android.view.ViewGroup)?.let { g -> for (i in 0 until g.childCount) walk(g.getChildAt(i)) } }; walk(it) }
        return views.filterIsInstance<TextView>().filter { it.isShown }.joinToString("\n") { it.text }
    }

    private fun installApp() = shadowOf(ctx.packageManager).installPackage(PackageInfo().apply { packageName = Wire.APP; applicationInfo = android.content.pm.ApplicationInfo().apply { packageName = Wire.APP; uid = 12345 } })

    @Test fun pageInDark() { RuntimeEnvironment.setQualifiers("+night"); installApp(); assertTrue(shot("control-dark").contains("Open Accessibility settings")) }
    @Test fun pageInLight() { assertTrue(shot("control-light").contains("SyncPad is not on this phone")) }

    @Test fun onlySyncPadGetsIn() {
        val service = Robolectric.buildService(BridgeService::class.java).create().get()
        val door = service.onBind(Intent())
        var state = -1
        val answers = object : Binder() {
            override fun onTransact(code: Int, data: Parcel, reply: Parcel?, flags: Int): Boolean {
                data.enforceInterface(Wire.NAME); data.readInt(); state = data.readInt(); return true
            }
        }
        fun hello() { val p = Parcel.obtain(); p.writeInterfaceToken(Wire.NAME); p.writeInt(1); p.writeStrongBinder(answers); door.transact(Wire.HELLO, p, null, IBinder.FLAG_ONEWAY); shadowOf(Looper.getMainLooper()).idle() }

        ShadowBinder.setCallingUid(777)
        runCatching { hello() }; assertEquals("a stranger", -1, state)

        installApp()
        val pm = shadowOf(ctx.packageManager)
        pm.setPackagesForUid(12345, Wire.APP)
        ShadowBinder.setCallingUid(12345)
        pm.getInternalMutablePackageInfo(ctx.packageName).signatures = arrayOf(Signature("aa"))
        pm.getInternalMutablePackageInfo(Wire.APP).signatures = arrayOf(Signature("bb"))
        runCatching { hello() }; assertEquals("another key", -1, state)
        pm.getInternalMutablePackageInfo(Wire.APP).signatures = arrayOf(Signature("aa"))
        hello(); assertEquals(0, state)
        service.onUnbind(null)
        ShadowBinder.reset()
    }
}
