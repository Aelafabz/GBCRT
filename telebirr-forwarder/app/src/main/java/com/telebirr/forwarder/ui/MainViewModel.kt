package com.telebirr.forwarder.ui

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.google.gson.Gson
import com.telebirr.forwarder.data.engine.CustomRegexRules
import com.telebirr.forwarder.data.engine.EngineRegistry
import com.telebirr.forwarder.data.engine.SmsInput
import com.telebirr.forwarder.data.local.AppDatabase
import com.telebirr.forwarder.data.local.ForwarderSettings
import com.telebirr.forwarder.data.local.PreferencesManager
import com.telebirr.forwarder.data.model.ParsedTransaction
import com.telebirr.forwarder.data.model.QueueStatus
import com.telebirr.forwarder.data.model.QueuedMessageEntity
import com.telebirr.forwarder.data.network.SendResult
import com.telebirr.forwarder.data.network.WebhookSender
import com.telebirr.forwarder.worker.WorkScheduler
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import java.util.UUID

sealed class TestConnectionState {
    object Idle : TestConnectionState()
    object Testing : TestConnectionState()
    data class Success(val message: String) : TestConnectionState()
    data class Error(val error: String) : TestConnectionState()
}

data class QueueStatistics(
    val totalCaptured: Int = 0,
    val pendingCount: Int = 0,
    val sentCount: Int = 0,
    val failedCount: Int = 0,
    val successRatePercent: Int = 100,
    val totalProcessedEtb: Double = 0.0,
    val lastDispatchedTime: Long? = null
)

class MainViewModel(application: Application) : AndroidViewModel(application) {

    private val db = AppDatabase.getDatabase(application)
    private val dao = db.queuedMessageDao()
    private val prefs = PreferencesManager(application)
    private val webhookSender = WebhookSender()
    private val networkMonitor = NetworkMonitor(application)
    private val gson = Gson()

    val allMessages: StateFlow<List<QueuedMessageEntity>> = dao.getAllMessagesFlow()
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5000), emptyList())

    val pendingCount: StateFlow<Int> = dao.getPendingCountFlow()
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5000), 0)

    val sentCount: StateFlow<Int> = dao.getSentCountFlow()
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5000), 0)

    val failedCount: StateFlow<Int> = dao.getFailedCountFlow()
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5000), 0)

    val totalCount: StateFlow<Int> = dao.getTotalCountFlow()
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5000), 0)

    val settings: StateFlow<ForwarderSettings> = prefs.settingsFlow
        .stateIn(
            viewModelScope,
            SharingStarted.WhileSubscribed(5000),
            ForwarderSettings(
                webhookUrl = PreferencesManager.DEFAULT_WEBHOOK_URL,
                authToken = "",
                customHeaderKey = "X-API-KEY",
                customHeaderValue = "",
                includedNumbers = PreferencesManager.DEFAULT_INCLUDED,
                excludedNumbers = PreferencesManager.DEFAULT_EXCLUDED,
                activeEngineId = EngineRegistry.ENGINE_TELEBIRR_STANDARD,
                customRegexRules = CustomRegexRules(),
                isEncryptionEnabled = true,
                encryptionKey = "telebirr-secret-encryption-key-2026!",
                isEnabled = true,
                retentionDays = 7
            )
        )

    val isOnline: StateFlow<Boolean> = networkMonitor.isOnline
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5000), true)

    val statistics: StateFlow<QueueStatistics> = allMessages.map { list ->
        val total = list.size
        val sent = list.count { it.status == QueueStatus.SENT }
        val failed = list.count { it.status == QueueStatus.FAILED }
        val pending = list.count { it.status == QueueStatus.PENDING || it.status == QueueStatus.IN_FLIGHT }

        val rate = if (sent + failed > 0) ((sent.toDouble() / (sent + failed)) * 100).toInt() else 100

        var sumEtb = 0.0
        var latestSentTime: Long? = null

        for (item in list) {
            if (item.sentTimestamp != null && (latestSentTime == null || item.sentTimestamp > latestSentTime)) {
                latestSentTime = item.sentTimestamp
            }
            if (item.status == QueueStatus.SENT) {
                try {
                    val parsed = gson.fromJson(item.parsedJson, ParsedTransaction::class.java)
                    if (parsed.amount != null) {
                        sumEtb += parsed.amount
                    }
                } catch (e: Exception) {
                    // Ignore parsing error for stats calculation
                }
            }
        }

        QueueStatistics(
            totalCaptured = total,
            pendingCount = pending,
            sentCount = sent,
            failedCount = failed,
            successRatePercent = rate,
            totalProcessedEtb = sumEtb,
            lastDispatchedTime = latestSentTime
        )
    }.stateIn(viewModelScope, SharingStarted.WhileSubscribed(5000), QueueStatistics())

    private val _testState = MutableStateFlow<TestConnectionState>(TestConnectionState.Idle)
    val testState: StateFlow<TestConnectionState> = _testState.asStateFlow()

    fun triggerSync() {
        WorkScheduler.enqueueImmediate(getApplication())
    }

    fun retryAllFailed() {
        viewModelScope.launch {
            dao.retryAllFailed()
            WorkScheduler.enqueueImmediate(getApplication())
        }
    }

    fun retryMessage(id: String) {
        viewModelScope.launch {
            dao.retryMessage(id)
            WorkScheduler.enqueueImmediate(getApplication())
        }
    }

    fun deleteMessage(id: String) {
        viewModelScope.launch {
            dao.deleteById(id)
        }
    }

    fun clearSent() {
        viewModelScope.launch {
            dao.clearSent()
        }
    }

    fun saveSettings(newSettings: ForwarderSettings) {
        viewModelScope.launch {
            prefs.saveSettings(newSettings)
        }
    }

    fun generateNewKey() {
        viewModelScope.launch {
            prefs.generateAndSaveNewKey()
        }
    }

    fun toggleEnabled(enabled: Boolean) {
        viewModelScope.launch {
            prefs.toggleEnabled(enabled)
            if (enabled) {
                WorkScheduler.enqueueImmediate(getApplication())
            }
        }
    }

    fun testConnection(settingsToTest: ForwarderSettings) {
        viewModelScope.launch {
            _testState.value = TestConnectionState.Testing
            when (val result = webhookSender.testConnection(settingsToTest)) {
                is SendResult.Success -> {
                    _testState.value = TestConnectionState.Success(
                        "Success! Server responded with HTTP ${result.httpCode}"
                    )
                }
                is SendResult.ServerError -> {
                    _testState.value = TestConnectionState.Error(
                        "Server error (${result.httpCode}): ${result.message}"
                    )
                }
                is SendResult.ClientError -> {
                    _testState.value = TestConnectionState.Error(
                        "Client error (${result.httpCode}): ${result.message}"
                    )
                }
                is SendResult.NetworkError -> {
                    _testState.value = TestConnectionState.Error(
                        "Connection failed: ${result.message}"
                    )
                }
            }
        }
    }

    fun resetTestState() {
        _testState.value = TestConnectionState.Idle
    }

    fun simulateIncomingSms(sender: String, body: String) {
        viewModelScope.launch {
            val currentSettings = prefs.getSettings()
            val engine = EngineRegistry.getEngine(currentSettings.activeEngineId, currentSettings.customRegexRules)

            val input = SmsInput(sender = sender, body = body)
            val parseResult = engine.parse(input)
            val parsedJson = gson.toJson(parseResult.transaction)

            val entity = QueuedMessageEntity(
                id = UUID.randomUUID().toString(),
                originatingAddress = sender,
                rawBody = body,
                parsedJson = parsedJson,
                status = QueueStatus.PENDING,
                retryCount = 0,
                receivedTimestamp = System.currentTimeMillis()
            )

            dao.insert(entity)
            WorkScheduler.enqueueImmediate(getApplication())
        }
    }
}
