package com.telebirr.forwarder.service

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

data class HostHealthState(
    val isHostReachable: Boolean = true,
    val isAlarmActive: Boolean = false,
    val alarmReason: String? = null,
    val lastSyncMessage: String? = null,
    val lastCheckedAt: Long? = null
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
            lastCheckedAt = System.currentTimeMillis()
        )
    }

    fun markServerUnreachable(reason: String, alarmTriggered: Boolean) {
        _hostHealth.value = _hostHealth.value.copy(
            isHostReachable = false,
            isAlarmActive = alarmTriggered || _hostHealth.value.isAlarmActive,
            alarmReason = reason,
            lastCheckedAt = System.currentTimeMillis()
        )
    }

    fun silenceAlarm() {
        _hostHealth.value = _hostHealth.value.copy(
            isAlarmActive = false
        )
    }

    fun setLastSyncMessage(msg: String) {
        _hostHealth.value = _hostHealth.value.copy(
            lastSyncMessage = msg,
            lastCheckedAt = System.currentTimeMillis()
        )
    }
}
