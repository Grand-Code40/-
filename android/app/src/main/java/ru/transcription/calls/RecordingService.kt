package ru.transcription.calls

import android.Manifest
import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioManager
import android.os.*
import android.telephony.SubscriptionManager
import android.telephony.TelephonyCallback
import android.telephony.TelephonyManager
import rikka.shizuku.Shizuku
import java.util.concurrent.Executors
import java.io.InputStream

/** One visible, user-armed service for Phone and eligible messenger calls. */
class RecordingService : Service() {
    private val handler = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()
    private val lifetime = Binder()
    private var remote: IShellRecorder? = null
    private var bound = false
    @Volatile private var simActive = false
    private val selector = CallTargetSelector()
    private var captureTarget: CallTarget? = null
    private var endedTarget: CallTarget? = null
    private var messengerTargets = emptyMap<Int, CallTarget>()
    private var probePending = false
    private var attempts = 0
    private var closing = false
    private var pendingStart = false
    private var accessError = ""
    @Volatile private var destroyed = false
    @Volatile private var fileReader: Thread? = null
    @Volatile private var pipeInput: InputStream? = null
    @Volatile private var localSamples = 0L
    @Volatile private var fileError = ""
    private var recordId: String? = null
    private val states = mutableMapOf<Int, Int>()
    private val callbacks = mutableListOf<Pair<TelephonyManager, TelephonyCallback>>()
    private val store by lazy { RecordingStore.get(this) }
    private val args by lazy { Shizuku.UserServiceArgs(ComponentName(this, ShellRecorder::class.java))
        .daemon(false).processNameSuffix("sim_capture").debuggable(BuildConfig.DEBUG).version(2) }
    private var wakeLock: PowerManager.WakeLock? = null
    private val binderDead = Shizuku.OnBinderDeadListener { handler.post { failAccess("Shizuku остановлен. Откройте помощник и восстановите доступ.") } }
    private val connection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName, binder: IBinder) {
            if (!enabled || closing || destroyed) return
            remote = IShellRecorder.Stub.asInterface(binder)
            try {
                check(remote!!.status().getInt("uid") == 2000) { "Нужен Shizuku в режиме ADB" }
                if (messengerPilot(this@RecordingService)) messengerTargets = installedMessengerTargets()
                registerPhoneStates()
                showWaiting()
                handler.post(poll)
            } catch (e: Exception) { failAccess("Не удалось подключить запись: ${e.message.orEmpty()}") }
        }
        override fun onServiceDisconnected(name: ComponentName) { failAccess("Связь с помощником записи прервалась") }
    }

    override fun onBind(intent: Intent?): IBinder? = null
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == "STOP") { disable(); return START_NOT_STICKY }
        if (enabled) return START_NOT_STICKY
        enabled = true
        messengerNotice = ""
        phase = "CONNECTING"
        message = "Подключаю запись звонков…"
        if (Build.VERSION.SDK_INT >= 34) startForeground(200, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        else startForeground(200, notification())
        if (!Shizuku.pingBinder() || Shizuku.checkSelfPermission() != PackageManager.PERMISSION_GRANTED) {
            failAccess("Нет доступа Shizuku. Откройте приложение и подключите помощник.")
            return START_NOT_STICKY
        }
        Shizuku.addBinderDeadListener(binderDead)
        try { Shizuku.bindUserService(args, connection); bound = true }
        catch (e: Exception) { failAccess("Помощник не запущен: ${e.message.orEmpty()}") }
        handler.postDelayed({ if (phase == "CONNECTING") failAccess("Помощник записи не отвечает. Проверьте Shizuku.") }, 15000)
        return START_NOT_STICKY
    }

    @Suppress("MissingPermission")
    private fun registerPhoneStates() {
        check(checkSelfPermission(Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED) { "Нет разрешения состояния телефона" }
        val base = getSystemService(TelephonyManager::class.java)
        val ids = getSystemService(SubscriptionManager::class.java).activeSubscriptionInfoList?.map { it.subscriptionId }.orEmpty()
        for (id in ids.ifEmpty { listOf(-1) }) {
            val tm = if (id == -1) base else base.createForSubscriptionId(id)
            states[id] = TelephonyManager.CALL_STATE_IDLE
            val callback = object : TelephonyCallback(), TelephonyCallback.CallStateListener {
                override fun onCallStateChanged(state: Int) {
                    states[id] = state
                    val next = states.values.any { it == TelephonyManager.CALL_STATE_OFFHOOK }
                    if (next && !simActive) {
                        simActive = true
                        selector.observe(false, null, SystemClock.elapsedRealtime())
                        reconcileTarget()
                    } else if (states.values.all { it == TelephonyManager.CALL_STATE_IDLE } && simActive) {
                        simActive = false
                        reconcileTarget()
                    }
                }
            }
            tm.registerTelephonyCallback(mainExecutor, callback)
            callbacks.add(tm to callback)
        }
    }

    private fun installedMessengerTargets(): Map<Int, CallTarget> = buildMap {
        for (source in CallSource.entries) {
            for (name in source.packages) {
                val uid = runCatching { packageManager.getPackageUid(name, 0) }.getOrNull() ?: continue
                val packages = packageManager.getPackagesForUid(uid).orEmpty()
                if (packages.isNotEmpty() && packages.all { CallSource.fromPackage(it) == source }) {
                    put(uid, CallTarget(source, uid))
                }
            }
        }
        if (isEmpty()) messengerNotice = "Поддерживаемые мессенджеры не найдены"
    }

    private fun pollMessenger(recorder: IShellRecorder) {
        if (simActive || probePending || messengerTargets.isEmpty()) return
        val targets = messengerTargets
        probePending = true
        io.execute {
            val result = runCatching { recorder.probeMessenger(targets.keys.toIntArray()) }.getOrNull()
            handler.post {
                probePending = false
                if (destroyed || !enabled || simActive || remote != recorder || targets !== messengerTargets) return@post
                if (result?.getBoolean("available") != true) {
                    messengerNotice = result?.getString("reason").orEmpty().ifBlank { "Помощник не подтвердил доступ к звуку мессенджеров" }
                    messengerTargets = emptyMap()
                }
                val inCommunication = result?.getInt("mode") == AudioManager.MODE_IN_COMMUNICATION
                val target = if (messengerTargets.isEmpty()) null else targets[result?.getInt("uid", -1) ?: -1]
                selector.observe(inCommunication && messengerTargets.isNotEmpty(), target, SystemClock.elapsedRealtime())
                reconcileTarget()
            }
        }
    }

    private fun desiredTarget() = selector.desired(simActive)

    private fun reconcileTarget() {
        if (!enabled || closing || pendingStart) return
        val next = desiredTarget()
        if (next != endedTarget) endedTarget = null
        if (captureTarget == next) {
            if (next == null) showWaiting()
            return
        }
        if (captureTarget != null) {
            finishCapture(false)
        } else if (next != null && next != endedTarget) {
            captureTarget = next
            attempts = 0
            beginCapture()
        }
    }

    private fun beginCapture() {
        val target = captureTarget ?: return
        if (!enabled || target != desiredTarget() || pendingStart || closing) return
        val recorder = remote ?: return
        pendingStart = true
        attempts++
        show("STARTING", if (target.source.isMessenger) "Проверяю звук · ${target.source.label}" else "Начинаю запись…")
        io.execute {
            try {
                checkCaptureRequested(target)
                val id = recordId ?: store.create(target.source).id.also { recordId = it; currentRecordId = it }
                // The shell creates a pipe; only our app UID opens the private WAV file.
                fileReader?.join(6000)
                check(fileReader?.isAlive != true) { "Предыдущий аудиофайл ещё закрывается" }
                checkCaptureRequested(target)
                val pipe = if (target.source.isMessenger) recorder.startMessenger(lifetime, target.uid) else recorder.start(lifetime)
                localSamples = 0L; fileError = ""
                fileReader = Thread({
                    try {
                        ParcelFileDescriptor.AutoCloseInputStream(pipe).use { input ->
                            pipeInput = input
                            WaveWriter(store.audio(id)).use { writer ->
                                val bytes = ByteArray(8192)
                                val samples = ShortArray(4096)
                                var carry = -1
                                while (true) {
                                    val n = input.read(bytes)
                                    if (n < 0) break
                                    var at = 0
                                    var count = 0
                                    if (carry >= 0 && n > 0) { samples[count++] = (carry or (bytes[at++].toInt() shl 8)).toShort(); carry = -1 }
                                    while (at + 1 < n) { samples[count++] = ((bytes[at].toInt() and 255) or (bytes[at + 1].toInt() shl 8)).toShort(); at += 2 }
                                    if (at < n) carry = bytes[at].toInt() and 255
                                    writer.write(samples, count); localSamples += count
                                }
                            }
                        }
                    } catch (e: Exception) { fileError = "Не удалось сохранить аудио: ${e.message.orEmpty()}" }
                    finally { pipeInput = null }
                }, "private-wave-writer").apply { start() }
                handler.post {
                    if (destroyed) return@post
                    pendingStart = false
                    if (wakeLock == null) wakeLock = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Transcription:Call").apply { acquire(6 * 60 * 60 * 1000L) }
                    if (!enabled) finishCapture(true) else reconcileTarget()
                }
            } catch (e: Exception) {
                handler.post {
                    if (destroyed) return@post
                    pendingStart = false
                    if (!enabled || captureTarget != desiredTarget()) finishCapture(!enabled)
                    else captureFailed(e.message ?: "Не удалось открыть звук звонка", 0)
                }
            }
        }
    }

    private fun checkCaptureRequested(target: CallTarget) {
        check(target.canStart(enabled && !destroyed, simActive)) { "Вызов или режим записи изменился" }
    }

    private val poll = object : Runnable {
        override fun run() {
            if (!enabled) return
            if (closing) { handler.postDelayed(this, 1000); return }
            val recorder = remote
            if (recorder != null) pollMessenger(recorder)
            val target = captureTarget
            if (recorder != null && target != null && recordId != null && !pendingStart) {
                try {
                    val status = recorder.status()
                    val samples = localSamples
                    elapsedMs = samples * 1000 / 16000
                    when (status.getString("state")) {
                        "RECORDING" -> if (samples > 0 && hasSignal(target, status)) {
                            recordId?.let { id -> store.update(id) { it.copy(signal = true, durationMs = elapsedMs) } }
                            val source = if (target.source.isMessenger) " · ${target.source.label}" else ""
                            show("RECORDING", "Идёт запись$source · ${formatTime(elapsedMs)}")
                        }
                        "WAITING_AUDIO" -> show("STARTING", if (target.source.isMessenger) "Проверяю звук · ${target.source.label}" else "Ожидаю звук звонка…")
                        "ERROR" -> captureFailed(status.getString("error").orEmpty(), samples)
                        "STOPPED" -> if (target.source.isMessenger) {
                            // A fresh probe may start another segment after a route change.
                            selector.observe(false, null, SystemClock.elapsedRealtime())
                            finishCapture(false)
                        }
                    }
                    if (fileError.isNotEmpty()) { failAccess(fileError); return }
                } catch (e: Exception) { failAccess("Связь с записью потеряна: ${e.message.orEmpty()}"); return }
            }
            handler.postDelayed(this, 1000)
        }
    }

    private fun hasSignal(target: CallTarget, status: Bundle) =
        if (target.source.isMessenger) status.getBoolean("twoSidedSignal") else status.getLong("nonzero") > 0

    private fun captureFailed(error: String, samples: Long) {
        if (closing) return
        val target = captureTarget ?: return
        if (!target.source.isMessenger && enabled && target == desiredTarget() && samples == 0L && attempts < 3) {
            pendingStart = true
            show("STARTING", if (target.source.isMessenger) "Проверяю звук · ${target.source.label}" else "Ожидаю подключение звука звонка…")
            handler.postDelayed({
                pendingStart = false
                if (!enabled || target != desiredTarget()) finishCapture(!enabled) else beginCapture()
            }, 1500L * attempts)
        } else {
            endedTarget = target
            finishCapture(!enabled, error)
        }
    }

    private fun finishCapture(disableAfter: Boolean, failure: String = "") {
        if (closing) return
        if (pendingStart) {
            if (disableAfter) show("SAVING", "Останавливаю запись…")
            return
        }
        val id = recordId
        val target = captureTarget ?: CallTarget.SIM
        if (id == null) { captureClosed(disableAfter); return }
        closing = true
        show("SAVING", "Сохраняю аудио…")
        val recorder = remote
        io.execute {
            val status = runCatching { recorder?.stop() }.getOrNull()
            if (status?.getBoolean("readerAlive", false) == true) {
                runCatching { pipeInput?.close() }
                runCatching { Shizuku.unbindUserService(args, connection, true) }
                accessError = "Поток записи не остановился. Проверьте Shizuku; доступное аудио сохранено."
                enabled = false
            }
            fileReader?.join(7000)
            if (fileReader?.isAlive == true) { runCatching { pipeInput?.close() }; fileReader?.join(2000) }
            val writerClosed = fileReader?.isAlive != true
            val duration = if (writerClosed) runCatching { WaveWriter.repair(store.audio(id)) }.getOrDefault(0L) else localSamples * 1000 / 16000
            val signal = status?.let { hasSignal(target, it) } ?: (store.read(id)?.signal == true)
            val captureError = if (!writerClosed) "Файл ещё закрывается. Распознавание не запущено."
                else fileError.ifEmpty { failure.ifEmpty { status?.getString("error").orEmpty() } }
            val queue = CaptureSafety.mayFinalize(writerClosed, duration > 0, signal)
            store.update(id) { it.copy(durationMs = duration, signal = signal,
                status = when { !writerClosed -> "CLOSING"; queue -> "QUEUED"; else -> "ERROR" },
                error = when {
                    !writerClosed -> captureError
                    !signal && target.source.isMessenger -> "Не удалось получить звук с обеих сторон. $captureError".trim()
                    duration == 0L -> "Запись не получена. $captureError".trim()
                    !signal -> "Записана тишина. Доступ к звуку звонка не подтверждён."
                    else -> captureError
                }) }
            if (queue) {
                runCatching { CloudNotifications.ask(this, id) }
                ProcessingWorker.enqueue(this)
            }
            handler.post { captureClosed(disableAfter) }
        }
    }

    private fun captureClosed(disableAfter: Boolean) {
        if (destroyed) return
        recordId = null
        currentRecordId = null
        elapsedMs = 0
        closing = false
        captureTarget = null
        wakeLock?.let { if (it.isHeld) it.release() }
        wakeLock = null
        if (disableAfter || !enabled) {
            shutdown()
            return
        }
        val next = desiredTarget()
        if (next != null && next == endedTarget) show("CAPTURE_ERROR", "Звук звонка недоступен · ${next.source.label}")
        else if (CaptureSafety.restartAfterClose(enabled, next != null)) reconcileTarget()
        else showWaiting()
    }

    private fun showWaiting() {
        val text = if (messengerTargets.isEmpty()) "Ожидает звонка" else "Ожидает звонка · Телефон и мессенджеры"
        if (phase != "WAITING" || message != text) show("WAITING", text)
    }

    private fun disable() {
        enabled = false
        simActive = false
        callbacks.forEach { (tm, callback) -> tm.unregisterTelephonyCallback(callback) }; callbacks.clear()
        finishCapture(true)
    }
    private fun failAccess(reason: String) {
        if (destroyed) return
        accessError = reason
        message = reason
        phase = "ACCESS_ERROR"
        getSharedPreferences(CAPTURE_PREFS, Context.MODE_PRIVATE).edit().putString("error", reason).apply()
        enabled = false
        simActive = false
        finishCapture(true)
    }
    private fun shutdown() {
        enabled = false
        if (accessError.isNotEmpty()) { phase = "ACCESS_ERROR"; message = "Нужно восстановить доступ к записи. $accessError" }
        else { phase = "OFF"; message = "Запись выключена" }
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }
    private fun show(nextPhase: String, text: String) {
        phase = nextPhase; message = text
        getSystemService(android.app.NotificationManager::class.java).notify(200, notification())
    }
    private fun notification(): Notification {
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val stop = PendingIntent.getService(this, 1, Intent(this, RecordingService::class.java).setAction("STOP"), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, "capture").setSmallIcon(R.drawable.ic_transcript).setContentTitle("Транскрипция · Звонки")
            .setContentText(message).setContentIntent(open).setOngoing(true).setOnlyAlertOnce(true)
            .addAction(Notification.Action.Builder(null, "Выключить", stop).build()).build()
    }
    override fun onDestroy() {
        destroyed = true
        handler.removeCallbacksAndMessages(null)
        callbacks.forEach { (tm, callback) -> runCatching { tm.unregisterTelephonyCallback(callback) } }; callbacks.clear()
        Shizuku.removeBinderDeadListener(binderDead)
        if (bound) runCatching { Shizuku.unbindUserService(args, connection, true) }
        remote = null
        wakeLock?.let { if (it.isHeld) it.release() }; wakeLock = null
        if (enabled) {
            phase = "OFF"
            message = "Запись остановлена"
        }
        enabled = false
        io.shutdown()
        super.onDestroy()
    }
    companion object {
        const val CAPTURE_PREFS = "capture"
        const val MESSENGER_PILOT = "messengerPilot"
        fun messengerPilot(context: Context) = Build.VERSION.SDK_INT >= 34 &&
            context.getSharedPreferences(CAPTURE_PREFS, Context.MODE_PRIVATE).getBoolean(MESSENGER_PILOT, false)
        @Volatile var enabled = false
        @Volatile var phase = "OFF"
        @Volatile var message = "Запись выключена"
        @Volatile var currentRecordId: String? = null
        @Volatile var elapsedMs = 0L
        @Volatile var messengerNotice = ""
        fun formatTime(ms: Long): String {
            val seconds = ms / 1000
            return if (seconds >= 3600) "%d:%02d:%02d".format(seconds / 3600, seconds / 60 % 60, seconds % 60) else "%02d:%02d".format(seconds / 60, seconds % 60)
        }
    }
}
