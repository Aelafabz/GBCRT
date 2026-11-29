package com.telebirr.forwarder.data.network

import com.google.gson.Gson
import com.telebirr.forwarder.data.local.ForwarderSettings
import com.telebirr.forwarder.data.model.WebhookPayload
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.concurrent.TimeUnit

sealed class SendResult {
    data class Success(val httpCode: Int, val body: String) : SendResult()
    data class ServerError(val httpCode: Int, val message: String) : SendResult() // 5xx, retryable
    data class ClientError(val httpCode: Int, val message: String) : SendResult() // 4xx
    data class NetworkError(val message: String, val isOffline: Boolean) : SendResult()
}

class WebhookSender {

    private val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(20, TimeUnit.SECONDS)
        .writeTimeout(20, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()

    private val gson = Gson()
    private val jsonMediaType = "application/json; charset=utf-8".toMediaType()

    suspend fun sendPayload(payload: WebhookPayload, settings: ForwarderSettings): SendResult {
        return withContext(Dispatchers.IO) {
            val jsonString = gson.toJson(payload)
            sendJson(settings.webhookUrl, jsonString, settings.authToken, settings.customHeaderKey, settings.customHeaderValue)
        }
    }

    suspend fun testConnection(settings: ForwarderSettings): SendResult {
        return withContext(Dispatchers.IO) {
            val testJson = """{"event":"ping_test","timestamp":${System.currentTimeMillis()},"app":"TelebirrForwarder"}"""
            sendJson(settings.webhookUrl, testJson, settings.authToken, settings.customHeaderKey, settings.customHeaderValue)
        }
    }

    private fun sendJson(
        url: String,
        jsonBody: String,
        authToken: String,
        customHeaderKey: String,
        customHeaderVal: String
    ): SendResult {
        if (url.isBlank() || (!url.startsWith("http://") && !url.startsWith("https://"))) {
            return SendResult.ClientError(400, "Invalid URL schema: must start with http:// or https://")
        }

        val requestBuilder = Request.Builder()
            .url(url)
            .post(jsonBody.toRequestBody(jsonMediaType))
            .addHeader("User-Agent", "TelebirrForwarder-Android/1.0")

        if (authToken.isNotBlank()) {
            requestBuilder.addHeader("Authorization", if (authToken.startsWith("Bearer ", ignoreCase = true)) authToken else "Bearer $authToken")
        }

        if (customHeaderKey.isNotBlank() && customHeaderVal.isNotBlank()) {
            requestBuilder.addHeader(customHeaderKey, customHeaderVal)
        }

        val request = requestBuilder.build()

        return try {
            client.newCall(request).execute().use { response ->
                val body = response.body?.string() ?: ""
                when {
                    response.isSuccessful -> SendResult.Success(response.code, body)
                    response.code in 500..599 || response.code == 429 -> {
                        SendResult.ServerError(response.code, "Server Error (${response.code}): $body")
                    }
                    else -> {
                        SendResult.ClientError(response.code, "Client Error (${response.code}): $body")
                    }
                }
            }
        } catch (e: IOException) {
            val msg = e.localizedMessage ?: e.message ?: "Network connection failed"
            val isOffline = msg.contains("failed to connect", ignoreCase = true) ||
                    msg.contains("unable to resolve host", ignoreCase = true) ||
                    msg.contains("network is unreachable", ignoreCase = true) ||
                    msg.contains("timeout", ignoreCase = true)
            SendResult.NetworkError(msg, isOffline)
        } catch (e: Exception) {
            SendResult.NetworkError(e.localizedMessage ?: "Unexpected error", false)
        }
    }
}
