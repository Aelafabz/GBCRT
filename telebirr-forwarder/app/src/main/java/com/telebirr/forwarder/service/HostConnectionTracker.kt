package com.telebirr.forwarder.service

interface ConnectionFailureStore {
    fun getFirstFailureAtMs(): Long
    fun setFirstFailureAtMs(timestampMs: Long)
}

enum class ConnectionLossStatus {
    PINGING,
    CONNECTION_LOST
}

/**
 * Tracks consecutive unreachable host checks for up to 10 minutes of pinging/re-pinging
 * before admitting loss of connection.
 */
class HostConnectionTracker(
    private val store: ConnectionFailureStore,
    private val nowProvider: () -> Long = { System.currentTimeMillis() },
    private val maxRetryWindowMs: Long = MAX_PING_WINDOW_MS
) {

    companion object {
        const val MAX_PING_WINDOW_MS = 10 * 60 * 1000L
    }

    @Synchronized
    fun recordFailure(): ConnectionLossStatus {
        val now = nowProvider()
        val firstFailure = store.getFirstFailureAtMs()
        if (firstFailure <= 0L) {
            store.setFirstFailureAtMs(now)
            return ConnectionLossStatus.PINGING
        }
        return if (now - firstFailure >= maxRetryWindowMs) {
            ConnectionLossStatus.CONNECTION_LOST
        } else {
            ConnectionLossStatus.PINGING
        }
    }

    @Synchronized
    fun recordSuccess() {
        if (store.getFirstFailureAtMs() != 0L) {
            store.setFirstFailureAtMs(0L)
        }
    }

    @Synchronized
    fun elapsedFailureMs(): Long {
        val firstFailure = store.getFirstFailureAtMs()
        if (firstFailure <= 0L) return 0L
        return (nowProvider() - firstFailure).coerceAtLeast(0L)
    }
}
