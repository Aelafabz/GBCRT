package com.telebirr.forwarder

import com.telebirr.forwarder.data.crypto.SecurityUtils
import com.telebirr.forwarder.data.network.WebhookSender
import com.telebirr.forwarder.service.ConnectionFailureStore
import com.telebirr.forwarder.service.ConnectionLossStatus
import com.telebirr.forwarder.service.HostConnectionTracker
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

    @Test
    fun connectionTrackerPingsForTenMinutesBeforeAdmittingLoss() {
        var now = 1_000_000L
        var stored = 0L
        val store = object : ConnectionFailureStore {
            override fun getFirstFailureAtMs(): Long = stored
            override fun setFirstFailureAtMs(timestampMs: Long) { stored = timestampMs }
        }
        val tracker = HostConnectionTracker(store, nowProvider = { now })

        // First failure starts the 10-minute window
        assertEquals(ConnectionLossStatus.PINGING, tracker.recordFailure())
        // Re-ping at 9m 59s -> still PINGING
        now += 9 * 60 * 1000L + 59_000L
        assertEquals(ConnectionLossStatus.PINGING, tracker.recordFailure())
        // Re-ping at 10m 00s -> admits CONNECTION_LOST
        now += 1_000L
        assertEquals(ConnectionLossStatus.CONNECTION_LOST, tracker.recordFailure())

        // Recovery resets window
        tracker.recordSuccess()
        assertEquals(0L, tracker.elapsedFailureMs())
        assertEquals(ConnectionLossStatus.PINGING, tracker.recordFailure())
    }
}
