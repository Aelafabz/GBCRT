package com.telebirr.forwarder.ui.screens

import androidx.compose.runtime.Composable

@Composable
fun DebugSimulationHost(
    show: Boolean,
    onDismiss: () -> Unit,
    onSimulate: (sender: String, body: String) -> Unit
) {
    if (show) {
        SimulationDialog(
            onDismiss = onDismiss,
            onSimulate = onSimulate
        )
    }
}
