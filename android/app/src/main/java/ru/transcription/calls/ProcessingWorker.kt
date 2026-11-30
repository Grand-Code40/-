package ru.transcription.calls

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.Uri
import androidx.work.*
import java.util.concurrent.CancellationException

class ProcessingWorker(context: Context, parameters: WorkerParameters) : Worker(context, parameters) {
    override fun doWork(): Result {
        val store = RecordingStore.get(applicationContext)
        while (!isStopped) {
            val record = store.list().lastOrNull { it.status in listOf("QUEUED", "PROCESSING") } ?: return Result.success()
            try {
                setForegroundAsync(ForegroundInfo(210, notification("Готовлю русский текст на телефоне", record.id, true), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)).get()
                store.update(record.id) { it.copy(status = "PROCESSING", error = "") }
                GigaAmTranscriber(applicationContext).use { engine ->
                    val result = engine.transcribe(store.audio(record.id), { isStopped })
                    if (isStopped) throw CancellationException()
                    if (CaptureSafety.hasTranscript(result.text)) {
                        store.saveText(record.id, result.text)
                        store.update(record.id) { it.copy(status = "READY", durationMs = result.durationMs) }
                    } else store.update(record.id) { it.copy(status = "NO_SPEECH", durationMs = result.durationMs, error = "Речь не распознана. Аудио сохранено, можно прослушать запись и повторить обработку.") }
                }
                val updated = store.read(record.id)
                if (updated?.status != "READY") announce("Речь не распознана · Аудио сохранено", record.id)
                else {
                    runCatching { UploadWorker.enqueue(applicationContext, record.id) }
                    if (updated.upload.consent != "ASK") announce("Текст готов на телефоне", record.id)
                }
            } catch (_: CancellationException) {
                store.update(record.id) { it.copy(status = "QUEUED") }
                return Result.retry()
            } catch (e: Throwable) {
                if (e is ThreadDeath) throw e
                store.update(record.id) { it.copy(status = "ERROR", error = "Не удалось подготовить текст. Аудио сохранено. ${e.javaClass.simpleName}: ${e.message.orEmpty().take(180)}") }
                announce("Не удалось подготовить текст · Аудио сохранено", record.id)
            }
        }
        return Result.retry()
    }
    private fun notification(text: String, id: String, ongoing: Boolean): Notification {
        val detail = Intent(applicationContext, MainActivity::class.java).setData(Uri.parse("transcription://result/$id")).putExtra("recordId", id)
        val open = PendingIntent.getActivity(applicationContext, 210, detail, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(applicationContext, if (ongoing) "processing" else "results").setSmallIcon(R.drawable.ic_transcript)
            .setContentTitle("Транскрипция").setContentText(text).setContentIntent(open).setOngoing(ongoing).setAutoCancel(!ongoing).build()
    }
    private fun announce(text: String, id: String) {
        runCatching { applicationContext.getSystemService(NotificationManager::class.java).notify("result:$id", 210, notification(text, id, false)) }
    }
    companion object {
        fun enqueue(context: Context) {
            WorkManager.getInstance(context).enqueueUniqueWork("local-asr", ExistingWorkPolicy.APPEND_OR_REPLACE,
                OneTimeWorkRequestBuilder<ProcessingWorker>().build())
        }
    }
}
