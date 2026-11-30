package ru.transcription.calls

import java.io.File
import java.io.IOException

class DriveLocalFilesException : IOException("Для отправки нужны сохранённые аудио и текст этой записи.")

/** The save callback MUST durably commit IDs before this class creates remote objects. */
class DriveTransfer(private val api: DriveApi) {
    fun run(initial: UploadState, folderName: String, audio: File, text: File, save: (UploadState) -> Unit, checkpoint: () -> Unit): UploadState {
        var state = initial
        val target = state.target ?: throw DriveDestinationException("Не выбрана папка")
        checkpoint()
        if (!audio.isFile || audio.length() <= 44L || !text.isFile || text.length() == 0L) throw DriveLocalFilesException()
        val identity = api.identity()
        if (identity.first != target.accountId) throw DriveDestinationException("Аккаунт Google изменился. Подтвердите место отправки")
        api.validateFolder(api.file(target.rootId) ?: throw DriveDestinationException("Общий архив недоступен"), target.rootName)
        api.validateFolder(api.file(target.callsId) ?: throw DriveDestinationException("Папка «Звонки» недоступна"), "Звонки", target.rootId)
        if (state.folderId.isEmpty()) {
            val ids = api.generateIds(3)
            state = state.copy(folderId = ids[0], audioId = ids[1], textId = ids[2])
            checkpoint(); save(state)
        }
        if (state.audioId.isBlank() || state.textId.isBlank()) throw IOException("Не удалось прочитать сохранённые ID отправки")
        checkpoint()
        api.ensureFolder(state.folderId, target.callsId, folderName)
        // Always verify existing server objects, even if the previous process marked them complete.
        api.uploadFile(state.audioId, state.folderId, audio, "audio.wav", "audio/wav", checkpoint)
        state = state.copy(audioDone = true); save(state)
        api.uploadFile(state.textId, state.folderId, text, "text.txt", "text/plain", checkpoint)
        state = state.copy(textDone = true, status = "DONE", error = ""); save(state)
        return state
    }
}
