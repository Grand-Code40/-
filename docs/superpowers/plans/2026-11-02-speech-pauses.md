# Speech pauses and speaker preview

Observed: the running GUI enables speakers, but the live callback contains plain text only. Voice alignment currently appears only in the final saved output. The user also reports repeated «Продолжение следует», including near the start.

The original 88-minute input had two independent audio tracks; the GUI decoded only track 0. At 05:00–06:00 that track is active about 14% of the time, versus 75% on track 1 (correlation 0.0004). The user has now merged the tracks and restarted with a single-audio-stream file. Preserve that new run and do not change audio-track selection as part of this fix.

Whisper currently receives every pause except a completely zero-valued recording. The installed OpenVINO API has no Whisper no-speech threshold. Add local Silero VAD using existing OpenVINO CPU, with conservative padding and a timestamp mapping back to the original recording. Do not blacklist sentences that could actually be spoken. Keep the existing ASR model and the existing whole-input generation/streaming path, rather than introducing new artificial ASR boundaries.

The GUI pipeline enables VAD; the legacy CLI keeps its explicit behavior. Diarization remains on the original audio. Map compact-audio word timestamps back before matching voices. Empty speech bypasses ASR. Missing VAD must report an actionable installation error, not silently bypass filtering.

Before anonymization, replace the plain draft with the complete timestamped/speaker-aligned draft. Clearly state in the live window that speaker labels arrive after recognition. Only the anonymized final result is published; raw previews remain RAM-only.

Validate mapping at removed gaps, short/quiet speech conservatism, silence and noise, callback order, final speaker labels and no raw logging. Compare only the first minute of the current merged video, plus a confirmed bad short interval if necessary. Do not interrupt or compete with the user's full ASR run. Deploy after the active job completes. Artifacts exclusively under D:\DrawingAI_runs\speech-fix-2026-11-02; no worktree.

Completed:
- User's merged full run finished untouched: two speakers, no «Продолжение следует» in final text. Deployed only after that job ended.
- 202 tests: 199 passed, 3 skipped recorder integration tests. Independent review found no blockers; fixed custom-home recovery guidance and updated a cancellation-test fixture for VAD metadata.
- Pinned Silero model installed (1,290,145 bytes including MIT/manifest). CPU VAD first60s: 1.828s including compile; retained57.536s. Silence and two noise fixtures produced no speech.
- Installed app first60s: no extra phrase in live or final text; raw speaker preview at26.507s before privacy; complete63.616s. One speaker matches the completed full recording's first minute (initial test expectation of two was corrected against that reference).
- Installed app79.38–139.38s: both speakers in raw preview at25.271s before privacy, complete62.724s, no extra phrase, original time bounds/order preserved.
- Deployed source hashes match; current user's last-session pairing retained. Removed3,209,356bytes of temporary audio/model copies. Both minute test results and numeric reports remain under the task artifact folder, which is disposable. No worktree.
