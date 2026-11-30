package ru.transcription.calls

import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Build
import android.os.Bundle
import android.os.Process
import android.os.SystemClock
import java.io.OutputStream
import java.lang.reflect.Method
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.abs

/** Shell-only, opt-out-respecting playback tap. This never changes mode, device or volume. */
internal class MessengerCapture(private val context: Context, private val targetUid: Int) {
    @Volatile private var stopped = false
    @Volatile private var started = false
    private val stopperStarted = AtomicBoolean(false)
    @Volatile private var rx: AudioRecord? = null
    @Volatile private var tx: AudioRecord? = null
    private var policy: Any? = null
    private var policyRegistered = false
    private var unregisterPolicy: Method? = null

    companion object {
        private val packages = setOf("com.whatsapp", "com.whatsapp.w4b", "org.telegram.messenger", "org.telegram.messenger.web", "com.discord")
        private const val rate = 16000

        /** Caller clears Binder identity before entering this method. Probe never opens audio. */
        fun probe(context: Context, allowedUids: IntArray): Bundle {
            val result = Bundle().apply { putBoolean("available", false); putInt("uid", -1); putInt("mode", -1) }
            try {
                check(Process.myUid() == 2000) { "Нужен Shizuku в режиме ADB" }
                fun granted(name: String) = context.checkPermission("android.permission.$name", Process.myPid(), Process.myUid()) == PackageManager.PERMISSION_GRANTED
                check(MessengerCaptureRules.supported(Build.VERSION.SDK_INT, granted("RECORD_AUDIO"), granted("CAPTURE_AUDIO_OUTPUT"), granted("CAPTURE_VOICE_COMMUNICATION_OUTPUT"), granted("MODIFY_AUDIO_ROUTING"))) {
                    "Для мессенджеров нужны Android 14+ и системные разрешения Shizuku; прошивка их не предоставила"
                }
                val allowed = allowedUids.filter { uid ->
                    uid >= 10000 && context.packageManager.getPackagesForUid(uid)?.let { names ->
                        names.isNotEmpty() && names.all { it in packages }
                    } == true
                }.toSet()
                val manager = context.getSystemService(AudioManager::class.java)
                val mode = manager.mode
                result.putInt("mode", mode)
                // Hidden getters expose real UIDs only to the privileged shell. Failure is closed.
                val players = manager.activePlaybackConfigurations.filter { config ->
                    config.audioAttributes.usage == AudioAttributes.USAGE_VOICE_COMMUNICATION &&
                        config.javaClass.getMethod("isActive").invoke(config) == true
                }.map { config -> (config.javaClass.getMethod("getClientUid").invoke(config) as Int) }.filter { it != 2000 }.toSet()
                val recordings = manager.activeRecordingConfigurations
                result.putBoolean("targetSilenced", recordings.any { config ->
                    config.isClientSilenced && (config.javaClass.getMethod("getClientUid").invoke(config) as Int) in allowed
                })
                val microphones = recordings.filter { config ->
                    config.clientAudioSource == MediaRecorder.AudioSource.VOICE_COMMUNICATION && !config.isClientSilenced
                }.map { config -> (config.javaClass.getMethod("getClientUid").invoke(config) as Int) }.filter { it != 2000 }.toSet()
                result.putBoolean("available", true)
                result.putInt("uid", MessengerCaptureRules.target(mode, allowed, players, microphones))
                result.putString("reason", "")
            } catch (e: Exception) {
                result.putString("reason", e.cause?.message ?: e.message ?: "Прошивка не предоставляет данные аудиозвонка")
            }
            return result
        }
    }

    private fun stillTarget(): Boolean {
        val p = probe(context, intArrayOf(targetUid))
        return p.getBoolean("available") && p.getInt("uid", -1) == targetUid
    }

    @SuppressLint("MissingPermission", "PrivateApi")
    @Synchronized private fun start() {
        check(!stopped && stillTarget()) { "Активный разговор мессенджера изменился или недоступен" }
        try {
            val ruleType = Class.forName("android.media.audiopolicy.AudioMixingRule")
            val ruleBuilderType = Class.forName("android.media.audiopolicy.AudioMixingRule\$Builder")
            val ruleBuilder = ruleBuilderType.getConstructor().newInstance()
            ruleBuilderType.getMethod("setTargetMixRole", Int::class.javaPrimitiveType).invoke(ruleBuilder, ruleType.getField("MIX_ROLE_PLAYERS").getInt(null))
            val addRule = ruleBuilderType.getMethod("addMixRule", Int::class.javaPrimitiveType, Any::class.java)
            addRule.invoke(ruleBuilder, ruleType.getField("RULE_MATCH_ATTRIBUTE_USAGE").getInt(null),
                AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION).build())
            addRule.invoke(ruleBuilder, ruleType.getField("RULE_MATCH_UID").getInt(null), targetUid)
            // AudioService enables voice capture after checking the shell permission. No privileged
            // playback override: AOSP still refuses players marked NO_SYSTEM_CAPTURE.
            val rule = ruleBuilderType.getMethod("build").invoke(ruleBuilder)
            val mixType = Class.forName("android.media.audiopolicy.AudioMix")
            val mixBuilderType = Class.forName("android.media.audiopolicy.AudioMix\$Builder")
            val mixBuilder = mixBuilderType.getConstructor(ruleType).newInstance(rule)
            val playbackFormat = AudioFormat.Builder().setSampleRate(rate).setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build()
            mixBuilderType.getMethod("setFormat", AudioFormat::class.java).invoke(mixBuilder, playbackFormat)
            val flags = mixType.getField("ROUTE_FLAG_LOOP_BACK_RENDER").getInt(null)
            check(flags == 3) { "Неизвестные флаги безопасного захвата" }
            mixBuilderType.getMethod("setRouteFlags", Int::class.javaPrimitiveType).invoke(mixBuilder, flags)
            val mix = mixBuilderType.getMethod("build").invoke(mixBuilder)
            val policyType = Class.forName("android.media.audiopolicy.AudioPolicy")
            // Resolve cleanup before acquiring any policy, so an unsupported API cannot leave a tap.
            unregisterPolicy = AudioManager::class.java.getDeclaredMethod("unregisterAudioPolicyAsyncStatic", policyType)
                .apply { isAccessible = true }
            val policyBuilderType = Class.forName("android.media.audiopolicy.AudioPolicy\$Builder")
            val policyBuilder = policyBuilderType.getConstructor(Context::class.java).newInstance(context)
            policyBuilderType.getMethod("addMix", mixType).invoke(policyBuilder, mix)
            val createdPolicy = policyBuilderType.getMethod("build").invoke(policyBuilder)
            policy = createdPolicy
            check(stillTarget()) { "Звонок изменился перед подключением звука" }
            val register = AudioManager::class.java.getDeclaredMethod("registerAudioPolicyStatic", policyType).apply { isAccessible = true }
            check(register.invoke(null, createdPolicy) as Int == 0) { "Прошивка запретила запись входящего звука мессенджера" }
            policyRegistered = true
            rx = policyType.getMethod("createAudioRecordSink", mixType).invoke(createdPolicy, mix) as? AudioRecord
            check(rx?.state == AudioRecord.STATE_INITIALIZED) { "Не удалось открыть входящий звук мессенджера" }
            check(rx?.channelCount == 1 && rx?.sampleRate == rate) { "Входящий звук имеет неподдерживаемый формат" }
            val minimum = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            check(minimum > 0) { "Формат записи мессенджера недоступен" }
            val microphoneFormat = AudioFormat.Builder().setSampleRate(rate).setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build()
            tx = AudioRecord.Builder().setContext(context).setAudioSource(MediaRecorder.AudioSource.VOICE_COMMUNICATION)
                .setPrivacySensitive(false).setAudioFormat(microphoneFormat).setBufferSizeInBytes(maxOf(minimum * 4, 16384)).build()
            check(tx?.state == AudioRecord.STATE_INITIALIZED) { "Не удалось открыть голос пользователя" }
            check(!stopped && stillTarget()) { "Звонок завершён до начала записи" }
            rx!!.startRecording()
            check(!stopped) { "Запись остановлена пользователем" }
            tx!!.startRecording()
            started = true
            check(!stopped) { "Запись остановлена пользователем" }
            check(rx!!.recordingState == AudioRecord.RECORDSTATE_RECORDING && tx!!.recordingState == AudioRecord.RECORDSTATE_RECORDING) { "Android не начал оба аудиопотока" }
        } catch (e: Exception) { close(); throw e }
    }

    fun capture(output: OutputStream, isRunning: () -> Boolean, onFrame: (Int, Long, Long) -> Unit) {
        try {
            start()
            val downlink = ShortArray(320)
            val uplink = ShortArray(320)
            val bytes = ByteArray(640)
            var checkedAt = 0L
            while (!stopped && isRunning()) {
                val now = SystemClock.elapsedRealtime()
                if (now - checkedAt >= 250) {
                    val current = probe(context, intArrayOf(targetUid))
                    check(current.getBoolean("available")) { current.getString("reason").orEmpty() }
                    check(!current.getBoolean("targetSilenced")) { "Android заглушил микрофон мессенджера; запись остановлена" }
                    if (current.getInt("uid", -1) != targetUid) break
                    check(rx?.activeRecordingConfiguration?.isClientSilenced != true && tx?.activeRecordingConfiguration?.isClientSilenced != true) { "Android заглушил один из аудиопотоков" }
                    checkedAt = now
                }
                if (!readFrame(rx, downlink, isRunning) || !readFrame(tx, uplink, isRunning)) break
                var rxSignal = 0L
                var txSignal = 0L
                for (i in downlink.indices) {
                    val r = downlink[i].toInt()
                    val t = uplink[i].toInt()
                    if (abs(r) > 32) rxSignal++
                    if (abs(t) > 32) txSignal++
                    val sample = MessengerCaptureRules.mix(r, t).toInt()
                    bytes[i * 2] = sample.toByte()
                    bytes[i * 2 + 1] = (sample shr 8).toByte()
                }
                if (!stopped && isRunning()) { output.write(bytes); onFrame(320, rxSignal, txSignal) }
            }
        } finally { close() }
    }

    private fun readFrame(recorder: AudioRecord?, samples: ShortArray, isRunning: () -> Boolean): Boolean {
        var offset = 0
        while (offset < samples.size && !stopped && isRunning()) {
            val count = recorder?.read(samples, offset, samples.size - offset, AudioRecord.READ_BLOCKING) ?: -1
            if (stopped || !isRunning()) return false
            check(count > 0) { "Аудиопоток мессенджера остановился: $count" }
            offset += count
        }
        return offset == samples.size && !stopped && isRunning()
    }

    fun requestStop() {
        stopped = true
        // Never hold a Binder stop request behind a vendor call. During setup the worker
        // sees stopped before/after startRecording and closes its own partial resources.
        // Once active, one stopper can unblock read(); the owner enforces a five-second
        // worker join and terminates the shell service if firmware does not cooperate.
        if (started && stopperStarted.compareAndSet(false, true)) {
            val downlink = rx
            val uplink = tx
            Thread({
                runCatching { downlink?.stop() }
                runCatching { uplink?.stop() }
            }, "messenger-audio-stop").apply { isDaemon = true; start() }
        }
    }

    @Synchronized private fun close() {
        stopped = true
        started = false
        // Cleanup runs on the capture thread; it never recursively starts a stopper.
        runCatching { rx?.stop() }
        runCatching { tx?.stop() }
        runCatching { rx?.release() }; rx = null
        runCatching { tx?.release() }; tx = null
        val existing = policy
        policy = null
        if (existing != null && policyRegistered) {
            policyRegistered = false
            checkNotNull(unregisterPolicy).invoke(null, existing)
        }
    }
}
