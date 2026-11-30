# Browser Google Drive and bordered controls

Goal: replace the desktop Drive folder dependency with system-browser Google OAuth and direct, manual API upload; update buttons to near-black fills, visible borders and large settings choices.

User correction supersedes the prior desktop-client plan. Keep recorder, transcription, anonymization and source/result pairing unchanged. No transcription re-benchmark needed for this change. All persistent runtime data, secrets, tests and reports on D:\DrawingAI_runs. No real Google upload during implementation.

## Interfaces / tasks
- Auth task owns `google_auth.py`, `tests/test_google_auth.py`, `docs/GOOGLE-OAUTH.md`: `GoogleAuth(home=HOME)`, `.status()->dict(client_configured:bool,connected:bool)`, `.import_client_file(path)`, `.connect(cancel=None,emit=callback)`, `.access_token(cancel=None,force_refresh=False)->str`, `.disconnect()`. Desktop OAuth JSON validates Google endpoints. Open system browser, PKCE S256, random state and callback path, 127.0.0.1 ephemeral port. Request only drive.file. Store credential/token state with Windows user DPAPI. Helpers `write_protected_json(path,data)` and `read_protected_json(path)->dict|None` are shared with upload state. No password input in app or chat, no token/code logs. Missing OAuth client is an explicit first-setup state, never fabricated credentials. Official Google registration requires user's signed-in account; implement everything independent of it before requesting input.
- Upload task owns `drive_api.py`, `tests/test_drive_api.py`: `upload_meeting(video,result_folder,*,home=HOME,cancel=None,emit=callback,expected_source_stamp=None,expected_text_sha256=None)->dict(folder_url:str,remote_verified:bool)`. Use GoogleAuth.access_token, pinned HTTPS Google API endpoints, single retry of auth refresh, resumable bounded chunks for long videos, durable protected session state, idempotent file IDs and retry, source/result expectations before any remote mutation. Upload only original video and sanitized TXT. Place files in app-created «Транскрипция» folder/meeting subfolder, verify remote bytes/checksum before success. Connect alone must never upload/create files. Cancel preserves resumable transfer and never reports success; JobControl serializes final completion. Offline protocol fixtures test 308/200/401/errors/retry/cancellation/account/source changes.
- Parent owns `app.py`, prefs/build/docs/UI tests: use new auth/upload APIs, remove active desktop-folder workflow/setup packaging, contextual first-use OAuth registration guidance + JSON import only when needed; browser login normal path. Near-black buttons with 1-2px light borders, selected setting full-width button border; no tiny radio circles. Settings choices remain keyboard accessible and state explicit. Keep IBM Plex and graphite window; no design approval needed because user specified correction.
- Review and release: test only affected/new modules plus regression suite; build and compare deployed hashes. Verify own Tk layout at DPI using permitted component checks, no screenshot bypass. Final report distinguishes implemented browser flow from real sign-in/upload if OAuth registration is still missing.

## Progress
- [ ] OAuth and protected state
- [ ] Direct resumable upload
- [ ] Bordered UI and integration
- [ ] Independent review/tests/build
- [ ] Real app registration/login if user account available
