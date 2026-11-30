package ru.transcription.calls

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.Uri
import java.util.concurrent.Executors

object CloudNotifications {
    fun ask(context: Context, id: String) {
        val r = RecordingStore.get(context).read(id) ?: return
        if (r.upload.consent != "ASK") return
        val configuration = DriveSettings(context).configuration()
        val target = configuration?.selection
        val open = Intent(context, MainActivity::class.java).setData(Uri.parse("transcription://consent/$id")).putExtra("recordId", id)
        fun decision(action: String, requestCode: Int): PendingIntent {
            // Intent extras are not part of PendingIntent identity. Include the displayed snapshot in data too.
            val intent = Intent(context, CloudDecisionReceiver::class.java).setAction(action)
                .setData(Uri.parse("transcription://decision/$id/${r.upload.revision}/${configuration?.generation ?: "unconfigured"}/$requestCode"))
                .putExtra("recordId", id).putExtra("revision", r.upload.revision).putExtra("configGeneration", configuration?.generation.orEmpty())
            return PendingIntent.getBroadcast(context, requestCode, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        }
        val send = decision(CloudDecisionReceiver.SEND, 300)
        val local = decision(CloudDecisionReceiver.LOCAL, 301)
        val body = if (target == null) "${r.source.label}. Можно отправить аудио и русский TXT после настройки Google Диска."
            else "${r.source.label}. Аудио и русский TXT: ${target.label}. Только для этой записи."
        val notification = Notification.Builder(context, "consent").setSmallIcon(R.drawable.ic_transcript).setContentTitle("Запись сохранена · Куда отправить?")
            .setContentText(body).setStyle(Notification.BigTextStyle().bigText(body))
            .setContentIntent(PendingIntent.getActivity(context, 302, open, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
            .addAction(Notification.Action.Builder(null, "Отправить после обработки", send).setAuthenticationRequired(true).build())
            .addAction(Notification.Action.Builder(null, "Оставить на телефоне", local).setAuthenticationRequired(true).build())
            .setVisibility(Notification.VISIBILITY_PRIVATE).setAutoCancel(true).build()
        runCatching { context.getSystemService(NotificationManager::class.java).notify("consent:$id", 300, notification) }
    }
    fun dismiss(context: Context, id: String) { context.getSystemService(NotificationManager::class.java).cancel("consent:$id", 300) }
    fun needsSetup(context: Context, id: String) {
        val open = PendingIntent.getActivity(context, 302, Intent(context, MainActivity::class.java)
            .setData(Uri.parse("transcription://consent/$id")).putExtra("recordId", id), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val body = "Аудио остаётся на телефоне. Откройте запись, подключите папку и подтвердите отправку аудио и TXT."
        val notification = Notification.Builder(context, "upload").setSmallIcon(R.drawable.ic_transcript)
            .setContentTitle("Подключите папку Google Диска").setContentText(body).setStyle(Notification.BigTextStyle().bigText(body))
            .setContentIntent(open).setVisibility(Notification.VISIBILITY_PRIVATE).setAutoCancel(true).build()
        runCatching { context.getSystemService(NotificationManager::class.java).notify("consent:$id", 300, notification) }
    }
}

class CloudDecisionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action !in listOf(SEND, LOCAL) || !intent.hasExtra("configGeneration")) return
        val id = intent.getStringExtra("recordId") ?: return
        val revision = intent.getStringExtra("revision")?.takeIf { it.isNotBlank() } ?: return
        val generation = intent.getStringExtra("configGeneration")?.takeIf { it.isNotBlank() }
        val result = goAsync()
        io.execute {
            try {
                runCatching {
                    if (intent.action == SEND) UploadWorker.approve(context, id, revision, generation)
                    else UploadWorker.keepLocal(context, id, revision)
                }
            } finally { result.finish() }
        }
    }
    companion object {
        const val SEND = "ru.transcription.calls.DRIVE_SEND"
        const val LOCAL = "ru.transcription.calls.DRIVE_LOCAL"
        private val io = Executors.newSingleThreadExecutor()
    }
}
