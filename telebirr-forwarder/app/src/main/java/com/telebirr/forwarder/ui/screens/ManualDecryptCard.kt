package com.telebirr.forwarder.ui.screens

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.telebirr.forwarder.service.UrlBroadcast
import com.telebirr.forwarder.ui.theme.*

@Composable
fun ManualDecryptCard(
    urlKey: String,
    onUrlKeyChange: (String) -> Unit,
    payloadKey: String,
    onUseUrl: (String) -> Unit
) {
    var input by remember { mutableStateOf("") }
    var output by remember { mutableStateOf("") }
    var foundUrl by remember { mutableStateOf<String?>(null) }
    val colors = OutlinedTextFieldDefaults.colors(focusedTextColor = TextPrimary, unfocusedTextColor = TextPrimary)

    fun run(key: String, isLink: Boolean) {
        foundUrl = null
        output = try {
            val plain = UrlBroadcast.decrypt(input, key)
            if (isLink) foundUrl = UrlBroadcast.validate(plain).webhookUrl
            plain
        } catch (e: Exception) {
            "Could not decrypt or validate: ${e.message ?: "wrong key or damaged text"}"
        }
    }

    Card(colors = CardDefaults.cardColors(containerColor = CardBackground)) {
        Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("URL Key & Manual Decrypt", color = TextPrimary)
            OutlinedTextField(
                value = urlKey, onValueChange = onUrlKeyChange,
                label = { Text("URL link key (separate from payload key)") },
                visualTransformation = PasswordVisualTransformation(),
                singleLine = true, colors = colors, modifier = Modifier.fillMaxWidth()
            )
            OutlinedTextField(
                value = input, onValueChange = { input = it; output = ""; foundUrl = null },
                label = { Text("Paste encrypted message") },
                maxLines = 5, colors = colors, modifier = Modifier.fillMaxWidth()
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { run(urlKey, true) }) { Text("Decrypt link") }
                OutlinedButton(onClick = { run(payloadKey, false) }) { Text("Decrypt payload") }
            }
            if (output.isNotEmpty()) SelectionContainer { Text(output, color = TextPrimary) }
            foundUrl?.let { url ->
                Button(onClick = { onUseUrl(url) }) { Text("Use this URL (then Save)") }
            }
        }
    }
}
