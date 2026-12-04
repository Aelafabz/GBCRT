package com.telebirr.forwarder.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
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
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.telebirr.forwarder.data.model.ComplaintItem
import com.telebirr.forwarder.ui.MainViewModel
import com.telebirr.forwarder.ui.theme.*

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ComplaintsScreen(
    viewModel: MainViewModel,
    onNavigateToSettings: () -> Unit,
    onLockApp: () -> Unit
) {
    val state by viewModel.complaintsState.collectAsState()
    val settings by viewModel.settings.collectAsState()

    var filterMode by remember { mutableStateOf("open") } // "open", "resolved", "all"
    var resolvingItem by remember { mutableStateOf<ComplaintItem?>(null) }
    var resolveAction by remember { mutableStateOf("approve") }

    val visibleComplaints = remember(state.complaints, filterMode) {
        when (filterMode) {
            "open" -> state.complaints.filter { it.status == "open" }
            "resolved" -> state.complaints.filter { it.status != "open" }
            else -> state.complaints
        }
    }

    LaunchedEffect(Unit) {
        viewModel.refreshComplaints()
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text("Customer Complaints", fontWeight = FontWeight.Bold, color = Color.White, fontSize = 18.sp)
                        Text(
                            "${state.openCount} open dispute(s)",
                            color = if (state.openCount > 0) StatusPending else TextSecondary,
                            fontSize = 11.sp
                        )
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = TelebirrDark),
                actions = {
                    IconButton(onClick = { viewModel.refreshComplaints() }) {
                        Icon(Icons.Default.Refresh, contentDescription = "Refresh Complaints", tint = Color.White)
                    }
                    if (settings.isLockEnabled && settings.passwordHash.isNotBlank()) {
                        IconButton(onClick = onLockApp) {
                            Icon(Icons.Default.Lock, contentDescription = "Lock App", tint = TelebirrSecondary)
                        }
                    }
                    IconButton(onClick = onNavigateToSettings) {
                        Icon(Icons.Default.Settings, contentDescription = "Settings", tint = Color.White)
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
            Spacer(modifier = Modifier.height(10.dp))

            // Filter Pills (Open / Resolved / All)
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                listOf("open" to "Open", "resolved" to "Resolved", "all" to "All").forEach { (key, label) ->
                    FilterChip(
                        selected = filterMode == key,
                        onClick = { filterMode = key },
                        label = { Text(label, fontSize = 12.sp) },
                        colors = FilterChipDefaults.filterChipColors(
                            selectedContainerColor = TelebirrPrimary,
                            selectedLabelColor = Color.White,
                            labelColor = TextSecondary
                        )
                    )
                }
            }

            state.actionMessage?.let { msg ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = StatusSent.copy(alpha = 0.18f)),
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(vertical = 6.dp)
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(12.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text(msg, color = StatusSent, fontSize = 12.sp, modifier = Modifier.weight(1f))
                        TextButton(onClick = { viewModel.clearComplaintActionMessage() }) {
                            Text("OK", color = Color.White, fontSize = 11.sp)
                        }
                    }
                }
            }

            state.error?.let { err ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = StatusFailed.copy(alpha = 0.18f)),
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(vertical = 6.dp)
                ) {
                    Text(
                        text = err,
                        color = StatusFailed,
                        fontSize = 12.sp,
                        modifier = Modifier.padding(12.dp)
                    )
                }
            }

            if (state.isLoading && state.complaints.isEmpty()) {
                Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator(color = TelebirrSecondary)
                }
            } else if (visibleComplaints.isEmpty()) {
                Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Icon(
                            Icons.Default.VerifiedUser,
                            contentDescription = null,
                            tint = TextSecondary,
                            modifier = Modifier.size(48.dp)
                        )
                        Spacer(modifier = Modifier.height(8.dp))
                        Text(
                            text = if (filterMode == "open") "No open complaints" else "No complaints found",
                            color = TextSecondary,
                            fontSize = 15.sp
                        )
                    }
                }
            } else {
                LazyColumn(
                    modifier = Modifier.fillMaxSize(),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                    contentPadding = PaddingValues(vertical = 8.dp)
                ) {
                    items(visibleComplaints, key = { it.complaintId }) { item ->
                        ComplaintCard(
                            item = item,
                            onApprove = {
                                resolvingItem = item
                                resolveAction = "approve"
                            },
                            onReject = {
                                resolvingItem = item
                                resolveAction = "reject"
                            }
                        )
                    }
                }
            }
        }
    }

    resolvingItem?.let { item ->
        ResolveComplaintDialog(
            item = item,
            action = resolveAction,
            onDismiss = { resolvingItem = null },
            onConfirm = { txId, notes ->
                viewModel.resolveComplaint(
                    complaintId = item.complaintId,
                    action = resolveAction,
                    transactionId = txId,
                    resolutionNotes = notes
                )
                resolvingItem = null
            }
        )
    }
}

@Composable
private fun ComplaintCard(
    item: ComplaintItem,
    onApprove: () -> Unit,
    onReject: () -> Unit
) {
    val isOpen = item.status == "open"
    val statusColor = when (item.status) {
        "open" -> StatusPending
        "resolved_approved" -> StatusSent
        else -> StatusFailed
    }
    val statusLabel = when (item.status) {
        "open" -> "OPEN"
        "resolved_approved" -> "APPROVED"
        else -> "REJECTED"
    }

    Card(
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = CardBackground),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = item.itemTitle ?: "Payment Complaint",
                    color = Color.White,
                    fontWeight = FontWeight.Bold,
                    fontSize = 15.sp,
                    modifier = Modifier.weight(1f)
                )
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(6.dp))
                        .background(statusColor.copy(alpha = 0.18f))
                        .padding(horizontal = 8.dp, vertical = 3.dp)
                ) {
                    Text(statusLabel, color = statusColor, fontSize = 11.sp, fontWeight = FontWeight.Bold)
                }
            }

            Spacer(modifier = Modifier.height(6.dp))

            Text(
                text = "${item.telebirrName ?: "User"} • ${item.telebirrPhone}",
                color = TelebirrSecondary,
                fontSize = 13.sp,
                fontWeight = FontWeight.SemiBold
            )

            if (item.bidAmount != null || item.claimedAmount != null) {
                Spacer(modifier = Modifier.height(4.dp))
                Text(
                    text = buildString {
                        item.bidAmount?.let { append("Bid: ETB %,.2f".format(it)) }
                        item.claimedAmount?.let {
                            if (isNotEmpty()) append(" • ")
                            append("Fee: ETB %,.2f".format(it))
                        }
                    },
                    color = TextSecondary,
                    fontSize = 12.sp
                )
            }

            if (!item.claimedTxId.isNullOrBlank()) {
                Spacer(modifier = Modifier.height(4.dp))
                Text("Claimed Txn: ${item.claimedTxId}", color = StatusInFlight, fontSize = 12.sp, fontWeight = FontWeight.Medium)
            }

            Spacer(modifier = Modifier.height(8.dp))
            Text(item.notes, color = TextPrimary, fontSize = 13.sp)

            if (!item.resolutionNotes.isNullOrBlank()) {
                Spacer(modifier = Modifier.height(6.dp))
                Text(
                    text = "Resolution: ${item.resolutionNotes}",
                    color = TextSecondary,
                    fontSize = 11.sp
                )
            }

            if (isOpen) {
                Spacer(modifier = Modifier.height(12.dp))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    OutlinedButton(
                        onClick = onReject,
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(8.dp),
                        colors = ButtonDefaults.outlinedButtonColors(contentColor = StatusFailed)
                    ) {
                        Icon(Icons.Default.Close, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(modifier = Modifier.width(4.dp))
                        Text("Reject", fontSize = 12.sp)
                    }
                    Button(
                        onClick = onApprove,
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(8.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = StatusSent)
                    ) {
                        Icon(Icons.Default.Check, contentDescription = null, modifier = Modifier.size(16.dp), tint = Color.Black)
                        Spacer(modifier = Modifier.width(4.dp))
                        Text("Approve", fontSize = 12.sp, color = Color.Black, fontWeight = FontWeight.Bold)
                    }
                }
            }
        }
    }
}

@Composable
private fun ResolveComplaintDialog(
    item: ComplaintItem,
    action: String,
    onDismiss: () -> Unit,
    onConfirm: (txId: String?, notes: String?) -> Unit
) {
    val isApprove = action == "approve"
    var txId by remember { mutableStateOf(item.claimedTxId ?: "") }
    var notes by remember { mutableStateOf("") }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = CardBackground,
        title = {
            Text(
                text = if (isApprove) "Approve & Resolve Complaint" else "Reject Complaint",
                color = Color.White,
                fontWeight = FontWeight.Bold
            )
        },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    text = "${item.telebirrName ?: "Bidder"} (${item.telebirrPhone})",
                    color = TelebirrSecondary,
                    fontSize = 13.sp,
                    fontWeight = FontWeight.SemiBold
                )
                if (isApprove) {
                    OutlinedTextField(
                        value = txId,
                        onValueChange = { txId = it },
                        label = { Text("Telebirr Transaction ID") },
                        placeholder = { Text("e.g. CC49O55U1N") },
                        singleLine = true,
                        colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)
                    )
                }
                OutlinedTextField(
                    value = notes,
                    onValueChange = { notes = it },
                    label = { Text("Resolution Notes (Optional)") },
                    placeholder = { Text(if (isApprove) "Verified on phone SMS" else "No matching payment found") },
                    colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)
                )
            }
        },
        confirmButton = {
            Button(
                onClick = { onConfirm(txId, notes) },
                colors = ButtonDefaults.buttonColors(
                    containerColor = if (isApprove) StatusSent else StatusFailed
                )
            ) {
                Text(
                    text = if (isApprove) "Confirm Approval" else "Confirm Reject",
                    color = if (isApprove) Color.Black else Color.White,
                    fontWeight = FontWeight.Bold
                )
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text("Cancel", color = TextSecondary)
            }
        }
    )
}
