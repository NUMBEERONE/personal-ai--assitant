package com.personalassistant.alarm

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/**
 * Local copy of everything the alarm needs. Alarms ring from THIS copy, so they keep working when
 * the backend, the PC or Ollama is off. Stored in app-private SharedPreferences (other apps can't
 * read it; on a rooted phone they could - see README security notes).
 */
class Store(ctx: Context) {
    private val p = ctx.getSharedPreferences("assistant_alarm", Context.MODE_PRIVATE)

    var serverUrl: String
        get() = p.getString("server_url", "") ?: ""
        set(v) = p.edit().putString("server_url", v.trimEnd('/')).apply()

    var token: String
        get() = p.getString("token", "") ?: ""
        set(v) = p.edit().putString("token", v).apply()

    var timezone: String
        get() = p.getString("timezone", java.util.TimeZone.getDefault().id) ?: "UTC"
        set(v) = p.edit().putString("timezone", v).apply()

    var defaultSnooze: Int
        get() = p.getInt("snooze", 9)
        set(v) = p.edit().putInt("snooze", v).apply()

    var lastNotificationId: Int
        get() = p.getInt("last_notification_id", 0)
        set(v) = p.edit().putInt("last_notification_id", v).apply()

    var lastSyncMillis: Long
        get() = p.getLong("last_sync", 0L)
        set(v) = p.edit().putLong("last_sync", v).apply()

    var eventsJson: String
        get() = p.getString("events", "[]") ?: "[]"
        set(v) = p.edit().putString("events", v).apply()

    /** Pending alarm reports (rang/snoozed/dismissed) to send when the server is reachable. */
    var outboxJson: String
        get() = p.getString("outbox", "[]") ?: "[]"
        set(v) = p.edit().putString("outbox", v).apply()

    fun saveAlarms(arr: JSONArray) = p.edit().putString("alarms", arr.toString()).apply()

    fun alarms(): List<AlarmSpec> {
        val arr = JSONArray(p.getString("alarms", "[]") ?: "[]")
        return (0 until arr.length()).map { i -> fromJson(arr.getJSONObject(i)) }
    }

    fun alarm(id: Int): AlarmSpec? = alarms().firstOrNull { it.id == id }

    fun paired() = serverUrl.isNotBlank() && token.isNotBlank()

    fun queueReport(alarmId: Int, action: String) {
        val arr = JSONArray(outboxJson)
        arr.put(JSONObject().put("alarm_id", alarmId).put("action", action))
        while (arr.length() > 50) arr.remove(0)
        outboxJson = arr.toString()
    }

    companion object {
        fun fromJson(o: JSONObject) = AlarmSpec(
            id = o.getInt("id"),
            version = o.optInt("version", 1),
            label = o.optString("label", "Wake up"),
            timeLocal = o.getString("time_local"),
            oneTimeDate = if (o.isNull("one_time_date")) null else o.optString("one_time_date"),
            days = o.optString("days", ""),
            enabled = o.optBoolean("enabled", true),
            sound = o.optString("sound", "default"),
            snoozeMinutes = if (o.isNull("snooze_minutes")) null else o.optInt("snooze_minutes"),
        )
    }
}
