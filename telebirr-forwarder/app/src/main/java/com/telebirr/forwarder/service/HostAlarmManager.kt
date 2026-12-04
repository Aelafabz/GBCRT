package com.telebirr.forwarder.service

import android.content.Context
import android.media.AudioAttributes
import android.media.Ringtone
import android.media.RingtoneManager
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.util.Log
import com.telebirr.forwarder.receiver.NotificationHelper

object HostAlarmManager {

    private const val TAG = "HostAlarmManager"
    private var activeRingtone: Ringtone? = null

    @Synchronized
    fun triggerAlarm(context: Context, reason: String) {
        Log.w(TAG, "Triggering HTTP Host Unreachable Alarm: $reason")
        AppRuntimeState.markServerUnreachable(reason = reason, alarmTriggered = true)
        NotificationHelper.showHostUnreachableAlarmNotification(context, reason)

        try {
            if (activeRingtone?.isPlaying != true) {
                val uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
                    ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
                    ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION)
                if (uri != null) {
                    val ringtone = RingtoneManager.getRingtone(context.applicationContext, uri)
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                        ringtone?.isLooping = false
                    }
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
                        ringtone?.audioAttributes = AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_ALARM)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                            .build()
                    }
                    ringtone?.play()
                    activeRingtone = ringtone
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "Alarm audio playback unavailable: ${e.message}")
        }

        try {
            val pattern = longArrayOf(0, 500, 250, 500)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val vm = context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager
                vm?.defaultVibrator?.vibrate(VibrationEffect.createWaveform(pattern, -1))
            } else {
                @Suppress("DEPRECATION")
                val v = context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    v?.vibrate(VibrationEffect.createWaveform(pattern, -1))
                } else {
                    @Suppress("DEPRECATION")
                    v?.vibrate(pattern, -1)
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "Vibration unavailable: ${e.message}")
        }
    }

    @Synchronized
    fun silenceAlarm(context: Context) {
        try {
            activeRingtone?.stop()
        } catch (_: Exception) {
        }
        activeRingtone = null
        NotificationHelper.cancelHostAlarmNotification(context)
        AppRuntimeState.silenceAlarm()
    }
}
