package com.telebirr.forwarder.worker

import android.content.Context
import android.util.Log
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.google.gson.Gson
import com.telebirr.forwarder.data.crypto.CryptoManager
import com.telebirr.forwarder.data.local.AppDatabase
import com.telebirr.forwarder.data.local.PreferencesManager
import com.telebirr.forwarder.data.model.ParsedTransaction
import com.telebirr.forwarder.data.model.QueueStatus
import com.telebirr.forwarder.data.model.WebhookPayload
import com.telebirr.forwarder.data.network.SendResult
import com.telebirr.forwarder.data.network.WebhookSender
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

class MessageForwardWorker(
    appContext: Context,
    workerParams: WorkerParameters
) : CoroutineWorker(appContext, workerParams) {

    private val tag = "MessageForwardWorker"
    private val database = AppDatabase.getDatabase(appContext)
    private val dao = database.queuedMessageDao()
    private val prefs = PreferencesManager(appContext)
    private val sender = WebhookSender()
    private val gson = Gson()

    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val settings = prefs.getSettings()

        if (!settings.isEnabled) {
            Log.d(tag, "Forwarder service is disabled in settings. Skipping queue drain.")
            return@withContext Result.success()
        }

        // 1. Crash recovery: reset any stuck IN_FLIGHT messages back to PENDING
        dao.resetInFlightToPending()

        // 2. Retention cleanup: purge old sent messages if retention policy is configured (> 0)
        if (settings.retentionDays > 0) {
            val cutoff = System.currentTimeMillis() - (settings.retentionDays.toLong() * 24 * 60 * 60 * 1000)
            dao.deleteSentBefore(cutoff)
        }

        // 3. Retrieve all pending messages in strict FIFO order (like a printer queue)
        val pendingMessages = dao.getPendingMessages()
        if (pendingMessages.isEmpty()) {
            Log.d(tag, "Queue is empty. Nothing to forward.")
            return@withContext Result.success()
        }

        Log.i(tag, "Draining queue: ${pendingMessages.size} messages waiting to be sent.")

        var hasTransientFailure = false

        for (message in pendingMessages) {
            val currentSettings = prefs.getSettings()
            if (!currentSettings.isEnabled) break

            dao.updateStatus(message.id, QueueStatus.IN_FLIGHT, System.currentTimeMillis())

            val parsed: ParsedTransaction = try {
                gson.fromJson(message.parsedJson, ParsedTransaction::class.java)
            } catch (e: Exception) {
                ParsedTransaction(isParsed = false)
            }

            // Encrypt payload if encryption is enabled
            val plainPayload = WebhookPayload.createPlain(message, parsed)
            val finalPayload = if (currentSettings.isEncryptionEnabled && currentSettings.encryptionKey.isNotBlank()) {
                try {
                    val plainJson = gson.toJson(plainPayload)
                    val envelope = CryptoManager.encrypt(plainJson, currentSettings.encryptionKey)
                    WebhookPayload.createEncrypted(message, envelope)
                } catch (e: Exception) {
                    Log.e(tag, "Encryption error, sending plaintext fallback", e)
                    plainPayload
                }
            } else {
                plainPayload
            }

            val result = sender.sendPayload(finalPayload, currentSettings)

            when (result) {
                is SendResult.Success -> {
                    Log.i(tag, "Message ${message.id} sent successfully. HTTP ${result.httpCode}")
                    dao.markSent(
                        id = message.id,
                        sentTime = System.currentTimeMillis(),
                        httpStatus = result.httpCode
                    )
                }

                is SendResult.NetworkError -> {
                    Log.w(tag, "Network error sending message ${message.id}: ${result.message}. Keeping in queue.")
                    val newRetryCount = message.retryCount + 1
                    dao.markFailed(
                        id = message.id,
                        error = "Network offline: ${result.message}",
                        httpStatus = null,
                        attemptTime = System.currentTimeMillis(),
                        retryCount = newRetryCount
                    )
                    hasTransientFailure = true
                    // Halt FIFO queue loop so messages remain in chronological order upon reconnect
                    break
                }

                is SendResult.ServerError -> {
                    Log.w(tag, "Server error (${result.httpCode}) for message ${message.id}: ${result.message}")
                    val newRetryCount = message.retryCount + 1
                    dao.markFailed(
                        id = message.id,
                        error = result.message,
                        httpStatus = result.httpCode,
                        attemptTime = System.currentTimeMillis(),
                        retryCount = newRetryCount
                    )
                    hasTransientFailure = true
                    break
                }

                is SendResult.ClientError -> {
                    Log.e(tag, "Client error (${result.httpCode}) for message ${message.id}: ${result.message}")
                    val newRetryCount = message.retryCount + 1
                    dao.markFailed(
                        id = message.id,
                        error = result.message,
                        httpStatus = result.httpCode,
                        attemptTime = System.currentTimeMillis(),
                        retryCount = newRetryCount
                    )
                    if (result.httpCode == 401 || result.httpCode == 403) {
                        break
                    }
                }
            }
        }

        if (hasTransientFailure) {
            Result.retry()
        } else {
            Result.success()
        }
    }
}
