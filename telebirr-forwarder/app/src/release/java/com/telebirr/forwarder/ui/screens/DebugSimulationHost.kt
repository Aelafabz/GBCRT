package com.telebirr.forwarder.ui.screens

import androidx.compose.runtime.Composable

@Composable
fun DebugSimulationHost(
    show: Boolean,
    onDismiss: () -> Unit,
    onSimulate: (sender: String, body: String) -> Unit
) {
    // Simulator is excluded from release builds.
}
