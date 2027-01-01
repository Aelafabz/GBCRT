package com.telebirr.forwarder.service

import com.google.gson.Gson
import com.google.gson.JsonParser
import com.telebirr.forwarder.data.crypto.CryptoManager
import com.telebirr.forwarder.data.crypto.EncryptedEnvelope
import java.net.URI

/** Decrypts and validates a URL broadcast. Plaintext is never accepted. */
object UrlBroadcast {
    private val ALLOWED_EXACT_HOSTS = setOf("gibichereta.com.et")
    private val ALLOWED_SUFFIXES = listOf(".gibichereta.com.et", ".trycloudflare.com")

    data class Link(val webhookUrl: String, val issuedAt: String)

    fun decrypt(text: String, key: String): String {
        require(key.trim().length >= 24) { "Set a key of at least 24 characters." }
        val json = text.trim().removePrefix("#GIBI_URL_SYNC").trim()
        val envelope = Gson().fromJson(json, EncryptedEnvelope::class.java)
        return CryptoManager.decrypt(envelope, key)
    }

    fun decode(text: String, key: String): Link = validate(decrypt(text, key))

    fun validate(plain: String): Link {
        val obj = JsonParser.parseString(plain).asJsonObject
        val url = obj.get("webhook_url").asString.trim()
        val issuedAt = obj.get("timestamp").asString
        val uri = URI(url)
        val host = uri.host?.lowercase() ?: ""
        val allowedHost = host in ALLOWED_EXACT_HOSTS || ALLOWED_SUFFIXES.any { host.endsWith(it) }
        require(uri.scheme == "https" && uri.userInfo == null && allowedHost) {
            "URL is not on an allowed HTTPS domain."
        }
        return Link(url, issuedAt)
    }
}
