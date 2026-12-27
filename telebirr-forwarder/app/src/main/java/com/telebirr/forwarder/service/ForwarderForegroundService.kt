package com.telebirr.forwarder.service

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import com.telebirr.forwarder.receiver.NotificationHelper
import com.telebirr.forwarder.worker.QueueDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * Persistent foreground service ensuring SMS forwarding, bounce-back queue retries,
 * host reachability checks, and private channel URL recovery run reliably even when
 * the app is locked or the phone is sleeping.
 */
class ForwarderForegroundService : Service() {

    private val tag = "ForwarderFgService"
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var monitorJob: Job? = null
    private var recheckJob: Job? = null

    companion object {
        const val ACTION_START = "com.telebirr.forwarder.ACTION_START"
        const val ACTION_TRIGGER_SYNC = "com.telebirr.forwarder.ACTION_TRIGGER_SYNC"
        const val ACTION_SCHEDULE_ALARM_RECHECK = "com.telebirr.forwarder.ACTION_SCHEDULE_ALARM_RECHECK"
        const val ACTION_CANCEL_ALARM_RECHECK = "com.telebirr.forwarder.ACTION_CANCEL_ALARM_RECHECK"
        const val EXTRA_DELAY_MS = "extra_delay_ms"
        private const val LOOP_INTERVAL_MS = 45_000L

        fun startService(context: Context) {
            sendServiceAction(context, ACTION_START)
        }

        fun triggerImmediateSync(context: Context) {
            sendServiceAction(context, ACTION_TRIGGER_SYNC)
        }

        fun scheduleAlarmRecheck(context: Context, delayMs: Long) {
            sendServiceAction(context, ACTION_SCHEDULE_ALARM_RECHECK) {
                putExtra(EXTRA_DELAY_MS, delayMs)
            }
        }

        fun cancelAlarmRecheck(context: Context) {
            sendServiceAction(context, ACTION_CANCEL_ALARM_RECHECK)
        }

        private fun sendServiceAction(
            context: Context,
            action: String,
            configure: Intent.() -> Unit = {}
        ) {
            val intent = Intent(context, ForwarderForegroundService::class.java).apply {
                this.action = action
                configure()
            }
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
            } catch (e: Exception) {
                Log.w("ForwarderFgService", "Could not deliver service action $action: ${e.message}")
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        NotificationHelper.createNotificationChannel(this)
        val notification = NotificationHelper.buildForegroundServiceNotification(
            this,
            "Background SMS forwarding & host monitor active"
        )
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NotificationHelper.SERVICE_NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
            )
        } else {
            startForeground(NotificationHelper.SERVICE_NOTIFICATION_ID, notification)
        }

        // Restore any pending 5-minute manual silence recheck across process restarts
        val silenceUntil = HostAlarmManager.getSilenceUntilMs(this)
        if (silenceUntil != null) {
            AppRuntimeState.silenceAlarm(silencedUntilMillis = silenceUntil)
            val remaining = (silenceUntil - System.currentTimeMillis()).coerceAtLeast(0L)
            scheduleRecheckAfterDelay(remaining)
        }

        startMonitorLoop()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_TRIGGER_SYNC -> {
                serviceScope.launch {
                    runCycleWithWakeLock()
                }
            }

            ACTION_SCHEDULE_ALARM_RECHECK -> {
                val delayMs = intent.getLongExtra(
                    EXTRA_DELAY_MS,
                    HostAlarmManager.MANUAL_SILENCE_DURATION_MS
                )
                scheduleRecheckAfterDelay(delayMs)
            }

            ACTION_CANCEL_ALARM_RECHECK -> {
                recheckJob?.cancel()
                recheckJob = null
            }
        }
        return START_STICKY
    }

    private fun scheduleRecheckAfterDelay(delayMs: Long) {
        recheckJob?.cancel()
        recheckJob = serviceScope.launch {
            val targetTime = HostAlarmManager.getSilenceUntilMs(applicationContext)
                ?: (System.currentTimeMillis() + delayMs)
            while (isActive) {
                val remaining = targetTime - System.currentTimeMillis()
                if (remaining <= 0L) break
                delay(remaining + 250L)
            }
            if (isActive) {
                Log.i(tag, "Alarm silence period elapsed. Rechecking host connection status.")
                runCycleWithWakeLock()
            }
        }
    }

    private fun startMonitorLoop() {
        if (monitorJob?.isActive == true) return
        monitorJob = serviceScope.launch {
            while (isActive) {
                runCycleWithWakeLock()
                delay(LOOP_INTERVAL_MS)
            }
        }
    }

    private suspend fun runCycleWithWakeLock() {
        val pm = getSystemService(Context.POWER_SERVICE) as? PowerManager
        val wakeLock = pm?.newWakeLock(
            PowerManager.PARTIAL_WAKE_LOCK,
            "TelebirrForwarder::BgDispatchWakeLock"
        )
        try {
            wakeLock?.acquire(25_000L)
            QueueDispatcher.drainAndCheckHealth(applicationContext, checkHealthIfEmpty = true)
        } catch (e: Exception) {
            Log.e(tag, "Background dispatch cycle error: ${e.message}")
        } finally {
            try {
                if (wakeLock?.isHeld == true) {
                    wakeLock.release()
                }
            } catch (_: Exception) {
            }
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        serviceScope.cancel()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
