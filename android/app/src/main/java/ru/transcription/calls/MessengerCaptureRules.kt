package ru.transcription.calls

/** Decisions shared by the shell capture and local tests; no Android or device state. */
object MessengerCaptureRules {
    fun supported(sdk: Int, record: Boolean, output: Boolean, voice: Boolean, routing: Boolean) =
        sdk >= 34 && record && output && voice && routing

    fun target(mode: Int, allowed: Set<Int>, playback: Set<Int>, microphones: Set<Int>): Int {
        if (mode != 3 || playback.size != 1 || microphones.size != 1) return -1
        val uid = playback.single()
        return if (uid >= 10000 && uid in allowed && uid in microphones) uid else -1
    }

    fun hasTwoSidedSignal(rxSamples: Long, txSamples: Long, rxNonzero: Long, txNonzero: Long) =
        rxSamples >= 1600 && txSamples >= 1600 && rxNonzero >= 160 && txNonzero >= 160

    fun mix(rx: Int, tx: Int): Short = ((rx + tx) / 2).coerceIn(-32768, 32767).toShort()
}
