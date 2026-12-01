package com.personalassistant.alarm

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.text.InputType
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import java.text.DateFormat
import java.util.Date
import java.util.concurrent.Executors
import org.json.JSONArray

/**
 * One simple screen: pairing, health checklist (permissions, battery), alarms + next 7 days,
 * and a small assistant chat. Built with plain views to keep the project dependency-light.
 */
class MainActivity : AppCompatActivity() {
    private val io = Executors.newSingleThreadExecutor()
    private lateinit var root: LinearLayout
    private lateinit var store: Store

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        store = Store(this)
        AlarmService.ensureChannel(this)
        root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(32, 32, 32, 32) }
        setContentView(ScrollView(this).apply { addView(root) })
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        }
        render()
    }

    override fun onResume() {
        super.onResume()
        if (store.paired()) {
            SyncWorker.schedulePeriodic(this)
            SyncWorker.runOnce(this)
            AlarmScheduler.rescheduleAll(this)
        }
        render()
    }

    private fun text(s: String, size: Float = 15f) = TextView(this).apply { text = s; textSize = size; setPadding(0, 8, 0, 8) }
    private fun button(label: String, onClick: () -> Unit) = Button(this).apply { text = label; setOnClickListener { onClick() } }

    private fun render() {
        root.removeAllViews()
        root.addView(text("⏰ Assistant Alarm", 24f))
        if (!store.paired()) renderPairing() else renderHome()
    }

    private fun renderPairing() {
        val url = EditText(this).apply { hint = "Server, e.g. http://192.168.1.20:8000"; setText(store.serverUrl) }
        val code = EditText(this).apply { hint = "6-digit code from the dashboard (Alarms › Pair a phone)"; inputType = InputType.TYPE_CLASS_NUMBER }
        val status = text("")
        root.addView(text("Pair with your assistant", 18f))
        root.addView(url); root.addView(code)
        root.addView(button("Pair") {
            status.text = "Pairing…"
            val u = url.text.toString().trim(); val c = code.text.toString().trim()
            io.execute {
                val result = runCatching { ApiClient(u).pair(c, Build.MODEL ?: "Android phone") }
                runOnUiThread {
                    result.onSuccess { token ->
                        store.serverUrl = u; store.token = token
                        SyncWorker.schedulePeriodic(this); SyncWorker.runOnce(this)
                        render()
                    }.onFailure { status.text = "Failed: ${it.message}" }
                }
            }
        })
        root.addView(status)
    }

    private fun renderHome() {
        // --- health checklist: the things that silently break alarms
        val pm = getSystemService(PowerManager::class.java)
        val checks = mutableListOf<Pair<String, (() -> Unit)?>>()
        if (!AlarmScheduler.canScheduleExact(this)) checks += "❌ Exact alarms not allowed — tap to allow" to {
            startActivity(Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM, Uri.parse("package:$packageName"))) }
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            checks += "❌ Notifications are off — the alarm screen can't show" to {
                startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName)) }
        if (Build.VERSION.SDK_INT >= 34 && !getSystemService(android.app.NotificationManager::class.java).canUseFullScreenIntent())
            checks += "⚠️ Full-screen alarm not allowed — tap to allow" to {
                startActivity(Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, Uri.parse("package:$packageName"))) }
        if (!pm.isIgnoringBatteryOptimizations(packageName))
            checks += "⚠️ Battery optimisation is on — some phones delay sync (alarms still ring). Tap to exempt" to {
                startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName"))) }
        root.addView(text(if (checks.isEmpty()) "✅ Alarm permissions OK" else "Fix these for reliable alarms:", 16f))
        checks.forEach { (label, action) -> root.addView(text(label).apply { action?.let { a -> setOnClickListener { a() } } }) }

        val last = if (store.lastSyncMillis > 0) DateFormat.getDateTimeInstance().format(Date(store.lastSyncMillis)) else "never"
        root.addView(text("Server: ${store.serverUrl}\nLast sync: $last"))
        root.addView(button("Sync now") { SyncWorker.runOnce(this); root.postDelayed({ render() }, 2500) })

        root.addView(text("Alarms (stored on this phone)", 18f))
        val alarms = store.alarms()
        if (alarms.isEmpty()) root.addView(text("No alarms yet — create one on the dashboard or ask the assistant."))
        alarms.forEach { a ->
            val whenTxt = a.oneTimeDate ?: a.days.split(",").mapNotNull { it.toIntOrNull() }
                .joinToString(" ") { listOf("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[it] }
            root.addView(text("${if (a.enabled) "🔔" else "🔕"} ${a.timeLocal}  ${a.label}  ($whenTxt)"))
        }

        root.addView(text("Next 7 days", 18f))
        val evs = JSONArray(store.eventsJson)
        if (evs.length() == 0) root.addView(text("Nothing scheduled."))
        for (i in 0 until minOf(evs.length(), 40)) {
            val e = evs.getJSONObject(i)
            val start = e.optString("start")
            root.addView(text("${start.take(10)} ${start.drop(11).take(5)}  ${e.optString("title")}"))
        }

        root.addView(text("Ask your assistant", 18f))
        val input = EditText(this).apply { hint = "What do I have tomorrow?" }
        val answer = text("")
        val proposals = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        root.addView(input)
        root.addView(button("Send") {
            val msg = input.text.toString().trim(); if (msg.isEmpty()) return@button
            answer.text = "Thinking…"; proposals.removeAllViews()
            io.execute {
                val r = runCatching { ApiClient(store.serverUrl, store.token).chat(msg) }
                runOnUiThread {
                    r.onSuccess { res ->
                        answer.text = res.optString("reply") + (res.optString("notice").takeIf { it.isNotBlank() }?.let { "\n\n$it" } ?: "")
                        val props = res.optJSONArray("proposals") ?: JSONArray()
                        for (i in 0 until props.length()) {
                            val p = props.getJSONObject(i)
                            proposals.addView(button("Apply: ${p.optString("summary")}") {
                                io.execute {
                                    val a = runCatching { ApiClient(store.serverUrl, store.token).applyProposal(p.getString("id")) }
                                    runOnUiThread {
                                        answer.text = a.fold({ it.optString("message") }, { "Failed: ${it.message}" })
                                        SyncWorker.runOnce(this)
                                    }
                                }
                            })
                        }
                    }.onFailure { answer.text = "Can't reach the assistant (${it.message}). Your alarms still work offline." }
                }
            }
        })
        root.addView(answer); root.addView(proposals)

        root.addView(View(this).apply { minimumHeight = 48 })
        root.addView(button("Unpair this phone") { store.token = ""; render() })
    }
}
