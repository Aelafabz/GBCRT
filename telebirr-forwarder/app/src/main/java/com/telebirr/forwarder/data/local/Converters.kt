package com.telebirr.forwarder.data.local

import androidx.room.TypeConverter
import com.telebirr.forwarder.data.model.QueueStatus

class Converters {
    @TypeConverter
    fun fromQueueStatus(status: QueueStatus): String = status.name

    @TypeConverter
    fun toQueueStatus(value: String): QueueStatus = try {
        QueueStatus.valueOf(value)
    } catch (e: Exception) {
        QueueStatus.PENDING
    }
}
