package com.telebirr.forwarder

import com.google.gson.Gson
import com.telebirr.forwarder.data.crypto.CryptoManager
import com.telebirr.forwarder.data.crypto.SecurityUtils
import com.telebirr.forwarder.data.network.WebhookSender
import com.telebirr.forwarder.service.PrivateChannelSyncService
import com.telebirr.forwarder.service.UrlSyncResult
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SecurityAndUrlSyncTest {

    @Test
    fun passwordHashingAndVerificationWorks() {
        val salt = SecurityUtils.generateSalt()
        val hash = SecurityUtils.hashPassword("mySecretPin123", salt)
        assertTrue(SecurityUtils.verifyPassword("mySecretPin123", salt, hash))
        assertFalse(SecurityUtils.verifyPassword("wrongPin", salt, hash))
    }

    @Test
    fun deriveBaseUrlExtractsSchemeHostAndPort() {
        assertEquals(
            "https://demo-tunnel.trycloudflare.com",
            WebhookSender.deriveBaseUrl("https://demo-tunnel.trycloudflare.com/api/telebirr/webhook")
        )
        assertEquals(
            "http://192.168.1.10:8000",
            WebhookSender.deriveBaseUrl("http://192.168.1.10:8000/api/telebirr/webhook")
        )
    }

    @Test
    fun parseBroadcastTextDecryptsPrivateChannelUrl() {
        val key = "unit-test-url-sync-key-at-least-24-chars"
        val jsonPayload = """{"event":"server_url_update","public_base_url":"https://new-host.trycloudflare.com","webhook_url":"https://new-host.trycloudflare.com/api/telebirr/webhook","timestamp":"2026-12-19T00:00:00Z"}"""
        val envelope = CryptoManager.encrypt(jsonPayload, key)
        val messageText = "#GIBI_URL_SYNC\n" + Gson().toJson(envelope)

        val svc = PrivateChannelSyncService()
        val result = svc.parseBroadcastText(messageText, key, "Telegram Private Channel")

        assertTrue(result is UrlSyncResult.Updated)
        val updated = result as UrlSyncResult.Updated
        assertEquals("https://new-host.trycloudflare.com/api/telebirr/webhook", updated.newWebhookUrl)
        assertEquals("2026-12-19T00:00:00Z", updated.issuedAt)
    }
}
