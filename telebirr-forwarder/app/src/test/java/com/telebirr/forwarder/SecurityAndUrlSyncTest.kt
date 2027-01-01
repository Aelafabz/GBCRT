package com.telebirr.forwarder

import com.telebirr.forwarder.data.crypto.SecurityUtils
import com.telebirr.forwarder.data.network.WebhookSender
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
            "https://api.gibichereta.com.et",
            WebhookSender.deriveBaseUrl("https://api.gibichereta.com.et/api/telebirr/webhook")
        )
        assertEquals(
            "http://192.168.1.10:8000",
            WebhookSender.deriveBaseUrl("http://192.168.1.10:8000/api/telebirr/webhook")
        )
    }
}
