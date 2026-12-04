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

    companion object {
        const val ACTION_START = "com.telebirr.forwarder.ACTION_START"
        const val ACTION_TRIGGER_SYNC = "com.telebirr.forwarder.ACTION_TRIGGER_SYNC"
        private const val LOOP_INTERVAL_MS = 45_000L

        fun startService(context: Context) {
            val intent = Intent(context, ForwarderForegroundService::class.java).apply {
                action = ACTION_START
            }
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
            } catch (e: Exception) {
                Log.w("ForwarderFgService", "Could not start foreground service: ${e.message}")
            }
        }

        fun triggerImmediateSync(context: Context) {
            val intent = Intent(context, ForwarderForegroundService::class.java).apply {
                action = ACTION_TRIGGER_SYNC
            }
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
            } catch (e: Exception) {
                Log.w("ForwarderFgService", "Could not trigger foreground sync: ${e.message}")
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
        startMonitorLoop()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_TRIGGER_SYNC) {
            serviceScope.launch {
                runCycleWithWakeLock()
            }
        }
        return START_STICKY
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
