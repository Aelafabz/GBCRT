package com.telebirr.forwarder.data.model

import androidx.room.Entity
import androidx.room.PrimaryKey
import java.util.UUID

/**
 * Represents a Telebirr SMS queued for transmission.
 * Functions exactly like a printer print-job spool item.
 */
@Entity(tableName = "queued_messages")
data class QueuedMessageEntity(
    @PrimaryKey
    val id: String = UUID.randomUUID().toString(),
    val originatingAddress: String,           // e.g. "telebirr" or "127"
    val rawBody: String,                      // full unmodified SMS text
    val parsedJson: String,                   // serialized ParsedTransaction JSON
    val status: QueueStatus = QueueStatus.PENDING,
    val retryCount: Int = 0,
    val maxRetries: Int = 10,
    val lastError: String? = null,
    val httpStatusCode: Int? = null,
    val receivedTimestamp: Long = System.currentTimeMillis(),
    val lastAttemptTimestamp: Long? = null,
    val sentTimestamp: Long? = null
)
