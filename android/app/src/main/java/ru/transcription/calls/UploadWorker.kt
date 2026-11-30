package ru.transcription.calls

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import androidx.work.*
import java.io.IOException
import java.text.SimpleDateFormat
import java.util.*
import java.util.concurrent.CancellationException
import java.util.concurrent.TimeUnit

class UploadWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val id = inputData.getString("recordId") ?: return Result.success()
        val revision = inputData.getString("revision")?.takeIf { it.isNotBlank() } ?: return Result.success()
        val generation = inputData.getString("configGeneration")?.takeIf { it.isNotBlank() } ?: return Result.success()
        val store = RecordingStore.get(applicationContext)
        val settings = DriveSettings(applicationContext)
        val record = store.read(id) ?: return Result.success()
        if (!DriveConsent.canRun(record.status, record.upload, settings.configuration(), revision, generation)) return Result.success()
        fun guard() = synchronized(DriveSettings.lock) {
            val current = store.read(id) ?: throw CancellationException()
            if (isStopped || !DriveConsent.canRun(current.status, current.upload, settings.configuration(), revision, generation)) throw CancellationException()
        }
        fun save(state: UploadState) = synchronized(DriveSettings.lock) {
            guard()
            if (!store.updateUpload(id, revision) { state }) throw CancellationException()
        }
        var accessToken: String? = null
        try {
            guard()
            val target = record.upload.target!!
            require(target.callsId.isNotBlank())
            val notificationId = 0x01000000 or (id.hashCode() and 0x00ffffff)
            setForegroundAsync(ForegroundInfo(notificationId, notification("Отправляю аудио и текст · ${target.email}", id, true), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)).get()
            synchronized(DriveSettings.lock) { guard(); store.updateUpload(id, revision) { it.copy(status = "UPLOADING", error = "") } }
            guard()
            val token = DriveAuth.token(applicationContext, target.email)
            accessToken = token
            guard()
            val api = DriveApi(token, guard = ::guard)
            DriveTransfer(api).run(store.read(id)!!.upload,
                SimpleDateFormat("yyyy-MM-dd_HH-mm-ss", Locale.ROOT).format(Date(record.created)) + "_" + id.take(8),
                store.audio(id), store.text(id), ::save, ::guard)
            synchronized(DriveSettings.lock) {
                if (store.read(id)?.upload?.revision == revision) {
                    CloudNotifications.dismiss(applicationContext, id)
                    announce("Аудио и текст на Google Диске", id)
                }
            }
            return Result.success()
        } catch (_: CancellationException) {
            if (isStopped) store.updateUpload(id, revision) { if (it.status == "UPLOADING") it.copy(status = "WAIT_NETWORK") else it }
            return Result.success()
        } catch (e: Exception) {
            val cause = generateSequence<Throwable>(e) { it.cause }.last()
            if (cause is DriveHttpException && cause.code == 401) accessToken?.let { token ->
                runCatching { DriveAuth.clearRejectedToken(applicationContext, token) }
            }
            val (status, message) = when {
                cause is java.util.concurrent.TimeoutException || cause is com.google.android.gms.common.api.ApiException && cause.statusCode in listOf(7, 8, 14, 15, 17) ->
                    "WAIT_NETWORK" to "Google временно недоступен. Повторю при доступном соединении."
                cause is DriveAuthRequired || cause is com.google.android.gms.common.api.ApiException || cause is DriveHttpException && cause.code == 401 ->
                    "AUTH" to "Нужен вход в ${record.upload.target?.email}. Откройте запись и нажмите «Войти и повторить»."
                cause is DriveDestinationException -> "DESTINATION" to (cause.message ?: "Проверьте выбранную папку")
                cause is DriveLocalFilesException -> "ERROR" to cause.message.orEmpty()
                cause is DriveHttpException && cause.code == 403 -> "ERROR" to "Google Диск не разрешил отправку. Проверьте доступ к папке и свободное место."
                cause is DriveHttpException && cause.code in 400..499 && cause.code != 429 -> "ERROR" to "Google Диск отклонил запрос (${cause.code}). Исходные файлы сохранены."
                cause is IOException -> "WAIT_NETWORK" to "Не удалось завершить отправку. Повторю при доступном соединении."
                else -> "ERROR" to "Не удалось запустить отправку. Аудио и текст сохранены на телефоне."
            }
            if (!store.updateUpload(id, revision) { it.copy(status = status, error = message) }) return Result.success()
            if (status == "WAIT_NETWORK" && runAttemptCount < 8) return Result.retry()
            if (status == "WAIT_NETWORK") store.updateUpload(id, revision) { it.copy(status = "ERROR", error = "Отправка приостановлена после повторов. Проверьте интернет и нажмите «Повторить отправку».") }
            announce(message, id)
            return Result.success()
        }
    }
    private fun notification(text: String, id: String, ongoing: Boolean): Notification {
        val open = PendingIntent.getActivity(applicationContext, id.hashCode(), Intent(applicationContext, MainActivity::class.java)
            .setData(android.net.Uri.parse("transcription://record/$id")).putExtra("recordId", id), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(applicationContext, if (ongoing) "upload" else "results").setSmallIcon(R.drawable.ic_transcript)
            .setContentTitle("Транскрипция · Google Диск").setContentText(text).setStyle(Notification.BigTextStyle().bigText(text))
            .setContentIntent(open).setVisibility(Notification.VISIBILITY_PRIVATE).setOngoing(ongoing).setAutoCancel(!ongoing).build()
    }
    private fun announce(text: String, id: String) { runCatching { applicationContext.getSystemService(NotificationManager::class.java).notify("upload:$id", 221, notification(text, id, false)) } }
    companion object {
        fun enqueue(context: Context, id: String) = synchronized(DriveSettings.lock) {
            val store = RecordingStore.get(context); val r = store.read(id) ?: return
            if (!DriveConsent.canUpload(r.status, r.upload, DriveSettings(context).configuration())) return
            store.updateUpload(id, r.upload.revision) { it.copy(status = "WAIT_NETWORK", error = "") }
            WorkManager.getInstance(context).enqueueUniqueWork(workName(id, r.upload.revision), ExistingWorkPolicy.KEEP,
                OneTimeWorkRequestBuilder<UploadWorker>().setInputData(workDataOf("recordId" to id, "revision" to r.upload.revision, "configGeneration" to r.upload.configGeneration))
                    .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                    .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS).build())
            Unit
        }
        fun approve(context: Context, id: String, expectedRevision: String, expectedConfigGeneration: String?): Boolean = synchronized(DriveSettings.lock) {
            val configuration = DriveSettings(context).configuration()
            val accepted = RecordingStore.get(context).decideUpload(id, expectedRevision) {
                DriveConsent.approve(it, expectedRevision, configuration, expectedConfigGeneration)
            }
            if (accepted) {
                cancel(context, id, expectedRevision)
                CloudNotifications.dismiss(context, id)
                if (configuration == null) CloudNotifications.needsSetup(context, id)
                enqueue(context, id)
            }
            accepted
        }
        fun keepLocal(context: Context, id: String, expectedRevision: String): Boolean = synchronized(DriveSettings.lock) {
            val accepted = RecordingStore.get(context).decideUpload(id, expectedRevision) { DriveConsent.keepLocal(it, expectedRevision) }
            if (accepted) { cancel(context, id, expectedRevision); CloudNotifications.dismiss(context, id) }
            accepted
        }
        private fun workName(id: String, revision: String) = "upload-$id-$revision"
        fun cancel(context: Context, id: String, revision: String) {
            WorkManager.getInstance(context).cancelUniqueWork(workName(id, revision))
        }
        fun recover(context: Context) {
            RecordingStore.get(context).list().filter { it.upload.consent == "SEND" && it.upload.status in listOf("PENDING", "WAIT_NETWORK", "UPLOADING") }.forEach { enqueue(context, it.id) }
        }
    }
}
