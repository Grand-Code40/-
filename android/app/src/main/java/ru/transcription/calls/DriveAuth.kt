package ru.transcription.calls

import android.accounts.Account
import android.content.Context
import com.google.android.gms.auth.api.identity.AuthorizationRequest
import com.google.android.gms.auth.api.identity.ClearTokenRequest
import com.google.android.gms.auth.api.identity.Identity
import com.google.android.gms.common.api.Scope
import com.google.android.gms.tasks.Tasks
import java.io.IOException
import java.util.concurrent.TimeUnit

class DriveAuthRequired : IOException("Нужен вход в выбранный Google-аккаунт")

object DriveAuth {
    const val SCOPE = "https://www.googleapis.com/auth/drive.file"
    fun request(email: String? = null, picker: Boolean = false): AuthorizationRequest {
        val builder = AuthorizationRequest.builder().setRequestedScopes(listOf(Scope(SCOPE))).setOptOutIncludingGrantedScopes(true)
        if (email != null) builder.setAccount(Account(email, "com.google"))
        if (picker) builder.setPrompt(AuthorizationRequest.Prompt.CONSENT or AuthorizationRequest.Prompt.SELECT_ACCOUNT)
            .addResourceParameter(AuthorizationRequest.ResourceParameter.PICKER_OAUTH_TRIGGER, "true")
            .addResourceParameter(AuthorizationRequest.ResourceParameter.PICKER_ALLOW_FOLDER_SELECTION, "true")
            .addResourceParameter(AuthorizationRequest.ResourceParameter.PICKER_MIMETYPES, DriveApi.FOLDER)
        return builder.build()
    }
    fun token(context: Context, email: String): String {
        val result = Tasks.await(Identity.getAuthorizationClient(context).authorize(request(email)), 45, TimeUnit.SECONDS)
        if (result.hasResolution() || result.accessToken.isNullOrBlank() || !result.grantedScopes.contains(SCOPE)) throw DriveAuthRequired()
        return result.accessToken!!
    }
    fun clearRejectedToken(context: Context, token: String) {
        Tasks.await(Identity.getAuthorizationClient(context).clearToken(ClearTokenRequest.builder().setToken(token).build()), 10, TimeUnit.SECONDS)
    }
}
