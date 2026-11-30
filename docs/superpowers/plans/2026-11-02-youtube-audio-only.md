# YouTube temporary audio implementation plan

**Goal:** For YouTube, download audio only, delete it immediately after recognition and retain only local anonymized text. Never offer or perform Drive upload for these results.

**Authorized design:** The user explicitly selected temporary audio and immediate deletion. Keep local video/meeting behavior. An owned context manager spans download and processing; the pipeline callback removes audio between ASR and anonymization. Failure/cancellation also closes the context. YouTube results use a text-only session independent of a source file so reopening and formatting still work.

## Tasks

- [x] Backend agent: implement `temporary_youtube_audio(...)` context manager, no video formats or permanent downloads, test cleanup and real short audio download.
- [x] Root: add pipeline `on_transcribed` callback and `source_kind`; add version-2 YouTube text sessions, formatting/restart support, and Drive rejection.
- [x] Root: use one cancellable background job from URL through text, hide Drive button for YouTube, handle cancellation without a dangling source file.
- [x] Run targeted RED/GREEN tests, full regression suite and a real short end-to-end check; verify deletion before anonymization.
- [x] Deploy, update docs, report local TXT path and disposable test artifacts on D:. No new worktree.

## Review focus

- Audio must be absent before privacy inference starts and after cancel/error.
- Download success must not mark cancellation as published before the pipeline finishes.
- A ready YouTube text must restore and reformat after source deletion; it must never acquire a video upload association.
- Existing local video results must preserve source validation, upload, and formatting.
- Old downloads are not inferred to be disposable user media; cleanup is limited to newly owned temporary audio and known test artifacts.

Verification: 273 regression tests ran successfully (3 skipped); installed YouTube tests 34/34 passed. Real audio-only download: M4A309156 bytes, no video stream, removed. Real GigaAM/Metrika test on local 5.1-second Russian reference: audio deleted after ASR, absent during privacy_loading, all raw temp removed. Fresh lifecycle review found no material issues. Windows PowerShell build passed; installed modules match tested source. Old owned YouTube video smoke and current ASR smoke/cache removed. No user media or sessions deleted; no cloud upload.
