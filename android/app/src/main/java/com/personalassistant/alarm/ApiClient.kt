package com.personalassistant.alarm

import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import org.json.JSONObject

/** Tiny blocking HTTP client (call from a background thread / Worker). */
class ApiClient(private val baseUrl: String, private val token: String = "") {

    class ApiError(val code: Int, message: String) : IOException(message)

    private fun request(method: String, path: String, body: JSONObject? = null): JSONObject {
        val conn = (URL(baseUrl.trimEnd('/') + path).openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = 8000
            readTimeout = if (path.startsWith("/api/chat")) 120_000 else 15_000
            setRequestProperty("Accept", "application/json")
            if (token.isNotBlank()) setRequestProperty("Authorization", "Bearer $token")
            if (body != null) {
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
                outputStream.use { it.write(body.toString().toByteArray()) }
            }
        }
        try {
            val code = conn.responseCode
            val text = (if (code in 200..299) conn.inputStream else conn.errorStream)
                ?.bufferedReader()?.use { it.readText() } ?: ""
            if (code !in 200..299) {
                val detail = runCatching { JSONObject(text).optString("detail") }.getOrNull() ?: text
                throw ApiError(code, detail.ifBlank { "HTTP $code" })
            }
            return if (text.isBlank()) JSONObject() else JSONObject(text)
        } finally {
            conn.disconnect()
        }
    }

    fun pair(code: String, name: String): String =
        request("POST", "/api/devices/pair", JSONObject().put("code", code).put("name", name)).getString("token")

    fun sync(sinceNotification: Int): JSONObject = request("GET", "/api/mobile/sync?since_notification=$sinceNotification")

    fun reportAlarm(alarmId: Int, action: String) {
        request("POST", "/api/mobile/alarm-event", JSONObject().put("alarm_id", alarmId).put("action", action))
    }

    fun chat(message: String): JSONObject = request("POST", "/api/chat", JSONObject().put("message", message))

    fun applyProposal(id: String): JSONObject = request("POST", "/api/chat/apply", JSONObject().put("proposal_id", id))

    fun createEvent(title: String, date: String, start: String, end: String): JSONObject =
        request("POST", "/api/events", JSONObject().put("title", title).put("date", date).put("start", start).put("end", end))
}
