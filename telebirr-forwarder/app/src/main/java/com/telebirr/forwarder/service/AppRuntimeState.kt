package com.telebirr.forwarder.service

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

data class HostHealthState(
    val isHostReachable: Boolean = true,
    val isAlarmActive: Boolean = false,
    val alarmReason: String? = null,
    val lastSyncMessage: String? = null,
    val lastCheckedAt: Long? = null,
    val silencedUntilMillis: Long? = null
)

object AppRuntimeState {
    private val _hostHealth = MutableStateFlow(HostHealthState())
    val hostHealth: StateFlow<HostHealthState> = _hostHealth.asStateFlow()

    fun markServerReachable(syncMsg: String? = null) {
        _hostHealth.value = HostHealthState(
            isHostReachable = true,
            isAlarmActive = false,
            alarmReason = null,
            lastSyncMessage = syncMsg ?: _hostHealth.value.lastSyncMessage,
            lastCheckedAt = System.currentTimeMillis(),
            silencedUntilMillis = null
        )
    }

    fun markServerUnreachable(
        reason: String,
        alarmTriggered: Boolean,
        silencedUntilMillis: Long? = _hostHealth.value.silencedUntilMillis
    ) {
        _hostHealth.value = _hostHealth.value.copy(
            isHostReachable = false,
            isAlarmActive = alarmTriggered || _hostHealth.value.isAlarmActive,
            alarmReason = reason,
            lastCheckedAt = System.currentTimeMillis(),
            silencedUntilMillis = if (alarmTriggered) null else silencedUntilMillis
        )
    }

    fun silenceAlarm(silencedUntilMillis: Long? = null) {
        _hostHealth.value = _hostHealth.value.copy(
            isAlarmActive = false,
            silencedUntilMillis = silencedUntilMillis
        )
    }

    fun setLastSyncMessage(msg: String) {
        _hostHealth.value = _hostHealth.value.copy(
            lastSyncMessage = msg,
            lastCheckedAt = System.currentTimeMillis()
        )
    }
}
