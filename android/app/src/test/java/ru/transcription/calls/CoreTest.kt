package ru.transcription.calls

import org.junit.Assert.*
import org.junit.Test

class CoreTest {
    @Test fun resamplerMaintainsDurationAcrossArbitraryBuffers() {
        val output = ArrayList<Float>()
        val resampler = PcmResampler(48000, 16000) { output.add(it) }
        repeat(48000) { resampler.accept(0.25f) }
        assertEquals(16000, output.size)
        assertTrue(output.all { kotlin.math.abs(it - 0.25f) < 0.001f })
    }
    @Test fun chunksCoverEverySampleExactlyOnce() {
        val lengths = ArrayList<Int>()
        val chunker = SpeechChunks(16000, 2) { lengths.add(it.size) }
        repeat(90000) { chunker.accept(0.2f) }
        chunker.finish()
        assertEquals(90000, lengths.sum())
        assertTrue(lengths.all { it <= 32000 })
    }
}
