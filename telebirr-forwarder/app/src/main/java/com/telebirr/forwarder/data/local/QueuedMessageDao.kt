package com.telebirr.forwarder.data.local

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import com.telebirr.forwarder.data.model.QueueStatus
import com.telebirr.forwarder.data.model.QueuedMessageEntity
import kotlinx.coroutines.flow.Flow

@Dao
interface QueuedMessageDao {

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insert(message: QueuedMessageEntity)

    @Query("""
        SELECT EXISTS(
            SELECT 1 FROM queued_messages
            WHERE originatingAddress = :address
              AND rawBody = :body
              AND ABS(receivedTimestamp - :timestamp) <= 2000
        )
    """)
    suspend fun existsDuplicate(address: String, body: String, timestamp: Long): Boolean

    // FIFO queue retrieval: pending items ordered by arrival time
    @Query("SELECT * FROM queued_messages WHERE status = 'PENDING' ORDER BY receivedTimestamp ASC")
    suspend fun getPendingMessages(): List<QueuedMessageEntity>

    // Items that failed and can be retried
    @Query("SELECT * FROM queued_messages WHERE status = 'FAILED' AND retryCount < maxRetries ORDER BY receivedTimestamp ASC")
    suspend fun getRetryableFailedMessages(): List<QueuedMessageEntity>

    // Flow for real-time UI dashboard
    @Query("SELECT * FROM queued_messages ORDER BY receivedTimestamp DESC")
    fun getAllMessagesFlow(): Flow<List<QueuedMessageEntity>>

    @Query("SELECT COUNT(*) FROM queued_messages")
    fun getTotalCountFlow(): Flow<Int>

    @Query("SELECT COUNT(*) FROM queued_messages WHERE status = 'PENDING' OR status = 'IN_FLIGHT'")
    fun getPendingCountFlow(): Flow<Int>

    @Query("SELECT COUNT(*) FROM queued_messages WHERE status = 'SENT'")
    fun getSentCountFlow(): Flow<Int>

    @Query("SELECT COUNT(*) FROM queued_messages WHERE status = 'FAILED'")
    fun getFailedCountFlow(): Flow<Int>

    @Query("SELECT * FROM queued_messages WHERE id = :id LIMIT 1")
    suspend fun getMessageById(id: String): QueuedMessageEntity?

    @Query("UPDATE queued_messages SET status = :status, lastAttemptTimestamp = :attemptTime WHERE id = :id")
    suspend fun updateStatus(id: String, status: QueueStatus, attemptTime: Long)

    @Query("UPDATE queued_messages SET status = 'SENT', sentTimestamp = :sentTime, httpStatusCode = :httpStatus, lastError = null WHERE id = :id")
    suspend fun markSent(id: String, sentTime: Long, httpStatus: Int)

    @Query("UPDATE queued_messages SET status = 'FAILED', lastError = :error, httpStatusCode = :httpStatus, lastAttemptTimestamp = :attemptTime, retryCount = :retryCount WHERE id = :id")
    suspend fun markFailed(id: String, error: String?, httpStatus: Int?, attemptTime: Long, retryCount: Int)

    // Crash / reboot recovery: if worker was killed while IN_FLIGHT, reset to PENDING
    @Query("UPDATE queued_messages SET status = 'PENDING' WHERE status = 'IN_FLIGHT'")
    suspend fun resetInFlightToPending()

    // Retry specific failed message
    @Query("UPDATE queued_messages SET status = 'PENDING', lastError = null WHERE id = :id")
    suspend fun retryMessage(id: String)

    // Retry all failed messages
    @Query("UPDATE queued_messages SET status = 'PENDING', lastError = null WHERE status = 'FAILED'")
    suspend fun retryAllFailed()

    @Query("DELETE FROM queued_messages WHERE status = 'SENT' AND sentTimestamp < :beforeTimestamp")
    suspend fun deleteSentBefore(beforeTimestamp: Long)

    @Query("DELETE FROM queued_messages WHERE id = :id")
    suspend fun deleteById(id: String)

    @Query("DELETE FROM queued_messages WHERE status = 'SENT'")
    suspend fun clearSent()

    @Query("DELETE FROM queued_messages")
    suspend fun clearAll()
}
