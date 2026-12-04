package com.telebirr.forwarder.worker

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

class MessageForwardWorker(
    appContext: Context,
    workerParams: WorkerParameters
) : CoroutineWorker(appContext, workerParams) {

    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val hasTransientFailure = QueueDispatcher.drainAndCheckHealth(
            context = applicationContext,
            checkHealthIfEmpty = true
        )
        if (hasTransientFailure) {
            Result.retry()
        } else {
            Result.success()
        }
    }
}
