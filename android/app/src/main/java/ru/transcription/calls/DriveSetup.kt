package ru.transcription.calls

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.widget.Toast
import com.google.android.gms.auth.api.identity.AuthorizationResult
import com.google.android.gms.auth.api.identity.Identity
import com.google.android.gms.common.api.ApiException
import java.util.concurrent.Executors

/** Official Google authorization/Picker. Cancelling any step preserves the last complete selection. */
class DriveSetup(private val activity: Activity, private val changed: () -> Unit) {
    private val settings = DriveSettings(activity)
    private val client = Identity.getAuthorizationClient(activity)
    fun show() {
        val selected = settings.selection()
        AlertDialog.Builder(activity).setTitle("Google Диск")
            .setMessage(if (selected == null) "Выберите существующую папку «Транскрипция» в своём Google Диске. В ней будет папка «Звонки». Подключение ничего не отправляет: решение принимается отдельно для каждой записи."
            else "${selected.label}\n\nПапка: https://drive.google.com/drive/folders/${selected.callsId}\n\nСмена места не переносит старые записи и потребует нового подтверждения ожидающих отправок.")
            .setPositiveButton(if (selected == null) "Подключить Google Диск" else "Выбрать другую папку") { _, _ ->
                settings.draft(null); settings.mode = "ROOT"; authorize(picker = true)
            }
            .setNeutralButton(if (settings.draft() != null && settings.mode in listOf("CHOOSE", "CREATE", "CALLS")) "Продолжить настройку" else "Как подключить") { _, _ ->
                val draft = settings.draft()
                if (draft != null && settings.mode in listOf("CHOOSE", "CREATE", "CALLS")) {
                    if (settings.mode == "CREATE") authorize(draft.email) else chooseChild(draft)
                } else instructions()
            }.setNegativeButton("Закрыть", null).show()
    }
    fun reauthorize(target: DriveSelection) {
        settings.draft(target); settings.mode = "AUTH"; authorize(target.email)
    }
    private fun authorize(email: String? = null, picker: Boolean = false) {
        client.authorize(DriveAuth.request(email, picker)).addOnSuccessListener(activity) { result ->
            if (result.hasResolution()) {
                try { activity.startIntentSenderForResult(result.pendingIntent!!.intentSender, REQUEST, null, 0, 0, 0) }
                catch (_: Exception) { error("Не удалось открыть окно Google. Повторите подключение.") }
            } else consume(result)
        }.addOnFailureListener(activity) { error(friendly(it)) }
    }
    fun onResult(request: Int, result: Int, data: Intent?): Boolean {
        if (request != REQUEST) return false
        if (result != Activity.RESULT_OK || data == null) {
            Toast.makeText(activity, "Выбор отменён. Прежнее подключение сохранено", Toast.LENGTH_LONG).show()
            changed(); return true
        }
        try { consume(client.getAuthorizationResultFromIntent(data)) }
        catch (e: Exception) { error(friendly(e)) }
        return true
    }
    private fun consume(result: AuthorizationResult) {
        val token = result.accessToken
        if (token.isNullOrBlank() || !result.grantedScopes.contains(DriveAuth.SCOPE)) { error("Google не предоставил доступ к выбранным файлам. Повторите подключение."); return }
        val mode = settings.mode
        val picked = result.tokenResponseParams?.getString("picked_file_ids").orEmpty().split(',').map { it.trim() }.filter { it.isNotEmpty() }
        val draft = settings.draft()
        Toast.makeText(activity, "Проверяю папку Google Диска…", Toast.LENGTH_SHORT).show()
        io.execute {
            try {
                val api = DriveApi(token)
                val identity = api.identity()
                if (mode == "ROOT") {
                    if (picked.size != 1) throw DriveDestinationException("Выберите одну существующую папку «Транскрипция»")
                    val folder = api.file(picked.single()) ?: throw DriveDestinationException("Выбранная папка недоступна")
                    api.validateFolder(folder, "Транскрипция")
                    val root = DriveSelection(identity.first, identity.second, folder.getString("id"), folder.getString("name"))
                    val previous = settings.selection()
                    val remembered = if (previous?.accountId == root.accountId && previous.rootId == root.rootId) api.file(previous.callsId) else null
                    if (remembered != null) {
                        api.validateFolder(remembered, "Звонки", root.rootId); complete(root.copy(callsId = remembered.getString("id")))
                    } else {
                        val visible = api.findFolders(root.rootId, "Звонки")
                        if (visible.size == 1) { api.validateFolder(visible.single(), "Звонки", root.rootId); complete(root.copy(callsId = visible.single().getString("id"))) }
                        else { settings.draft(root); settings.mode = "CHOOSE"; ui { chooseChild(root) } }
                    }
                } else {
                    val target = draft ?: throw DriveDestinationException("Настройка прервалась. Выберите папку ещё раз")
                    if (identity.first != target.accountId) throw DriveDestinationException("Выбран другой аккаунт. Используйте ${target.email}")
                    api.validateFolder(api.file(target.rootId) ?: throw DriveDestinationException("Архив недоступен"), target.rootName)
                    when (mode) {
                        "CALLS" -> {
                            if (picked.size != 1) throw DriveDestinationException("Выберите одну папку «Звонки» внутри выбранной «Транскрипции»")
                            val folder = api.file(picked.single()) ?: throw DriveDestinationException("Папка недоступна")
                            api.validateFolder(folder, "Звонки", target.rootId)
                            complete(target.copy(callsId = folder.getString("id")))
                        }
                        "CREATE" -> {
                            val chosen = if (target.callsId.isEmpty()) target.copy(callsId = api.generateIds(1).single()).also { settings.draft(it) } else target
                            api.ensureFolder(chosen.callsId, chosen.rootId, "Звонки")
                            complete(chosen)
                        }
                        "AUTH" -> {
                            api.validateFolder(api.file(target.callsId) ?: throw DriveDestinationException("Папка «Звонки» недоступна"), "Звонки", target.rootId)
                            settings.mode = ""; settings.draft(null)
                            if (settings.selection()?.key == target.key) RecordingStore.get(activity).list().filter { it.upload.consent == "SEND" && it.upload.target?.key == target.key && it.upload.status != "DONE" }.forEach { UploadWorker.enqueue(activity, it.id) }
                            ui { Toast.makeText(activity, "Вход подтверждён", Toast.LENGTH_SHORT).show(); changed() }
                        }
                        else -> throw DriveDestinationException("Откройте подключение Google Диска ещё раз")
                    }
                }
            } catch (e: Exception) { ui { error(friendly(e)) } }
        }
    }
    private fun complete(selection: DriveSelection) {
        settings.save(selection); settings.draft(null); settings.mode = ""
        ui { Toast.makeText(activity, "Папка подключена. Записи отправляются только по вашему выбору", Toast.LENGTH_LONG).show(); changed() }
    }
    private fun chooseChild(root: DriveSelection) {
        AlertDialog.Builder(activity).setTitle("Папка «Звонки»")
            .setMessage("Google показывает приложению только разрешённые папки. Если «Звонки» уже существует внутри выбранной «Транскрипции», выберите её. Создавайте новую только если её ещё нет.\n\n${root.email}")
            .setPositiveButton("Выбрать существующую") { _, _ -> settings.draft(root); settings.mode = "CALLS"; authorize(root.email, true) }
            .setNeutralButton("Создать новую") { _, _ ->
                AlertDialog.Builder(activity).setTitle("Создать папку «Звонки»?").setMessage("В выбранной папке «${root.rootName}» будет создана новая пустая папка. Существующие папки не изменятся.")
                    .setPositiveButton("Создать") { _, _ -> settings.draft(root); settings.mode = "CREATE"; authorize(root.email) }.setNegativeButton("Назад", null).show()
            }.setNegativeButton("Позже", null).show()
    }
    private fun instructions() {
        AlertDialog.Builder(activity).setTitle("Подключение Google Диска")
            .setMessage("Нужны сервисы Google Play и интернет. Используйте тот же аккаунт и папку «Транскрипция», что на компьютере.\n\nЕсли Google сообщает об ошибке настройки, для этой сборки нужен Android OAuth-клиент в Google Cloud: пакет ru.transcription.calls, сертификат SHA-1 FB:27:34:26:EC:6C:23:A3:61:A8:9B:30:35:3B:7B:09:C4:2A:42:57. Должен быть включён Google Drive API и разрешён тестовый аккаунт.\n\nПриложение запрашивает только drive.file. Запись и распознавание работают без входа.")
            .setPositiveButton("Понятно", null).show()
    }
    private fun friendly(e: Exception): String = when (e) {
        is ApiException -> if (e.statusCode == 10) "Нужна настройка Android OAuth-клиента для этой сборки. Откройте «Как подключить» в настройках Google Диска." else "Google не завершил вход (код ${e.statusCode}). Повторите подключение; проверьте аккаунт и сервисы Google Play."
        is DriveDestinationException -> e.message.orEmpty()
        is DriveHttpException -> "Не удалось проверить папку Google Диска (HTTP ${e.code}). Проверьте доступ и попробуйте ещё раз."
        else -> "Не удалось проверить Google Диск. Проверьте интернет и повторите. Прежнее подключение сохранено."
    }
    private fun error(message: String) { if (!activity.isDestroyed) AlertDialog.Builder(activity).setTitle("Подключение не завершено").setMessage(message).setPositiveButton("Закрыть", null).show() }
    private fun ui(block: () -> Unit) { activity.runOnUiThread { if (!activity.isFinishing && !activity.isDestroyed) block() } }
    companion object { const val REQUEST = 83; private val io = Executors.newSingleThreadExecutor() }
}
