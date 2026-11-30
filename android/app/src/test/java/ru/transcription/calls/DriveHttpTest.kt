package ru.transcription.calls

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

class DriveHttpTest {
    @Test fun permissionIdentityComesFromDriveNotTokenString() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("{\"user\":{\"permissionId\":\"account-a\",\"emailAddress\":\"a@example.invalid\"}}"))
            val api = DriveApi("fake-test-token", server.url("/"))
            assertEquals("account-a", api.identity().first)
            assertEquals("Bearer fake-test-token", server.takeRequest().getHeader("Authorization"))
        }
    }
    @Test fun existingExactFileIsVerifiedWithoutSendingAudioAgain() {
        val file = File.createTempFile("drive-fixture-", ".txt").apply { writeText("Контрольный текст") }
        try {
            MockWebServer().use { server ->
                val md5 = MessageDigest.getInstance("MD5").digest(file.readBytes()).joinToString("") { "%02x".format(it) }
                server.enqueue(MockResponse().setBody("{\"id\":\"audio-id\",\"size\":\"${file.length()}\",\"md5Checksum\":\"$md5\",\"parents\":[\"folder-id\"],\"trashed\":false}"))
                DriveApi("fake", server.url("/")).uploadFile("audio-id", "folder-id", file, "audio.wav", "audio/wav") {}
                assertEquals(1, server.requestCount)
                assertEquals("GET", server.takeRequest().method)
            }
        } finally { file.delete() }
    }
    @Test fun wrongParentNeverGetsOverwritten() {
        val file = File.createTempFile("drive-parent-", ".txt").apply { writeText("test") }
        try {
            MockWebServer().use { server ->
                server.enqueue(MockResponse().setBody("{\"id\":\"audio-id\",\"size\":\"0\",\"parents\":[\"another-folder\"],\"trashed\":false}"))
                try { DriveApi("fake", server.url("/")).uploadFile("audio-id", "folder-id", file, "audio.wav", "audio/wav") {}; fail("Wrong parent must stop upload") }
                catch (_: DriveDestinationException) { }
                assertEquals(1, server.requestCount)
            }
        } finally { file.delete() }
    }
    @Test fun deniedHttpResponseNeverAppearsSuccessful() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setResponseCode(403).setBody("{\"error\":{\"message\":\"not allowed\"}}"))
            try { DriveApi("fake", server.url("/")).identity(); fail("403 must throw") }
            catch (e: DriveHttpException) { assertEquals(403, e.code) }
        }
    }

    @Test(timeout = 10_000) fun missingTranscriptDoesNotStartSendingAudio() {
        val audio = File.createTempFile("drive-missing-text-", ".wav")
        val text = File.createTempFile("drive-missing-text-", ".txt")
        try {
            audio.writeBytes(ByteArray(128))
            MockWebServer().use { server ->
                server.enqueue(MockResponse().setResponseCode(403))
                val target = DriveSelection("account-a", "a@example.invalid", "root-id", "Транскрипция", "calls-id")
                val state = DriveConsent.send(UploadState(), DriveConfiguration.select(null, target))
                val transfer = DriveTransfer(DriveApi("fake", server.url("/")))
                assertThrows(DriveLocalFilesException::class.java) {
                    transfer.run(state, "test-call", audio, text, { fail("Unexpected upload state") }) {}
                }
                assertEquals(0, server.requestCount)
            }
        } finally {
            audio.delete()
            text.delete()
        }
    }

    @Test(timeout = 20_000) fun retriesAnIncompletePairWithTheSameIdsAndVerifiesBothFiles() {
        val chunkSize = 1024 * 1024
        val audio = File.createTempFile("drive-pair-", ".wav")
        val text = File.createTempFile("drive-pair-", ".txt")
        try {
            audio.writeBytes(ByteArray(chunkSize + 3) { (it % 127).toByte() })
            text.writeText("Проверка отправки")
            MockWebServer().use { server ->
                server.start()
                val target = DriveSelection("account-a", "a@example.invalid", "root-id", "Транскрипция", "calls-id")
                val folderName = "test-call"
                fun json(body: String) = server.enqueue(MockResponse().setBody(body))
                fun missing() = server.enqueue(MockResponse().setResponseCode(404))
                fun folder(name: String, parent: String) = """{"name":"$name","mimeType":"${DriveApi.FOLDER}","parents":["$parent"],"capabilities":{"canAddChildren":true}}"""
                fun file(source: File? = null): String {
                    val md5 = source?.let { MessageDigest.getInstance("MD5").digest(it.readBytes()).joinToString("") { byte -> "%02x".format(byte) } }.orEmpty()
                    return """{"size":"${source?.length() ?: 0}","md5Checksum":"$md5","parents":["call-id"]}"""
                }
                fun setupChecks() {
                    json("""{"user":{"permissionId":"account-a","emailAddress":"a@example.invalid"}}""")
                    json(folder("Транскрипция", "drive-root"))
                    json(folder("Звонки", "root-id"))
                }
                fun session(path: String) = server.enqueue(MockResponse().setHeader("Location", server.url(path)))

                setupChecks()
                json("""{"ids":["call-id","audio-id","text-id"]}""")
                missing()
                json("{}") // Create the call folder.
                json(folder(folderName, "calls-id"))
                missing()
                json("{}") // Create the WAV metadata with the reserved ID.
                json(file())
                session("/resumable/audio")
                server.enqueue(MockResponse().setResponseCode(308).setHeader("Range", "bytes=0-${chunkSize - 1}"))
                json("{}")
                json(file(audio))
                missing()
                json("{}") // Create the TXT metadata with the reserved ID.
                json(file())
                session("/resumable/text-first")
                server.enqueue(MockResponse().setResponseCode(503))

                val transfer = DriveTransfer(DriveApi("fake", server.url("/")))
                var saved = DriveConsent.send(UploadState(), DriveConfiguration.select(null, target))
                val statuses = mutableListOf<UploadState>()
                val save: (UploadState) -> Unit = { state -> saved = state; statuses.add(state) }
                try {
                    transfer.run(saved, folderName, audio, text, save) {}
                    fail("A failed TXT upload must leave the pair incomplete")
                } catch (e: DriveHttpException) {
                    assertEquals(503, e.code)
                }
                assertTrue(saved.audioDone)
                assertFalse(saved.textDone)
                assertNotEquals("DONE", saved.status)
                assertEquals(listOf("call-id", "audio-id", "text-id"), listOf(saved.folderId, saved.audioId, saved.textId))

                setupChecks()
                json(folder(folderName, "calls-id"))
                json(file(audio)) // Already complete. The client should never resend these bytes.
                json(file()) // Existing TXT metadata.
                session("/resumable/text-retry")
                json("{}")
                json(file(text))
                val done = transfer.run(saved, folderName, audio, text, save) {}

                assertEquals("DONE", done.status)
                assertTrue(done.audioDone && done.textDone)
                assertEquals(listOf(false, true, true, true), statuses.map { it.audioDone })
                assertEquals(listOf(false, false, false, true), statuses.map { it.textDone })
                val requests = List(server.requestCount) { checkNotNull(server.takeRequest(1, TimeUnit.SECONDS)) }
                val createdIds = requests.filter { it.method == "POST" }.map { org.json.JSONObject(it.body.readUtf8()).getString("id") }
                assertEquals(listOf("call-id", "audio-id", "text-id"), createdIds)
                assertEquals(1, requests.count { it.requestUrl?.encodedPath == "/drive/v3/files/generateIds" })
                val sessions = requests.filter { it.method == "PATCH" }.map { it.requestUrl?.encodedPath }
                assertEquals(listOf("/upload/drive/v3/files/audio-id", "/upload/drive/v3/files/text-id", "/upload/drive/v3/files/text-id"), sessions)
                val puts = requests.filter { it.method == "PUT" }
                assertEquals(listOf("/resumable/audio", "/resumable/audio", "/resumable/text-first", "/resumable/text-retry"), puts.map { it.path })
                assertEquals("bytes 0-${chunkSize - 1}/${audio.length()}", puts[0].getHeader("Content-Range"))
                assertEquals("bytes $chunkSize-${audio.length() - 1}/${audio.length()}", puts[1].getHeader("Content-Range"))
                assertEquals(text.readText(), puts.last().body.readUtf8())
            }
        } finally {
            audio.delete()
            text.delete()
        }
    }
}
