package ru.transcription.calls

import org.junit.Assert.*
import org.junit.Test

class DriveConsentTest {
    private val a = DriveConfiguration.select(null, DriveSelection("account-a", "a@example.invalid", "root-a", "Транскрипция", "calls-a"))
    private val b = DriveConfiguration.select(a, DriveSelection("account-b", "b@example.invalid", "root-a", "Транскрипция", "calls-b"))
    @Test fun dismissalAndOldArchiveNeverAuthorizeUpload() {
        assertFalse(DriveConsent.canUpload("READY", UploadState(), a))
        assertFalse(DriveConsent.canUpload("READY", UploadState(consent = "LOCAL"), a))
    }
    @Test fun consentIsBoundToOneDestinationAndCompletedText() {
        val requested = DriveConsent.send(UploadState(), a)
        assertTrue(DriveConsent.canUpload("READY", requested, a))
        assertFalse(DriveConsent.canUpload("PROCESSING", requested, a))
        assertFalse(DriveConsent.canUpload("READY", requested, b))
        assertFalse(DriveConsent.canUpload("READY", requested, a.copy(selection = a.selection.copy(rootId = "other"))))
    }
    @Test fun connectingAccountDoesNotBindAnEarlierUnaddressedRequest() {
        val requested = DriveConsent.send(UploadState(), null)
        assertEquals("CONFIG", requested.status)
        assertFalse(DriveConsent.canUpload("READY", requested, a))
    }
    @Test fun cancellationRetainsRemoteEvidenceAndRevokesPermission() {
        val sent = DriveConsent.send(UploadState(), a).copy(audioId = "known-audio", audioDone = true)
        val local = DriveConsent.local(sent)
        assertFalse(DriveConsent.canUpload("READY", local, a))
        assertEquals("known-audio", local.audioId)
        assertTrue(local.audioDone)
    }
    @Test fun retrySameDestinationRetainsIdsButExplicitNewDestinationResetsThem() {
        val old = DriveConsent.send(UploadState(), a).copy(folderId = "f", audioId = "a", textId = "t")
        assertEquals("a", DriveConsent.send(old, a).audioId)
        assertEquals("", DriveConsent.send(old, b).audioId)
    }
    @Test fun returningToOldDestinationDoesNotReviveRevokedConsent() {
        val approvedForA = DriveConsent.send(UploadState(), a)
        val revokedAfterChoosingB = approvedForA.copy(status = "DESTINATION")
        assertFalse(DriveConsent.canUpload("READY", revokedAfterChoosingB, a))
    }
    @Test fun initialRecordsHaveDistinctDecisionRevisions() {
        val first = UploadState()
        val second = UploadState()
        assertTrue(first.revision.isNotBlank())
        assertNotEquals(first.revision, second.revision)
    }
    @Test fun destinationGenerationChangesEvenWhenReturningToTheOriginalFolder() {
        val consent = DriveConsent.send(UploadState(), a)
        val returnedToA = DriveConfiguration.select(b, a.selection)
        assertNotEquals(a.generation, returnedToA.generation)
        assertFalse(DriveConsent.canUpload("READY", consent, returnedToA))
        val reconfirmed = DriveConsent.send(consent, returnedToA)
        assertTrue(DriveConsent.canUpload("READY", reconfirmed, returnedToA))
    }
    @Test fun verifiedSameDestinationReauthorizationPreservesConsent() {
        val consent = DriveConsent.send(UploadState(), a)
        val reauthorized = DriveConfiguration.select(a, a.selection.copy(email = "renamed@example.invalid"))
        assertEquals(a.generation, reauthorized.generation)
        assertTrue(DriveConsent.canUpload("READY", consent, reauthorized))
    }
    @Test fun staleSendActionCannotUseNewDestinationOrReverseNewerLocalChoice() {
        val first = UploadState()
        assertNull(DriveConsent.approve(first, first.revision, b, a.generation))
        val local = DriveConsent.keepLocal(first, first.revision)!!
        assertNull(DriveConsent.approve(local, first.revision, a, a.generation))
        assertEquals("LOCAL", local.consent)
    }
    @Test fun staleLocalActionCannotReverseNewerSendChoice() {
        val first = UploadState()
        val sent = DriveConsent.approve(first, first.revision, a, a.generation)!!
        assertNull(DriveConsent.keepLocal(sent, first.revision))
        assertEquals("SEND", sent.consent)
    }
    @Test fun unconfiguredActionCannotStartSendingAfterAccountIsConnected() {
        val first = UploadState()
        assertNull(DriveConsent.approve(first, first.revision, a, null))
        assertEquals("CONFIG", DriveConsent.approve(first, first.revision, null, null)!!.status)
    }
    @Test fun oldWorkRequestCannotConsumeANewerApproval() {
        val first = DriveConsent.send(UploadState(), a)
        val newer = DriveConsent.send(first, a)
        assertFalse(DriveConsent.canRun("READY", newer, a, first.revision, a.generation))
        assertFalse(DriveConsent.canRun("READY", newer, a, newer.revision, "old-generation"))
        assertTrue(DriveConsent.canRun("READY", newer, a, newer.revision, a.generation))
    }
    @Test fun persistedGenerationAndRevisionSurviveRestartButLegacyApprovalFailsClosed() {
        val consent = DriveConsent.send(UploadState(), a)
        val restored = UploadState.from(consent.json())
        assertTrue(DriveConsent.canRun("READY", restored, a, consent.revision, a.generation))
        val legacy = consent.json().apply { remove("configGeneration") }
        assertFalse(DriveConsent.canUpload("READY", UploadState.from(legacy), a))
    }
    @Test fun versionOneRecordsWithoutUploadMetadataHaveStableDistinctDecisions() {
        val first = UploadState.from(null, "record-a")
        assertEquals(first.revision, UploadState.from(null, "record-a").revision)
        assertNotEquals(first.revision, UploadState.from(null, "record-b").revision)
        val incomplete = org.json.JSONObject().put("consent", "ASK")
        assertEquals(first.revision, UploadState.from(incomplete, "record-a").revision)
        assertNotNull(DriveConsent.approve(first, first.revision, a, a.generation))
        assertFalse(DriveConsent.canUpload("READY", first, a))
    }
    @Test fun actionDisplayedBeforeCompletionCannotDowngradeCompletedPair() {
        val pending = DriveConsent.send(UploadState(), a)
        val complete = pending.copy(status = "DONE", audioDone = true, textDone = true)
        assertNull(DriveConsent.keepLocal(complete, pending.revision))
        assertNull(DriveConsent.approve(complete, pending.revision, a, a.generation))
    }
}
