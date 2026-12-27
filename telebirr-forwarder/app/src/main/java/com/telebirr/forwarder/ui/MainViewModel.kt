package com.telebirr.forwarder.ui

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.google.gson.Gson
import com.telebirr.forwarder.data.crypto.SecurityUtils
import com.telebirr.forwarder.data.engine.CustomRegexRules
import com.telebirr.forwarder.data.engine.EngineRegistry
import com.telebirr.forwarder.data.engine.SmsInput
import com.telebirr.forwarder.data.local.AppDatabase
import com.telebirr.forwarder.data.local.ForwarderSettings
import com.telebirr.forwarder.data.local.PreferencesManager
import com.telebirr.forwarder.data.model.ComplaintItem
import com.telebirr.forwarder.data.model.ParsedTransaction
import com.telebirr.forwarder.data.model.QueueStatus
import com.telebirr.forwarder.data.model.QueuedMessageEntity
import com.telebirr.forwarder.data.network.SendResult
import com.telebirr.forwarder.data.network.WebhookSender
import com.telebirr.forwarder.service.AppRuntimeState
import com.telebirr.forwarder.service.ForwarderForegroundService
import com.telebirr.forwarder.service.HostAlarmManager
import com.telebirr.forwarder.service.HostHealthState
import com.telebirr.forwarder.service.PrivateChannelSyncService
import com.telebirr.forwarder.service.UrlSyncResult
import com.telebirr.forwarder.worker.WorkScheduler
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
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

data class ComplaintsUiState(
    val isLoading: Boolean = false,
    val complaints: List<ComplaintItem> = emptyList(),
    val openCount: Int = 0,
    val error: String? = null,
    val actionMessage: String? = null
)

class MainViewModel(application: Application) : AndroidViewModel(application) {

    private val db = AppDatabase.getDatabase(application)
    private val dao = db.queuedMessageDao()
    private val prefs = PreferencesManager(application)
    private val webhookSender = WebhookSender()
    private val channelSync = PrivateChannelSyncService()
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
                encryptionKey = "",
                isEnabled = true,
                retentionDays = 7
            )
        )

    val isOnline: StateFlow<Boolean> = networkMonitor.isOnline
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5000), true)

    val hostHealth: StateFlow<HostHealthState> = AppRuntimeState.hostHealth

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
                } catch (_: Exception) {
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

    private val _complaintsState = MutableStateFlow(ComplaintsUiState())
    val complaintsState: StateFlow<ComplaintsUiState> = _complaintsState.asStateFlow()

    private val _isLocked = MutableStateFlow(false)
    val isLocked: StateFlow<Boolean> = _isLocked.asStateFlow()

    private val _lockError = MutableStateFlow<String?>(null)
    val lockError: StateFlow<String?> = _lockError.asStateFlow()

    private val _urlSyncStatus = MutableStateFlow<String?>(null)
    val urlSyncStatus: StateFlow<String?> = _urlSyncStatus.asStateFlow()

    init {
        HostAlarmManager.getSilenceUntilMs(application)?.let { until ->
            AppRuntimeState.silenceAlarm(silencedUntilMillis = until)
        }
        viewModelScope.launch {
            val initial = prefs.settingsFlow.first()
            if (initial.isLockEnabled && initial.passwordHash.isNotBlank()) {
                _isLocked.value = true
            }
        }
        refreshComplaints()
    }

    fun onAppBackgrounded() {
        val current = settings.value
        if (current.isLockEnabled && current.passwordHash.isNotBlank() && current.autoLockOnBackground) {
            _isLocked.value = true
            _lockError.value = null
        }
    }

    fun lockNow() {
        val current = settings.value
        if (current.isLockEnabled && current.passwordHash.isNotBlank()) {
            _isLocked.value = true
            _lockError.value = null
        }
    }

    fun unlockWithPassword(password: String) {
        val current = settings.value
        if (!current.isLockEnabled || current.passwordHash.isBlank()) {
            _isLocked.value = false
            _lockError.value = null
            return
        }
        if (SecurityUtils.verifyPassword(password, current.passwordSalt, current.passwordHash)) {
            _isLocked.value = false
            _lockError.value = null
        } else {
            _lockError.value = "Incorrect password. Please try again."
        }
    }

    fun setAppPassword(password: String, enableLock: Boolean) {
        viewModelScope.launch {
            prefs.setAppPassword(password, enableLock)
        }
    }

    fun setLockEnabled(enabled: Boolean) {
        viewModelScope.launch {
            prefs.setLockEnabled(enabled)
            if (!enabled) {
                _isLocked.value = false
            }
        }
    }

    fun silenceHostAlarm() {
        HostAlarmManager.silenceAlarmManually(getApplication())
    }

    fun syncUrlFromPrivateChannel(settingsOverride: ForwarderSettings? = null) {
        viewModelScope.launch {
            _urlSyncStatus.value = "Checking private channel for updated server URL..."
            val targetSettings = settingsOverride ?: prefs.getSettings()
            when (val res = channelSync.syncWebhookUrl(targetSettings, prefs)) {
                is UrlSyncResult.Updated -> {
                    _urlSyncStatus.value = "Updated URL (${res.source}): ${res.newWebhookUrl}"
                    HostAlarmManager.clearAlarmOnRecovery(getApplication())
                    triggerSync()
                }
                is UrlSyncResult.Unchanged -> {
                    _urlSyncStatus.value = "URL already up to date: ${res.currentUrl}"
                }
                is UrlSyncResult.NotConfigured -> {
                    _urlSyncStatus.value = res.reason
                }
                is UrlSyncResult.Error -> {
                    _urlSyncStatus.value = "URL sync error: ${res.message}"
                }
            }
        }
    }

    fun refreshComplaints(status: String = "all") {
        viewModelScope.launch {
            _complaintsState.value = _complaintsState.value.copy(isLoading = true, error = null)
            val currentSettings = prefs.getSettings()
            val res = webhookSender.fetchComplaints(currentSettings, status)
            res.onSuccess { resp ->
                _complaintsState.value = _complaintsState.value.copy(
                    isLoading = false,
                    complaints = resp.complaints,
                    openCount = resp.openCount,
                    error = null
                )
            }.onFailure { err ->
                _complaintsState.value = _complaintsState.value.copy(
                    isLoading = false,
                    error = err.localizedMessage ?: "Failed to load complaints"
                )
            }
        }
    }

    fun resolveComplaint(
        complaintId: String,
        action: String,
        transactionId: String?,
        resolutionNotes: String?
    ) {
        viewModelScope.launch {
            _complaintsState.value = _complaintsState.value.copy(isLoading = true, actionMessage = null, error = null)
            val currentSettings = prefs.getSettings()
            val res = webhookSender.resolveComplaint(
                settings = currentSettings,
                complaintId = complaintId,
                action = action,
                transactionId = transactionId,
                resolutionNotes = resolutionNotes
            )
            res.onSuccess { resp ->
                _complaintsState.value = _complaintsState.value.copy(
                    isLoading = false,
                    actionMessage = resp.message
                )
                refreshComplaints()
            }.onFailure { err ->
                _complaintsState.value = _complaintsState.value.copy(
                    isLoading = false,
                    error = err.localizedMessage ?: "Failed to resolve complaint"
                )
            }
        }
    }

    fun clearComplaintActionMessage() {
        _complaintsState.value = _complaintsState.value.copy(actionMessage = null)
    }

    fun triggerSync() {
        WorkScheduler.enqueueImmediate(getApplication())
        ForwarderForegroundService.triggerImmediateSync(getApplication())
    }

    fun retryAllFailed() {
        viewModelScope.launch {
            dao.retryAllFailed()
            triggerSync()
        }
    }

    fun retryMessage(id: String) {
        viewModelScope.launch {
            dao.retryMessage(id)
            triggerSync()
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
                triggerSync()
            }
        }
    }

    fun testConnection(settingsToTest: ForwarderSettings) {
        viewModelScope.launch {
            _testState.value = TestConnectionState.Testing
            when (val result = webhookSender.testConnection(settingsToTest)) {
                is SendResult.Success -> {
                    HostAlarmManager.clearAlarmOnRecovery(getApplication())
                    AppRuntimeState.markServerReachable()
                    _testState.value = TestConnectionState.Success(
                        "Success! Server responded with HTTP ${result.httpCode}"
                    )
                }
                is SendResult.ServerError -> {
                    if (WebhookSender.isHostUnreachableResult(result) && settingsToTest.isHostAlarmEnabled) {
                        HostAlarmManager.triggerAlarm(getApplication(), result.message)
                    }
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
                    if (settingsToTest.isHostAlarmEnabled) {
                        HostAlarmManager.triggerAlarm(getApplication(), result.message)
                    }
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
            triggerSync()
        }
    }
}
