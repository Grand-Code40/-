package ru.transcription.calls

import org.junit.Assert.*
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream

class AudioCoreTest {
    @Test fun resampling44100ProducesExactlyOneSecond() {
        var count = 0
        val r = PcmResampler(44100, 16000) { count++ }
        repeat(44100) { r.accept(if (it % 2 == 0) 0.1f else -0.1f) }
        assertEquals(16000, count)
    }
    @Test fun narrowbandCallAudioIsUpsampledWithoutChangingLevel() {
        val samples = mutableListOf<Float>()
        val r = PcmResampler(8000, 16000) { samples.add(it) }
        repeat(8000) { r.accept(-0.4f) }
        assertEquals(16000, samples.size)
        assertEquals(-0.4f, samples.average().toFloat(), 0.0001f)
    }
    @Test fun silenceBoundaryNeverLosesOrDuplicatesSamples() {
        val actual = mutableListOf<Float>()
        val chunker = SpeechChunks(16000, 3) { actual.addAll(it.toList()) }
        val expected = FloatArray(125000) { if (it in 31000..38000) 0f else 0.1f }
        expected.forEach(chunker::accept)
        chunker.finish()
        assertArrayEquals(expected, actual.toFloatArray(), 0f)
    }
    @Test fun wavReaderDownmixesStereoAndPreservesNegativePcm() {
        val bytes = wav(shortArrayOf(16384, -16384, -32768, -32768), 2, 16000)
        val output = mutableListOf<Float>()
        val info = WavPcmReader.decode(ByteArrayInputStream(bytes)) { output.add(it) }
        assertEquals(16000, info.sampleRate)
        assertEquals(2, info.channels)
        assertArrayEquals(floatArrayOf(0f, -1f), output.toFloatArray(), 0.0001f)
    }
    @Test(expected = java.io.IOException::class) fun truncatedWavDoesNotBecomeSuccessfulText() {
        val bytes = wav(shortArrayOf(1, 2, 3, 4), 1, 16000)
        WavPcmReader.decode(ByteArrayInputStream(bytes.copyOf(bytes.size - 3))) {}
    }
    @Test fun emptyAudioProducesNoChunk() {
        var calls = 0
        SpeechChunks(16000) { calls++ }.finish()
        assertEquals(0, calls)
    }
    private fun wav(samples: ShortArray, channels: Int, rate: Int): ByteArray {
        val b = ByteArrayOutputStream()
        fun u16(x: Int) { b.write(x and 255); b.write((x ushr 8) and 255) }
        fun u32(x: Int) { u16(x and 65535); u16(x ushr 16) }
        b.write("RIFF".toByteArray()); u32(36 + samples.size * 2); b.write("WAVEfmt ".toByteArray())
        u32(16); u16(1); u16(channels); u32(rate); u32(rate * channels * 2); u16(channels * 2); u16(16)
        b.write("data".toByteArray()); u32(samples.size * 2)
        samples.forEach { u16(it.toInt()) }
        return b.toByteArray()
    }
}
