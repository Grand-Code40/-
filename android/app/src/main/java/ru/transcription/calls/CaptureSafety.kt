package ru.transcription.calls

/** Decisions shared by recorder finalization and the local processing queue. */
object CaptureSafety {
    fun mayFinalize(writerClosed: Boolean, hasAudio: Boolean, signal: Boolean) = writerClosed && hasAudio && signal
    fun restartAfterClose(enabled: Boolean, activeCall: Boolean) = enabled && activeCall
    fun hasTranscript(text: String) = text.isNotBlank()
}
