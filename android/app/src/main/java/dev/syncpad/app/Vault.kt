package dev.syncpad.app

import android.content.Context
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * The laptop's PIN or password, kept only on this phone.
 *
 * It is encrypted with a key that lives in Android's hardware keystore and works only
 * for half a minute after the person's fingerprint or screen lock: so it is saved and
 * read right after [MainActivity.confirm], and is useless to anything else on the phone,
 * or to anyone holding the phone unlocked-but-not-theirs. The laptop never keeps it.
 */
class Vault(ctx: Context) {
    private val prefs = ctx.getSharedPreferences("vault", Context.MODE_PRIVATE)

    fun has(host: String) = prefs.contains(host)

    fun forget(host: String) = prefs.edit().remove(host).apply()

    /** Call within 30 s of the person confirming it is them. */
    fun save(host: String, secret: String) {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, key())
        val out = c.iv + c.doFinal(secret.toByteArray())
        prefs.edit().putString(host, Base64.encodeToString(out, Base64.NO_WRAP)).apply()
    }

    /** Call within 30 s of the person confirming it is them. Null when it can no longer be read. */
    fun read(host: String): String? = runCatching {
        val b = Base64.decode(prefs.getString(host, null) ?: return null, Base64.NO_WRAP)
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, b, 0, 12))
        String(c.doFinal(b, 12, b.size - 12))
    }.getOrNull()

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        val spec = KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .setUserAuthenticationRequired(true)
            .apply {
                if (Build.VERSION.SDK_INT >= 30) setUserAuthenticationParameters(30, KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL)
                else @Suppress("DEPRECATION") setUserAuthenticationValidityDurationSeconds(30)
            }
            .build()
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply { init(spec) }.generateKey()
    }

    companion object { private const val ALIAS = "syncpad-unlock" }
}
