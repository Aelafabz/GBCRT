package com.telebirr.forwarder.receiver

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import com.telebirr.forwarder.service.ForwarderForegroundService
import com.telebirr.forwarder.worker.WorkScheduler

class BootReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED ||
            intent.action == "android.intent.action.QUICKBOOT_POWERON"
        ) {
            Log.i("BootReceiver", "Device rebooted. Rescheduling Telebirr forwarder queue sync.")
            WorkScheduler.enqueueImmediate(context)
            WorkScheduler.schedulePeriodicBackup(context)
            ForwarderForegroundService.startService(context)
        }
    }
}
