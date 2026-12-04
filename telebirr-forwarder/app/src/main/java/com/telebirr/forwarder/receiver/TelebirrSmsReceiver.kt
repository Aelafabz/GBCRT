package com.telebirr.forwarder.receiver

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.provider.Telephony
import android.util.Log
import com.google.gson.Gson
import com.telebirr.forwarder.data.engine.EngineRegistry
import com.telebirr.forwarder.data.engine.SmsInput
import com.telebirr.forwarder.data.local.AppDatabase
import com.telebirr.forwarder.data.local.PreferencesManager
import com.telebirr.forwarder.data.model.QueueStatus
import com.telebirr.forwarder.data.model.QueuedMessageEntity
import com.telebirr.forwarder.service.ForwarderForegroundService
import com.telebirr.forwarder.worker.WorkScheduler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import java.util.UUID

class TelebirrSmsReceiver : BroadcastReceiver() {

    private val tag = "TelebirrSmsReceiver"
    private val gson = Gson()

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) {
            return
        }

        val messages = Telephony.Sms.Intents.getMessagesFromIntent(intent)
        if (messages.isNullOrEmpty()) {
            return
        }

        val sender = messages[0].originatingAddress ?: "Unknown"
        val bodyBuilder = StringBuilder()
        for (sms in messages) {
            bodyBuilder.append(sms.messageBody)
        }
        val fullBody = bodyBuilder.toString()
        val receivedTimestamp = messages[0].timestampMillis

        Log.d(tag, "Incoming SMS from '$sender': length=${fullBody.length}")

        val pendingResult = goAsync()

        CoroutineScope(Dispatchers.IO).launch {
            try {
                val prefs = PreferencesManager(context)
                val settings = prefs.getSettings()

                if (!settings.isEnabled) {
                    Log.d(tag, "Forwarder service is paused. Skipping.")
                    return@launch
                }

                val included = settings.includedNumbers.split(",").map { it.trim() }.filter { it.isNotEmpty() }
                val excluded = settings.excludedNumbers.split(",").map { it.trim() }.filter { it.isNotEmpty() }

                val input = SmsInput(
                    sender = sender,
                    body = fullBody,
                    timestamp = if (receivedTimestamp > 0) receivedTimestamp else System.currentTimeMillis()
                )

                // Pluggable Atomic Parser Engine
                val engine = EngineRegistry.getEngine(settings.activeEngineId, settings.customRegexRules)

                val eval = engine.evaluate(input, included, excluded)
                if (!eval.shouldProcess) {
                    Log.d(tag, "SMS rejected by engine '${engine.displayName}': ${eval.matchedReason}")
                    return@launch
                }

                Log.i(tag, "SMS accepted by engine '${engine.displayName}'. Parsing...")

                val parseResult = engine.parse(input)
                val parsedJson = gson.toJson(parseResult.transaction)

                val entity = QueuedMessageEntity(
                    id = UUID.randomUUID().toString(),
                    originatingAddress = sender,
                    rawBody = fullBody,
                    parsedJson = parsedJson,
                    status = QueueStatus.PENDING,
                    retryCount = 0,
                    receivedTimestamp = input.timestamp
                )

                // Store in Room offline queue
                val database = AppDatabase.getDatabase(context)
                database.queuedMessageDao().insert(entity)

                // Trigger immediate forward worker & foreground service
                WorkScheduler.enqueueImmediate(context)
                ForwarderForegroundService.triggerImmediateSync(context)

                // Show notification to user
                val parsed = parseResult.transaction
                val notifTitle = if (parsed.amount != null) {
                    "Telebirr: ETB %,.2f Queued".format(parsed.amount)
                } else {
                    "Telebirr SMS Queued"
                }
                val notifMsg = if (parsed.transactionId != null) {
                    "Txn #${parsed.transactionId} queued for forwarding"
                } else {
                    "New message queued for delivery to server"
                }
                NotificationHelper.showQueuedNotification(context, notifTitle, notifMsg)

            } catch (e: Exception) {
                Log.e(tag, "Error processing incoming SMS", e)
            } finally {
                pendingResult.finish()
            }
        }
    }
}
