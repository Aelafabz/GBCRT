package com.telebirr.forwarder.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Send
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.telebirr.forwarder.ui.theme.*

data class TestPreset(
    val title: String,
    val sender: String,
    val body: String
)

@Composable
fun SimulationDialog(
    onDismiss: () -> Unit,
    onSimulate: (sender: String, body: String) -> Unit
) {
    val presets = remember {
        listOf(
            TestPreset(
                title = "Payment Received (Real Telebirr Format)",
                sender = "telebirr",
                body = "Dear Firstname \nYou have received ETB 50.00 from Abebe Kebede(2519****3344)  on 28/11/2026 15:30:12. Your transaction number is CC49O55U1N. Your current E-Money Account balance is ETB 1,420.50.\nThank you for using telebirr\nEthio telecom"
            ),
            TestPreset(
                title = "Money Transferred (English)",
                sender = "telebirr",
                body = "You have transferred ETB 500.00 to 0922334455 (ALMAZ WORKU) on 28/11/2026 16:10:00. Your current balance is ETB 920.50. Transaction number is AB12CD34EF."
            ),
            TestPreset(
                title = "Merchant Payment",
                sender = "telebirr",
                body = "You have paid ETB 1,200.00 to Tomoca Coffee (0911556677) on 28/11/2026 14:00:22. Your current balance is ETB 2,120.50. Transaction number is DD33FF44GG."
            ),
            TestPreset(
                title = "Payment Received (Amharic)",
                sender = "telebirr",
                body = "ውድ ደንበኛ፣ ከ 0911223344 (ABEBE KEBEDE) ETB 350.00 በ 28/11/2026 12:45:10 ደርሶዎታል። ቀሪ ሒሳብዎ ETB 1,770.50 ነው። የግብይት ቁጥር CC99KK88LL ነው።"
            )
        )
    }

    var selectedSender by remember { mutableStateOf("telebirr") }
    var selectedBody by remember { mutableStateOf(presets[0].body) }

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
                            text = "Simulate Telebirr SMS",
                            color = Color.White,
                            fontWeight = FontWeight.Bold,
                            fontSize = 18.sp
                        )
                        Text(
                            text = "Test queue buffering, offline storage, & forwarding",
                            color = TextSecondary,
                            fontSize = 12.sp
                        )
                    }
                    IconButton(onClick = onDismiss) {
                        Icon(Icons.Default.Close, contentDescription = "Close", tint = TextSecondary)
                    }
                }

                Divider(color = BorderColor, modifier = Modifier.padding(vertical = 10.dp))

                Column(
                    modifier = Modifier
                        .weight(1f)
                        .verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    Text(
                        "Quick Presets",
                        color = Color.White,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 14.sp
                    )

                    presets.forEach { preset ->
                        Card(
                            shape = RoundedCornerShape(8.dp),
                            colors = CardDefaults.cardColors(containerColor = TelebirrDark),
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable {
                                    selectedSender = preset.sender
                                    selectedBody = preset.body
                                }
                        ) {
                            Column(modifier = Modifier.padding(10.dp)) {
                                Text(
                                    preset.title,
                                    color = TelebirrSecondary,
                                    fontWeight = FontWeight.Bold,
                                    fontSize = 13.sp
                                )
                                Spacer(modifier = Modifier.height(2.dp))
                                Text(
                                    preset.body,
                                    color = TextSecondary,
                                    fontSize = 11.sp,
                                    maxLines = 2
                                )
                            }
                        }
                    }

                    Spacer(modifier = Modifier.height(6.dp))

                    Text(
                        "Test Message Input",
                        color = Color.White,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 14.sp
                    )

                    OutlinedTextField(
                        value = selectedSender,
                        onValueChange = { selectedSender = it },
                        label = { Text("Sender ID") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true,
                        colors = OutlinedTextFieldDefaults.colors(
                            focusedTextColor = TextPrimary,
                            unfocusedTextColor = TextPrimary,
                            focusedBorderColor = TelebirrPrimary,
                            unfocusedBorderColor = BorderColor
                        )
                    )

                    OutlinedTextField(
                        value = selectedBody,
                        onValueChange = { selectedBody = it },
                        label = { Text("SMS Message Body") },
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(110.dp),
                        colors = OutlinedTextFieldDefaults.colors(
                            focusedTextColor = TextPrimary,
                            unfocusedTextColor = TextPrimary,
                            focusedBorderColor = TelebirrPrimary,
                            unfocusedBorderColor = BorderColor
                        )
                    )
                }

                Divider(color = BorderColor, modifier = Modifier.padding(vertical = 10.dp))

                Button(
                    onClick = {
                        onSimulate(selectedSender.trim(), selectedBody.trim())
                        onDismiss()
                    },
                    modifier = Modifier.fillMaxWidth(),
                    colors = ButtonDefaults.buttonColors(containerColor = TelebirrPrimary),
                    shape = RoundedCornerShape(8.dp)
                ) {
                    Icon(Icons.Default.Send, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(modifier = Modifier.width(8.dp))
                    Text("Enqueue Into Spooler", fontWeight = FontWeight.Bold)
                }
            }
        }
    }
}
