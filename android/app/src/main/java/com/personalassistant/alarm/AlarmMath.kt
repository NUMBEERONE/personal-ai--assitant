package com.personalassistant.alarm

import java.time.DayOfWeek
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.time.ZonedDateTime

/** Pure logic (no Android APIs) so it can be unit-tested on the JVM: `gradlew test`. */
data class AlarmSpec(
    val id: Int,
    val version: Int,
    val label: String,
    val timeLocal: String,        // "HH:MM" in the backend user's time zone
    val oneTimeDate: String?,     // "YYYY-MM-DD" for one-time alarms
    val days: String,             // "0,1,2,3,4" (Mon=0) for repeating alarms
    val enabled: Boolean,
    val sound: String,
    val snoozeMinutes: Int?,
)

object AlarmMath {
    /**
     * Next ring instant (epoch millis) strictly after [nowMillis], or null if it never rings again.
     * Times are interpreted in [zone] (the schedule's time zone from the server), so a 06:30 alarm
     * stays 06:30 on the wall clock across daylight-saving changes.
     */
    fun nextTrigger(a: AlarmSpec, nowMillis: Long, zone: ZoneId): Long? {
        if (!a.enabled) return null
        val parts = a.timeLocal.split(":")
        if (parts.size != 2) return null
        val time = LocalTime.of(parts[0].toInt(), parts[1].toInt())
        val now = ZonedDateTime.ofInstant(java.time.Instant.ofEpochMilli(nowMillis), zone)

        if (!a.oneTimeDate.isNullOrBlank()) {
            val at = ZonedDateTime.of(LocalDate.parse(a.oneTimeDate), time, zone)
            return if (at.toInstant().toEpochMilli() > nowMillis) at.toInstant().toEpochMilli() else null
        }
        val days = a.days.split(",").mapNotNull { it.trim().toIntOrNull() }.filter { it in 0..6 }.toSet()
        if (days.isEmpty()) return null
        for (i in 0..7) {
            val d = now.toLocalDate().plusDays(i.toLong())
            val mondayZero = d.dayOfWeek.value - DayOfWeek.MONDAY.value   // Mon=0 .. Sun=6
            if (mondayZero !in days) continue
            val at = ZonedDateTime.of(d, time, zone)
            if (at.toInstant().toEpochMilli() > nowMillis) return at.toInstant().toEpochMilli()
        }
        return null
    }

    /** Stable PendingIntent request code per alarm (snoozes use a separate range). */
    fun requestCode(alarmId: Int, snooze: Boolean = false) = if (snooze) 500_000 + alarmId else 100_000 + alarmId
}
