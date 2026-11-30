# Meeting workflow implementation plan

> **For agentic workers:** Use task-local tests, then one independent whole-change review. The user authorized autonomous implementation; do not require another design approval.

**Goal:** One-button screen + system audio + microphone recording, stop → local transcription and Metrika anonymization, optional explicit transfer of video + anonymized TXT to Google Drive.

**Architecture:** Keep the existing Python/Tk app and isolated workers. A dedicated portable OBS instance uses its own D: configuration and authenticated websocket; the client connects to 127.0.0.1, while OBS binds IPv4 interfaces. A Drive module copies only explicitly selected completed results into the official Drive desktop client's user-selected folder. No automatic cloud transfer. Keep original media, never persist raw transcript outside job temp.

**Tech stack:** Python 3.11, Tk, OpenVINO, Metrika, OBS 31 installed locally, Windows Google Drive desktop client. Optional local Nemotron diarization.

**Spec:** PRODUCT.md and DESIGN.md, latest user messages.

## Constraints and decisions
- All recording, models, caches, tests and intermediate files stay on D:\DrawingAI_runs. Installed app stays transcriber-app-2026-11-01 for existing shortcut compatibility.
- User selected video + anonymized text for manual Google Drive upload, and **720p, more frames**. Builder chooses **20 fps, H.264 1200 kbit/s, AAC 96 kbit/s**, roughly 0.58 GB/h before overhead. Preserve aspect ratio; no upscaling small sources. Use hardware Intel encoder if supported, CPU fallback.
- Record primary monitor, default playback device and default microphone. Capture microphone + desktop once each. MKV tolerates unclean exit; show actual saving/recording state and elapsed time.
- Existing OBS profile/scenes untouched. Only owned recorder process may be stopped. Never stop a pre-existing user's recording.
- Google sign-in is deferred by user. Desktop integration may only claim local handoff, not verified cloud upload. Runtime recording/results folder must not be under Drive.
- Main screen has primary record/stop action, secondary file action, contextual text conversion and Drive buttons. Settings retains timestamp mode and adds only speaker and Drive connection controls.
- Close during recording must finalize media; transcription can be cancelled without deleting video. Keep safe local source/result pairing for reopening and manual retry.

## Tasks
1. **Recorder** (`recorder.py`, `tools/setup_recorder.ps1`, `tests/test_recorder.py`): write failing contract tests for fixed compact settings, ownership, insufficient disk, duplicate start/stop and recovery; prepare dedicated portable runtime; start/stop/progress API; validate with controlled media source and inspect encoded format/size. No uncontrolled screen recording during automation.
2. **Drive** (`drive_sync.py`, `tests/test_drive_sync.py`, setup helper): explicit export of video + anonymized TXT, atomic file publication, deterministic retry, no hidden automatic uploads, cancellation; discover/select Drive desktop folder and provide connection entry point; offline tests and no real upload before login/button.
3. **Speech speed and dialogue** (`privacy.py`, `transcribe.py`, `diarization.py`, `worker.py`, `pipeline.py`, tests): adopt verified no_init_weights/tokenizer reuse and D: bytecode cache; verify Whisper .words; join safe speaker IDs while preserving words/times, labels through privacy and text exports; one-minute real verification only.
4. **Application integration** (`app.py`, `preferences.py`, `session_store.py`, `build_app.ps1`): preserve sharp minimalist UI, record timer, stop→pipeline, choose existing file, output opens, explicit Drive handoff, last completed meeting persistence. Meaningful state-transition tests, component layout checks at Windows DPI.
5. **Release validation**: build deployed app, run unit suite, one-minute local pipeline and synthetic recording; independent review and targeted fixes; docs updated; report measured time/size and removable D: intermediates. No worktree/commit required in this untracked nested project.

## Review focus
- Recording failure or app close must not silently lose saved media or leave owned recorder running.
- Drive disabled/disconnected or transfer failure must not imply upload success; retry must never copy a different video's transcript.
- No raw transcript, speaker real names or private metadata escape into final exports.
- Audio track must contain both microphone and playback; one-hour durations must not use short-only diarizer mode.
- Cancellation during conversion/publication or copying must be serialized, and source files must survive.

## Progress
- [x] Requirements and interfaces recorded; recording size target updated to 720p/20fps.
- [x] Recorder: QSV 60-second synthetic video 9,830,068 bytes; CPU fallback and abrupt parent crash independently exercised. Deployed runtime installed; actual screen/microphone capture is activated only by the user's Record button.
- [x] Drive: manual export, frozen session source/text expectations, retries/cancellation/conflicts, D: cache setup helper. Login, installer launch and real cloud transfer are deliberately pending user's later Connect action.
- [x] Speech: optional generic speaker labels, bounded word alignment, no_init_weights + tokenizer reuse verified identical. Full-source minute pipeline verified; loading latency varies by filesystem cache/load.
- [x] UI/build: deployed sources SHA-identical; original desktop shortcut updated; state/layout tests use own hidden Tk components, IBM Plex and Windows DPI.
- [x] Validation/docs/cleanup sizes: final suite 95 tests, 92 pass + 3 opt-in recorder integration skips; all 3 integrations passed separately. Independent reviewer found 2 issues, both reproduced and fixed: malformed saved metadata and pre-worker source/text mutation. Installed GUI minute completed in 47.93 seconds (60s input, 104 words, anonymized=true, speakers=true), stderr empty, raw job removed.

## Delivery evidence
- Installed app: D:\DrawingAI_runs\transcriber-app-2026-11-01\app\Транскрипция.exe.
- GUI result: D:\DrawingAI_runs\transcriber-app-2026-11-01\results\Запись_20261102_115036_cdda2ab2.
- Removable test recorder copy: D:\DrawingAI_runs\meeting-recorder-2026-11-02 (485,185,365 bytes).
- Empty Drive test folder: D:\DrawingAI_runs\meeting-drive-2026-11-02 (0 bytes).
- Reports currently 2,429,904 bytes; runtime ZIP D:\DrawingAI_runs\diarization-2026-11-01\downloads\runtime.zip is removable (22,417,032 bytes). Keep the neighboring .gguf model and deployed recorder/runtime caches.
- No worktrees created. No Google upload performed. Actual remote upload needs the user's account, and physical capture devices were not recorded during tests.
