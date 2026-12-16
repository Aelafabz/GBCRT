package com.telebirr.forwarder.data.local

import android.content.Context
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.telebirr.forwarder.data.crypto.CryptoManager
import com.telebirr.forwarder.data.crypto.SecurityUtils
import com.telebirr.forwarder.data.engine.CustomRegexRules
import com.telebirr.forwarder.data.engine.EngineRegistry
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map

private val Context.dataStore by preferencesDataStore(name = "telebirr_forwarder_prefs")

data class ForwarderSettings(
    val webhookUrl: String,
    val authToken: String,
    val customHeaderKey: String,
    val customHeaderValue: String,
    val includedNumbers: String,
    val excludedNumbers: String,
    val activeEngineId: String,
    val customRegexRules: CustomRegexRules,
    val isEncryptionEnabled: Boolean,
    val encryptionKey: String,
    val isEnabled: Boolean,
    val retentionDays: Int,
    // Alarm & Private URL Channel Sync (f.2, f.3)
    val isHostAlarmEnabled: Boolean = true,
    val isAutoUrlSyncEnabled: Boolean = true,
    val privateChannelBotToken: String = "",
    val privateChannelId: String = "",
    val privateFeedUrl: String = "",
    // App Password Lock (f.4)
    val isLockEnabled: Boolean = false,
    val autoLockOnBackground: Boolean = true,
    val passwordHash: String = "",
    val passwordSalt: String = "",
    val urlSyncKey: String = ""
)

class PreferencesManager(private val context: Context) {

    companion object {
        val KEY_WEBHOOK_URL = stringPreferencesKey("webhook_url")
        val KEY_AUTH_TOKEN = stringPreferencesKey("auth_token")
        val KEY_CUSTOM_HEADER_KEY = stringPreferencesKey("custom_header_key")
        val KEY_CUSTOM_HEADER_VAL = stringPreferencesKey("custom_header_val")
        val KEY_INCLUDED_NUMBERS = stringPreferencesKey("included_numbers")
        val KEY_EXCLUDED_NUMBERS = stringPreferencesKey("excluded_numbers")
        val KEY_ACTIVE_ENGINE_ID = stringPreferencesKey("active_engine_id")

        val KEY_REGEX_TXN = stringPreferencesKey("regex_txn")
        val KEY_REGEX_AMOUNT = stringPreferencesKey("regex_amount")
        val KEY_REGEX_BALANCE = stringPreferencesKey("regex_balance")
        val KEY_REGEX_COUNTERPARTY = stringPreferencesKey("regex_counterparty")
        val KEY_REGEX_DATE = stringPreferencesKey("regex_date")

        val KEY_IS_ENCRYPTED = booleanPreferencesKey("is_encrypted")
        val KEY_ENCRYPTION_KEY = stringPreferencesKey("encryption_key")

        val KEY_IS_ENABLED = booleanPreferencesKey("is_enabled")
        val KEY_RETENTION_DAYS = intPreferencesKey("retention_days")

        val KEY_HOST_ALARM_ENABLED = booleanPreferencesKey("host_alarm_enabled")
        val KEY_AUTO_URL_SYNC_ENABLED = booleanPreferencesKey("auto_url_sync_enabled")
        val KEY_PRIVATE_CHANNEL_BOT_TOKEN = stringPreferencesKey("private_channel_bot_token")
        val KEY_PRIVATE_CHANNEL_ID = stringPreferencesKey("private_channel_id")
        val KEY_PRIVATE_FEED_URL = stringPreferencesKey("private_feed_url")
        val KEY_URL_SYNC_KEY = stringPreferencesKey("url_sync_key")
        val KEY_URL_ISSUED_AT = stringPreferencesKey("url_issued_at")

        val KEY_LOCK_ENABLED = booleanPreferencesKey("lock_enabled")
        val KEY_AUTO_LOCK_BG = booleanPreferencesKey("auto_lock_on_background")
        val KEY_PASSWORD_HASH = stringPreferencesKey("password_hash")
        val KEY_PASSWORD_SALT = stringPreferencesKey("password_salt")

        const val DEFAULT_WEBHOOK_URL = "http://10.0.2.2:8000/api/telebirr/webhook"
        const val DEFAULT_INCLUDED = "telebirr, 127"
        const val DEFAULT_EXCLUDED = ""
    }

    val settingsFlow: Flow<ForwarderSettings> = context.dataStore.data.map { prefs ->
        val defaultRules = CustomRegexRules()
        val rules = CustomRegexRules(
            txnIdPattern = prefs[KEY_REGEX_TXN] ?: defaultRules.txnIdPattern,
            amountPattern = prefs[KEY_REGEX_AMOUNT] ?: defaultRules.amountPattern,
            balancePattern = prefs[KEY_REGEX_BALANCE] ?: defaultRules.balancePattern,
            counterpartyPattern = prefs[KEY_REGEX_COUNTERPARTY] ?: defaultRules.counterpartyPattern,
            datePattern = prefs[KEY_REGEX_DATE] ?: defaultRules.datePattern
        )

        val storedKey = prefs[KEY_ENCRYPTION_KEY] ?: ""

        ForwarderSettings(
            webhookUrl = prefs[KEY_WEBHOOK_URL] ?: DEFAULT_WEBHOOK_URL,
            authToken = prefs[KEY_AUTH_TOKEN] ?: "",
            customHeaderKey = prefs[KEY_CUSTOM_HEADER_KEY] ?: "X-API-KEY",
            customHeaderValue = prefs[KEY_CUSTOM_HEADER_VAL] ?: "",
            includedNumbers = prefs[KEY_INCLUDED_NUMBERS] ?: DEFAULT_INCLUDED,
            excludedNumbers = prefs[KEY_EXCLUDED_NUMBERS] ?: DEFAULT_EXCLUDED,
            activeEngineId = prefs[KEY_ACTIVE_ENGINE_ID] ?: EngineRegistry.ENGINE_TELEBIRR_STANDARD,
            customRegexRules = rules,
            isEncryptionEnabled = prefs[KEY_IS_ENCRYPTED] ?: true,
            encryptionKey = storedKey,
            isEnabled = prefs[KEY_IS_ENABLED] ?: true,
            retentionDays = prefs[KEY_RETENTION_DAYS] ?: 7,
            isHostAlarmEnabled = prefs[KEY_HOST_ALARM_ENABLED] ?: true,
            isAutoUrlSyncEnabled = prefs[KEY_AUTO_URL_SYNC_ENABLED] ?: true,
            privateChannelBotToken = prefs[KEY_PRIVATE_CHANNEL_BOT_TOKEN] ?: "",
            privateChannelId = prefs[KEY_PRIVATE_CHANNEL_ID] ?: "",
            privateFeedUrl = prefs[KEY_PRIVATE_FEED_URL] ?: "",
            isLockEnabled = prefs[KEY_LOCK_ENABLED] ?: false,
            autoLockOnBackground = prefs[KEY_AUTO_LOCK_BG] ?: true,
            passwordHash = prefs[KEY_PASSWORD_HASH] ?: "",
            passwordSalt = prefs[KEY_PASSWORD_SALT] ?: "",
            urlSyncKey = prefs[KEY_URL_SYNC_KEY] ?: ""
        )
    }

    suspend fun getSettings(): ForwarderSettings = settingsFlow.first()

    suspend fun saveSettings(settings: ForwarderSettings) {
        context.dataStore.edit { prefs ->
            prefs[KEY_WEBHOOK_URL] = settings.webhookUrl.trim()
            prefs[KEY_AUTH_TOKEN] = settings.authToken.trim()
            prefs[KEY_CUSTOM_HEADER_KEY] = settings.customHeaderKey.trim()
            prefs[KEY_CUSTOM_HEADER_VAL] = settings.customHeaderValue.trim()
            prefs[KEY_INCLUDED_NUMBERS] = settings.includedNumbers.trim()
            prefs[KEY_EXCLUDED_NUMBERS] = settings.excludedNumbers.trim()
            prefs[KEY_ACTIVE_ENGINE_ID] = settings.activeEngineId
            prefs[KEY_REGEX_TXN] = settings.customRegexRules.txnIdPattern
            prefs[KEY_REGEX_AMOUNT] = settings.customRegexRules.amountPattern
            prefs[KEY_REGEX_BALANCE] = settings.customRegexRules.balancePattern
            prefs[KEY_REGEX_COUNTERPARTY] = settings.customRegexRules.counterpartyPattern
            prefs[KEY_REGEX_DATE] = settings.customRegexRules.datePattern
            prefs[KEY_IS_ENCRYPTED] = settings.isEncryptionEnabled
            prefs[KEY_ENCRYPTION_KEY] = settings.encryptionKey.trim()
            prefs[KEY_IS_ENABLED] = settings.isEnabled
            prefs[KEY_RETENTION_DAYS] = settings.retentionDays
            prefs[KEY_HOST_ALARM_ENABLED] = settings.isHostAlarmEnabled
            prefs[KEY_AUTO_URL_SYNC_ENABLED] = settings.isAutoUrlSyncEnabled
            prefs[KEY_PRIVATE_CHANNEL_BOT_TOKEN] = settings.privateChannelBotToken.trim()
            prefs[KEY_PRIVATE_CHANNEL_ID] = settings.privateChannelId.trim()
            prefs[KEY_PRIVATE_FEED_URL] = settings.privateFeedUrl.trim()
            prefs[KEY_URL_SYNC_KEY] = settings.urlSyncKey.trim()
            prefs[KEY_LOCK_ENABLED] = settings.isLockEnabled
            prefs[KEY_AUTO_LOCK_BG] = settings.autoLockOnBackground
        }
    }

    /** Saves a synced URL unless it is older than one already accepted (replay). */
    suspend fun acceptUrl(url: String, issuedAt: String): Boolean {
        var accepted = false
        context.dataStore.edit { prefs ->
            if (issuedAt >= (prefs[KEY_URL_ISSUED_AT] ?: "")) {
                prefs[KEY_WEBHOOK_URL] = url.trim()
                prefs[KEY_URL_ISSUED_AT] = issuedAt
                accepted = true
            }
        }
        return accepted
    }

    suspend fun updateWebhookUrl(newUrl: String) {
        context.dataStore.edit { prefs ->
            prefs[KEY_WEBHOOK_URL] = newUrl.trim()
        }
    }

    suspend fun setAppPassword(newPassword: String, enableLock: Boolean = true) {
        val salt = SecurityUtils.generateSalt()
        val hash = SecurityUtils.hashPassword(newPassword, salt)
        context.dataStore.edit { prefs ->
            prefs[KEY_PASSWORD_SALT] = salt
            prefs[KEY_PASSWORD_HASH] = hash
            prefs[KEY_LOCK_ENABLED] = enableLock
        }
    }

    suspend fun setLockEnabled(enabled: Boolean) {
        context.dataStore.edit { prefs ->
            prefs[KEY_LOCK_ENABLED] = enabled
        }
    }

    suspend fun generateAndSaveNewKey(): String {
        val newKey = CryptoManager.generateKeyBase64()
        context.dataStore.edit { prefs ->
            prefs[KEY_ENCRYPTION_KEY] = newKey
        }
        return newKey
    }

    suspend fun toggleEnabled(enabled: Boolean) {
        context.dataStore.edit { prefs ->
            prefs[KEY_IS_ENABLED] = enabled
        }
    }
}
