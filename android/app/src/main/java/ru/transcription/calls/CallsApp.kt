package ru.transcription.calls

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager

class CallsApp : Application() {
    override fun onCreate() {
        super.onCreate()
        getSystemService(NotificationManager::class.java).apply {
            createNotificationChannel(NotificationChannel("capture", "Запись звонков", NotificationManager.IMPORTANCE_LOW))
            createNotificationChannel(NotificationChannel("processing", "Подготовка текста", NotificationManager.IMPORTANCE_LOW))
            createNotificationChannel(NotificationChannel("results", "Готовый текст и ошибки", NotificationManager.IMPORTANCE_DEFAULT))
            createNotificationChannel(NotificationChannel("consent", "Выбор отправки записи", NotificationManager.IMPORTANCE_HIGH))
            createNotificationChannel(NotificationChannel("upload", "Отправка на Google Диск", NotificationManager.IMPORTANCE_LOW))
        }
        val store = RecordingStore.get(this)
        val interrupted = store.list().filter { it.status in listOf("CAPTURING", "CLOSING") }
        store.recoverInterrupted()
        interrupted.forEach { if (store.read(it.id)?.status == "QUEUED") runCatching { CloudNotifications.ask(this, it.id) } }
        if (store.list().any { it.status in listOf("QUEUED", "PROCESSING") }) ProcessingWorker.enqueue(this)
        runCatching { UploadWorker.recover(this) }
    }
}
