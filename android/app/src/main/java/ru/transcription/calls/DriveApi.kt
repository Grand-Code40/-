package ru.transcription.calls

import okhttp3.*
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.RandomAccessFile
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

class DriveHttpException(val code: Int) : IOException("Google Диск: HTTP $code")
class DriveDestinationException(message: String) : IOException(message)

/** Real Drive HTTP client; test endpoint is permitted only on loopback. Never logs bodies/tokens. */
class DriveApi(private val token: String, private val base: HttpUrl = "https://www.googleapis.com/".toHttpUrl(), private val guard: () -> Unit = {}) {
    private val client = OkHttpClient.Builder().connectTimeout(20, TimeUnit.SECONDS).readTimeout(60, TimeUnit.SECONDS)
        .writeTimeout(60, TimeUnit.SECONDS).callTimeout(90, TimeUnit.SECONDS).followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false).build()
    init { require((base.host == "www.googleapis.com" && base.isHttps) || base.host in listOf("localhost", "127.0.0.1", "::1")) }
    fun identity(): Pair<String, String> {
        val user = json("GET", url("drive/v3/about", "fields" to "user(permissionId,emailAddress)")).getJSONObject("user")
        val id = user.getString("permissionId"); val email = user.getString("emailAddress")
        require(id.isNotBlank() && email.isNotBlank())
        return id to email
    }
    fun file(id: String): JSONObject? = try { json("GET", url("drive/v3/files/${id(id)}", "fields" to "id,name,mimeType,parents,size,md5Checksum,trashed,driveId,capabilities(canAddChildren)")) }
        catch (e: DriveHttpException) { if (e.code == 404) null else throw e }
    fun validateFolder(value: JSONObject, expectedName: String? = null, parent: String? = null) {
        if (value.optBoolean("trashed") || value.optString("mimeType") != FOLDER || value.optJSONObject("capabilities")?.optBoolean("canAddChildren") != true)
            throw DriveDestinationException("Выбранная папка недоступна для записи")
        if (value.optString("driveId").isNotEmpty()) throw DriveDestinationException("Выберите папку в «Мой диск»; общие диски Workspace пока не поддерживаются")
        if (expectedName != null && value.optString("name") != expectedName) throw DriveDestinationException("Выберите папку «$expectedName»")
        if (parent != null && !parents(value).contains(parent)) throw DriveDestinationException("Папка находится вне выбранного архива")
    }
    fun findFolders(parent: String, name: String): List<JSONObject> {
        val q = "'${id(parent)}' in parents and name = '${name.replace("'", "\\'")}' and mimeType = '$FOLDER' and trashed = false"
        val result = json("GET", url("drive/v3/files", "q" to q, "fields" to "files(id,name,mimeType,parents,trashed,driveId,capabilities(canAddChildren)),nextPageToken", "pageSize" to "100"))
        if (result.optString("nextPageToken").isNotEmpty()) throw DriveDestinationException("Найдено несколько папок. Выберите нужную через Google Диск")
        val files = result.getJSONArray("files")
        return (0 until files.length()).map { files.getJSONObject(it) }
    }
    fun generateIds(count: Int): List<String> {
        val ids = json("GET", url("drive/v3/files/generateIds", "count" to count.toString(), "space" to "drive", "type" to "files")).getJSONArray("ids")
        check(ids.length() == count)
        return (0 until ids.length()).map { ids.getString(it) }
    }
    fun ensureFolder(remoteId: String, parent: String, name: String) {
        val current = file(remoteId)
        if (current != null) { validateFolder(current, name, parent); return }
        val metadata = JSONObject().put("id", id(remoteId)).put("name", name).put("mimeType", FOLDER).put("parents", JSONArray().put(id(parent)))
        try { json("POST", url("drive/v3/files", "fields" to "id"), metadata) }
        catch (e: DriveHttpException) { if (e.code != 409) throw e }
        validateFolder(file(remoteId) ?: throw IOException("Папка не подтверждена Google Диском"), name, parent)
    }
    fun uploadFile(remoteId: String, parent: String, source: File, name: String, mime: String, checkpoint: () -> Unit) {
        require(source.isFile && source.length() > 0) { "Локальный файл отсутствует или пуст" }
        guard(); checkpoint()
        val checksum = md5(source)
        var current = file(remoteId)
        if (current != null) {
            validateParent(current, parent)
            if (matches(current, source.length(), checksum)) return
        } else {
            val metadata = JSONObject().put("id", id(remoteId)).put("name", name).put("mimeType", mime).put("parents", JSONArray().put(id(parent)))
            try { json("POST", url("drive/v3/files", "fields" to "id"), metadata) }
            catch (e: DriveHttpException) { if (e.code != 409) throw e }
            current = file(remoteId) ?: throw IOException("Созданный файл не подтверждён")
            validateParent(current, parent)
            if (matches(current, source.length(), checksum)) return
        }
        guard(); checkpoint()
        val request = Request.Builder().url(url("upload/drive/v3/files/${id(remoteId)}", "uploadType" to "resumable"))
            .patch("{}".toRequestBody(JSON)).header("X-Upload-Content-Type", mime).header("X-Upload-Content-Length", source.length().toString())
        val location = execute(request).use { response ->
            checkSuccess(response)
            response.header("Location") ?: throw IOException("Google Диск не вернул адрес загрузки")
        }.toHttpUrl()
        if (location.host != base.host || location.scheme != base.scheme || location.port != base.port)
            throw IOException("Непроверенный адрес загрузки Google Диска")
        RandomAccessFile(source, "r").use { data ->
            var offset = 0L
            val total = data.length()
            while (offset < total) {
                guard(); checkpoint()
                val bytes = ByteArray(minOf(1024 * 1024L, total - offset).toInt())
                data.seek(offset); data.readFully(bytes)
                val end = offset + bytes.size - 1
                execute(Request.Builder().url(location).put(bytes.toRequestBody(mime.toMediaType())).header("Content-Range", "bytes $offset-$end/$total")).use { response ->
                    if (response.code == 308) {
                        val accepted = response.header("Range")?.substringAfterLast('-')?.toLongOrNull()?.plus(1) ?: 0
                        if (accepted <= offset || accepted > end + 1) throw IOException("Google Диск не подтвердил блок файла")
                        offset = accepted
                    } else { checkSuccess(response); offset = total }
                }
            }
        }
        guard(); checkpoint()
        val verified = file(remoteId) ?: throw IOException("Загрузка не подтверждена")
        validateParent(verified, parent)
        if (!matches(verified, source.length(), checksum)) throw IOException("Контрольная сумма загруженного файла не совпала")
    }
    private fun validateParent(file: JSONObject, parent: String) {
        if (file.optBoolean("trashed") || !parents(file).contains(parent)) throw DriveDestinationException("Удалённый файл перемещён или недоступен. Отправка остановлена")
    }
    private fun matches(file: JSONObject, size: Long, md5: String) = file.optString("size").toLongOrNull() == size && file.optString("md5Checksum").equals(md5, true)
    private fun parents(file: JSONObject): List<String> = file.optJSONArray("parents")?.let { a -> (0 until a.length()).map(a::getString) }.orEmpty()
    private fun md5(file: File): String {
        val md = MessageDigest.getInstance("MD5")
        file.inputStream().use { input -> val buffer = ByteArray(65536); while (true) { guard(); val count = input.read(buffer); if (count < 0) break; md.update(buffer, 0, count) } }
        return md.digest().joinToString("") { "%02x".format(it) }
    }
    private fun id(value: String): String { require(value.matches(Regex("[A-Za-z0-9_-]+"))) { "Некорректный ID Google Диска" }; return value }
    private fun url(path: String, vararg query: Pair<String, String>) = base.resolve(path)!!.newBuilder().apply { query.forEach { addQueryParameter(it.first, it.second) } }.build()
    private fun json(method: String, url: HttpUrl, body: JSONObject? = null): JSONObject = execute(Request.Builder().url(url).method(method, body?.toString()?.toRequestBody(JSON))).use {
        checkSuccess(it); JSONObject(it.body?.string() ?: "{}")
    }
    private fun execute(builder: Request.Builder): Response { guard(); return client.newCall(builder.header("Authorization", "Bearer $token").build()).execute() }
    private fun checkSuccess(response: Response) { if (!response.isSuccessful) throw DriveHttpException(response.code) }
    companion object { const val FOLDER = "application/vnd.google-apps.folder"; private val JSON = "application/json; charset=utf-8".toMediaType() }
}
