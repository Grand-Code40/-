# Live processing window

User decision: show the draft immediately, then replace it with the completed anonymized TXT. Draft preview is memory-only; only existing job-owned temporary files are allowed and remain covered by pipeline cleanup.

Keep the existing graphite, sharp, IBM Plex interface. Add an outlined «Ход обработки» control beside Settings. Its nonmodal, resizable window shows the stage, approximate overall percentage, and selectable read-only text. Closing it hides the window without affecting work. Reopening restores the current in-memory preview. Auto-scroll follows only when the reader is at the bottom.

The installed OpenVINO text callback has no audio-position callback. Estimate ASR progress from received characters and decoded duration, cap it below the end of the ASR phase, and label it «Примерный прогресс». Actual anonymizer windows advance the final phase. Only atomic successful completion reaches 100%. Text may arrive in blocks corresponding to internal recognition windows.

Implementation:
1. Backend: batch append-only text callbacks, reset on GPU/CPU retry, flush final tail, emit actual decoded duration. Preserve existing recognition and anonymization algorithms.
2. Add a bounded memory progress model and a nonmodal Tk window. Clear drafts on cancellation, failure, or a new source; display only validated final results as anonymized.
3. Integrate the model into app events and the main progress bar. Never serialize preview content to the diagnostic status file. Include new modules in deployment.
4. Verify reset/retry, final replacement, reopened window, cancellation, scroll and small-window layout, oversized text, and diagnostic privacy. Run the full suite with temporary files on D:.
5. Process only 05:00–06:00 of the supplied video. Record metadata/counts, never raw preview text. Independently review, deploy, and verify deployed sources and startup.

Artifacts: D:\DrawingAI_runs\live-progress-2026-11-02. No worktree required for this existing local app.

Completed verification:
- 179 unit/integration tests: 176 passed, 3 explicitly skipped recorder integration tests.
- Independent review resolved all findings: stable reading position and selection when the tail is trimmed; bounded draft display lines to avoid Tk long-line layout stalls; diagnostics reflect final validation failures.
- Synthetic 250,000-character draft: first render 0.111 s, average append 0.069 s; full output remains unaffected by preview limits.
- Installed build processed 05:00–06:00: first visible draft 21.387 s, 4 text batches, completed at 68.077 s. Final preview matches saved TXT; 100% only after validation; one automatic-open dispatch; no new temporary jobs left. Google connection preserved, no upload performed.
- Deployed module hashes match sources. Test reports and both minute results are consolidated under the task artifact folder. Removed 72,060,249 bytes of temporary test cache; no worktree created.
