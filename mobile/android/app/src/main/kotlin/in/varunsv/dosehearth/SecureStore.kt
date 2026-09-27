package `in`.varunsv.dosehearth

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

internal class SecureSqliteStore(context: Context) :
    SQLiteOpenHelper(context.applicationContext, DATABASE_NAME, null, DATABASE_VERSION) {

    companion object {
        private const val DATABASE_NAME = "dosehearth-secure.db"
        private const val DATABASE_VERSION = 2
        private const val TABLE = "secure_records"
        private const val KEY_ALIAS = "dosehearth-local-aes-v1"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private val keyLock = Any()
    }

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """
            CREATE TABLE $TABLE (
                record_key TEXT PRIMARY KEY NOT NULL,
                nonce BLOB NOT NULL,
                ciphertext BLOB NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """.trimIndent(),
        )
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        if (oldVersion == 1 && newVersion == 2) {
            // Pre-release v1 ciphertext was authenticated but not bound to its
            // record key. No non-disposable installation data exists yet, so
            // invalidate that cache/outbox rather than accepting swappable
            // ciphertext under the dependable-release storage contract.
            db.execSQL("DROP TABLE IF EXISTS $TABLE")
            onCreate(db)
            return
        }
        throw IllegalStateException(
            "Secure storage migration missing for version $oldVersion -> $newVersion",
        )
    }

    fun put(key: String, value: String) {
        val encrypted = encrypt(key, value)
        val values = ContentValues().apply {
            put("record_key", key)
            put("nonce", encrypted.first)
            put("ciphertext", encrypted.second)
            put("updated_at", System.currentTimeMillis())
        }
        val inserted = writableDatabase.insertWithOnConflict(
            TABLE,
            null,
            values,
            SQLiteDatabase.CONFLICT_REPLACE,
        )
        check(inserted != -1L) { "Secure record could not be persisted." }
    }

    fun putIfAbsent(key: String, value: String): Boolean {
        val encrypted = encrypt(key, value)
        val values = ContentValues().apply {
            put("record_key", key)
            put("nonce", encrypted.first)
            put("ciphertext", encrypted.second)
            put("updated_at", System.currentTimeMillis())
        }
        return writableDatabase.insertWithOnConflict(
            TABLE,
            null,
            values,
            SQLiteDatabase.CONFLICT_IGNORE,
        ) != -1L
    }

    fun get(key: String): String? {
        readableDatabase.query(
            TABLE,
            arrayOf("nonce", "ciphertext"),
            "record_key = ?",
            arrayOf(key),
            null,
            null,
            null,
            "1",
        ).use { cursor ->
            if (!cursor.moveToFirst()) return null
            return decrypt(key, cursor.getBlob(0), cursor.getBlob(1))
        }
    }

    fun delete(key: String) {
        writableDatabase.delete(TABLE, "record_key = ?", arrayOf(key))
    }

    fun deletePrefix(prefix: String) {
        if (prefix.isEmpty()) {
            writableDatabase.delete(TABLE, null, null)
            return
        }
        writableDatabase.delete(
            TABLE,
            "substr(record_key, 1, ?) = ?",
            arrayOf(prefix.length.toString(), prefix),
        )
    }

    fun keys(prefix: String = ""): List<String> {
        val selection = if (prefix.isEmpty()) null else "substr(record_key, 1, ?) = ?"
        val selectionArgs = if (prefix.isEmpty()) {
            null
        } else {
            arrayOf(prefix.length.toString(), prefix)
        }
        readableDatabase.query(
            TABLE,
            arrayOf("record_key"),
            selection,
            selectionArgs,
            null,
            null,
            "record_key ASC",
        ).use { cursor ->
            val keys = mutableListOf<String>()
            while (cursor.moveToNext()) keys += cursor.getString(0)
            return keys
        }
    }

    private fun encrypt(key: String, value: String): Pair<ByteArray, ByteArray> {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, secretKey())
        cipher.updateAAD(key.toByteArray(StandardCharsets.UTF_8))
        return cipher.iv to cipher.doFinal(value.toByteArray(StandardCharsets.UTF_8))
    }

    private fun decrypt(key: String, nonce: ByteArray, ciphertext: ByteArray): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, secretKey(), GCMParameterSpec(128, nonce))
        cipher.updateAAD(key.toByteArray(StandardCharsets.UTF_8))
        val cleartext = cipher.doFinal(ciphertext)
        return String(cleartext, StandardCharsets.UTF_8)
    }

    private fun secretKey(): SecretKey = synchronized(keyLock) {
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val existing = keyStore.getKey(KEY_ALIAS, null) as? SecretKey
        if (existing != null) return@synchronized existing

        val generator = KeyGenerator.getInstance(
            KeyProperties.KEY_ALGORITHM_AES,
            "AndroidKeyStore",
        )
        generator.init(
            KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .setRandomizedEncryptionRequired(true)
                .build(),
        )
        generator.generateKey()
    }
}

internal class SecureStoreBridge(context: Context) {
    private val store = SecureSqliteStore(context)

    fun register(messenger: BinaryMessenger) {
        MethodChannel(messenger, CHANNEL).setMethodCallHandler { call, result ->
            try {
                when (call.method) {
                    "put" -> {
                        store.put(requiredString(call.argument("key")), requiredString(call.argument("value")))
                        result.success(null)
                    }
                    "putIfAbsent" -> result.success(
                        store.putIfAbsent(
                            requiredString(call.argument("key")),
                            requiredString(call.argument("value")),
                        ),
                    )
                    "get" -> result.success(store.get(requiredString(call.argument("key"))))
                    "delete" -> {
                        store.delete(requiredString(call.argument("key")))
                        result.success(null)
                    }
                    "keys" -> result.success(store.keys(call.argument<String>("prefix") ?: ""))
                    else -> result.notImplemented()
                }
            } catch (_: Exception) {
                result.error(
                    "secure_store_error",
                    "Secure local storage operation failed.",
                    null,
                )
            }
        }
    }

    private fun requiredString(value: String?): String {
        require(!value.isNullOrBlank()) { "A non-empty string is required." }
        return value
    }

    companion object {
        private const val CHANNEL = "in.varunsv.dosehearth/secure_store"
    }
}
