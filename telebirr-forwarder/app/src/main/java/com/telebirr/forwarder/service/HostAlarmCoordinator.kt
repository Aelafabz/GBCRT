package com.telebirr.forwarder.service

interface AlarmCooldownStore {
    fun getSilenceUntilMs(): Long
    fun setSilenceUntilMs(untilMs: Long)
}

enum class AlarmTriggerOutcome {
    TRIGGERED,
    ALREADY_ACTIVE,
    SUPPRESSED_BY_COOLDOWN
}

/**
 * Coordinates single-instance alarm triggering and the 5-minute manual silence cooldown.
 */
class HostAlarmCoordinator(
    private val cooldownStore: AlarmCooldownStore,
    private val nowProvider: () -> Long = { System.currentTimeMillis() },
    private val silenceDurationMs: Long = MANUAL_SILENCE_DURATION_MS
) {

    companion object {
        const val MANUAL_SILENCE_DURATION_MS = 5 * 60 * 1000L
    }

    private var isAlarmActive: Boolean = false

    @Synchronized
    fun trigger(): AlarmTriggerOutcome {
        if (isInSilenceCooldown()) {
            return AlarmTriggerOutcome.SUPPRESSED_BY_COOLDOWN
        }
        if (isAlarmActive) {
            return AlarmTriggerOutcome.ALREADY_ACTIVE
        }
        isAlarmActive = true
        return AlarmTriggerOutcome.TRIGGERED
    }

    @Synchronized
    fun silenceManually(): Long {
        isAlarmActive = false
        val until = nowProvider() + silenceDurationMs
        cooldownStore.setSilenceUntilMs(until)
        return until
    }

    @Synchronized
    fun clearOnRecovery() {
        isAlarmActive = false
        cooldownStore.setSilenceUntilMs(0L)
    }

    @Synchronized
    fun isInSilenceCooldown(): Boolean {
        return getActiveSilenceUntilMs() != null
    }

    @Synchronized
    fun getActiveSilenceUntilMs(): Long? {
        val until = cooldownStore.getSilenceUntilMs()
        if (until <= 0L) return null
        if (nowProvider() >= until) {
            cooldownStore.setSilenceUntilMs(0L)
            return null
        }
        return until
    }

    @Synchronized
    fun isCurrentlyActive(): Boolean = isAlarmActive
}
