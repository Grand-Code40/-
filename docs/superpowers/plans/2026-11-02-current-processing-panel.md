# Current processing panel implementation plan

> Execute inline using superpowers:executing-plans; verify regressions before deployment.

Goal: one discoverable transcript folder, layout-independent YouTube paste, and current-job live text in a right-hand panel of the same window.

Architecture: keep Tk and the current graphite / IBM Plex design. Embed the existing preview view in a fixed-width left shell plus expanding right pane. Reset preview at YouTube submission, before network work. Keep raw preview only in bounded memory, replace immediately with anonymized output, and show allowlisted stage history. Smooth only newly arriving text, with a bounded delay; never delay recognition or final replacement.

Constraints: user asked for this specific design; proceed without another design approval. Keep all heavy/test artifacts on D:\DrawingAI_runs\transcriber-ui-panel-2026-11-02. No uploads, account changes, model changes, or full-video benchmark. Existing app source is untracked in shared workspace; no worktree or broad git staging. Do not interrupt a running user job.

Review focus: old result while YouTube downloads; late animation after cancellation; current source versus cached session; Russian/English physical paste shortcut without double insertion; expansion near a screen edge and unread text scroll position.

## Task 1: folder and paste
- [x] Add failing behavior tests for main folder action and both keyboard layouts / clipboard failure.
- [x] Reuse the common export directory; add main-screen folder button. Add explicit Paste and physical-key shortcut with selection replacement.
- [x] Run targeted tests.

## Task 2: current job and embedded live panel
- [x] Add regressions for clearing previous YouTube text at submission, downloading progress, retry/cancel cleanup, embedded pane and streaming replacement.
- [x] Extend ProcessingProgress with source label, YouTube stages and bounded safe history; move reset to submission.
- [x] Embed preview in the same root, resize/reposition within screen, preserve compact left controls. Incrementally display new text while preserving scrolling and cancelling pending updates on replacement.
- [x] Run workflow, model and streaming tests, then full suite. Check geometry at supported desktop sizes.

## Task 3: finish
- [x] Update README and existing design description for changed behavior.
- [x] Fresh independent code review; fix material findings with regression tests.
- [x] Rebuild installed app, verify deployed modules and installed workflow tests. Report restart requirement and removable artifacts.

## Progress / rulings
- Investigation: start_youtube leaves self.result and completed ProcessingProgress intact until youtube_processing. ProgressWindow creates tk.Toplevel. URL entry uses Tk's default keysym-based paste binding.
- Ruling: retain internal anonymized JSON/SRT for reformatting; all user-facing TXT exports already go to one folder, so expose it rather than move user data.
- Task 1 complete: regression run initially failed (missing actions / bindings), then targeted 42 tests passed. Tk's installed tk.tcl confirms default paste uses Control-Key-v keysym; the new entry-level handler uses Windows virtual key 86 and returns break.
- Task 2 implementation complete: cached YouTube text failed before fix; now cleared before background download. Pane belongs to root. Streaming final/cancel replacement tested. Full suite running; fresh reviewer dispatched.
- Ruling: native GUI computer-use inspection was unavailable earlier in this session; verify owned Tk widgets and workflow via programmatic tests without controlling the user's running app. No claim of screenshot review.
- Final review: P2 negative multi-monitor coordinates, fixed RED→GREEN; Tk geometry now uses +{x}+{y} for absolute coordinates. No other actionable findings. Current panel regression suite: 11 passed.
- Ruling: replace wall-clock animation test waits with a deterministic callback scheduler; a 450 ms wait under the full suite did not reliably execute every Tk callback. Verify actual streamed text and cancellation, rather than assume timer punctuality. This changes test timing only.
- Owned layout smoke passed at actual Windows 200% DPI: compact 860×784/884, expanded 2080×1240. Main controls, text, log, settings and YouTube paste fit; no separate preview toplevel.
- Complete: full suite 284 tests, 281 passed / 3 explicit OBS integration skips; installed UI/workflow suite 46 passed. Build succeeded; installed app.py, processing_progress.py, progress_window.py and README match source hashes. No existing user process interrupted.
- Artifacts: D:\DrawingAI_runs\transcriber-ui-panel-2026-11-02 contains 12,407 bytes of removable verification logs, temp empty. No worktrees. Source changes retained in existing workspace; no Git integration action requested.
