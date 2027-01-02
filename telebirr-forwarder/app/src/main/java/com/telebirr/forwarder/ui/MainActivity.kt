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
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Inbox
import androidx.compose.material.icons.filled.SupportAgent
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import com.telebirr.forwarder.BuildConfig
import com.telebirr.forwarder.data.model.QueuedMessageEntity
import com.telebirr.forwarder.service.ForwarderForegroundService
import com.telebirr.forwarder.ui.screens.ComplaintsScreen
import com.telebirr.forwarder.ui.screens.DashboardScreen
import com.telebirr.forwarder.ui.screens.DebugSimulationHost
import com.telebirr.forwarder.ui.screens.LockScreen
import com.telebirr.forwarder.ui.screens.MessageDetailDialog
import com.telebirr.forwarder.ui.screens.SettingsScreen
import com.telebirr.forwarder.ui.theme.TelebirrBackground
import com.telebirr.forwarder.ui.theme.TelebirrDark
import com.telebirr.forwarder.ui.theme.TelebirrForwarderTheme
import com.telebirr.forwarder.ui.theme.TelebirrSecondary
import com.telebirr.forwarder.ui.theme.TextSecondary

class MainActivity : ComponentActivity() {

    private val viewModel: MainViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        ForwarderForegroundService.startService(this)

        setContent {
            TelebirrForwarderTheme {
                Surface(
                    modifier = Modifier.fillMaxSize(),
                    color = TelebirrBackground
                ) {
                    val isLocked by viewModel.isLocked.collectAsState()
                    val lockError by viewModel.lockError.collectAsState()
                    val complaintsState by viewModel.complaintsState.collectAsState()
                    val lifecycleOwner = LocalLifecycleOwner.current

                    DisposableEffect(lifecycleOwner) {
                        val observer = LifecycleEventObserver { _, event ->
                            if (event == Lifecycle.Event.ON_STOP) {
                                viewModel.onAppBackgrounded()
                            }
                        }
                        lifecycleOwner.lifecycle.addObserver(observer)
                        onDispose {
                            lifecycleOwner.lifecycle.removeObserver(observer)
                        }
                    }

                    RequestSmsPermissions()

                    if (isLocked) {
                        LockScreen(
                            errorText = lockError,
                            onUnlock = { pwd -> viewModel.unlockWithPassword(pwd) }
                        )
                    } else {
                        val navController = rememberNavController()
                        val navBackStackEntry by navController.currentBackStackEntryAsState()
                        val currentRoute = navBackStackEntry?.destination?.route ?: "dashboard"

                        var selectedMessage by remember { mutableStateOf<QueuedMessageEntity?>(null) }
                        var showSimulationDialog by remember { mutableStateOf(false) }

                        Scaffold(
                            containerColor = TelebirrBackground,
                            bottomBar = {
                                if (currentRoute != "settings") {
                                    NavigationBar(containerColor = TelebirrDark) {
                                        NavigationBarItem(
                                            selected = currentRoute == "dashboard",
                                            onClick = {
                                                navController.navigate("dashboard") {
                                                    popUpTo("dashboard") { inclusive = true }
                                                    launchSingleTop = true
                                                }
                                            },
                                            icon = { Icon(Icons.Default.Inbox, contentDescription = "Forwarder Queue") },
                                            label = { Text("Forwarder") },
                                            colors = NavigationBarItemDefaults.colors(
                                                selectedIconColor = TelebirrSecondary,
                                                selectedTextColor = TelebirrSecondary,
                                                unselectedIconColor = TextSecondary,
                                                unselectedTextColor = TextSecondary,
                                                indicatorColor = TelebirrSecondary.copy(alpha = 0.15f)
                                            )
                                        )
                                        NavigationBarItem(
                                            selected = currentRoute == "complaints",
                                            onClick = {
                                                navController.navigate("complaints") {
                                                    popUpTo("dashboard")
                                                    launchSingleTop = true
                                                }
                                            },
                                            icon = {
                                                BadgedBox(
                                                    badge = {
                                                        if (complaintsState.openCount > 0) {
                                                            Badge { Text(complaintsState.openCount.toString()) }
                                                        }
                                                    }
                                                ) {
                                                    Icon(Icons.Default.SupportAgent, contentDescription = "Complaints")
                                                }
                                            },
                                            label = { Text("Complaints") },
                                            colors = NavigationBarItemDefaults.colors(
                                                selectedIconColor = TelebirrSecondary,
                                                selectedTextColor = TelebirrSecondary,
                                                unselectedIconColor = TextSecondary,
                                                unselectedTextColor = TextSecondary,
                                                indicatorColor = TelebirrSecondary.copy(alpha = 0.15f)
                                            )
                                        )
                                    }
                                }
                            }
                        ) { innerPadding ->
                            Box(
                                modifier = Modifier
                                    .fillMaxSize()
                                    .padding(innerPadding)
                            ) {
                                NavHost(navController = navController, startDestination = "dashboard") {
                                    composable("dashboard") {
                                        DashboardScreen(
                                            viewModel = viewModel,
                                            onNavigateToSettings = { navController.navigate("settings") },
                                            onOpenSimulation = if (BuildConfig.DEBUG) ({ showSimulationDialog = true }) else null,
                                            onSelectMessage = { message -> selectedMessage = message },
                                            onLockApp = { viewModel.lockNow() }
                                        )
                                    }

                                    composable("complaints") {
                                        ComplaintsScreen(
                                            viewModel = viewModel,
                                            onNavigateToSettings = { navController.navigate("settings") },
                                            onLockApp = { viewModel.lockNow() }
                                        )
                                    }

                                    composable("settings") {
                                        SettingsScreen(
                                            viewModel = viewModel,
                                            onNavigateBack = { navController.popBackStack() }
                                        )
                                    }
                                }
                            }
                        }

                        selectedMessage?.let { msg ->
                            MessageDetailDialog(
                                message = msg,
                                onDismiss = { selectedMessage = null },
                                onRetry = { id -> viewModel.retryMessage(id) },
                                onDelete = { id -> viewModel.deleteMessage(id) }
                            )
                        }

                        DebugSimulationHost(
                            show = showSimulationDialog,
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
