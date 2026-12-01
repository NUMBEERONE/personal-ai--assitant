package com.personalassistant.alarm

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.VibrationEffect
import android.os.Vibrator
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat

/**
 * Rings the alarm: foreground service + full-screen notification + alarm-stream sound + vibration.
 * USAGE_ALARM audio plays even when media volume is muted (it follows the alarm volume).
 * Stops by itself after 10 minutes so a forgotten alarm can't drain the battery.
 */
class AlarmService : Service() {
    private var player: MediaPlayer? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private val handler = Handler(Looper.getMainLooper())

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopRinging()
            return START_NOT_STICKY
        }
        val alarmId = intent?.getIntExtra(AlarmScheduler.EXTRA_ALARM_ID, -1) ?: -1
        val label = Store(this).alarm(alarmId)?.label ?: "Wake up"
        ensureChannel(this)
        val notification = buildNotification(alarmId, label)
        ServiceCompat.startForeground(this, NOTIFICATION_ID, notification,
            if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK else 0)
        startRinging()
        handler.postDelayed({ stopRinging() }, 10 * 60_000L)
        return START_NOT_STICKY
    }

    private fun buildNotification(alarmId: Int, label: String): Notification {
        val ring = Intent(this, RingActivity::class.java).putExtra(AlarmScheduler.EXTRA_ALARM_ID, alarmId)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_USER_ACTION)
        val fullScreen = PendingIntent.getActivity(this, alarmId, ring, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        fun action(act: String, code: Int) = PendingIntent.getBroadcast(this, code,
            Intent(this, ActionReceiver::class.java).setAction(act).putExtra(AlarmScheduler.EXTRA_ALARM_ID, alarmId),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_lock_idle_alarm)
            .setContentTitle("⏰ $label")
            .setContentText("Tap to open")
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setOngoing(true)
            .setFullScreenIntent(fullScreen, true)
            .addAction(0, "Snooze", action(ActionReceiver.ACTION_SNOOZE, 700_000 + alarmId))
            .addAction(0, "Dismiss", action(ActionReceiver.ACTION_DISMISS, 800_000 + alarmId))
            .build()
    }

    private fun startRinging() {
        stopSound()
        val pm = getSystemService(PowerManager::class.java)
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "assistant:alarm").apply { acquire(10 * 60_000L) }
        val uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
            ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
        player = MediaPlayer().apply {
            setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build())
            runCatching { setDataSource(this@AlarmService, uri) }
            isLooping = true
            runCatching { prepare(); start() }
        }
        val vib = getSystemService(Vibrator::class.java)
        vib?.vibrate(VibrationEffect.createWaveform(longArrayOf(0, 800, 600), 0))
    }

    private fun stopSound() {
        player?.runCatching { stop(); release() }
        player = null
        getSystemService(Vibrator::class.java)?.cancel()
    }

    private fun stopRinging() {
        handler.removeCallbacksAndMessages(null)
        stopSound()
        wakeLock?.takeIf { it.isHeld }?.release()
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        stopSound()
        wakeLock?.takeIf { it.isHeld }?.release()
        super.onDestroy()
    }

    companion object {
        const val CHANNEL_ID = "alarms"
        const val NOTIFICATION_ID = 42
        const val ACTION_STOP = "com.personalassistant.alarm.STOP"

        fun ensureChannel(ctx: Context) {
            val nm = ctx.getSystemService(NotificationManager::class.java)
            if (nm.getNotificationChannel(CHANNEL_ID) == null) {
                nm.createNotificationChannel(NotificationChannel(CHANNEL_ID, "Alarms", NotificationManager.IMPORTANCE_HIGH).apply {
                    description = "Wake-up alarms"
                    setSound(null, null)            // the service plays the sound itself on the alarm stream
                    lockscreenVisibility = Notification.VISIBILITY_PUBLIC
                })
            }
            if (nm.getNotificationChannel(INFO_CHANNEL) == null) {
                nm.createNotificationChannel(NotificationChannel(INFO_CHANNEL, "Reminders", NotificationManager.IMPORTANCE_DEFAULT))
            }
        }

        const val INFO_CHANNEL = "reminders"

        fun stop(ctx: Context) = ctx.startService(Intent(ctx, AlarmService::class.java).setAction(ACTION_STOP))
    }
}
