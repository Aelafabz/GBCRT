package com.telebirr.forwarder.worker

import android.content.Context
import android.util.Log
import com.google.gson.Gson
import com.telebirr.forwarder.data.crypto.CryptoManager
import com.telebirr.forwarder.data.local.AppDatabase
import com.telebirr.forwarder.data.local.ForwarderSettings
import com.telebirr.forwarder.data.local.PreferencesManager
import com.telebirr.forwarder.data.model.ParsedTransaction
import com.telebirr.forwarder.data.model.QueueStatus
import com.telebirr.forwarder.data.model.QueuedMessageEntity
import com.telebirr.forwarder.data.model.WebhookPayload
import com.telebirr.forwarder.data.network.SendResult
import com.telebirr.forwarder.data.network.WebhookSender
import com.telebirr.forwarder.service.AppRuntimeState
import com.telebirr.forwarder.service.HostAlarmManager
import com.telebirr.forwarder.service.PrivateChannelSyncService
import com.telebirr.forwarder.service.UrlSyncResult
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

object QueueDispatcher {

    private const val TAG = "QueueDispatcher"
    private val dispatchMutex = Mutex()
    private val gson = Gson()
    private val sender = WebhookSender()
    private val channelSync = PrivateChannelSyncService()

    suspend fun drainAndCheckHealth(
        context: Context,
        checkHealthIfEmpty: Boolean = true
    ): Boolean = dispatchMutex.withLock {
        val prefs = PreferencesManager(context)
        val dao = AppDatabase.getDatabase(context).queuedMessageDao()
        var settings = prefs.getSettings()

        if (!settings.isEnabled) {
            Log.d(TAG, "Forwarder service is disabled. Skipping dispatch.")
            return@withLock false
        }

        // Crash recovery: reset stuck IN_FLIGHT back to PENDING
        dao.resetInFlightToPending()

        // Retention cleanup
        if (settings.retentionDays > 0) {
            val cutoff = System.currentTimeMillis() - (settings.retentionDays.toLong() * 24 * 60 * 60 * 1000)
            dao.deleteSentBefore(cutoff)
        }

        val pendingMessages = dao.getPendingMessages()
        if (pendingMessages.isEmpty()) {
            if (checkHealthIfEmpty && !HostAlarmManager.isInSilenceCooldown(context)) {
                checkServerHealthWithRecovery(context, prefs, settings)
            }
            return@withLock false
        }

        Log.i(TAG, "Draining ${pendingMessages.size} pending message(s) in background.")
        var hasTransientFailure = false

        for (message in pendingMessages) {
            settings = prefs.getSettings()
            if (!settings.isEnabled) break

            dao.updateStatus(message.id, QueueStatus.IN_FLIGHT, System.currentTimeMillis())

            var result = dispatchSingleMessage(message, settings)

            // If HTTP host cannot be reached, try auto-syncing new URL from Private Channel & bounce-back retry once
            if (WebhookSender.isHostUnreachableResult(result) && settings.isAutoUrlSyncEnabled) {
                val syncResult = channelSync.syncWebhookUrl(settings, prefs)
                if (syncResult is UrlSyncResult.Updated) {
                    settings = prefs.getSettings()
                    result = dispatchSingleMessage(message, settings)
                }
            }

            when (result) {
                is SendResult.Success -> {
                    dao.markSent(
                        id = message.id,
                        sentTime = System.currentTimeMillis(),
                        httpStatus = result.httpCode
                    )
                    HostAlarmManager.clearAlarmOnRecovery(context)
                    AppRuntimeState.markServerReachable()
                }

                is SendResult.NetworkError -> {
                    dao.markFailed(
                        id = message.id,
                        error = "Host unreachable: ${result.message}",
                        httpStatus = null,
                        attemptTime = System.currentTimeMillis(),
                        retryCount = message.retryCount + 1
                    )
                    if (settings.isHostAlarmEnabled) {
                        HostAlarmManager.triggerAlarm(context, result.message)
                    } else {
                        AppRuntimeState.markServerUnreachable(result.message, alarmTriggered = false)
                    }
                    hasTransientFailure = true
                    break
                }

                is SendResult.ServerError -> {
                    dao.markFailed(
                        id = message.id,
                        error = result.message,
                        httpStatus = result.httpCode,
                        attemptTime = System.currentTimeMillis(),
                        retryCount = message.retryCount + 1
                    )
                    if (WebhookSender.isHostUnreachableResult(result)) {
                        if (settings.isHostAlarmEnabled) {
                            HostAlarmManager.triggerAlarm(context, result.message)
                        } else {
                            AppRuntimeState.markServerUnreachable(result.message, alarmTriggered = false)
                        }
                    }
                    hasTransientFailure = true
                    break
                }

                is SendResult.ClientError -> {
                    dao.markFailed(
                        id = message.id,
                        error = result.message,
                        httpStatus = result.httpCode,
                        attemptTime = System.currentTimeMillis(),
                        retryCount = message.retryCount + 1
                    )
                    if (result.httpCode == 401 || result.httpCode == 403) {
                        break
                    }
                }
            }
        }

        hasTransientFailure
    }

    private suspend fun dispatchSingleMessage(
        message: QueuedMessageEntity,
        settings: ForwarderSettings
    ): SendResult {
        val parsed: ParsedTransaction = try {
            gson.fromJson(message.parsedJson, ParsedTransaction::class.java)
        } catch (_: Exception) {
            ParsedTransaction(isParsed = false)
        }

        val plainPayload = WebhookPayload.createPlain(message, parsed)
        val finalPayload = if (settings.isEncryptionEnabled) {
            if (settings.encryptionKey.isBlank()) {
                return SendResult.ClientError(0, "No encryption key set")
            }
            try {
                val envelope = CryptoManager.encrypt(gson.toJson(plainPayload), settings.encryptionKey)
                WebhookPayload.createEncrypted(message, envelope)
            } catch (e: Exception) {
                Log.e(TAG, "Encryption failed; message not sent", e)
                return SendResult.ClientError(0, "Encryption failed")
            }
        } else {
            plainPayload
        }

        return sender.sendPayload(finalPayload, settings)
    }

    private suspend fun checkServerHealthWithRecovery(
        context: Context,
        prefs: PreferencesManager,
        initialSettings: ForwarderSettings
    ) {
        var result = sender.testConnection(initialSettings)
        if (result is SendResult.Success) {
            HostAlarmManager.clearAlarmOnRecovery(context)
            AppRuntimeState.markServerReachable()
            return
        }

        if (WebhookSender.isHostUnreachableResult(result)) {
            if (initialSettings.isAutoUrlSyncEnabled) {
                val syncResult = channelSync.syncWebhookUrl(initialSettings, prefs)
                if (syncResult is UrlSyncResult.Updated) {
                    val refreshed = prefs.getSettings()
                    result = sender.testConnection(refreshed)
                    if (result is SendResult.Success) {
                        HostAlarmManager.clearAlarmOnRecovery(context)
                        AppRuntimeState.markServerReachable("Recovered via Private Channel: ${syncResult.newWebhookUrl}")
                        return
                    }
                }
            }

            val reason = when (result) {
                is SendResult.NetworkError -> result.message
                is SendResult.ServerError -> result.message
                else -> "Host unreachable"
            }
            if (initialSettings.isHostAlarmEnabled) {
                HostAlarmManager.triggerAlarm(context, reason)
            } else {
                AppRuntimeState.markServerUnreachable(reason, alarmTriggered = false)
            }
        }
    }
}
