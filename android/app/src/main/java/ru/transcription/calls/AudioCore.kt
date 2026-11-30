package ru.transcription.calls

import kotlin.math.abs
import kotlin.math.min

/** Streaming area resampling. Integer phase avoids drift on long 44.1 kHz recordings. */
class PcmResampler(private val sourceRate: Int, private val targetRate: Int = 16000, private val output: (Float) -> Unit) {
    private var filled = 0
    private var weighted = 0.0
    init { require(sourceRate in 1000..384000 && targetRate in 1000..384000) }
    fun accept(sample: Float) {
        require(sample.isFinite()) { "Некорректный PCM-сэмпл" }
        var remaining = targetRate
        while (remaining > 0) {
            val take = min(remaining, sourceRate - filled)
            weighted += sample.toDouble() * take
            filled += take
            remaining -= take
            if (filled == sourceRate) {
                output((weighted / sourceRate).toFloat().coerceIn(-1f, 1f))
                weighted = 0.0
                filled = 0
            }
        }
    }
}

/** Memory stays bounded; cut near silence in the last five seconds, otherwise at the limit. */
class SpeechChunks(private val sampleRate: Int = 16000, maxSeconds: Int = 25, private val output: (FloatArray) -> Unit) {
    private val samples: FloatArray
    private var size = 0
    private var finished = false
    init {
        require(sampleRate in 1000..192000 && maxSeconds in 1..60)
        samples = FloatArray(sampleRate * maxSeconds)
    }
    fun accept(sample: Float) {
        check(!finished) { "Поток аудио уже завершён" }
        samples[size++] = sample
        if (size == samples.size) emit(findBoundary())
    }
    fun finish() {
        if (finished) return
        if (size > 0) emit(size)
        finished = true
    }
    private fun findBoundary(): Int {
        val window = sampleRate / 5
        val earliest = maxOf(samples.size / 2, samples.size - sampleRate * 5)
        var run = 0
        var lastQuietEnd = -1
        for (i in earliest until size) {
            run = if (abs(samples[i]) < 0.008f) run + 1 else 0
            if (run >= window) lastQuietEnd = i + 1
        }
        return if (lastQuietEnd > earliest) lastQuietEnd - window / 2 else size
    }
    private fun emit(count: Int) {
        output(samples.copyOfRange(0, count))
        samples.copyInto(samples, 0, count, size)
        size -= count
    }
}

data class AudioInfo(val sampleRate: Int, val channels: Int, val durationMs: Long = 0)
data class TranscriptSegment(val startMs: Long, val endMs: Long, val text: String)
data class Transcript(val segments: List<TranscriptSegment>, val durationMs: Long) {
    val text: String get() = segments.map { it.text.trim() }.filter { it.isNotEmpty() }.joinToString("\n\n")
}
