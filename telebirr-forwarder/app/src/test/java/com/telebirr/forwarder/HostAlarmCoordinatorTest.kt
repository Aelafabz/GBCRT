package com.telebirr.forwarder

import com.telebirr.forwarder.service.AlarmCooldownStore
import com.telebirr.forwarder.service.AlarmTriggerOutcome
import com.telebirr.forwarder.service.HostAlarmCoordinator
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HostAlarmCoordinatorTest {

    private class InMemoryCooldownStore : AlarmCooldownStore {
        var storedUntilMs: Long = 0L
        override fun getSilenceUntilMs(): Long = storedUntilMs
        override fun setSilenceUntilMs(untilMs: Long) {
            storedUntilMs = untilMs
        }
    }

    @Test
    fun multipleTriggersWhileActiveOnlyFireOnce() {
        var now = 1_000L
        val store = InMemoryCooldownStore()
        val coordinator = HostAlarmCoordinator(store, nowProvider = { now })

        assertEquals(AlarmTriggerOutcome.TRIGGERED, coordinator.trigger())
        assertTrue(coordinator.isCurrentlyActive())

        now += 10_000L
        assertEquals(AlarmTriggerOutcome.ALREADY_ACTIVE, coordinator.trigger())

        now += 45_000L
        assertEquals(AlarmTriggerOutcome.ALREADY_ACTIVE, coordinator.trigger())
        assertTrue(coordinator.isCurrentlyActive())
    }

    @Test
    fun manualSilenceSuppressesAlarmForFiveMinutesThenAllowsRecheckNotification() {
        var now = 10_000L
        val store = InMemoryCooldownStore()
        val coordinator = HostAlarmCoordinator(store, nowProvider = { now })

        assertEquals(AlarmTriggerOutcome.TRIGGERED, coordinator.trigger())

        val silenceUntil = coordinator.silenceManually()
        assertEquals(10_000L + 5 * 60 * 1000L, silenceUntil)
        assertFalse(coordinator.isCurrentlyActive())
        assertTrue(coordinator.isInSilenceCooldown())
        assertEquals(silenceUntil, coordinator.getActiveSilenceUntilMs())

        // 1 minute later -> still silent
        now += 60_000L
        assertTrue(coordinator.isInSilenceCooldown())
        assertEquals(AlarmTriggerOutcome.SUPPRESSED_BY_COOLDOWN, coordinator.trigger())
        assertFalse(coordinator.isCurrentlyActive())

        // 4 minutes 59 seconds later -> still silent
        now = silenceUntil - 1L
        assertTrue(coordinator.isInSilenceCooldown())
        assertEquals(AlarmTriggerOutcome.SUPPRESSED_BY_COOLDOWN, coordinator.trigger())
        assertFalse(coordinator.isCurrentlyActive())

        // At 5 minutes -> cooldown expires and 1 new alarm instance triggers
        now = silenceUntil
        assertFalse(coordinator.isInSilenceCooldown())
        assertNull(coordinator.getActiveSilenceUntilMs())
        assertEquals(AlarmTriggerOutcome.TRIGGERED, coordinator.trigger())
        assertTrue(coordinator.isCurrentlyActive())

        // Subsequent trigger while active does not layer
        now += 1_000L
        assertEquals(AlarmTriggerOutcome.ALREADY_ACTIVE, coordinator.trigger())
    }

    @Test
    fun recoveryClearsCooldownAndAllowsImmediateAlertOnFutureOutage() {
        var now = 50_000L
        val store = InMemoryCooldownStore()
        val coordinator = HostAlarmCoordinator(store, nowProvider = { now })

        assertEquals(AlarmTriggerOutcome.TRIGGERED, coordinator.trigger())
        coordinator.silenceManually()
        assertTrue(coordinator.isInSilenceCooldown())

        // Connection recovers before 5 minutes
        now += 30_000L
        coordinator.clearOnRecovery()
        assertFalse(coordinator.isCurrentlyActive())
        assertFalse(coordinator.isInSilenceCooldown())
        assertEquals(0L, store.storedUntilMs)

        // New outage happens 10 seconds later -> triggers immediately
        now += 10_000L
        assertEquals(AlarmTriggerOutcome.TRIGGERED, coordinator.trigger())
        assertTrue(coordinator.isCurrentlyActive())
    }

    @Test
    fun cooldownPersistsAcrossCoordinatorInstances() {
        var now = 100_000L
        val store = InMemoryCooldownStore()
        val firstInstance = HostAlarmCoordinator(store, nowProvider = { now })

        assertEquals(AlarmTriggerOutcome.TRIGGERED, firstInstance.trigger())
        firstInstance.silenceManually()

        // Simulate app process restart using same backing store
        now += 120_000L
        val restartedInstance = HostAlarmCoordinator(store, nowProvider = { now })
        assertTrue(restartedInstance.isInSilenceCooldown())
        assertEquals(AlarmTriggerOutcome.SUPPRESSED_BY_COOLDOWN, restartedInstance.trigger())

        // Advance past 5-minute mark
        now += 180_000L
        assertFalse(restartedInstance.isInSilenceCooldown())
        assertEquals(AlarmTriggerOutcome.TRIGGERED, restartedInstance.trigger())
    }
}
