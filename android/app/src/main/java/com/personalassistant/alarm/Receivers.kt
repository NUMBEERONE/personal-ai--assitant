package com.personalassistant.alarm

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.core.content.ContextCompat

/** Fired by AlarmManager at ring time: start the ringing service and arm the next occurrence. */
class AlarmReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        val id = intent.getIntExtra(AlarmScheduler.EXTRA_ALARM_ID, -1)
        if (id < 0) return
        val store = Store(ctx)
        if (store.alarm(id)?.enabled == false) return       // disabled since it was scheduled
        ContextCompat.startForegroundService(ctx, Intent(ctx, AlarmService::class.java)
            .putExtra(AlarmScheduler.EXTRA_ALARM_ID, id))
        store.queueReport(id, "rang")
        AlarmScheduler.rescheduleAll(ctx)                    // repeating alarms: arm the next day
    }
}

/** Snooze / Dismiss from the notification or the ring screen. */
class ActionReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        val id = intent.getIntExtra(AlarmScheduler.EXTRA_ALARM_ID, -1)
        handle(ctx, intent.action, id)
    }

    companion object {
        const val ACTION_SNOOZE = "com.personalassistant.alarm.SNOOZE"
        const val ACTION_DISMISS = "com.personalassistant.alarm.DISMISS"

        fun handle(ctx: Context, action: String?, id: Int) {
            val store = Store(ctx)
            AlarmService.stop(ctx)
            when (action) {
                ACTION_SNOOZE -> {
                    val minutes = store.alarm(id)?.snoozeMinutes ?: store.defaultSnooze
                    AlarmScheduler.scheduleSnooze(ctx, id, minutes)
                    store.queueReport(id, "snoozed")
                }
                ACTION_DISMISS -> store.queueReport(id, "dismissed")
            }
            SyncWorker.runOnce(ctx)  // deliver the report soon (best effort)
        }
    }
}

/** Re-arm everything after reboot, app update, clock/time-zone change or permission change. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        AlarmScheduler.rescheduleAll(ctx)
        SyncWorker.schedulePeriodic(ctx)
    }
}
