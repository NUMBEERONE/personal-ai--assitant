package com.personalassistant.alarm

import android.app.Activity
import android.app.KeyguardManager
import android.graphics.Color
import android.os.Bundle
import android.view.Gravity
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import java.time.LocalTime
import java.time.format.DateTimeFormatter

/** Full-screen alarm UI (shown over the lock screen). */
class RingActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (android.os.Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true)
            setTurnScreenOn(true)
        } else {
            @Suppress("DEPRECATION")
            window.addFlags(android.view.WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or
                android.view.WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON)
        }
        getSystemService(KeyguardManager::class.java)?.requestDismissKeyguard(this, null)

        val id = intent.getIntExtra(AlarmScheduler.EXTRA_ALARM_ID, -1)
        val label = Store(this).alarm(id)?.label ?: "Wake up"
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.parseColor("#0F1115"))
            setPadding(48, 48, 48, 48)
        }
        root.addView(TextView(this).apply {
            text = LocalTime.now().format(DateTimeFormatter.ofPattern("HH:mm"))
            textSize = 64f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
        })
        root.addView(TextView(this).apply {
            text = label; textSize = 22f; setTextColor(Color.LTGRAY); gravity = Gravity.CENTER
            setPadding(0, 16, 0, 64)
        })
        root.addView(Button(this).apply {
            text = "Snooze"; textSize = 20f
            setOnClickListener { ActionReceiver.handle(this@RingActivity, ActionReceiver.ACTION_SNOOZE, id); finish() }
        })
        root.addView(Button(this).apply {
            text = "Dismiss"; textSize = 20f
            setOnClickListener { ActionReceiver.handle(this@RingActivity, ActionReceiver.ACTION_DISMISS, id); finish() }
        })
        setContentView(root)
    }
}
