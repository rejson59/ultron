package dev.ultron.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.os.Build
import android.os.IBinder

/**
 * Keeps the phone's agent alive when the screen is off.
 *
 * Without a foreground service Android kills the process a few minutes after
 * the user leaves the app — which would make "ask my phone to do something"
 * fail exactly when it is most useful. The notification is the price of that
 * reliability, and it is deliberately visible: the user should always be able
 * to see that the agent is running.
 */
class UltronService : Service() {

    override fun onCreate() {
        super.onCreate()
        val channelId = "ultron-agent"
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val manager = getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(
                NotificationChannel(channelId, "Ultron", NotificationManager.IMPORTANCE_LOW).apply {
                    description = "Agent działa na tym telefonie"
                }
            )
        }
        val notification = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, channelId)
                .setContentTitle("Ultron działa")
                .setContentText("Agent jest gotowy — także gdy ekran jest zgaszony.")
                .setSmallIcon(android.R.drawable.stat_notify_sync)
                .setOngoing(true)
                .build()
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
                .setContentTitle("Ultron działa")
                .setSmallIcon(android.R.drawable.stat_notify_sync)
                .setOngoing(true)
                .build()
        }
        startForeground(1, notification)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_STICKY

    override fun onBind(intent: Intent?): IBinder? = null
}
