package com.telebirr.forwarder.ui.screens

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.google.gson.Gson
import com.telebirr.forwarder.data.model.ParsedTransaction
import com.telebirr.forwarder.data.model.QueueStatus
import com.telebirr.forwarder.data.model.QueuedMessageEntity
import com.telebirr.forwarder.data.model.TransactionType
import com.telebirr.forwarder.ui.MainViewModel
import com.telebirr.forwarder.ui.theme.*
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DashboardScreen(
    viewModel: MainViewModel,
    onNavigateToSettings: () -> Unit,
    onOpenSimulation: () -> Unit,
    onSelectMessage: (QueuedMessageEntity) -> Unit,
    onLockApp: () -> Unit
) {
    val messages by viewModel.allMessages.collectAsState()
    val stats by viewModel.statistics.collectAsState()
    val isOnline by viewModel.isOnline.collectAsState()
    val settings by viewModel.settings.collectAsState()
    val hostHealth by viewModel.hostHealth.collectAsState()
    val urlSyncStatus by viewModel.urlSyncStatus.collectAsState()

    var selectedFilter by remember { mutableStateOf<QueueStatus?>(null) }
    var showStatsDetails by remember { mutableStateOf(false) }

    val filteredMessages = remember(messages, selectedFilter) {
        if (selectedFilter == null) messages
        else messages.filter { it.status == selectedFilter }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = "Telebirr Forwarder",
                            fontWeight = FontWeight.Bold,
                            color = Color.White
                        )
                        Spacer(modifier = Modifier.width(8.dp))
                        Box(
                            modifier = Modifier
                                .size(10.dp)
                                .clip(CircleShape)
                                .background(if (isOnline) StatusSent else StatusFailed)
                        )
                        if (settings.isEncryptionEnabled) {
                            Spacer(modifier = Modifier.width(6.dp))
                            Icon(
                                Icons.Default.Lock,
                                contentDescription = "E2E Encrypted",
                                tint = StatusInFlight,
                                modifier = Modifier.size(15.dp)
                            )
                        }
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = TelebirrDark),
                actions = {
                    IconButton(onClick = onOpenSimulation) {
                        Icon(
                            Icons.Default.AddComment,
                            contentDescription = "Simulate SMS",
                            tint = Color.White
                        )
                    }
                    if (settings.isLockEnabled && settings.passwordHash.isNotBlank()) {
                        IconButton(onClick = onLockApp) {
                            Icon(
                                Icons.Default.Lock,
                                contentDescription = "Lock App",
                                tint = TelebirrSecondary
                            )
                        }
                    }
                    IconButton(onClick = onNavigateToSettings) {
                        Icon(
                            Icons.Default.Settings,
                            contentDescription = "Settings",
                            tint = Color.White
                        )
                    }
                }
            )
        },
        containerColor = TelebirrBackground
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(horizontal = 16.dp)
        ) {
            Spacer(modifier = Modifier.height(8.dp))

            // Host Unreachable Alarm Banner (f.2 & f.3)
            if (!hostHealth.isHostReachable || hostHealth.isAlarmActive) {
                Card(
                    colors = CardDefaults.cardColors(containerColor = Color(0xFF991B1B)),
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(bottom = 10.dp)
                ) {
                    Column(modifier = Modifier.padding(12.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Default.NotificationsActive, contentDescription = null, tint = Color.Yellow)
                            Spacer(modifier = Modifier.width(8.dp))
                            Text(
                                text = if (hostHealth.isAlarmActive) "ALARM: HTTP HOST UNREACHABLE" else "Server Host Unreachable",
                                fontWeight = FontWeight.Bold,
                                color = Color.White,
                                fontSize = 13.sp
                            )
                        }
                        Spacer(modifier = Modifier.height(4.dp))
                        Text(
                            text = hostHealth.alarmReason ?: "Server may have restarted and changed URL.",
                            color = Color.White.copy(alpha = 0.9f),
                            fontSize = 11.sp
                        )
                        val silencedUntil = hostHealth.silencedUntilMillis
                        if (!hostHealth.isAlarmActive && silencedUntil != null && silencedUntil > System.currentTimeMillis()) {
                            val recheckTime = remember(silencedUntil) {
                                SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(silencedUntil))
                            }
                            Spacer(modifier = Modifier.height(4.dp))
                            Text(
                                text = "Alarm silenced — rechecking connection at $recheckTime",
                                color = Color(0xFFFDE68A),
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Medium
                            )
                        }
                        if (!urlSyncStatus.isNullOrBlank()) {
                            Spacer(modifier = Modifier.height(4.dp))
                            Text(urlSyncStatus!!, color = Color(0xFFFDE68A), fontSize = 11.sp)
                        }
                        Spacer(modifier = Modifier.height(8.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(
                                onClick = { viewModel.syncUrlFromPrivateChannel() },
                                colors = ButtonDefaults.buttonColors(containerColor = TelebirrSecondary),
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                shape = RoundedCornerShape(8.dp)
                            ) {
                                Text("Sync URL Now", fontSize = 11.sp, fontWeight = FontWeight.Bold)
                            }
                            if (hostHealth.isAlarmActive) {
                                OutlinedButton(
                                    onClick = { viewModel.silenceHostAlarm() },
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                    shape = RoundedCornerShape(8.dp),
                                    colors = ButtonDefaults.outlinedButtonColors(contentColor = Color.White)
                                ) {
                                    Text("Silence Alarm", fontSize = 11.sp)
                                }
                            }
                        }
                    }
                }
            }

            // Offline Banner
            if (!isOnline) {
                Card(
                    colors = CardDefaults.cardColors(containerColor = Color(0xFF7F1D1D)),
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(bottom = 10.dp)
                ) {
                    Row(
                        modifier = Modifier.padding(12.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Icon(Icons.Default.WifiOff, contentDescription = null, tint = Color.White)
                        Spacer(modifier = Modifier.width(10.dp))
                        Column {
                            Text(
                                "Offline Mode (Printer Queue Buffering)",
                                fontWeight = FontWeight.Bold,
                                color = Color.White,
                                fontSize = 13.sp
                            )
                            Text(
                                "Messages are stored in local Room DB and will dispatch automatically once internet is restored.",
                                color = Color.White.copy(alpha = 0.85f),
                                fontSize = 11.sp
                            )
                        }
                    }
                }
            }

            // Statistics Header Card
            Card(
                shape = RoundedCornerShape(12.dp),
                colors = CardDefaults.cardColors(containerColor = CardBackground),
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { showStatsDetails = !showStatsDetails }
            ) {
                Column(modifier = Modifier.padding(12.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Default.Analytics, contentDescription = null, tint = TelebirrSecondary, modifier = Modifier.size(18.dp))
                            Spacer(modifier = Modifier.width(6.dp))
                            Text(
                                text = "Queue & Delivery Analytics",
                                fontWeight = FontWeight.Bold,
                                color = Color.White,
                                fontSize = 14.sp
                            )
                        }
                        Icon(
                            imageVector = if (showStatsDetails) Icons.Default.ExpandLess else Icons.Default.ExpandMore,
                            contentDescription = null,
                            tint = TextSecondary,
                            modifier = Modifier.size(20.dp)
                        )
                    }

                    Spacer(modifier = Modifier.height(8.dp))

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Column {
                            Text("Total Forwarded", color = TextSecondary, fontSize = 11.sp)
                            Text(
                                "ETB %,.2f".format(stats.totalProcessedEtb),
                                color = StatusSent,
                                fontWeight = FontWeight.Bold,
                                fontSize = 16.sp
                            )
                        }
                        Column(horizontalAlignment = Alignment.CenterHorizontally) {
                            Text("Delivery Rate", color = TextSecondary, fontSize = 11.sp)
                            Text(
                                "${stats.successRatePercent}%",
                                color = if (stats.successRatePercent >= 90) StatusSent else StatusPending,
                                fontWeight = FontWeight.Bold,
                                fontSize = 16.sp
                            )
                        }
                        Column(horizontalAlignment = Alignment.End) {
                            Text("Total Captured", color = TextSecondary, fontSize = 11.sp)
                            Text(
                                "${stats.totalCaptured}",
                                color = Color.White,
                                fontWeight = FontWeight.Bold,
                                fontSize = 16.sp
                            )
                        }
                    }

                    AnimatedVisibility(visible = showStatsDetails) {
                        Column(modifier = Modifier.padding(top = 10.dp)) {
                            Divider(color = BorderColor, modifier = Modifier.padding(vertical = 6.dp))
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween
                            ) {
                                Text("Active Parser Engine:", color = TextSecondary, fontSize = 12.sp)
                                Text(
                                    if (settings.activeEngineId == "dynamic_regex") "Dynamic Custom Regex" else "Telebirr Standard",
                                    color = TelebirrSecondary,
                                    fontWeight = FontWeight.Medium,
                                    fontSize = 12.sp
                                )
                            }
                            Spacer(modifier = Modifier.height(4.dp))
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween
                            ) {
                                Text("Security Protocol:", color = TextSecondary, fontSize = 12.sp)
                                Text(
                                    if (settings.isEncryptionEnabled) "AES-256-GCM Authenticated" else "Plaintext HTTP JSON",
                                    color = if (settings.isEncryptionEnabled) StatusInFlight else TextSecondary,
                                    fontWeight = FontWeight.Medium,
                                    fontSize = 12.sp
                                )
                            }
                        }
                    }
                }
            }

            Spacer(modifier = Modifier.height(10.dp))

            // Queue Status Cards
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                MetricCard(
                    title = "Pending",
                    count = stats.pendingCount,
                    color = StatusPending,
                    icon = Icons.Default.Schedule,
                    modifier = Modifier.weight(1f),
                    isSelected = selectedFilter == QueueStatus.PENDING,
                    onClick = {
                        selectedFilter = if (selectedFilter == QueueStatus.PENDING) null else QueueStatus.PENDING
                    }
                )
                MetricCard(
                    title = "Sent",
                    count = stats.sentCount,
                    color = StatusSent,
                    icon = Icons.Default.CheckCircle,
                    modifier = Modifier.weight(1f),
                    isSelected = selectedFilter == QueueStatus.SENT,
                    onClick = {
                        selectedFilter = if (selectedFilter == QueueStatus.SENT) null else QueueStatus.SENT
                    }
                )
                MetricCard(
                    title = "Failed",
                    count = stats.failedCount,
                    color = StatusFailed,
                    icon = Icons.Default.ErrorOutline,
                    modifier = Modifier.weight(1f),
                    isSelected = selectedFilter == QueueStatus.FAILED,
                    onClick = {
                        selectedFilter = if (selectedFilter == QueueStatus.FAILED) null else QueueStatus.FAILED
                    }
                )
            }

            Spacer(modifier = Modifier.height(10.dp))

            // Queue Action Header
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = if (selectedFilter != null) "${selectedFilter?.name} (${filteredMessages.size})" else "Active Queue (${messages.size})",
                    fontWeight = FontWeight.SemiBold,
                    color = TextPrimary,
                    fontSize = 14.sp
                )

                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    if (stats.failedCount > 0) {
                        OutlinedButton(
                            onClick = { viewModel.retryAllFailed() },
                            shape = RoundedCornerShape(8.dp),
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                            colors = ButtonDefaults.outlinedButtonColors(contentColor = StatusFailed)
                        ) {
                            Icon(Icons.Default.Refresh, contentDescription = null, modifier = Modifier.size(14.dp))
                            Spacer(modifier = Modifier.width(4.dp))
                            Text("Retry Failed", fontSize = 11.sp)
                        }
                    }

                    Button(
                        onClick = { viewModel.triggerSync() },
                        shape = RoundedCornerShape(8.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = TelebirrPrimary),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp)
                    ) {
                        Icon(Icons.Default.Send, contentDescription = null, modifier = Modifier.size(14.dp))
                        Spacer(modifier = Modifier.width(4.dp))
                        Text("Sync Queue", fontSize = 11.sp)
                    }
                }
            }

            Spacer(modifier = Modifier.height(6.dp))

            // Messages Queue List
            if (filteredMessages.isEmpty()) {
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .weight(1f),
                    contentAlignment = Alignment.Center
                ) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Icon(
                            Icons.Default.Inbox,
                            contentDescription = null,
                            tint = TextSecondary,
                            modifier = Modifier.size(48.dp)
                        )
                        Spacer(modifier = Modifier.height(8.dp))
                        Text(
                            text = if (selectedFilter != null) "No ${selectedFilter?.name?.lowercase()} messages" else "Queue is empty",
                            color = TextSecondary,
                            fontSize = 15.sp
                        )
                        Spacer(modifier = Modifier.height(4.dp))
                        Text(
                            text = "Incoming filtered SMS will spool here.",
                            color = TextSecondary.copy(alpha = 0.7f),
                            fontSize = 12.sp
                        )
                        Spacer(modifier = Modifier.height(12.dp))
                        OutlinedButton(onClick = onOpenSimulation) {
                            Text("Simulate SMS Test")
                        }
                    }
                }
            } else {
                LazyColumn(
                    modifier = Modifier
                        .fillMaxWidth()
                        .weight(1f),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                    contentPadding = PaddingValues(vertical = 4.dp)
                ) {
                    items(filteredMessages, key = { it.id }) { message ->
                        MessageQueueCard(
                            entity = message,
                            onClick = { onSelectMessage(message) }
                        )
                    }
                }
            }
        }
    }
}

@Composable
fun MetricCard(
    title: String,
    count: Int,
    color: Color,
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    modifier: Modifier = Modifier,
    isSelected: Boolean = false,
    onClick: () -> Unit
) {
    Card(
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(
            containerColor = if (isSelected) color.copy(alpha = 0.25f) else CardBackground
        ),
        border = if (isSelected) androidx.compose.foundation.BorderStroke(1.5.dp, color) else null,
        modifier = modifier.clickable { onClick() }
    ) {
        Column(
            modifier = Modifier.padding(12.dp),
            horizontalAlignment = Alignment.Start
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
                modifier = Modifier.fillMaxWidth()
            ) {
                Text(
                    text = title,
                    color = TextSecondary,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Medium
                )
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    tint = color,
                    modifier = Modifier.size(16.dp)
                )
            }
            Spacer(modifier = Modifier.height(4.dp))
            Text(
                text = count.toString(),
                color = color,
                fontSize = 22.sp,
                fontWeight = FontWeight.Bold
            )
        }
    }
}

@Composable
fun MessageQueueCard(
    entity: QueuedMessageEntity,
    onClick: () -> Unit
) {
    val gson = remember { Gson() }
    val parsed = remember(entity.parsedJson) {
        try {
            gson.fromJson(entity.parsedJson, ParsedTransaction::class.java)
        } catch (e: Exception) {
            ParsedTransaction()
        }
    }

    val dateFormat = remember { SimpleDateFormat("MMM dd, HH:mm:ss", Locale.getDefault()) }
    val formattedTime = remember(entity.receivedTimestamp) {
        dateFormat.format(Date(entity.receivedTimestamp))
    }

    Card(
        shape = RoundedCornerShape(10.dp),
        colors = CardDefaults.cardColors(containerColor = CardBackground),
        modifier = Modifier
            .fillMaxWidth()
            .clickable { onClick() }
    ) {
        Column(modifier = Modifier.padding(12.dp)) {
            // Header Row: Type & Status Badge
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                // Direction / Type Tag
                val (badgeColor, typeText) = when (parsed.transactionType) {
                    TransactionType.RECEIVED -> Pair(StatusSent, "RECEIVED")
                    TransactionType.SENT -> Pair(TelebirrSecondary, "TRANSFERRED")
                    TransactionType.PAYMENT -> Pair(Color(0xFF818CF8), "PAYMENT")
                    TransactionType.CASH_IN -> Pair(StatusSent, "DEPOSIT")
                    TransactionType.CASH_OUT -> Pair(Color(0xFFF472B6), "WITHDRAWAL")
                    TransactionType.AIRTIME -> Pair(Color(0xFF38BDF8), "AIRTIME")
                    TransactionType.UNKNOWN -> Pair(TextSecondary, entity.originatingAddress.uppercase())
                }

                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(4.dp))
                        .background(badgeColor.copy(alpha = 0.15f))
                        .padding(horizontal = 6.dp, vertical = 2.dp)
                ) {
                    Text(
                        text = typeText,
                        color = badgeColor,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold
                    )
                }

                // Status Badge
                StatusBadge(status = entity.status, retryCount = entity.retryCount)
            }

            Spacer(modifier = Modifier.height(8.dp))

            // Amount & Counterparty Row
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                if (parsed.amount != null) {
                    Text(
                        text = "ETB %,.2f".format(parsed.amount),
                        color = Color.White,
                        fontSize = 18.sp,
                        fontWeight = FontWeight.Bold
                    )
                } else {
                    Text(
                        text = entity.originatingAddress,
                        color = Color.White,
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Bold
                    )
                }

                Text(
                    text = formattedTime,
                    color = TextSecondary,
                    fontSize = 11.sp
                )
            }

            // Counterparty or Transaction ID details
            Spacer(modifier = Modifier.height(4.dp))
            val details = buildString {
                val counterparty = parsed.payerOrSender ?: parsed.recipient ?: parsed.senderPhone ?: parsed.recipientPhone
                if (!counterparty.isNullOrBlank()) {
                    append(counterparty)
                }
                if (!parsed.transactionId.isNullOrBlank()) {
                    if (isNotEmpty()) append(" • ")
                    append("Txn: ${parsed.transactionId}")
                }
            }

            if (details.isNotEmpty()) {
                Text(
                    text = details,
                    color = TextSecondary,
                    fontSize = 13.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }

            // Error notice if failed
            if (entity.status == QueueStatus.FAILED && !entity.lastError.isNullOrBlank()) {
                Spacer(modifier = Modifier.height(6.dp))
                Text(
                    text = "⚠️ ${entity.lastError}",
                    color = StatusFailed,
                    fontSize = 11.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }
        }
    }
}

@Composable
fun StatusBadge(status: QueueStatus, retryCount: Int) {
    val (statusColor, text, icon) = when (status) {
        QueueStatus.PENDING -> Triple(StatusPending, "Queued", Icons.Default.Schedule)
        QueueStatus.IN_FLIGHT -> Triple(StatusInFlight, "Sending...", Icons.Default.Sync)
        QueueStatus.SENT -> Triple(StatusSent, "Sent", Icons.Default.CheckCircle)
        QueueStatus.FAILED -> Triple(
            StatusFailed,
            if (retryCount > 0) "Failed ($retryCount)" else "Failed",
            Icons.Default.ErrorOutline
        )
    }

    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier
            .clip(RoundedCornerShape(4.dp))
            .background(statusColor.copy(alpha = 0.15f))
            .padding(horizontal = 6.dp, vertical = 2.dp)
    ) {
        Icon(
            imageVector = icon,
            contentDescription = null,
            tint = statusColor,
            modifier = Modifier.size(12.dp)
        )
        Spacer(modifier = Modifier.width(4.dp))
        Text(
            text = text,
            color = statusColor,
            fontSize = 11.sp,
            fontWeight = FontWeight.Medium
        )
    }
}
