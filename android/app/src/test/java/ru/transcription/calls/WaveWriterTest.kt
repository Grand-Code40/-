package ru.transcription.calls

import org.junit.Assert.*
import org.junit.Test
import java.io.File

class WaveWriterTest {
    @Test fun completedRecordingHasValidHeaderAndExactSamples() {
        val file = File.createTempFile("mic-test-", ".wav")
        try {
            WaveWriter(file).use { it.write(shortArrayOf(-32768, 0, 16384), 3) }
            val samples = mutableListOf<Float>()
            file.inputStream().use { WavPcmReader.decode(it) { sample -> samples.add(sample) } }
            assertArrayEquals(floatArrayOf(-1f, 0f, 0.5f), samples.toFloatArray(), 0f)
            assertEquals(50L, file.length())
        } finally { file.delete() }
    }
    @Test fun interruptedRecordingCanRepairHeaderWithoutLosingAudio() {
        val file = File.createTempFile("mic-repair-", ".wav")
        try {
            WaveWriter(file).use { it.write(shortArrayOf(1, 2, 3, 4), 4) }
            java.io.RandomAccessFile(file, "rw").use { it.seek(40); it.writeInt(0) }
            WaveWriter.repair(file)
            var count = 0
            file.inputStream().use { WavPcmReader.decode(it) { count++ } }
            assertEquals(4, count)
        } finally { file.delete() }
    }
}
