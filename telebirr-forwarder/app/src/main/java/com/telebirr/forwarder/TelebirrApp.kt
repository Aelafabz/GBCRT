package com.telebirr.forwarder

import android.app.Application
import com.telebirr.forwarder.data.local.AppDatabase
import com.telebirr.forwarder.receiver.NotificationHelper
import com.telebirr.forwarder.service.ForwarderForegroundService
import com.telebirr.forwarder.worker.WorkScheduler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

class TelebirrApp : Application() {

    override fun onCreate() {
        super.onCreate()

        // Create notification channels for Android 8+
        NotificationHelper.createNotificationChannel(this)

        // Reset any uncompleted in-flight requests back to pending
        CoroutineScope(Dispatchers.IO).launch {
            try {
                val db = AppDatabase.getDatabase(this@TelebirrApp)
                db.queuedMessageDao().resetInFlightToPending()
            } catch (e: Exception) {
                // Ignore initial setup exceptions
            }
        }

        // Schedule periodic backup sync worker & start persistent foreground service
        WorkScheduler.schedulePeriodicBackup(this)
        ForwarderForegroundService.startService(this)
    }
}
