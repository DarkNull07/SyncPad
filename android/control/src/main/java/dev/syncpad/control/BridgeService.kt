package dev.syncpad.control

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Binder
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.Parcel
import dev.syncpad.app.control.wire.AddonWire as Wire

/**
 * Where SyncPad connects. Android lets in only apps signed with the same key (the permission in the
 * manifest), and every call is checked again here. When SyncPad goes away, the finger is lifted.
 */
class BridgeService : Service() {
    private val main = Handler(Looper.getMainLooper())
    private var client: IBinder? = null
    @Volatile private var trusted = -1
    private val died = IBinder.DeathRecipient { main.post { leave() } }

    private val door = object : Binder() {
        override fun onTransact(code: Int, data: Parcel, reply: Parcel?, flags: Int): Boolean {
            if (code !in Wire.HELLO..Wire.RELEASE) return super.onTransact(code, data, reply, flags)
            val uid = getCallingUid()
            if (uid != trusted) {
                if (!isSyncPad(this@BridgeService, uid)) throw SecurityException("Only SyncPad can use this")
                trusted = uid
            }
            data.enforceInterface(Wire.NAME)
            when (code) {
                Wire.HELLO -> { data.readInt(); val b = data.readStrongBinder(); main.post { meet(b) } }
                Wire.TOUCH -> { val a = data.readInt(); val x = data.readFloat(); val y = data.readFloat(); val ms = data.readLong(); act { it.touch(a, x, y, ms) } }
                Wire.SCROLL -> { val x = data.readFloat(); val y = data.readFloat(); val dx = data.readInt(); val dy = data.readInt(); act { it.scroll(x, y, dx, dy) } }
                Wire.NAV -> { val a = data.readString() ?: return true; act { it.nav(a) } }
                Wire.TEXT -> { val s = data.readString()?.take(Wire.TEXT_MAX) ?: return true; act { it.text(s) } }
                Wire.KEY -> { val k = data.readString() ?: return true; val m = data.readInt(); act { it.key(k, m) } }
                Wire.RELEASE -> act { it.release() }
            }
            return true
        }
    }

    private fun act(f: (ControlService) -> Unit) { main.post { ControlService.live?.let(f) } }

    override fun onCreate() { super.onCreate(); ControlService.onLive = { tell() } }
    override fun onBind(intent: Intent?): IBinder = door
    override fun onUnbind(intent: Intent?): Boolean { leave(); return false }
    override fun onDestroy() { ControlService.onLive = null; leave(); super.onDestroy() }

    private fun meet(b: IBinder?) {
        client?.let { runCatching { it.unlinkToDeath(died, 0) } }
        client = b
        if (b != null && runCatching { b.linkToDeath(died, 0) }.isFailure) leave() else tell()
    }

    private fun leave() {
        client?.let { runCatching { it.unlinkToDeath(died, 0) } }
        client = null
        trusted = -1
        ControlService.live?.release()
    }

    private fun tell() {
        val c = client ?: return
        val p = Parcel.obtain()
        try {
            p.writeInterfaceToken(Wire.NAME)
            p.writeInt(Wire.VERSION)
            p.writeInt(if (ControlService.live != null) 1 else 0)
            c.transact(Wire.STATE, p, null, IBinder.FLAG_ONEWAY)
        } catch (_: Exception) {
        } finally { p.recycle() }
    }

    companion object {
        /** Whether that user id is SyncPad, signed with the key this app is signed with. */
        fun isSyncPad(ctx: Context, uid: Int): Boolean = runCatching {
            val pm = ctx.packageManager
            pm.getPackagesForUid(uid)?.contains(Wire.APP) == true && sameKey(ctx)
        }.getOrDefault(false)

        fun sameKey(ctx: Context) = ctx.packageManager.checkSignatures(ctx.packageName, Wire.APP) == PackageManager.SIGNATURE_MATCH
    }
}
