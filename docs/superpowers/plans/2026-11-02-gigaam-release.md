# GigaAM release implementation plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Make the user's selected GigaAM v3 E2E RNNT the sole production recognizer and deliver the existing Windows program ready for full videos.

**Architecture:** Keep the GUI, isolated cancellable workers, Metrika anonymization, speaker diarization, local exports and explicit Drive upload. Adapt GigaAM's native word timestamps to the existing transcript interface. Split speech into bounded chunks at quiet points; retain every sample and restore source timestamps after VAD.

**Tech stack:** Python/Tk, pinned GigaAM/PyTorch CPU, Silero ONNX Runtime, existing Nemotron diarization and Metrika.

**Spec:** User's selected model and existing PRODUCT.md; only anonymized final text, current formatting choices, uploads only by button. The design choice is already authorized by the user's explicit request to select GigaAM and remove the alternatives.

## Global constraints

- Heavy artifacts, temporary files and model assets only under D:\DrawingAI_runs.
- Keep existing user videos, transcripts, Google credentials and reviewed comparison pages.
- Remove Whisper and NVIDIA ASR weights only after the migrated program passes a real minute of video.
- Retain NVIDIA's separate voice diarization model: it is required for the existing speaker option.
- No test uploads; answer the Drive destination from the actual implementation/state.

## Review focus

- Long recordings: chunks cannot exceed 24 seconds, omit samples, or duplicate boundary text.
- Native word timing must preserve numeric/currency text and remain bounded after source offset restoration.
- Silence, cancellation and model failure must leave no raw draft persisted outside the owned job.
- Existing anonymization, post-formatting, speaker labels and local export must still work.
- Installation and launch must work after alternative ASR weights/caches have been deleted.

## Task 1: Production GigaAM adapter

- [x] Add and run failing tests for lossless chunk coverage, native word offsets, incremental text, exact progress and model errors.
- [x] Add gigaam_asr.py with chunk_ranges(audio), prepare_runtime(home), model_files_present(model), Recognizer.generate(audio, language, emit=...). Reuse the pinned official model, short-file API and native word timestamps.
- [x] Replace the Whisper adapter and metadata in transcribe.py; route worker.py/pipeline.py to the shared torch environment and stable GigaAM assets. Switch the existing Silero ONNX graph to the installed ONNX Runtime.
- [x] Run relevant unit tests, including silence, source-time restoration, anonymization and cancellation.

## Task 2: Installed program and cleanup

- [x] Add a local installer that copies and hash-checks already downloaded GigaAM assets into a stable D: runtime; keep the shared privacy environment.
- [x] Update build, launch scripts and user documentation so they cannot reinstall/select Whisper; retain existing launch shortcut and settings.
- [x] Run the deployed GUI on the difficult 60-second video, inspect text, speaker labels, live progress and local export; test post-format changes without a second ASR run.
- [x] Obtain a fresh code review and fix material issues.
- [x] Delete inventoried unused ASR weights/caches with explicit D: containment checks; recheck installation and model inference.
- [x] Report launch link, test outcome, Drive location and removable intermediate size.


## Verification and rulings

- 239 unit tests ran successfully, 3 skipped. Final log: D:\DrawingAI_runs\gigaam-release-2026-11-02\unit-tests.log.
- Installed GUI completed a real 39:05–40:05 fragment: native GigaAM 12.376 s, ASR stage with preparation 33.749 s, privacy stage 33.503 s; 2 speakers, 2 unassigned segments, anonymized TXT exported. Both created raw job directories were removed automatically.
- Synthetic real-Metrika validation removed the supplied test name, phone and email; metadata and anonymous speaker checks passed.
- Fresh independent review found upstream FFmpeg could flash a console for each chunk. Fixed by binding a PCM16 WAV loader to this GigaAM instance; native recognition and word timing stay unchanged. Regression test RED→GREEN; suite passed.
- Model cleanup removed Whisper weights, both Whisper compilation caches, and NVIDIA streaming ASR weights: 3.209 GiB logical file size. The separate voice diarizer is retained.
- Post-cleanup actual GigaAM inference on the 5.1 s public sample passed, including native words and the expected phrase.
- Ruling: retain the shared privacy Python runtime, separate voice diarizer, source videos and historical comparison reports. They are required features/data, not alternative recognizers.
- UI automation helper did not authorize pythonw. Verification used the actual GUI command-line autorun flow and Tk workflow tests; no screenshot claim is made. User's original GUI process was left open; only the owned completed preview process was stopped.
- New scope: user explicitly requested a delegated YouTube URL input feature. Subagent youtube_input owns app.py and its feature files/docs. Final combined build/tests pending that deliverable.

- Final combined build passed under Windows PowerShell 5 (same path as Setup.cmd). YouTube worker source deployed byte-for-byte after its last tested fix. Full source suite: 262 tests, 3 skipped; installed YouTube GUI workflow: 8 passed. Actual public YouTube MP4 download verified (19.06 s, 744412 bytes). All installed components check present. No Drive uploads performed.
