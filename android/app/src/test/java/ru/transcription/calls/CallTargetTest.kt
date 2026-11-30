package ru.transcription.calls

import org.junit.Assert.*
import org.junit.Test

class CallTargetTest {
    private val telegram = CallTarget(CallSource.TELEGRAM, 10107)
    private val discord = CallTarget(CallSource.DISCORD, 10108)

    @Test fun ordinaryPlaybackNeverArmsAMessengerRecording() {
        val selector = CallTargetSelector()
        selector.observe(false, telegram, 100)
        assertNull(selector.desired(false))
    }

    @Test fun simTakesPriorityOverARecognizedMessenger() {
        val selector = CallTargetSelector()
        selector.observe(true, telegram, 100)
        assertEquals(CallTarget.SIM, selector.desired(true))
        assertEquals(telegram, selector.desired(false))
    }

    @Test fun queuedCaptureMustRecheckArmingAndSimPriorityBeforeOpeningAudio() {
        assertFalse(telegram.canStart(armed = false, simActive = false))
        assertFalse(telegram.canStart(armed = true, simActive = true))
        assertTrue(telegram.canStart(armed = true, simActive = false))
        assertFalse(CallTarget.SIM.canStart(armed = true, simActive = false))
        assertTrue(CallTarget.SIM.canStart(armed = true, simActive = true))
    }

    @Test fun briefPlaybackGapKeepsTheSessionButLossOfCommunicationEndsIt() {
        val selector = CallTargetSelector()
        selector.observe(true, telegram, 100)
        selector.observe(true, null, 900)
        assertEquals(telegram, selector.desired(false))
        selector.observe(false, null, 1000)
        assertNull(selector.desired(false))
    }

    @Test fun longLossOfAppSignalClearsEvenWhenAndroidStaysInCommunicationMode() {
        val selector = CallTargetSelector()
        selector.observe(true, telegram, 100)
        selector.observe(true, null, 3200)
        assertNull(selector.desired(false))
    }

    @Test fun aDifferentMessengerSelectsANewRecordingTarget() {
        val selector = CallTargetSelector()
        selector.observe(true, telegram, 100)
        selector.observe(true, discord, 200)
        assertEquals(discord, selector.desired(false))
    }

    @Test fun knownPackagesAreDistinctAndOldRecordsReadAsPhoneCalls() {
        assertEquals(CallSource.WHATSAPP, CallSource.fromPackage("com.whatsapp"))
        assertEquals(CallSource.WHATSAPP_BUSINESS, CallSource.fromPackage("com.whatsapp.w4b"))
        assertEquals(CallSource.TELEGRAM, CallSource.fromPackage("org.telegram.messenger.web"))
        assertEquals(CallSource.DISCORD, CallSource.fromPackage("com.discord"))
        assertNull(CallSource.fromPackage("com.example.player"))
        assertEquals(CallSource.SIM, CallSource.fromArchive(""))
    }
}
