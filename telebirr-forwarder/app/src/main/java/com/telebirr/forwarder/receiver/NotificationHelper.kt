package com.telebirr.forwarder.receiver

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.telebirr.forwarder.R
import com.telebirr.forwarder.ui.MainActivity

object NotificationHelper {

    const val CHANNEL_ID = "telebirr_forwarder_channel"
    private const val LEGACY_ALARM_CHANNEL_ID = "telebirr_host_alarm_channel"
    const val ALARM_CHANNEL_ID = "telebirr_host_alarm_channel_v2"
    const val SERVICE_CHANNEL_ID = "telebirr_bg_service_channel"

    private const val NOTIFICATION_ID = 1001
    const val ALARM_NOTIFICATION_ID = 1002
    const val SERVICE_NOTIFICATION_ID = 1003

    fun createNotificationChannel(context: Context) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val notificationManager =
                context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

            val queueChannel = NotificationChannel(
                CHANNEL_ID,
                context.getString(R.string.channel_name),
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = context.getString(R.string.channel_description)
            }
            notificationManager.createNotificationChannel(queueChannel)

            val serviceChannel = NotificationChannel(
                SERVICE_CHANNEL_ID,
                "Background Forwarder Service",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Keeps SMS forwarding, bounce-back, and URL recovery active while locked or sleeping"
            }
            notificationManager.createNotificationChannel(serviceChannel)

            // Remove legacy channel that played layered notification sound on top of HostAlarmManager
            notificationManager.deleteNotificationChannel(LEGACY_ALARM_CHANNEL_ID)

            // Audio and vibration are managed exclusively by HostAlarmManager (single instance)
            val alarmChannel = NotificationChannel(
                ALARM_CHANNEL_ID,
                "Host Unreachable Alarm",
                NotificationManager.IMPORTANCE_HIGH
            ).apply {
                description = "Alerts when the backend HTTP host cannot be reached"
                enableVibration(false)
                vibrationPattern = null
                setSound(null, null)
            }
            notificationManager.createNotificationChannel(alarmChannel)
        }
    }

    fun buildForegroundServiceNotification(context: Context, statusText: String): Notification {
        val intent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pendingIntent = PendingIntent.getActivity(
            context, 0, intent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )

        return NotificationCompat.Builder(context, SERVICE_CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_launcher_foreground)
            .setContentTitle("Telebirr Forwarder Active")
            .setContentText(statusText)
            .setOngoing(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setContentIntent(pendingIntent)
            .build()
    }

    fun showQueuedNotification(context: Context, title: String, message: String) {
        try {
            val intent = Intent(context, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK
            }
            val pendingIntent: PendingIntent = PendingIntent.getActivity(
                context, 0, intent,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
            )

            val builder = NotificationCompat.Builder(context, CHANNEL_ID)
                .setSmallIcon(R.drawable.ic_launcher_foreground)
                .setContentTitle(title)
                .setContentText(message)
                .setPriority(NotificationCompat.PRIORITY_LOW)
                .setContentIntent(pendingIntent)
                .setAutoCancel(true)

            NotificationManagerCompat.from(context).notify(NOTIFICATION_ID, builder.build())
        } catch (_: SecurityException) {
        }
    }

    fun showHostUnreachableAlarmNotification(context: Context, reason: String) {
        try {
            createNotificationChannel(context)

            val intent = Intent(context, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
            }
            val pendingIntent = PendingIntent.getActivity(
                context, 1, intent,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
            )

            val silenceIntent = Intent(context, AlarmActionReceiver::class.java).apply {
                action = AlarmActionReceiver.ACTION_SILENCE_ALARM
            }
            val silencePendingIntent = PendingIntent.getBroadcast(
                context, 2, silenceIntent,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
            )

            val builder = NotificationCompat.Builder(context, ALARM_CHANNEL_ID)
                .setSmallIcon(R.drawable.ic_launcher_foreground)
                .setContentTitle("SERVER UNREACHABLE ALARM")
                .setContentText(reason)
                .setStyle(NotificationCompat.BigTextStyle().bigText("Server HTTP host unreachable ($reason). Server may have restarted and rotated its URL."))
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setCategory(NotificationCompat.CATEGORY_ALARM)
                .setOnlyAlertOnce(true)
                .setSound(null)
                .setVibrate(longArrayOf(0L))
                .setContentIntent(pendingIntent)
                .setDeleteIntent(silencePendingIntent)
                .addAction(0, "Silence (5 min)", silencePendingIntent)
                .setAutoCancel(false)

            NotificationManagerCompat.from(context).notify(ALARM_NOTIFICATION_ID, builder.build())
        } catch (_: SecurityException) {
        }
    }

    fun cancelHostAlarmNotification(context: Context) {
        try {
            NotificationManagerCompat.from(context).cancel(ALARM_NOTIFICATION_ID)
        } catch (_: Exception) {
        }
    }
}
