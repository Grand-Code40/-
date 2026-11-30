package ru.transcription.calls

import org.junit.Assert.*
import org.junit.Test

class MessengerCaptureRulesTest {
    @Test fun requiresRealShellGrantsAndAndroid14() {
        assertTrue(MessengerCaptureRules.supported(34, true, true, true, true))
        assertFalse(MessengerCaptureRules.supported(33, true, true, true, true))
        assertFalse(MessengerCaptureRules.supported(34, false, true, true, true))
        assertFalse(MessengerCaptureRules.supported(34, true, false, true, true))
        assertFalse(MessengerCaptureRules.supported(34, true, true, false, true))
        assertFalse(MessengerCaptureRules.supported(34, true, true, true, false))
    }

    @Test fun selectsOnlyOneAllowedActiveVoiceConversation() {
        assertEquals(10123, MessengerCaptureRules.target(3, setOf(10123), setOf(10123), setOf(10123)))
        assertEquals(-1, MessengerCaptureRules.target(2, setOf(10123), setOf(10123), setOf(10123)))
        assertEquals(-1, MessengerCaptureRules.target(3, setOf(10123), setOf(10124), setOf(10124)))
        assertEquals(-1, MessengerCaptureRules.target(3, setOf(10123), setOf(10123), emptySet()))
        assertEquals(-1, MessengerCaptureRules.target(3, setOf(10123), emptySet(), setOf(10123)))
        assertEquals(-1, MessengerCaptureRules.target(3, setOf(10123, 10124), setOf(10123, 10124), setOf(10123)))
        assertEquals(-1, MessengerCaptureRules.target(3, setOf(10123), setOf(10123), setOf(10123, 10124)))
        assertEquals(-1, MessengerCaptureRules.target(3, setOf(2000), setOf(2000), setOf(2000)))
    }

    @Test fun oneSidedAudioAndTinyBlipsAreNotTwoSidedEvidence() {
        assertFalse(MessengerCaptureRules.hasTwoSidedSignal(16000, 16000, 1600, 0))
        assertFalse(MessengerCaptureRules.hasTwoSidedSignal(16000, 16000, 0, 1600))
        assertFalse(MessengerCaptureRules.hasTwoSidedSignal(100, 100, 100, 100))
        assertTrue(MessengerCaptureRules.hasTwoSidedSignal(16000, 16000, 1600, 1600))
    }

    @Test fun mixingPreservesBothSidesWithoutOverflow() {
        assertEquals(32767.toShort(), MessengerCaptureRules.mix(32767, 32767))
        assertEquals((-32768).toShort(), MessengerCaptureRules.mix(-32768, -32768))
        assertEquals(1000.toShort(), MessengerCaptureRules.mix(2000, 0))
        assertEquals((-1000).toShort(), MessengerCaptureRules.mix(0, -2000))
        assertEquals(0.toShort(), MessengerCaptureRules.mix(1000, -1000))
    }
}
