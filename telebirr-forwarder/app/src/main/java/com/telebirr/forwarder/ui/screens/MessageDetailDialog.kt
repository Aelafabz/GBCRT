package com.telebirr.forwarder.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.google.gson.GsonBuilder
import com.telebirr.forwarder.data.model.ParsedTransaction
import com.telebirr.forwarder.data.model.QueueStatus
import com.telebirr.forwarder.data.model.QueuedMessageEntity
import com.telebirr.forwarder.data.model.WebhookPayload
import com.telebirr.forwarder.ui.theme.*
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

@Composable
fun MessageDetailDialog(
    message: QueuedMessageEntity,
    onDismiss: () -> Unit,
    onRetry: (String) -> Unit,
    onDelete: (String) -> Unit
) {
    val prettyGson = remember { GsonBuilder().setPrettyPrinting().create() }
    val parsed = remember(message.parsedJson) {
        try {
            prettyGson.fromJson(message.parsedJson, ParsedTransaction::class.java)
        } catch (e: Exception) {
            ParsedTransaction()
        }
    }

    val payloadJson = remember(message) {
        try {
            val payload = WebhookPayload.createPlain(message, parsed)
            prettyGson.toJson(payload)
        } catch (e: Exception) {
            "{}"
        }
    }

    val dateFormat = remember { SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.getDefault()) }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Card(
            shape = RoundedCornerShape(16.dp),
            colors = CardDefaults.cardColors(containerColor = TelebirrSurface),
            modifier = Modifier
                .fillMaxWidth(0.95f)
                .fillMaxHeight(0.85f)
                .padding(8.dp)
        ) {
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(16.dp)
            ) {
                // Header
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column {
                        Text(
                            text = "Message Inspection",
                            color = Color.White,
                            fontWeight = FontWeight.Bold,
                            fontSize = 18.sp
                        )
                        Text(
                            text = "Queue ID: ${message.id.take(8)}...",
                            color = TextSecondary,
                            fontSize = 12.sp
                        )
                    }
                    IconButton(onClick = onDismiss) {
                        Icon(Icons.Default.Close, contentDescription = "Close", tint = TextSecondary)
                    }
                }

                Divider(color = BorderColor, modifier = Modifier.padding(vertical = 10.dp))

                // Scrollable Content
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(14.dp)
                ) {
                    // Status Overview
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text("Queue Status:", color = TextSecondary, fontSize = 13.sp)
                        StatusBadge(status = message.status, retryCount = message.retryCount)
                    }

                    if (message.httpStatusCode != null) {
                        DetailRow("HTTP Response", "${message.httpStatusCode}")
                    }

                    DetailRow("Received At", dateFormat.format(Date(message.receivedTimestamp)))

                    if (message.lastAttemptTimestamp != null) {
                        DetailRow("Last Attempt", dateFormat.format(Date(message.lastAttemptTimestamp)))
                    }

                    if (message.sentTimestamp != null) {
                        DetailRow("Delivered At", dateFormat.format(Date(message.sentTimestamp)))
                    }

                    if (!message.lastError.isNullOrBlank()) {
                        Card(
                            colors = CardDefaults.cardColors(containerColor = StatusFailed.copy(alpha = 0.15f)),
                            shape = RoundedCornerShape(8.dp),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Column(modifier = Modifier.padding(10.dp)) {
                                Text("Last Error:", color = StatusFailed, fontWeight = FontWeight.Bold, fontSize = 12.sp)
                                Spacer(modifier = Modifier.height(2.dp))
                                Text(message.lastError, color = StatusFailed, fontSize = 12.sp)
                            }
                        }
                    }

                    // Parsed Summary
                    if (parsed.isParsed) {
                        Text("Extracted Transaction Details", color = Color.White, fontWeight = FontWeight.Bold, fontSize = 14.sp)
                        if (parsed.amount != null) DetailRow("Amount", "ETB %,.2f".format(parsed.amount))
                        if (parsed.transactionId != null) DetailRow("Transaction ID", parsed.transactionId)
                        if (parsed.payerOrSender != null) DetailRow("Payer / Sender", parsed.payerOrSender)
                        if (parsed.senderPhone != null) DetailRow("Sender Phone", parsed.senderPhone)
                        if (parsed.recipient != null) DetailRow("Recipient", parsed.recipient)
                        if (parsed.balance != null) DetailRow("Remaining Balance", "ETB %,.2f".format(parsed.balance))
                        if (parsed.transactionDate != null) DetailRow("Txn Date", parsed.transactionDate)
                    }

                    // Raw SMS Text
                    Text("Raw SMS Message", color = Color.White, fontWeight = FontWeight.Bold, fontSize = 14.sp)
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(8.dp))
                            .background(TelebirrDark)
                            .padding(10.dp)
                    ) {
                        Text(
                            text = message.rawBody,
                            color = TextPrimary,
                            fontSize = 12.sp,
                            lineHeight = 18.sp
                        )
                    }

                    // Formatted Forwarding Payload JSON
                    Text("Forwarded JSON Webhook Payload", color = Color.White, fontWeight = FontWeight.Bold, fontSize = 14.sp)
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(8.dp))
                            .background(TelebirrDark)
                            .padding(10.dp)
                            .horizontalScroll(rememberScrollState())
                    ) {
                        Text(
                            text = payloadJson,
                            color = Color(0xFF6EE7B7),
                            fontFamily = FontFamily.Monospace,
                            fontSize = 11.sp
                        )
                    }
                }

                Divider(color = BorderColor, modifier = Modifier.padding(vertical = 10.dp))

                // Action Buttons
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    OutlinedButton(
                        onClick = {
                            onDelete(message.id)
                            onDismiss()
                        },
                        colors = ButtonDefaults.outlinedButtonColors(contentColor = StatusFailed),
                        shape = RoundedCornerShape(8.dp)
                    ) {
                        Icon(Icons.Default.Delete, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(modifier = Modifier.width(4.dp))
                        Text("Delete")
                    }

                    if (message.status != QueueStatus.SENT) {
                        Button(
                            onClick = {
                                onRetry(message.id)
                                onDismiss()
                            },
                            colors = ButtonDefaults.buttonColors(containerColor = TelebirrPrimary),
                            shape = RoundedCornerShape(8.dp)
                        ) {
                            Icon(Icons.Default.Refresh, contentDescription = null, modifier = Modifier.size(16.dp))
                            Spacer(modifier = Modifier.width(4.dp))
                            Text("Retry Sending")
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun DetailRow(label: String, value: String) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Text(label, color = TextSecondary, fontSize = 13.sp)
        Text(value, color = TextPrimary, fontWeight = FontWeight.Medium, fontSize = 13.sp)
    }
}
