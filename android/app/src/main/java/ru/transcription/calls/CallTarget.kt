package ru.transcription.calls

enum class CallSource(val label: String, vararg val packages: String) {
    SIM("Телефон"),
    WHATSAPP("WhatsApp", "com.whatsapp"),
    WHATSAPP_BUSINESS("WhatsApp Business", "com.whatsapp.w4b"),
    TELEGRAM("Telegram", "org.telegram.messenger", "org.telegram.messenger.web"),
    DISCORD("Discord", "com.discord");

    val isMessenger: Boolean get() = this != SIM

    companion object {
        fun fromPackage(name: String): CallSource? = entries.firstOrNull { name in it.packages }
        fun fromArchive(name: String): CallSource = entries.firstOrNull { it.name == name } ?: SIM
    }
}

data class CallTarget(val source: CallSource, val uid: Int = -1) {
    fun canStart(armed: Boolean, simActive: Boolean): Boolean =
        armed && (if (source.isMessenger) !simActive else simActive)

    companion object {
        val SIM = CallTarget(CallSource.SIM)
    }
}

/** Hold a known voice call through a short gap in active tracks, never across a mode change. */
class CallTargetSelector {
    private var messenger: CallTarget? = null
    private var lastActiveAt = 0L

    fun observe(inCommunication: Boolean, target: CallTarget?, now: Long) {
        when {
            !inCommunication -> messenger = null
            target != null -> {
                messenger = target
                lastActiveAt = now
            }
            now - lastActiveAt >= 3_000L -> messenger = null
        }
    }

    fun desired(simActive: Boolean): CallTarget? = if (simActive) CallTarget.SIM else messenger
}
