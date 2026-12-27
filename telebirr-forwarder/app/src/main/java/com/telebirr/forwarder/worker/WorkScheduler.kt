package com.telebirr.forwarder.worker

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import java.util.concurrent.TimeUnit

object WorkScheduler {

    private const val IMMEDIATE_WORK_NAME = "telebirr_forward_queue_immediate"
    private const val PERIODIC_WORK_NAME = "telebirr_forward_queue_periodic"
    private const val ALARM_RECHECK_WORK_NAME = "telebirr_alarm_silence_recheck"

    /**
     * Enqueues an immediate job to drain the pending queue.
     * Guaranteed to only fire when network is CONNECTED.
     * If device is offline, WorkManager pauses and automatically fires as soon as network connects!
     */
    fun enqueueImmediate(context: Context) {
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
            .build()

        val workRequest = OneTimeWorkRequestBuilder<MessageForwardWorker>()
            .setConstraints(constraints)
            .setBackoffCriteria(
                BackoffPolicy.EXPONENTIAL,
                10,
                TimeUnit.SECONDS
            )
            .build()

        WorkManager.getInstance(context).enqueueUniqueWork(
            IMMEDIATE_WORK_NAME,
            ExistingWorkPolicy.REPLACE,
            workRequest
        )
    }

    /**
     * Schedules a connection-status recheck after the 5-minute manual alarm silence window expires.
     * Runs without a network constraint so the user is still notified if the device remains offline.
     */
    fun scheduleAlarmRecheck(context: Context, delayMs: Long) {
        val recheckRequest = OneTimeWorkRequestBuilder<MessageForwardWorker>()
            .setInitialDelay(delayMs + 1_000L, TimeUnit.MILLISECONDS)
            .build()

        WorkManager.getInstance(context).enqueueUniqueWork(
            ALARM_RECHECK_WORK_NAME,
            ExistingWorkPolicy.REPLACE,
            recheckRequest
        )
    }

    fun cancelAlarmRecheck(context: Context) {
        WorkManager.getInstance(context).cancelUniqueWork(ALARM_RECHECK_WORK_NAME)
    }

    /**
     * Schedules a periodic background check (every 15 min) to ensure any residual
     * or retried messages in the queue get dispatched even if no new SMS arrives.
     */
    fun schedulePeriodicBackup(context: Context) {
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
            .build()

        val periodicRequest = PeriodicWorkRequestBuilder<MessageForwardWorker>(
            15, TimeUnit.MINUTES
        )
            .setConstraints(constraints)
            .build()

        WorkManager.getInstance(context).enqueueUniquePeriodicWork(
            PERIODIC_WORK_NAME,
            ExistingPeriodicWorkPolicy.KEEP,
            periodicRequest
        )
    }
}
