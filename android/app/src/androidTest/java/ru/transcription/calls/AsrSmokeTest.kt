package ru.transcription.calls

import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.util.concurrent.CancellationException

/** Explicit device test only. Fixture contains public sample speech, never a user's call. */
@RunWith(AndroidJUnit4::class)
class AsrSmokeTest {
    @Test fun bundledModelTranscribesRussianWithoutNetwork() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        val fixture = File(context.cacheDir, "asr-controlled-fixture.wav")
        try {
            instrumentation.context.assets.open("fixture.wav").use { source -> fixture.outputStream().use(source::copyTo) }
            GigaAmTranscriber(context).use { engine ->
                val transcript = engine.transcribe(fixture)
                assertTrue("Expected real Russian text from fixture", transcript.text.any { it in 'А'..'я' || it == 'ё' })
                assertTrue(transcript.durationMs > 1000)
                assertTrue(transcript.segments.all { it.endMs > it.startMs })
            }
        } finally { fixture.delete() }
    }

    @Test fun cancellationNeverReturnsSuccessfulTranscript() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        GigaAmTranscriber(context).use { engine ->
            try {
                engine.transcribe(File(context.cacheDir, "not-read.wav"), cancelled = { true })
                fail("Cancellation must throw before decoding")
            } catch (_: CancellationException) { /* Expected; no partial result presented as complete. */ }
        }
    }
}
