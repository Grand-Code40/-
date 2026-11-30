package ru.transcription.calls

import android.content.Context
import org.json.JSONObject
import java.util.UUID

/** No access/refresh token is persisted here. Play services owns its credentials. */
class DriveSettings(context: Context) {
    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences("drive", Context.MODE_PRIVATE)
    fun selection(): DriveSelection? = configuration()?.selection
    fun configuration(): DriveConfiguration? = synchronized(lock) {
        runCatching {
            val selected = prefs.getString("selection", null)?.let { DriveSelection.from(JSONObject(it)) } ?: return@synchronized null
            if (selected.accountId.isBlank() || selected.rootId.isBlank() || selected.callsId.isBlank()) return@synchronized null
            var generation = prefs.getString("generation", null)
            if (generation.isNullOrBlank()) {
                generation = UUID.randomUUID().toString()
                check(prefs.edit().putString("generation", generation).commit())
            }
            DriveConfiguration(selected, generation!!)
        }.getOrNull() // Unreadable settings must never fall back to a record's old destination.
    }
    fun save(selection: DriveSelection) = synchronized(lock) {
        require(selection.accountId.isNotBlank() && selection.rootId.isNotBlank() && selection.callsId.isNotBlank())
        val old = configuration()
        val next = DriveConfiguration.select(old, selection)
        check(prefs.edit().putString("selection", selection.json().toString()).putString("generation", next.generation).commit())
        if (next.generation != old?.generation) RecordingStore.get(app).list().filter { it.upload.consent == "SEND" && it.upload.status != "DONE" }.forEach { r ->
            RecordingStore.get(app).updateUpload(r.id, r.upload.revision) { it.copy(status = "DESTINATION", revision = UUID.randomUUID().toString(), error = "Изменились настройки Диска. Подтвердите папку для этой записи.") }
            UploadWorker.cancel(app, r.id, r.upload.revision)
        }
    }
    fun draft(): DriveSelection? = runCatching { prefs.getString("draft", null)?.let { DriveSelection.from(JSONObject(it)) } }.getOrNull()
    fun draft(value: DriveSelection?) { check(prefs.edit().putString("draft", value?.json()?.toString()).commit()) }
    var mode: String
        get() = prefs.getString("mode", "").orEmpty()
        set(value) { check(prefs.edit().putString("mode", value).commit()) }
    companion object { internal val lock = Any() }
}
