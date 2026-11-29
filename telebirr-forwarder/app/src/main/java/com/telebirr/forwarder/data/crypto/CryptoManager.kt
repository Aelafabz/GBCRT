package com.telebirr.forwarder.data.crypto

import android.util.Base64
import com.google.gson.annotations.SerializedName
import java.security.MessageDigest
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

data class EncryptedEnvelope(
    @SerializedName("algorithm")
    val algorithm: String = "AES-256-GCM",

    @SerializedName("iv")
    val iv: String, // Base64 encoded 12-byte nonce

    @SerializedName("ciphertext")
    val ciphertext: String // Base64 encoded ciphertext + GCM auth tag
)

object CryptoManager {

    private const val ALGORITHM = "AES"
    private const val TRANSFORMATION = "AES/GCM/NoPadding"
    private const val GCM_IV_LENGTH = 12 // 96 bits recommended for GCM
    private const val GCM_TAG_LENGTH = 128 // 128-bit authentication tag

    private val secureRandom = SecureRandom()

    /**
     * Generates a new cryptographically secure 256-bit key formatted as Base64.
     */
    fun generateKeyBase64(): String {
        val keyBytes = ByteArray(32)
        secureRandom.nextBytes(keyBytes)
        return Base64.encodeToString(keyBytes, Base64.NO_WRAP)
    }

    /**
     * Derives a consistent 256-bit AES key from the user-provided string.
     * If the string is already a 32-byte Base64 string, it is decoded;
     * otherwise, SHA-256 is used to derive a clean 256-bit key.
     */
    private fun deriveKey(keyInput: String): SecretKeySpec {
        val trimmed = keyInput.trim()
        val keyBytes = try {
            val decoded = Base64.decode(trimmed, Base64.DEFAULT)
            if (decoded.size == 32) decoded else sha256(trimmed.toByteArray(Charsets.UTF_8))
        } catch (e: Exception) {
            sha256(trimmed.toByteArray(Charsets.UTF_8))
        }
        return SecretKeySpec(keyBytes, ALGORITHM)
    }

    private fun sha256(data: ByteArray): ByteArray {
        val md = MessageDigest.getInstance("SHA-256")
        return md.digest(data)
    }

    /**
     * Encrypts plaintext JSON string using AES-256-GCM with a fresh random 12-byte IV.
     */
    fun encrypt(plainText: String, keyInput: String): EncryptedEnvelope {
        val secretKey = deriveKey(keyInput)

        val iv = ByteArray(GCM_IV_LENGTH)
        secureRandom.nextBytes(iv)

        val cipher = Cipher.getInstance(TRANSFORMATION)
        val spec = GCMParameterSpec(GCM_TAG_LENGTH, iv)
        cipher.init(Cipher.ENCRYPT_MODE, secretKey, spec)

        val cipherBytes = cipher.doFinal(plainText.toByteArray(Charsets.UTF_8))

        return EncryptedEnvelope(
            algorithm = "AES-256-GCM",
            iv = Base64.encodeToString(iv, Base64.NO_WRAP),
            ciphertext = Base64.encodeToString(cipherBytes, Base64.NO_WRAP)
        )
    }

    /**
     * Decrypts ciphertext using AES-256-GCM.
     */
    fun decrypt(envelope: EncryptedEnvelope, keyInput: String): String {
        val secretKey = deriveKey(keyInput)
        val iv = Base64.decode(envelope.iv, Base64.DEFAULT)
        val cipherBytes = Base64.decode(envelope.ciphertext, Base64.DEFAULT)

        val cipher = Cipher.getInstance(TRANSFORMATION)
        val spec = GCMParameterSpec(GCM_TAG_LENGTH, iv)
        cipher.init(Cipher.DECRYPT_MODE, secretKey, spec)

        val plainBytes = cipher.doFinal(cipherBytes)
        return String(plainBytes, Charsets.UTF_8)
    }
}
