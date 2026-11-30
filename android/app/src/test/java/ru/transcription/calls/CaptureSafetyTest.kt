package ru.transcription.calls

import org.junit.Assert.*
import org.junit.Test

class CaptureSafetyTest {
    @Test fun liveWriterNeverBecomesQueuedAudio() {
        assertFalse(CaptureSafety.mayFinalize(writerClosed = false, hasAudio = true, signal = true))
        assertTrue(CaptureSafety.mayFinalize(writerClosed = true, hasAudio = true, signal = true))
        assertFalse(CaptureSafety.mayFinalize(writerClosed = true, hasAudio = true, signal = false))
    }
    @Test fun newCallStartsAfterPreviousFileCloses() {
        assertTrue(CaptureSafety.restartAfterClose(enabled = true, activeCall = true))
        assertFalse(CaptureSafety.restartAfterClose(enabled = false, activeCall = true))
        assertFalse(CaptureSafety.restartAfterClose(enabled = true, activeCall = false))
    }
    @Test fun emptyRecognitionIsNotACompletedTranscript() {
        assertFalse(CaptureSafety.hasTranscript(" \n "))
        assertTrue(CaptureSafety.hasTranscript("Алло."))
    }
}
