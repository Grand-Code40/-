package ru.transcription.calls

import android.annotation.SuppressLint
import android.content.AttributionSource
import android.content.Context
import android.content.ContextWrapper
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Bundle
import android.os.Binder
import android.os.IBinder
import android.os.ParcelFileDescriptor
import android.os.Process
import androidx.annotation.Keep
import java.util.concurrent.atomic.AtomicBoolean
import java.io.OutputStream
import kotlin.math.abs

/** Runs only in the explicitly authorized Shizuku uid 2000 user service. No MIC fallback. */
@Keep
class ShellRecorder @Keep constructor(private val context: Context) : IShellRecorder.Stub() {
    private val ownerUid = context.applicationInfo.uid
    private val running = AtomicBoolean(false)
    @Volatile private var reader: Thread? = null
    @Volatile private var audio: AudioRecord? = null
    @Volatile private var messenger: MessengerCapture? = null
    @Volatile private var pipeOutput: OutputStream? = null
    @Volatile private var state = "IDLE"
    @Volatile private var error = ""
    @Volatile private var sampleCount = 0L
    @Volatile private var nonzero = 0L
    @Volatile private var rxNonzero = 0L
    @Volatile private var txNonzero = 0L
    @Volatile private var kind = "SIM"
    @Volatile private var targetUid = -1
    private var owner: IBinder? = null
    private val ownerDied = IBinder.DeathRecipient { requestStop() }

    @Synchronized override fun start(lifetime: IBinder): ParcelFileDescriptor {
        return begin(lifetime, -1)
    }
    @Synchronized override fun startMessenger(lifetime: IBinder, uid: Int): ParcelFileDescriptor {
        enforceOwner()
        val identity = Binder.clearCallingIdentity()
        try {
            val probe = MessengerCapture.probe(shellContext(), intArrayOf(uid))
            check(probe.getBoolean("available")) { probe.getString("reason").orEmpty() }
            check(uid >= 10000 && probe.getInt("uid", -1) == uid) { "Активный разговор мессенджера не найден" }
        } finally { Binder.restoreCallingIdentity(identity) }
        return begin(lifetime, uid)
    }
    override fun probeMessenger(allowedUids: IntArray): Bundle {
        enforceOwner()
        val identity = Binder.clearCallingIdentity()
        return try { MessengerCapture.probe(shellContext(), allowedUids) }
        finally { Binder.restoreCallingIdentity(identity) }
    }
    private fun begin(lifetime: IBinder, uid: Int): ParcelFileDescriptor {
        enforceOwner()
        check(Process.myUid() == 2000) { "Пилот требует Shizuku в режиме ADB (uid 2000)" }
        check(!running.get() && reader?.isAlive != true) { "Запись уже идёт" }
        owner = lifetime
        lifetime.linkToDeath(ownerDied, 0)
        sampleCount = 0L
        nonzero = 0L
        rxNonzero = 0L; txNonzero = 0L
        targetUid = uid
        kind = if (uid >= 10000) "MESSENGER" else "SIM"
        error = ""
        state = "STARTING"
        running.set(true)
        val pipe = ParcelFileDescriptor.createPipe()
        reader = Thread({ capture(pipe[1]) }, "call-audio-reader").apply { start() }
        return pipe[0]
    }

    @SuppressLint("MissingPermission")
    private fun capture(output: ParcelFileDescriptor) {
        try {
            ParcelFileDescriptor.AutoCloseOutputStream(output).use { writer ->
                pipeOutput = writer
                val shellContext = shellContext()
                if (kind == "MESSENGER") {
                    val helper = MessengerCapture(shellContext, targetUid)
                    messenger = helper
                    if (!running.get()) helper.requestStop()
                    helper.capture(writer, { running.get() }) { samples, rxSignal, txSignal ->
                        sampleCount += samples
                        rxNonzero += rxSignal; txNonzero += txSignal
                        nonzero += maxOf(rxSignal, txSignal)
                        state = if (MessengerCaptureRules.hasTwoSidedSignal(sampleCount, sampleCount, rxNonzero, txNonzero)) "RECORDING" else "WAITING_AUDIO"
                    }
                    return@use
                }
                val minimum = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
                check(minimum > 0) { "Телефон не поддерживает PCM 16 кГц для записи" }
                val recorder = AudioRecord.Builder().setContext(shellContext)
                    .setAudioSource(MediaRecorder.AudioSource.VOICE_CALL)
                    .setAudioFormat(AudioFormat.Builder().setSampleRate(16000).setChannelMask(AudioFormat.CHANNEL_IN_MONO).setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                    .setBufferSizeInBytes(maxOf(minimum * 4, 16384)).build()
                audio = recorder
                check(recorder.state == AudioRecord.STATE_INITIALIZED) { "VOICE_CALL недоступен на этой прошивке" }
                recorder.startRecording()
                check(recorder.recordingState == AudioRecord.RECORDSTATE_RECORDING) { "Android не начал захват звука звонка" }
                val buffer = ShortArray(4096)
                while (running.get()) {
                    val n = recorder.read(buffer, 0, buffer.size, AudioRecord.READ_BLOCKING)
                    if (!running.get()) break
                    check(n > 0) { "Захват звука завершился с кодом $n" }
                    val bytes = ByteArray(n * 2)
                    for (i in 0 until n) {
                        bytes[i * 2] = buffer[i].toByte()
                        bytes[i * 2 + 1] = (buffer[i].toInt() shr 8).toByte()
                    }
                    writer.write(bytes)
                    sampleCount += n
                    for (i in 0 until n) if (abs(buffer[i].toInt()) > 3) nonzero++
                    state = if (nonzero > 0) "RECORDING" else "WAITING_AUDIO"
                }
            }
            state = if (error.isEmpty()) "STOPPED" else "ERROR"
        } catch (e: Exception) {
            if (running.get()) {
                error = "${e.javaClass.simpleName}: ${e.message ?: "VOICE_CALL недоступен"}"
                state = "ERROR"
            } else state = "STOPPED"
        } finally {
            running.set(false)
            runCatching { audio?.stop() }
            audio?.release()
            audio = null
            messenger = null
            pipeOutput = null
            runCatching { output.close() }
            runCatching { owner?.unlinkToDeath(ownerDied, 0) }
            owner = null
        }
    }
    private fun requestStop() {
        running.set(false)
        runCatching { messenger?.requestStop() }
        runCatching { audio?.stop() }
        runCatching { pipeOutput?.close() }
    }
    override fun stop(): Bundle {
        enforceOwner()
        requestStop()
        reader?.join(5000)
        if (reader?.isAlive == true) {
            error = "Аудиопоток не остановился за 5 секунд"
            state = "ERROR"
        }
        return status()
    }
    override fun status(): Bundle {
        enforceOwner()
        return Bundle().apply {
            putString("state", state); putString("error", error)
            putLong("samples", sampleCount); putLong("nonzero", nonzero); putInt("uid", Process.myUid())
            putString("kind", kind); putInt("targetUid", targetUid)
            putLong("rxSamples", if (kind == "MESSENGER") sampleCount else 0)
            putLong("txSamples", if (kind == "MESSENGER") sampleCount else 0)
            putLong("rxNonzero", rxNonzero); putLong("txNonzero", txNonzero)
            putBoolean("twoSidedSignal", kind == "MESSENGER" && MessengerCaptureRules.hasTwoSidedSignal(sampleCount, sampleCount, rxNonzero, txNonzero))
            putBoolean("readerAlive", reader?.isAlive == true)
        }
    }
    private fun enforceOwner() { check(Binder.getCallingUid() == ownerUid) { "Недопустимый клиент записи" } }
    private fun shellContext(): Context = object : ContextWrapper(context) {
        override fun getPackageName() = "com.android.shell"
        override fun getOpPackageName() = "com.android.shell"
        override fun getAttributionSource(): AttributionSource = AttributionSource.Builder(Process.myUid()).setPackageName("com.android.shell").build()
        override fun getApplicationContext(): Context = this
    }
    override fun destroy() {
        check(Binder.getCallingUid() in listOf(ownerUid, 2000)) { "Недопустимый клиент" }
        requestStop(); reader?.join(5000); kotlin.system.exitProcess(0)
    }
}
