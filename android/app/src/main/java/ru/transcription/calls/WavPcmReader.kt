package ru.transcription.calls

import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** Reads uncompressed RIFF/WAVE without buffering the whole recording or using Android codecs. */
object WavPcmReader {
    fun decode(input: InputStream, onFormat: (AudioInfo) -> Unit = {}, onSample: (Float) -> Unit): AudioInfo {
        if (String(read(input, 4), Charsets.US_ASCII) != "RIFF") throw IOException("Не RIFF/WAVE")
        read(input, 4)
        if (String(read(input, 4), Charsets.US_ASCII) != "WAVE") throw IOException("Не WAVE")
        var format: Format? = null
        while (true) {
            val tag = String(read(input, 4), Charsets.US_ASCII)
            val size = uint32(read(input, 4), 0)
            when (tag) {
                "fmt " -> {
                    if (size !in 16..65536) throw IOException("Повреждён заголовок WAV")
                    val bytes = read(input, size.toInt())
                    val code = uint16(bytes, 0)
                    val channels = uint16(bytes, 2)
                    val rate = uint32(bytes, 4).toInt()
                    val align = uint16(bytes, 12)
                    val bits = uint16(bytes, 14)
                    if (code !in listOf(1, 3) || channels !in 1..8 || rate !in 1000..384000 ||
                        bits !in listOf(8, 16, 24, 32) || (code == 3 && bits != 32) || align != channels * bits / 8)
                        throw IOException("Неподдерживаемый WAV: нужен PCM или float32")
                    format = Format(code, channels, rate, align, bits)
                }
                "data" -> {
                    val f = format ?: throw IOException("В WAV отсутствует fmt")
                    if (size % f.align != 0L) throw IOException("Неполный PCM-кадр в WAV")
                    val info = AudioInfo(f.rate, f.channels, (size / f.align) * 1000 / f.rate)
                    onFormat(info)
                    val frame = ByteArray(f.align)
                    var remaining = size
                    while (remaining > 0) {
                        readFully(input, frame)
                        var mono = 0f
                        for (ch in 0 until f.channels) mono += sample(frame, ch * f.bits / 8, f)
                        onSample((mono / f.channels).coerceIn(-1f, 1f))
                        remaining -= f.align
                    }
                    return info
                }
                else -> skipFully(input, size)
            }
            if (size % 2L != 0L) skipFully(input, 1)
        }
    }
    private data class Format(val code: Int, val channels: Int, val rate: Int, val align: Int, val bits: Int)
    private fun sample(b: ByteArray, at: Int, f: Format): Float {
        val value = if (f.code == 3) Float.fromBits(uint32(b, at).toInt()) else when (f.bits) {
            8 -> ((b[at].toInt() and 255) - 128) / 128f
            16 -> uint16(b, at).toShort() / 32768f
            24 -> {
                val raw = (b[at].toInt() and 255) or ((b[at + 1].toInt() and 255) shl 8) or (b[at + 2].toInt() shl 16)
                raw / 8388608f
            }
            32 -> uint32(b, at).toInt() / 2147483648f
            else -> throw IOException("Неподдерживаемый PCM")
        }
        if (!value.isFinite()) throw IOException("Некорректный PCM в WAV")
        return value
    }
    private fun uint16(b: ByteArray, at: Int) = (b[at].toInt() and 255) or ((b[at + 1].toInt() and 255) shl 8)
    private fun uint32(b: ByteArray, at: Int) = ByteBuffer.wrap(b, at, 4).order(ByteOrder.LITTLE_ENDIAN).int.toLong() and 0xffffffffL
    private fun read(input: InputStream, n: Int) = ByteArray(n).also { readFully(input, it) }
    private fun readFully(input: InputStream, buffer: ByteArray) {
        var pos = 0
        while (pos < buffer.size) {
            val n = input.read(buffer, pos, buffer.size - pos)
            if (n < 0) throw EOFException("Файл WAV оборван")
            if (n == 0) continue
            pos += n
        }
    }
    private fun skipFully(input: InputStream, n: Long) {
        var left = n
        while (left > 0) {
            val count = input.skip(left)
            if (count > 0) left -= count else {
                if (input.read() < 0) throw EOFException("Файл WAV оборван")
                left--
            }
        }
    }
}
