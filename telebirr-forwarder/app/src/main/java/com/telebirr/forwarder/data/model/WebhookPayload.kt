package com.telebirr.forwarder.data.model

import android.os.Build
import com.google.gson.annotations.SerializedName
import com.telebirr.forwarder.data.crypto.EncryptedEnvelope
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone

data class WebhookPayload(
    @SerializedName("queue_id")
    val queueId: String,

    @SerializedName("event")
    val event: String = "telebirr_sms_received",

    @SerializedName("is_encrypted")
    val isEncrypted: Boolean = false,

    @SerializedName("encrypted_envelope")
    val encryptedEnvelope: EncryptedEnvelope? = null,

    @SerializedName("sender")
    val sender: String? = null,

    @SerializedName("received_at_timestamp")
    val receivedAtTimestamp: Long? = null,

    @SerializedName("received_at_iso")
    val receivedAtIso: String? = null,

    @SerializedName("dispatched_at_iso")
    val dispatchedAtIso: String,

    @SerializedName("retry_count")
    val retryCount: Int,

    @SerializedName("parsed_transaction")
    val parsedTransaction: ParsedTransaction? = null,

    @SerializedName("raw_body")
    val rawBody: String? = null,

    @SerializedName("device_metadata")
    val deviceMetadata: DeviceMetadata? = null
) {
    companion object {
        fun createPlain(
            entity: QueuedMessageEntity,
            parsed: ParsedTransaction
        ): WebhookPayload {
            val isoFormat = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US).apply {
                timeZone = TimeZone.getTimeZone("UTC")
            }
            val now = Date()
            return WebhookPayload(
                queueId = entity.id,
                event = "telebirr_sms_received",
                isEncrypted = false,
                sender = entity.originatingAddress,
                receivedAtTimestamp = entity.receivedTimestamp,
                receivedAtIso = isoFormat.format(Date(entity.receivedTimestamp)),
                dispatchedAtIso = isoFormat.format(now),
                retryCount = entity.retryCount,
                parsedTransaction = parsed,
                rawBody = entity.rawBody,
                deviceMetadata = DeviceMetadata(
                    model = Build.MODEL ?: "Unknown",
                    manufacturer = Build.MANUFACTURER ?: "Unknown",
                    androidVersion = Build.VERSION.SDK_INT,
                    appVersion = "1.0.0"
                )
            )
        }

        fun createEncrypted(
            entity: QueuedMessageEntity,
            envelope: EncryptedEnvelope
        ): WebhookPayload {
            val isoFormat = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US).apply {
                timeZone = TimeZone.getTimeZone("UTC")
            }
            return WebhookPayload(
                queueId = entity.id,
                event = "telebirr_sms_received",
                isEncrypted = true,
                encryptedEnvelope = envelope,
                dispatchedAtIso = isoFormat.format(Date()),
                retryCount = entity.retryCount
            )
        }
    }
}

data class DeviceMetadata(
    @SerializedName("model")
    val model: String,
    @SerializedName("manufacturer")
    val manufacturer: String,
    @SerializedName("android_version")
    val androidVersion: Int,
    @SerializedName("app_version")
    val appVersion: String = "1.0.0"
)
