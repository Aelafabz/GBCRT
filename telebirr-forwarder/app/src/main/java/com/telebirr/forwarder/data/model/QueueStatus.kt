package com.telebirr.forwarder.data.model

enum class QueueStatus {
    PENDING,    // Stored locally in queue, waiting for network or worker dispatch
    IN_FLIGHT,  // Currently being transmitted over HTTP
    SENT,       // Successfully delivered (2xx response)
    FAILED      // Attempted and failed (e.g., server returned 5xx/4xx or network exhausted)
}
