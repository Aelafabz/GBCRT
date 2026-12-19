package com.telebirr.forwarder.ui.screens

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import android.widget.Toast
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.telebirr.forwarder.data.crypto.CryptoManager
import com.telebirr.forwarder.data.engine.CustomRegexRules
import com.telebirr.forwarder.data.engine.EngineRegistry
import com.telebirr.forwarder.data.local.ForwarderSettings
import com.telebirr.forwarder.ui.MainViewModel
import com.telebirr.forwarder.ui.TestConnectionState
import com.telebirr.forwarder.ui.theme.*

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    viewModel: MainViewModel,
    onNavigateBack: () -> Unit
) {
    val context = LocalContext.current
    val settings by viewModel.settings.collectAsState()
    val testState by viewModel.testState.collectAsState()

    var webhookUrl by remember(settings.webhookUrl) { mutableStateOf(settings.webhookUrl) }
    var authToken by remember(settings.authToken) { mutableStateOf(settings.authToken) }
    var customHeaderKey by remember(settings.customHeaderKey) { mutableStateOf(settings.customHeaderKey) }
    var customHeaderValue by remember(settings.customHeaderValue) { mutableStateOf(settings.customHeaderValue) }

    var includedNumbers by remember(settings.includedNumbers) { mutableStateOf(settings.includedNumbers) }
    var excludedNumbers by remember(settings.excludedNumbers) { mutableStateOf(settings.excludedNumbers) }

    var activeEngineId by remember(settings.activeEngineId) { mutableStateOf(settings.activeEngineId) }

    var txnRegex by remember(settings.customRegexRules.txnIdPattern) { mutableStateOf(settings.customRegexRules.txnIdPattern) }
    var amountRegex by remember(settings.customRegexRules.amountPattern) { mutableStateOf(settings.customRegexRules.amountPattern) }
    var balanceRegex by remember(settings.customRegexRules.balancePattern) { mutableStateOf(settings.customRegexRules.balancePattern) }
    var counterpartyRegex by remember(settings.customRegexRules.counterpartyPattern) { mutableStateOf(settings.customRegexRules.counterpartyPattern) }
    var dateRegex by remember(settings.customRegexRules.datePattern) { mutableStateOf(settings.customRegexRules.datePattern) }

    var isEncryptionEnabled by remember(settings.isEncryptionEnabled) { mutableStateOf(settings.isEncryptionEnabled) }
    var encryptionKey by remember(settings.encryptionKey) { mutableStateOf(settings.encryptionKey) }

    var isEnabled by remember(settings.isEnabled) { mutableStateOf(settings.isEnabled) }
    var retentionDays by remember(settings.retentionDays) { mutableStateOf(settings.retentionDays.toString()) }

    var isHostAlarmEnabled by remember(settings.isHostAlarmEnabled) { mutableStateOf(settings.isHostAlarmEnabled) }
    var isAutoUrlSyncEnabled by remember(settings.isAutoUrlSyncEnabled) { mutableStateOf(settings.isAutoUrlSyncEnabled) }
    var privateChannelBotToken by remember(settings.privateChannelBotToken) { mutableStateOf(settings.privateChannelBotToken) }
    var privateChannelId by remember(settings.privateChannelId) { mutableStateOf(settings.privateChannelId) }
    var privateFeedUrl by remember(settings.privateFeedUrl) { mutableStateOf(settings.privateFeedUrl) }

    var urlSyncKey by remember(settings.urlSyncKey) { mutableStateOf(settings.urlSyncKey) }
    var isLockEnabled by remember(settings.isLockEnabled) { mutableStateOf(settings.isLockEnabled) }
    var autoLockOnBackground by remember(settings.autoLockOnBackground) { mutableStateOf(settings.autoLockOnBackground) }
    var newPasswordInput by remember { mutableStateOf("") }

    val urlSyncStatus by viewModel.urlSyncStatus.collectAsState()

    var hasChanges by remember { mutableStateOf(false) }

    fun checkChanges() {
        hasChanges = true
    }

    DisposableEffect(Unit) {
        onDispose {
            viewModel.resetTestState()
        }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Configuration & Macros", color = Color.White, fontWeight = FontWeight.Bold) },
                navigationIcon = {
                    IconButton(onClick = onNavigateBack) {
                        Icon(
                            Icons.AutoMirrored.Filled.ArrowBack,
                            contentDescription = "Back",
                            tint = Color.White
                        )
                    }
                },
                actions = {
                    if (hasChanges) {
                        Button(
                            onClick = {
                                val rules = CustomRegexRules(
                                    txnIdPattern = txnRegex.trim(),
                                    amountPattern = amountRegex.trim(),
                                    balancePattern = balanceRegex.trim(),
                                    counterpartyPattern = counterpartyRegex.trim(),
                                    datePattern = dateRegex.trim()
                                )
                                val newSettings = ForwarderSettings(
                                    webhookUrl = webhookUrl.trim(),
                                    authToken = authToken.trim(),
                                    customHeaderKey = customHeaderKey.trim(),
                                    customHeaderValue = customHeaderValue.trim(),
                                    includedNumbers = includedNumbers.trim(),
                                    excludedNumbers = excludedNumbers.trim(),
                                    activeEngineId = activeEngineId,
                                    customRegexRules = rules,
                                    isEncryptionEnabled = isEncryptionEnabled,
                                    encryptionKey = encryptionKey.trim(),
                                    isEnabled = isEnabled,
                                    retentionDays = retentionDays.toIntOrNull() ?: 7,
                                    isHostAlarmEnabled = isHostAlarmEnabled,
                                    isAutoUrlSyncEnabled = isAutoUrlSyncEnabled,
                                    privateChannelBotToken = privateChannelBotToken.trim(),
                                    privateChannelId = privateChannelId.trim(),
                                    privateFeedUrl = privateFeedUrl.trim(),
                                    urlSyncKey = urlSyncKey.trim(),
                                    isLockEnabled = isLockEnabled,
                                    autoLockOnBackground = autoLockOnBackground,
                                    passwordHash = settings.passwordHash,
                                    passwordSalt = settings.passwordSalt
                                )
                                viewModel.saveSettings(newSettings)
                                hasChanges = false
                                Toast.makeText(context, "Settings saved successfully", Toast.LENGTH_SHORT).show()
                            },
                            colors = ButtonDefaults.buttonColors(containerColor = TelebirrSecondary),
                            shape = RoundedCornerShape(8.dp),
                            contentPadding = PaddingValues(horizontal = 14.dp, vertical = 4.dp)
                        ) {
                            Text("Save", fontWeight = FontWeight.Bold)
                        }
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = TelebirrDark)
            )
        },
        containerColor = TelebirrBackground
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .verticalScroll(rememberScrollState())
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp)
        ) {
            // Master Toggle
            Card(
                shape = RoundedCornerShape(12.dp),
                colors = CardDefaults.cardColors(containerColor = CardBackground)
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(16.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("Forwarder Status", fontWeight = FontWeight.Bold, color = TextPrimary, fontSize = 16.sp)
                        Text(
                            if (isEnabled) "Active: Intercepting, queuing, & dispatching" else "Paused: New SMS will not be queued",
                            color = if (isEnabled) StatusSent else TextSecondary,
                            fontSize = 12.sp
                        )
                    }
                    Switch(
                        checked = isEnabled,
                        onCheckedChange = {
                            isEnabled = it
                            checkChanges()
                        },
                        colors = SwitchDefaults.colors(
                            checkedThumbColor = Color.White,
                            checkedTrackColor = TelebirrSecondary
                        )
                    )
                }
            }

            // 1. SMS MACRO: SENDER NUMBERS TO INCLUDE / EXCLUDE
            Card(
                shape = RoundedCornerShape(12.dp),
                colors = CardDefaults.cardColors(containerColor = CardBackground)
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Default.FilterAlt, contentDescription = null, tint = TelebirrSecondary)
                        Spacer(modifier = Modifier.width(8.dp))
                        Text("SMS Macro: Number Filters", fontWeight = FontWeight.Bold, color = Color.White, fontSize = 15.sp)
                    }

                    OutlinedTextField(
                        value = includedNumbers,
                        onValueChange = {
                            includedNumbers = it
                            checkChanges()
                        },
                        label = { Text("Numbers/Senders to INCLUDE (comma separated)") },
                        placeholder = { Text("telebirr, 127, +251911...") },
                        modifier = Modifier.fillMaxWidth(),
                        colors = OutlinedTextFieldDefaults.colors(
                            focusedTextColor = TextPrimary,
                            unfocusedTextColor = TextPrimary,
                            focusedBorderColor = TelebirrPrimary,
                            unfocusedBorderColor = BorderColor
                        )
                    )
                    Text("Only SMS originating from these senders/shortcodes will be processed.", color = TextSecondary, fontSize = 11.sp)

                    OutlinedTextField(
                        value = excludedNumbers,
                        onValueChange = {
                            excludedNumbers = it
                            checkChanges()
                        },
                        label = { Text("Numbers/Senders to EXCLUDE (comma separated)") },
                        placeholder = { Text("spam, 8100, promo") },
                        modifier = Modifier.fillMaxWidth(),
                        colors = OutlinedTextFieldDefaults.colors(
                            focusedTextColor = TextPrimary,
                            unfocusedTextColor = TextPrimary,
                            focusedBorderColor = TelebirrPrimary,
                            unfocusedBorderColor = BorderColor
                        )
                    )
                    Text("Exclusion rules take priority over inclusion.", color = TextSecondary, fontSize = 11.sp)
                }
            }

            // 2. ATOMIC REGEX FILTER MODULE SELECTION
            Card(
                shape = RoundedCornerShape(12.dp),
                colors = CardDefaults.cardColors(containerColor = CardBackground)
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Default.Extension, contentDescription = null, tint = TelebirrSecondary)
                        Spacer(modifier = Modifier.width(8.dp))
                        Text("Atomic Regex Engine Module", fontWeight = FontWeight.Bold, color = Color.White, fontSize = 15.sp)
                    }

                    Text(
                        "Swap between built-in Telebirr parsing or a dynamic configurable regex module for format updates or alternative providers.",
                        color = TextSecondary,
                        fontSize = 12.sp
                    )

                    EngineRegistry.listAvailableEngines().forEach { desc ->
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable {
                                    activeEngineId = desc.id
                                    checkChanges()
                                }
                                .padding(vertical = 4.dp)
                        ) {
                            RadioButton(
                                selected = activeEngineId == desc.id,
                                onClick = {
                                    activeEngineId = desc.id
                                    checkChanges()
                                },
                                colors = RadioButtonDefaults.colors(selectedColor = TelebirrSecondary)
                            )
                            Spacer(modifier = Modifier.width(8.dp))
                            Column {
                                Text(desc.name, color = Color.White, fontWeight = FontWeight.SemiBold, fontSize = 13.sp)
                                Text(desc.description, color = TextSecondary, fontSize = 11.sp)
                            }
                        }
                    }

                    // Show custom regex editors when Dynamic Regex Engine is selected
                    AnimatedVisibility(visible = activeEngineId == EngineRegistry.ENGINE_DYNAMIC_REGEX) {
                        Column(
                            modifier = Modifier.padding(top = 8.dp),
                            verticalArrangement = Arrangement.spacedBy(10.dp)
                        ) {
                            Divider(color = BorderColor)
                            Text("Custom Regex Rules (Atomic Module Configuration)", color = TelebirrSecondary, fontWeight = FontWeight.Bold, fontSize = 13.sp)

                            OutlinedTextField(
                                value = txnRegex,
                                onValueChange = { txnRegex = it; checkChanges() },
                                label = { Text("Transaction ID Regex") },
                                modifier = Modifier.fillMaxWidth(),
                                singleLine = true,
                                textStyle = LocalTextStyle.current.copy(fontFamily = FontFamily.Monospace, fontSize = 11.sp),
                                colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)
                            )

                            OutlinedTextField(
                                value = amountRegex,
                                onValueChange = { amountRegex = it; checkChanges() },
                                label = { Text("Amount Regex") },
                                modifier = Modifier.fillMaxWidth(),
                                singleLine = true,
                                textStyle = LocalTextStyle.current.copy(fontFamily = FontFamily.Monospace, fontSize = 11.sp),
                                colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)
                            )

                            OutlinedTextField(
                                value = balanceRegex,
                                onValueChange = { balanceRegex = it; checkChanges() },
                                label = { Text("Balance Regex") },
                                modifier = Modifier.fillMaxWidth(),
                                singleLine = true,
                                textStyle = LocalTextStyle.current.copy(fontFamily = FontFamily.Monospace, fontSize = 11.sp),
                                colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)
                            )

                            OutlinedTextField(
                                value = counterpartyRegex,
                                onValueChange = { counterpartyRegex = it; checkChanges() },
                                label = { Text("Counterparty Regex") },
                                modifier = Modifier.fillMaxWidth(),
                                singleLine = true,
                                textStyle = LocalTextStyle.current.copy(fontFamily = FontFamily.Monospace, fontSize = 11.sp),
                                colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)
                            )

                            OutlinedTextField(
                                value = dateRegex,
                                onValueChange = { dateRegex = it; checkChanges() },
                                label = { Text("Date/Time Regex") },
                                modifier = Modifier.fillMaxWidth(),
                                singleLine = true,
                                textStyle = LocalTextStyle.current.copy(fontFamily = FontFamily.Monospace, fontSize = 11.sp),
                                colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)
                            )
                        }
                    }
                }
            }

            // 3. END-TO-END PAYLOAD ENCRYPTION
            Card(
                shape = RoundedCornerShape(12.dp),
                colors = CardDefaults.cardColors(containerColor = CardBackground)
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Default.Security, contentDescription = null, tint = StatusInFlight)
                            Spacer(modifier = Modifier.width(8.dp))
                            Text("Payload Encryption (AES-256-GCM)", fontWeight = FontWeight.Bold, color = Color.White, fontSize = 15.sp)
                        }
                        Switch(
                            checked = isEncryptionEnabled,
                            onCheckedChange = {
                                isEncryptionEnabled = it
                                checkChanges()
                            },
                            colors = SwitchDefaults.colors(
                                checkedThumbColor = Color.White,
                                checkedTrackColor = StatusInFlight
                            )
                        )
                    }

                    Text(
                        "Payloads are encrypted on-device with AES-256-GCM authenticated encryption before leaving the phone, and decrypted on your server.",
                        color = TextSecondary,
                        fontSize = 12.sp
                    )

                    AnimatedVisibility(visible = isEncryptionEnabled) {
                        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedTextField(
                                value = encryptionKey,
                                onValueChange = { encryptionKey = it; checkChanges() },
                                label = { Text("Secret 256-bit AES Key") },
                                placeholder = { Text("Enter or generate secret key") },
                                modifier = Modifier.fillMaxWidth(),
                                singleLine = true,
                                textStyle = LocalTextStyle.current.copy(fontFamily = FontFamily.Monospace, fontSize = 12.sp),
                                colors = OutlinedTextFieldDefaults.colors(
                                    focusedTextColor = TextPrimary,
                                    unfocusedTextColor = TextPrimary,
                                    focusedBorderColor = StatusInFlight
                                )
                            )

                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(8.dp)
                            ) {
                                OutlinedButton(
                                    onClick = {
                                        encryptionKey = CryptoManager.generateKeyBase64()
                                        checkChanges()
                                    },
                                    modifier = Modifier.weight(1f),
                                    shape = RoundedCornerShape(8.dp)
                                ) {
                                    Icon(Icons.Default.Key, contentDescription = null, modifier = Modifier.size(16.dp))
                                    Spacer(modifier = Modifier.width(4.dp))
                                    Text("Generate Key", fontSize = 11.sp)
                                }

                                OutlinedButton(
                                    onClick = {
                                        val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                                        val clip = ClipData.newPlainText("Encryption Key", encryptionKey)
                                        clipboard.setPrimaryClip(clip)
                                        Toast.makeText(context, "Key copied to clipboard", Toast.LENGTH_SHORT).show()
                                    },
                                    modifier = Modifier.weight(1f),
                                    shape = RoundedCornerShape(8.dp)
                                ) {
                                    Icon(Icons.Default.ContentCopy, contentDescription = null, modifier = Modifier.size(16.dp))
                                    Spacer(modifier = Modifier.width(4.dp))
                                    Text("Copy Key", fontSize = 11.sp)
                                }
                            }
                        }
                    }
                }
            }

            ManualDecryptCard(
                urlKey = urlSyncKey,
                onUrlKeyChange = { urlSyncKey = it; checkChanges() },
                payloadKey = encryptionKey,
                onUseUrl = { webhookUrl = it; checkChanges() }
            )

            // 4. FORWARDING SERVER DESTINATION
            Card(
                shape = RoundedCornerShape(12.dp),
                colors = CardDefaults.cardColors(containerColor = CardBackground)
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Default.CloudUpload, contentDescription = null, tint = TelebirrPrimary)
                        Spacer(modifier = Modifier.width(8.dp))
                        Text("Target Webhook Address", fontWeight = FontWeight.Bold, color = Color.White, fontSize = 15.sp)
                    }

                    OutlinedTextField(
                        value = webhookUrl,
                        onValueChange = { webhookUrl = it; checkChanges() },
                        label = { Text("Webhook / Endpoint URL") },
                        placeholder = { Text("https://your-server.trycloudflare.com/api/telebirr/webhook") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true,
                        colors = OutlinedTextFieldDefaults.colors(
                            focusedTextColor = TextPrimary,
                            unfocusedTextColor = TextPrimary,
                            focusedBorderColor = TelebirrPrimary
                        )
                    )

                    OutlinedTextField(
                        value = authToken,
                        onValueChange = { authToken = it; checkChanges() },
                        label = { Text("Authorization Header (Optional)") },
                        placeholder = { Text("Bearer token / secret") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true,
                        colors = OutlinedTextFieldDefaults.colors(
                            focusedTextColor = TextPrimary,
                            unfocusedTextColor = TextPrimary
                        )
                    )

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        OutlinedTextField(
                            value = customHeaderKey,
                            onValueChange = { customHeaderKey = it; checkChanges() },
                            label = { Text("Custom Header") },
                            modifier = Modifier.weight(1f),
                            singleLine = true,
                            colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)
                        )
                        OutlinedTextField(
                            value = customHeaderValue,
                            onValueChange = { customHeaderValue = it; checkChanges() },
                            label = { Text("Value") },
                            modifier = Modifier.weight(1f),
                            singleLine = true,
                            colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)
                        )
                    }

                    Button(
                        onClick = {
                            val testSettings = ForwarderSettings(
                                webhookUrl = webhookUrl.trim(),
                                authToken = authToken.trim(),
                                customHeaderKey = customHeaderKey.trim(),
                                customHeaderValue = customHeaderValue.trim(),
                                includedNumbers = includedNumbers.trim(),
                                excludedNumbers = excludedNumbers.trim(),
                                activeEngineId = activeEngineId,
                                customRegexRules = CustomRegexRules(txnIdPattern = txnRegex),
                                isEncryptionEnabled = isEncryptionEnabled,
                                encryptionKey = encryptionKey.trim(),
                                isEnabled = isEnabled,
                                retentionDays = retentionDays.toIntOrNull() ?: 7
                            )
                            viewModel.testConnection(testSettings)
                        },
                        modifier = Modifier.fillMaxWidth(),
                        colors = ButtonDefaults.buttonColors(containerColor = TelebirrPrimary),
                        shape = RoundedCornerShape(8.dp),
                        enabled = testState !is TestConnectionState.Testing
                    ) {
                        if (testState is TestConnectionState.Testing) {
                            CircularProgressIndicator(modifier = Modifier.size(16.dp), color = Color.White, strokeWidth = 2.dp)
                            Spacer(modifier = Modifier.width(8.dp))
                            Text("Testing Server...")
                        } else {
                            Icon(Icons.Default.NetworkCheck, contentDescription = null, modifier = Modifier.size(16.dp))
                            Spacer(modifier = Modifier.width(8.dp))
                            Text("Test Server Connection")
                        }
                    }

                    AnimatedVisibility(visible = testState is TestConnectionState.Success) {
                        val msg = (testState as? TestConnectionState.Success)?.message ?: ""
                        Text(msg, color = StatusSent, fontSize = 12.sp, fontWeight = FontWeight.Medium)
                    }

                    AnimatedVisibility(visible = testState is TestConnectionState.Error) {
                        val err = (testState as? TestConnectionState.Error)?.error ?: ""
                        Text(err, color = StatusFailed, fontSize = 12.sp, fontWeight = FontWeight.Medium)
                    }
                }
            }

            // 5. HOST ALARM & PRIVATE URL CHANNEL SYNC (f.2, f.3)
            Card(
                shape = RoundedCornerShape(12.dp),
                colors = CardDefaults.cardColors(containerColor = CardBackground)
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Default.NotificationsActive, contentDescription = null, tint = StatusFailed)
                        Spacer(modifier = Modifier.width(8.dp))
                        Text("Host Alarm & Private URL Channel Sync", fontWeight = FontWeight.Bold, color = Color.White, fontSize = 15.sp)
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("Unreachable Host Alarm", color = TextPrimary, fontWeight = FontWeight.SemiBold, fontSize = 13.sp)
                            Text("Trigger alarm sound & alert when server HTTP host cannot be reached.", color = TextSecondary, fontSize = 11.sp)
                        }
                        Switch(
                            checked = isHostAlarmEnabled,
                            onCheckedChange = { isHostAlarmEnabled = it; checkChanges() }
                        )
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("Auto-Sync URL from Private Channel", color = TextPrimary, fontWeight = FontWeight.SemiBold, fontSize = 13.sp)
                            Text("Automatically fetch & update new server URL on host failure.", color = TextSecondary, fontSize = 11.sp)
                        }
                        Switch(
                            checked = isAutoUrlSyncEnabled,
                            onCheckedChange = { isAutoUrlSyncEnabled = it; checkChanges() }
                        )
                    }

                    OutlinedTextField(
                        value = privateChannelBotToken,
                        onValueChange = { privateChannelBotToken = it; checkChanges() },
                        label = { Text("Private Channel Bot Token") },
                        placeholder = { Text("123456:ABC-...") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true,
                        colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)
                    )

                    OutlinedTextField(
                        value = privateChannelId,
                        onValueChange = { privateChannelId = it; checkChanges() },
                        label = { Text("Private Telegram Channel ID") },
                        placeholder = { Text("-1001234567890") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true,
                        colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)
                    )

                    OutlinedTextField(
                        value = privateFeedUrl,
                        onValueChange = { privateFeedUrl = it; checkChanges() },
                        label = { Text("Alternative Private Feed URL (Optional)") },
                        placeholder = { Text("https://...") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true,
                        colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)
                    )

                    Button(
                        onClick = {
                            val testSyncSettings = settings.copy(
                                webhookUrl = webhookUrl.trim(),
                                encryptionKey = encryptionKey.trim(),
                                isAutoUrlSyncEnabled = isAutoUrlSyncEnabled,
                                privateChannelBotToken = privateChannelBotToken.trim(),
                                privateChannelId = privateChannelId.trim(),
                                privateFeedUrl = privateFeedUrl.trim(),
                                urlSyncKey = urlSyncKey.trim()
                            )
                            viewModel.saveSettings(testSyncSettings)
                            hasChanges = false
                            viewModel.syncUrlFromPrivateChannel(testSyncSettings)
                        },
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(8.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = TelebirrSecondary)
                    ) {
                        Icon(Icons.Default.Sync, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(modifier = Modifier.width(6.dp))
                        Text("Sync New URL from Private Channel Now")
                    }

                    if (!urlSyncStatus.isNullOrBlank()) {
                        Text(urlSyncStatus!!, color = StatusInFlight, fontSize = 12.sp)
                    }
                }
            }

            // 6. APP PASSWORD LOCK (f.4)
            Card(
                shape = RoundedCornerShape(12.dp),
                colors = CardDefaults.cardColors(containerColor = CardBackground)
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Default.Lock, contentDescription = null, tint = TelebirrSecondary)
                        Spacer(modifier = Modifier.width(8.dp))
                        Text("App Password Protection", fontWeight = FontWeight.Bold, color = Color.White, fontSize = 15.sp)
                    }

                    Text(
                        "Forwarding and bounce-back retries continue running in the background even when locked or when the phone is sleeping.",
                        color = TextSecondary,
                        fontSize = 12.sp
                    )

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text("Enable Password Lock", color = TextPrimary, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                        Switch(
                            checked = isLockEnabled,
                            onCheckedChange = { enabled ->
                                if (enabled && settings.passwordHash.isBlank() && newPasswordInput.length < 4) {
                                    Toast.makeText(context, "Set a password (4+ chars) below first", Toast.LENGTH_SHORT).show()
                                } else {
                                    isLockEnabled = enabled
                                    viewModel.setLockEnabled(enabled)
                                }
                            }
                        )
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text("Auto-lock on sleep / background", color = TextPrimary, fontSize = 13.sp)
                        Switch(
                            checked = autoLockOnBackground,
                            onCheckedChange = { autoLockOnBackground = it; checkChanges() }
                        )
                    }

                    OutlinedTextField(
                        value = newPasswordInput,
                        onValueChange = { newPasswordInput = it },
                        label = { Text(if (settings.passwordHash.isBlank()) "Set App Password (min 4 chars)" else "Change App Password") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                        modifier = Modifier.fillMaxWidth(),
                        colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)
                    )

                    Button(
                        onClick = {
                            if (newPasswordInput.length < 4) {
                                Toast.makeText(context, "Password must be at least 4 characters", Toast.LENGTH_SHORT).show()
                            } else {
                                viewModel.setAppPassword(newPasswordInput, enableLock = true)
                                isLockEnabled = true
                                newPasswordInput = ""
                                Toast.makeText(context, "App password saved & lock enabled", Toast.LENGTH_SHORT).show()
                            }
                        },
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(8.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = TelebirrPrimary)
                    ) {
                        Text("Save & Enable Password Lock")
                    }
                }
            }

            // 7. BATTERY & RETENTION
            Card(
                shape = RoundedCornerShape(12.dp),
                colors = CardDefaults.cardColors(containerColor = CardBackground)
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Text("Reliability & Maintenance", fontWeight = FontWeight.Bold, color = Color.White, fontSize = 15.sp)

                    OutlinedButton(
                        onClick = {
                            try {
                                val pm = context.getSystemService(Context.POWER_SERVICE) as PowerManager
                                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && !pm.isIgnoringBatteryOptimizations(context.packageName)) {
                                    val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS).apply {
                                        data = Uri.parse("package:${context.packageName}")
                                    }
                                    context.startActivity(intent)
                                } else {
                                    context.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
                                }
                            } catch (e: Exception) {
                                val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
                                    data = Uri.parse("package:${context.packageName}")
                                }
                                context.startActivity(intent)
                            }
                        },
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(8.dp)
                    ) {
                        Icon(Icons.Default.BatterySaver, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(modifier = Modifier.width(6.dp))
                        Text("Disable Battery Optimization (Recommended)")
                    }

                    OutlinedButton(
                        onClick = { viewModel.clearSent() },
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(8.dp),
                        colors = ButtonDefaults.outlinedButtonColors(contentColor = TextSecondary)
                    ) {
                        Icon(Icons.Default.DeleteSweep, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(modifier = Modifier.width(6.dp))
                        Text("Clear Sent Messages History")
                    }
                }
            }
        }
    }
}
