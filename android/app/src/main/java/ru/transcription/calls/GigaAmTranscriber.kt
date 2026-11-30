package ru.transcription.calls

import android.content.Context
import com.k2fsa.sherpa.onnx.FeatureConfig
import com.k2fsa.sherpa.onnx.OfflineModelConfig
import com.k2fsa.sherpa.onnx.OfflineNemoEncDecCtcModelConfig
import com.k2fsa.sherpa.onnx.OfflineRecognizer
import com.k2fsa.sherpa.onnx.OfflineRecognizerConfig
import java.io.Closeable
import java.io.File
import java.io.IOException
import java.util.concurrent.CancellationException
import kotlin.math.abs

/** Real on-device ASR. Construct/use/close on a background thread; one instance at a time. */
class GigaAmTranscriber(context: Context) : Closeable {
    private var recognizer: OfflineRecognizer? = OfflineRecognizer(
        assetManager = context.applicationContext.assets,
        config = OfflineRecognizerConfig(
            featConfig = FeatureConfig(sampleRate = 16000, featureDim = 80),
            modelConfig = OfflineModelConfig(
                nemo = OfflineNemoEncDecCtcModelConfig(model = "model.int8.onnx"),
                tokens = "tokens.txt",
                numThreads = 2,
                provider = "cpu",
                debug = false,
            ),
            decodingMethod = "greedy_search",
        ),
    )

    fun transcribe(
        audioFile: File,
        cancelled: () -> Boolean = { false },
        onSegment: (TranscriptSegment) -> Unit = {},
    ): Transcript {
        val engine = checkNotNull(recognizer) { "Распознаватель уже закрыт" }
        val segments = mutableListOf<TranscriptSegment>()
        var processed = 0L
        fun checkStop() {
            if (cancelled() || Thread.currentThread().isInterrupted) throw CancellationException("Обработка остановлена")
        }
        checkStop()
        val chunks = SpeechChunks(16000, 25) { pcm ->
            checkStop()
            val start = processed * 1000 / 16000
            processed += pcm.size
            // Skip only digital silence. Quiet speech must still reach the recognizer.
            val text = if (pcm.all { abs(it) < 0.00001f }) "" else {
                val stream = engine.createStream()
                try {
                    // A short final fragment is padded to avoid invalid feature tensors.
                    stream.acceptWaveform(if (pcm.size < 1600) pcm.copyOf(1600) else pcm, 16000)
                    engine.decode(stream)
                    engine.getResult(stream).text.trim()
                } finally { stream.release() }
            }
            checkStop()
            val segment = TranscriptSegment(start, processed * 1000 / 16000, text)
            segments.add(segment)
            onSegment(segment)
        }
        AndroidAudioDecoder().decode(audioFile, cancelled, chunks::accept)
        chunks.finish()
        checkStop()
        if (processed == 0L) throw IOException("В записи нет звуковых данных")
        return Transcript(segments.toList(), processed * 1000 / 16000)
    }

    override fun close() { recognizer?.release(); recognizer = null }
}
