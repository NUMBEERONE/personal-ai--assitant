package com.personalassistant.alarm

import android.content.Context
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit
import org.json.JSONArray

/**
 * Pulls alarms/events/notifications from the backend (every 15 min - Android's minimum for
 * periodic work - plus on demand), saves them locally and re-arms the alarms. If the server is
 * unreachable nothing changes: the alarms already armed keep ringing from the local copy.
 */
class SyncWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {

    override suspend fun doWork(): Result {
        val store = Store(applicationContext)
        if (!store.paired()) return Result.success()
        val api = ApiClient(store.serverUrl, store.token)
        return try {
            flushOutbox(store, api)
            val data = api.sync(store.lastNotificationId)
            val previous = store.alarms().map { it.id }.toSet()
            store.timezone = data.optString("timezone", store.timezone)
            store.defaultSnooze = data.optInt("snooze_minutes", store.defaultSnooze)
            store.saveAlarms(data.getJSONArray("alarms"))
            store.eventsJson = data.optJSONArray("events")?.toString() ?: "[]"
            store.lastSyncMillis = System.currentTimeMillis()
            AlarmScheduler.rescheduleAll(applicationContext, previous)
            showNotifications(store, data.optJSONArray("notifications") ?: JSONArray())
            Result.success()
        } catch (e: ApiClient.ApiError) {
            Log.w(TAG, "Sync rejected: ${e.code}")
            if (e.code == 401) Result.failure() else Result.retry()     // 401 = device was revoked
        } catch (e: Exception) {
            Log.w(TAG, "Sync failed: ${e.javaClass.simpleName}")
            Result.retry()
        }
    }

    private fun flushOutbox(store: Store, api: ApiClient) {
        val arr = JSONArray(store.outboxJson)
        val left = JSONArray()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            runCatching { api.reportAlarm(o.getInt("alarm_id"), o.getString("action")) }.onFailure { left.put(o) }
        }
        store.outboxJson = left.toString()
    }

    private fun showNotifications(store: Store, arr: JSONArray) {
        AlarmService.ensureChannel(applicationContext)
        val nm = NotificationManagerCompat.from(applicationContext)
        for (i in 0 until arr.length()) {
            val n = arr.getJSONObject(i)
            val id = n.getInt("id")
            if (id <= store.lastNotificationId) continue
            store.lastNotificationId = id
            if (!nm.areNotificationsEnabled()) continue
            val notif = NotificationCompat.Builder(applicationContext, AlarmService.INFO_CHANNEL)
                .setSmallIcon(android.R.drawable.ic_popup_reminder)
                .setContentTitle(n.optString("title"))
                .setStyle(NotificationCompat.BigTextStyle().bigText(n.optString("body")))
                .setAutoCancel(true).build()
            try { nm.notify(10_000 + (id % 50_000), notif) } catch (_: SecurityException) { }
        }
    }

    companion object {
        private const val TAG = "SyncWorker"
        private val NET = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

        fun schedulePeriodic(ctx: Context) {
            WorkManager.getInstance(ctx).enqueueUniquePeriodicWork("sync", ExistingPeriodicWorkPolicy.KEEP,
                PeriodicWorkRequestBuilder<SyncWorker>(15, TimeUnit.MINUTES).setConstraints(NET).build())
        }

        fun runOnce(ctx: Context) {
            WorkManager.getInstance(ctx).enqueueUniqueWork("sync-now", ExistingWorkPolicy.REPLACE,
                OneTimeWorkRequestBuilder<SyncWorker>().setConstraints(NET).build())
        }
    }
}
