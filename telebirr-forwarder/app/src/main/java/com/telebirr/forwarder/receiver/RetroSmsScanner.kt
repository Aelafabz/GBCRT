package com.telebirr.forwarder.receiver

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.provider.Telephony
import android.util.Log
import androidx.core.content.ContextCompat
import com.google.gson.Gson
import com.telebirr.forwarder.data.engine.EngineRegistry
import com.telebirr.forwarder.data.engine.SmsInput
import com.telebirr.forwarder.data.local.AppDatabase
import com.telebirr.forwarder.data.local.PreferencesManager
import com.telebirr.forwarder.data.model.QueueStatus
import com.telebirr.forwarder.data.model.QueuedMessageEntity
import java.util.UUID

/**
 * Scans the phone's SMS inbox for messages received within the last 20 minutes
 * so messages arriving during downtime or while paused are still captured.
 */
object RetroSmsScanner {

    private const val TAG = "RetroSmsScanner"
    const val LOOKBACK_WINDOW_MS = 20 * 60 * 1000L
    private val gson = Gson()

    suspend fun scanLast20Minutes(context: Context): Int {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.READ_SMS)
            != PackageManager.PERMISSION_GRANTED
        ) {
            return 0
        }

        val prefs = PreferencesManager(context)
        val settings = prefs.getSettings()
        val included = settings.includedNumbers.split(",").map { it.trim() }.filter { it.isNotEmpty() }
        val excluded = settings.excludedNumbers.split(",").map { it.trim() }.filter { it.isNotEmpty() }
        val engine = EngineRegistry.getEngine(settings.activeEngineId, settings.customRegexRules)
        val dao = AppDatabase.getDatabase(context).queuedMessageDao()

        val cutoff = System.currentTimeMillis() - LOOKBACK_WINDOW_MS
        var insertedCount = 0

        try {
            val projection = arrayOf(
                Telephony.Sms.ADDRESS,
                Telephony.Sms.BODY,
                Telephony.Sms.DATE
            )
            context.contentResolver.query(
                Telephony.Sms.Inbox.CONTENT_URI,
                projection,
                "${Telephony.Sms.DATE} >= ?",
                arrayOf(cutoff.toString()),
                "${Telephony.Sms.DATE} ASC"
            )?.use { cursor ->
                val addrIdx = cursor.getColumnIndex(Telephony.Sms.ADDRESS)
                val bodyIdx = cursor.getColumnIndex(Telephony.Sms.BODY)
                val dateIdx = cursor.getColumnIndex(Telephony.Sms.DATE)

                while (cursor.moveToNext()) {
                    val sender = if (addrIdx >= 0) cursor.getString(addrIdx) ?: "Unknown" else "Unknown"
                    val body = if (bodyIdx >= 0) cursor.getString(bodyIdx) ?: "" else ""
                    val dateMs = if (dateIdx >= 0) cursor.getLong(dateIdx) else System.currentTimeMillis()

                    if (body.isBlank()) continue
                    if (dao.existsDuplicate(sender, body, dateMs)) continue

                    val input = SmsInput(sender = sender, body = body, timestamp = dateMs)
                    val eval = engine.evaluate(input, included, excluded)
                    if (!eval.shouldProcess) continue

                    val parseResult = engine.parse(input)
                    val entity = QueuedMessageEntity(
                        id = UUID.randomUUID().toString(),
                        originatingAddress = sender,
                        rawBody = body,
                        parsedJson = gson.toJson(parseResult.transaction),
                        status = QueueStatus.PENDING,
                        retryCount = 0,
                        receivedTimestamp = dateMs
                    )
                    dao.insert(entity)
                    insertedCount++
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "Retroactive 20-minute SMS scan failed: ${e.message}")
        }

        if (insertedCount > 0) {
            Log.i(TAG, "Retroactive 20-minute scan queued $insertedCount missed SMS message(s).")
        }
        return insertedCount
    }
}
