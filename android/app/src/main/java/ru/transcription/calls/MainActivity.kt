package ru.transcription.calls

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.media.MediaPlayer
import android.net.Uri
import android.os.*
import android.view.Gravity
import android.view.View
import android.widget.*
import rikka.shizuku.Shizuku
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class MainActivity : Activity() {
    private val bg = Color.rgb(25, 29, 35)
    private val surface = Color.rgb(16, 20, 25)
    private val ink = Color.rgb(242, 244, 247)
    private val muted = Color.rgb(185, 193, 204)
    private val accent = Color.rgb(145, 182, 235)
    private val border = Color.rgb(71, 81, 96)
    private val handler = Handler(Looper.getMainLooper())
    private val store by lazy { RecordingStore.get(this) }
    private val driveSettings by lazy { DriveSettings(this) }
    private val driveSetup by lazy { DriveSetup(this) { refresh() } }
    private lateinit var root: LinearLayout
    private var statusLabel: TextView? = null
    private var selectedId: String? = null
    private var signature = ""
    private var archiveScroll: ScrollView? = null
    private var renderedId: String? = null
    private var player: MediaPlayer? = null
    private var playButton: Button? = null
    private var seek: SeekBar? = null
    private var playerTime: TextView? = null
    private var seeking = false
    private val regular by lazy { Typeface.createFromAsset(assets, "IBMPlexSans-Regular.ttf") }
    private val medium by lazy { Typeface.createFromAsset(assets, "IBMPlexSans-Medium.ttf") }
    private val semibold by lazy { Typeface.createFromAsset(assets, "IBMPlexSans-SemiBold.ttf") }
    private val permissionResult = Shizuku.OnRequestPermissionResultListener { request, result ->
        if (request == 71) runOnUiThread {
            if (result == PackageManager.PERMISSION_GRANTED) ensurePhonePermissions() else toast("Доступ к записи не разрешён")
        }
    }
    private val binderReady = Shizuku.OnBinderReceivedListener { runOnUiThread { signature = ""; render() } }
    private val binderDead = Shizuku.OnBinderDeadListener { runOnUiThread { signature = ""; render() } }
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        window.statusBarColor = bg
        window.navigationBarColor = bg
        selectedId = state?.getString("recordId") ?: intent.getStringExtra("recordId")
        Shizuku.addRequestPermissionResultListener(permissionResult)
        Shizuku.addBinderReceivedListenerSticky(binderReady)
        Shizuku.addBinderDeadListener(binderDead)
        render()
    }
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        selectedId = intent.getStringExtra("recordId")
        releasePlayer(); refresh()
    }
    @Deprecated("Compatibility callback")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        driveSetup.onResult(requestCode, resultCode, data)
    }
    override fun onSaveInstanceState(outState: Bundle) { outState.putString("recordId", selectedId); super.onSaveInstanceState(outState) }
    override fun onResume() { super.onResume(); handler.post(tick) }
    override fun onPause() { handler.removeCallbacks(tick); super.onPause() }
    override fun onStop() { releasePlayer(); super.onStop() }
    override fun onDestroy() {
        Shizuku.removeRequestPermissionResultListener(permissionResult)
        Shizuku.removeBinderReceivedListener(binderReady)
        Shizuku.removeBinderDeadListener(binderDead)
        handler.removeCallbacksAndMessages(null); releasePlayer(); super.onDestroy()
    }
    @Deprecated("Compatibility callback")
    override fun onBackPressed() {
        if (selectedId != null) { selectedId = null; releasePlayer(); signature = ""; render() } else super.onBackPressed()
    }

    private val tick = object : Runnable {
        override fun run() {
            val records = store.list()
            val now = records.joinToString { "${it.id}:${it.status}:${it.error}:${it.upload}" } +
                ":${RecordingService.phase}:${RecordingService.messengerNotice}:$selectedId:${driveSettings.configuration()?.generation}"
            if (signature != now) { signature = now; render() }
            if (selectedId == null) statusLabel?.text = RecordingService.message
            player?.let {
                runCatching {
                    if (!seeking) seek?.progress = it.currentPosition
                    playerTime?.text = "${RecordingService.formatTime(it.currentPosition.toLong())} / ${RecordingService.formatTime(it.duration.toLong())}"
                }
            }
            handler.postDelayed(this, 700)
        }
    }

    private fun refresh() {
        signature = ""
        render()
    }

    private fun render() {
        val position = if (renderedId == selectedId) archiveScroll?.scrollY ?: 0 else 0
        archiveScroll = null
        root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; setBackgroundColor(bg); setPadding(dp(20), dp(16), dp(20), dp(12))
            setOnApplyWindowInsetsListener { v, insets ->
                val bars = insets.getInsets(android.view.WindowInsets.Type.systemBars())
                v.setPadding(dp(20) + bars.left, dp(16) + bars.top, dp(20) + bars.right, dp(12) + bars.bottom)
                insets
            }
        }
        setContentView(root)
        root.requestApplyInsets()
        statusLabel = null
        playButton = null
        seek = null
        playerTime = null
        val record = selectedId?.let(store::read)
        if (record == null) { selectedId = null; renderHome() } else renderDetail(record)
        renderedId = selectedId
        archiveScroll?.let { scroll -> scroll.post { scroll.scrollTo(0, position) } }
    }
    private fun renderHome() {
        val scroll = ScrollView(this).apply { isFillViewport = true }
        val content = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val stacked = resources.configuration.fontScale >= 1.3f
        val top = LinearLayout(this).apply {
            orientation = if (stacked) LinearLayout.VERTICAL else LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        top.addView(label("Транскрипция", 24, ink, true),
            if (stacked) LinearLayout.LayoutParams(-1, -2) else LinearLayout.LayoutParams(0, -2, 1f))
        top.addView(button("Настройки", false) { showSettings() }, LinearLayout.LayoutParams(-2, -2))
        content.addView(top)
        content.addView(label("Звонки · Проверочная версия", 14, muted))
        space(content, 20)
        val stateBox = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; background = outline(surface, border); setPadding(dp(16), dp(12), dp(16), dp(12))
        }
        val pilot = RecordingService.messengerPilot(this)
        val canWaitForMessengers = pilot && RecordingService.messengerNotice.isBlank()
        statusLabel = label(RecordingService.message, 18, ink, true)
        stateBox.addView(statusLabel)
        val guidance = when {
            RecordingService.enabled && canWaitForMessengers -> "Можно свернуть приложение и звонить как обычно."
            RecordingService.enabled -> "Можно свернуть приложение и звонить обычным «Телефоном»."
            canWaitForMessengers -> "Включите запись, затем звоните в «Телефоне» или мессенджере."
            else -> "Включите запись, затем звоните обычным «Телефоном»."
        }
        stateBox.addView(label(guidance, 14, muted))
        if (pilot) stateBox.addView(label(
            RecordingService.messengerNotice.ifBlank { "WhatsApp, Telegram, Discord · Нужна проверка звонком" }, 14, muted
        ))
        content.addView(stateBox)
        space(content, 12)
        val primary = button(if (RecordingService.enabled) "Выключить" else "Включить запись звонков", true) {
            if (RecordingService.enabled) startService(Intent(this, RecordingService::class.java).setAction("STOP")) else enable()
        }.apply { isEnabled = RecordingService.phase != "SAVING"; minHeight = dp(56) }
        content.addView(primary, LinearLayout.LayoutParams(-1, -2))
        content.addView(label("После первого звонка прослушайте запись и проверьте, что слышны оба собеседника.", 14, muted).apply { setPadding(0, dp(12), 0, dp(12)) })
        val records = store.list()
        content.addView(label("АРХИВ ЗВОНКОВ  ·  ${records.size}", 12, muted, true).apply { letterSpacing = 0.08f })
        if (records.isEmpty()) {
            content.addView(label("Записей пока нет", 20, ink, true).apply { setPadding(0, dp(32), 0, dp(6)) })
            content.addView(label("Аудио и русский текст появятся здесь после звонка. На Google Диск можно отправить выбранные записи.", 16, muted))
        } else records.forEach { r ->
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL; setPadding(0, dp(16), 0, dp(16)); minimumHeight = dp(80)
                isClickable = true; isFocusable = true
                setOnClickListener { selectedId = r.id; releasePlayer(); render() }
                contentDescription = "Запись ${r.source.label}. ${date(r.created)}. ${recordStatus(r)}. ${DriveConsent.label(r.upload)}. Открыть"
            }
            row.addView(label(date(r.created), 16, ink, true))
            row.addView(label("${r.source.label}  ·  ${RecordingService.formatTime(r.durationMs)}  ·  ${recordStatus(r)}", 14, muted))
            if (r.upload.status != "NONE") row.addView(label(DriveConsent.label(r.upload), 14, muted))
            content.addView(row)
            content.addView(View(this).apply { setBackgroundColor(border) }, LinearLayout.LayoutParams(-1, dp(1)))
        }
        scroll.addView(content)
        archiveScroll = scroll
        root.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f))
    }
    private fun renderDetail(r: CallRecord) {
        val scroll = ScrollView(this)
        val content = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        content.addView(button("‹  Звонки", false) { selectedId = null; releasePlayer(); render() }, LinearLayout.LayoutParams(-2, -2))
        space(content, 12)
        content.addView(label(date(r.created), 22, ink, true))
        content.addView(label("${r.source.label}  ·  ${RecordingService.formatTime(r.durationMs)}  ·  ${recordStatus(r)}", 14, muted))
        space(content, 16)
        val audio = store.audio(r.id)
        val hasAudio = audio.length() > 44 && r.status !in listOf("CAPTURING", "CLOSING")
        if (hasAudio) {
            playButton = button(if (player?.isPlaying == true) "Пауза" else "Прослушать запись", false) { togglePlayback(r.id) }
            content.addView(playButton, LinearLayout.LayoutParams(-1, -2))
            seek = SeekBar(this).apply {
                progressTintList = ColorStateList.valueOf(accent); thumbTintList = ColorStateList.valueOf(accent)
                max = (player?.duration ?: r.durationMs.toInt()).coerceAtLeast(1)
                contentDescription = "Позиция воспроизведения"
                setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                    override fun onProgressChanged(bar: SeekBar?, value: Int, fromUser: Boolean) { if (fromUser) player?.seekTo(value) }
                    override fun onStartTrackingTouch(bar: SeekBar?) { seeking = true }
                    override fun onStopTrackingTouch(bar: SeekBar?) { seeking = false }
                })
            }
            content.addView(seek, LinearLayout.LayoutParams(-1, dp(48)))
            playerTime = label("00:00 / ${RecordingService.formatTime(r.durationMs)}", 14, muted)
            content.addView(playerTime)
        }
        if (r.error.isNotBlank()) content.addView(label(r.error, 14, Color.rgb(235, 185, 144)).apply { setPadding(0, dp(14), 0, dp(10)) })
        if (r.status in listOf("ERROR", "NO_SPEECH") && hasAudio && r.canProcess) content.addView(button("Повторить распознавание", false) {
            store.update(r.id) { it.copy(status = "QUEUED", error = "") }; ProcessingWorker.enqueue(this); render()
        }, LinearLayout.LayoutParams(-1, -2))
        if (hasAudio && r.canProcess && (r.signal || r.status == "READY" || r.upload.status != "NONE")) renderDrive(content, r)
        space(content, 16)
        content.addView(label(if (r.status == "READY") "ТЕКСТ" else "ХОД ОБРАБОТКИ", 12, muted, true).apply { letterSpacing = 0.08f })
        val text = if (r.status == "READY") runCatching { store.text(r.id).readText() }.getOrDefault("Не удалось открыть текст")
        else when (r.status) { "CAPTURING" -> "Запись идёт. Текст будет подготовлен после завершения звонка."; "QUEUED" -> "Аудио сохранено. Запись ожидает обработки."; "PROCESSING" -> "Готовлю русский текст на телефоне…"; else -> "Готового текста пока нет. Исходное аудио сохранено." }
        content.addView(label(text, 16, ink).apply { setTextIsSelectable(true); setLineSpacing(dp(5).toFloat(), 1f); setPadding(0, dp(12), 0, dp(16)) })
        if (r.status == "READY") content.addView(button("Копировать текст", false) {
            getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("Транскрипция", text)); toast("Текст скопирован")
        }, LinearLayout.LayoutParams(-1, -2))
        if (r.status in listOf("READY", "ERROR", "NO_SPEECH") && (r.upload.consent != "SEND" || r.upload.status == "DONE")) {
            content.addView(button("Удалить запись", false) {
                AlertDialog.Builder(this).setTitle("Удалить аудио и текст?").setMessage("Запись будет удалена только с этого телефона.")
                    .setNegativeButton("Оставить", null).setPositiveButton("Удалить") { _, _ ->
                        releasePlayer()
                        if (store.remove(r.id)) {
                            CloudNotifications.dismiss(this, r.id)
                            selectedId = null
                        } else toast("Не удалось удалить запись. Проверьте состояние отправки.")
                        refresh()
                    }.show()
            }, LinearLayout.LayoutParams(-1, -2))
        }
        scroll.addView(content)
        archiveScroll = scroll
        root.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f))
    }

    private fun renderDrive(content: LinearLayout, record: CallRecord) {
        val state = record.upload
        val config = driveSettings.configuration()
        val sameDestination = config != null && state.configGeneration == config.generation &&
            state.target?.key == config.selection.key
        val changed = state.consent == "SEND" && state.target != null && !sameDestination && state.status != "DONE"
        val status = if (changed) "Нужно подтвердить папку" else DriveConsent.label(state)
        space(content, 16)
        content.addView(label("GOOGLE ДИСК", 12, muted, true).apply { letterSpacing = 0.08f })
        content.addView(label(status, 16, ink, true).apply { setPadding(0, dp(4), 0, dp(4)) })
        state.target?.let { content.addView(label(it.label, 14, muted)) }
        if (state.error.isNotBlank()) content.addView(label(state.error, 14, muted))
        if (state.hasRemoteEvidence && state.status != "DONE") {
            content.addView(label(DriveConsent.evidence(state), 14, muted))
        }
        if (state.previous.isNotBlank()) content.addView(label(state.previous, 14, muted).apply { setTextIsSelectable(true) })

        fun action(title: String, primary: Boolean = false, click: () -> Unit) {
            content.addView(button(title, primary, click), LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(8) })
        }

        if (state.status == "DONE") {
            action("Открыть на Google Диске") { openDriveFolder(state.folderId) }
            return
        }
        if (state.hasRemoteEvidence) action("Проверить папку на Диске") { openDriveFolder(state.folderId) }
        when {
            state.status == "CONFIG" && config == null -> action("Подключить папку", true) { driveSetup.show() }
            changed || state.status == "CONFIG" || state.status == "DESTINATION" ->
                action("Подтвердить отправку", true) { confirmSend(record) }
            state.status == "AUTH" && sameDestination ->
                action("Войти и повторить", true) { state.target?.let(driveSetup::reauthorize) }
            state.status == "ERROR" && sameDestination ->
                action("Повторить отправку", true) { UploadWorker.enqueue(this, record.id); refresh() }
            state.consent != "SEND" -> action(
                if (record.status == "READY") "Отправить на Google Диск" else "Отправить после обработки", true
            ) { confirmSend(record) }
        }
        if (state.consent != "LOCAL") action(if (state.consent == "ASK") "Оставить на телефоне" else "Остановить отправку") {
            if (!UploadWorker.keepLocal(this, record.id, state.revision)) toast("Состояние записи изменилось. Проверьте его перед повтором.")
            refresh()
        }
    }

    private fun confirmSend(record: CallRecord) {
        val config = driveSettings.configuration()
        if (config == null) {
            if (UploadWorker.approve(this, record.id, record.upload.revision, null)) driveSetup.show()
            else toast("Состояние записи изменилось. Проверьте его перед повтором.")
            refresh()
            return
        }
        AlertDialog.Builder(this).setTitle("Отправить аудио и текст?")
            .setMessage("Запись от ${date(record.created)}\n\n${config.selection.label}\n\nКогда текст будет готов, на Диск отправятся WAV и русский TXT этой записи.")
            .setNegativeButton("Назад", null)
            .setPositiveButton("Отправить") { _, _ ->
                if (!UploadWorker.approve(this, record.id, record.upload.revision, config.generation))
                    toast("Папка или состояние записи изменились. Проверьте их перед отправкой.")
                refresh()
            }.show()
    }

    private fun openDriveFolder(id: String) {
        if (id.isBlank()) { toast("Папка этой записи пока недоступна"); return }
        val uri = Uri.Builder().scheme("https").authority("drive.google.com").appendPath("drive").appendPath("folders").appendPath(id).build()
        runCatching { startActivity(Intent(Intent.ACTION_VIEW, uri)) }.onFailure { toast("Не удалось открыть Google Диск") }
    }

    private fun showSettings() {
        val drive = driveSettings.selection()
        val messenger = if (RecordingService.messengerPilot(this)) "Звонки в мессенджерах · Включены" else "Звонки в мессенджерах"
        val items = if (drive == null) arrayOf("Доступ к записи", messenger, "Подключить Google Диск")
        else arrayOf("Доступ к записи", messenger, "Google Диск · ${drive.email}", "Открыть общий архив")
        AlertDialog.Builder(this).setTitle("Настройки")
            .setItems(items) { _, item ->
                when (item) {
                    0 -> showSetup()
                    1 -> showMessengerSetup()
                    2 -> driveSetup.show()
                    3 -> drive?.let { openDriveFolder(it.rootId) }
                }
            }
            .setNegativeButton("Закрыть", null).show()
    }

    private fun showMessengerSetup() {
        val pilot = RecordingService.messengerPilot(this)
        val dialog = AlertDialog.Builder(this).setTitle("Звонки в мессенджерах")
        if (Build.VERSION.SDK_INT < 34) {
            dialog.setMessage("Проверка записи в WhatsApp, Telegram и Discord доступна начиная с Android 14.")
                .setPositiveButton("Закрыть", null).show()
            return
        }
        if (RecordingService.enabled || RecordingService.phase == "SAVING") {
            dialog.setMessage("Чтобы изменить этот режим, сначала нажмите «Выключить» на главном экране.")
                .setPositiveButton("Закрыть", null).show()
            return
        }
        dialog.setMessage("Проверочный режим для WhatsApp, Telegram и Discord использует уже подключённый Shizuku. После настройки нажмите «Включить запись звонков» и звоните как обычно.\n\nСовместимость зависит от телефона и приложения. Сделайте короткий звонок в каждом мессенджере и прослушайте оба голоса.")
            .setPositiveButton(if (pilot) "Выключить режим" else "Включить режим") { _, _ ->
                getSharedPreferences(RecordingService.CAPTURE_PREFS, MODE_PRIVATE).edit()
                    .putBoolean(RecordingService.MESSENGER_PILOT, !pilot).apply()
                RecordingService.messengerNotice = ""
                refresh()
            }.setNegativeButton("Назад", null).show()
    }

    private fun togglePlayback(id: String) {
        try {
            if (player == null) {
                player = MediaPlayer().apply {
                    setDataSource(store.audio(id).absolutePath); prepare()
                    setOnCompletionListener { playButton?.text = "Прослушать запись" }
                }
                seek?.max = player!!.duration
            }
            player!!.let { if (it.isPlaying) { it.pause(); playButton?.text = "Продолжить" } else { it.start(); playButton?.text = "Пауза" } }
        } catch (_: Exception) { releasePlayer(); toast("Не удалось воспроизвести аудио") }
    }
    private fun releasePlayer() { player?.release(); player = null; playButton?.text = "Прослушать запись" }
    private fun enable() {
        if (!Shizuku.pingBinder()) { showSetup(); return }
        if (Shizuku.checkSelfPermission() != PackageManager.PERMISSION_GRANTED) {
            Shizuku.requestPermission(71); return
        }
        ensurePhonePermissions()
    }
    private fun ensurePhonePermissions() {
        val needed = mutableListOf(Manifest.permission.READ_PHONE_STATE)
        if (Build.VERSION.SDK_INT >= 33) needed.add(Manifest.permission.POST_NOTIFICATIONS)
        val missing = needed.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (missing.isNotEmpty()) requestPermissions(missing.toTypedArray(), 72)
        else {
            val notifications = getSystemService(android.app.NotificationManager::class.java)
            if (!notifications.areNotificationsEnabled() || notifications.getNotificationChannel("capture")?.importance == android.app.NotificationManager.IMPORTANCE_NONE) {
                AlertDialog.Builder(this).setTitle("Нужно включить уведомление записи")
                    .setMessage("Фоновая запись включается только с видимым уведомлением и кнопкой «Выключить».")
                    .setPositiveButton("Настройки") { _, _ -> startActivity(Intent(android.provider.Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
                        .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, packageName).putExtra(android.provider.Settings.EXTRA_CHANNEL_ID, "capture")) }
                    .setNegativeButton("Закрыть", null).show()
                return
            }
            releasePlayer(); selectedId = null
            try { startForegroundService(Intent(this, RecordingService::class.java)); handler.postDelayed({ render() }, 150) }
            catch (e: Exception) { toast("Не удалось включить запись: ${e.message.orEmpty()}") }
        }
    }
    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == 72 && grantResults.isNotEmpty() && grantResults.all { it == PackageManager.PERMISSION_GRANTED }) ensurePhonePermissions()
        else if (requestCode == 72) AlertDialog.Builder(this).setTitle("Запись не включена").setMessage("Нужны доступ к состоянию телефона и уведомления, чтобы отслеживать начало/конец звонка и показывать запись в фоне.")
            .setPositiveButton("Настройки") { _, _ -> startActivity(Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))) }
            .setNegativeButton("Закрыть", null).show()
    }
    private fun showSetup() {
        val connected = Shizuku.pingBinder()
        AlertDialog.Builder(this).setTitle(if (connected) "Помощник Shizuku доступен" else "Доступ к записи звонка")
            .setMessage("Для доступа к звуку звонка нужен помощник Shizuku.\n\n1. Установите Shizuku из официального источника.\n2. Включите режим разработчика и беспроводную отладку, выполните сопряжение и запустите Shizuku.\n3. Вернитесь сюда и разрешите доступ приложению.\n\nПосле перезагрузки Shizuku может потребовать повторного запуска. Проверьте коротким звонком, что слышны оба собеседника.")
            .setPositiveButton(if (connected) "Разрешить и включить" else "Открыть Shizuku") { _, _ ->
                if (connected) enable() else {
                    val launch = listOf("moe.shizuku.privileged.api", "com.nll.shizuku.privileged.api").firstNotNullOfOrNull { packageManager.getLaunchIntentForPackage(it) }
                    startActivity(launch ?: Intent(Intent.ACTION_VIEW, Uri.parse("https://shizuku.rikka.app/download/")))
                }
            }.setNegativeButton("Пока не настраивать", null).show()
    }
    private fun recordStatus(r: CallRecord) = when (r.status) {
        "CAPTURING" -> if (r.signal) "Идёт запись" else if (r.source.isMessenger) "Проверяю звук" else "Начинаю запись…"
        "CLOSING" -> "Файл закрывается"
        "QUEUED" -> "Ожидает обработки"
        "PROCESSING" -> "Готовлю текст"
        "READY" -> "Текст готов"
        "NO_SPEECH" -> "Речь не распознана"
        else -> when {
            !r.canProcess -> "Звук двух сторон не получен"
            r.durationMs > 0 -> "Аудио сохранено · Ошибка"
            else -> "Запись не получена"
        }
    }
    private fun date(value: Long) = SimpleDateFormat("d MMMM, HH:mm", Locale("ru")).format(Date(value))
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
    private fun label(text: String, size: Int, color: Int, bold: Boolean = false) = TextView(this).apply {
        this.text = text; textSize = size.toFloat(); setTextColor(color); typeface = if (bold) semibold else regular; gravity = Gravity.CENTER_VERTICAL
    }
    private fun button(text: String, main: Boolean, click: () -> Unit) = Button(this).apply {
        this.text = text; isAllCaps = false; textSize = 16f; typeface = medium; setTextColor(ink)
        background = outline(if (main) Color.rgb(27, 38, 52) else surface, if (main) accent else border)
        setPadding(dp(12), dp(8), dp(12), dp(8)); minHeight = dp(48); stateListAnimator = null; setOnClickListener { click() }
    }
    private fun outline(fill: Int, stroke: Int) = GradientDrawable().apply { setColor(fill); setStroke(dp(1), stroke); cornerRadius = dp(6).toFloat() }
    private fun space(parent: LinearLayout, height: Int) { parent.addView(View(this), LinearLayout.LayoutParams(1, dp(height))) }
    private fun toast(text: String) = Toast.makeText(this, text, Toast.LENGTH_LONG).show()
}
