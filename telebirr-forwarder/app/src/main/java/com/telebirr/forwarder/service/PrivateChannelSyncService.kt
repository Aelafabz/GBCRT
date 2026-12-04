package com.telebirr.forwarder.service

import android.util.Log
import com.google.gson.Gson
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.telebirr.forwarder.data.crypto.CryptoManager
import com.telebirr.forwarder.data.crypto.EncryptedEnvelope
import com.telebirr.forwarder.data.local.ForwarderSettings
import com.telebirr.forwarder.data.local.PreferencesManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.util.concurrent.TimeUnit

sealed class UrlSyncResult {
    data class Updated(val newWebhookUrl: String, val source: String) : UrlSyncResult()
    data class Unchanged(val currentUrl: String) : UrlSyncResult()
    data class NotConfigured(val reason: String) : UrlSyncResult()
    data class Error(val message: String) : UrlSyncResult()
}

class PrivateChannelSyncService {

    private val tag = "PrivateChannelSync"
    private val gson = Gson()
    private val client = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .build()

    suspend fun syncWebhookUrl(
        settings: ForwarderSettings,
        prefs: PreferencesManager
    ): UrlSyncResult = withContext(Dispatchers.IO) {
        // 1. Try Telegram Private Channel (getChat -> pinned_message)
        if (settings.privateChannelBotToken.isNotBlank() && settings.privateChannelId.isNotBlank()) {
            val tgResult = fetchFromTelegramPrivateChannel(settings)
            if (tgResult is UrlSyncResult.Updated) {
                if (tgResult.newWebhookUrl != settings.webhookUrl) {
                    prefs.updateWebhookUrl(tgResult.newWebhookUrl)
                    AppRuntimeState.setLastSyncMessage("URL synced from Telegram private channel: ${tgResult.newWebhookUrl}")
                    return@withContext tgResult
                }
                return@withContext UrlSyncResult.Unchanged(tgResult.newWebhookUrl)
            }
            if (settings.privateFeedUrl.isBlank()) {
                return@withContext tgResult
            }
        }

        // 2. Fallback: Try Custom Private Feed URL (e.g. ntfy/Gist/static JSON)
        if (settings.privateFeedUrl.isNotBlank()) {
            val feedResult = fetchFromCustomFeed(settings)
            if (feedResult is UrlSyncResult.Updated) {
                if (feedResult.newWebhookUrl != settings.webhookUrl) {
                    prefs.updateWebhookUrl(feedResult.newWebhookUrl)
                    AppRuntimeState.setLastSyncMessage("URL synced from private feed: ${feedResult.newWebhookUrl}")
                    return@withContext feedResult
                }
                return@withContext UrlSyncResult.Unchanged(feedResult.newWebhookUrl)
            }
            return@withContext feedResult
        }

        UrlSyncResult.NotConfigured("Private URL channel is not configured in Settings.")
    }

    private fun fetchFromTelegramPrivateChannel(settings: ForwarderSettings): UrlSyncResult {
        val token = settings.privateChannelBotToken.trim()
        val chatId = settings.privateChannelId.trim()
        val url = "https://api.telegram.org/bot$token/getChat?chat_id=$chatId"

        return try {
            val request = Request.Builder().url(url).get().build()
            client.newCall(request).execute().use { resp ->
                val body = resp.body?.string() ?: ""
                if (!resp.isSuccessful) {
                    return UrlSyncResult.Error("Telegram API HTTP ${resp.code}")
                }
                val root = JsonParser.parseString(body).asJsonObject
                if (!root.get("ok").asBoolean) {
                    val desc = root.get("description")?.asString ?: "Telegram getChat error"
                    return UrlSyncResult.Error(desc)
                }
                val resultObj = root.getAsJsonObject("result")
                val pinned = resultObj?.getAsJsonObject("pinned_message")
                    ?: return UrlSyncResult.Error("No pinned URL broadcast found in private channel.")
                val text = pinned.get("text")?.asString
                    ?: return UrlSyncResult.Error("Pinned broadcast message has no text.")

                parseBroadcastText(text, settings.encryptionKey, "Telegram Private Channel")
            }
        } catch (e: Exception) {
            Log.w(tag, "Telegram private channel sync failed: ${e.message}")
            UrlSyncResult.Error(e.localizedMessage ?: "Telegram sync error")
        }
    }

    private fun fetchFromCustomFeed(settings: ForwarderSettings): UrlSyncResult {
        val feedUrl = settings.privateFeedUrl.trim()
        return try {
            val request = Request.Builder().url(feedUrl).get().build()
            client.newCall(request).execute().use { resp ->
                val body = resp.body?.string() ?: ""
                if (!resp.isSuccessful) {
                    return UrlSyncResult.Error("Private feed HTTP ${resp.code}")
                }
                parseBroadcastText(body, settings.encryptionKey, "Private Feed URL")
            }
        } catch (e: Exception) {
            UrlSyncResult.Error(e.localizedMessage ?: "Private feed sync error")
        }
    }

    internal fun parseBroadcastText(rawText: String, encryptionKey: String, source: String): UrlSyncResult {
        val cleaned = rawText.trim()
        val jsonPart = if (cleaned.startsWith("#GIBI_URL_SYNC")) {
            cleaned.substringAfter("\n").trim()
        } else {
            cleaned
        }

        val obj: JsonObject = try {
            JsonParser.parseString(jsonPart).asJsonObject
        } catch (e: Exception) {
            return UrlSyncResult.Error("Invalid broadcast payload JSON")
        }

        val payloadObj: JsonObject = if (obj.has("ciphertext") && obj.has("iv")) {
            val envelope = gson.fromJson(obj, EncryptedEnvelope::class.java)
            val plain = CryptoManager.decrypt(envelope, encryptionKey)
            JsonParser.parseString(plain).asJsonObject
        } else {
            obj
        }

        val webhookUrl = payloadObj.get("webhook_url")?.asString?.trim()
            ?: payloadObj.get("public_base_url")?.asString?.trim()?.trimEnd('/')?.let { "$it/api/telebirr/webhook" }

        if (webhookUrl.isNullOrBlank() || (!webhookUrl.startsWith("http://") && !webhookUrl.startsWith("https://"))) {
            return UrlSyncResult.Error("Broadcast payload did not contain a valid webhook_url")
        }

        return UrlSyncResult.Updated(webhookUrl, source)
    }
}
