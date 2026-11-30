package ru.transcription.calls

import org.json.JSONObject
import java.util.UUID

data class DriveSelection(val accountId: String, val email: String, val rootId: String, val rootName: String, val callsId: String = "") {
    val key: String get() = "$accountId/$rootId/$callsId"
    val label: String get() = "$email · $rootName → Звонки"
    fun json() = JSONObject().put("accountId", accountId).put("email", email).put("rootId", rootId).put("rootName", rootName).put("callsId", callsId)
    companion object { fun from(j: JSONObject) = DriveSelection(j.getString("accountId"), j.getString("email"), j.getString("rootId"), j.getString("rootName"), j.optString("callsId")) }
}

/** A new generation is issued on every destination change, including A → B → A. */
data class DriveConfiguration(val selection: DriveSelection, val generation: String) {
    companion object {
        fun select(previous: DriveConfiguration?, selection: DriveSelection) = DriveConfiguration(selection,
            if (previous?.selection?.key == selection.key && previous.generation.isNotBlank()) previous.generation else UUID.randomUUID().toString())
    }
}

data class UploadState(
    val consent: String = "ASK", val status: String = "NONE", val target: DriveSelection? = null,
    val revision: String = UUID.randomUUID().toString(), val folderId: String = "", val audioId: String = "", val textId: String = "",
    val audioDone: Boolean = false, val textDone: Boolean = false, val error: String = "", val previous: String = "", val configGeneration: String = "",
) {
    val partial: Boolean get() = audioDone || textDone
    val hasRemoteEvidence: Boolean get() = folderId.isNotEmpty()
    fun json() = JSONObject().put("consent", consent).put("status", status).put("target", target?.json())
        .put("revision", revision).put("folderId", folderId).put("audioId", audioId).put("textId", textId)
        .put("audioDone", audioDone).put("textDone", textDone).put("error", error).put("previous", previous).put("configGeneration", configGeneration)
    companion object {
        fun from(j: JSONObject?, recordId: String? = null): UploadState {
            val revision = j?.optString("revision")?.takeIf { it.isNotBlank() }
                ?: recordId?.let { UUID.nameUUIDFromBytes("upload-decision-v1:$it".toByteArray(Charsets.UTF_8)).toString() }
                ?: UUID.randomUUID().toString()
            return if (j == null) UploadState(revision = revision) else UploadState(j.optString("consent", "ASK"), j.optString("status", "NONE"),
                j.optJSONObject("target")?.let(DriveSelection::from), revision, j.optString("folderId"), j.optString("audioId"), j.optString("textId"),
                j.optBoolean("audioDone"), j.optBoolean("textDone"), j.optString("error"), j.optString("previous"), j.optString("configGeneration"))
        }
    }
}

object DriveConsent {
    fun canUpload(processing: String, state: UploadState, configuration: DriveConfiguration?) = processing == "READY" && state.consent == "SEND" &&
        state.status in setOf("PENDING", "WAIT_NETWORK", "UPLOADING", "AUTH", "ERROR") && state.revision.isNotBlank() &&
        state.target != null && configuration != null && state.target.callsId.isNotBlank() && state.target.key == configuration.selection.key &&
        state.configGeneration.isNotBlank() && state.configGeneration == configuration.generation
    fun canRun(processing: String, state: UploadState, configuration: DriveConfiguration?, revision: String, generation: String) =
        state.revision == revision && state.configGeneration == generation && canUpload(processing, state, configuration)
    fun approve(old: UploadState, expectedRevision: String, configuration: DriveConfiguration?, expectedConfigGeneration: String?): UploadState? {
        if (old.status == "DONE" || expectedRevision.isBlank() || old.revision != expectedRevision || configuration?.generation != expectedConfigGeneration) return null
        return send(old, configuration)
    }
    fun keepLocal(old: UploadState, expectedRevision: String): UploadState? =
        if (old.status != "DONE" && expectedRevision.isNotBlank() && old.revision == expectedRevision) local(old) else null
    fun send(old: UploadState, configuration: DriveConfiguration?): UploadState {
        val selected = configuration?.selection
        val same = old.target?.key == selected?.key
        val prior = if (!same && old.hasRemoteEvidence) listOf(old.previous,
            "Ранее: ${old.target?.label}. ${evidence(old)} Папка: https://drive.google.com/drive/folders/${old.folderId}; аудио ID: ${old.audioId}; TXT ID: ${old.textId}. Ранее переданные данные остаются там.")
            .filter { it.isNotBlank() }.joinToString("\n") else old.previous
        return (if (same) old else UploadState(previous = prior)).copy(consent = "SEND", target = selected,
            status = if (selected == null) "CONFIG" else "PENDING", revision = UUID.randomUUID().toString(), error = "", configGeneration = configuration?.generation.orEmpty())
    }
    fun local(old: UploadState) = old.copy(consent = "LOCAL", status = if (old.hasRemoteEvidence) "CANCELLED" else "NONE", revision = UUID.randomUUID().toString(), error = "")
    fun evidence(s: UploadState) = when { s.audioDone && s.textDone -> "Аудио и текст подтверждены."; s.audioDone -> "Аудио отправлено, текст ещё не подтверждён."; s.textDone -> "Текст отправлен, аудио ещё не подтверждено."; s.hasRemoteEvidence -> "Часть данных могла быть передана."; else -> "" }
    fun label(s: UploadState): String {
        val state = when (s.status) {
            "DONE" -> "На Google Диске"; "CONFIG" -> "Google Диск пока не настроен"; "AUTH" -> "Нужен вход в Google"
            "DESTINATION" -> "Нужно подтвердить папку"; "UPLOADING" -> "Отправляю на Google Диск"; "WAIT_NETWORK" -> "Ожидаю интернет"
            "ERROR" -> "Отправка не завершена"; "CANCELLED" -> "Отправка отменена"; "PENDING" -> "Отправлю после обработки"; else -> "На телефоне"
        }
        return if (s.partial && s.status != "DONE") "Отправлено частично · ${state.replaceFirstChar { it.lowercase() }}" else state
    }
}
