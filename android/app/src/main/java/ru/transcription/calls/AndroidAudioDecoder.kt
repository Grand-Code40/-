package ru.transcription.calls

import android.media.AudioFormat
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.os.SystemClock
import java.io.File
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.CancellationException

/** Streams decoded mono PCM at 16 kHz. Audio duration is never buffered in memory. */
class AndroidAudioDecoder {
    fun decode(file: File, cancelled: () -> Boolean = { false }, output: (Float) -> Unit): AudioInfo {
        require(file.isFile && file.length() > 0) { "Аудиозапись отсутствует или пуста" }
        val header = ByteArray(12)
        val read = file.inputStream().use { it.read(header) }
        if (read == 12 && String(header, 0, 4, Charsets.US_ASCII) == "RIFF" &&
            String(header, 8, 4, Charsets.US_ASCII) == "WAVE") {
            var resampler: PcmResampler? = null
            var count = 0L
            return file.inputStream().buffered().use { input ->
                WavPcmReader.decode(input, { resampler = PcmResampler(it.sampleRate, 16000, output) }) { sample ->
                    if (count++ % 4096L == 0L) checkCancelled(cancelled)
                    resampler!!.accept(sample)
                }
            }
        }
        return decodeCodec(file, cancelled, output)
    }

    private fun decodeCodec(file: File, cancelled: () -> Boolean, output: (Float) -> Unit): AudioInfo {
        val extractor = MediaExtractor()
        var codec: MediaCodec? = null
        var started = false
        try {
            extractor.setDataSource(file.absolutePath)
            val track = (0 until extractor.trackCount).firstOrNull {
                extractor.getTrackFormat(it).getString(MediaFormat.KEY_MIME)?.startsWith("audio/") == true
            } ?: throw IOException("В записи нет звуковой дорожки")
            extractor.selectTrack(track)
            val inputFormat = extractor.getTrackFormat(track)
            val mime = inputFormat.getString(MediaFormat.KEY_MIME) ?: throw IOException("Неизвестный аудиоформат")
            val duration = if (inputFormat.containsKey(MediaFormat.KEY_DURATION)) inputFormat.getLong(MediaFormat.KEY_DURATION) / 1000 else 0
            var rate = inputFormat.getInteger(MediaFormat.KEY_SAMPLE_RATE)
            var channels = inputFormat.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
            var encoding = AudioFormat.ENCODING_PCM_16BIT
            var resampler = PcmResampler(rate, 16000, output)
            codec = MediaCodec.createDecoderByType(mime)
            codec.configure(inputFormat, null, null, 0)
            codec.start()
            started = true
            val info = MediaCodec.BufferInfo()
            var inputEnded = false
            var lastActivity = SystemClock.elapsedRealtime()
            while (true) {
                checkCancelled(cancelled)
                if (!inputEnded) {
                    val index = codec.dequeueInputBuffer(10000)
                    if (index >= 0) {
                        val buffer = codec.getInputBuffer(index) ?: throw IOException("Аудиодекодер не выдал буфер")
                        buffer.clear()
                        val size = extractor.readSampleData(buffer, 0)
                        if (size < 0) {
                            codec.queueInputBuffer(index, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            inputEnded = true
                        } else {
                            codec.queueInputBuffer(index, 0, size, extractor.sampleTime, 0)
                            extractor.advance()
                        }
                        lastActivity = SystemClock.elapsedRealtime()
                    }
                }
                when (val index = codec.dequeueOutputBuffer(info, 10000)) {
                    MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                        val f = codec.outputFormat
                        rate = f.getInteger(MediaFormat.KEY_SAMPLE_RATE)
                        channels = f.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
                        require(channels in 1..8) { "Неподдерживаемое число аудиоканалов" }
                        encoding = if (f.containsKey(MediaFormat.KEY_PCM_ENCODING)) f.getInteger(MediaFormat.KEY_PCM_ENCODING) else AudioFormat.ENCODING_PCM_16BIT
                        resampler = PcmResampler(rate, 16000, output)
                        lastActivity = SystemClock.elapsedRealtime()
                    }
                    MediaCodec.INFO_TRY_AGAIN_LATER -> {
                        if (SystemClock.elapsedRealtime() - lastActivity > 30000) throw IOException("Аудиодекодер не отвечает")
                    }
                    else -> if (index >= 0) {
                        try {
                            val buffer = codec.getOutputBuffer(index) ?: throw IOException("Нет PCM-данных")
                            buffer.position(info.offset)
                            buffer.limit(info.offset + info.size)
                            readPcm(buffer.slice().order(ByteOrder.LITTLE_ENDIAN), channels, encoding, resampler)
                        } finally { codec.releaseOutputBuffer(index, false) }
                        lastActivity = SystemClock.elapsedRealtime()
                        if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) break
                    }
                }
            }
            return AudioInfo(rate, channels, duration)
        } finally {
            if (started) runCatching { codec?.stop() }
            codec?.release()
            extractor.release()
        }
    }

    private fun readPcm(buffer: ByteBuffer, channels: Int, encoding: Int, resampler: PcmResampler) {
        val bytes = when (encoding) {
            AudioFormat.ENCODING_PCM_16BIT -> 2
            AudioFormat.ENCODING_PCM_FLOAT -> 4
            AudioFormat.ENCODING_PCM_8BIT -> 1
            else -> throw IOException("Неподдерживаемый PCM-кодек: $encoding")
        }
        if (buffer.remaining() % (bytes * channels) != 0) throw IOException("Неполный аудиокадр")
        while (buffer.remaining() >= bytes * channels) {
            var sum = 0f
            repeat(channels) {
                sum += when (encoding) {
                    AudioFormat.ENCODING_PCM_FLOAT -> buffer.float
                    AudioFormat.ENCODING_PCM_8BIT -> ((buffer.get().toInt() and 255) - 128) / 128f
                    else -> buffer.short / 32768f
                }
            }
            resampler.accept(sum / channels)
        }
    }

    private fun checkCancelled(cancelled: () -> Boolean) {
        if (cancelled() || Thread.currentThread().isInterrupted) throw CancellationException("Обработка остановлена")
    }
}
