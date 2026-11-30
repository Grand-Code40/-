package ru.transcription.calls

import java.io.Closeable
import java.io.File
import java.io.FileOutputStream
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** PCM16/16 kHz mono. The data survives abrupt termination and the header is repairable. */
class WaveWriter private constructor(private val output: FileOutputStream) : Closeable {
    private var bytes = 0L
    private var closed = false
    constructor(file: File) : this(FileOutputStream(file))
    constructor(descriptor: java.io.FileDescriptor) : this(FileOutputStream(descriptor))
    init { output.write(header(0)) }
    fun write(samples: ShortArray, count: Int) {
        check(!closed)
        require(count in 0..samples.size)
        check(bytes + count * 2L < 0xfffffff0L) { "Запись достигла предела WAV" }
        val buffer = ByteBuffer.allocate(count * 2).order(ByteOrder.LITTLE_ENDIAN)
        for (i in 0 until count) buffer.putShort(samples[i])
        output.write(buffer.array())
        bytes += count * 2L
    }
    override fun close() {
        if (closed) return
        closed = true
        try {
            output.channel.position(0)
            output.write(header(bytes))
            output.fd.sync()
        } finally { output.close() }
    }
    companion object {
        fun repair(file: File): Long {
            require(file.length() >= 44) { "Запись не содержит WAV-данных" }
            val size = ((file.length() - 44) / 2) * 2
            RandomAccessFile(file, "rw").use { stream ->
                stream.setLength(44 + size)
                stream.seek(0)
                stream.write(header(size))
                stream.fd.sync()
            }
            return size / 32 // milliseconds, 16 kHz * 2 bytes
        }
        private fun header(bytes: Long): ByteArray = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN).apply {
            put("RIFF".toByteArray()); putInt((36 + bytes).toInt()); put("WAVEfmt ".toByteArray()); putInt(16)
            putShort(1); putShort(1); putInt(16000); putInt(32000); putShort(2); putShort(16)
            put("data".toByteArray()); putInt(bytes.toInt())
        }.array()
    }
}
