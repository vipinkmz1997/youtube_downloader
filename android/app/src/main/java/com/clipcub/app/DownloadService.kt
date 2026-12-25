package com.clipcub.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** Keeps the app alive, with a notification, while there is work in the queue. */
class DownloadService : Service() {
    private var scope: CoroutineScope? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForeground(1, build(this, "Getting ready…"), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        if (scope == null) {
            scope = CoroutineScope(SupervisorJob() + Dispatchers.Main).also {
                it.launch {
                    while (Downloads.busy) {
                        val jobs = Store.jobs.value
                        val running = jobs.count { j -> j.state == State.RUNNING }
                        val text = when {
                            running > 0 -> "Downloading $running"
                            jobs.any { j -> j.state == State.SCHEDULED } -> "Waiting to start a later download"
                            else -> "Waiting"
                        }
                        getSystemService(NotificationManager::class.java).notify(1, build(this@DownloadService, text))
                        delay(1500)
                    }
                    stopSelf()
                }
            }
        }
        return START_NOT_STICKY
    }

    // Android limits how long this kind of service may run each day
    override fun onTimeout(startId: Int, fgsType: Int) {
        stopSelf()
    }

    override fun onDestroy() {
        scope?.cancel()
        scope = null
        super.onDestroy()
    }

    companion object {
        private const val CHANNEL = "downloads"
        private const val DONE = "finished"

        fun channels(context: Context) {
            val manager = context.getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(
                NotificationChannel(CHANNEL, "Downloads in progress", NotificationManager.IMPORTANCE_LOW)
            )
            manager.createNotificationChannel(
                NotificationChannel(DONE, "Finished downloads", NotificationManager.IMPORTANCE_DEFAULT)
            )
        }

        fun wake(context: Context) {
            try {
                ContextCompat.startForegroundService(context, Intent(context, DownloadService::class.java))
            } catch (e: IllegalStateException) {
                // not allowed from the background; downloads continue while the app is alive
            }
        }

        fun finished(context: Context, title: String) {
            context.getSystemService(NotificationManager::class.java)
                .notify(title.hashCode(), build(context, title, DONE, "Saved to Downloads/Clipcub"))
        }

        private fun build(context: Context, text: String, channel: String = CHANNEL, title: String? = null): Notification {
            val open = PendingIntent.getActivity(
                context, 0, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE
            )
            return Notification.Builder(context, channel)
                .setSmallIcon(R.drawable.ic_download)
                .setContentTitle(title ?: "Clipcub")
                .setContentText(text)
                .setContentIntent(open)
                .setAutoCancel(channel == DONE)
                .build()
        }
    }
}
