package com.personalassistant.alarm

import java.time.ZoneId
import java.time.ZonedDateTime
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class AlarmMathTest {
    private val ktm = ZoneId.of("Asia/Kathmandu")
    private val ny = ZoneId.of("America/New_York")
    private fun ms(z: ZoneId, y: Int, mo: Int, d: Int, h: Int, mi: Int) =
        ZonedDateTime.of(y, mo, d, h, mi, 0, 0, z).toInstant().toEpochMilli()

    private fun spec(time: String, date: String? = null, days: String = "", enabled: Boolean = true) =
        AlarmSpec(1, 1, "Wake up", time, date, days, enabled, "default", null)

    @Test fun oneTimeInFuture() {
        val now = ms(ktm, 2026, 11, 27, 22, 0)
        assertEquals(ms(ktm, 2026, 11, 28, 6, 30), AlarmMath.nextTrigger(spec("06:30", "2026-11-28"), now, ktm))
    }

    @Test fun oneTimeInPastNeverRings() {
        val now = ms(ktm, 2026, 11, 28, 7, 0)
        assertNull(AlarmMath.nextTrigger(spec("06:30", "2026-11-28"), now, ktm))
    }

    @Test fun weekdaysSkipWeekend() {
        val fridayEvening = ms(ktm, 2026, 11, 27, 20, 0)          // Fri 27 Nov 2026
        assertEquals(ms(ktm, 2026, 11, 30, 6, 0),                // -> Mon 30 Nov
            AlarmMath.nextTrigger(spec("06:00", days = "0,1,2,3,4"), fridayEvening, ktm))
    }

    @Test fun sameDayIfStillAhead() {
        val mondayEarly = ms(ktm, 2026, 11, 30, 5, 0)
        assertEquals(ms(ktm, 2026, 11, 30, 6, 0), AlarmMath.nextTrigger(spec("06:00", days = "0"), mondayEarly, ktm))
    }

    @Test fun disabledNeverRings() {
        assertNull(AlarmMath.nextTrigger(spec("06:00", days = "0,1,2,3,4,5,6", enabled = false), 0L, ktm))
    }

    @Test fun wallClockKeptAcrossDst() {
        // New York springs forward on Sun 8 Mar 2026; a daily 07:00 alarm must still ring at 07:00 local.
        val sat = ms(ny, 2026, 3, 7, 8, 0)
        val next = AlarmMath.nextTrigger(spec("07:00", days = "0,1,2,3,4,5,6"), sat, ny)!!
        assertEquals(ms(ny, 2026, 3, 8, 7, 0), next)
    }
}
