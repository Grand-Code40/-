package ru.transcription.calls

import android.content.Context
import android.util.AtomicFile
import org.json.JSONObject
import java.io.File
import java.util.UUID

data class CallRecord(
    val id: String,
    val created: Long,
    val status: String,
    val durationMs: Long = 0,
    val error: String = "",
    val signal: Boolean = false,
    val upload: UploadState = UploadState(),
    val source: CallSource = CallSource.SIM,
) {
    val canProcess: Boolean get() = !source.isMessenger || signal
}

/** Atomic metadata and complete TXT; original audio is retained on every ASR failure. */
class RecordingStore private constructor(context: Context) {
    private val root = File(context.filesDir, "calls").apply { mkdirs() }
    private fun dir(id: String): File {
        require(id.matches(Regex("[a-f0-9-]{36}")))
        return File(root, id)
    }
    fun audio(id: String) = File(dir(id), "audio.wav")
    fun text(id: String) = File(dir(id), "text.txt")
    @Synchronized fun list(): List<CallRecord> = root.listFiles()?.filter { it.isDirectory }?.mapNotNull { read(it.name) }?.sortedByDescending { it.created } ?: emptyList()
    @Synchronized fun read(id: String): CallRecord? = runCatching {
        val json = JSONObject(String(AtomicFile(File(dir(id), "record.json")).readFully(), Charsets.UTF_8))
        CallRecord(id, json.getLong("created"), json.getString("status"), json.optLong("durationMs"), json.optString("error"), json.optBoolean("signal"),
            UploadState.from(json.optJSONObject("upload"), id), CallSource.fromArchive(json.optString("source")))
    }.getOrNull()
    @Synchronized fun create(source: CallSource = CallSource.SIM): CallRecord {
        val r = CallRecord(UUID.randomUUID().toString(), System.currentTimeMillis(), "CAPTURING", source = source)
        dir(r.id).mkdirs()
        save(r)
        return r
    }
    @Synchronized fun update(id: String, transform: (CallRecord) -> CallRecord): CallRecord? {
        val current = read(id) ?: return null
        return transform(current).also(::save)
    }
    @Synchronized fun updateUpload(id: String, revision: String, transform: (UploadState) -> UploadState): Boolean {
        val current = read(id) ?: return false
        if (current.upload.revision != revision) return false
        save(current.copy(upload = transform(current.upload)))
        return true
    }
    @Synchronized fun decideUpload(id: String, revision: String, transform: (UploadState) -> UploadState?): Boolean {
        val current = read(id) ?: return false
        if (!current.canProcess || revision.isBlank() || current.upload.revision != revision) return false
        val next = transform(current.upload) ?: return false
        save(current.copy(upload = next))
        return true
    }
    private fun save(r: CallRecord) {
        val data = JSONObject().put("id", r.id).put("created", r.created).put("status", r.status)
            .put("durationMs", r.durationMs).put("error", r.error).put("signal", r.signal)
            .put("upload", r.upload.json()).put("source", r.source.name).toString()
        atomicWrite(File(dir(r.id), "record.json"), data)
    }
    @Synchronized fun saveText(id: String, value: String) = atomicWrite(text(id), value)
    @Synchronized fun remove(id: String): Boolean {
        val r = read(id) ?: return false
        if (r.status !in listOf("READY", "ERROR", "NO_SPEECH") || r.upload.consent == "SEND" && r.upload.status != "DONE") return false
        return dir(id).deleteRecursively()
    }
    fun recoverInterrupted() {
        list().filter { it.status in listOf("CAPTURING", "CLOSING") }.forEach { r ->
            val duration = runCatching { WaveWriter.repair(audio(r.id)) }.getOrDefault(0)
            update(r.id) { it.copy(status = if (duration > 0 && it.signal) "QUEUED" else "ERROR", durationMs = duration,
                error = "Запись прервалась вместе с процессом. Доступное аудио сохранено.") }
        }
    }
    private fun atomicWrite(file: File, text: String) {
        val atomic = AtomicFile(file)
        val output = atomic.startWrite()
        try { output.write(text.toByteArray(Charsets.UTF_8)); atomic.finishWrite(output) }
        catch (e: Exception) { atomic.failWrite(output); throw e }
    }
    companion object {
        @Volatile private var instance: RecordingStore? = null
        fun get(context: Context): RecordingStore = instance ?: synchronized(this) {
            instance ?: RecordingStore(context.applicationContext).also { instance = it }
        }
    }
}
