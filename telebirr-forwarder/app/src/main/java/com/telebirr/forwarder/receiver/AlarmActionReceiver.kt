package com.telebirr.forwarder.receiver

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.telebirr.forwarder.service.HostAlarmManager

class AlarmActionReceiver : BroadcastReceiver() {

    companion object {
        const val ACTION_SILENCE_ALARM = "com.telebirr.forwarder.ACTION_SILENCE_ALARM"
    }

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == ACTION_SILENCE_ALARM) {
            HostAlarmManager.silenceAlarmManually(context)
        }
    }
}
