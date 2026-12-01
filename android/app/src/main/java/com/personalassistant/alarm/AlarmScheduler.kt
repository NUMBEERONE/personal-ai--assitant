package com.personalassistant.alarm

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.Log
import java.time.ZoneId

/**
 * Schedules every enabled alarm with AlarmManager.setAlarmClock():
 *  - exact, and allowed to fire in Doze (it's the API built-in clock apps use);
 *  - shows the alarm icon in the status bar, so the user can see it's set.
 * Re-run after every sync, boot, app update, time/time-zone change and after each ring.
 */
object AlarmScheduler {
    private const val TAG = "AlarmScheduler"
    const val EXTRA_ALARM_ID = "alarm_id"
    const val EXTRA_SNOOZE = "snooze"

    fun canScheduleExact(ctx: Context): Boolean {
        val am = ctx.getSystemService(AlarmManager::class.java)
        return Build.VERSION.SDK_INT < Build.VERSION_CODES.S || am.canScheduleExactAlarms()
    }

    private fun pending(ctx: Context, alarmId: Int, snooze: Boolean, create: Boolean): PendingIntent? {
        val intent = Intent(ctx, AlarmReceiver::class.java)
            .putExtra(EXTRA_ALARM_ID, alarmId).putExtra(EXTRA_SNOOZE, snooze)
        val flags = PendingIntent.FLAG_IMMUTABLE or
            (if (create) PendingIntent.FLAG_UPDATE_CURRENT else PendingIntent.FLAG_NO_CREATE)
        return PendingIntent.getBroadcast(ctx, AlarmMath.requestCode(alarmId, snooze), intent, flags)
    }

    private fun showIntent(ctx: Context): PendingIntent =
        PendingIntent.getActivity(ctx, 1, Intent(ctx, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)

    /** Cancel alarms that disappeared and (re)schedule the rest. Returns how many are armed. */
    fun rescheduleAll(ctx: Context, previousIds: Set<Int> = emptySet()): Int {
        val store = Store(ctx)
        val am = ctx.getSystemService(AlarmManager::class.java)
        val zone = runCatching { ZoneId.of(store.timezone) }.getOrDefault(ZoneId.systemDefault())
        val now = System.currentTimeMillis()
        val alarms = store.alarms()
        (previousIds - alarms.map { it.id }.toSet()).forEach { cancel(ctx, it) }
        var armed = 0
        for (a in alarms) {
            val at = AlarmMath.nextTrigger(a, now, zone)
            if (at == null) {
                cancel(ctx, a.id)
                continue
            }
            if (!canScheduleExact(ctx)) {
                Log.w(TAG, "Exact alarm permission missing - alarms may be late")
            }
            try {
                am.setAlarmClock(AlarmManager.AlarmClockInfo(at, showIntent(ctx)), pending(ctx, a.id, false, true)!!)
                armed++
            } catch (e: SecurityException) {
                // Permission revoked: fall back to an inexact-but-allowed alarm rather than nothing.
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pending(ctx, a.id, false, true)!!)
                armed++
            }
        }
        return armed
    }

    fun scheduleSnooze(ctx: Context, alarmId: Int, minutes: Int) {
        val am = ctx.getSystemService(AlarmManager::class.java)
        val at = System.currentTimeMillis() + minutes * 60_000L
        am.setAlarmClock(AlarmManager.AlarmClockInfo(at, showIntent(ctx)), pending(ctx, alarmId, true, true)!!)
    }

    fun cancel(ctx: Context, alarmId: Int) {
        val am = ctx.getSystemService(AlarmManager::class.java)
        listOf(false, true).forEach { snooze -> pending(ctx, alarmId, snooze, false)?.let { am.cancel(it); it.cancel() } }
    }
}
