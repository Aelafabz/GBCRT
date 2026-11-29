package com.telebirr.forwarder.ui

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Surface
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.core.content.ContextCompat
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import com.telebirr.forwarder.data.model.QueuedMessageEntity
import com.telebirr.forwarder.ui.screens.DashboardScreen
import com.telebirr.forwarder.ui.screens.MessageDetailDialog
import com.telebirr.forwarder.ui.screens.SettingsScreen
import com.telebirr.forwarder.ui.screens.SimulationDialog
import com.telebirr.forwarder.ui.theme.TelebirrBackground
import com.telebirr.forwarder.ui.theme.TelebirrForwarderTheme

class MainActivity : ComponentActivity() {

    private val viewModel: MainViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setContent {
            TelebirrForwarderTheme {
                Surface(
                    modifier = Modifier.fillMaxSize(),
                    color = TelebirrBackground
                ) {
                    val navController = rememberNavController()

                    var selectedMessage by remember { mutableStateOf<QueuedMessageEntity?>(null) }
                    var showSimulationDialog by remember { mutableStateOf(false) }

                    // Runtime Permission Request
                    RequestSmsPermissions()

                    NavHost(navController = navController, startDestination = "dashboard") {
                        composable("dashboard") {
                            DashboardScreen(
                                viewModel = viewModel,
                                onNavigateToSettings = { navController.navigate("settings") },
                                onOpenSimulation = { showSimulationDialog = true },
                                onSelectMessage = { message -> selectedMessage = message }
                            )
                        }

                        composable("settings") {
                            SettingsScreen(
                                viewModel = viewModel,
                                onNavigateBack = { navController.popBackStack() }
                            )
                        }
                    }

                    // Message detail popup
                    selectedMessage?.let { msg ->
                        MessageDetailDialog(
                            message = msg,
                            onDismiss = { selectedMessage = null },
                            onRetry = { id -> viewModel.retryMessage(id) },
                            onDelete = { id -> viewModel.deleteMessage(id) }
                        )
                    }

                    // Simulation popup
                    if (showSimulationDialog) {
                        SimulationDialog(
                            onDismiss = { showSimulationDialog = false },
                            onSimulate = { sender, body ->
                                viewModel.simulateIncomingSms(sender, body)
                            }
                        )
                    }
                }
            }
        }
    }

    @Composable
    private fun RequestSmsPermissions() {
        val permissionsToRequest = remember {
            mutableListOf(
                Manifest.permission.RECEIVE_SMS,
                Manifest.permission.READ_SMS
            ).apply {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    add(Manifest.permission.POST_NOTIFICATIONS)
                }
            }.toTypedArray()
        }

        val permissionLauncher = rememberLauncherForActivityResult(
            contract = ActivityResultContracts.RequestMultiplePermissions()
        ) { /* Permissions evaluated */ }

        LaunchedEffect(Unit) {
            val needsPermission = permissionsToRequest.any { perm ->
                ContextCompat.checkSelfPermission(this@MainActivity, perm) != PackageManager.PERMISSION_GRANTED
            }
            if (needsPermission) {
                permissionLauncher.launch(permissionsToRequest)
            }
        }
    }
}
