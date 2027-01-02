package com.telebirr.forwarder.service

import android.content.Context
import android.content.SharedPreferences
import android.media.AudioAttributes
import android.media.Ringtone
import android.media.RingtoneManager
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.util.Log
import com.telebirr.forwarder.receiver.NotificationHelper
import com.telebirr.forwarder.worker.WorkScheduler

object HostAlarmManager {

    private const val TAG = "HostAlarmManager"
    private const val PREFS_NAME = "telebirr_host_alarm_prefs"
    private const val KEY_SILENCE_UNTIL_MS = "silence_until_ms"
    private const val KEY_FIRST_FAILURE_AT_MS = "first_failure_at_ms"
    const val MANUAL_SILENCE_DURATION_MS = HostAlarmCoordinator.MANUAL_SILENCE_DURATION_MS

    private var activeRingtone: Ringtone? = null
    private var coordinator: HostAlarmCoordinator? = null
    private var connectionTracker: HostConnectionTracker? = null

    @Synchronized
    private fun getCoordinator(context: Context): HostAlarmCoordinator {
        val existing = coordinator
        if (existing != null) return existing

        val prefs: SharedPreferences = context.applicationContext
            .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val store = object : AlarmCooldownStore {
            override fun getSilenceUntilMs(): Long = prefs.getLong(KEY_SILENCE_UNTIL_MS, 0L)
            override fun setSilenceUntilMs(untilMs: Long) {
                prefs.edit().putLong(KEY_SILENCE_UNTIL_MS, untilMs).apply()
            }
        }
        return HostAlarmCoordinator(store).also { coordinator = it }
    }

    @Synchronized
    private fun getConnectionTracker(context: Context): HostConnectionTracker {
        val existing = connectionTracker
        if (existing != null) return existing

        val prefs: SharedPreferences = context.applicationContext
            .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val store = object : ConnectionFailureStore {
            override fun getFirstFailureAtMs(): Long = prefs.getLong(KEY_FIRST_FAILURE_AT_MS, 0L)
            override fun setFirstFailureAtMs(timestampMs: Long) {
                prefs.edit().putLong(KEY_FIRST_FAILURE_AT_MS, timestampMs).apply()
            }
        }
        return HostConnectionTracker(store).also { connectionTracker = it }
    }

    @Synchronized
    fun recordHostReachable(context: Context) {
        getConnectionTracker(context).recordSuccess()
        clearAlarmOnRecovery(context)
        AppRuntimeState.markServerReachable()
    }

    @Synchronized
    fun handleUnreachableHost(context: Context, reason: String, alarmEnabled: Boolean) {
        val tracker = getConnectionTracker(context)
        when (tracker.recordFailure()) {
            ConnectionLossStatus.PINGING -> {
                val elapsedSec = tracker.elapsedFailureMs() / 1000L
                Log.i(TAG, "Host unreachable; re-pinging before admitting loss (${elapsedSec}s / 600s): $reason")
            }

            ConnectionLossStatus.CONNECTION_LOST -> {
                if (alarmEnabled) {
                    triggerAlarm(context, reason)
                } else {
                    AppRuntimeState.markServerUnreachable(reason, alarmTriggered = false)
                }
            }
        }
    }

    @Synchronized
    fun triggerAlarm(context: Context, reason: String) {
        val coord = getCoordinator(context)
        when (coord.trigger()) {
            AlarmTriggerOutcome.SUPPRESSED_BY_COOLDOWN -> {
                val until = coord.getActiveSilenceUntilMs()
                Log.d(TAG, "Alarm suppressed during 5-minute manual silence cooldown (until=$until)")
                AppRuntimeState.markServerUnreachable(
                    reason = reason,
                    alarmTriggered = false,
                    silencedUntilMillis = until
                )
                return
            }

            AlarmTriggerOutcome.ALREADY_ACTIVE -> {
                Log.d(TAG, "Alarm already active; keeping single alarm instance.")
                AppRuntimeState.markServerUnreachable(
                    reason = reason,
                    alarmTriggered = true,
                    silencedUntilMillis = null
                )
                return
            }

            AlarmTriggerOutcome.TRIGGERED -> {
                Log.w(TAG, "Triggering HTTP Host Unreachable Alarm: $reason")
                AppRuntimeState.markServerUnreachable(
                    reason = reason,
                    alarmTriggered = true,
                    silencedUntilMillis = null
                )
                NotificationHelper.showHostUnreachableAlarmNotification(context, reason)
                startSingleRingtone(context)
                triggerSingleVibration(context)
            }
        }
    }

    @Synchronized
    fun silenceAlarmManually(context: Context) {
        Log.i(TAG, "Alarm silenced manually for 5 minutes.")
        stopAudioAndVibration(context)
        NotificationHelper.cancelHostAlarmNotification(context)

        val until = getCoordinator(context).silenceManually()
        AppRuntimeState.silenceAlarm(silencedUntilMillis = until)

        ForwarderForegroundService.scheduleAlarmRecheck(context, MANUAL_SILENCE_DURATION_MS)
        WorkScheduler.scheduleAlarmRecheck(context, MANUAL_SILENCE_DURATION_MS)
    }

    @Synchronized
    fun clearAlarmOnRecovery(context: Context) {
        stopAudioAndVibration(context)
        NotificationHelper.cancelHostAlarmNotification(context)

        getConnectionTracker(context).recordSuccess()
        getCoordinator(context).clearOnRecovery()
        ForwarderForegroundService.cancelAlarmRecheck(context)
        WorkScheduler.cancelAlarmRecheck(context)
        AppRuntimeState.silenceAlarm(silencedUntilMillis = null)
    }

    @Synchronized
    fun isInSilenceCooldown(context: Context): Boolean {
        return getCoordinator(context).isInSilenceCooldown()
    }

    @Synchronized
    fun getSilenceUntilMs(context: Context): Long? {
        return getCoordinator(context).getActiveSilenceUntilMs()
    }

    private fun startSingleRingtone(context: Context) {
        stopRingtone()
        try {
            val uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
                ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
                ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION)
            if (uri != null) {
                val ringtone = RingtoneManager.getRingtone(context.applicationContext, uri)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                    ringtone?.isLooping = false
                }
                ringtone?.audioAttributes = AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build()
                ringtone?.play()
                activeRingtone = ringtone
            }
        } catch (e: Exception) {
            Log.w(TAG, "Alarm audio playback unavailable: ${e.message}")
        }
    }

    private fun triggerSingleVibration(context: Context) {
        cancelVibration(context)
        try {
            val pattern = longArrayOf(0, 500, 250, 500)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val vm = context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager
                vm?.defaultVibrator?.vibrate(VibrationEffect.createWaveform(pattern, -1))
            } else {
                @Suppress("DEPRECATION")
                val v = context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
                v?.vibrate(VibrationEffect.createWaveform(pattern, -1))
            }
        } catch (e: Exception) {
            Log.w(TAG, "Vibration unavailable: ${e.message}")
        }
    }

    private fun stopAudioAndVibration(context: Context) {
        stopRingtone()
        cancelVibration(context)
    }

    private fun stopRingtone() {
        try {
            activeRingtone?.stop()
        } catch (_: Exception) {
        }
        activeRingtone = null
    }

    private fun cancelVibration(context: Context) {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val vm = context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager
                vm?.defaultVibrator?.cancel()
            } else {
                @Suppress("DEPRECATION")
                val v = context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
                v?.cancel()
            }
        } catch (_: Exception) {
        }
    }
}
